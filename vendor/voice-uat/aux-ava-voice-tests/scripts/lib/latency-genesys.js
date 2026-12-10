'use strict';

const { fetchConversationDetails } = require('./call-diagnose');
const { recordingFacts: pollRecordingFacts } = require('./genesys-recording-poll');
const { SafeError } = require('./scrub');

const ALLOWED_TURN_KEYS = new Set([
  'sessionId',
  'askActionResult',
  'dateInputStarted',
  'dateCreated',
  'dateCompleted',
  'actionType',
  'actionName',
  'toolCalls',
  'guardrailEvents',
]);

function safeIsoMs(iso, epochMs) {
  const t = Date.parse(iso);
  if (!Number.isFinite(t) || !Number.isFinite(epochMs)) return null;
  return Math.round(t - epochMs);
}

function promptSnippet(turn) {
  const raw = Array.isArray(turn?.botPrompts) ? turn.botPrompts[0] : turn?.botPrompts;
  const text = typeof raw === 'string' ? raw : '';
  const clean = text.replace(/\s+/g, ' ').trim();
  return clean.length > 48 ? `${clean.slice(0, 47)}…` : clean;
}

function botPromptsFull(turn) {
  const raw = turn?.botPrompts;
  if (Array.isArray(raw)) return raw.map((row) => String(row ?? '').replace(/\s+/g, ' ').trim()).filter(Boolean).join(' ');
  if (typeof raw === 'string') return raw.replace(/\s+/g, ' ').trim();
  return '';
}

function userInputFull(turn) {
  const raw = turn?.userInput;
  return typeof raw === 'string' ? raw.replace(/\s+/g, ' ').trim() : null;
}

function sessionAnchorStarts(details) {
  const epoch = Date.parse(details?.conversationStart);
  const pickStart = (purpose) => {
    for (const participant of details?.participants || []) {
      if (participant.purpose !== purpose) continue;
      for (const session of participant.sessions || []) {
        for (const segment of session.segments || []) {
          if (segment.segmentType === 'interact') {
            const start = Date.parse(segment.segmentStart);
            if (Number.isFinite(start) && Number.isFinite(epoch)) return start - epoch;
          }
        }
      }
    }
    return null;
  };
  return {
    customer_interact_start_ms: pickStart('customer'),
    botflow_interact_start_ms: pickStart('botflow'),
    customer_dialing_end_ms: (() => {
      for (const participant of details?.participants || []) {
        if (participant.purpose !== 'customer') continue;
        for (const session of participant.sessions || []) {
          for (const segment of session.segments || []) {
            if (segment.segmentType === 'dialing') {
              const end = Date.parse(segment.segmentEnd);
              if (Number.isFinite(end) && Number.isFinite(epoch)) return end - epoch;
            }
          }
        }
      }
      return null;
    })(),
  };
}

function sanitizeReportingTurn(turn) {
  if (!turn || typeof turn !== 'object') return null;
  const toolCalls = (turn.toolCalls || turn.tools || []).map((call) => ({
    name: call.toolName || call.name || null,
    status: call.status || null,
    duration_ms: Number.isFinite(Number(call.durationMs)) ? Number(call.durationMs) : Number.isFinite(Number(call.duration_ms)) ? Number(call.duration_ms) : Number.isFinite(Number(call.latencyMs)) ? Number(call.latencyMs) : null,
  }));
  return {
    turn_index: turn._index ?? turn.turn_index ?? null,
    prompt_snippet: turn.prompt_snippet || promptSnippet(turn),
    bot_prompts: turn.bot_prompts || botPromptsFull(turn) || null,
    user_input: (turn.user_input ?? userInputFull(turn)) || null,
    ask_result: turn.askActionResult || turn.ask_result || null,
    action_type: turn.actionType || turn.action_type || null,
    action_name: turn.actionName || turn.action_name || null,
    input_started_ms: turn._input_started_ms ?? turn.input_started_ms ?? null,
    ava_processing_start_ms: turn._ava_processing_start_ms ?? turn.ava_processing_start_ms ?? null,
    turn_complete_ms: turn._turn_complete_ms ?? turn.turn_complete_ms ?? null,
    endpointing_ms: turn._endpointing_ms ?? turn.endpointing_ms ?? null,
    ava_processing_ms: turn._ava_processing_ms ?? turn.ava_processing_ms ?? null,
    tool_ms: Number.isFinite(turn.tool_ms) ? turn.tool_ms : toolCalls.reduce((sum, item) => sum + (item.duration_ms || 0), 0),
    tool_call_count: turn.tool_calls ?? toolCalls.length,
    tools: toolCalls,
  };
}

