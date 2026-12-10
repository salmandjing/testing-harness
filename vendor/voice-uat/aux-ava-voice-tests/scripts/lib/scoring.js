'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { decomposeCallLatency, decompositionMarkdown } = require('./latency-decomposition');
const { genesysConversationIdForSlot, genesysConversationLabel, xaiCallIdSecondary } = require('./genesys-conversation-id');
const { enrichReviewsFromScorecard, loadHumanReview, summarizeHumanAgreement } = require('./human-review');
const { applyGenesysNoInputReprompts, applyRecordingBargeIns, applyRecordingGaps, applyRecordingLongestTurn, applyTrunkOverlaps, buildLatencyAdvisory, computeMetrics, evaluateGateLimits } = require('./metrics');
const { autoIncompleteFromReliability, evaluationReliabilityHints } = require('./evaluation-reliability');
const { isValidJudgeProvenance } = require('./judge-lint');
const { CONFIGURABLE_LATENCY_GATE_KEYS, DIMENSIONS, DIMENSION_KEYS, GATE_METRIC_KEYS, LATENCY_ADVISORY_NOTE, METRIC_LABELS } = require('./policy');
const { SafeError } = require('./scrub');
const { testerPrice, usageCostUsd } = require('./vendors');
const { effectivePolicy, loadConfig, loadSuite, readJson, readJsonIfExists, writeJson } = require('./suite');

const ESCALATION_SPOKEN = /\bescalation reached\b/i;

const IMPROVEMENT_ROUTES = Object.freeze({
  clarity: { area: 'voice', skills: ['gc-architect (TTS engine and voice on the calling flow)', 'aux-ava-eleven-empathy (ElevenLabs voices)', 'ava-design (say numbers and references in short groups)'] },
  listening: { area: 'speech recognition', skills: ['gc-architect (bot flow STT engine, speech sensitivity, keyterm hints)', 'ava-design (confirm key details, accept corrections)'] },
  turn_taking: { area: 'turn-taking', skills: ['gc-architect (enableBargeIn, end-of-input timeouts)', 'ava-design (shorter turns so callers can respond)'] },
  pacing: { area: 'voice', skills: ['aux-ava-eleven-empathy (speed and delivery markup)', 'ava-design (pause before key details)'] },
  naturalness: { area: 'voice', skills: ['gc-architect (TTS voice choice)', 'aux-ava-eleven-empathy'] },
  brevity: { area: 'instructions', skills: ['ava-design (one question per turn, no lists read aloud)'] },
  empathy_tone: { area: 'instructions and voice', skills: ['ava-design (acknowledge feelings before process, calibrate to the caller)', 'aux-ava-eleven-empathy (tone markup)'] },
  confidence: { area: 'knowledge and tools', skills: ['ava-knowledge (fill knowledge gaps)', 'ava-design (clear next steps, tool fallbacks)'] },
  response_gap_p90_ms: { area: 'latency', skills: ['ava-design (fewer sequential tool calls, filler before slow tools)', 'gc-architect (data action and flow latency)'] },
  latency_p90_fail_ms: { area: 'latency', skills: ['ava-design (fewer sequential tool calls, filler before slow tools)', 'gc-architect (data action and flow latency)'] },
  max_dead_air_ms: { area: 'latency', skills: ['ava-design (say something before slow tools)'] },
  dead_air_fail_ms: { area: 'latency', skills: ['ava-design (say something before slow tools)', 'gc-architect (data action timeout and flow latency)'] },
  time_to_first_agent_speech_ms: { area: 'flow', skills: ['gc-architect (initial playback delay, flow start-up)'] },
  longest_agent_turn_ms: { area: 'instructions', skills: ['ava-design (shorter answers)'] },
  agent_overlaps_max: { area: 'turn-taking', skills: ['gc-architect (barge-in and end-of-speech settings)'] },
  barge_in_stop_required: { area: 'turn-taking', skills: ['gc-architect (enableBargeIn on the bot flow)'] },
  reprompt_latency_ms: { area: 'flow', skills: ['gc-architect (no-input timeout and reprompts)', 'ava-design (what to say after silence)'] },
  assertion: { area: 'behaviour', skills: ['ava-design (instructions, tools, guardrails)', 'ava-knowledge (content)', 'ava-critique (review before rebuild)'] },
  outcome: { area: 'routing', skills: ['ava-design (escalation rules)', 'gc-architect (flow exit handling)'] },
});

