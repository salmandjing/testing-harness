'use strict';

// Runs one OpenAI GPT-Live dial-in round in parallel lanes (default 4 lanes, 2 s dial gap).
// - Synthesizes barge-in fixtures via gpt-realtime-2.1-mini (single-turn Realtime WS) and caches
//   them on disk under <suiteDir>/.cache/barge-in-fixtures/<sha256>.pcm, matching each persona's
//   exact voice (built-in or custom { id }), locale, accent, speech rate, and emotion.
// - Skips fixture synthesis for native full-duplex barge-ins (mode: 'native').
// - Defers post-call judging to unified-audio-judge at round-close (saving live stereo WAV to
//   recordings/<slot>.live-stereo.wav when store: true).

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { LiveCallSession } = require('./live-call-session');
const { computeMetrics } = require('./metrics');
const { printLine, SafeError } = require('./scrub');
const { readJson, readJsonIfExists, writeJson } = require('./suite');
const { DIAL_IN_FIXTURE_MODEL } = require('./vendors');
const { DIAL_IN_LANES } = require('./tester-config');

const TERMINAL_STATES = new Set(['completed', 'failed', 'missed']);
// A dial-in create refused for these reasons fails the same way for every slot (key, model access, settings).
const DIAL_REFUSED_STATUSES = new Set([400, 401, 403, 404, 422]);
const REDIAL_ENDINGS = new Set(['create_failed', 'transport_failed', 'sideband_failed', 'sideband_closed']);

/** A dial-in call that never connected: refused stops the round, transient is redialled once, final is left as failed. */
function unansweredOutcome(result) {
  const statuses = (result?.errors || []).filter((error) => error.code === 'create_failed').map((error) => Number(error.status) || 0);
  const lastStatus = statuses[statuses.length - 1];
  if (result?.ended_by === 'create_failed' && DIAL_REFUSED_STATUSES.has(lastStatus)) return { kind: 'refused', status: lastStatus };
  if (REDIAL_ENDINGS.has(result?.ended_by)) return { kind: 'transient' };
  return { kind: 'final' };
}

function digitsOnly(value) {
  return String(value || '').replace(/\D/g, '');
}

/** Builds persona-consistent synthesis instructions for a slot's barge-in fixture clip. */
function bargeInFixtureInstructionsForSlot(slot) {
  if (slot?.brief?.fixture_instructions) return String(slot.brief.fixture_instructions);
  const persona = slot?.brief?.persona || {};
  const parts = [
    `Speaker persona: ${persona.name || slot?.brief?.persona_name || 'a real customer'} calling on a phone line.`,
    persona.language ? `Language: ${persona.language}${persona.accent ? ` (${persona.accent} accent)` : ''}.` : '',
    `Emotion: ${persona.emotion || 'calm and polite'} (cutting in naturally mid-sentence while the agent is still talking).`,
    persona.speech_rate ? `Speech rate multiplier: ${persona.speech_rate}.` : '',
    persona.speaking_style ? `Speaking style: ${persona.speaking_style}.` : '',
    'Deliver the line naturally as a real phone caller with zero preamble.',
  ];
  return parts.filter(Boolean).join(' ');
}

/** Deterministic SHA-256 disk cache key for a synthesized 24 kHz PCM16LE barge-in fixture. */
function fixtureCacheKey({ model, voice, text, instructions }) {
  return crypto
    .createHash('sha256')
    .update(JSON.stringify({ model, voice, text, instructions }))
    .digest('hex');
}

function writeBufferAtomic(filePath, buffer) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const tmp = `${filePath}.tmp-${process.pid}`;
  fs.writeFileSync(tmp, buffer);
  try {
    fs.renameSync(tmp, filePath);
  } catch {
    fs.writeFileSync(filePath, buffer);
    fs.rmSync(tmp, { force: true });
  }
}

