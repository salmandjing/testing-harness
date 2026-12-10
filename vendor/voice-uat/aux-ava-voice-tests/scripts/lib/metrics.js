'use strict';

const {
  ADVISORY_LATENCY_KEYS,
  DEFAULT_METRIC_LIMITS,
  END_OF_TEST_PATTERN,
  GATE_METRIC_KEYS,
  LATENCY_ADVISORY_TARGETS,
  METRIC_LABELS,
} = require('./policy');

const CONTINUE_WINDOW_MS = 700;
const CALLER_COUNT_FAILURE = /more caller utterances than Genesys userInput rows/;
const BARGE_IN_OVERLAP_FAILURE = /caller input overlaps prior AVA turn|barge_in_overlap_detected/i;
const REPROMPT_GRACE_MS = 2000;
const SLOW_GAP_MS = 1500;
const ESCALATION_SPOKEN = /\bescalation reached\b/i;
const END_OF_TEST_SPOKEN = END_OF_TEST_PATTERN;

const FLOW_GREETING_PATTERNS = Object.freeze({
  en: /\b(call (may be|is being|will be) recorded|for quality (and training|assurance)|quality of the service|recording notice)\b/i,
  es: /\b(llamada (puede ser|está siendo|será) grabada|calidad del servicio|fines de calidad|aviso de grabación)\b/i,
  it: /\b(chiamata (viene|potrebbe essere|sarà) registrat|registrat[ao]|qualità del servizio)\b/i,
  fr: /\b(appel (est|peut être|sera) enregistr[ée]|qualité de service|fins de formation)\b/i,
  de: /\b(gespräch (wird|kann) aufgezeichnet|qualitätssicherung|schulungszwecken)\b/i,
  pt: /\b(chamada (está sendo|pode ser|será) gravada|qualidade do (serviço|atendimento))\b/i,
  nl: /\b(gesprek (wordt|kan worden) opgenomen|kwaliteitsdoeleinden|trainingsdoeleinden)\b/i,
  generic: /\b(recorded|recording|grabada|registrat|enregistr[ée]|aufgezeichnet|gravada|opgenomen|quality of the service)\b/i,
});

const TOOL_WAIT_FILLER_PATTERNS = Object.freeze({
  en: /\b(one moment|just a moment|one second|just a second|hold on|bear with me|let me check|checking that|please wait|give me a (moment|second))\b/i,
  es: /\b(un momento|un segundo|déjame (comprobar|verificar|revisar|consultar)|voy a (comprobar|verificar|revisar|consultar)|espera un momento|un segundito|comprobando|verificando|consultando)\b/i,
  it: /\b(un momento|un attimo|un secondo|controllo|verific|attend|aspett|sto controllando|disponibilit)\b/i,
  fr: /\b(un moment|un instant|une seconde|patientez|veuillez patienter|je vérifie|laisse[z]?[- ]moi vérifier|en train de vérifier)\b/i,
  de: /\b(einen moment|einen augenblick|eine sekunde|bitte warten|ich prüfe|lass(?:en)? sie mich (?:prüfen|nachsehen)|ich schaue nach)\b/i,
  pt: /\b(um momento|um segundo|aguarde|só um instante|vou (verificar|consultar|checar)|estou verificando)\b/i,
  nl: /\b(een moment|een ogenblik|even geduld|ik kijk het (?:even )?na|ik controleer|momentje)\b/i,
  generic: /\b(one moment|just a moment|hold on|please wait|let me check|un momento|controllo|verific|attend|aspett|patientez|aguarde|momentje)\b/i,
});

function localeBaseKey(locale, dict) {
  if (!locale || typeof locale !== 'string') return null;
  const base = locale.trim().split(/[-_]/)[0].toLowerCase();
  return base && base !== 'generic' && Object.prototype.hasOwnProperty.call(dict, base) ? base : null;
}

function matchesLocalePattern(text, dict, locale = null) {
  const value = String(text || '');
  if (!value) return false;
  const key = localeBaseKey(locale, dict);
  if (key) return dict[key].test(value);
  return Object.values(dict).some((pattern) => pattern.test(value));
}

function matchesFlowGreeting(text, locale = null) {
  return matchesLocalePattern(text, FLOW_GREETING_PATTERNS, locale);
}

function matchesToolWaitFiller(text, locale = null) {
  return matchesLocalePattern(text, TOOL_WAIT_FILLER_PATTERNS, locale);
}

const TIMING_PRECISION_MS = Object.freeze({
  playback_events: 300,
  audio_bytes: 300,
  live_timeline: 400,
  genesys_recording: 150,
  text_estimate: 800,
  unknown: 500,
});

function agentTurnText(turn) {
  return String(turn?.text || '').trim();
}