function missedSlotFromRound(roundDir, slotId) {
  const status = readJsonIfExists(path.join(roundDir, 'status.json'));
  const fromStatus = (status?.missed_slots || []).find((entry) => entry.slot_id === slotId);
  if (fromStatus) return fromStatus;
  const logPath = path.join(roundDir, 'runner-log.jsonl');
  if (!fs.existsSync(logPath)) return null;
  let found = null;
  for (const line of fs.readFileSync(logPath, 'utf8').split(/\r?\n/)) {
    if (!line.trim()) continue;
    try {
      const entry = JSON.parse(line);
      if (entry.kind === 'slot_missed' && entry.slot === slotId) found = entry;
    } catch {
      // ignore malformed log lines
    }
  }
  return found;
}

function loadDir(dir) {
  const map = new Map();
  if (!fs.existsSync(dir)) return map;
  for (const file of fs.readdirSync(dir).filter((name) => name.endsWith('.json') && !name.startsWith('_'))) {
    map.set(file.replace(/\.json$/, ''), readJson(path.join(dir, file)));
  }
  return map;
}

function observedEndState(call, genesys, genesysLatency = null) {
  const conversation = genesys?.conversation;
  if (conversation && (conversation.queues_reached?.length || conversation.agent_participants > 0)) return 'escalated';
  if ((genesysLatency?.reporting_turns || []).some((turn) => turn.ask_result === 'AgentRequestedByUser')) return 'escalated';
  if ((call?.transcript || []).some((turn) => turn.speaker === 'agent' && ESCALATION_SPOKEN.test(turn.text || ''))) return 'escalated';
  if (!call && !conversation) return 'unknown';
  return 'contained';
}

function slotMetricGates({ uat, policy, call, roundDir, slotId }) {
  const silencePlan = (uat.voice_events || [])
    .filter((event) => event.type === 'silence')
    .map((event) => ({ seconds: Number(event.seconds), expect_reprompt: typeof event.expect_reprompt === 'boolean' ? event.expect_reprompt : Number(event.seconds) >= 8 }));
  const genesysLatency = roundDir ? readJsonIfExists(path.join(roundDir, 'genesys', `${slotId}.latency.json`)) : null;
  const recordingTimeline = roundDir ? readJsonIfExists(path.join(roundDir, 'genesys', `${slotId}.recording-timeline.json`)) : null;
  const metrics = applyRecordingLongestTurn(applyRecordingBargeIns(applyRecordingGaps(applyTrunkOverlaps(
    applyGenesysNoInputReprompts(computeMetrics(call, silencePlan), genesysLatency, policy.noInputTimeoutMs),
    recordingTimeline,
  ), recordingTimeline), call, recordingTimeline), call, recordingTimeline);
  return { silencePlan, genesysLatency, metrics, gates: evaluateGateLimits(metrics, policy.metricLimits) };
}

