'use strict';

const { computeMetrics } = require('./metrics');

const CUSTOMER_PRECISION = Object.freeze({
  playback_events: 300,
  audio_bytes: 300,
  live_timeline: 400,
  genesys_recording: 150,
  text_estimate: 800,
  unknown: 500,
});
const GENESYS_TURN_PRECISION_MS = 100;
const MATCH_TOLERANCE_MS = 150;
const DUAL_VANTAGE_MAX_UNCERTAINTY_MS = 300;
const MATCH_SCORE_MIN = 0.12;

function normalizeTokens(text) {
  return String(text || '')
    .toLowerCase()
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .replace(/[^\p{L}\p{N}\s]/gu, ' ')
    .split(/\s+/)
    .filter((word) => word.length > 3);
}

function tokenOverlap(left, right) {
  const a = new Set(normalizeTokens(left));
  const b = new Set(normalizeTokens(right));
  if (!a.size || !b.size) return 0;
  let hit = 0;
  for (const token of a) if (b.has(token)) hit += 1;
  return hit / Math.max(a.size, b.size);
}

function callerTurnForGap(call, gap) {
  const turns = (call?.transcript || []).filter((turn) => turn.speaker === 'tester' && turn.kind !== 'barge_in');
  return turns.find((turn) => Math.abs(turn.end - gap.caller_end_ms) < 400) || null;
}

function customerGapRows(call, silencePlan = []) {
  const metrics = computeMetrics(call, silencePlan);
  return (metrics.response_gap_details || []).map((gap, index) => ({
    turn_index: index + 1,
    agent_turn: gap.agent_turn,
    customer_perceived_ms: gap.ms,
    customer_precision_ms: CUSTOMER_PRECISION[call?.timing_source] || CUSTOMER_PRECISION.unknown,
    customer_source: call?.timing_source || 'unknown',
    classification: gap.classification,
    caller_snippet: gap.caller_snippet,
    agent_snippet: gap.agent_snippet,
    grok_caller_end_ms: gap.caller_end_ms,
    grok_agent_start_ms: gap.agent_start_ms,
  }));
}

function thinkingDurationMs(turn) {
  if (Number.isFinite(turn.ava_processing_ms)) return Math.max(0, Math.round(turn.ava_processing_ms));
  if (Number.isFinite(turn.ava_processing_start_ms) && Number.isFinite(turn.turn_complete_ms)) {
    return Math.max(0, Math.round(turn.turn_complete_ms - turn.ava_processing_start_ms));
  }
  return null;
}

function toolMsFromTurn(turn) {
  if (Number.isFinite(turn.tool_ms)) return Math.max(0, Math.round(turn.tool_ms));
  if (Array.isArray(turn.tools) && turn.tools.length) {
    const sum = turn.tools.map((tool) => Number(tool?.latency_ms ?? tool?.latencyMs)).filter(Number.isFinite).reduce((a, b) => a + b, 0);
    if (sum > 0) return Math.round(sum);
  }
  return 0;
}

function propagatedSpeechHandlingPrecision(customerPrecision, thinkingKnown) {
  const thinking = thinkingKnown ? GENESYS_TURN_PRECISION_MS : GENESYS_TURN_PRECISION_MS * 2;
  return Math.round(Math.sqrt(customerPrecision ** 2 + thinking ** 2));
}

/** Content + order match; timing only as tie-break within anchor uncertainty (Genesys order). */
function pickReportingTurn(gap, turns, used, anchorUncertaintyMs, lastTurnIndex = 0) {
  const eligible = turns.filter(
    (turn) => !used.has(turn.turn_index) && thinkingDurationMs(turn) !== null && turn.turn_index >= lastTurnIndex,
  );
  if (!eligible.length) return null;
  const candidates = eligible
    .map((turn) => {
      let score = tokenOverlap(gap.agent_snippet, turn.prompt_snippet) * 2;
      if (turn.ask_result === 'AgentRequestedByUser' && /escalation|persona|pass/i.test(gap.agent_snippet || '')) score += 0.25;
      if (gap.classification === 'first_answer_after_greeting' && !turn.prompt_snippet) score -= 0.2;
      const orderBonus = 1 / (1 + turn.turn_index * 0.02);
      score += orderBonus * 0.05;
      return { turn, score };
    })
    .filter((row) => row.score >= MATCH_SCORE_MIN)
    .sort((left, right) => right.score - left.score || left.turn.turn_index - right.turn.turn_index);
  const best = candidates[0];
  const second = candidates[1];
  if (!best) return null;
  if (second && Math.abs(best.score - second.score) < 0.08 && Number.isFinite(anchorUncertaintyMs)) {
    const preferEarlier = best.turn.turn_index < second.turn.turn_index ? best : second;
    used.add(preferEarlier.turn.turn_index);
    return { turn: preferEarlier.turn, score: preferEarlier.score };
  }
  used.add(best.turn.turn_index);
  return { turn: best.turn, score: best.score };
}

