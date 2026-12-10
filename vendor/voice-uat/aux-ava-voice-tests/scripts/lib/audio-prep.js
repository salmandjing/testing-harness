'use strict';

/**
 * Layer-0 deterministic audio preparation for the unified multimodal post-call judge.
 * Zero external binary dependencies (pure Node.js PCM/G.711 processing):
 * 1. Loads canonical stereo WAV, dual-leg WAVs, or OpenAI Live stereo WAV fallback.
 * 2. Downmixes cleanly to mono (0.5 average sum, zero clipping).
 * 3. Hard-clips post-AVA announcements ("End of test.", "Escalation reached.") at `clipAtMs`
 *    or `last_ava_reportingturn_end_ms + 300ms`.
 * 4. Compresses continuous low-energy silence gaps > `maxSilenceMs` (default 1500 ms) down to
 *    `stubSilenceMs` (default 500 ms) with exact original-timeline `[SILENCE GAP: ...]` labels.
 * 5. Encodes to 8 kHz G.711 μ-law (`audio/pcmu`) or clean 8/16 kHz mono PCM16 WAV (`audio/wav`).
 */

const fs = require('node:fs');
const { downsamplePcm16, encodeWavPcm16, parseWav, pcm16ToMulaw } = require('./wav-pcm');

const TEST_FLOW_ONLY_PATTERN = /^\s*(?:\b(?:end|and) of (?:the )?tests?\b|\bescalation reached\b)[\s.!?,]*$/i;
const DEFAULT_FRAME_MS = 10;
const SPLICE_XFADE_MS = 5;

function formatClock(ms) {
  if (!Number.isFinite(ms)) return '00:00.0';
  const totalTenths = Math.max(0, Math.round(ms / 100));
  const minutes = Math.floor(totalTenths / 600);
  const seconds = ((totalTenths % 600) / 10).toFixed(1).padStart(4, '0');
  return `${String(minutes).padStart(2, '0')}:${seconds}`;
}

function loadSourceAudio({ stereoWavPath, leg0WavPath, leg1WavPath, liveStereoWavPath, wavBuffer }) {
  if (stereoWavPath && fs.existsSync(stereoWavPath)) {
    const parsed = parseWav(fs.readFileSync(stereoWavPath));
    return {
      channels: parsed.channelSamples,
      sampleRate: parsed.sampleRate,
      audioSource: 'genesys_stereo_wav',
    };
  }
  const hasLeg0 = Boolean(leg0WavPath && fs.existsSync(leg0WavPath));
  const hasLeg1 = Boolean(leg1WavPath && fs.existsSync(leg1WavPath));
  if (hasLeg0 && hasLeg1) {
    const leg0 = parseWav(fs.readFileSync(leg0WavPath));
    const leg1 = parseWav(fs.readFileSync(leg1WavPath));
    const ch0 = leg0.channelSamples[0];
    const ch1 = leg1.sampleRate === leg0.sampleRate
      ? leg1.channelSamples[0]
      : downsamplePcm16(leg1.channelSamples[0], leg1.sampleRate, leg0.sampleRate);
    return {
      channels: [ch0, ch1],
      sampleRate: leg0.sampleRate,
      audioSource: 'genesys_dual_legs',
    };
  }
  if (hasLeg0 || hasLeg1) {
    const leg = parseWav(fs.readFileSync(hasLeg0 ? leg0WavPath : leg1WavPath));
    return {
      channels: leg.channelSamples,
      sampleRate: leg.sampleRate,
      audioSource: 'genesys_single_leg',
    };
  }
  if (liveStereoWavPath && fs.existsSync(liveStereoWavPath)) {
    const parsed = parseWav(fs.readFileSync(liveStereoWavPath));
    return {
      channels: parsed.channelSamples,
      sampleRate: parsed.sampleRate,
      audioSource: 'openai_live_stereo_wav',
    };
  }
  if (Buffer.isBuffer(wavBuffer)) {
    const parsed = parseWav(wavBuffer);
    return {
      channels: parsed.channelSamples,
      sampleRate: parsed.sampleRate,
      audioSource: 'buffer',
    };
  }
  throw new Error('No readable audio source found (checked stereoWavPath, leg0/leg1WavPath, liveStereoWavPath).');
}

