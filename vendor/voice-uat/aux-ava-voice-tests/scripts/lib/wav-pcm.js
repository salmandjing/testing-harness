'use strict';

/**
 * Zero-dependency WAV parser & telephony audio codec helpers.
 * Supports PCM16 (format 1), G.711 A-law (format 6), and G.711 μ-law (format 7),
 * plus PCM16 -> G.711 μ-law encoding, anti-aliased resampling, and WAV PCM16 wrapping.
 */

const MULAW_BIAS = 0x84;
const MULAW_CLIP = 32635;

/** Decode one ITU-T G.711 μ-law byte to a signed 16-bit linear PCM sample. */
function mulawByteToPcm16(uVal) {
  const u = (~uVal) & 0xff;
  const sign = u & 0x80;
  const exponent = (u >> 4) & 0x07;
  const mantissa = u & 0x0f;
  let sample = ((mantissa << 3) + MULAW_BIAS) << exponent;
  sample -= MULAW_BIAS;
  return sign ? (sample === 0 ? 0 : -sample) : sample;
}

/** Decode one ITU-T G.711 A-law byte to a signed 16-bit linear PCM sample. */
function alawByteToPcm16(aVal) {
  const a = aVal ^ 0x55;
  let t = (a & 0x0f) << 4;
  const seg = (a & 0x70) >> 4;
  if (seg === 0) t += 8;
  else if (seg === 1) t += 0x108;
  else t = (t + 0x108) << (seg - 1);
  return (a & 0x80) ? t : -t;
}

const MULAW_DECODE_TABLE = new Int16Array(256);
const ALAW_DECODE_TABLE = new Int16Array(256);
for (let i = 0; i < 256; i += 1) {
  MULAW_DECODE_TABLE[i] = mulawByteToPcm16(i);
  ALAW_DECODE_TABLE[i] = alawByteToPcm16(i);
}

/** Encode one signed 16-bit linear PCM sample to an ITU-T G.711 μ-law byte. */
function pcm16SampleToMulaw(sample) {
  let sign = 0;
  let pcm = sample;
  if (pcm < 0) {
    sign = 0x80;
    pcm = -pcm;
  }
  if (pcm > MULAW_CLIP) pcm = MULAW_CLIP;
  pcm += MULAW_BIAS;
  let exponent = 7;
  for (let expMask = 0x4000; (pcm & expMask) === 0 && exponent > 0; exponent -= 1, expMask >>= 1) {
    // find highest set bit in [0x0080..0x4000]
  }
  const mantissa = (pcm >> (exponent + 3)) & 0x0f;
  return (~(sign | (exponent << 4) | mantissa)) & 0xff;
}

/**
 * Encode PCM16 audio (little-endian Buffer, Int16Array, or number array) to G.711 μ-law Buffer.
 * @param {Buffer|Int16Array|number[]} pcm16Input
 * @returns {Buffer}
 */
function pcm16ToMulaw(pcm16Input) {
  if (Buffer.isBuffer(pcm16Input)) {
    const count = Math.floor(pcm16Input.length / 2);
    const out = Buffer.allocUnsafe(count);
    for (let i = 0; i < count; i += 1) {
      out[i] = pcm16SampleToMulaw(pcm16Input.readInt16LE(i * 2));
    }
    return out;
  }
  if (pcm16Input && typeof pcm16Input.length === 'number') {
    const count = pcm16Input.length;
    const out = Buffer.allocUnsafe(count);
    for (let i = 0; i < count; i += 1) {
      out[i] = pcm16SampleToMulaw(pcm16Input[i]);
    }
    return out;
  }
  throw new Error('pcm16ToMulaw requires a Buffer, Int16Array, or sample array.');
}

/**
 * Resample mono Int16 PCM samples from `fromRate` to `toRate`.
 * Uses area-averaging low-pass anti-aliasing when downsampling and linear interpolation when upsampling.
 * @param {Int16Array|Buffer|number[]} samples
 * @param {number} fromRate
 * @param {number} toRate
 * @returns {Int16Array}
 */