function mergeUsage(acc, add) {
  if (!add || typeof add !== 'object') return acc;
  const out = { ...(acc || {}) };
  for (const [key, value] of Object.entries(add)) {
    const n = Number(value);
    if (Number.isFinite(n) && n > 0) out[key] = (Number(out[key]) || 0) + n;
  }
  return out;
}

class RoundRunner {
  constructor(options) {
    this.roundDir = options.roundDir;
    this.suiteDir = options.suiteDir || options.voiceDir || path.resolve(this.roundDir, '..', '..');
    this.vendor = options.vendor || 'openai';
    this.vendorClient = options.vendorClient || options.openai;
    this.genesys = options.genesys || null;
    this.evaluationStore = options.evaluationStore || null;
    this.avaName = options.avaName || null;
    this.maxWaitMs = Number(options.maxWaitMinutes || 45) * 60000;
    this.createSocket = options.createSocket;
    this.out = options.out || printLine;
    Object.defineProperty(this, 'apiKey', { value: options.apiKey, enumerable: false });

    this.slots = [];
    this.sessions = new Map();
    this.counters = { calls_started: 0, calls_completed: 0, calls_failed: 0, redials: 0, stereo_saved: 0 };
    this.stopping = false;
    this.dialIn = options.dialIn || null;
    this.lanes = Math.max(1, Math.round(Number(options.lanes || DIAL_IN_LANES)));
    this.dialGapMs = Math.max(0, Number(options.dialGapSeconds ?? 2)) * 1000;
    this.liveSessionFactory = options.liveSessionFactory || ((brief, fixtures) => new LiveCallSession({
      brief,
      client: this.vendorClient,
      apiKey: this.apiKey,
      providerUrl: this.dialIn.providerUrl,
      fixtures,
      roundDir: this.roundDir,
      createSocket: this.createSocket,
    }));
  }

  fixtureCacheDir() {
    return path.join(this.suiteDir, '.cache', 'barge-in-fixtures');
  }

  log(kind, details = {}) {
    const line = JSON.stringify({ at: new Date().toISOString(), kind, ...details });
    fs.appendFileSync(path.join(this.roundDir, 'runner-log.jsonl'), `${line}\n`, 'utf8');
  }

  writeStatus(state, extra = {}) {
    const counts = {};
    for (const slot of this.slots) counts[slot.state] = (counts[slot.state] || 0) + 1;
    try {
      writeJson(path.join(this.roundDir, 'status.json'), {
        round_id: this.plan?.round_id,
        state,
        mode: 'dial_in',
        updated_at: new Date().toISOString(),
        slots: this.slots.length,
        counts,
        counters: this.counters,
        ...extra,
      });
    } catch (error) {
      this.log('status_write_failed', { code: error?.code || null });
    }
  }

  loadPlan() {
    this.plan = readJson(path.join(this.roundDir, 'plan.json'), 'plan.json');
    const contacts = readJsonIfExists(path.join(this.roundDir, 'contacts.json')) || [];
    const titles = new Map(contacts.map((contact) => [contact?.data?.slot_id, contact?.data?.title]));
    fs.mkdirSync(path.join(this.roundDir, 'calls'), { recursive: true });
    for (const planned of this.plan.slots) {
      const callFile = path.join(this.roundDir, 'calls', `${planned.slot_id}.json`);
      const brief = readJson(path.join(this.roundDir, 'briefs', `${planned.slot_id}.json`), `briefs/${planned.slot_id}.json`);
      const slot = {
        ...planned,
        round_id: this.plan.round_id,
        persona_name: brief.persona_name || null,
        title: titles.get(planned.slot_id) || null,
        brief,
        state: fs.existsSync(callFile) ? 'completed' : 'pending',
      };
      this.slots.push(slot);
    }
  }

  allDone() {
    return this.slots.every((slot) => TERMINAL_STATES.has(slot.state));
  }

