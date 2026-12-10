'use strict';

// Surgical 1-call smoke probes for verifying OpenAI GPT-Live + Unified Audio Judge capabilities:
//   1. stereo-content     — POST /v1/live/sessions (store: true) -> GET /v1/live/sessions/{id}/content 2ch WAV check
//   2. dtmf               — GPT-Live sideband transport.dtmf.send -> transport.dtmf.sent ack check
//   3. judge-calibration  — Unified audio judge (Arch D2/D3) schema & dynamic cost calibration check
// Defaults strictly to dryRun: true unless live: true or dryRun: false is explicitly passed.

const fs = require('node:fs');
const path = require('node:path');
const { LiveCallSession } = require('./live-call-session');
const { OpenAiClient } = require('./openai-client');
const { loadOpenAiSecrets, resolveJudgeConfig } = require('./openai-config');
const { dialInSettings } = require('./dial-in');
const { SafeError, printLine, scrubText } = require('./scrub');
const { listRoundIds, loadConfig, numberBlock, readJsonIfExists } = require('./suite');
const { judgeSlot, validateUnifiedVerdict } = require('./unified-audio-judge');
const { GPT_LIVE_USD_PER_MINUTE, testerOf } = require('./vendors');

const PROBES = Object.freeze(['stereo-content', 'dtmf', 'judge-calibration']);

const PROBE_ESTIMATED_COST_USD = Object.freeze({
  'stereo-content': 0.025,
  dtmf: 0.025,
  'judge-calibration': 0.015,
});

function parseProbes(raw) {
  if (!raw || (Array.isArray(raw) && !raw.length)) return [...PROBES];
  const list = Array.isArray(raw) ? raw : String(raw).split(',');
  const cleaned = [...new Set(list.map((p) => String(p || '').trim().toLowerCase()).filter(Boolean))];
  if (!cleaned.length) return [...PROBES];
  const unknown = cleaned.filter((p) => !PROBES.includes(p));
  if (unknown.length) {
    throw new SafeError(`Unknown smoke-check probe(s): ${unknown.join(', ')}. Allowed: ${PROBES.join(', ')}.`, 'PROBE_UNKNOWN');
  }
  return cleaned;
}

/** Lightweight RIFF/WAVE header inspector (zero external dependencies) for stereo-content verification. */
function inspectWavHeader(buffer) {
  if (!Buffer.isBuffer(buffer) || buffer.length < 44) {
    return { valid: false, error: 'buffer_too_small' };
  }
  const riff = buffer.toString('ascii', 0, 4);
  const wave = buffer.toString('ascii', 8, 12);
  if (riff !== 'RIFF' || wave !== 'WAVE') {
    return { valid: false, error: `unexpected_header:${riff}/${wave}` };
  }
  let offset = 12;
  let audioFormat = null;
  let channels = null;
  let sampleRate = null;
  let bitsPerSample = null;
  let dataBytes = 0;
  while (offset + 8 <= buffer.length) {
    const id = buffer.toString('ascii', offset, offset + 4);
    const size = buffer.readUInt32LE(offset + 4);
    if (id === 'fmt ' && offset + 24 <= buffer.length) {
      audioFormat = buffer.readUInt16LE(offset + 8);
      channels = buffer.readUInt16LE(offset + 10);
      sampleRate = buffer.readUInt32LE(offset + 12);
      bitsPerSample = buffer.readUInt16LE(offset + 22);
    } else if (id === 'data') {
      dataBytes = Math.min(size, buffer.length - (offset + 8));
      break;
    }
    offset += 8 + size + (size % 2);
  }
  const bytesPerSample = bitsPerSample ? bitsPerSample / 8 : 2;
  const durationMs = channels && sampleRate && bytesPerSample
    ? Math.round((dataBytes / (channels * bytesPerSample * sampleRate)) * 1000)
    : null;
  return {
    valid: Boolean(channels && sampleRate && dataBytes > 0),
    audio_format: audioFormat,
    channels,
    sample_rate: sampleRate,
    bits_per_sample: bitsPerSample,
    data_bytes: dataBytes,
    duration_ms: durationMs,
    is_stereo: channels === 2,
  };
}