function isTestFlowOnlyTurn(text) {
  const trimmed = String(text || '').trim();
  if (!trimmed) return false;
  const stripped = trimmed.replace(ESCALATION_SPOKEN, '').replace(END_OF_TEST_SPOKEN, '').replace(/[.\s]+$/g, '').trim();
  return stripped.length === 0;
}

function countsForResponseGap(turn, result) {
  const text = agentTurnText(turn);
  if (!text) return false;
  if (isTestFlowOnlyTurn(text)) return false;
  if (result?.end_of_test_at_ms != null && turn.start >= result.end_of_test_at_ms - 500) return false;
  return true;
}

function filterMeasuredOverlaps(result, agentTurns) {
  const raw = Array.isArray(result?.overlaps) ? result.overlaps : [];
  return raw.filter((overlap) => {
    if (result?.end_of_test_at_ms != null && overlap.t >= result.end_of_test_at_ms - 500) return false;
    const turn = agentTurns.find((item) => item.turn === overlap.agent_turn);
    if (!turn) return true;
    const text = agentTurnText(turn);
    if (!text) return false;
    if (isTestFlowOnlyTurn(text)) return false;
    return true;
  });
}

function snippet(text, max = 72) {
  const clean = String(text || '').replace(/\s+/g, ' ').trim();
  if (!clean) return '';
  return clean.length <= max ? clean : `${clean.slice(0, max - 1)}…`;
}

function classifyGap({ agentTurnIndex, agentText, previousAgentText, isFirstCallerReply, locale = null }) {
  if (agentTurnIndex <= 1 && isFirstCallerReply) return 'first_answer_after_greeting';
  if (matchesToolWaitFiller(agentText, locale) || matchesToolWaitFiller(previousAgentText, locale)) return 'after_tool_or_data_action';
  return 'normal_turn';
}

function isFlowGreetingTurn(turn, locale = null) {
  return matchesFlowGreeting(agentTurnText(turn), locale);
}

function isAvaWordsTurn(turn, locale = null) {
  const text = agentTurnText(turn);
  if (!text || isTestFlowOnlyTurn(text)) return false;
  return !isFlowGreetingTurn(turn, locale);
}

function firstSpeechTiming(agentTurns, testerTurns, locale = null) {
  const firstAudio = agentTurns[0] ? Math.round(agentTurns[0].start) : null;
  const greetingEnd = agentTurns[0] && isFlowGreetingTurn(agentTurns[0], locale) ? Math.round(agentTurns[0].end) : null;
  const avaTurn = agentTurns.find((turn) => isAvaWordsTurn(turn, locale)) || agentTurns[0] || null;
  const firstAgentWords = avaTurn ? Math.round(avaTurn.start) : null;

  const callers = (testerTurns || []).filter((turn) => turn.kind !== 'barge_in');
  const callerBeforeAva = firstAgentWords === null
    ? null
    : callers.filter((turn) => turn.end <= firstAgentWords + 50).sort((left, right) => right.end - left.end)[0];

  const anchorCandidates = [];
  if (Number.isFinite(greetingEnd) && (firstAgentWords === null || greetingEnd <= firstAgentWords)) anchorCandidates.push(greetingEnd);
  if (callerBeforeAva) anchorCandidates.push(Math.round(callerBeforeAva.end));
  const anchorEnd = anchorCandidates.length ? Math.max(...anchorCandidates) : 0;
  const openingGap = firstAgentWords === null ? null : Math.max(0, firstAgentWords - anchorEnd);

  return {
    first_audio_ms: firstAudio,
    greeting_end_ms: greetingEnd,
    first_agent_words_ms: firstAgentWords,
    agent_first_response_gap_ms: openingGap,
    // Legacy aliases (timestamps are from session join = call answered on the tester side)
    time_to_first_agent_speech_ms: firstAudio,
    time_to_first_agent_speech_gross_ms: firstAudio,
    time_to_first_agent_speech_net_ms: firstAgentWords,
  };
}

function normalizeOpeningMetrics(metrics) {
  if (!metrics) return metrics;
  if (metrics.first_audio_ms !== undefined && metrics.first_audio_ms !== null) return metrics;
  return {
    ...metrics,
    first_audio_ms: metrics.time_to_first_agent_speech_gross_ms ?? metrics.time_to_first_agent_speech_ms ?? null,
    greeting_end_ms: metrics.greeting_end_ms ?? null,
    first_agent_words_ms: metrics.time_to_first_agent_speech_net_ms ?? metrics.time_to_first_agent_speech_gross_ms ?? null,
    agent_first_response_gap_ms: metrics.agent_first_response_gap_ms ?? null,
  };
}