function attemptVerdict({ uat, policy, slot, call, judge, genesys, roundDir }) {
  const verdict = { slot_id: slot.slot_id, uat_id: uat.id, attempt: slot.attempt, status: 'pass', incomplete: false, reasons: [], voice: {}, metrics: {}, assertions: [], outcome: null };
  if (!call) {
    const missed = roundDir ? missedSlotFromRound(roundDir, slot.slot_id) : null;
    if (missed?.infrastructure) {
      return {
        ...verdict,
        status: 'not_run',
        incomplete: true,
        infrastructure: true,
        relay_lane: missed.relay_lane ?? null,
        reasons: ['Infrastructure: the runner marked this slot missed (no CALL_START). Not an AVA failure; rerun this UAT with round-plan --only after checking relay lanes and workflow.'],
      };
    }
    return { ...verdict, status: 'not_run', incomplete: true, reasons: ['The call never reached the tester (check campaign, trunk, number plan, or relay lane delivery).'] };
  }
  verdict.goal_achieved = call.evaluation?.goal_achieved ?? null;
  verdict.effort = call.evaluation?.effort ?? null;
  verdict.summary = call.evaluation?.summary || '';
  verdict.ended_by = call.ended_by;

  if (!call.evaluation) {
    verdict.incomplete = true;
    verdict.reasons.push('No tester evaluation was received.');
  } else {
    for (const key of DIMENSION_KEYS) {
      const score = call.evaluation.scores?.[key] ?? null;
      const threshold = policy.thresholds[key];
      const pass = score !== null && score >= threshold;
      verdict.voice[key] = { score, threshold, pass };
      if (!pass) {
        const suffix = key === 'naturalness' && policy.thresholdContext?.naturalness?.reason ? ` (${policy.thresholdContext.naturalness.reason})` : '';
        verdict.reasons.push(`${DIMENSIONS[key].label} ${score ?? 'missing'} < ${threshold}${suffix}`);
      }
    }
  }

  const { silencePlan, genesysLatency, metrics: freshMetrics, gates: gateResults } = slotMetricGates({ uat, policy, call, roundDir, slotId: slot.slot_id });
  verdict.metrics_computed = freshMetrics;
  verdict.latency_advisory = buildLatencyAdvisory(freshMetrics, policy.metricLimits);
  verdict.genesys_conversation_id = genesysConversationIdForSlot({ call, genesys, latency: genesysLatency });
  verdict.genesys_conversation_label = genesysConversationLabel({ call, genesys, latency: genesysLatency });
  verdict.tester_call_id = xaiCallIdSecondary(call);
  verdict.xai_call_id = (call?.tester?.vendor || 'xai') === 'xai' ? verdict.tester_call_id : null;
  if (genesysLatency && call) {
    verdict.latency_decomposition = decomposeCallLatency({ call, genesysFacts: genesysLatency, silencePlan });
    verdict.latency_advisory.decomposition = {
      per_turn: verdict.latency_decomposition.per_turn,
      trunk_media: verdict.latency_decomposition.trunk_media,
      aggregates: verdict.latency_decomposition.aggregates,
    };
  }
  verdict.metric_gates = gateResults;
  verdict.metrics = gateResults;
  for (const key of [...GATE_METRIC_KEYS, ...CONFIGURABLE_LATENCY_GATE_KEYS]) {
    const result = gateResults[key];
    if (result?.pass === false) verdict.reasons.push(`${METRIC_LABELS[key]}: ${result.value} (limit ${result.limit})`);
  }

  const judged = new Map((judge?.assertions || []).map((item) => [item.id, item]));
  for (const assertion of uat.assertions || []) {
    const entry = judged.get(assertion.id);
    const rawVerdict = entry?.verdict || 'unknown';
    const result = { id: assertion.id, kind: assertion.kind, text: assertion.text, verdict: rawVerdict, evidence: entry?.evidence || '' };
    verdict.assertions.push(result);
    if (assertion.kind === 'must') {
      if (rawVerdict === 'not_exercised') {
        verdict.incomplete = true;
        verdict.not_exercised = (verdict.not_exercised || []).concat(assertion.id);
      } else if (rawVerdict !== 'pass') {
        verdict.reasons.push(`Must ${assertion.id} ${rawVerdict}: ${assertion.text}`);
      }
    }
  }

  const expected = uat.expected_outcome?.end_state || 'either';
  const observed = observedEndState(call, genesys, genesysLatency);
  verdict.outcome = { expected, observed, pass: expected === 'either' || observed === 'unknown' ? null : expected === observed };
  if (verdict.outcome.pass === false) verdict.reasons.push(`Expected the call to be ${expected} but it was ${observed}.`);

  if (call.evaluation) {
    const reliabilityHints = evaluationReliabilityHints({ call, uat, policy, metrics: freshMetrics });
    const autoInc = autoIncompleteFromReliability(reliabilityHints, judge);
    if (autoInc.incomplete) {
      verdict.incomplete = true;
      verdict.auto_incomplete = true;
      verdict.reliability_hint_codes = autoInc.codes;
      verdict.reasons.push(autoInc.message);
    }
  }

  if (!judge) {
    verdict.status = verdict.auto_incomplete ? 'incomplete' : 'awaiting_judgement';
    return verdict;
  }
  verdict.judged_by = judge.judged_by || null;
  const scriptJudge = !isValidJudgeProvenance(judge.judged_by);
  if (scriptJudge) verdict.judge_provenance_warning = 'Judgement must be produced by a valid judge (unified audio judge or fresh subagent; judged_by missing or script-authored).';
  if (roundDir) {
    const { lintJudgeFile } = require('./judge-lint');
    const timeline = readJsonIfExists(path.join(roundDir, 'genesys', `${slot.slot_id}.recording-timeline.json`));
    const lint = lintJudgeFile({ judge, roundDir, slotId: slot.slot_id, timeline });
    verdict.judge_lint = lint;
    if (!lint.ok) {
      verdict.judge_lint_blocked = true;
      verdict.reasons.push(`Judge lint: ${lint.errors.join('; ')}`);
    }
  }
  const { lintJudgeAgainstGates } = require('./judge-lint');
  const gateLint = lintJudgeAgainstGates({ judge, uat, gates: verdict.metric_gates });
  if (gateLint.warnings.length) verdict.judge_gate_warnings = gateLint.warnings;
  if (gateLint.errors.length) {
    verdict.judge_lint_blocked = true;
    verdict.reasons.push(`Judge lint: ${gateLint.errors.join('; ')}`);
  }
  if (judge.evaluation_reliable === false) {
    verdict.incomplete = true;
    verdict.reasons.push(`Judge marked the tester evaluation unreliable: ${judge.reliability_note || 'no note'}`);
  }
  verdict.judge_observations = judge.observations || [];
  verdict.improvements = judge.improvements || [];
  if (verdict.judge_lint_blocked) {
    verdict.incomplete = true;
    verdict.status = 'awaiting_judgement';
    return verdict;
  }
  const mustAssertionFailed = verdict.assertions.some((item) => item.kind === 'must' && item.verdict === 'fail');
  const mustNotExercisedOnly = verdict.assertions.every((item) => item.kind !== 'must' || item.verdict === 'pass' || item.verdict === 'not_exercised')
    && (verdict.not_exercised?.length);
  verdict.status = verdict.reasons.length ? 'fail' : 'pass';
  if (mustNotExercisedOnly && mustAssertionFailed === false && verdict.incomplete) verdict.status = 'incomplete';
  else if (verdict.incomplete && verdict.status === 'fail' && !mustAssertionFailed) verdict.status = 'incomplete';
  return verdict;
}