function downsamplePcm16(samples, fromRate, toRate) {
  if (!Number.isFinite(fromRate) || fromRate <= 0 || !Number.isFinite(toRate) || toRate <= 0) {
    throw new Error(`Invalid sample rates: ${fromRate} -> ${toRate}`);
  }
  let input;
  if (samples instanceof Int16Array) {
    input = samples;
  } else if (Buffer.isBuffer(samples)) {
    const n = Math.floor(samples.length / 2);
    input = new Int16Array(n);
    for (let i = 0; i < n; i += 1) input[i] = samples.readInt16LE(i * 2);
  } else if (Array.isArray(samples)) {
    input = Int16Array.from(samples);
  } else {
    throw new Error('downsamplePcm16 requires an Int16Array, Buffer, or array.');
  }

  if (input.length === 0) return new Int16Array(0);
  if (fromRate === toRate) return Int16Array.from(input);

  const ratio = fromRate / toRate;
  const outLength = Math.max(1, Math.round(input.length / ratio));
  const out = new Int16Array(outLength);

  if (ratio > 1) {
    // Downsampling: area-averaged box filter across [srcStart, srcEnd) to prevent aliasing.
    for (let i = 0; i < outLength; i += 1) {
      const srcStart = i * ratio;
      const srcEnd = Math.min(input.length, (i + 1) * ratio);
      const firstIdx = Math.floor(srcStart);
      const lastIdx = Math.min(input.length - 1, Math.floor(srcEnd));
      let acc = 0;
      let weightSum = 0;
      for (let idx = firstIdx; idx <= lastIdx; idx += 1) {
        const segStart = Math.max(srcStart, idx);
        const segEnd = Math.min(srcEnd, idx + 1);
        const weight = segEnd - segStart;
        if (weight > 0) {
          acc += input[idx] * weight;
          weightSum += weight;
        }
      }
      const val = weightSum > 0 ? Math.round(acc / weightSum) : input[Math.min(input.length - 1, firstIdx)];
      out[i] = val > 32767 ? 32767 : val < -32768 ? -32768 : val;
    }
    return out;
  }

  // Upsampling: linear interpolation.
  for (let i = 0; i < outLength; i += 1) {
    const pos = i * ratio;
    const idx = Math.floor(pos);
    const frac = pos - idx;
    const s0 = input[Math.min(input.length - 1, idx)];
    const s1 = input[Math.min(input.length - 1, idx + 1)];
    const val = Math.round(s0 + (s1 - s0) * frac);
    out[i] = val > 32767 ? 32767 : val < -32768 ? -32768 : val;
  }
  return out;
}

/**
 * Wrap one or more Int16Array channels into a standard RIFF PCM16 WAV Buffer.
 * @param {Int16Array|Int16Array[]} channelsOrMono
 * @param {number} sampleRate
 * @returns {Buffer}
 */
function encodeWavPcm16(channelsOrMono, sampleRate) {
  const channelList = Array.isArray(channelsOrMono) ? channelsOrMono : [channelsOrMono];
  const channels = channelList.length;
  if (channels < 1) throw new Error('encodeWavPcm16 requires at least one channel.');
  const frameCount = Math.min(...channelList.map((ch) => ch.length));
  const dataLength = frameCount * channels * 2;
  const header = Buffer.alloc(44);
  header.write('RIFF', 0);
  header.writeUInt32LE(36 + dataLength, 4);
  header.write('WAVE', 8);
  header.write('fmt ', 12);
  header.writeUInt32LE(16, 16);
  header.writeUInt16LE(1, 20);
  header.writeUInt16LE(channels, 22);
  header.writeUInt32LE(sampleRate, 24);
  header.writeUInt32LE(sampleRate * channels * 2, 28);
  header.writeUInt16LE(channels * 2, 32);
  header.writeUInt16LE(16, 34);
  header.write('data', 36);
  header.writeUInt32LE(dataLength, 40);
  const pcm = Buffer.allocUnsafe(dataLength);
  let pos = 0;
  for (let i = 0; i < frameCount; i += 1) {
    for (let ch = 0; ch < channels; ch += 1) {
      pcm.writeInt16LE(channelList[ch][i], pos);
      pos += 2;
    }
  }
  return Buffer.concat([header, pcm]);
}

function readAscii(buf, start, len) {
  return buf.toString('ascii', start, start + len);
}

/**
 * Parse a RIFF WAVE buffer supporting PCM16 (format 1), G.711 A-law (format 6),
 * and G.711 μ-law (format 7), returning decoded Int16Array samples per channel.
 */