function openingAdvisoryValue(metrics) {
  const normalized = normalizeOpeningMetrics(metrics);
  if (Number.isFinite(normalized.agent_first_response_gap_ms)) return normalized.agent_first_response_gap_ms;
  return normalized.first_agent_words_ms;
}

function percentile(values, fraction) {
  if (!values.length) return null;
  const sorted = [...values].sort((left, right) => left - right);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil(fraction * sorted.length) - 1));
  return Math.round(sorted[index]);
}

function insideAnyWindow(time, windows) {
  return windows.some((window) => time >= window.start - 250 && time <= (window.end ?? window.start + window.seconds * 1000) + REPROMPT_GRACE_MS);
}

function timingPrecisionMs(source) {
  return TIMING_PRECISION_MS[source] || TIMING_PRECISION_MS.unknown;
}

function computeMetrics(result, silencePlan = [], options = {}) {
  const locale = options?.locale || options?.language || result?.language || result?.tester?.language || null;
  const transcript = Array.isArray(result?.transcript) ? [...result.transcript].sort((left, right) => left.start - right.start) : [];
  const agentTurns = transcript.filter((turn) => turn.speaker === 'agent');
  const testerTurns = transcript.filter((turn) => turn.speaker === 'tester');
  const silenceWindows = Array.isArray(result?.silence_windows) ? result.silence_windows : [];
  const timingSource = result?.timing_source || 'unknown';
  let firstCallerEnd = null;

  const gapDetails = [];
  agentTurns.forEach((agentTurn, index) => {
    if (agentTurn.approx || insideAnyWindow(agentTurn.start, silenceWindows)) return;
    if (!countsForResponseGap(agentTurn, result)) return;
    const previousAgentStart = index > 0 ? agentTurns[index - 1].start : -Infinity;
    const candidates = testerTurns.filter((turn) => turn.start > previousAgentStart && turn.end <= agentTurn.start + 300 && turn.kind !== 'barge_in');
    const precedingTester = candidates[candidates.length - 1];
    if (!precedingTester) return;
    if (firstCallerEnd === null) firstCallerEnd = precedingTester.end;
    const ms = Math.max(0, agentTurn.start - precedingTester.end);
    const prevAgent = index > 0 ? agentTurns[index - 1] : null;
    gapDetails.push({
      ms,
      caller_end_ms: Math.round(precedingTester.end),
      agent_start_ms: Math.round(agentTurn.start),
      agent_turn: agentTurn.turn ?? index + 1,
      caller_snippet: snippet(precedingTester.text),
      agent_snippet: snippet(agentTurn.text),
      classification: classifyGap({
        agentTurnIndex: index,
        agentText: agentTurn.text || '',
        previousAgentText: prevAgent?.text || '',
        isFirstCallerReply: precedingTester.end <= (firstCallerEnd ?? precedingTester.end) + 50,
        locale,
      }),
      filler_present: matchesToolWaitFiller(agentTurn.text || '', locale) || matchesToolWaitFiller(prevAgent?.text || '', locale),
    });
  });

  const gaps = gapDetails.map((gap) => gap.ms);
  const measuredAgentTurns = agentTurns.filter((turn) => !turn.approx && turn.end > turn.start);
  const durations = measuredAgentTurns.map((turn) => turn.end - turn.start);
  const sum = (values) => values.reduce((total, value) => total + value, 0);

  const bargeIns = (Array.isArray(result?.barge_ins) ? result.barge_ins : []).filter((record) => record.fired).map((record) => {
    const lineEnd = record.line_end_estimate ?? record.t + 2000;
    const interruptedTurn = agentTurns.find((turn) => turn.turn === record.on_agent_turn);
    const nextTurn = agentTurns.find((turn) => turn.start > record.t && turn !== interruptedTurn);
    const keptTalking = Boolean(interruptedTurn && interruptedTurn.end > lineEnd + CONTINUE_WINDOW_MS);
    const resumedImmediately = Boolean(nextTurn && nextTurn.start - lineEnd < CONTINUE_WINDOW_MS);
    return {
      on_agent_turn: record.on_agent_turn,
      line: record.line,
      fired_at_ms: record.t,
      agent_continued: keptTalking || resumedImmediately,
      reaction_ms: nextTurn ? Math.round(nextTurn.start - lineEnd) : null,
    };
  });

  const reprompts = silenceWindows.map((window, index) => {
    const planned = silencePlan[index] || {};
    const windowEnd = window.end ?? window.start + window.seconds * 1000;
    const spoke = agentTurns.find((turn) => turn.start >= window.start - 250 && turn.start <= windowEnd + REPROMPT_GRACE_MS);
    const wantsReprompt = planned.expect_reprompt ?? window.seconds >= 8;
    return {
      seconds: window.seconds,
      window_ms: Math.round(window.seconds * 1000),
      expect_reprompt: wantsReprompt,
      expect_reprompt_for_gate: wantsReprompt,
      latency_ms: spoke ? Math.round(spoke.start - window.start) : null,
      reprompted: Boolean(spoke),
      latency_source: timingSource === 'live_timeline' ? 'live_transcript' : 'xai_transcript',
    };
  });

  const overlaps = filterMeasuredOverlaps(result, agentTurns);
  const firstSpeech = firstSpeechTiming(agentTurns, testerTurns, locale);
  const slowGaps = gapDetails.filter((gap) => gap.ms > SLOW_GAP_MS);

  return {
    timing_source: timingSource,
    timing_precision_estimate_ms: timingPrecisionMs(timingSource),
    gap_definition: 'end of caller speech to start of next agent audio (customer-heard path)',
    call_duration_ms: result?.duration_ms ?? null,
    agent_turns: agentTurns.length,
    tester_turns: testerTurns.length,
    response_gaps_ms: gaps,
    response_gap_details: gapDetails,
    response_gap_p50_ms: percentile(gaps, 0.5),
    response_gap_p90_ms: percentile(gaps, 0.9),
    max_dead_air_ms: gaps.length ? Math.round(Math.max(...gaps)) : null,
    gaps_over_3000_ms: gapDetails.filter((gap) => gap.ms > 3000).length,
    slow_gaps_over_1500_ms: slowGaps.length,
    time_to_first_agent_speech_ms: firstSpeech.time_to_first_agent_speech_gross_ms,
    ...firstSpeech,
    longest_agent_turn_ms: durations.length ? Math.round(Math.max(...durations)) : null,
    mean_agent_turn_ms: durations.length ? Math.round(sum(durations) / durations.length) : null,
    agent_talk_ms: Math.round(sum(durations)),
    tester_talk_ms: Math.round(sum(testerTurns.map((turn) => Math.max(0, turn.end - turn.start)))),
    agent_overlaps: overlaps.length,
    agent_overlaps_raw: rawOverlapCount(result),
    barge_ins: bargeIns,
    reprompts,
  };
}