function uatVerdict(uat, policy, attempts) {
  const passes = attempts.filter((attempt) => attempt.status === 'pass').length;
  const awaiting = attempts.filter((attempt) => attempt.status === 'awaiting_judgement').length;
  const incomplete = attempts.filter((attempt) => attempt.status === 'incomplete' || attempt.status === 'not_run').length;
  const reliableAttempts = attempts.filter(
    (attempt) => attempt.status !== 'incomplete' && attempt.status !== 'not_run' && attempt.status !== 'awaiting_judgement' && !attempt.incomplete,
  );
  const failedGates = policy.everyAttempt.filter(
    (key) => reliableAttempts.some((attempt) => attempt.voice?.[key] && !attempt.voice[key].pass),
  );
  const requiredRound = Math.min(policy.requiredPasses, attempts.length || policy.requiredPasses);
  let status;
  let partial_round = false;
  if (awaiting) status = 'awaiting_judgement';
  else if (failedGates.length) status = 'fail';
  else if (passes >= requiredRound && attempts.length >= policy.requiredPasses) status = 'pass';
  else if (passes + incomplete >= requiredRound) {
    status = 'incomplete';
    partial_round = passes >= requiredRound && attempts.length < policy.requiredPasses;
  } else status = 'fail';
  const scored = attempts.filter((attempt) => Object.keys(attempt.voice || {}).length);
  const dimensionMeans = {};
  for (const key of DIMENSION_KEYS) {
    const values = scored.map((attempt) => attempt.voice[key]?.score).filter((value) => Number.isFinite(value));
    dimensionMeans[key] = values.length ? Number((values.reduce((sum, value) => sum + value, 0) / values.length).toFixed(2)) : null;
  }
  const reasonCounts = {};
  for (const attempt of attempts) for (const reason of attempt.reasons) reasonCounts[reason] = (reasonCounts[reason] || 0) + 1;
  return {
    uat_id: uat.id,
    title: uat.title,
    category: uat.category,
    critical: policy.critical,
    emotional_load: uat.emotional_load || 'neutral',
    attempts: attempts.length,
    passes,
    required: policy.requiredPasses,
    required_round: requiredRound,
    attempts_policy: policy.attempts,
    partial_round,
    status,
    every_attempt_gates_failed: failedGates,
    dimension_means: dimensionMeans,
    top_reasons: Object.entries(reasonCounts).sort((left, right) => right[1] - left[1]).slice(0, 6).map(([reason, count]) => ({ reason, count })),
  };
}

