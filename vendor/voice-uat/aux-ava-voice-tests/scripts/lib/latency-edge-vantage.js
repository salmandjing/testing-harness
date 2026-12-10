'use strict';

const { parseWav } = require('./wav-pcm');
const { detectSpeechRegions, firstRegionStartAfter, lastRegionEndBefore } = require('./vad-energy');
const { pickReportingTurn } = require('./latency-decomposition');

function thinkingDurationMs(turn) {
  if (Number.isFinite(turn.ava_processing_ms)) return Math.max(0, Math.round(turn.ava_processing_ms));
  if (Number.isFinite(turn.ava_processing_start_ms) && Number.isFinite(turn.turn_complete_ms)) {
    return Math.max(0, Math.round(turn.turn_complete_ms - turn.ava_processing_start_ms));
  }
  return null;
}

const GENESYS_MS_PRECISION = 1;
const GROK_TO_GENESYS_PRECISION = 300;
const VAD_PRECISION_MS = 10;

/** Resolve stereo channel indices from explicit channelRoles (canonical default: ch0 = caller, ch1 = ava). */
function resolveStereoChannels(channelRoles) {
  if (channelRoles && typeof channelRoles === 'object') {
    if (channelRoles.ch0 === 'ava' && channelRoles.ch1 === 'caller') {
      return { callerIdx: 1, avaIdx: 0, roles: { ch0: 'ava', ch1: 'caller' } };
    }
    if (channelRoles.ch0 === 'caller' && channelRoles.ch1 === 'ava') {
      return { callerIdx: 0, avaIdx: 1, roles: { ch0: 'caller', ch1: 'ava' } };
    }
    if (Number.isInteger(channelRoles.caller_channel) && Number.isInteger(channelRoles.ava_channel)) {
      const callerIdx = channelRoles.caller_channel === 1 ? 1 : 0;
      const avaIdx = channelRoles.ava_channel === 0 ? 0 : 1;
      return {
        callerIdx,
        avaIdx,
        roles: callerIdx === 0 ? { ch0: 'caller', ch1: 'ava' } : { ch0: 'ava', ch1: 'caller' },
      };
    }
  }
  return { callerIdx: 0, avaIdx: 1, roles: { ch0: 'caller', ch1: 'ava' } };
}

/** Canonical stereo order: ch0 = caller (toward trunk), ch1 = AVA (from Genesys), overridable via channelRoles. */
function analyzeWavDualVantage(buffer, { recordingStartIso, conversationStartIso, vadOptions, channelRoles = null } = {}) {
  const parsed = parseWav(buffer);
  const recStart = Date.parse(recordingStartIso);
  const convStart = Date.parse(conversationStartIso);
  const recording_offset_ms = Number.isFinite(recStart) && Number.isFinite(convStart) ? recStart - convStart : null;
  const { callerIdx, avaIdx, roles } = resolveStereoChannels(channelRoles);
  const callerSamples = parsed.channelSamples[callerIdx] || parsed.channelSamples[0];
  const avaSamples = parsed.channelSamples[avaIdx] || parsed.channelSamples[1] || parsed.channelSamples[0];
  const vadCaller = detectSpeechRegions(callerSamples, parsed.sampleRate, vadOptions);
  const vadAva = detectSpeechRegions(avaSamples, parsed.sampleRate, vadOptions);
  return {
    sample_rate_hz: parsed.sampleRate,
    channels: parsed.channels,
    duration_ms: parsed.duration_ms,
    recording_offset_ms,
    channel_roles: roles,
    vad: {
      caller: { regions: vadCaller.regions.length, threshold_db: vadCaller.threshold_db, precision_ms: vadCaller.precision_ms },
      ava: { regions: vadAva.regions.length, threshold_db: vadAva.threshold_db, precision_ms: vadAva.precision_ms },
    },
    _vadCaller: vadCaller,
    _vadAva: vadAva,
  };
}