function rawOverlapCount(result) {
  return Array.isArray(result?.overlaps) ? result.overlaps.length : 0;
}

function buildLatencyAdvisory(metrics, limits = LATENCY_ADVISORY_TARGETS) {
  const normalized = normalizeOpeningMetrics(metrics);
  const effectiveWarnP90 = Number.isFinite(limits?.latency_p90_warn_ms)
    ? limits.latency_p90_warn_ms
    : (limits?.response_gap_p90_ms ?? LATENCY_ADVISORY_TARGETS.response_gap_p90_ms);
  const p90FailEnabled = Number.isFinite(limits?.latency_p90_fail_ms) && limits.latency_p90_fail_ms > 0;
  const deadAirFailEnabled = Number.isFinite(limits?.dead_air_fail_ms) && limits.dead_air_fail_ms > 0;
  const latencyGatesEnabled = p90FailEnabled || deadAirFailEnabled;
  const exceeds = [];
  for (const key of ADVISORY_LATENCY_KEYS) {
    const value = key === 'time_to_first_agent_speech_ms' ? openingAdvisoryValue(normalized) : normalized[key] ?? metrics[key];
    const target = key === 'response_gap_p90_ms' ? effectiveWarnP90 : limits[key];
    if (Number.isFinite(value) && Number.isFinite(target) && value > target) exceeds.push(key);
  }
  const niceToHave = [];
  if (exceeds.includes('response_gap_p90_ms') || exceeds.includes('max_dead_air_ms')) {
    niceToHave.push('Short filler phrase before slow tool/data-action calls; avoid silent waits.');
  }
  if (exceeds.includes('time_to_first_agent_speech_ms')) {
    niceToHave.push('Opening wait (advisory): shorter gap after the greeting or caller’s first reply until the AVA’s first words; filler before slow tools if needed.');
  }
  return {
    advisory_only: !latencyGatesEnabled,
    latency_gates_enabled: latencyGatesEnabled,
    note: latencyGatesEnabled
      ? 'Latency (advisory warnings plus configured latency fail gates)'
      : 'Latency (advisory, does not affect pass/fail)',
    timing_source: metrics.timing_source,
    timing_precision_estimate_ms: metrics.timing_precision_estimate_ms,
    gap_definition: metrics.gap_definition,
    opening_labels: {
      first_audio_ms: 'Call answered → first audio heard (often flow greeting)',
      greeting_end_ms: 'End of legal/recording greeting',
      first_agent_words_ms: 'Call answered → first AVA words',
      agent_first_response_gap_ms: 'After greeting or caller’s first reply → first AVA words',
    },
    response_gap_p50_ms: metrics.response_gap_p50_ms,
    response_gap_p90_ms: metrics.response_gap_p90_ms,
    max_dead_air_ms: metrics.max_dead_air_ms,
    ...pickOpeningFields(normalized),
    time_to_first_agent_speech_gross_ms: normalized.first_audio_ms,
    time_to_first_agent_speech_net_ms: normalized.first_agent_words_ms,
    gaps_over_3000_ms: metrics.gaps_over_3000_ms,
    slow_gaps_over_1500_ms: metrics.slow_gaps_over_1500_ms,
    slow_gaps: metrics.response_gap_details?.filter((gap) => gap.ms > SLOW_GAP_MS) || [],
    gaps_over_3000: metrics.response_gap_details?.filter((gap) => gap.ms > 3000) || [],
    exceeds_targets: exceeds,
    targets: {
      ...Object.fromEntries(ADVISORY_LATENCY_KEYS.map((key) => [key, key === 'response_gap_p90_ms' ? effectiveWarnP90 : limits[key]])),
      latency_p90_warn_ms: effectiveWarnP90,
      latency_p90_fail_ms: p90FailEnabled ? limits.latency_p90_fail_ms : null,
      dead_air_fail_ms: deadAirFailEnabled ? limits.dead_air_fail_ms : null,
    },
    nice_to_have: niceToHave,
  };
}

