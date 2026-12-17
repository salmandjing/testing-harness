'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { hasAudio, parseWav } = require('./wav-pcm');  // edit 16
const { detectSpeechRegions } = require('./vad-energy');
const { mediaUriRows } = require('./genesys-recording-download');
const { describeError } = require('./scrub');

function interleaveStereo(left, right) {
  const n = Math.min(left.length, right.length);
  const out = Buffer.alloc(n * 4);
  for (let i = 0; i < n; i += 1) {
    out.writeInt16LE(left[i], i * 4);
    out.writeInt16LE(right[i], i * 4 + 2);
  }
  return out;
}

function wrapMonoPcm16(samples, sampleRate) {
  const pcm = Buffer.alloc(samples.length * 2);
  for (let i = 0; i < samples.length; i += 1) pcm.writeInt16LE(samples[i], i * 2);
  const header = Buffer.alloc(44);
  header.write('RIFF', 0);
  header.writeUInt32LE(36 + pcm.length, 4);
  header.write('WAVE', 8);
  header.write('fmt ', 12);
  header.writeUInt32LE(16, 16);
  header.writeUInt16LE(1, 20);
  header.writeUInt16LE(1, 22);
  header.writeUInt32LE(sampleRate, 24);
  header.writeUInt32LE(sampleRate * 2, 28);
  header.writeUInt16LE(2, 32);
  header.writeUInt16LE(16, 34);
  header.write('data', 36);
  header.writeUInt32LE(pcm.length, 40);
  return Buffer.concat([header, pcm]);
}

function wrapStereoPcm16(left, right, sampleRate) {
  const stereoBody = interleaveStereo(left, right);
  const header = Buffer.alloc(44);
  header.write('RIFF', 0);
  header.writeUInt32LE(36 + stereoBody.length, 4);
  header.write('WAVE', 8);
  header.write('fmt ', 12);
  header.writeUInt32LE(16, 16);
  header.writeUInt16LE(1, 20);
  header.writeUInt16LE(2, 22);
  header.writeUInt32LE(sampleRate, 24);
  header.writeUInt32LE(sampleRate * 4, 28);
  header.writeUInt16LE(4, 32);
  header.writeUInt16LE(16, 34);
  header.write('data', 36);
  header.writeUInt32LE(stereoBody.length, 40);
  return Buffer.concat([header, stereoBody]);
}

function reportingTurnsToTranscript(reportingTurns) {
  return (Array.isArray(reportingTurns) ? reportingTurns : []).flatMap((t) => {
    const rows = [];
    if (t.user_input && Number.isFinite(t.input_started_ms)) {
      rows.push({ speaker: 'tester', start: t.input_started_ms, end: t.input_started_ms + 400, text: t.user_input });
    }
    if (t.bot_prompts && Number.isFinite(t.ava_processing_start_ms) && Number.isFinite(t.turn_complete_ms)) {
      rows.push({ speaker: 'agent', start: t.ava_processing_start_ms, end: t.turn_complete_ms, text: t.bot_prompts });
    }
    return rows;
  });
}

function writeCanonicalStereoWav(stereoPath, { samples0, samples1, sampleRate, callerLegIndex = 0 }) {
  const swapped = callerLegIndex === 1;
  const callerSamples = swapped ? samples1 : samples0;
  const avaSamples = swapped ? samples0 : samples1;
  fs.mkdirSync(path.dirname(stereoPath), { recursive: true });
  fs.writeFileSync(stereoPath, wrapStereoPcm16(callerSamples, avaSamples, sampleRate));
  return {
    stereo_path: stereoPath,
    channel_roles: {
      ch0: 'caller',
      ch1: 'ava',
      swapped_from_raw: swapped,
      raw_caller_leg_index: swapped ? 1 : 0,
      raw_ava_leg_index: swapped ? 0 : 1,
    },
  };
}

function overlapMs(region, startMs, endMs) {
  const a = Math.max(region.start_ms, startMs);
  const b = Math.min(region.end_ms, endMs);
  return Math.max(0, b - a);
}