/** Generates a tiny 3-second 8 kHz G.711 mu-law calibration audio buffer (for judge-calibration when no round audio exists). */
function generateCalibrationMuLaw(durationSeconds = 3) {
  const sampleRate = 8000;
  const totalSamples = Math.max(8000, Math.round(durationSeconds * sampleRate));
  const buf = Buffer.alloc(totalSamples, 0xff); // 0xff is silence in G.711 mu-law
  // Insert two subtle 440 Hz tone bursts so the audio buffer has non-zero energy.
  const linearToMulaw = (sample) => {
    const BIAS = 0x84;
    const CLIP = 32635;
    let sign = 0;
    let s = sample;
    if (s < 0) {
      sign = 0x80;
      s = -s;
    }
    if (s > CLIP) s = CLIP;
    s += BIAS;
    let exponent = 7;
    for (let expMask = 0x4000; (s & expMask) === 0 && exponent > 0; exponent -= 1, expMask >>= 1) {
      // find exponent
    }
    const mantissa = (s >> (exponent + 3)) & 0x0f;
    return (~(sign | (exponent << 4) | mantissa)) & 0xff;
  };
  for (let i = 2000; i < Math.min(totalSamples, 10000); i += 1) {
    const pcm = Math.round(Math.sin((2 * Math.PI * 440 * i) / sampleRate) * 4000);
    buf[i] = linearToMulaw(pcm);
  }
  return buf;
}

/** Generates a tiny 3-second 8 kHz mono PCM16 WAV buffer (for audio-rest judge-calibration). */
function generateCalibrationWav(durationSeconds = 3) {
  const sampleRate = 8000;
  const totalSamples = Math.max(8000, Math.round(durationSeconds * sampleRate));
  const dataBytes = totalSamples * 2;
  const wav = Buffer.alloc(44 + dataBytes);
  wav.write('RIFF', 0, 4, 'ascii');
  wav.writeUInt32LE(36 + dataBytes, 4);
  wav.write('WAVE', 8, 4, 'ascii');
  wav.write('fmt ', 12, 4, 'ascii');
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20); // PCM16
  wav.writeUInt16LE(1, 22); // mono
  wav.writeUInt32LE(sampleRate, 24);
  wav.writeUInt32LE(sampleRate * 2, 28);
  wav.writeUInt16LE(2, 32);
  wav.writeUInt16LE(16, 34);
  wav.write('data', 36, 4, 'ascii');
  wav.writeUInt32LE(dataBytes, 40);
  for (let i = 2000; i < Math.min(totalSamples, 10000); i += 1) {
    const pcm = Math.round(Math.sin((2 * Math.PI * 440 * i) / sampleRate) * 4000);
    wav.writeInt16LE(pcm, 44 + i * 2);
  }
  return wav;
}

function buildProbeBrief({ config, probeName, instructions, maxSeconds = 30, dtmfDigits = null }) {
  const tester = testerOf(config);
  const dialIn = dialInSettings(config);
  const numbers = numberBlock(config);
  return {
    schema_version: 3,
    round_id: 'SMOKE',
    slot_id: `SMOKE-${probeName}`,
    uat_id: `SMOKE-${probeName}`,
    attempt: 1,
    test_number: numbers[0],
    persona_name: 'Smoke Probe Caller',
    tester: {
      vendor: 'openai',
      model: tester.model,
      voice: tester.default_voice || 'marin',
      call_direction: 'dial_in',
      sends_dtmf: tester.sends_dtmf,
    },
    session: {
      model: tester.model,
      instructions,
      audio: { output: { voice: tester.default_voice || 'marin' } },
      store: true,
      idle_timeout_s: 15,
    },
    dial: {
      destination: dialIn.number,
      caller_number: numbers[0],
      store: true,
      enable_dtmf: tester.sends_dtmf,
    },
    schedule: {
      barge_ins: [],
      silences: [],
      dtmf: dtmfDigits ? [{ digits: dtmfDigits, on_agent_turn: 1, after_ms: 400, when: 'smoke dtmf probe' }] : [],
      first_speech_timeout_ms: 6000,
      max_call_seconds: maxSeconds,
      idle_wrapup_ms: 8000,
      media_cessation_ms: 3000,
      post_close_silence_ms: 2000,
      post_end_hangup_ms: 1000,
      end_pattern: 'end of test',
      platform_end_phrases: [],
    },
  };
}