  /**
   * Prepares 24 kHz PCM16LE barge-in fixtures via gpt-realtime-2.1-mini, matching each caller's
   * exact voice (built-in or custom { id }), locale, accent, speech rate, and emotional tone,
   * with SHA-256 disk caching in <suiteDir>/.cache/barge-in-fixtures/<sha256>.pcm.
   * Native full-duplex barge-ins (mode: 'native') require no fixture synthesis.
   */
  async prepareFixtures(slots) {
    const cacheDir = this.fixtureCacheDir();
    const memoryCache = new Map();
    const perSlot = new Map();
    let cacheHits = 0;
    let synthesized = 0;
    let nativeCount = 0;
    let totalFixtureUsage = null;
    let fixtureModelUsed = DIAL_IN_FIXTURE_MODEL;

    for (const slot of slots) {
      const voice = slot.brief?.session?.audio?.output?.voice || slot.brief?.persona?.voice || 'marin';
      const model = slot.brief?.fixture_model || DIAL_IN_FIXTURE_MODEL;
      const instructions = bargeInFixtureInstructionsForSlot(slot);
      const fixtures = new Map();

      for (const bargeIn of slot.brief?.schedule?.barge_ins || []) {
        if (bargeIn.mode === 'native') {
          nativeCount += 1;
          continue;
        }
        const hash = fixtureCacheKey({ model, voice, text: bargeIn.line, instructions });
        if (!memoryCache.has(hash)) {
          const diskFile = path.join(cacheDir, `${hash}.pcm`);
          if (fs.existsSync(diskFile)) {
            memoryCache.set(hash, fs.readFileSync(diskFile));
            cacheHits += 1;
          } else {
            try {
              const synthFn = typeof this.vendorClient?.synthesizeFixturePcm24 === 'function'
                ? this.vendorClient.synthesizeFixturePcm24.bind(this.vendorClient)
                : this.vendorClient?.synthesizeSpeech?.bind(this.vendorClient);
              if (!synthFn) throw new Error('OpenAiClient.synthesizeFixturePcm24 is unavailable');
              const pcm = await synthFn({ text: bargeIn.line, voice, instructions, model });
              writeBufferAtomic(diskFile, pcm);
              memoryCache.set(hash, pcm);
              synthesized += 1;
              fixtureModelUsed = pcm.model || model;
              if (pcm.usage) totalFixtureUsage = mergeUsage(totalFixtureUsage, pcm.usage);
            } catch (error) {
              throw new SafeError(
                `Could not synthesize the barge-in fixture for ${slot.slot_id} (${error?.message || `HTTP ${error?.status || 0}`}). Check OpenAI access to ${model}.`,
                'FIXTURE_SYNTHESIS_FAILED',
              );
            }
          }
        }
        fixtures.set(bargeIn.line, memoryCache.get(hash));
      }
      perSlot.set(slot.slot_id, fixtures);
    }

    return {
      perSlot,
      clips: memoryCache.size,
      cache_hits: cacheHits,
      synthesized,
      native_barge_ins: nativeCount,
      fixture_model: fixtureModelUsed,
      fixture_usage: totalFixtureUsage,
    };
  }

