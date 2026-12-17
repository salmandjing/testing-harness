'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { customerGapRows, decomposeCallLatency } = require('./latency-decomposition');
const { analyzeCallEdgeVantage, mergeEdgeIntoDecomposition } = require('./latency-edge-vantage');
const { collectGenesysLatencyFacts } = require('./latency-genesys');
const { saveSlotRecording } = require('./genesys-recording-download');
const { saveSlotRecordingLegs, assignLegRoles, writeCanonicalStereoWav } = require('./recording-dual-legs');
const { hasAudio } = require('./wav-pcm');  // edit 16
const { buildAuthoritativeTimeline } = require('./genesys-authoritative-timeline');
const { resolveOutboundGreeting } = require('./flow-greeting');
const { readJson, readJsonIfExists, writeJson } = require('./suite');
const { roundInterval } = require('./gc-evidence');

const defaultSleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const DEFAULT_CONCURRENCY = 6;

function isRateLimitError(error) {
  return error?.status === 429 || error?.code === 429 || error?.code === 'RATE_LIMITED';
}

function rateLimitDelayMs(error, attempt) {
  const explicit = Number(error?.retryAfterMs ?? error?.retry_after_ms);
  if (Number.isFinite(explicit) && explicit > 0) return explicit;
  const retrySec = Number(error?.retryAfter ?? error?.retry_after);
  if (Number.isFinite(retrySec) && retrySec > 0) return retrySec * 1000;
  const base = Math.min(1000 * (2 ** attempt), 15000);
  const jitter = Math.floor(Math.random() * 250);
  return base + jitter;
}

/** Run an async worker across items with bounded concurrency and 429 exponential backoff. */
async function runWithConcurrency(items, worker, { concurrency = DEFAULT_CONCURRENCY, sleep = defaultSleep, maxRateLimitRetries = 4 } = {}) {
  const list = Array.isArray(items) ? items : [];
  if (!list.length) return [];
  const limit = Math.max(1, Math.min(Number(concurrency) || DEFAULT_CONCURRENCY, list.length));
  const results = new Array(list.length);
  let cursor = 0;

  async function runOne(item, index) {
    for (let attempt = 0; ; attempt += 1) {
      try {
        return await worker(item, index);
      } catch (error) {
        if (isRateLimitError(error) && attempt < maxRateLimitRetries) {
          await sleep(rateLimitDelayMs(error, attempt));
          continue;
        }
        throw error;
      }
    }
  }

  async function loop() {
    while (cursor < list.length) {
      const idx = cursor;
      cursor += 1;
      results[idx] = await runOne(list[idx], idx);
    }
  }

  await Promise.all(Array.from({ length: limit }, () => loop()));
  return results;
}

/** Genesys often publishes a call recording before both legs are separable: retry the pending slots together until the deadline. */
async function retryPendingSlots({ pending, enrich, legRetryMs, legRetryIntervalMs, concurrency = DEFAULT_CONCURRENCY, sleep = defaultSleep, now = Date.now }) {
  const deadline = now() + Math.max(0, legRetryMs);
  let waiting = pending;
  let passes = 0;
  while (waiting.length && now() + legRetryIntervalMs <= deadline) {
    await sleep(legRetryIntervalMs);
    passes += 1;
    const outcomes = await runWithConcurrency(waiting, (slot) => enrich(slot), { concurrency, sleep });
    waiting = waiting.filter((_, index) => outcomes[index]?.retry);
  }
  return { passes, pending: waiting };
}