function findLatestRoundAudioSlot(voiceDir) {
  if (!voiceDir) return null;
  const roundIds = listRoundIds(voiceDir).reverse();
  for (const roundId of roundIds) {
    const roundDir = path.join(voiceDir, 'rounds', roundId);
    const plan = readJsonIfExists(path.join(roundDir, 'plan.json'));
    for (const slot of plan?.slots || []) {
      const hasStereo = fs.existsSync(path.join(roundDir, 'audio', 'genesys', `${slot.slot_id}.stereo.wav`))
        || fs.existsSync(path.join(roundDir, 'audio', 'genesys', `${slot.slot_id}.wav`))
        || fs.existsSync(path.join(roundDir, 'recordings', `${slot.slot_id}.live-stereo.wav`));
      if (hasStereo && fs.existsSync(path.join(roundDir, 'calls', `${slot.slot_id}.json`))) {
        return { roundId, roundDir, slotId: slot.slot_id, uatId: slot.uat_id };
      }
    }
  }
  return null;
}

async function runStereoContentProbe({ config, isLive, openaiClient, apiKey, createSocket, sleep }) {
  let dialIn = null;
  let numbers = null;
  try {
    dialIn = dialInSettings(config);
    numbers = numberBlock(config);
  } catch (error) {
    return {
      probe: 'stereo-content',
      status: isLive ? 'fail' : 'skipped',
      estimated_cost_usd: PROBE_ESTIMATED_COST_USD['stereo-content'],
      actual_cost_usd: 0,
      summary: `Dial-in configuration incomplete: ${error.message}`,
      details: { config_ready: false },
      error: error.code || 'DIAL_IN_CONFIG',
    };
  }
  const tester = testerOf(config);
  const planDetails = {
    model: tester.model,
    provider_url: dialIn.providerUrl,
    destination: dialIn.number,
    caller_number: numbers[0],
    store: true,
    endpoint: 'GET /v1/live/sessions/{id}/content',
    expected: 'RIFF/WAVE 2-channel stereo WAV with non-zero audio duration',
  };
  if (!isLive) {
    return {
      probe: 'stereo-content',
      status: 'planned',
      estimated_cost_usd: PROBE_ESTIMATED_COST_USD['stereo-content'],
      actual_cost_usd: 0,
      summary: `Dry-run: would place 1 short ${tester.model} dial-in call (store: true) to ${dialIn.number} and verify GET /v1/live/sessions/{id}/content returns a 2-channel stereo WAV.`,
      details: planDetails,
    };
  }

  const brief = buildProbeBrief({
    config,
    probeName: 'stereo-content',
    instructions: 'You are a brief test caller. Wait for the greeting, say "Hello, thanks, goodbye" once, then stay silent.',
    maxSeconds: 25,
  });
  const session = new LiveCallSession({
    brief,
    client: openaiClient,
    apiKey,
    providerUrl: dialIn.providerUrl,
    createSocket,
    sleep,
  });
  const result = await session.run();
  const actualCost = Number((((Number(result?.usage?.live_seconds) || 0) / 60) * GPT_LIVE_USD_PER_MINUTE).toFixed(4));
  if (!result?.dial_in?.answered || !result?.call_id) {
    return {
      probe: 'stereo-content',
      status: 'fail',
      estimated_cost_usd: PROBE_ESTIMATED_COST_USD['stereo-content'],
      actual_cost_usd: actualCost,
      summary: `Probe call did not answer (ended_by=${result?.ended_by || 'unknown'}).`,
      details: { ...planDetails, session_id: result?.call_id || null, ended_by: result?.ended_by || null, errors: result?.errors || [] },
      error: 'probe_call_not_answered',
    };
  }
  try {
    const wavBuf = await openaiClient.downloadLiveSessionContent(result.call_id);
    const header = inspectWavHeader(wavBuf);
    const ok = header.valid && header.is_stereo;
    return {
      probe: 'stereo-content',
      status: ok ? 'pass' : 'fail',
      estimated_cost_usd: PROBE_ESTIMATED_COST_USD['stereo-content'],
      actual_cost_usd: actualCost,
      summary: ok
        ? `Stereo content verified: ${header.channels}ch ${header.sample_rate} Hz WAV (${header.duration_ms} ms, ${wavBuf.length} bytes).`
        : `Downloaded content was not a valid 2-channel stereo WAV (${header.error || `channels=${header.channels}`}).`,
      details: { ...planDetails, session_id: result.call_id, bytes: wavBuf.length, wav: header },
      ...(ok ? {} : { error: header.error || 'not_stereo_wav' }),
    };
  } catch (error) {
    return {
      probe: 'stereo-content',
      status: 'fail',
      estimated_cost_usd: PROBE_ESTIMATED_COST_USD['stereo-content'],
      actual_cost_usd: actualCost,
      summary: `GET /v1/live/sessions/{id}/content failed (${error?.status || error?.code || error?.name || 'error'}).`,
      details: { ...planDetails, session_id: result.call_id },
      error: scrubText(error?.message || error?.code || 'content_download_failed').slice(0, 160),
    };
  }
}

