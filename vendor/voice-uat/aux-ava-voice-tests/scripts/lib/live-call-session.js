'use strict';

// One dial-in call: GPT-Live (OpenAI Live API) calls the Genesys test number over TLS+SRTP and
// the runner steers it over the session's sideband WebSocket.
// - Real-time RMS energy VAD on session.input_audio.append tracks incoming AVA speech without
//   waiting 1.5-2.0 s for lagging input_transcript.delta (fixes barge-in clock drift and enables
//   immediate unannounced silence triggers).
// - Supports both fixture barge-in (word-exact PCM16LE 24 kHz in exact caller voice) and native
//   full-duplex barge-in (mode: 'native' via session.commentary.append).
// - Wires transport.dtmf.send over the sideband WS for keypad tests.
// - Fast clean hangup detects sustained RTP/media cessation after AVA close while keeping
//   "End of test." detection as a reliable failsafe.
// - Post-call evaluation is deferred to unified-audio-judge at round-close; evaluate() optionally
//   downloads OpenAI's server-side stereo WAV (GET /v1/live/sessions/{id}/content when store: true).

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { performance } = require('node:perf_hooks');
const { pcmDurationMs } = require('./live-listener');
const { SafeError, registerSecret, scrubText } = require('./scrub');

const SOCKET_OPEN = 1;
const TURN_GAP_MS = 800;
const TESTER_TURN_SETTLE_MS = 900;
const AGENT_SPEAKING_TAIL_MS = 1200;
const OVERLAP_MARGIN_MS = 300;
const CLOSE_WAIT_MS = 8000;
const CLOSED_SETTLE_MS = 500;
const CREATE_RETRY_DELAY_MS = 4000;
// createLiveSession never retries by itself; a 429 or 502 comes back before any call is placed.
const CREATE_RETRY_STATUSES = new Set([429, 502]);
const CREATE_ATTEMPTS = 3;
const DTMF_ACK_TIMEOUT_MS = 5000;
const DTMF_PROMPT_PATTERN = /\b(?:press|enter|dial|keypad|tone|digit|pound|hash|star|pulsa|marca|teclado|premi|digita|appuyez|tapez|drücken|eingeben)\b/i;

// Real-time RMS energy VAD constants on incoming 24 kHz PCM16LE frames from session.input_audio.append.
const VAD_INIT_NOISE_FLOOR_DB = -55;
const VAD_MIN_NOISE_FLOOR_DB = -75;
const VAD_MAX_NOISE_FLOOR_DB = -38;
const VAD_SPEECH_MARGIN_DB = 12;
const VAD_MIN_SPEECH_THRESHOLD_DB = -42;
const VAD_ONSET_MS = 60;
const VAD_HANGOVER_MS = 450;
const MEDIA_WATCH_INTERVAL_MS = 500;
const MIN_MEDIA_FRAMES_FOR_CESSATION = 10;

function defaultSocketFactory(url, headers) {
  if (typeof WebSocket !== 'function') throw new SafeError('Node.js 22 or later (built-in WebSocket) is required.', 'NODE_VERSION');
  return new WebSocket(url, { headers });
}

function cuePattern(cue) {
  const words = String(cue || '').trim().split(/\s+/).filter(Boolean).map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  return words.length ? new RegExp(`(?:^|[^\\p{L}])${words.join('[\\s,]+')}(?![\\p{L}])`, 'iu') : null;
}

/** Compute RMS energy in dBFS for a PCM16LE buffer. */
function pcmFrameRmsDb(pcm) {
  if (!pcm || pcm.length < 2) return -120;
  const samples = Math.floor(pcm.length / 2);
  let sumSq = 0;
  for (let i = 0; i < samples; i += 1) {
    const v = pcm.readInt16LE(i * 2);
    sumSq += v * v;
  }
  const rms = Math.sqrt(sumSq / samples) / 32768;
  return rms > 0 ? 20 * Math.log10(rms) : -120;
}