function assignLegRoles({ samples0, samples1, sampleRate, transcript, recordingOffsetMs = 0 }) {
  const vad0 = detectSpeechRegions(samples0, sampleRate);
  const vad1 = detectSpeechRegions(samples1, sampleRate);
  const turns = (transcript || []).filter((t) => t.text && t.end > t.start);
  let score0Caller = 0;
  let score1Caller = 0;
  for (const turn of turns) {
    const s = turn.start - recordingOffsetMs;
    const e = turn.end - recordingOffsetMs;
    if (e <= 0) continue;
    const o0 = vad0.regions.reduce((sum, r) => sum + overlapMs(r, s, e), 0);
    const o1 = vad1.regions.reduce((sum, r) => sum + overlapMs(r, s, e), 0);
    if (turn.speaker === 'tester' || turn.speaker === 'caller') {
      score0Caller += o0;
      score1Caller += o1;
    } else {
      score0Caller -= o0 * 0.35;
      score1Caller -= o1 * 0.35;
    }
  }
  const leg0IsCaller = score0Caller >= score1Caller;
  const callerLeg = leg0IsCaller ? 0 : 1;
  const avaLeg = leg0IsCaller ? 1 : 0;
  const legSimilarity = correlationSimilarity(samples0, samples1);
  const method = turns.length ? 'transcript_vad_correlation' : 'raw_order_default';
  return {
    caller_leg_index: callerLeg,
    ava_leg_index: avaLeg,
    assignment: leg0IsCaller ? '0=from_trunk(caller),1=to_trunk(ava)' : '0=to_trunk(ava),1=from_trunk(caller)',
    channel_roles: {
      ch0: 'caller',
      ch1: 'ava',
      swapped_from_raw: !leg0IsCaller,
      method,
    },
    media_uri_index_semantics: 'Object keys "0" and "1" are Genesys enumeration order, not direction; role is inferred by transcript+VAD correlation.',
    correlation_score_caller_on_leg0: Math.round(score0Caller),
    correlation_score_caller_on_leg1: Math.round(score1Caller),
    legs_identical_mix: legSimilarity > 0.98,
    vad: { leg0_regions: vad0.regions.length, leg1_regions: vad1.regions.length },
    _vad: { 0: vad0, 1: vad1 },
    _samples: { 0: samples0, 1: samples1 },
    sample_rate_hz: sampleRate,
  };
}

function correlationSimilarity(a, b) {
  const n = Math.min(a.length, b.length, 8000 * 30);
  if (n < 100) return 0;
  let dot = 0;
  let na = 0;
  let nb = 0;
  for (let i = 0; i < n; i += 8) {
    const x = a[i];
    const y = b[i];
    dot += x * y;
    na += x * x;
    nb += y * y;
  }
  if (!na || !nb) return 0;
  return dot / Math.sqrt(na * nb);
}

async function downloadLegBuffers(client, body) {
  const list = mediaUriRows(body);
  const buffers = [];
  for (let i = 0; i < list.length; i += 1) {
    const uri = list[i]?.mediaUri || list[i]?.uri;
    if (!uri) continue;
    const buffer = await client.fetchBinaryAbsolute(uri);
    buffers.push({ index: i, buffer, parsed: parseWav(buffer) });
  }
  return buffers;
}

async function fetchRecordingJsonDescriptor(client, conversationId, recordingId) {
  const apiPath = `/api/v2/conversations/${encodeURIComponent(conversationId)}/recordings/${encodeURIComponent(recordingId)}`;
  const { body, status } = await client.request('GET', apiPath, { query: { formatId: 'WAV' } });
  return { status, body: body && typeof body === 'object' ? body : null };
}

async function saveSlotRecordingLegs({
  client,
  conversationId,
  recordingId,
  outDir,
  slotId,
  recordingBody,
  roleAssignment = null,
  transcript = null,
  reportingTurns = null,
  recordingOffsetMs = null,
  recordingStartIso = null,
  conversationStartIso = null,
}) {
  try {
    let body = recordingBody;
    if (!body) {
      const result = await fetchRecordingJsonDescriptor(client, conversationId, recordingId);
      body = result.body;
    }
    if (!body) throw new Error('Recording descriptor missing.');
    const legs = await downloadLegBuffers(client, body);
    if (legs.length < 2) throw new Error('Expected two mediaUri legs.');
    if (!legs.every((leg) => hasAudio(leg.buffer))) throw new Error('Recording has no audio yet.');  // edit 16
    fs.mkdirSync(outDir, { recursive: true });
    const summaries = [];
    for (const leg of legs) {
      const name = `${slotId}.leg${leg.index}.wav`;
      fs.writeFileSync(path.join(outDir, name), leg.buffer);
      summaries.push({ leg_index: leg.index, file: name, channels: leg.parsed.channels, duration_ms: leg.parsed.duration_ms, sample_rate_hz: leg.parsed.sampleRate });
    }
    const { channelSamples, sampleRate } = legs[0].parsed;
    const samples0 = channelSamples[0];
    const samples1 = legs[1].parsed.channelSamples[0];
    const identical = correlationSimilarity(samples0, samples1) > 0.98;

    let callerLegIndex = 0;
    let method = 'raw_order_default';
    let computedRoles = null;
    if (roleAssignment && Number.isInteger(roleAssignment.caller_leg_index)) {
      callerLegIndex = roleAssignment.caller_leg_index === 1 ? 1 : 0;
      method = roleAssignment.channel_roles?.method || roleAssignment.method || 'explicit_role_assignment';
    } else {
      const effectiveTranscript = (Array.isArray(transcript) && transcript.length)
        ? transcript
        : reportingTurnsToTranscript(reportingTurns);
      if (effectiveTranscript.length) {
        const recStart = Date.parse(recordingStartIso);
        const convStart = Date.parse(conversationStartIso);
        const offset = Number.isFinite(recordingOffsetMs)
          ? recordingOffsetMs
          : (Number.isFinite(recStart) && Number.isFinite(convStart) ? recStart - convStart : 0);
        computedRoles = assignLegRoles({
          samples0,
          samples1,
          sampleRate,
          transcript: effectiveTranscript,
          recordingOffsetMs: offset,
        });
        callerLegIndex = computedRoles.caller_leg_index;
        method = computedRoles.channel_roles.method;
      }
    }

    const swappedFromRaw = callerLegIndex === 1;
    const channel_roles = {
      ch0: 'caller',
      ch1: 'ava',
      swapped_from_raw: swappedFromRaw,
      method,
    };

    let stereoPath = null;
    if (!identical) {
      stereoPath = path.join(outDir, `${slotId}.stereo.wav`);
      writeCanonicalStereoWav(stereoPath, { samples0, samples1, sampleRate, callerLegIndex });
    }
    return {
      ok: true,
      mode: identical ? 'identical_mono_legs' : 'dual_mono_legs',
      channel_roles,
      roles: computedRoles,
      summary: {
        slot_id: slotId,
        legs: summaries,
        identical_mix: identical,
        stereo_file: stereoPath ? path.basename(stereoPath) : null,
        channel_roles,
      },
    };
  } catch (error) {
    return { ok: false, error: describeError(error) };
  }
}

