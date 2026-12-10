'use strict';

/** Poll recordingmetadata until trunk audio is AVAILABLE or timeout. Metadata only — no media URIs. */

const ALLOWED_META_KEYS = ['id', 'media', 'mediaSubtype', 'fileState', 'startTime', 'endTime', 'channelCount'];

function sanitizeRecordingRow(row) {
  if (!row || typeof row !== 'object') return null;
  const output = {};
  for (const key of ALLOWED_META_KEYS) {
    if (row[key] !== undefined && row[key] !== null) output[key] = row[key];
  }
  return Object.keys(output).length ? output : null;
}

function pickTrunkRecording(list) {
  const rows = Array.isArray(list) ? list : [];
  return rows.find((r) => r.mediaSubtype === 'Trunk' && r.fileState === 'AVAILABLE')
    || rows.find((r) => r.media === 'audio' && r.fileState === 'AVAILABLE')
    || rows.find((r) => r.fileState === 'AVAILABLE')
    || null;
}

async function fetchRecordingMetadataList(client, conversationId) {
  const { body } = await client.request('GET', `/api/v2/conversations/${encodeURIComponent(conversationId)}/recordingmetadata`);
  return Array.isArray(body) ? body : [];
}

async function pollRecordingMetadata(client, conversationId, { maxWaitMs = 300000, intervalMs = 15000 } = {}) {
  const deadline = Date.now() + maxWaitMs;
  let attempts = 0;
  let lastState = null;
  while (Date.now() <= deadline) {
    attempts += 1;
    let list;
    try {
      list = await fetchRecordingMetadataList(client, conversationId);
    } catch (error) {
      if (error?.status === 404) {
        return { available: false, count: 0, attempts, source: 'recordingmetadata', note: 'No recording metadata (404).' };
      }
      throw error;
    }
    const pick = pickTrunkRecording(list);
    lastState = pick?.fileState || (list[0]?.fileState ?? null);
    if (pick) {
      const row = sanitizeRecordingRow(pick);
      return {
        available: true,
        count: list.length,
        recording_id: row?.id || null,
        file_state: row?.fileState || null,
        media_subtype: row?.mediaSubtype || null,
        start_time: row?.startTime || null,
        end_time: row?.endTime || null,
        channel_count: row?.channelCount ?? null,
        attempts,
        source: 'recordingmetadata',
        precision_ms: 1,
        note: 'Trunk recording metadata AVAILABLE; media URIs are not stored.',
      };
    }
  if (Date.now() + intervalMs > deadline) break;
    await client.sleep(intervalMs);
  }
  return {
    available: false,
    count: 0,
    attempts,
    last_file_state: lastState,
    source: 'recordingmetadata',
    note: `No AVAILABLE trunk recording within ${maxWaitMs} ms (poll via recordingmetadata).`,
  };
}

async function recordingFacts(client, conversationId, pollOptions = null) {
  if (pollOptions === false) {
    const list = await fetchRecordingMetadataList(client, conversationId).catch((error) => {
      if (error?.status === 404) return [];
      throw error;
    });
    const pick = pickTrunkRecording(list);
    if (!pick) {
      return { available: false, count: list.length, source: 'recordingmetadata', note: 'No AVAILABLE trunk recording on single read.' };
    }
    const row = sanitizeRecordingRow(pick);
    return {
      available: true,
      count: list.length,
      recording_id: row?.id || null,
      file_state: row?.fileState || null,
      media_subtype: row?.mediaSubtype || null,
      start_time: row?.startTime || null,
      end_time: row?.endTime || null,
      channel_count: row?.channelCount ?? null,
      source: 'recordingmetadata',
    };
  }
  return pollRecordingMetadata(client, conversationId, pollOptions || { maxWaitMs: 120000, intervalMs: 10000 });
}

module.exports = {
  ALLOWED_META_KEYS,
  fetchRecordingMetadataList,
  pollRecordingMetadata,
  recordingFacts,
  sanitizeRecordingRow,
};