class LiveCallSession {
  /**
   * client: OpenAiClient (createLiveSession, hangupLiveSession, downloadLiveSessionContent, liveBase).
   * providerUrl: sips:<trunk inbound host>:<port>.
   * fixtures: Map of barge-in line -> PCM16 24 kHz Buffer.
   */
  constructor({
    brief,
    client,
    apiKey,
    providerUrl,
    fixtures = new Map(),
    roundDir = null,
    createSocket = defaultSocketFactory,
    clock = () => performance.now(),
    sleep,
    log = () => {},
  }) {
    this.brief = brief;
    this.client = client;
    this.providerUrl = providerUrl;
    this.fixtures = fixtures;
    this.roundDir = roundDir;
    this.createSocket = createSocket;
    this.clock = clock;
    this.sleep = sleep || ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
    this.log = log;
    Object.defineProperty(this, 'apiKey', { value: apiKey, enumerable: false });

    this.schedule = brief.schedule || {};
    this.endPattern = new RegExp(this.schedule.end_pattern || 'end of test', 'i');
    this.silenceCue = cuePattern(this.schedule.silence_cue);
    this.platformEndPatterns = (Array.isArray(this.schedule.platform_end_phrases) ? this.schedule.platform_end_phrases : [])
      .map((phrase) => cuePattern(phrase))
      .filter(Boolean);

    this.t0 = null;
    this.sessionId = null;
    this.sessionOffset = null;
    this.eventCounts = {};
    this.seenEventIds = new Set();
    this.timeline = [];
    this.errors = [];
    this.agentTurns = [];
    this.testerTurns = [];
    this.bargeIns = [];
    this.scheduledBargeIns = new Set();
    this.silenceWindows = [];
    this.dtmfSent = [];
    this.dtmfReceived = [];
    this.pendingDtmf = new Map();
    this.pendingDtmfQueue = [];
    this.scheduledDtmf = new Set();
    this.pendingFixture = null;
    this.inSilence = false;
    this.currentSilence = null;
    this.endOfTestAt = null;
    this.avaCloseDetectedAt = null;
    this.escalationHeard = false;
    this.testerOpenedFirst = false;
    this.answeredAt = null;
    this.openedAt = null;
    this.createdAt = null;
    this.liveSeconds = null;
    this.closeReason = null;
    this.endedBy = null;
    this.hangupResult = null;
    this.timers = new Set();
    this.mediaWatchTimer = null;
    this.finished = false;

    // Real-time RMS energy VAD state for incoming AVA audio (session.input_audio.append)
    this.vadFramesSeen = 0;
    this.lastInputAudioAt = null;
    this.vadNoiseFloorDb = VAD_INIT_NOISE_FLOOR_DB;
    this.vadOnsetMs = 0;
    this.agentVadActive = false;
    this.agentVadSpeechStartAt = null;
    this.agentVadLastVoiceAt = null;
    this.agentVadLastTurnEndAt = null;
    this.agentVadTurnCount = 0;
    this.vadHangoverTimer = null;
  }

  now() {
    return Math.round(this.clock() - (this.t0 ?? this.clock()));
  }

  mark(kind, details = {}) {
    if (this.timeline.length < 500) this.timeline.push({ t: this.now(), kind, ...details });
  }

  later(ms, fn) {
    const handle = setTimeout(() => {
      this.timers.delete(handle);
      if (!this.finished) fn();
    }, Math.max(0, ms));
    this.timers.add(handle);
    return handle;
  }

  cancelTimer(handle) {
    if (!handle) return;
    clearTimeout(handle);
    this.timers.delete(handle);
  }

  send(message) {
    if (!this.socket || this.socket.readyState !== SOCKET_OPEN) return false;
    this.socket.send(JSON.stringify(message));
    return true;
  }

  noteError(code, details = {}) {
    if (this.errors.length < 50) this.errors.push({ t: this.now(), code: String(code).slice(0, 80), ...details });
  }

  /** Places the call and resolves with the call result once the call is over (before evaluate). */
  run() {
    return new Promise((resolve) => {
      this.resolveCall = resolve;
      this.t0 = this.clock();
      this.startedAtIso = new Date().toISOString();
      this.placeCall().catch((error) => {
        this.noteError('runner_error', { type: error?.name || 'Error' });
        this.finish('runner_error');
      });
    });
  }

  sessionBody() {
    const password = crypto.randomBytes(24).toString('base64url');
    registerSecret(password);
    // Strict: never include transport.audio_codec_preferences (502 edge bug).
    return {
      session: { ...this.brief.session },
      transport: {
        type: 'sip',
        destination: this.brief.dial.destination,
        trunk: {
          provider_url: this.providerUrl,
          // Required by the API and used only if Genesys challenges; the trunk admits OpenAI by its ACL.
          auth: { type: 'digest', username: 'voice-uat', password },
          caller_number: this.brief.dial.caller_number,
        },
      },
    };
  }

  async placeCall() {
    if (!this.brief?.dial?.destination || !this.brief?.dial?.caller_number) {
      this.noteError('dial_target_missing');
      this.finish('create_failed');
      return;
    }
    for (let attempt = 1; attempt <= CREATE_ATTEMPTS; attempt += 1) {
      try {
        const created = await this.client.createLiveSession(this.sessionBody());
        this.sessionId = created.id;
        break;
      } catch (error) {
        const status = Number(error?.status) || 0;
        this.noteError('create_failed', { status, api_code: error?.code ? String(error.code).slice(0, 60) : null, attempt });
        if (!CREATE_RETRY_STATUSES.has(status) || attempt === CREATE_ATTEMPTS || this.finished) {
          this.finish('create_failed');
          return;
        }
        await this.sleep(CREATE_RETRY_DELAY_MS * attempt);
      }
    }
    if (!this.sessionId) {
      this.noteError('create_returned_no_session');
      this.finish('create_failed');
      return;
    }
    this.createdAt = this.now();
    this.mark('session_created');
    this.later(Number(this.schedule.max_call_seconds || 300) * 1000, () => this.endCall('max_call_time'));
    this.openSideband();
  }

  openSideband() {
    const url = `${this.client.liveBase()}/${encodeURIComponent(this.sessionId)}/attach`;
    try {
      this.socket = this.createSocket(url, { Authorization: `Bearer ${this.apiKey}` });
    } catch (error) {
      this.noteError('sideband_failed', { type: error?.name || 'Error' });
      this.endCall('sideband_failed');
      return;
    }
    this.socket.addEventListener('open', () => {
      this.openedAt = this.now();
      this.mark('sideband_open');
    });
    this.socket.addEventListener('message', (message) => this.onMessage(message));
    this.socket.addEventListener('error', () => this.noteError('sideband_error'));
    this.socket.addEventListener('close', () => {
      if (this.finished) return;
      this.mark('sideband_closed');
      if (this.endedBy) return;
      this.endCall('sideband_closed');
    });
  }