function regionMidMs(region) {
  return Math.round((region.start_ms + region.end_ms) / 2);
}

function buildRecordingTimeline({ assignment, transcript, recordingStartIso, conversationStartIso, textMax = 120 }) {
  const recStart = Date.parse(recordingStartIso);
  const convStart = Date.parse(conversationStartIso);
  const recordingOffsetMs = Number.isFinite(recStart) && Number.isFinite(convStart) ? recStart - convStart : 0;
  const roles = assignLegRoles({
    samples0: assignment._samples[0],
    samples1: assignment._samples[1],
    sampleRate: assignment.sample_rate_hz,
    transcript,
    recordingOffsetMs,
  });
  const callerVad = roles._vad[roles.caller_leg_index];
  const avaVad = roles._vad[roles.ava_leg_index];
  const events = [];
  for (const r of callerVad.regions) {
    events.push({ speaker: 'caller', start_ms: recordingOffsetMs + r.start_ms, end_ms: recordingOffsetMs + r.end_ms, source: 'recording_vad' });
  }
  for (const r of avaVad.regions) {
    events.push({ speaker: 'ava', start_ms: recordingOffsetMs + r.start_ms, end_ms: recordingOffsetMs + r.end_ms, source: 'recording_vad' });
  }
  events.sort((a, b) => a.start_ms - b.start_ms);
  const utterances = (transcript || []).filter((t) => t.text).map((t) => ({
    speaker: t.speaker === 'tester' ? 'caller' : 'ava',
    xai_start_ms: t.start,
    xai_end_ms: t.end,
    text: String(t.text).slice(0, textMax),
    approx: Boolean(t.approx),
  }));
  const deviations = [];
  for (const u of utterances) {
    const pool = u.speaker === 'caller' ? callerVad.regions : avaVad.regions;
    let best = null;
    let bestDist = Infinity;
    for (const r of pool) {
      const mid = regionMidMs(r) + recordingOffsetMs;
      const dist = Math.abs(mid - (u.xai_start_ms + u.xai_end_ms) / 2);
      if (dist < bestDist) {
        bestDist = dist;
        best = r;
      }
    }
    if (best) {
      deviations.push({
        speaker: u.speaker,
        xai_mid_ms: Math.round((u.xai_start_ms + u.xai_end_ms) / 2),
        recording_mid_ms: recordingOffsetMs + regionMidMs(best),
        delta_ms: Math.round((recordingOffsetMs + regionMidMs(best)) - ((u.xai_start_ms + u.xai_end_ms) / 2)),
        text_snippet: u.text.slice(0, 60),
      });
    }
  }
  const deltas = deviations.map((d) => d.delta_ms).filter(Number.isFinite);
  return {
    authoritative: true,
    recording_offset_ms: recordingOffsetMs,
    leg_roles: {
      caller_leg_index: roles.caller_leg_index,
      ava_leg_index: roles.ava_leg_index,
      assignment: roles.assignment,
      identical_mix: roles.legs_identical_mix,
      media_uri_index_semantics: roles.media_uri_index_semantics,
    },
    events,
    utterances,
    xai_vs_recording: {
      samples: deviations.length,
      mean_abs_delta_ms: deltas.length ? Math.round(deltas.reduce((a, b) => a + Math.abs(b), 0) / deltas.length) : null,
      max_abs_delta_ms: deltas.length ? Math.max(...deltas.map((d) => Math.abs(d))) : null,
      details: deviations,
    },
  };
}

module.exports = {
  assignLegRoles,
  buildRecordingTimeline,
  interleaveStereo,
  reportingTurnsToTranscript,
  saveSlotRecordingLegs,
  wrapStereoPcm16,
  writeCanonicalStereoWav,
};