async function runDtmfProbe({ config, isLive, openaiClient, apiKey, createSocket, sleep }) {
  let dialIn = null;
  let numbers = null;
  try {
    dialIn = dialInSettings(config);
    numbers = numberBlock(config);
  } catch (error) {
    return {
      probe: 'dtmf',
      status: isLive ? 'fail' : 'skipped',
      estimated_cost_usd: PROBE_ESTIMATED_COST_USD.dtmf,
      actual_cost_usd: 0,
      summary: `Dial-in configuration incomplete: ${error.message}`,
      details: { config_ready: false },
      error: error.code || 'DIAL_IN_CONFIG',
    };
  }
  const tester = testerOf(config);
  const digits = '123#';
  const planDetails = {
    model: tester.model,
    sends_dtmf: tester.sends_dtmf,
    provider_url: dialIn.providerUrl,
    destination: dialIn.number,
    caller_number: numbers[0],
    digits,
    sideband_event: 'transport.dtmf.send -> transport.dtmf.sent',
  };
  if (!tester.sends_dtmf) {
    return {
      probe: 'dtmf',
      status: 'skipped',
      estimated_cost_usd: 0,
      actual_cost_usd: 0,
      summary: `DTMF is disabled for ${tester.model} (set config.openai.dial_in.enable_dtmf: true on gpt-live-1.1).`,
      details: planDetails,
    };
  }
  if (!isLive) {
    return {
      probe: 'dtmf',
      status: 'planned',
      estimated_cost_usd: PROBE_ESTIMATED_COST_USD.dtmf,
      actual_cost_usd: 0,
      summary: `Dry-run: would place 1 short ${tester.model} call to ${dialIn.number}, send "${digits}" via transport.dtmf.send, and verify transport.dtmf.sent acknowledgement.`,
      details: planDetails,
    };
  }

  const brief = buildProbeBrief({
    config,
    probeName: 'dtmf',
    instructions: 'You are a brief keypad test caller. Wait silently while keypad tones are sent, then stay silent until the call ends.',
    maxSeconds: 25,
    dtmfDigits: digits,
  });
  const session = new LiveCallSession({
    brief,
    client: openaiClient,
    apiKey,
    providerUrl: dialIn.providerUrl,
    createSocket,
    sleep,
  });
  const result = await session.run();
  const actualCost = Number((((Number(result?.usage?.live_seconds) || 0) / 60) * GPT_LIVE_USD_PER_MINUTE).toFixed(4));
  const dtmfRecords = result?.dtmf_sent || [];
  const acked = dtmfRecords.some((rec) => rec.sent === true && rec.digits === digits);
  return {
    probe: 'dtmf',
    status: result?.dial_in?.answered && acked ? 'pass' : 'fail',
    estimated_cost_usd: PROBE_ESTIMATED_COST_USD.dtmf,
    actual_cost_usd: actualCost,
    summary: result?.dial_in?.answered && acked
      ? `DTMF "${digits}" acknowledged via transport.dtmf.sent on session ${result.call_id}.`
      : `DTMF probe did not confirm "${digits}" (answered=${Boolean(result?.dial_in?.answered)}, records=${dtmfRecords.length}).`,
    details: { ...planDetails, session_id: result?.call_id || null, dtmf_sent: dtmfRecords, errors: result?.errors || [] },
    ...(result?.dial_in?.answered && acked ? {} : { error: dtmfRecords[0]?.error || 'dtmf_not_acknowledged' }),
  };
}