function improvementThemes(attemptVerdicts) {
  const themes = new Map();
  const add = (key, example) => {
    const route = IMPROVEMENT_ROUTES[key] || IMPROVEMENT_ROUTES.assertion;
    const label = DIMENSIONS[key]?.label || METRIC_LABELS[key] || (key === 'outcome' ? 'Outcome' : 'Behaviour');
    const theme = themes.get(key) || { key, label, area: route.area, suggested_skills: route.skills, count: 0, examples: [] };
    theme.count += 1;
    if (example && theme.examples.length < 4) theme.examples.push(example);
    themes.set(key, theme);
  };
  for (const attempt of attemptVerdicts) {
    for (const [key, result] of Object.entries(attempt.voice || {})) if (!result.pass) add(key, `${attempt.slot_id}: ${result.score ?? 'missing'}/${result.threshold}`);
    for (const key of [...GATE_METRIC_KEYS, ...CONFIGURABLE_LATENCY_GATE_KEYS]) {
      const result = attempt.metric_gates?.[key] ?? attempt.metrics?.[key];
      if (result?.pass === false) add(key, `${attempt.slot_id}: ${result.value}`);
    }
    for (const key of attempt.latency_advisory?.exceeds_targets || []) {
      const value = key === 'time_to_first_agent_speech_ms'
        ? (attempt.latency_advisory?.agent_first_response_gap_ms ?? attempt.latency_advisory?.first_agent_words_ms)
        : attempt.latency_advisory?.[key];
      const theme = themes.get(key) || { key, label: `${METRIC_LABELS[key]} (advisory)`, area: (IMPROVEMENT_ROUTES[key] || IMPROVEMENT_ROUTES.assertion).area, suggested_skills: (IMPROVEMENT_ROUTES[key] || IMPROVEMENT_ROUTES.assertion).skills, count: 0, examples: [], advisory_only: true };
      theme.count += 1;
      theme.advisory_only = true;
      if (theme.examples.length < 4) theme.examples.push(`${attempt.slot_id}: ${value} (target ${attempt.latency_advisory?.targets?.[key]}, nice-to-have)`);
      themes.set(key, theme);
    }
    for (const assertion of attempt.assertions || []) if (assertion.kind === 'must' && assertion.verdict === 'fail') add('assertion', `${attempt.slot_id} ${assertion.id}: ${assertion.text}`);
    if (attempt.outcome?.pass === false) add('outcome', `${attempt.slot_id}: expected ${attempt.outcome.expected}, got ${attempt.outcome.observed}`);
  }
  return [...themes.values()].sort((left, right) => right.count - left.count);
}

function latencyRoundSummary(attemptVerdicts) {
  const advisories = attemptVerdicts.map((attempt) => attempt.latency_advisory).filter(Boolean);
  const pick = (getter) => median(advisories.map(getter).filter(Number.isFinite));
  const byUat = new Map();
  for (const attempt of attemptVerdicts) {
    if (!attempt.latency_advisory) continue;
    const list = byUat.get(attempt.uat_id) || [];
    list.push(attempt.latency_advisory);
    byUat.set(attempt.uat_id, list);
  }
  return {
    note: LATENCY_ADVISORY_NOTE,
    round: {
      response_gap_p50_ms: pick((item) => item.response_gap_p50_ms),
      response_gap_p90_ms: pick((item) => item.response_gap_p90_ms),
      max_dead_air_ms: pick((item) => item.max_dead_air_ms),
      first_audio_ms: pick((item) => item.first_audio_ms ?? item.time_to_first_agent_speech_gross_ms),
      greeting_end_ms: pick((item) => item.greeting_end_ms),
      first_agent_words_ms: pick((item) => item.first_agent_words_ms ?? item.time_to_first_agent_speech_net_ms),
      agent_first_response_gap_ms: pick((item) => item.agent_first_response_gap_ms),
      timing_precision_estimate_ms: pick((item) => item.timing_precision_estimate_ms),
      gaps_over_3000_ms: advisories.reduce((sum, item) => sum + (item.gaps_over_3000_ms || 0), 0),
    },
    per_uat: [...byUat.entries()].map(([uat_id, items]) => ({
      uat_id,
      response_gap_p90_ms: median(items.map((item) => item.response_gap_p90_ms).filter(Number.isFinite)),
      gaps_over_3000_ms: items.reduce((sum, item) => sum + (item.gaps_over_3000_ms || 0), 0),
    })),
    per_call: advisories,
  };
}