  onMessage(message) {
    let event;
    try {
      event = JSON.parse(String(message?.data ?? ''));
    } catch {
      return;
    }
    if (event.event_id) {
      if (this.seenEventIds.has(event.event_id)) return;
      this.seenEventIds.add(event.event_id);
    }
    const type = String(event.type || 'unknown');
    this.eventCounts[type] = (this.eventCounts[type] || 0) + 1;
    switch (type) {
      case 'session.input_audio.append':
        if (typeof event.audio === 'string') {
          this.onInputAudioFrame(Buffer.from(event.audio, 'base64'));
        }
        break;
      case 'session.output_audio.delta':
        this.noteTimeline(event.end_ms);
        break;
      case 'session.input_transcript.delta':
        this.onAgentFragment(event);
        break;
      case 'session.output_transcript.delta':
        this.onTesterFragment(event);
        break;
      case 'transport.ringing':
        this.mark('ringing');
        break;
      case 'transport.answered':
        this.answeredAt = this.now();
        this.mark('answered');
        this.armFirstSpeech();
        this.armMediaCessationWatch();
        break;
      case 'transport.failed':
        this.noteError('transport_failed', { api_code: String(event.error?.code || '').slice(0, 60) || null, message: scrubText(String(event.error?.message || '')).slice(0, 200) });
        this.endCall('transport_failed');
        break;
      case 'transport.dtmf.sent':
        this.onDtmfSent(event);
        break;
      case 'transport.dtmf.received':
        this.dtmfReceived.push({ t: this.now(), digits: String(event.event ?? event.digits ?? event.dtmf ?? '').replace(/[^0-9*#A-D]/gi, '').slice(0, 32) });
        break;
      case 'session.output_audio.fixture.playing':
        this.onFixturePlaying();
        break;
      case 'session.output_audio.fixture.played':
        this.onFixturePlayed();
        break;
      case 'session.usage.updated':
        this.noteUsage(event.usage);
        break;
      case 'session.closed':
        this.noteUsage(event.usage);
        this.closeReason = String(event.reason || 'unknown');
        this.mark('session_closed', { reason: this.closeReason });
        if (!this.endedBy) this.endedBy = this.closeReason === 'remote_hangup' ? 'remote_hangup' : `session_${this.closeReason}`;
        this.later(CLOSED_SETTLE_MS, () => this.finish(this.endedBy));
        break;
      case 'error':
        this.onErrorEvent(event);
        break;
      default:
        break;
    }
  }

  /** Real-time RMS energy VAD on incoming AVA audio (fixes 1.5-2.0 s transcript lag). */
  onInputAudioFrame(pcm) {
    if (!pcm?.length) return;
    const now = this.now();
    this.vadFramesSeen += 1;
    this.lastInputAudioAt = now;
    const frameMs = Math.max(10, pcmDurationMs(pcm));
    const rmsDb = pcmFrameRmsDb(pcm);
    const speechThreshold = Math.max(VAD_MIN_SPEECH_THRESHOLD_DB, this.vadNoiseFloorDb + VAD_SPEECH_MARGIN_DB);

    if (rmsDb >= speechThreshold) {
      this.vadOnsetMs += frameMs;
      this.agentVadLastVoiceAt = now;
      this.cancelTimer(this.vadHangoverTimer);
      this.vadHangoverTimer = this.later(VAD_HANGOVER_MS, () => this.onAgentVadSilence());

      if (!this.agentVadActive && this.vadOnsetMs >= VAD_ONSET_MS) {
        this.agentVadActive = true;
        const startAt = Math.max(0, now - this.vadOnsetMs);
        const isNewTurn = this.agentVadLastTurnEndAt === null || (startAt - this.agentVadLastTurnEndAt) >= TURN_GAP_MS;
        if (isNewTurn) {
          this.agentVadTurnCount += 1;
          this.agentVadSpeechStartAt = startAt;
          this.onAgentVadTurnStarted(this.agentVadTurnCount, startAt);
        }
      }
    } else {
      if (!this.agentVadActive) {
        this.vadOnsetMs = 0;
        if (rmsDb > -115) {
          this.vadNoiseFloorDb = Math.max(
            VAD_MIN_NOISE_FLOOR_DB,
            Math.min(VAD_MAX_NOISE_FLOOR_DB, this.vadNoiseFloorDb * 0.96 + rmsDb * 0.04),
          );
        }
      }
    }
  }

  onAgentVadSilence() {
    if (!this.agentVadActive) return;
    this.agentVadActive = false;
    this.vadOnsetMs = 0;
    const endedAt = this.agentVadLastVoiceAt ?? this.now();
    this.agentVadLastTurnEndAt = endedAt;
    this.onAgentVadTurnEnded(this.agentVadTurnCount, endedAt);
  }

  onAgentVadTurnStarted(turnIndex, startLocal) {
    this.cancelTimer(this.firstSpeechTimer);
    this.mark('agent_vad_turn_start', { turn: turnIndex, start_local: startLocal });
    this.scheduleBargeInsForTurn(turnIndex, startLocal, 'vad');
  }

  onAgentVadTurnEnded(turnIndex, endLocal) {
    this.mark('agent_vad_turn_end', { turn: turnIndex, end_local: endLocal });
    this.maybeTriggerUnannouncedSilence(turnIndex, endLocal);
    this.maybeTriggerPlannedDtmf(turnIndex);
  }

  scheduleBargeInsForTurn(turnIndex, startLocal, source) {
    for (const [idx, bargeIn] of (this.schedule.barge_ins || []).entries()) {
      if (bargeIn.on_agent_turn !== turnIndex) continue;
      if (this.scheduledBargeIns.has(idx)) continue;
      this.scheduledBargeIns.add(idx);
      const delay = Math.max(0, startLocal + Number(bargeIn.after_ms || 0) - this.now());
      this.later(delay, () => this.fireBargeIn(bargeIn, turnIndex, startLocal, source));
    }
  }

  maybeTriggerUnannouncedSilence(turnIndex, endLocal) {
    if (this.inSilence || this.endOfTestAt !== null || this.endedBy) return;
    const planned = this.schedule.silences || [];
    if (this.silenceWindows.length >= planned.length) return;
    const next = planned[this.silenceWindows.length];
    if (!next?.unannounced) return;
    const targetTurn = Number.isInteger(next.on_agent_turn) ? next.on_agent_turn : 2;
    if (turnIndex < targetTurn) return;
    this.beginSilence(next, null, { trigger: 'unannounced_vad', startAt: endLocal });
  }

  maybeTriggerPlannedDtmf(turnIndex) {
    if (this.inSilence || this.endOfTestAt !== null || this.endedBy) return;
    if (this.brief?.dial?.enable_dtmf === false) return;
    const latestAgentText = this.agentTurns[this.agentTurns.length - 1]?.text || '';
    for (const [idx, item] of (this.schedule.dtmf || []).entries()) {
      if (this.scheduledDtmf.has(idx)) continue;
      const matchesTurn = Number.isInteger(item.on_agent_turn)
        ? turnIndex >= item.on_agent_turn
        : turnIndex >= 2 && DTMF_PROMPT_PATTERN.test(latestAgentText);
      if (!matchesTurn) continue;
      this.scheduledDtmf.add(idx);
      const delay = Math.max(0, Number(item.after_ms ?? 400));
      this.later(delay, () => {
        if (!this.endedBy && this.endOfTestAt === null) {
          this.sendDtmf(item.digits, { reason: item.when || `turn_${turnIndex}` }).catch(() => {});
        }
      });
    }
  }

  /**
   * Sends DTMF digits over the GPT-Live sideband WebSocket via transport.dtmf.send.
   * Resolves with the DTMF status record once transport.dtmf.sent or error arrives (bounded timeout).
   */
  sendDtmf(digits, { reason = null } = {}) {
    const clean = String(digits ?? '').replace(/[^0-9*#A-D]/gi, '').slice(0, 32);
    if (!clean) return Promise.resolve({ t: this.now(), digits: '', sent: false, error: 'invalid_digits' });
    const eventId = `dtmf_${this.dtmfSent.length + 1}_${crypto.randomBytes(4).toString('hex')}`;
    const record = { t: this.now(), digits: clean, reason, event_id: eventId, sent: false, ack_at: null, error: null };
    this.dtmfSent.push(record);
    this.mark('dtmf_send', { digits: clean, reason });

    // Testing harness: the Live API takes one key per event, in a field named `event` (vendor/voice-uat/README.md, edit 4).
    const keys = clean.split('');
    const keyId = (n) => (n === keys.length ? eventId : `${eventId}_k${n}`);
    const sent = this.send({ type: 'transport.dtmf.send', event: keys[0], event_id: keyId(1) });
    keys.slice(1).forEach((key, i) => this.later(300 * (i + 1), () => this.send({ type: 'transport.dtmf.send', event: key, event_id: keyId(i + 2) })));
    if (!sent) {
      record.error = 'socket_not_open';
      return Promise.resolve({ ...record });
    }

    return new Promise((resolve) => {
      const waiter = {
        record,
        resolve: (outcome) => {
          this.cancelTimer(waiter.timer);
          this.pendingDtmf.delete(eventId);
          const qIdx = this.pendingDtmfQueue.indexOf(waiter);
          if (qIdx >= 0) this.pendingDtmfQueue.splice(qIdx, 1);
          resolve(outcome);
        },
        timer: null,
      };
      waiter.timer = this.later(DTMF_ACK_TIMEOUT_MS, () => {
        record.error ||= 'dtmf_ack_timeout';
        waiter.resolve({ ...record });
      });
      this.pendingDtmf.set(eventId, waiter);
      this.pendingDtmfQueue.push(waiter);
    });
  }

  onDtmfSent(event) {
    const clientEventId = String(event.client_event_id || event.event_id || '');
    const waiter = (clientEventId && this.pendingDtmf.get(clientEventId)) || this.pendingDtmfQueue[0] || null;
    if (waiter) {
      waiter.record.sent = true;
      waiter.record.ack_at = this.now();
      this.mark('dtmf_sent', { digits: waiter.record.digits });
      waiter.resolve({ ...waiter.record });
    } else {
      this.mark('dtmf_sent', { digits: String(event.digits || '') });
    }
  }

  onErrorEvent(event) {
    const clientEventId = String(event.error?.client_event_id || event.client_event_id || '');
    const apiCode = String(event.error?.code || event.error?.type || '').slice(0, 60) || null;
    const errMsg = scrubText(String(event.error?.message || '')).slice(0, 200);
    this.noteError('live_error', { api_code: apiCode, message: errMsg, client_event: clientEventId.slice(0, 40) || null });
    if (this.pendingFixture && clientEventId === this.pendingFixture.event_id) {
      const record = this.pendingFixture;
      this.pendingFixture = null;
      record.fired = false;
      record.reason = 'fixture_rejected';
      this.testerTurns = this.testerTurns.filter((turn) => turn.record !== record);
    }
    const dtmfEventId = clientEventId.replace(/_k\d+$/, '');  // a key of a run fails its run (edit 4)
    if (dtmfEventId && this.pendingDtmf.has(dtmfEventId)) {
      const waiter = this.pendingDtmf.get(dtmfEventId);
      waiter.record.sent = false;
      waiter.record.error = apiCode || 'dtmf_rejected';
      waiter.resolve({ ...waiter.record });
    }
  }

  noteUsage(usage) {
    const seconds = Number(usage?.seconds);
    if (Number.isFinite(seconds) && seconds >= 0) this.liveSeconds = seconds;
  }

  // Live timestamps count from the session start; the smallest arrival lag seen maps them to local time.
  noteTimeline(endMs) {
    if (!Number.isFinite(endMs)) return;
    const candidate = this.now() - endMs;
    if (this.sessionOffset === null || candidate < this.sessionOffset) this.sessionOffset = candidate;
  }

  toLocal(sessionMs) {
    return this.sessionOffset === null || !Number.isFinite(sessionMs) ? null : sessionMs + this.sessionOffset;
  }

  onAgentFragment(event) {
    const start = Number(event.start_ms);
    const end = Number(event.end_ms);
    if (!Number.isFinite(start) || !Number.isFinite(end)) return;
    this.noteTimeline(end);
    let turn = this.agentTurns[this.agentTurns.length - 1];
    if (!turn || start - turn.endMs > TURN_GAP_MS) {
      turn = { index: this.agentTurns.length + 1, startMs: start, endMs: end, text: '' };
      this.agentTurns.push(turn);
      this.onAgentTurnStarted(turn);
    } else turn.endMs = Math.max(turn.endMs, end);
    turn.text += String(event.delta || '');
    this.armIdleWrapup();
    if (/\bescalation reached\b/i.test(turn.text)) this.escalationHeard = true;
    if (this.avaCloseDetectedAt === null && this.platformEndPatterns.some((pattern) => pattern.test(turn.text))) {
      this.avaCloseDetectedAt = this.now();
      this.mark('ava_close_phrase_heard', { turn: turn.index });
    }
    if (this.endOfTestAt === null && this.endPattern.test(turn.text)) this.onEndOfTest();

    // Fallback trigger for unannounced silence / DTMF when no input_audio.append frames exist (e.g. mock tests)
    if (this.vadFramesSeen === 0) {
      this.cancelTimer(this.transcriptTurnEndTimer);
      this.transcriptTurnEndTimer = this.later(TURN_GAP_MS, () => {
        this.maybeTriggerUnannouncedSilence(turn.index, this.now());
        this.maybeTriggerPlannedDtmf(turn.index);
      });
    }
  }

  onAgentTurnStarted(turn) {
    this.cancelTimer(this.firstSpeechTimer);
    this.mark('agent_turn', { turn: turn.index });
    // Fallback barge-in scheduling if real-time VAD has not already scheduled this turn (e.g. mock tests without PCM frames).
    const startLocal = this.toLocal(turn.startMs) ?? this.now();
    this.scheduleBargeInsForTurn(turn.index, startLocal, 'transcript_fallback');
  }

  fireBargeIn(bargeIn, turnIndex, startLocal, triggerSource) {
    const now = this.now();
    const record = {
      on_agent_turn: bargeIn.on_agent_turn,
      planned_after_ms: bargeIn.after_ms,
      actual_after_ms: Number.isFinite(startLocal) ? Math.max(0, now - startLocal) : null,
      trigger_source: triggerSource,
      mode: bargeIn.mode === 'native' ? 'native' : 'fixture',
      line: bargeIn.line,
      t: now,
      fired: false,
      reason: null,
    };

    let stillTalking;
    if (this.vadFramesSeen > 0) {
      // Real-time RMS energy VAD ground truth (no 1.5-2.0 s transcript clock drift!).
      stillTalking = this.agentVadActive || (this.agentVadLastVoiceAt !== null && (now - this.agentVadLastVoiceAt) <= AGENT_SPEAKING_TAIL_MS);
    } else {
      const turn = this.agentTurns.find((t) => t.index === turnIndex) || this.agentTurns[this.agentTurns.length - 1];
      const latest = this.agentTurns[this.agentTurns.length - 1] === turn;
      const lastLocal = turn ? this.toLocal(turn.endMs) : null;
      stillTalking = Boolean(latest && lastLocal !== null && (now - lastLocal) <= AGENT_SPEAKING_TAIL_MS);
    }

    if (!stillTalking) {
      record.reason = 'agent_already_stopped';
    } else if (this.inSilence || this.endOfTestAt !== null || this.endedBy || this.pendingFixture) {
      record.reason = 'not_applicable_now';
    } else if (record.mode === 'native') {
      // Native full-duplex barge-in: gpt-live-1.1 interrupts organically in 100% identical caller voice.
      record.fired = true;
      this.send({
        type: 'session.commentary.append',
        delegation_id: null,
        content: `Interrupt the agent right now mid-sentence in your own natural voice, cutting in with: "${bargeIn.line}". Say it immediately without waiting for the agent to finish.`,
      });
    } else {
      const pcm = this.fixtures.get(bargeIn.line);
      if (!pcm?.length) {
        record.reason = 'fixture_missing';
      } else {
        record.fired = true;
        record.fixture_ms = pcmDurationMs(pcm);
        record.line_end_estimate = record.t + record.fixture_ms + 400;
        record.event_id = `barge_in_${this.bargeIns.length + 1}`;
        this.pendingFixture = record;
        this.send({ type: 'session.output_audio.fixture.play', audio: pcm.toString('base64'), event_id: record.event_id });
        this.testerTurns.push({
          kind: 'barge_in',
          local: true,
          start: record.t,
          end: record.line_end_estimate,
          end_source: 'fixture_estimate',
          text: bargeIn.line,
          record,
        });
      }
    }

    this.bargeIns.push(record);
    this.mark(record.fired ? 'barge_in_fired' : 'barge_in_skipped', { turn: bargeIn.on_agent_turn, mode: record.mode, source: triggerSource, reason: record.reason });
  }

  onFixturePlaying() {
    const record = this.pendingFixture;
    if (!record) return;
    record.playing_at = this.now();
    const turn = this.testerTurns.find((candidate) => candidate.record === record);
    if (turn) {
      turn.start = record.playing_at;
      turn.end = record.playing_at + record.fixture_ms;
      record.line_end_estimate = turn.end;
    }
  }

  onFixturePlayed() {
    const record = this.pendingFixture;
    if (!record) return;
    this.pendingFixture = null;
    record.played_at = this.now();
    record.line_end_estimate = record.played_at;
    const turn = this.testerTurns.find((candidate) => candidate.record === record);
    if (turn) {
      turn.end = record.played_at;
      turn.end_source = 'fixture_event';
    }
    this.armIdleWrapup();
    this.send({
      type: 'session.instructions.append',
      delegation_id: null,
      content: `You (the caller) just cut in while the agent was talking and said: "${record.line}". That is already said: do not repeat it. Let the agent respond, then continue the call naturally.`,
    });
  }

  onTesterFragment(event) {
    const start = Number(event.start_ms);
    const end = Number(event.end_ms);
    if (!Number.isFinite(start) || !Number.isFinite(end)) return;
    this.noteTimeline(end);
    this.cancelTimer(this.firstSpeechTimer);
    if (!this.agentTurns.length && this.agentVadTurnCount === 0) this.testerOpenedFirst = true;
    let turn = [...this.testerTurns].reverse().find((candidate) => !candidate.local);
    if (!turn || start - turn.endMs > TURN_GAP_MS) {
      turn = { kind: 'speech', startMs: start, endMs: end, text: '' };
      this.testerTurns.push(turn);
      if (this.inSilence && this.currentSilence && this.currentSilence.tester_spoke_at === undefined) this.currentSilence.tester_spoke_at = this.now();
    } else turn.endMs = Math.max(turn.endMs, end);
    turn.text += String(event.delta || '');
    this.armIdleWrapup();
    this.cancelTimer(this.testerSettleTimer);
    this.testerSettleTimer = this.later(TESTER_TURN_SETTLE_MS, () => this.onTesterTurnSettled(turn));
  }

  onTesterTurnSettled(turn) {
    if (turn.cueChecked || this.inSilence || this.endOfTestAt !== null || this.endedBy || !this.silenceCue) return;
    const planned = this.schedule.silences || [];
    if (this.silenceWindows.length >= planned.length) return;
    const next = planned[this.silenceWindows.length];
    if (next?.unannounced) return;
    turn.cueChecked = true;
    if (this.silenceCue.test(turn.text)) this.beginSilence(next, turn, { trigger: 'caller_cue' });
  }

  beginSilence(planned, turn, { trigger = 'caller_cue', startAt = null } = {}) {
    const seconds = Math.min(60, Math.max(1, Number(planned?.seconds) || 8));
    const start = startAt !== null
      ? startAt
      : turn
        ? Math.min(this.now(), this.toLocal(turn.endMs) ?? this.now())
        : this.now();
    const window = { start, end: null, seconds, agent_spoke_at: null, trigger };
    this.inSilence = true;
    this.currentSilence = window;
    this.silenceWindows.push(window);
    this.mark('silence_started', { seconds, trigger });
    this.cancelTimer(this.idleTimer);
    this.send({
      type: 'session.thinking.append',
      delegation_id: null,
      content: 'You are in your planned pause. Stay completely silent, whatever the agent says, until a note tells you the pause is over.',
    });
    this.later(start + seconds * 1000 - this.now(), () => {
      this.inSilence = false;
      this.currentSilence = null;
      window.end = this.now();
      this.mark('silence_ended');
      if (this.endOfTestAt === null && !this.endedBy) {
        this.send({
          type: 'session.commentary.append',
          delegation_id: null,
          content: 'Your planned pause is over: you are back on the line. Carry on naturally from where the conversation is now, and respond to what the agent last said, if anything.',
        });
      }
      this.armIdleWrapup();
    });
  }

  armFirstSpeech() {
    const waitMs = Number(this.schedule.first_speech_timeout_ms || 0);
    if (!waitMs) return;
    this.firstSpeechTimer = this.later(waitMs, () => {
      if (this.agentTurns.length || this.agentVadTurnCount > 0 || this.testerTurns.length || this.endedBy) return;
      this.mark('first_speech_nudge');
      this.send({ type: 'session.commentary.append', delegation_id: null, content: 'Nobody has spoken yet. Start the call with your opening line now.' });
    });
  }

  /**
   * Monitors incoming media/RTP frames so hangup fires promptly when Genesys drops RTP media
   * after closing the call (without waiting 14-30 s for idle_wrapup_ms), while keeping
   * "End of test." detection as a reliable failsafe.
   */
  armMediaCessationWatch() {
    const mediaCessationMs = Math.max(1500, Number(this.schedule.media_cessation_ms ?? 3500));
    const postCloseSilenceMs = Math.max(1000, Number(this.schedule.post_close_silence_ms ?? 2500));
    if (this.mediaWatchTimer) clearInterval(this.mediaWatchTimer);
    this.mediaWatchTimer = setInterval(() => {
      if (this.finished || this.endedBy || this.endOfTestAt !== null || this.inSilence || this.pendingFixture) return;
      const now = this.now();
      const hasExchanged = this.agentTurns.length >= 1 || this.agentVadTurnCount >= 1;
      if (!hasExchanged) return;

      // Case 1: Incoming RTP frames (session.input_audio.append) stopped arriving altogether.
      if (this.vadFramesSeen >= MIN_MEDIA_FRAMES_FOR_CESSATION && this.lastInputAudioAt !== null) {
        const silentRtpMs = now - this.lastInputAudioAt;
        if (silentRtpMs >= mediaCessationMs) {
          this.mark('media_cessation_detected', { silent_rtp_ms: silentRtpMs });
          this.endCall('media_cessation');
          return;
        }
      }

      // Case 2: AVA spoke a configured platform close phrase and incoming audio stays quiet.
      if (this.avaCloseDetectedAt !== null && !this.agentVadActive) {
        const quietSince = Math.max(this.avaCloseDetectedAt, this.agentVadLastVoiceAt ?? this.avaCloseDetectedAt);
        if ((now - quietSince) >= postCloseSilenceMs) {
          this.mark('ava_closed_silence_detected', { quiet_ms: now - quietSince });
          this.endCall('ava_closed_silence');
        }
      }
    }, MEDIA_WATCH_INTERVAL_MS);
  }

  // Fallback wrap-up if the line sits quiet without RTP drop or "End of test."
  armIdleWrapup() {
    const idleMs = Number(this.schedule.idle_wrapup_ms || 0);
    if (!idleMs) return;
    this.cancelTimer(this.idleTimer);
    this.idleTimer = this.later(idleMs, () => {
      if (this.inSilence || this.endedBy || this.endOfTestAt !== null || this.pendingFixture) return;
      if (!this.agentTurns.length || !this.testerTurns.some((turn) => !turn.local)) return;
      this.mark('line_idle', { idle_ms: idleMs });
      this.endCall('line_idle');
    });
  }

  onEndOfTest() {
    this.endOfTestAt = this.now();
    this.mark('end_of_test_heard');
    this.cancelTimer(this.idleTimer);
    const holdMs = this.escalationHeard ? Number(this.schedule.escalation_hold_ms || 0) : 0;
    this.later(Number(this.schedule.post_end_hangup_ms ?? 2500) + holdMs, () => this.endCall('end_of_test'));
  }

  async endCall(reason) {
    if (this.endedBy || this.finished) return;
    this.endedBy = reason;
    this.mark('hangup_requested', { reason });
    if (this.sessionId) {
      try {
        await this.client.hangupLiveSession(this.sessionId);
        this.hangupResult = 'ok';
      } catch (error) {
        this.hangupResult = `failed:${error?.status || error?.name || 'error'}`;
      }
    }
    this.later(this.closeReason ? CLOSED_SETTLE_MS : CLOSE_WAIT_MS, () => this.finish(reason));
  }

  abort(reason) {
    if (this.finished) return;
    if (!this.sessionId) {
      this.finish(reason);
      return;
    }
    this.endCall(reason);
  }

  transcript(offset) {
    const agent = this.agentTurns.map((turn) => ({
      speaker: 'agent',
      start: turn.startMs + offset,
      end: turn.endMs + offset,
      text: scrubText(turn.text.trim()).slice(0, 4000),
      approx: false,
      turn: turn.index,
    }));
    const tester = this.testerTurns.map((turn) => (turn.local
      ? { speaker: 'tester', start: turn.start, end: turn.end, text: turn.text, kind: 'barge_in', end_source: turn.end_source, interrupted: false }
      : { speaker: 'tester', start: turn.startMs + offset, end: turn.endMs + offset, text: scrubText(turn.text.trim()).slice(0, 2000), kind: 'speech', end_source: 'live_timeline', interrupted: false }));
    return [...agent, ...tester].sort((left, right) => left.start - right.start);
  }

  finish(reason) {
    if (this.finished) return;
    this.finished = true;
    if (this.mediaWatchTimer) {
      clearInterval(this.mediaWatchTimer);
      this.mediaWatchTimer = null;
    }
    for (const handle of this.timers) clearTimeout(handle);
    this.timers.clear();
    for (const waiter of [...this.pendingDtmfQueue]) {
      waiter.record.error ||= 'session_finished';
      waiter.resolve({ ...waiter.record });
    }
    this.endedBy = this.endedBy || reason;
    try {
      this.socket?.close();
    } catch {
      // already closed
    }
    this.offsetMs = this.sessionOffset ?? this.answeredAt ?? 0;
    const transcript = this.transcript(this.offsetMs);
    const agent = transcript.filter((turn) => turn.speaker === 'agent');
    const callerSpeech = transcript.filter((turn) => turn.speaker === 'tester' && turn.kind !== 'barge_in');
    const overlaps = agent
      .filter((turn) => callerSpeech.some((caller) => caller.start < turn.start && caller.end - OVERLAP_MARGIN_MS > turn.start))
      .map((turn) => ({ t: turn.start, agent_turn: turn.turn }));
    for (const window of this.silenceWindows) {
      const spoke = agent.find((turn) => turn.start >= window.start - 250);
      window.agent_spoke_at = spoke ? spoke.start : null;
    }
    this.result = {
      call_id: this.sessionId,
      openai_session_id: this.sessionId,
      round_id: this.brief.round_id,
      slot_id: this.brief.slot_id,
      uat_id: this.brief.uat_id,
      attempt: this.brief.attempt,
      test_number: this.brief.test_number,
      started_at: this.startedAtIso,
      join_latency_ms: this.openedAt !== null && this.createdAt !== null ? this.openedAt - this.createdAt : null,
      accept_latency_ms: this.answeredAt,
      duration_ms: this.now(),
      ended_by: this.endedBy,
      hangup_result: this.hangupResult,
      tester: {
        vendor: this.brief.tester?.vendor || 'openai',
        model: this.brief.tester?.model || this.brief.session?.model,
        call_direction: 'dial_in',
        sends_dtmf: Boolean(this.brief.tester?.sends_dtmf),
        judge_engine: this.brief.tester?.judge_engine || 'realtime-mini-tiered',
        listener_model: this.brief.tester?.listener_model || null,
      },
      tester_voice: this.brief.tester?.voice || null,
      usage: this.liveSeconds !== null ? { live_seconds: this.liveSeconds } : null,
      tester_opened_first: this.testerOpenedFirst,
      escalation_heard: this.escalationHeard,
      end_of_test_at_ms: this.endOfTestAt,
      evaluation: null,
      evaluation_source: null,
      judging_deferred: true,
      transcript,
      barge_ins: this.bargeIns.map(({ event_id: _eventId, ...record }) => record),
      silence_windows: this.silenceWindows,
      overlaps,
      dtmf_sent: this.dtmfSent.map(({ event_id: _eventId, ...record }) => record),
      dtmf_received: this.dtmfReceived,
      tool_calls: [],
      errors: this.errors,
      timeline: this.timeline,
      event_counts: this.eventCounts,
      vad_summary: {
        frames_seen: this.vadFramesSeen,
        agent_turns_detected: this.agentVadTurnCount,
        noise_floor_db: Number(this.vadNoiseFloorDb.toFixed(1)),
      },
      audio_format: { type: 'audio/pcm', rate: 24000 },
      timing_source: 'live_timeline',
      dial_in: {
        destination: this.brief.dial?.destination || null,
        caller_number: this.brief.dial?.caller_number || null,
        store: this.brief.session?.store !== false,
        close_reason: this.closeReason,
        answered: this.answeredAt !== null,
      },
    };
    const plannedSilences = (this.schedule.silences || []).length;
    if (this.answeredAt !== null && this.silenceWindows.length < plannedSilences) {
      this.noteError('silence_not_triggered', { planned: plannedSilences, started: this.silenceWindows.length });
    }
    this.resolveCall?.(this.result);
  }

  /**
   * Post-call finalize hook: judging now runs at round-close (unified-audio-judge.js) once Genesys
   * telemetry & recordings are available. When store: true, fetches OpenAI's server-side L/R stereo
   * WAV via GET /v1/live/sessions/{id}/content and saves it to recordings/<slot>.live-stereo.wav.
   */
  async evaluate(result = this.result, { roundDir = this.roundDir, saveStereo = true } = {}) {
    if (!result) return result;
    result.judging_deferred = true;
    const storeEnabled = this.brief?.session?.store !== false;
    if (storeEnabled && this.sessionId && typeof this.client?.downloadLiveSessionContent === 'function') {
      try {
        const stereoWav = await this.client.downloadLiveSessionContent(this.sessionId);
        if (stereoWav?.length) {
          result.live_stereo_bytes = stereoWav.length;
          if (saveStereo && roundDir) {
            const recDir = path.join(roundDir, 'recordings');
            fs.mkdirSync(recDir, { recursive: true });
            const outPath = path.join(recDir, `${this.brief.slot_id}.live-stereo.wav`);
            fs.writeFileSync(outPath, stereoWav);
            result.live_stereo_wav = path.relative(roundDir, outPath);
          }
        }
      } catch (error) {
        result.live_stereo_error = scrubText(`${error?.code || error?.status || error?.name || 'download_failed'}`).slice(0, 120);
      }
    }
    return result;
  }
}

module.exports = { LiveCallSession, cuePattern, pcmFrameRmsDb };