function grokMsToGenesys(grokMs, anchors) {
  const basis = anchors?.genesys_customer_interact_start_ms ?? anchors?.genesys_to_grok_basis_ms;
  if (!Number.isFinite(grokMs) || !Number.isFinite(basis)) return null;
  return Math.round(basis + grokMs);
}

function recordingMsToGenesys(recordingLocalMs, recordingOffsetMs) {
  if (!Number.isFinite(recordingLocalMs) || !Number.isFinite(recordingOffsetMs)) return null;
  return Math.round(recordingOffsetMs + recordingLocalMs);
}

function buildTurnEdgeMetrics({
  gap,
  matched,
  vantage,
  anchors,
  recordingStartIso,
  conversationStartIso,
}) {
  const { turn } = matched;
  const grokCallerEnd = gap.grok_caller_end_ms;
  const genesysCallerExpected = grokMsToGenesys(grokCallerEnd, anchors);
  const avaCreated = turn.ava_processing_start_ms;
  const avaCompleted = turn.turn_complete_ms;
  const vadCaller = vantage._vadCaller;
  const vadAva = vantage._vadAva;
  const recOffset = vantage.recording_offset_ms;
  const searchFrom = genesysCallerExpected != null ? genesysCallerExpected - recOffset - 2000 : 0;
  const callerRegion = genesysCallerExpected != null
    ? lastRegionEndBefore(vadCaller.regions, genesysCallerExpected - recOffset)
    : null;
  const avaSearchMs = avaCompleted != null ? avaCompleted - recOffset : searchFrom;
  const avaRegion = firstRegionStartAfter(vadAva.regions, Math.max(0, avaSearchMs - 500));
  const vadCallerEndGenesys = callerRegion ? recordingMsToGenesys(callerRegion.end_ms, recOffset) : null;
  const vadAvaStartGenesys = avaRegion ? recordingMsToGenesys(avaRegion.start_ms, recOffset) : null;
  const edge_gap_ms = vadCallerEndGenesys != null && vadAvaStartGenesys != null
    ? vadAvaStartGenesys - vadCallerEndGenesys
    : null;
  const endpointing_ms = vadCallerEndGenesys != null && avaCreated != null ? avaCreated - vadCallerEndGenesys : null;
  const thinking_ms = thinkingDurationMs(turn);
  const voice_start_ms = vadAvaStartGenesys != null && avaCompleted != null ? vadAvaStartGenesys - avaCompleted : null;
  const network_harness_ms = edge_gap_ms != null ? gap.customer_perceived_ms - edge_gap_ms : null;
  const unreliable = [];
  if (edge_gap_ms != null && gap.customer_perceived_ms != null && Math.abs(network_harness_ms) > gap.customer_perceived_ms + 500) {
    unreliable.push('edge_gap_vs_customer_inconsistent');
  }
  if (endpointing_ms != null && endpointing_ms < 0) unreliable.push('endpointing_negative');
  if (voice_start_ms != null && voice_start_ms < 0) unreliable.push('voice_start_before_dateCompleted');
  if (thinking_ms != null && avaCreated != null && avaCompleted != null && thinking_ms < 0) unreliable.push('thinking_negative');
  const transcript_delta_ms = genesysCallerExpected != null && vadCallerEndGenesys != null
    ? vadCallerEndGenesys - genesysCallerExpected
    : null;
  return {
    edge_gap_ms,
    edge_gap_precision_ms: VAD_PRECISION_MS,
    endpointing_ms,
    ava_thinking_ms: thinking_ms,
    voice_start_ms,
    network_harness_ms,
    vad_caller_end_genesys_ms: vadCallerEndGenesys,
    vad_ava_start_genesys_ms: vadAvaStartGenesys,
    genesys_date_created_ms: avaCreated,
    genesys_date_completed_ms: avaCompleted,
    transcript_vs_vad_caller_end_ms: transcript_delta_ms,
    unreliable_edge: unreliable.length > 0,
    unreliable_edge_reasons: unreliable,
    precision: {
      customer_perceived_ms: gap.customer_precision_ms,
      genesys_timestamps_ms: GENESYS_MS_PRECISION,
      vad_ms: VAD_PRECISION_MS,
      grok_to_genesys_ms: GROK_TO_GENESYS_PRECISION,
    },
  };
}