async function enrichRoundLatency({
  roundDir,
  client,
  botFlowId,
  recordingPollMaxMs = 0,
  downloadRecordings = false,
  legRetryMs = 0,
  legRetryIntervalMs = 30000,
  concurrency = DEFAULT_CONCURRENCY,
  config = null,
  outboundGreeting = null,
  sleep = defaultSleep,
} = {}) {
  const plan = readJson(path.join(roundDir, 'plan.json'), 'plan.json');
  const resolvedConfig = config || readJsonIfExists(path.join(roundDir, '..', '..', 'config.json')) || {};
  const configuredGreeting = typeof outboundGreeting === 'string' && outboundGreeting.trim()
    ? outboundGreeting.trim()
    : resolveOutboundGreeting(resolvedConfig);
  const interval = roundInterval(roundDir, plan);
  const pollOptions = recordingPollMaxMs > 0
    ? { maxWaitMs: recordingPollMaxMs, intervalMs: Math.min(15000, Math.max(5000, Math.floor(recordingPollMaxMs / 20))) }
    : { maxWaitMs: 60000, intervalMs: 10000 };
  const rows = new Map();
  let recordingPoll = pollOptions;
  const enrich = async (slot) => {
    const outcome = await enrichSlot(slot);
    rows.set(slot.slot_id, outcome.row);
    return outcome;
  };
  const initialOutcomes = await runWithConcurrency(plan.slots, (slot) => enrich(slot), { concurrency, sleep });
  const pending = plan.slots.filter((_, index) => initialOutcomes[index]?.retry);
  recordingPoll = { maxWaitMs: 1000, intervalMs: 5000 };
  const retried = downloadRecordings && pending.length && legRetryMs > 0
    ? await retryPendingSlots({ pending, enrich, legRetryMs, legRetryIntervalMs, concurrency, sleep })
    : { passes: 0, pending };
  const out = plan.slots.map((slot) => rows.get(slot.slot_id));
  return {
    round_id: plan.round_id,
    slots: out.length,
    rows: out,
    dual_leg_pending: downloadRecordings ? retried.pending.map((slot) => slot.slot_id) : [],
    leg_retry_passes: retried.passes,
  };

  async function enrichSlot(slot) {
    const genesys = readJsonIfExists(path.join(roundDir, 'genesys', `${slot.slot_id}.json`));
    const call = readJsonIfExists(path.join(roundDir, 'calls', `${slot.slot_id}.json`));
    const conversationId = genesys?.conversation?.conversation_id;
    if (!conversationId) return { row: { slot_id: slot.slot_id, state: 'no_conversation' }, retry: false };
    const facts = await collectGenesysLatencyFacts(client, {
      conversationId,
      botFlowId,
      callStartIso: call?.started_at || null,
      interval,
      recordingPoll,
    });
    const audioDir = path.join(roundDir, 'audio', 'genesys');
    const wavPath = path.join(audioDir, `${slot.slot_id}.wav`);
    const stereoPath = path.join(audioDir, `${slot.slot_id}.stereo.wav`);
    let recording_file = null;
    let channelRoles = null;
    if (downloadRecordings && facts.recording?.available && facts.recording.recording_id) {
      const legsSaved = await saveSlotRecordingLegs({
        client,
        conversationId,
        recordingId: facts.recording.recording_id,
        outDir: audioDir,
        slotId: slot.slot_id,
        reportingTurns: facts.reporting_turns,
        transcript: (facts.reporting_turns || []).length ? null : call?.transcript,
        recordingStartIso: facts.recording?.start_time,
        conversationStartIso: facts.conversation_start,
      });
      if (legsSaved.ok && legsSaved.mode === 'dual_mono_legs' && legsSaved.summary?.stereo_file) {
        channelRoles = legsSaved.channel_roles || legsSaved.summary.channel_roles || null;
        recording_file = { path: path.relative(roundDir, stereoPath), summary: legsSaved.summary };
        facts.recording_download = { ok: true, mode: legsSaved.mode, ...legsSaved.summary };
      } else if (legsSaved.ok && legsSaved.mode === 'identical_mono_legs') {
        channelRoles = legsSaved.channel_roles || legsSaved.summary?.channel_roles || null;
        facts.recording_download = { ok: true, mode: legsSaved.mode, ...legsSaved.summary };
      } else {
        const saved = await saveSlotRecording({
          client,
          conversationId,
          recordingId: facts.recording.recording_id,
          outFile: wavPath,
          slotId: slot.slot_id,
        });
        if (saved.ok) {
          recording_file = { path: path.relative(roundDir, wavPath), summary: saved.summary };
          facts.recording_download = saved.summary;
        } else {
          facts.recording_download = { ok: false, error: saved.error || legsSaved.error };
        }
      }
    }
    const analysisPath = path.join(audioDir, `${slot.slot_id}.leg0.wav`);
    let vadCaller = [];
    let vadAva = [];
    let legAssignment = null;
    // Testing harness (README, edit 16): legs kept with no audio (before edit 16) are not read.
    const legsHeard = (p) => fs.existsSync(p) && hasAudio(fs.readFileSync(p));
    if (legsHeard(analysisPath) && legsHeard(path.join(audioDir, `${slot.slot_id}.leg1.wav`))) {
      const { parseWav } = require('./wav-pcm');
      const leg0 = parseWav(fs.readFileSync(path.join(audioDir, `${slot.slot_id}.leg0.wav`)));
      const leg1 = parseWav(fs.readFileSync(path.join(audioDir, `${slot.slot_id}.leg1.wav`)));
      const recStart = Date.parse(facts.recording?.start_time);
      const convStart = Date.parse(facts.conversation_start);
      const recordingOffsetMs = Number.isFinite(recStart) && Number.isFinite(convStart) ? recStart - convStart : 0;
      const pseudoTranscript = (facts.reporting_turns || []).flatMap((t) => {
        const turnRows = [];
        if (t.user_input && Number.isFinite(t.input_started_ms)) {
          turnRows.push({ speaker: 'tester', start: t.input_started_ms, end: t.input_started_ms + 400, text: t.user_input });
        }
        if (t.bot_prompts && Number.isFinite(t.ava_processing_start_ms) && Number.isFinite(t.turn_complete_ms)) {
          turnRows.push({ speaker: 'agent', start: t.ava_processing_start_ms, end: t.turn_complete_ms, text: t.bot_prompts });
        }
        return turnRows;
      });
      const roles = assignLegRoles({
        samples0: leg0.channelSamples[0],
        samples1: leg1.channelSamples[0],
        sampleRate: leg0.sampleRate,
        transcript: pseudoTranscript.length ? pseudoTranscript : (call?.transcript || []),
        recordingOffsetMs,
      });
      vadCaller = roles._vad[roles.caller_leg_index].regions;
      vadAva = roles._vad[roles.ava_leg_index].regions;
      legAssignment = roles.assignment;
      channelRoles = roles.channel_roles;
      // Guarantee canonical ch0=caller, ch1=AVA stereo WAV whenever legs are separable.
      if (!roles.legs_identical_mix) {
        writeCanonicalStereoWav(stereoPath, {
          samples0: leg0.channelSamples[0],
          samples1: leg1.channelSamples[0],
          sampleRate: leg0.sampleRate,
          callerLegIndex: roles.caller_leg_index,
        });
        if (facts.recording_download && typeof facts.recording_download === 'object') {
          facts.recording_download.channel_roles = channelRoles;
        }
      }
    }
    if (call && (facts.reporting_turns || []).length) {
      const flowGreetingNote = configuredGreeting
        ? `${call.tester?.call_direction === 'dial_in' ? 'Inbound' : 'Outbound'} flow legal greeting (TTS, not an AVA reporting turn).`
        : null;
      const timeline = buildAuthoritativeTimeline({
        reportingTurns: facts.reporting_turns,
        recordingStartIso: facts.recording?.start_time,
        conversationStartIso: facts.conversation_start,
        vadCallerRegions: vadCaller,
        vadAvaRegions: vadAva,
        xaiTranscript: call.transcript,
        flowGreetingNote,
        flowGreeting: configuredGreeting,
      });
      writeJson(path.join(roundDir, 'genesys', `${slot.slot_id}.recording-timeline.json`), timeline);
      facts.authoritative_timeline = {
        timeline_unreliable: timeline.timeline_unreliable,
        consistency: timeline.consistency,
        leg_assignment: legAssignment,
        channel_roles: channelRoles,
      };
    }
    let edge_vantage = null;
    let decomposition = null;
    const edgeWavPath = fs.existsSync(stereoPath) ? stereoPath : wavPath;
    if (call && fs.existsSync(edgeWavPath)) {
      const wavBuffer = fs.readFileSync(edgeWavPath);
      const gaps = customerGapRows(call);
      edge_vantage = analyzeCallEdgeVantage({ wavBuffer, genesysFacts: facts, gaps, channelRoles });
      decomposition = decomposeCallLatency({ call, genesysFacts: { ...facts, edge_vantage } });
      if (edge_vantage?.edge_by_turn && Object.keys(edge_vantage.edge_by_turn).length > 0) {
        const map = new Map(Object.entries(edge_vantage.edge_by_turn).map(([k, v]) => [Number(k), v]));
        decomposition = mergeEdgeIntoDecomposition(decomposition, map);
      }
      writeJson(path.join(roundDir, 'genesys', `${slot.slot_id}.latency-decomposition.json`), decomposition);
    }
    facts.edge_vantage = edge_vantage;
    facts.latency_model = decomposition?.model || 'duration_based';
    writeJson(path.join(roundDir, 'genesys', `${slot.slot_id}.latency.json`), facts);
    return {
      row: {
        slot_id: slot.slot_id,
        state: 'ok',
        conversation_id: conversationId,
        reporting_turns: facts.reporting_turns.length,
        recording: facts.recording?.available || false,
        recording_mode: facts.recording_download?.mode || null,
        recording_file,
        channel_roles: channelRoles,
        latency_model: facts.latency_model,
      },
      retry: downloadRecordings && (!facts.recording?.available || facts.recording_download?.mode !== 'dual_mono_legs'),
    };
  }
}

module.exports = { DEFAULT_CONCURRENCY, enrichRoundLatency, retryPendingSlots, runWithConcurrency };