/** Downmix 1..N Int16Array channels cleanly to mono using equal-weight averaging (0.5 sum for stereo -> zero clipping). */
function downmixToMono(channels) {
  if (!Array.isArray(channels) || !channels.length) return new Int16Array(0);
  if (channels.length === 1) return Int16Array.from(channels[0]);
  const n = Math.max(...channels.map((ch) => ch.length));
  const out = new Int16Array(n);
  const scale = 1 / channels.length;
  for (let i = 0; i < n; i += 1) {
    let sum = 0;
    for (let c = 0; c < channels.length; c += 1) {
      if (i < channels[c].length) sum += channels[c][i];
    }
    const v = Math.round(sum * scale);
    out[i] = v > 32767 ? 32767 : v < -32768 ? -32768 : v;
  }
  return out;
}

/** Derive post-AVA hard-clip timestamp from explicit clipAtMs or last AVA reporting turn end + 300 ms. */
function resolveClipAtMs({ clipAtMs, reportingTurns, recordingOffsetMs = 0, originalDurationMs }) {
  if (Number.isFinite(clipAtMs) && clipAtMs > 0) {
    const rounded = Math.round(clipAtMs);
    return rounded < originalDurationMs ? rounded : null;
  }
  if (!Array.isArray(reportingTurns) || !reportingTurns.length) return null;

  const offset = Number.isFinite(recordingOffsetMs) ? recordingOffsetMs : 0;
  let lastEndMs = null;

  for (const turn of reportingTurns) {
    if (!turn || typeof turn !== 'object') continue;
    // Skip caller-only or flow-only timeline rows.
    if (turn.who === 'caller' || turn.who === 'flow' || turn.speaker === 'tester' || turn.speaker === 'caller') continue;
    const text = String(turn.bot_prompts || turn.botPrompts || turn.text || turn.prompt_snippet || '').trim();
    if (text && TEST_FLOW_ONLY_PATTERN.test(text)) continue;

    const endCandidates = [turn.audio_end_ms, turn.ava_audio_end_ms, turn.turn_complete_ms, turn.end_ms, turn.end];
    const endVal = endCandidates.find((v) => Number.isFinite(v));
    if (endVal !== undefined) {
      const localEnd = endVal - offset;
      if (localEnd > 0 && (lastEndMs === null || localEnd > lastEndMs)) {
        lastEndMs = localEnd;
      }
    }
  }

  if (lastEndMs === null) return null;
  const derived = Math.round(lastEndMs + 300);
  return derived > 0 && derived < originalDurationMs ? derived : null;
}

function frameRmsDb(samples, start, count) {
  const end = Math.min(samples.length, start + count);
  const n = end - start;
  if (n <= 0) return -120;
  let sumSq = 0;
  for (let i = start; i < end; i += 1) {
    const v = samples[i];
    sumSq += v * v;
  }
  const rms = Math.sqrt(sumSq / n) / 32768;
  return rms > 0 ? 20 * Math.log10(rms) : -120;
}

/**
 * Compress continuous low-energy silence gaps longer than `maxSilenceMs` down to `stubSilenceMs`,
 * keeping natural head/tail comfort noise with a 5 ms crossfade at each splice.
 */