function computeTurnComponents(gap, matched, oneWay, dualVantage) {
  const customer = gap.customer_perceived_ms;
  const { turn, score } = matched;
  const ava_thinking_ms = thinkingDurationMs(turn);
  const ava_tool_ms = toolMsFromTurn(turn);
  const ow = Number.isFinite(oneWay) ? oneWay : 0;
  const network_ms = Math.round(ow * 2);
  const tolerance = MATCH_TOLERANCE_MS + (gap.customer_precision_ms || 300) * 0.25;
  const knownThinking = Number.isFinite(ava_thinking_ms);
  const ava_speech_handling_ms = knownThinking ? Math.round(customer - ava_thinking_ms - network_ms) : null;
  const ava_speech_handling_precision_ms = knownThinking ? propagatedSpeechHandlingPrecision(gap.customer_precision_ms, true) : null;
  const coreMs = (ava_thinking_ms || 0) + network_ms;
  let unreliable_match = false;
  let unreliable_reason = null;
  if (!knownThinking) {
    unreliable_match = true;
    unreliable_reason = 'Missing Genesys dateCreated/dateCompleted duration.';
  } else if (coreMs > customer + tolerance) {
    unreliable_match = true;
    unreliable_reason = `thinking+network (${coreMs} ms) exceeds customer gap (${customer} ms); likely wrong turn match.`;
  } else if (ava_speech_handling_ms < -tolerance) {
    unreliable_match = true;
    unreliable_reason = `Derived speech handling negative (${ava_speech_handling_ms} ms); turn likely mismatched.`;
  }
  const splitAllowed = dualVantage?.enabled && (dualVantage.alignment_uncertainty_ms ?? Infinity) <= DUAL_VANTAGE_MAX_UNCERTAINTY_MS;
  const row = {
    customer_perceived_ms: customer,
    customer_source: gap.customer_source,
    customer_precision_ms: gap.customer_precision_ms,
    ava_thinking_ms,
    ava_thinking_precision_ms: GENESYS_TURN_PRECISION_MS,
    ava_tool_ms,
    ava_tool_precision_note: 'From reporting turn tool_ms when present; GC-AVA-Explainability Jobs trace not wired in this skill yet.',
    network_ms,
    network_precision_ms: ow > 0 ? Math.round(ow) : null,
    ava_speech_handling_ms,
    ava_speech_handling_precision_ms,
    ava_speech_handling_derived: true,
    unreliable_match,
    unreliable_reason,
    classification: gap.classification,
    agent_turn: gap.agent_turn,
    genesys_turn_index: turn.turn_index,
    match_score: score,
  };
  if (splitAllowed) {
    row.dual_vantage_split_pending = true;
    row.note = 'Recording dual-vantage can split speech handling into endpointing vs voice start when media downloader exists.';
  }
  return row;
}

function decomposeCallLatency({ call, genesysFacts, silencePlan = [] }) {
  const gaps = customerGapRows(call, silencePlan);
  const turns = (genesysFacts?.reporting_turns || []).filter((turn) => thinkingDurationMs(turn) !== null);
  const anchors = genesysFacts?.clock_anchors || {};
  const oneWay = genesysFacts?.trunk_media?.estimated_oneway_trunk_ms ?? null;
  const recording = genesysFacts?.recording || null;
  const alignmentUncertainty = anchors.anchor_uncertainty_ms ?? null;
  const edgeTurns = genesysFacts?.edge_vantage?.edge_by_turn && typeof genesysFacts.edge_vantage.edge_by_turn === 'object'
    ? Object.keys(genesysFacts.edge_vantage.edge_by_turn).length
    : 0;
  const dualChannelBlocked = genesysFacts?.edge_vantage?.vantage_summary?.dual_channel_required === true;
  const dualVantage = recording?.available
    ? {
      enabled: edgeTurns > 0,
      status: edgeTurns > 0 ? 'edge_analyzed' : dualChannelBlocked ? 'mono_wav' : 'metadata_only',
      alignment_uncertainty_ms: alignmentUncertainty,
      refines: edgeTurns > 0 ? ['ava_speech_handling_ms', 'endpointing_vs_voice_split', 'edge_gap_ms'] : [],
    }
    : { enabled: false, status: 'no_recording_metadata', alignment_uncertainty_ms: alignmentUncertainty };
  const used = new Set();
  let lastTurnIndex = 0;
  const perTurn = [];
  for (const gap of gaps) {
    const matched = pickReportingTurn(gap, turns, used, alignmentUncertainty, lastTurnIndex);
    if (!matched) {
      perTurn.push({
        agent_turn: gap.agent_turn,
        customer_perceived_ms: gap.customer_perceived_ms,
        classification: gap.classification,
        unmatched_reason: gap.classification === 'first_answer_after_greeting'
          ? 'Opening gap after outbound greeting; may not map to a bot-flow reporting turn.'
          : /filler|momento|controllo/i.test(gap.agent_snippet || '')
            ? 'Agent filler may be a separate reporting turn from the substantive answer heard.'
            : 'No reporting turn with enough prompt overlap (content/order).',
        unreliable_match: true,
      });
      continue;
    }
    perTurn.push(computeTurnComponents(gap, matched, oneWay, dualVantage));
    lastTurnIndex = matched.turn.turn_index;
  }
  let output = {
    advisory_only: true,
    model: 'duration_based',
    methodology:
      'Single-clock durations only: customer gap (AI caller ±300 ms), ava_thinking_ms (Genesys dateCreated→dateCompleted, ±100 ms), network_ms (2×trunk one-way). ava_speech_handling_ms = remainder (endpointing + TTS + playout), derived — not independently measured without dual vantage (recordings) with ≤300 ms alignment uncertainty.',
    measurable: {
      customer_perceived_ms: true,
      ava_thinking_ms: true,
      ava_tool_ms: 'when reported on turn or future Jobs trace',
      network_ms: 'estimate from trunk stats',
      ava_speech_handling_ms: 'derived only',
      endpointing_vs_voice_split: 'requires dual vantage (recordings)',
    },
    clock_anchors: anchors,
    trunk_media: genesysFacts?.trunk_media || null,
    recording,
    dual_vantage: dualVantage,
    per_turn: perTurn,
    aggregates: {},
  };
  const reliable = perTurn.filter((row) => !row.unreliable_match && Number.isFinite(row.ava_thinking_ms));
  const thinkingPlusSpeech = reliable.map((row) => row.ava_thinking_ms + (row.ava_speech_handling_ms || 0));
  output.aggregates = {
    customer_p90_ms: percentile(gaps.map((g) => g.customer_perceived_ms), 0.9),
    ava_thinking_p90_ms: percentile(reliable.map((r) => r.ava_thinking_ms), 0.9),
    ava_composite_p90_ms: percentile(thinkingPlusSpeech, 0.9),
    matched_turns: reliable.length,
    total_turns: gaps.length,
    match_rate: gaps.length ? `${reliable.length}/${gaps.length}` : null,
  };
  const edgeByTurn = genesysFacts?.edge_vantage?.edge_by_turn;
  if (edgeByTurn && typeof edgeByTurn === 'object' && Object.keys(edgeByTurn).length > 0) {
    const { mergeEdgeIntoDecomposition } = require('./latency-edge-vantage');
    const map = new Map(Object.entries(edgeByTurn).map(([k, v]) => [Number(k), v]));
    output = mergeEdgeIntoDecomposition(output, map);
  }
  return output;
}