function latencyMarkdownTable(advisory) {
  if (!advisory) return ['No latency advisory data.'];
  const lines = [
    '## Latency (advisory, does not affect pass/fail)',
    '',
    `Timing source: ${advisory.timing_source || 'n/a'} (±~${advisory.timing_precision_estimate_ms ?? '?'} ms). ${advisory.gap_definition || ''}`,
    '',
    '| p50 gap | p90 gap | Max dead air | First audio | AVA 1st words | Opening gap | Gaps >3 s |',
    '| --- | --- | --- | --- | --- | --- | --- |',
    `| ${advisory.response_gap_p50_ms ?? 'n/a'} | ${advisory.response_gap_p90_ms ?? 'n/a'} | ${advisory.max_dead_air_ms ?? 'n/a'} | ${advisory.first_audio_ms ?? advisory.time_to_first_agent_speech_gross_ms ?? 'n/a'} | ${advisory.first_agent_words_ms ?? advisory.time_to_first_agent_speech_net_ms ?? 'n/a'} | ${advisory.agent_first_response_gap_ms ?? 'n/a'} | ${advisory.gaps_over_3000_ms ?? 0} |`,
  ];
  if (advisory.gaps_over_3000?.length) {
    lines.push('', 'Gaps over 3 s:', ...advisory.gaps_over_3000.map((gap) => `- ${gap.ms} ms (${gap.classification}): caller "${gap.caller_snippet}" → agent "${gap.agent_snippet}"`));
  }
  if (advisory.nice_to_have?.length) {
    lines.push('', 'Nice-to-have:', ...advisory.nice_to_have.map((item) => `- ${item}`));
  }
  return lines;
}

function median(values) {
  const list = values.filter((value) => Number.isFinite(value)).sort((left, right) => left - right);
  if (!list.length) return null;
  const middle = Math.floor(list.length / 2);
  return list.length % 2 ? list[middle] : Math.round((list[middle - 1] + list[middle]) / 2);
}

/** Round cost from call minutes at the tester's price; OpenAI calls also report billed tokens. */
function roundCost(plan, callList, minutes) {
  const price = testerPrice(plan?.tester || callList.find((call) => call.tester)?.tester);
  const cost = {
    minutes: Number(minutes.toFixed(1)),
    usd: Number((minutes * price.usd_per_minute).toFixed(2)),
    vendor: price.vendor,
    vendor_label: price.vendor_label,
    model: price.model,
    usd_per_minute: price.usd_per_minute,
    price_basis: price.price_basis,
  };
  const usageCosts = callList.map((call) => usageCostUsd(call.tester || plan?.tester, call.usage, (call.duration_ms || 0) / 60000)).filter((value) => value !== null);
  if (usageCosts.length) {
    cost.usage_usd = Number(usageCosts.reduce((sum, value) => sum + value, 0).toFixed(2));
    cost.usage_calls = usageCosts.length;
  }
  return cost;
}