function mergeEdgeIntoDecomposition(decomposition, edgeByTurn) {
  if (!decomposition?.per_turn?.length) return decomposition;
  for (const row of decomposition.per_turn) {
    const edge = edgeByTurn.get(row.genesys_turn_index);
    if (!edge || row.unreliable_match) continue;
    Object.assign(row, {
      edge_gap_ms: edge.edge_gap_ms,
      endpointing_ms: edge.endpointing_ms,
      voice_start_ms: edge.voice_start_ms,
      network_harness_ms: edge.network_harness_ms,
      ava_at_edge_ms: edge.edge_gap_ms,
      transcript_vs_vad_caller_end_ms: edge.transcript_vs_vad_caller_end_ms,
      unreliable_edge: edge.unreliable_edge,
      unreliable_edge_reasons: edge.unreliable_edge_reasons,
      edge_precision: edge.precision,
    });
    if (edge.unreliable_edge) {
      row.unreliable_match = true;
      row.unreliable_reason = (row.unreliable_reason ? `${row.unreliable_reason}; ` : '') + edge.unreliable_edge_reasons.join(', ');
    }
  }
  decomposition.model = 'dual_vantage';
  decomposition.methodology =
    'Customer-perceived gap (AI caller ±300 ms); AVA at SIP trunk edge from dual-channel VAD (±10 ms/frame); Genesys reporting turns on conversation clock (±1 ms). Splits: endpointing (caller VAD end → dateCreated), thinking incl. tools (dateCreated → dateCompleted), voice start (dateCompleted → AVA VAD). Network+harness = customer − edge_gap (advisory).';
  decomposition.measurable.endpointing_vs_voice_split = 'measured at trunk edge when recording available';
  return decomposition;
}

function analyzeCallEdgeVantage({ wavBuffer, genesysFacts, gaps, channelRoles = null }) {
  const recording = genesysFacts?.recording;
  if (!wavBuffer || !recording?.start_time) return null;
  const resolvedRoles = channelRoles || genesysFacts?.recording_download?.channel_roles || null;
  const full = analyzeWavDualVantage(wavBuffer, {
    recordingStartIso: recording.start_time,
    conversationStartIso: genesysFacts.conversation_start,
    channelRoles: resolvedRoles,
  });
  if (full.channels < 2) {
    return {
      vantage_summary: { ...full, dual_channel_required: true, note: 'Trunk recording WAV is not stereo; edge VAD requires two channels.' },
      edge_by_turn: {},
    };
  }
  const vantage = { ...full };
  delete vantage._vadCaller;
  delete vantage._vadAva;
  const turns = genesysFacts.reporting_turns || [];
  const anchors = genesysFacts.clock_anchors || {};
  const used = new Set();
  let lastTurn = 0;
  const edgeByTurn = new Map();
  for (const gap of gaps) {
    const matched = pickReportingTurn(gap, turns, used, anchors.anchor_uncertainty_ms, lastTurn);
    if (!matched) continue;
    lastTurn = matched.turn.turn_index;
    const edge = buildTurnEdgeMetrics({
      gap,
      matched,
      vantage: full,
      anchors,
      recordingStartIso: recording.start_time,
      conversationStartIso: genesysFacts.conversation_start,
    });
    edgeByTurn.set(matched.turn.turn_index, edge);
  }
  return { vantage_summary: vantage, edge_by_turn: Object.fromEntries(edgeByTurn) };
}

module.exports = {
  analyzeCallEdgeVantage,
  analyzeWavDualVantage,
  buildTurnEdgeMetrics,
  mergeEdgeIntoDecomposition,
  resolveStereoChannels,
};