async function runJudgeCalibrationProbe({ config, voiceDir, isLive, openaiClient, apiKey, baseUrl, createSocket, sleep }) {
  const judgeCfg = resolveJudgeConfig(config);
  const latestSlot = findLatestRoundAudioSlot(voiceDir);
  const planDetails = {
    engine: judgeCfg.engine,
    primary_model: judgeCfg.primary_model,
    escalation_model: judgeCfg.escalation_model,
    rest_model: judgeCfg.rest_model,
    trim_silence: judgeCfg.trim_silence,
    audio_source: latestSlot ? `existing_slot:${latestSlot.roundId}/${latestSlot.slotId}` : 'synthetic_3s_calibration_pcmu',
    checks: ['tool_call_forced', 'validateUnifiedVerdict', '8_voice_scores_1_to_5', 'canonical_verdict_enum', 'dynamic_cost_usd'],
  };

  if (!isLive) {
    return {
      probe: 'judge-calibration',
      status: 'planned',
      estimated_cost_usd: PROBE_ESTIMATED_COST_USD['judge-calibration'],
      actual_cost_usd: 0,
      summary: `Dry-run: would run unified-audio-judge (${judgeCfg.engine}: ${judgeCfg.primary_model}) against ${planDetails.audio_source} (without modifying round files) and verify schema + dynamic cost.`,
      details: planDetails,
    };
  }

  let outcome;
  let calibrationUat;
  if (latestSlot) {
    const uatPath = path.join(voiceDir, 'uats', `${latestSlot.uatId}.json`);
    calibrationUat = readJsonIfExists(uatPath);
    outcome = await judgeSlot({
      voiceDir,
      roundDir: latestSlot.roundDir,
      roundId: latestSlot.roundId,
      slotId: latestSlot.slotId,
      rejudge: true,
      writeFiles: false,
      openaiClient,
      apiKey,
      baseUrl,
      createSocket,
      sleep,
    });
  } else {
    calibrationUat = {
      id: 'SMOKE-CAL',
      title: 'Unified judge calibration check',
      category: 'voice_cx',
      emotional_load: 'neutral',
      goal: 'Verify judge schema adherence on a synthetic calibration clip.',
      scenario: 'Synthetic 3-second calibration audio with one sample greeting turn.',
      persona: { name: 'Calibration Caller', emotion: 'calm' },
      assertions: [
        { id: 'A1', kind: 'must', text: 'Agent delivered a clear opening greeting.', rule_refs: ['R1'] },
      ],
    };
    const isRest = judgeCfg.engine === 'audio-rest';
    const syntheticAudio = isRest ? generateCalibrationWav(3) : generateCalibrationMuLaw(3);
    outcome = await judgeSlot({
      slotId: 'SMOKE-CAL-A1',
      uat: calibrationUat,
      config,
      suite: { ava: { name: config?.ava?.name || 'Calibration AVA', language: 'en' } },
      call: {
        slot_id: 'SMOKE-CAL-A1',
        ended_by: 'end_of_test',
        duration_ms: 3000,
        transcript: [
          { speaker: 'agent', start: 200, end: 1600, text: 'Hello, thank you for calling. How can I help you today?' },
          { speaker: 'tester', start: 1800, end: 2600, text: 'Just checking the line, thanks!' },
        ],
      },
      audioPrep: {
        audioBuffer: syntheticAudio,
        format: isRest ? 'wav' : 'pcmu',
        mimeType: isRest ? 'audio/wav' : 'audio/basic',
        sampleRate: 8000,
        originalDurationMs: 3000,
        trimmedDurationMs: 3000,
        clippedAtMs: null,
        silenceGaps: [],
        audioSource: 'synthetic_calibration',
      },
      trajectoryResult: { passed: true, status: 'not_applicable', expected: [], observed: [], missing: [], unexpected: [], argMismatches: [], summary: 'No tools required.' },
      avaSpecText: '- **R1**: Greet the caller clearly.',
      writeFiles: false,
      openaiClient,
      apiKey,
      baseUrl,
      createSocket,
      sleep,
    });
  }

  const validation = outcome?.verdict ? validateUnifiedVerdict(outcome.verdict, calibrationUat) : { ok: false, errors: [outcome?.error || 'no_verdict'] };
  const ok = Boolean(outcome?.ok && validation.ok);
  return {
    probe: 'judge-calibration',
    status: ok ? 'pass' : 'fail',
    estimated_cost_usd: PROBE_ESTIMATED_COST_USD['judge-calibration'],
    actual_cost_usd: Number(outcome?.cost_usd) || 0,
    summary: ok
      ? `Judge calibration passed on ${outcome.model} (escalated=${outcome.escalated}, cost=$${(outcome.cost_usd || 0).toFixed(4)}).`
      : `Judge calibration failed (${outcome?.error || validation.errors.join('; ')}).`,
    details: {
      ...planDetails,
      model_used: outcome?.model || null,
      escalated: Boolean(outcome?.escalated),
      escalation_reasons: outcome?.escalation_reasons || [],
      validation,
      usage: outcome?.usage?.total || {},
    },
    ...(ok ? {} : { error: outcome?.error || validation.errors[0] || 'calibration_failed' }),
  };
}