function compressSilenceGaps(samples, sampleRate, { maxSilenceMs = 1500, stubSilenceMs = 500, silenceThresholdDb = null } = {}) {
  if (!samples.length || !Number.isFinite(maxSilenceMs) || maxSilenceMs <= 0) {
    return { samples, silenceGaps: [] };
  }
  const effectiveStubMs = Math.max(0, Math.min(Number.isFinite(stubSilenceMs) ? stubSilenceMs : 500, maxSilenceMs));
  const frameSamples = Math.max(1, Math.round((DEFAULT_FRAME_MS * sampleRate) / 1000));
  const frameCount = Math.floor(samples.length / frameSamples);
  if (frameCount === 0) return { samples, silenceGaps: [] };

  const dbs = new Float64Array(frameCount);
  for (let f = 0; f < frameCount; f += 1) {
    dbs[f] = frameRmsDb(samples, f * frameSamples, frameSamples);
  }

  let thresholdDb;
  if (Number.isFinite(silenceThresholdDb)) {
    thresholdDb = silenceThresholdDb;
  } else {
    const sorted = Array.from(dbs).sort((a, b) => a - b);
    const noiseDb = sorted[Math.floor(sorted.length * 0.15)] ?? -60;
    const peakDb = sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.98))] ?? -60;
    thresholdDb = peakDb <= -55
      ? -45
      : Math.min(-32, Math.max(-55, noiseDb + 10, peakDb - 36));
  }

  // Identify contiguous low-energy silent runs.
  const gaps = [];
  let inSilence = false;
  let runStartFrame = 0;
  for (let f = 0; f < frameCount; f += 1) {
    const silent = dbs[f] < thresholdDb;
    if (silent && !inSilence) {
      inSilence = true;
      runStartFrame = f;
    } else if (!silent && inSilence) {
      const startMs = runStartFrame * DEFAULT_FRAME_MS;
      const endMs = f * DEFAULT_FRAME_MS;
      if (endMs - startMs > maxSilenceMs) {
        gaps.push({ startFrame: runStartFrame, endFrame: f, startMs, endMs });
      }
      inSilence = false;
    }
  }
  if (inSilence) {
    const startMs = runStartFrame * DEFAULT_FRAME_MS;
    const endMs = Math.round((samples.length / sampleRate) * 1000);
    if (endMs - startMs > maxSilenceMs) {
      gaps.push({ startFrame: runStartFrame, endFrame: frameCount, startMs, endMs });
    }
  }

  if (!gaps.length) return { samples, silenceGaps: [] };

  const stubSamples = Math.round((effectiveStubMs * sampleRate) / 1000);
  const headKeep = Math.floor(stubSamples / 2);
  const tailKeep = stubSamples - headKeep;
  const xfadeSamples = Math.min(Math.round((SPLICE_XFADE_MS * sampleRate) / 1000), headKeep, tailKeep);

  const chunks = [];
  const silenceGaps = [];
  let cursor = 0;

  for (const gap of gaps) {
    const gapStartSample = gap.startFrame * frameSamples;
    const gapEndSample = Math.min(samples.length, gap.endFrame * frameSamples);
    if (gapStartSample > cursor) {
      chunks.push(samples.subarray(cursor, gapStartSample));
    }

    if (stubSamples > 0) {
      const stub = new Int16Array(stubSamples);
      const headEnd = Math.min(gapEndSample, gapStartSample + headKeep);
      const tailStart = Math.max(gapStartSample, gapEndSample - tailKeep);
      for (let i = 0; i < headKeep; i += 1) {
        const idx = gapStartSample + i;
        stub[i] = idx < headEnd ? samples[idx] : 0;
      }
      for (let i = 0; i < tailKeep; i += 1) {
        const idx = tailStart + i;
        stub[headKeep + i] = idx < gapEndSample ? samples[idx] : 0;
      }
      // Smooth splice across head/tail boundary.
      if (xfadeSamples > 0) {
        const half = Math.floor(xfadeSamples / 2);
        const seam = headKeep;
        for (let i = 0; i < xfadeSamples; i += 1) {
          const alpha = (i + 1) / (xfadeSamples + 1);
          const pos = seam - half + i;
          if (pos >= 0 && pos < stubSamples) {
            const leftIdx = Math.min(samples.length - 1, gapStartSample + pos);
            const rightIdx = Math.max(0, gapEndSample - (stubSamples - pos));
            stub[pos] = Math.round(samples[leftIdx] * (1 - alpha) + samples[rightIdx] * alpha);
          }
        }
      }
      chunks.push(stub);
    }

    const durationMs = gap.endMs - gap.startMs;
    const trimmedMs = Math.max(0, durationMs - effectiveStubMs);
    const label = `[SILENCE GAP: ${(durationMs / 1000).toFixed(1)}s trimmed at ${formatClock(gap.startMs)}-${formatClock(gap.endMs)}]`;
    silenceGaps.push({
      startMs: gap.startMs,
      endMs: gap.endMs,
      durationMs,
      trimmedMs,
      label,
    });
    cursor = gapEndSample;
  }

  if (cursor < samples.length) {
    chunks.push(samples.subarray(cursor));
  }

  const totalSamples = chunks.reduce((sum, ch) => sum + ch.length, 0);
  const combined = new Int16Array(totalSamples);
  let writePos = 0;
  for (const ch of chunks) {
    combined.set(ch, writePos);
    writePos += ch.length;
  }

  return { samples: combined, silenceGaps };
}

function normalizeOutputFormat(format) {
  const raw = String(format || 'pcmu').trim().toLowerCase();
  if (raw === 'wav' || raw === 'audio/wav' || raw === 'pcm' || raw === 'pcm16') return 'wav';
  if (raw === 'pcmu' || raw === 'audio/pcmu' || raw === 'ulaw' || raw === 'mulaw') return 'pcmu';
  throw new Error(`Unsupported judge audio output format: ${format} (expected 'pcmu' or 'wav').`);
}

