'use strict';

// Backward-compatible wrapper: post-call judging now lives in unified-audio-judge.js
// (Arch D2 gpt-realtime-2.1-mini -> gpt-realtime-2.1 tiered judge & Arch D3 gpt-audio-1.5 REST).
// Retains PCM duration, mixing, and evaluateRecording exports so zero existing imports break.

const { normalizeRealtimeUsage } = require('./openai-client');
const {
  judgeRound,
  judgeSlot,
  normalizeEvaluation,
  runRealtimePassOnce,
  shouldEscalate,
  validateUnifiedVerdict,
} = require('./unified-audio-judge');

const PCM_RATE = 24000;
const SAMPLES_PER_MS = PCM_RATE / 1000;
const GAP_RESYNC_MS = 1000;
const SILENT_MEAN_ABS = 60;

function pcmDurationMs(pcm) {
  return Math.round((pcm.length / 2 / PCM_RATE) * 1000);
}

function meanAbs(samples, from, to) {
  const start = Math.max(0, from);
  const end = Math.min(samples.length, to);
  if (end <= start) return 0;
  let total = 0;
  for (let index = start; index < end; index += 1) total += Math.abs(samples[index]);
  return total / (end - start);
}

/**
 * One mono PCM16LE 24 kHz buffer of the call on the Live session timeline (kept for compatibility).
 */
function mixCallAudio({ inputFrames = [], outputChunks = [], offsetMs = 0, clips = [], maxSeconds = 900 }) {
  const maxSamples = maxSeconds * PCM_RATE;
  const placed = [];
  let cursorMs = null;
  for (const frame of inputFrames) {
    if (!frame?.pcm?.length) continue;
    const duration = pcmDurationMs(frame.pcm);
    const byArrival = frame.at - offsetMs - duration;
    if (cursorMs === null || byArrival - cursorMs > GAP_RESYNC_MS) cursorMs = byArrival;
    placed.push({ track: 'line', startMs: cursorMs, pcm: frame.pcm });
    cursorMs += duration;
  }
  for (const chunk of outputChunks) {
    if (chunk?.pcm?.length && Number.isFinite(chunk.startMs)) placed.push({ track: 'caller', startMs: chunk.startMs, pcm: chunk.pcm });
  }
  let endSample = 0;
  for (const item of placed) endSample = Math.max(endSample, Math.round(Math.max(0, item.startMs) * SAMPLES_PER_MS) + item.pcm.length / 2);
  const length = Math.min(maxSamples, endSample);
  const line = new Int32Array(length);
  const caller = new Int32Array(length);
  for (const item of placed) {
    const target = item.track === 'line' ? line : caller;
    const first = Math.round(item.startMs * SAMPLES_PER_MS);
    const count = item.pcm.length / 2;
    for (let index = 0; index < count; index += 1) {
      const position = first + index;
      if (position < 0) continue;
      if (position >= length) break;
      target[position] += item.pcm.readInt16LE(index * 2);
    }
  }
  for (const clip of clips) {
    if (!clip?.pcm?.length || !Number.isFinite(clip.atLocal)) continue;
    const first = Math.round((clip.atLocal - offsetMs) * SAMPLES_PER_MS);
    const count = clip.pcm.length / 2;
    if (meanAbs(caller, first, first + count) >= SILENT_MEAN_ABS) continue;
    for (let index = 0; index < count; index += 1) {
      const position = first + index;
      if (position < 0) continue;
      if (position >= length) break;
      caller[position] += clip.pcm.readInt16LE(index * 2);
    }
  }
  const mixed = Buffer.alloc(length * 2);
  for (let index = 0; index < length; index += 1) {
    mixed.writeInt16LE(Math.max(-32768, Math.min(32767, line[index] + caller[index])), index * 2);
  }
  return mixed;
}

function listenerUsage(usage) {
  return normalizeRealtimeUsage(usage);
}

/**
 * Legacy helper delegating to unified-audio-judge's single-pass Realtime WS runner.
 * Resolves { evaluation, usage, error } and never rejects.
 */
async function evaluateRecording({
  apiKey,
  realtimeBase,
  model = 'gpt-realtime-2.1-mini',
  instructions,
  tool,
  audio,
  transcriptText = '',
  createSocket,
  timeoutMs = 120000,
}) {
  const toolName = tool?.name || 'submit_evaluation';
  const outcome = await runRealtimePassOnce({
    apiKey,
    realtimeBase,
    model,
    instructions,
    userPrompt: `Approximate transcript of the call (times in seconds from the start):\n${transcriptText}\n\nNow call ${toolName} once.`,
    tool,
    audioBuffer: audio,
    audioFormat: 'pcm',
    sampleRate: PCM_RATE,
    createSocket,
    timeoutMs,
  });
  return {
    evaluation: outcome.verdict,
    usage: outcome.usage,
    error: outcome.error,
  };
}

module.exports = {
  PCM_RATE,
  evaluateRecording,
  judgeRound,
  judgeSlot,
  listenerUsage,
  mixCallAudio,
  normalizeEvaluation,
  pcmDurationMs,
  shouldEscalate,
  validateUnifiedVerdict,
};
