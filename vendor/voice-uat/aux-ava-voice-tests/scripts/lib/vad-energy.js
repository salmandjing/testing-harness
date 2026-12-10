'use strict';

/**
 * Frame-energy VAD on Int16 PCM.
 * Defaults: 10 ms frames, -38 dBFS vs noise floor, 250 ms hangover, 80 ms min speech.
 * Precision: one frame (default 10 ms).
 */

const DEFAULTS = Object.freeze({
  frameMs: 10,
  thresholdDbBelowPeak: 38,
  hangoverMs: 250,
  minSpeechMs: 80,
  noiseFloorPercentile: 0.2,
});

function frameRmsDb(samples, start, frameSamples) {
  let sum = 0;
  const end = Math.min(samples.length, start + frameSamples);
  const n = end - start;
  if (n <= 0) return -120;
  for (let i = start; i < end; i += 1) {
    const v = samples[i];
    sum += v * v;
  }
  const rms = Math.sqrt(sum / n) / 32768;
  return rms > 0 ? 20 * Math.log10(rms) : -120;
}

function detectSpeechRegions(samples, sampleRate, options = {}) {
  const cfg = { ...DEFAULTS, ...options };
  const frameSamples = Math.max(1, Math.round((cfg.frameMs * sampleRate) / 1000));
  const hangoverFrames = Math.max(1, Math.round(cfg.hangoverMs / cfg.frameMs));
  const minFrames = Math.max(1, Math.round(cfg.minSpeechMs / cfg.frameMs));
  const frameCount = Math.floor(samples.length / frameSamples);
  const dbs = [];
  for (let f = 0; f < frameCount; f += 1) dbs.push(frameRmsDb(samples, f * frameSamples, frameSamples));
  const sorted = [...dbs].sort((a, b) => a - b);
  const noiseIdx = Math.max(0, Math.min(sorted.length - 1, Math.floor(sorted.length * cfg.noiseFloorPercentile)));
  const noiseDb = sorted[noiseIdx] ?? -60;
  const peakDb = sorted[sorted.length - 1] ?? noiseDb;
  const threshold = Math.max(noiseDb + 12, peakDb - cfg.thresholdDbBelowPeak);
  const regions = [];
  let active = false;
  let startFrame = 0;
  let hangover = 0;
  for (let f = 0; f < frameCount; f += 1) {
    const speech = dbs[f] >= threshold;
    if (speech) {
      if (!active) {
        active = true;
        startFrame = f;
      }
      hangover = hangoverFrames;
    } else if (active) {
      hangover -= 1;
      if (hangover <= 0) {
        const frames = f - startFrame + 1;
        if (frames >= minFrames) {
          regions.push({
            start_ms: Math.round(startFrame * cfg.frameMs),
            end_ms: Math.round((f + 1) * cfg.frameMs),
            peak_db: Math.max(...dbs.slice(startFrame, f + 1)),
          });
        }
        active = false;
      }
    }
  }
  if (active) {
    const frames = frameCount - startFrame;
    if (frames >= minFrames) {
      regions.push({
        start_ms: Math.round(startFrame * cfg.frameMs),
        end_ms: Math.round(frameCount * cfg.frameMs),
        peak_db: Math.max(...dbs.slice(startFrame)),
      });
    }
  }
  return {
    regions,
    threshold_db: threshold,
    noise_floor_db: noiseDb,
    frame_ms: cfg.frameMs,
    precision_ms: cfg.frameMs,
  };
}

function lastRegionEndBefore(regions, ms) {
  let best = null;
  for (const r of regions) {
    if (r.end_ms <= ms + 50) best = r;
    if (r.start_ms > ms) break;
  }
  return best;
}

function firstRegionStartAfter(regions, ms) {
  for (const r of regions) {
    if (r.start_ms >= ms - 50) return r;
  }
  return null;
}

module.exports = {
  DEFAULTS,
  detectSpeechRegions,
  firstRegionStartAfter,
  lastRegionEndBefore,
};