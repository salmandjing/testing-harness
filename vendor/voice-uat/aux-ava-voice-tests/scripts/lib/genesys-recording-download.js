'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { describeError } = require('./scrub');
const { hasAudio, parseWav } = require('./wav-pcm');  // edit 16

const READY_STATES = new Set(['AVAILABLE', 'RESTORED', 'ARCHIVED']);

function denyByDefaultSummary(slotId, parsed) {
  return {
    slot_id: slotId,
    file: path.basename(String(slotId)),
    duration_ms: parsed?.duration_ms ?? null,
    channels: parsed?.channels ?? null,
    sample_rate_hz: parsed?.sampleRate ?? null,
  };
}

function mediaUriRows(body) {
  const raw = body?.mediaUris;
  if (!raw) return [];
  if (Array.isArray(raw)) return raw;
  if (typeof raw === 'object') return Object.values(raw);
  return [];
}

function extractMediaUri(body) {
  if (!body) return null;
  if (typeof body.mediaUri === 'string') return body.mediaUri;
  if (typeof body.downloadUri === 'string') return body.downloadUri;
  const list = mediaUriRows(body);
  if (!list.length) return null;
  const wav = list.find((row) => String(row?.mediaFormat || row?.format || '').toUpperCase().includes('WAV'));
  return wav?.mediaUri || wav?.uri || list[0]?.mediaUri || list[0]?.uri || null;
}

async function fetchRecordingDescriptor(client, conversationId, recordingId, { pollAttempts = 24, pollMs = 5000 } = {}) {
  if (typeof client.fetchConversationRecordingWav !== 'function') {
    const apiPath = `/api/v2/conversations/${encodeURIComponent(conversationId)}/recordings/${encodeURIComponent(recordingId)}`;
    for (let i = 0; i < pollAttempts; i += 1) {
      const { body } = await client.request('GET', apiPath, { query: { formatId: 'WAV' } });
      const uri = extractMediaUri(body);
      if (uri) return { kind: 'uri', uri };
      const state = body?.state || body?.fileState || null;
      if (state && !READY_STATES.has(state) && i < pollAttempts - 1) {
        await client.sleep(pollMs);
        continue;
      }
      if (i < pollAttempts - 1) await client.sleep(pollMs);
    }
    return { kind: 'none' };
  }
  for (let i = 0; i < pollAttempts; i += 1) {
    const result = await client.fetchConversationRecordingWav(conversationId, recordingId);
    if (result.kind === 'binary' && result.buffer?.length > 44) return { kind: 'binary', buffer: result.buffer };
    const body = result.kind === 'json' ? result.body : null;
    const uri = extractMediaUri(body);
    if (uri && mediaUriRows(body).length <= 1) return { kind: 'uri', uri };
    if (mediaUriRows(body).length > 0 && (body?.fileState === 'AVAILABLE' || body?.state === 'AVAILABLE')) {
      return { kind: 'json', body };
    }
    const state = body?.state || body?.fileState || null;
    const retryable = (result.status === 404 || result.status === 425 || result.status === 202)
      || (state && !READY_STATES.has(state));
    if (retryable && i < pollAttempts - 1) {
      await client.sleep(pollMs);
      continue;
    }
    if (uri) return { kind: 'uri', uri };
    if (i < pollAttempts - 1) await client.sleep(pollMs);
  }
  return { kind: 'none' };
}

async function bestWavFromMediaRows(client, body) {
  const list = mediaUriRows(body);
  let best = null;
  let bestChannels = 0;
  for (const row of list) {
    const uri = row?.mediaUri || row?.uri;
    if (!uri) continue;
    const buffer = await client.fetchBinaryAbsolute(uri);
    let parsed;
    try {
      parsed = parseWav(buffer);
    } catch {
      continue;
    }
    if (parsed.channels > bestChannels) {
      bestChannels = parsed.channels;
      best = buffer;
    }
    if (bestChannels >= 2) break;
  }
  return best;
}

async function downloadTrunkRecordingWav(client, conversationId, recordingId) {
  const descriptor = await fetchRecordingDescriptor(client, conversationId, recordingId);
  if (descriptor.kind === 'binary') return descriptor.buffer;
  if (descriptor.kind === 'uri') return client.fetchBinaryAbsolute(descriptor.uri);
  if (descriptor.kind === 'json' && descriptor.body) {
    const multi = await bestWavFromMediaRows(client, descriptor.body);
    if (multi) return multi;
  }
  throw new Error('Recording WAV not ready.');
}

async function saveSlotRecording({ client, conversationId, recordingId, outFile, slotId, dryRun = false }) {
  try {
    if (dryRun) {
      const fake = Buffer.alloc(44);
      fake.write('RIFF', 0);
      return { ok: true, dry_run: true, summary: denyByDefaultSummary(slotId, { duration_ms: 0, channels: 2, sampleRate: 8000 }) };
    }
    const buffer = await downloadTrunkRecordingWav(client, conversationId, recordingId);
    if (!hasAudio(buffer)) throw new Error('Recording has no audio yet.');  // edit 16
    fs.mkdirSync(path.dirname(outFile), { recursive: true });
    fs.writeFileSync(outFile, buffer);
    const parsed = parseWav(buffer);
    return { ok: true, summary: { ...denyByDefaultSummary(slotId, parsed), file: path.basename(outFile) } };
  } catch (error) {
    return { ok: false, error: describeError(error) };
  }
}

module.exports = {
  denyByDefaultSummary,
  downloadTrunkRecordingWav,
  extractMediaUri,
  fetchRecordingDescriptor,
  mediaUriRows,
  saveSlotRecording,
};