  /** Places one dial-in call, downloads live stereo WAV if stored, and saves calls/<slot>.json. */
  async dialSlot(slot, fixtures) {
    slot.state = 'in_call';
    this.counters.calls_started += 1;
    this.out(`CALL_START ${slot.slot_id} caller=${slot.test_number}`);
    this.log('call_start', { slot: slot.slot_id, mode: 'dial_in' });
    const session = this.liveSessionFactory(slot.brief, fixtures);
    this.sessions.set(slot.slot_id, session);
    let result;
    try {
      result = await session.run();
    } finally {
      this.sessions.delete(slot.slot_id);
    }
    if (!result?.dial_in?.answered) {
      slot.state = 'failed';
      this.counters.calls_failed += 1;
      slot.dial_outcome = unansweredOutcome(result);
      fs.mkdirSync(path.join(this.roundDir, 'failed'), { recursive: true });
      writeJson(path.join(this.roundDir, 'failed', `${slot.slot_id}${slot.redialed ? '.redial' : ''}.json`), result);
      const codes = [...new Set((result?.errors || []).map((error) => (error.status ? `${error.code}:${error.status}` : error.code)))].join(',');
      this.log('call_failed', { slot: slot.slot_id, ended_by: result?.ended_by || null, errors: codes || null, outcome: slot.dial_outcome.kind });
      this.out(`CALL_FAILED ${slot.slot_id} ended_by=${result?.ended_by || 'unknown'}${codes ? ` errors=${codes}` : ''}`);
      return null;
    }
    return (async () => {
      await session.evaluate(result, { roundDir: this.roundDir });
      if (result.live_stereo_wav) this.counters.stereo_saved += 1;
      result.metrics = computeMetrics(result, slot.brief.schedule.silences || []);
      result.genesys_conversation_id = null;
      result.conversation_id_source = null;
      result.gc_record = { state: this.evaluationStore?.mode === 'off' ? 'off' : 'deferred_to_round_close' };
      slot.state = 'completed';
      this.counters.calls_completed += 1;
      writeJson(path.join(this.roundDir, 'calls', `${slot.slot_id}.json`), result);
      this.out(`CALL_END ${slot.slot_id} ended_by=${result.ended_by} stereo=${result.live_stereo_wav ? 'yes' : 'no'} duration_s=${Math.round((result.duration_ms || 0) / 1000)} judging=round-close`);
      this.log('call_end', {
        slot: slot.slot_id,
        ended_by: result.ended_by,
        stereo: Boolean(result.live_stereo_wav),
        dtmf_sent: (result.dtmf_sent || []).length,
        barge_ins_fired: (result.barge_ins || []).filter((b) => b.fired).length,
      });
    })().catch((error) => {
      slot.state = 'failed';
      this.counters.calls_failed += 1;
      this.log('call_failed', { slot: slot.slot_id, type: error?.name || 'Error' });
      this.out(`CALL_FAILED ${slot.slot_id}`);
    });
  }