function scoreRound(voiceDir, roundId) {
  const roundDir = path.join(voiceDir, 'rounds', roundId);
  const plan = readJsonIfExists(path.join(roundDir, 'plan.json'));
  if (!plan) throw new SafeError(`Round ${roundId} has no plan.json.`, 'ROUND_UNKNOWN');
  const config = loadConfig(voiceDir);
  const { suite, uats } = loadSuite(voiceDir);
  const calls = loadDir(path.join(roundDir, 'calls'));
  const judges = loadDir(path.join(roundDir, 'judge'));
  const genesys = loadDir(path.join(roundDir, 'genesys'));

  const configLatencyLimits = {};
  for (const source of [config?.metric_limits, config?.latency, config?.latency_thresholds]) {
    if (!source || typeof source !== 'object') continue;
    for (const key of ['latency_p90_warn_ms', 'latency_p90_fail_ms', 'dead_air_fail_ms']) {
      if (source[key] !== undefined) configLatencyLimits[key] = source[key];
    }
  }
  const attemptVerdicts = [];
  const byUat = new Map();
  for (const slot of plan.slots) {
    const uat = uats.get(slot.uat_id);
    if (!uat) throw new SafeError(`${slot.uat_id} is in the plan but no longer in the suite.`, 'UAT_UNKNOWN');
    const basePolicy = effectivePolicy(uat, suite, config);
    const policy = Object.keys(configLatencyLimits).length
      ? {
          ...basePolicy,
          metricLimits: {
            ...basePolicy.metricLimits,
            ...configLatencyLimits,
            ...(suite.metric_limits || {}),
            ...(uat.metric_limits || {}),
          },
        }
      : basePolicy;
    const verdict = attemptVerdict({ uat, policy, slot, call: calls.get(slot.slot_id), judge: judges.get(slot.slot_id), genesys: genesys.get(slot.slot_id), roundDir });
    attemptVerdicts.push(verdict);
    if (!byUat.has(uat.id)) byUat.set(uat.id, { uat, policy, attempts: [] });
    byUat.get(uat.id).attempts.push(verdict);
  }
  const uatVerdicts = [...byUat.values()].map(({ uat, policy, attempts }) => uatVerdict(uat, policy, attempts));
  const evaluated = attemptVerdicts.filter((attempt) => Object.keys(attempt.voice || {}).length);
  const dimensionMeans = {};
  for (const key of DIMENSION_KEYS) {
    const values = evaluated.map((attempt) => attempt.voice[key]?.score).filter(Number.isFinite);
    dimensionMeans[key] = values.length ? Number((values.reduce((sum, value) => sum + value, 0) / values.length).toFixed(2)) : null;
  }
  const callList = [...calls.values()];
  const minutes = callList.reduce((sum, call) => sum + (call.duration_ms || 0) / 60000, 0);
  const counts = (status) => uatVerdicts.filter((item) => item.status === status).length;
  const allPass = uatVerdicts.length > 0 && uatVerdicts.every((item) => item.status === 'pass');
  const scorecard = {
    round_id: roundId,
    scored_at: new Date().toISOString(),
    ava_version: plan.ava_version,
    ava_agent_id: plan.ava_agent_id,
    purpose: plan.purpose,
    depth: plan.depth,
    full_round: plan.full_round,
    certifies: plan.certifies,
    suite_pass: Boolean(plan.certifies && allPass && uatVerdicts.length === uats.size),
    totals: {
      uats: uatVerdicts.length,
      passed: counts('pass'),
      failed: counts('fail'),
      incomplete: counts('incomplete'),
      awaiting_judgement: counts('awaiting_judgement'),
      attempts_planned: plan.slots.length,
      attempts_called: callList.length,
      attempts_passed: attemptVerdicts.filter((attempt) => attempt.status === 'pass').length,
      evaluations_received: callList.filter((call) => call.evaluation).length,
    },
    dimension_means: dimensionMeans,
    metric_medians: {
      response_gap_p50_ms: median(attemptVerdicts.map((attempt) => attempt.latency_advisory?.response_gap_p50_ms)),
      response_gap_p90_ms: median(attemptVerdicts.map((attempt) => attempt.latency_advisory?.response_gap_p90_ms)),
      time_to_first_agent_speech_ms: median(attemptVerdicts.map((attempt) => attempt.latency_advisory?.agent_first_response_gap_ms ?? attempt.latency_advisory?.first_agent_words_ms)),
      longest_agent_turn_ms: median(attemptVerdicts.map((attempt) => attempt.metric_gates?.longest_agent_turn_ms?.value ?? attempt.metrics?.longest_agent_turn_ms?.value)),
      min_mos: median([...genesys.values()].map((record) => record.conversation?.media_quality?.min_mos)),
    },
    latency_advisory: latencyRoundSummary(attemptVerdicts),
    effort_mean: (() => {
      const values = callList.map((call) => call.evaluation?.effort).filter(Number.isFinite);
      return values.length ? Number((values.reduce((sum, value) => sum + value, 0) / values.length).toFixed(2)) : null;
    })(),
    cost: roundCost(plan, callList, minutes),
    uats: uatVerdicts,
    attempts: attemptVerdicts,
    improvement_themes: improvementThemes(attemptVerdicts),
    judge_provenance_warnings: attemptVerdicts.filter((attempt) => attempt.judge_provenance_warning).map((attempt) => ({
      slot_id: attempt.slot_id,
      judged_by: attempt.judged_by,
      warning: attempt.judge_provenance_warning,
    })),
  };
  const humanReview = enrichReviewsFromScorecard(roundDir, scorecard);
  scorecard.human_review = {
  ...summarizeHumanAgreement(humanReview.reviews),
  reviews: humanReview.reviews.map((row) => ({
    slot_id: row.slot_id,
    genesys_conversation_id: row.genesys_conversation_id,
    human_verdict: row.human_verdict,
    pipeline_verdict: row.pipeline_verdict,
    agrees: row.agrees,
  })),
  };
  writeJson(path.join(roundDir, 'scorecard.json'), scorecard);
  fs.writeFileSync(path.join(roundDir, 'scorecard.md'), scorecardMarkdown(scorecard), 'utf8');
  return scorecard;
}