function percentile(values, fraction) {
  const list = values.filter(Number.isFinite).sort((a, b) => a - b);
  if (!list.length) return null;
  const idx = Math.min(list.length - 1, Math.max(0, Math.ceil(fraction * list.length) - 1));
  return Math.round(list[idx]);
}

function decompositionMarkdown(decomposition) {
  if (!decomposition?.per_turn?.length) return ['No per-turn latency decomposition (missing Genesys reporting turns or gaps).'];
  const dual = decomposition.model === 'dual_vantage';
  const lines = [
    `### Latency decomposition (advisory, ${dual ? 'trunk edge + customer' : 'duration-based'})`,
    '',
    decomposition.methodology,
    '',
    dual
      ? '| Turn | Customer perceived | AVA at edge | Endpointing | Thinking | Voice start | Network+harness |'
      : '| Turn | Customer | Thinking | Tools | Network | Speech handling (derived) |',
    dual ? '| --- | --- | --- | --- | --- | --- | --- |' : '| --- | --- | --- | --- | --- | --- |',
    ...decomposition.per_turn.map((row) => {
      if (row.unmatched_reason) {
        return dual
          ? `| ${row.agent_turn} | ${row.customer_perceived_ms} | — | — | — | — | ${row.unmatched_reason} |`
          : `| ${row.agent_turn} | ${row.customer_perceived_ms} | — | — | — | ${row.unmatched_reason} |`;
      }
      const flag = row.unreliable_match ? ' (unreliable)' : '';
      if (dual) {
        return `| ${row.agent_turn} | ${row.customer_perceived_ms}${flag} | ${row.edge_gap_ms ?? 'n/a'} | ${row.endpointing_ms ?? 'n/a'} | ${row.ava_thinking_ms} | ${row.voice_start_ms ?? 'n/a'} | ${row.network_harness_ms ?? 'n/a'} |`;
      }
      return `| ${row.agent_turn} | ${row.customer_perceived_ms}${flag} | ${row.ava_thinking_ms} | ${row.ava_tool_ms ?? 0} | ${row.network_ms} | ${row.ava_speech_handling_ms ?? 'n/a'} ±${row.ava_speech_handling_precision_ms ?? '?'} |`;
    }),
  ];
  const a = decomposition.aggregates || {};
  lines.push('', `Reliable match rate: ${a.match_rate ?? 'n/a'}. Endpointing/voice split only with recording dual vantage (≤300 ms alignment).`);
  return lines;
}

module.exports = {
  CUSTOMER_PRECISION,
  customerGapRows,
  computeTurnComponents,
  decomposeCallLatency,
  decompositionMarkdown,
  pickReportingTurn,
  thinkingDurationMs,
  tokenOverlap,
};