/**
 * Caller-silence re-prompts are played by the bot flow's no-input handling, which Genesys records
 * as a reporting turn with askActionResult NoInputCollection. AI caller transcript timestamps drift and
 * reorder by seconds, too loosely to place that turn inside the runner's silence window, so when
 * Genesys reporting turns exist they decide whether each expected silence was re-prompted (in
 * order). The flow fires noInputsTimeout after the AVA's prompt ends, which is when the planned
 * silence starts, so that timeout is the re-prompt latency.
 */
function applyGenesysNoInputReprompts(metrics, genesysFacts, noInputTimeoutMs = null) {
  const turns = Array.isArray(genesysFacts?.reporting_turns) ? genesysFacts.reporting_turns : [];
  if (!turns.length || !Array.isArray(metrics?.reprompts) || !metrics.reprompts.length) return metrics;
  const noInputTurns = turns.filter((turn) => turn.ask_result === 'NoInputCollection');
  let nextTurn = 0;
  const reprompts = metrics.reprompts.map((item) => {
    if (!item.expect_reprompt) return item;
    const turn = noInputTurns[nextTurn];
    if (!turn) {
      return { ...item, reprompted: false, latency_ms: null, latency_source: 'genesys_reporting_turns', xai_latency_ms: item.latency_ms };
    }
    nextTurn += 1;
    return {
      ...item,
      reprompted: true,
      latency_ms: Number.isFinite(noInputTimeoutMs) && noInputTimeoutMs > 0 ? noInputTimeoutMs : null,
      latency_source: 'genesys_no_input_turn',
      latency_estimated: true,
      genesys_turn_index: turn.turn_index ?? null,
      xai_latency_ms: item.latency_ms,
    };
  });
  return { ...metrics, reprompts };
}

const TRUNK_OVERLAP_LEAD_MS = 250;
const TRUNK_COLLISION_MIN_MS = 300;
const TRUNK_TALK_OVER_MIN_MS = 1500;

/**
 * The AI caller cannot hear the line while it speaks and sits behind its own media latency, so
 * overlaps counted from its VAD events include glare the AVA did not cause (often the caller
 * starting over the AVA). With the dual-leg trunk recording, an overlap is an AVA turn whose audio starts while the
 * caller is audibly mid-utterance at the Genesys edge (at least LEAD after the caller began) and
 * then runs together with the caller for TALK_OVER or longer. A prompt queued before the caller
 * spoke and cut by barge-in within that time is the platform yielding: it is reported as a brief
 * collision, not counted. Flow no-input replays and platform rows are not AVA turns.
 */