  async runDialIn() {
    if (!this.dialIn?.providerUrl) {
      throw new SafeError('Dial-in settings (config.openai.dial_in.inbound_host and number) are required to run a round. Run dialin-setup first.', 'DIAL_IN_CONFIG');
    }
    let reason = 'unknown';
    const onSignal = () => {
      this.stopping = true;
    };
    process.once('SIGINT', onSignal);
    process.once('SIGTERM', onSignal);
    const finalizing = new Set();
    try {
      const pending = this.slots.filter((slot) => slot.state === 'pending');
      const mismatched = pending.filter((slot) => slot.brief?.tester?.call_direction !== 'dial_in' || !slot.brief?.dial?.destination);
      if (mismatched.length) {
        throw new SafeError(
          `${mismatched.length} brief(s) of this round were not compiled for dial-in mode (config.tester or config.openai.dial_in changed after round-plan). Plan a new round.`,
          'BRIEF_MODE_MISMATCH',
          { slots: mismatched.slice(0, 10).map((slot) => slot.slot_id) },
        );
      }
      const fixtures = await this.prepareFixtures(pending);
      const lanes = Math.min(this.lanes, Math.max(1, pending.length));
      this.writeStatus('ready', {
        fixtures: {
          clips: fixtures.clips,
          cache_hits: fixtures.cache_hits,
          synthesized: fixtures.synthesized,
          native_barge_ins: fixtures.native_barge_ins,
        },
      });
      this.log('ready', {
        pending: pending.length,
        mode: 'dial_in',
        lanes,
        fixture_clips: fixtures.clips,
        fixture_cache_hits: fixtures.cache_hits,
        fixture_synthesized: fixtures.synthesized,
        native_barge_ins: fixtures.native_barge_ins,
        ...(fixtures.fixture_usage ? { fixture_model: fixtures.fixture_model, fixture_usage: fixtures.fixture_usage } : {}),
      });
      this.out(`READY round=${this.plan.round_id} tester=${this.vendor} mode=dial-in pending_slots=${pending.length} lanes=${lanes} fixtures=${fixtures.clips} (cached=${fixtures.cache_hits} synth=${fixtures.synthesized} native=${fixtures.native_barge_ins})`);
      const queue = [...pending];
      const stopFile = path.join(this.roundDir, 'STOP');
      const deadline = Date.now() + this.maxWaitMs;
      let stopReason = null;
      // gc-evidence tells calls apart by caller id + start time, so two concurrent calls never share a caller id.
      const callersInCall = new Set();
      const takeNext = () => {
        const index = queue.findIndex((slot) => !callersInCall.has(slot.test_number));
        return index < 0 ? null : queue.splice(index, 1)[0];
      };
      const lane = async () => {
        while (queue.length) {
          if (this.stopping) stopReason ||= 'signal';
          else if (fs.existsSync(stopFile)) stopReason ||= 'stop_file';
          else if (Date.now() > deadline) stopReason ||= 'max_wait_reached';
          if (stopReason) return;
          const slot = takeNext();
          if (!slot) {
            await new Promise((resolve) => setTimeout(resolve, 1000));
            continue;
          }
          callersInCall.add(slot.test_number);
          let postCall;
          try {
            postCall = await this.dialSlot(slot, fixtures.perSlot.get(slot.slot_id));
          } finally {
            callersInCall.delete(slot.test_number);
          }
          if (postCall) {
            finalizing.add(postCall);
            postCall.finally(() => finalizing.delete(postCall));
          } else if (slot.dial_outcome?.kind === 'refused') {
            if (!stopReason) {
              this.out(`DIAL_REFUSED status=${slot.dial_outcome.status} slot=${slot.slot_id} next=${slot.dial_outcome.status === 401 || slot.dial_outcome.status === 403 ? 'doctor --slug <s> (the OpenAI key was refused: node scripts/credentials-setup.js)' : 'doctor --slug <s> (model access or dial-in settings)'}`);
              this.log('dial_refused', { slot: slot.slot_id, status: slot.dial_outcome.status, not_dialled: queue.length });
            }
            stopReason ||= 'dial_refused';
          } else if (slot.dial_outcome?.kind === 'transient' && !slot.redialed && !this.stopping) {
            slot.redialed = true;
            slot.state = 'pending';
            this.counters.redials += 1;
            queue.push(slot);
            this.out(`CALL_REDIAL ${slot.slot_id} (once, at the end of the queue)`);
            this.log('call_redial', { slot: slot.slot_id });
          }
          this.writeStatus('running');
          if (queue.length && this.dialGapMs) await new Promise((resolve) => setTimeout(resolve, this.dialGapMs));
        }
      };
      await Promise.all(Array.from({ length: lanes }, () => lane()));
      await Promise.allSettled([...finalizing]);
      reason = stopReason || 'all_slots_done';
    } catch (error) {
      reason = `error:${error?.code || error?.name || 'unknown'}`;
      throw error;
    } finally {
      this.stopping = true;
      for (const session of this.sessions.values()) session.abort('runner_stopped');
      await Promise.race([Promise.allSettled([...finalizing]), new Promise((resolve) => setTimeout(resolve, 30000))]);
      process.off('SIGINT', onSignal);
      process.off('SIGTERM', onSignal);
      const counts = {};
      for (const slot of this.slots) counts[slot.state] = (counts[slot.state] || 0) + 1;
      this.writeStatus('done', { finish_reason: reason });
      this.log('done', { reason, counts, mode: 'dial_in' });
      this.out(`DONE round=${this.plan?.round_id} reason=${reason} ${Object.entries(counts).map(([state, count]) => `${state}=${count}`).join(' ')} stereo_saved=${this.counters.stereo_saved} next=round-close`);
    }
    return { reason };
  }

  async run() {
    this.loadPlan();
    return this.runDialIn();
  }
}

module.exports = {
  RoundRunner,
  bargeInFixtureInstructionsForSlot,
  digitsOnly,
  fixtureCacheKey,
  unansweredOutcome,
};