function participantSessions(details) {
  const epoch = Date.parse(details?.conversationStart);
  const rows = [];
  for (const participant of details?.participants || []) {
    for (const session of participant.sessions || []) {
      rows.push({
        purpose: participant.purpose || null,
        session_id: session.sessionId || null,
        media: session.mediaType || null,
        flow_id: session.flow?.flowId || null,
        flow_type: session.flow?.flowType || null,
        flow_name: session.flow?.flowName || null,
        segments: (session.segments || []).map((seg) => ({
          type: seg.segmentType || null,
          start_ms: safeIsoMs(seg.segmentStart, epoch),
          end_ms: safeIsoMs(seg.segmentEnd, epoch),
        })),
      });
    }
  }
  return rows;
}

function trunkMediaQuality(details) {
  const epoch = Date.parse(details?.conversationStart);
  const legs = [];
  for (const participant of details?.participants || []) {
    for (const session of participant.sessions || []) {
      for (const stat of session.mediaEndpointStats || []) {
        const codecs = Array.isArray(stat.codecs) ? stat.codecs : [];
        legs.push({
          purpose: participant.purpose || null,
          session_id: session.sessionId || null,
          codec: codecs[0] || null,
          codecs,
          min_mos: Number.isFinite(Number(stat.minMos)) ? Number(stat.minMos) : null,
          max_latency_ms: Number.isFinite(Number(stat.maxLatencyMs)) ? Number(stat.maxLatencyMs) : null,
          max_jitter_ms: Number.isFinite(Number(stat.maxJitterMs)) ? Number(stat.maxJitterMs) : null,
          packet_loss_pct: Number.isFinite(Number(stat.packetLossPct)) ? Number(stat.packetLossPct) : null,
          received_packets: Number.isFinite(Number(stat.receivedPackets)) ? Number(stat.receivedPackets) : null,
        });
      }
    }
  }
  const customerPcmu = legs.find((leg) => leg.purpose === 'customer' && leg.codec === 'audio/PCMU') || legs.find((leg) => leg.purpose === 'customer');
  const customerOpus = legs.find((leg) => leg.purpose === 'customer' && String(leg.codec || '').includes('opus'));
  const estOneWayMs = customerPcmu?.max_latency_ms != null ? Math.round(customerPcmu.max_latency_ms / 2) : customerOpus?.max_latency_ms != null ? Math.round(customerOpus.max_latency_ms / 2) : null;
  return {
    legs,
    trunk_leg: customerPcmu || customerOpus || null,
    xai_leg: customerOpus || null,
    estimated_oneway_trunk_ms: estOneWayMs,
    precision_oneway_ms: estOneWayMs != null ? 50 : null,
    note: 'One-way delay ≈ max RTCP/mediaEndpoint maxLatencyMs ÷ 2 on the customer PCMU (SIP trunk) leg when present.',
  };
}

async function recordingFacts(client, conversationId, pollOptions = null) {
  return pollRecordingFacts(client, conversationId, pollOptions);
}

async function fetchReportingTurns(client, { botFlowId, sessionId, interval }) {
  if (!botFlowId || !sessionId || !interval) return [];
  const { body } = await client.request('GET', `/api/v2/analytics/botflows/${encodeURIComponent(botFlowId)}/divisions/reportingturns`, {
    query: { interval, sessionId, pageSize: '100' },
  });
  return body?.entities || [];
}