/**
 * Prepare call audio for the unified multimodal post-call judge.
 *
 * @param {object} options
 * @param {string} [options.stereoWavPath]
 * @param {string} [options.leg0WavPath]
 * @param {string} [options.leg1WavPath]
 * @param {string} [options.liveStereoWavPath]
 * @param {Buffer} [options.wavBuffer]
 * @param {Array}  [options.reportingTurns]
 * @param {object} [options.channelRoles]
 * @param {number} [options.clipAtMs]
 * @param {number} [options.recordingOffsetMs=0]
 * @param {number} [options.maxSilenceMs=1500]
 * @param {number} [options.stubSilenceMs=500]
 * @param {'pcmu'|'wav'} [options.format='pcmu']
 * @param {number} [options.targetSampleRate]
 * @param {number} [options.silenceThresholdDb]
 * @returns {{
 *   audioBuffer: Buffer,
 *   format: 'pcmu'|'wav',
 *   mimeType: string,
 *   sampleRate: number,
 *   originalDurationMs: number,
 *   trimmedDurationMs: number,
 *   clippedAtMs: number|null,
 *   silenceGaps: Array<{ startMs: number, endMs: number, durationMs: number, trimmedMs: number, label: string }>,
 *   audioSource: string,
 * }}
 */
function prepareJudgeAudio({
  stereoWavPath = null,
  leg0WavPath = null,
  leg1WavPath = null,
  liveStereoWavPath = null,
  wavBuffer = null,
  reportingTurns = null,
  channelRoles = null,
  clipAtMs = null,
  recordingOffsetMs = 0,
  maxSilenceMs = 1500,
  stubSilenceMs = 500,
  format = 'pcmu',
  targetSampleRate = null,
  silenceThresholdDb = null,
} = {}) {
  const outFormat = normalizeOutputFormat(format);
  const loaded = loadSourceAudio({ stereoWavPath, leg0WavPath, leg1WavPath, liveStereoWavPath, wavBuffer });
  // Note: channelRoles is accepted for provenance/symmetry; both caller and AVA legs are mixed into mono.
  void channelRoles;

  const rawMono = downmixToMono(loaded.channels);
  const inputRate = loaded.sampleRate;
  const originalDurationMs = Math.round((rawMono.length / inputRate) * 1000);

  const effectiveClipAtMs = resolveClipAtMs({
    clipAtMs,
    reportingTurns,
    recordingOffsetMs,
    originalDurationMs,
  });

  const clippedSamples = effectiveClipAtMs !== null
    ? rawMono.subarray(0, Math.min(rawMono.length, Math.round((effectiveClipAtMs / 1000) * inputRate)))
    : rawMono;

  const { samples: trimmedSamples, silenceGaps } = compressSilenceGaps(clippedSamples, inputRate, {
    maxSilenceMs,
    stubSilenceMs,
    silenceThresholdDb,
  });

  const trimmedDurationMs = Math.round((trimmedSamples.length / inputRate) * 1000);

  if (outFormat === 'pcmu') {
    const outRate = 8000;
    const resampled = inputRate === outRate ? trimmedSamples : downsamplePcm16(trimmedSamples, inputRate, outRate);
    const audioBuffer = pcm16ToMulaw(resampled);
    return {
      audioBuffer,
      format: 'pcmu',
      mimeType: 'audio/pcmu',
      sampleRate: outRate,
      originalDurationMs,
      trimmedDurationMs,
      clippedAtMs: effectiveClipAtMs,
      silenceGaps,
      audioSource: loaded.audioSource,
    };
  }

  const outRate = Number.isFinite(targetSampleRate) && targetSampleRate > 0
    ? Math.round(targetSampleRate)
    : (inputRate <= 16000 ? inputRate : 16000);
  const resampled = inputRate === outRate ? trimmedSamples : downsamplePcm16(trimmedSamples, inputRate, outRate);
  const audioBuffer = encodeWavPcm16(resampled, outRate);
  return {
    audioBuffer,
    format: 'wav',
    mimeType: 'audio/wav',
    sampleRate: outRate,
    originalDurationMs,
    trimmedDurationMs,
    clippedAtMs: effectiveClipAtMs,
    silenceGaps,
    audioSource: loaded.audioSource,
  };
}

module.exports = {
  compressSilenceGaps,
  downmixToMono,
  formatClock,
  prepareJudgeAudio,
  resolveClipAtMs,
};