function parseWav(buffer) {
  if (!Buffer.isBuffer(buffer) || buffer.length < 44) throw new Error('Invalid WAV buffer.');
  if (readAscii(buffer, 0, 4) !== 'RIFF' || readAscii(buffer, 8, 4) !== 'WAVE') throw new Error('Not a RIFF WAVE file.');
  let offset = 12;
  let fmt = null;
  let dataOffset = null;
  let dataSize = 0;
  while (offset + 8 <= buffer.length) {
    const chunkId = readAscii(buffer, offset, 4);
    const chunkSize = buffer.readUInt32LE(offset + 4);
    const chunkStart = offset + 8;
    if (chunkId === 'fmt ') {
      if (chunkStart + 16 > buffer.length) throw new Error('Truncated WAV fmt chunk.');
      let audioFormat = buffer.readUInt16LE(chunkStart);
      const channels = buffer.readUInt16LE(chunkStart + 2);
      const sampleRate = buffer.readUInt32LE(chunkStart + 4);
      const bitsPerSample = buffer.readUInt16LE(chunkStart + 14);
      // Support WAVE_FORMAT_EXTENSIBLE (0xFFFE) by inspecting the 2-byte subformat code at offset +24.
      if (audioFormat === 0xfffe && chunkSize >= 40 && chunkStart + 26 <= buffer.length) {
        audioFormat = buffer.readUInt16LE(chunkStart + 24);
      }
      const isPcm16 = audioFormat === 1 && bitsPerSample === 16;
      const isG711 = (audioFormat === 6 || audioFormat === 7) && bitsPerSample === 8;
      if (!isPcm16 && !isG711) {
        throw new Error(`Unsupported WAV format (format=${audioFormat}, bits=${bitsPerSample}); expected PCM16 or G.711 A-law/μ-law.`);
      }
      if (channels < 1 || sampleRate < 1) throw new Error('Invalid WAV channel count or sample rate.');
      fmt = { audioFormat, channels, sampleRate, bitsPerSample };
    } else if (chunkId === 'data') {
      dataOffset = chunkStart;
      dataSize = Math.min(chunkSize, Math.max(0, buffer.length - chunkStart));
    }
    const step = chunkStart + chunkSize + (chunkSize % 2);
    if (step <= offset) break;
    offset = step;
  }
  if (!fmt || dataOffset === null) throw new Error('WAV missing fmt or data chunk.');

  const raw = buffer.subarray(dataOffset, dataOffset + dataSize);
  const bytesPerSample = fmt.audioFormat === 1 ? 2 : 1;
  const frameStride = bytesPerSample * fmt.channels;
  const frameCount = Math.floor(raw.length / frameStride);
  const channelSamples = [];

  if (fmt.audioFormat === 1) {
    for (let ch = 0; ch < fmt.channels; ch += 1) {
      const samples = new Int16Array(frameCount);
      for (let i = 0; i < frameCount; i += 1) {
        samples[i] = raw.readInt16LE((i * fmt.channels + ch) * 2);
      }
      channelSamples.push(samples);
    }
  } else {
    const table = fmt.audioFormat === 6 ? ALAW_DECODE_TABLE : MULAW_DECODE_TABLE;
    for (let ch = 0; ch < fmt.channels; ch += 1) {
      const samples = new Int16Array(frameCount);
      for (let i = 0; i < frameCount; i += 1) {
        samples[i] = table[raw[i * fmt.channels + ch]];
      }
      channelSamples.push(samples);
    }
  }

  return {
    sampleRate: fmt.sampleRate,
    channels: fmt.channels,
    audioFormat: fmt.audioFormat,
    bitsPerSample: fmt.bitsPerSample,
    channelSamples,
    duration_ms: Math.round((frameCount / fmt.sampleRate) * 1000),
  };
}

// Testing harness (README, edit 16): a recording with less audio than this holds none. Genesys can
// report a call's recording ready and still send a file with only a header or a few hundred bytes.
const MIN_RECORDING_AUDIO_MS = 1000;

/** Whether `buffer` is a WAV this parser reads holding at least MIN_RECORDING_AUDIO_MS of audio. */
function hasAudio(buffer) {
  try {
    return parseWav(buffer).duration_ms >= MIN_RECORDING_AUDIO_MS;
  } catch {
    return false;
  }
}

module.exports = {
  MIN_RECORDING_AUDIO_MS,
  hasAudio,
  alawByteToPcm16,
  downsamplePcm16,
  encodeWavPcm16,
  mulawByteToPcm16,
  parseWav,
  pcm16SampleToMulaw,
  pcm16ToMulaw,
};