function stampReportingTurns(turns, conversationStartIso) {
  const epoch = Date.parse(conversationStartIso);
  return turns.map((turn, index) => {
    const di = Date.parse(turn.dateInputStarted);
    const dc = Date.parse(turn.dateCreated);
    const df = Date.parse(turn.dateCompleted);
    const input_started_ms = Number.isFinite(di) && Number.isFinite(epoch) ? di - epoch : null;
    const ava_processing_start_ms = Number.isFinite(dc) && Number.isFinite(epoch) ? dc - epoch : null;
    const turn_complete_ms = Number.isFinite(df) && Number.isFinite(epoch) ? df - epoch : null;
    const endpointing_ms = Number.isFinite(input_started_ms) && Number.isFinite(ava_processing_start_ms) ? Math.max(0, ava_processing_start_ms - input_started_ms) : null;
    const ava_processing_ms = Number.isFinite(ava_processing_start_ms) && Number.isFinite(turn_complete_ms) ? Math.max(0, turn_complete_ms - ava_processing_start_ms) : null;
    return sanitizeReportingTurn({
      ...turn,
      prompt_snippet: promptSnippet(turn),
      _index: index + 1,
      _input_started_ms: input_started_ms,
      _ava_processing_start_ms: ava_processing_start_ms,
      _turn_complete_ms: turn_complete_ms,
      _endpointing_ms: endpointing_ms,
      _ava_processing_ms: ava_processing_ms,
    });
  });
}

async function collectGenesysLatencyFacts(client, { conversationId, botFlowId, callStartIso, interval, recordingPoll = null }) {
  if (!conversationId) throw new SafeError('conversationId required.', 'ARG_INVALID');
  const details = await fetchConversationDetails(client, conversationId);
  const sessions = participantSessions(details);
  const botSession = sessions.find((row) => row.purpose === 'botflow') || sessions.find((row) => row.flow_type === 'BOT');
  const sessionId = botSession?.session_id || null;
  let reporting = [];
  if (botFlowId && sessionId) {
    const raw = await fetchReportingTurns(client, { botFlowId, sessionId, interval });
    reporting = stampReportingTurns(raw, details.conversationStart).map(sanitizeReportingTurn);
  }
  const recording = await recordingFacts(client, conversationId, recordingPoll);
  const media = trunkMediaQuality(details);
  const callStart = Date.parse(callStartIso);
  const convStart = Date.parse(details.conversationStart);
  const clock_offset_ms = Number.isFinite(callStart) && Number.isFinite(convStart) ? Math.round(callStart - convStart) : null;
  const anchors = sessionAnchorStarts(details);
  const anchorUncertainty = Number.isFinite(anchors.customer_interact_start_ms) && Number.isFinite(anchors.botflow_interact_start_ms)
    ? Math.abs(anchors.customer_interact_start_ms - anchors.botflow_interact_start_ms)
    : null;
  return {
    conversation_id: conversationId,
    conversation_start: details.conversationStart,
    conversation_end: details.conversationEnd || null,
    clock_offset_ms,
    clock_anchors: {
      genesys_customer_interact_start_ms: anchors.customer_interact_start_ms,
      genesys_botflow_interact_start_ms: anchors.botflow_interact_start_ms,
      genesys_customer_connected_ms: anchors.customer_dialing_end_ms,
      genesys_to_grok_basis_ms: anchors.customer_interact_start_ms,
      anchor_uncertainty_ms: anchorUncertainty,
      secondary_offset_ms: clock_offset_ms,
      note: 'Caller t=0 ≈ the tester WebSocket opening (the xAI join, or the control socket after the OpenAI accept). Map Genesys ms with caller_ms ≈ genesys_ms − customer_interact_start_ms. Cross-check: call.started_at − conversationStart.',
    },
    clock_note: 'Independent anchor: customer-leg interact segment start (not caller_end alignment).',
    bot_flow_session_id: sessionId,
    participants: sessions.map((s) => ({ purpose: s.purpose, session_id: s.session_id, flow_id: s.flow_id })),
    reporting_turns: reporting,
    recording,
    trunk_media: media,
    collected_at: new Date().toISOString(),
  };
}

module.exports = {
  ALLOWED_TURN_KEYS,
  collectGenesysLatencyFacts,
  participantSessions,
  recordingFacts,
  sanitizeReportingTurn,
  stampReportingTurns,
  trunkMediaQuality,
};