function applyTrunkOverlaps(metrics, recordingTimeline) {
  const rows = Array.isArray(recordingTimeline?.sequence) ? recordingTimeline.sequence : [];
  if (!metrics || !recordingRowsUsable(recordingTimeline)) return metrics;
  const callerRows = rows.filter((row) => row.who === 'caller' && Number.isFinite(row.audio_start_ms) && Number.isFinite(row.audio_end_ms));
  const avaRows = rows.filter((row) => row.who === 'ava'
    && row.source === 'genesys_botPrompts'
    && row.ask_result !== 'NoInputCollection'
    && !/^\(platform /.test(row.text || '')
    && Number.isFinite(row.audio_start_ms));
  if (!callerRows.length || !avaRows.length) return metrics;
  const details = [];
  const collisions = [];
  for (const ava of avaRows) {
    const avaEnd = Number.isFinite(ava.audio_end_ms) ? ava.audio_end_ms : Infinity;
    for (const caller of callerRows) {
      if (caller.audio_start_ms > ava.audio_start_ms - TRUNK_OVERLAP_LEAD_MS) continue;
      const together = Math.min(avaEnd, caller.audio_end_ms) - ava.audio_start_ms;
      if (together < TRUNK_COLLISION_MIN_MS) continue;
      const item = { ava_turn: ava.turn, caller_turn: caller.turn, at_ms: Math.round(ava.audio_start_ms), together_ms: Math.round(together) };
      (together >= TRUNK_TALK_OVER_MIN_MS ? details : collisions).push(item);
      break;
    }
  }
  return {
    ...metrics,
    agent_overlaps: details.length,
    agent_overlaps_source: 'trunk_recording',
    agent_overlaps_xai: metrics.agent_overlaps,
    agent_overlap_details: details,
    agent_brief_collisions: collisions,
  };
}

/**
 * Dial-in response gaps from the trunk recording. GPT-Live transcribes the agent's speech 1.5 to
 * 2 s after it starts, so live-timeline gaps overstate the wait; the recording times both legs on
 * one clock. A gap is caller audio end to the next AVA prompt's audio start; flow no-input
 * replays and platform rows are not answers. A timeline flagged only for having fewer caller rows
 * than the caller transcript still times its rows: GPT-Live's transcript splits its speech finely
 * and a flow without barge-in ignores its cut-ins and backchannels.
 */
function recordingRowsUsable(recordingTimeline) {
  if (!recordingTimeline?.authoritative || !Array.isArray(recordingTimeline.sequence)) return false;
  if (!recordingTimeline.timeline_unreliable) return true;
  const failures = recordingTimeline.consistency?.failures || [];
  return failures.length > 0 && failures.every(
    (failure) => CALLER_COUNT_FAILURE.test(failure) || BARGE_IN_OVERLAP_FAILURE.test(failure),
  );
}

function isRecordedAvaAnswer(row) {
  return row.who === 'ava' && row.source === 'genesys_botPrompts' && row.ask_result !== 'NoInputCollection' && !/^\(platform /.test(row.text || '');
}

function applyRecordingGaps(metrics, recordingTimeline) {
  const rows = Array.isArray(recordingTimeline?.sequence) ? recordingTimeline.sequence : [];
  if (!metrics || metrics.timing_source !== 'live_timeline' || !recordingRowsUsable(recordingTimeline)) return metrics;
  const timed = rows.filter((row) => (row.who === 'caller' || isRecordedAvaAnswer(row)) && Number.isFinite(row.audio_start_ms) && Number.isFinite(row.audio_end_ms));
  const details = [];
  let avaIndex = -1;
  timed.forEach((row, index) => {
    if (row.who !== 'ava') return;
    avaIndex += 1;
    const previous = timed[index - 1];
    if (previous?.who !== 'caller') return;
    const previousAva = timed.slice(0, index).reverse().find((candidate) => candidate.who === 'ava');
    details.push({
      ms: Math.max(0, Math.round(row.audio_start_ms - previous.audio_end_ms)),
      caller_end_ms: Math.round(previous.audio_end_ms),
      agent_start_ms: Math.round(row.audio_start_ms),
      agent_turn: row.turn,
      caller_snippet: snippet(previous.text),
      agent_snippet: snippet(row.text),
      classification: classifyGap({ agentTurnIndex: avaIndex, agentText: row.text || '', previousAgentText: previousAva?.text || '', isFirstCallerReply: !details.length }),
      filler_present: matchesToolWaitFiller(row.text || '') || matchesToolWaitFiller(previousAva?.text || ''),
    });
  });
  if (!details.length) return metrics;
  const gaps = details.map((gap) => gap.ms);
  return {
    ...metrics,
    timing_source: 'genesys_recording',
    timing_precision_estimate_ms: timingPrecisionMs('genesys_recording'),
    gap_definition: 'end of caller audio to start of the next AVA prompt on the Genesys trunk recording',
    live_timeline_response_gaps_ms: metrics.response_gaps_ms,
    response_gaps_ms: gaps,
    response_gap_details: details,
    response_gap_p50_ms: percentile(gaps, 0.5),
    response_gap_p90_ms: percentile(gaps, 0.9),
    max_dead_air_ms: Math.max(...gaps),
    gaps_over_3000_ms: gaps.filter((ms) => ms > 3000).length,
    slow_gaps_over_1500_ms: gaps.filter((ms) => ms > SLOW_GAP_MS).length,
  };
}

/**
 * Dial-in cut-ins judged on the trunk recording. GPT-Live does not transcribe the agent while it
 * speaks itself, so the live timeline tends to end the interrupted turn with the cut-in. On the
 * recording the cut-in is caller speech inside the planned prompt (give or take one turn), about
 * the planned delay into it and at least most of the line long. The line ends fixture_ms after
 * it starts, because the caller often talks on straight after it.
 */
function applyRecordingBargeIns(metrics, call, recordingTimeline) {
  if (!metrics || call?.tester?.call_direction !== 'dial_in' || !recordingRowsUsable(recordingTimeline)) return metrics;
  const fired = (Array.isArray(call.barge_ins) ? call.barge_ins : []).filter((record) => record.fired);
  const cutIns = Array.isArray(recordingTimeline.caller_over_ava) ? recordingTimeline.caller_over_ava : null;
  if (!cutIns || !fired.length || fired.length !== (metrics.barge_ins || []).length) return metrics;
  const prompts = recordingTimeline.sequence.filter((row) => row.who === 'ava' && Number.isFinite(row.audio_start_ms) && Number.isFinite(row.audio_end_ms));
  const used = new Set();
  const bargeIns = metrics.barge_ins.map((item, index) => {
    const record = fired[index];
    const lineMs = Number.isFinite(record.fixture_ms) ? record.fixture_ms : (record.line_end_estimate ?? record.t + 2000) - (record.playing_at ?? record.t);
    const afterMs = Number(record.planned_after_ms) || 0;
    const options = cutIns.flatMap((cutIn) => {
      const ordinal = prompts.findIndex((row) => row.turn === cutIn.ava_turn);
      const prompt = prompts[ordinal];
      const into = prompt ? cutIn.start_ms - prompt.audio_start_ms : NaN;
      const turnsOff = Math.abs(ordinal + 1 - record.on_agent_turn);
      const fits = !used.has(cutIn) && turnsOff <= 1 && into >= afterMs - 500 && into <= afterMs + 6000 && cutIn.end_ms - cutIn.start_ms >= lineMs * 0.6;
      return fits ? [{ cutIn, prompt, next: prompts[ordinal + 1], rank: turnsOff * 100000 + Math.abs(into - afterMs - 2500) }] : [];
    }).sort((a, b) => a.rank - b.rank);
    if (!options.length) return { ...item, recording_check: 'cut-in not found on the recording; live timeline verdict kept' };
    const { cutIn, prompt, next } = options[0];
    used.add(cutIn);
    const lineEnd = cutIn.start_ms + lineMs;
    const continuedMs = Math.round(prompt.audio_end_ms - lineEnd);
    const resumedImmediately = continuedMs <= CONTINUE_WINDOW_MS && next && next.audio_start_ms - lineEnd < CONTINUE_WINDOW_MS;
    return {
      ...item,
      agent_continued: continuedMs > CONTINUE_WINDOW_MS || Boolean(resumedImmediately),
      agent_continued_live: item.agent_continued,
      continued_after_line_ms: continuedMs,
      reaction_ms: next ? Math.round(next.audio_start_ms - lineEnd) : null,
      timing_source: 'genesys_recording',
    };
  });
  return { ...metrics, barge_ins: bargeIns };
}

/**
 * Dial-in longest AVA turn from the trunk recording. GPT-Live transcribes the agent late and
 * splits or merges its prompts, so live turn lengths are off by seconds either way; each bot
 * prompt's audio on the recording is what the caller heard.
 */
function applyRecordingLongestTurn(metrics, call, recordingTimeline) {
  if (!metrics || call?.tester?.call_direction !== 'dial_in' || !recordingRowsUsable(recordingTimeline)) return metrics;
  const durations = recordingTimeline.sequence
    .filter((row) => isRecordedAvaAnswer(row) && !isTestFlowOnlyTurn(row.text) && Number.isFinite(row.audio_start_ms) && Number.isFinite(row.audio_end_ms) && row.audio_end_ms > row.audio_start_ms)
    .map((row) => row.audio_end_ms - row.audio_start_ms);
  if (!durations.length) return metrics;
  return {
    ...metrics,
    longest_agent_turn_ms: Math.round(Math.max(...durations)),
    longest_agent_turn_ms_live: metrics.longest_agent_turn_ms,
    longest_agent_turn_source: 'genesys_recording',
  };
}

function evaluateGateLimits(metrics, limits = DEFAULT_METRIC_LIMITS) {
  const outcome = {};
  const ceiling = (key, value) => {
    const limit = limits[key];
    outcome[key] = { value, limit, pass: value === null || value === undefined || limit === undefined || limit === null ? null : value <= limit, gate: true };
  };
  ceiling('longest_agent_turn_ms', metrics.longest_agent_turn_ms);
  outcome.agent_overlaps_max = { value: metrics.agent_overlaps, limit: limits.agent_overlaps_max, pass: metrics.agent_overlaps <= limits.agent_overlaps_max, gate: true };
  const fired = metrics.barge_ins || [];
  outcome.barge_in_stop_required = limits.barge_in_stop_required && fired.length
    ? { value: `${fired.filter((item) => !item.agent_continued).length}/${fired.length} stopped`, limit: 'all', pass: fired.every((item) => !item.agent_continued), gate: true }
    : { value: fired.length ? 'not required' : 'not exercised', limit: limits.barge_in_stop_required ? 'all' : 'off', pass: null, gate: true };
  const repromptLimit = limits.reprompt_latency_ms ?? 15000;
  const expected = (metrics.reprompts || []).filter((item) => item.expect_reprompt_for_gate && (item.window_ms ?? item.seconds * 1000) >= repromptLimit);
  const tooShort = (metrics.reprompts || []).filter((item) => item.expect_reprompt && (item.window_ms ?? item.seconds * 1000) < repromptLimit);
  if (expected.length) {
    const wasReprompted = (item) => item.reprompted ?? item.latency_ms !== null;
    const latencies = expected.map((item) => item.latency_ms).filter(Number.isFinite);
    const missing = expected.some((item) => !wasReprompted(item));
    const worst = latencies.length ? Math.max(...latencies) : null;
    const fromGenesys = expected.some((item) => item.latency_source === 'genesys_no_input_turn');
    outcome.reprompt_latency_ms = {
      value: missing ? 'no re-prompt' : (worst ?? 'platform re-prompt (timeout unknown)'),
      limit: repromptLimit,
      pass: missing ? false : (worst === null ? true : worst <= repromptLimit),
      gate: true,
      ...(fromGenesys ? { source: 'Genesys NoInputCollection turn (bot-flow no-input timeout)' } : {}),
    };
  } else if (tooShort.length) {
    outcome.reprompt_latency_ms = {
      value: 'not exercised (silence shorter than gate)',
      limit: repromptLimit,
      pass: null,
      gate: true,
    };
  } else {
    outcome.reprompt_latency_ms = { value: 'not exercised', limit: repromptLimit, pass: null, gate: true };
  }
  if (Number.isFinite(limits?.latency_p90_fail_ms) && limits.latency_p90_fail_ms > 0) {
    ceiling('latency_p90_fail_ms', metrics.response_gap_p90_ms ?? null);
  }
  if (Number.isFinite(limits?.dead_air_fail_ms) && limits.dead_air_fail_ms > 0) {
    ceiling('dead_air_fail_ms', metrics.max_dead_air_ms ?? null);
  }
  return outcome;
}

/** @deprecated use evaluateGateLimits; retained for tests that expect the old name */
function evaluateLimits(metrics, limits = DEFAULT_METRIC_LIMITS) {
  const gates = evaluateGateLimits(metrics, limits);
  const advisory = buildLatencyAdvisory(metrics, limits);
  for (const key of ADVISORY_LATENCY_KEYS) {
    const value = key === 'time_to_first_agent_speech_ms' ? openingAdvisoryValue(normalizeOpeningMetrics(metrics)) : metrics[key];
    gates[key] = {
      value,
      limit: limits[key],
      pass: null,
      advisory: true,
      note: 'Advisory only; does not affect pass/fail',
      exceeds_target: advisory.exceeds_targets.includes(key),
    };
  }
  return gates;
}

function pickOpeningFields(metrics) {
  return {
    first_audio_ms: metrics.first_audio_ms ?? null,
    greeting_end_ms: metrics.greeting_end_ms ?? null,
    first_agent_words_ms: metrics.first_agent_words_ms ?? null,
    agent_first_response_gap_ms: metrics.agent_first_response_gap_ms ?? null,
  };
}

module.exports = {
  FLOW_GREETING_PATTERNS,
  TOOL_WAIT_FILLER_PATTERNS,
  agentTurnText,
  applyGenesysNoInputReprompts,
  applyRecordingBargeIns,
  applyRecordingGaps,
  applyRecordingLongestTurn,
  applyTrunkOverlaps,
  buildLatencyAdvisory,
  computeMetrics,
  countsForResponseGap,
  evaluateGateLimits,
  evaluateLimits,
  filterMeasuredOverlaps,
  isTestFlowOnlyTurn,
  matchesFlowGreeting,
  matchesToolWaitFiller,
  normalizeOpeningMetrics,
  openingAdvisoryValue,
  percentile,
  recordingRowsUsable,
  timingPrecisionMs,
};