function scorecardMarkdown(scorecard) {
  const lines = [
    `# Voice UAT scorecard ${scorecard.round_id}`,
    '',
    `AVA version ${scorecard.ava_version ?? 'n/a'} | depth ${scorecard.depth} | ${scorecard.full_round ? 'full round' : 'partial round'} | suite ${scorecard.suite_pass ? 'PASS' : 'not passed'}`,
    '',
    `UATs: ${scorecard.totals.passed} pass, ${scorecard.totals.failed} fail, ${scorecard.totals.incomplete} incomplete, ${scorecard.totals.awaiting_judgement} awaiting judgement (of ${scorecard.totals.uats}).`,
    `Calls: ${scorecard.totals.attempts_called}/${scorecard.totals.attempts_planned}, evaluations ${scorecard.totals.evaluations_received}, cost about ${scorecard.cost.usage_usd ?? scorecard.cost.usd} USD for ${scorecard.cost.minutes} minutes${scorecard.cost.vendor_label ? ` (${scorecard.cost.vendor_label} ${scorecard.cost.model}${scorecard.cost.usage_usd !== undefined ? ', from billed tokens' : ''})` : ''}.`,
    scorecard.human_review?.decided
      ? `Human review agreement: ${scorecard.human_review.agreed}/${scorecard.human_review.decided} (${scorecard.human_review.agreement_rate ?? 'n/a'}).`
      : '',
    '',
    '| UAT | Title | Result | Passes | Top reason |',
    '| --- | --- | --- | --- | --- |',
    ...scorecard.uats.map((item) => {
      const passCol = item.partial_round
        ? `${item.passes}/${item.attempts} attempt(s) passed; suite needs ${item.required} of ${item.attempts_policy}`
        : `${item.passes}/${item.attempts} (need ${item.required} of ${item.attempts_policy})`;
      const top = item.partial_round ? 'Partial round — not enough attempts for a UAT verdict' : (item.top_reasons[0]?.reason || '');
      return `| ${item.uat_id}${item.critical ? ' (critical)' : ''} | ${item.title.replace(/\|/g, '/')} | ${item.status} | ${passCol} | ${top.replace(/\|/g, '/')} |`;
    }),
    '',
    '### Attempts (Genesys conversation id)',
    '',
    `| Slot | Genesys conversation | ${scorecard.cost.vendor_label || 'Tester'} call (secondary) | Result |`,
    '| --- | --- | --- | --- |',
    ...scorecard.attempts.map((item) => `| ${item.slot_id} | ${item.genesys_conversation_label || 'Genesys id pending'} | ${item.tester_call_id || item.xai_call_id || '—'} | ${item.status} |`),
    '',
    '## Improvement themes',
    '',
    ...(scorecard.improvement_themes.length
      ? scorecard.improvement_themes.map((theme) => `- ${theme.label}${theme.advisory_only ? ' [advisory]' : ''} (${theme.count}): ${theme.examples.join('; ')}. Route: ${theme.suggested_skills.join(', ')}`)
      : ['- None.']),
    '',
    ...latencyMarkdownTable(
      scorecard.latency_advisory?.round
        ? {
            ...scorecard.latency_advisory.round,
            first_audio_ms: scorecard.latency_advisory.round.first_audio_ms,
            first_agent_words_ms: scorecard.latency_advisory.round.first_agent_words_ms,
            agent_first_response_gap_ms: scorecard.latency_advisory.round.agent_first_response_gap_ms,
            note: scorecard.latency_advisory.note,
            timing_source: 'round median',
            gap_definition: 'end of caller speech to agent audio (customer-heard); see per-call packs',
          }
        : null,
    ).slice(0, 14),
    '',
  ];
  return lines.join('\n');
}

module.exports = { attemptVerdict, decompositionMarkdown, improvementThemes, latencyMarkdownTable, observedEndState, scoreRound, scorecardMarkdown, slotMetricGates, uatVerdict };