/**
 * Runs 1 to 3 surgical smoke probes (stereo-content, dtmf, judge-calibration).
 * Safe by default: dryRun defaults to true unless live: true or dryRun: false is passed.
 */
async function runSmokeCheck({
  config = null,
  voiceDir = null,
  probes = PROBES,
  dryRun = undefined,
  live = false,
  openaiClient = null,
  genesysClient = null,
  apiKey = null,
  baseUrl = null,
  createSocket = undefined,
  sleep = undefined,
  out = printLine,
} = {}) {
  const isLive = live === true || dryRun === false;
  const resolvedConfig = config || (voiceDir ? loadConfig(voiceDir) : {});
  const requestedProbes = parseProbes(probes);

  let client = openaiClient;
  let resolvedApiKey = apiKey || client?.apiKey || null;
  let resolvedBaseUrl = baseUrl || client?.baseUrl || undefined;
  if (isLive && !client) {
    if (!resolvedApiKey) {
      const secrets = loadOpenAiSecrets();
      resolvedApiKey = secrets.apiKey;
      resolvedBaseUrl ||= secrets.baseUrl;
    }
    client = new OpenAiClient({ apiKey: resolvedApiKey, baseUrl: resolvedBaseUrl, createSocket, sleep });
  }

  const results = [];
  for (const probe of requestedProbes) {
    let outcome;
    if (probe === 'stereo-content') {
      outcome = await runStereoContentProbe({ config: resolvedConfig, isLive, openaiClient: client, apiKey: resolvedApiKey, createSocket, sleep });
    } else if (probe === 'dtmf') {
      outcome = await runDtmfProbe({ config: resolvedConfig, isLive, openaiClient: client, apiKey: resolvedApiKey, createSocket, sleep });
    } else if (probe === 'judge-calibration') {
      outcome = await runJudgeCalibrationProbe({ config: resolvedConfig, voiceDir, isLive, openaiClient: client, apiKey: resolvedApiKey, baseUrl: resolvedBaseUrl, createSocket, sleep });
    }
    if (genesysClient && isLive && outcome?.details?.session_id) {
      outcome.details.genesys_client_available = true;
    }
    results.push(outcome);
    if (typeof out === 'function' && isLive) {
      out(`SMOKE_PROBE ${probe} status=${outcome.status} cost=$${(outcome.actual_cost_usd || 0).toFixed(4)} ${outcome.summary}`);
    }
  }

  const estimatedTotal = Number(results.reduce((sum, item) => sum + (Number(item.estimated_cost_usd) || 0), 0).toFixed(4));
  const actualTotal = Number(results.reduce((sum, item) => sum + (Number(item.actual_cost_usd) || 0), 0).toFixed(4));
  const ok = isLive
    ? results.every((item) => item.status === 'pass' || item.status === 'skipped')
    : results.every((item) => item.status !== 'fail');

  return {
    ok,
    mode: isLive ? 'live' : 'dry_run',
    probes_requested: requestedProbes,
    probes: results,
    estimated_total_cost_usd: estimatedTotal,
    actual_cost_usd: actualTotal,
    next: isLive
      ? (ok ? 'All requested smoke probes passed; ready for a full round.' : 'Inspect failed smoke probe details above before running a full round.')
      : `Dry run complete (estimated total ~$${estimatedTotal.toFixed(3)} USD). Re-run with --live to execute the probe(s).`,
  };
}

module.exports = {
  PROBES,
  PROBE_ESTIMATED_COST_USD,
  generateCalibrationMuLaw,
  generateCalibrationWav,
  inspectWavHeader,
  parseProbes,
  runSmokeCheck,
};
