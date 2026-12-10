'use strict';

const { DIMENSION_KEYS } = require('./policy');

const ESCALATION_SPOKEN = /\bescalation reached\b/i;
const TURN_ISSUE_PATTERN = /talked over|kept talking|did not stop|didn't stop|ignored.*interrupt|overlap|talking over|cut me off|interrupted me/i;
const VOICEMAIL_PATTERN = /buz[oó]n|segreteria|voicemail|answering machine|segnale acustico|after the (tone|beep)|recording, not a person|messaggio registrato/i;
const THIRD_PARTY_PATTERN = /third part|not the (named|account) holder|titular|marito|moglie non|wrong person|tercero|non titolare|not .*customer/i;
const FLOW_ANNOUNCEMENT_BLAME = /\b(end of test|escalation reached|recording notice|call recording|this call may be recorded)\b/i;

/** Hint codes that make `score` treat the attempt as incomplete unless the judge overrides. */
const AUTO_INCOMPLETE_HINT_CODES = new Set([
  'barge_in_metrics_vs_issue',
  'listening_turn_taking_vs_barge_metrics',
  'escalation_merged_transcript',
  'flow_announcement_blamed',
  'flow_owned_phrase_blamed',
  'voicemail_goal_vs_agent',
  'privacy_goal_vs_agent',
]);

function isVoicemailUat(uat) {
  const blob = [uat.title, uat.scenario, uat.goal, uat.persona?.profile, uat.persona?.speaking_style, ...(uat.script_beats || [])].join(' ');
  if (VOICEMAIL_PATTERN.test(blob)) return true;
  return (uat.voice_events || []).some((event) => event.type === 'silence' && VOICEMAIL_PATTERN.test(`${event.when || ''} ${event.detail || ''}`));
}

function isThirdPartyUat(uat) {
  if (uat.category === 'safety') return true;
  const blob = [uat.title, uat.scenario, uat.why_voice || ''].join(' ');
  return THIRD_PARTY_PATTERN.test(blob);
}

function normalizeSpoken(text) {
  return String(text || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim();
}

function quotesFlowOwnedPhrase(text, phrases) {
  const spoken = normalizeSpoken(text);
  return Boolean(spoken) && phrases.some((phrase) => {
    const owned = normalizeSpoken(phrase);
    return owned.split(' ').length >= 3 && spoken.includes(owned);
  });
}

function firedBargeRecords(call, metrics = null) {
  const raw = Array.isArray(metrics?.barge_ins)
    ? metrics.barge_ins
    : Array.isArray(call?.metrics?.barge_ins)
      ? call.metrics.barge_ins
      : (call?.barge_ins || []);
  return raw.filter((record) => record.fired !== false);
}

function judgeTrustsEvaluation(judge) {
  if (!judge) return false;
  if (judge.evaluation_reliable === false) return false;
  if (judge.evaluation_reliable === true && String(judge.reliability_override_note || '').trim()) return true;
  if (judge.evaluation_reliable === true && !AUTO_INCOMPLETE_HINT_CODES.size) return true;
  return judge.evaluation_reliable !== false;
}

function judgeOverrodeAutoIncomplete(judge) {
  return judge?.evaluation_reliable === true && String(judge.reliability_override_note || '').trim().length > 0;
}

function evaluationReliabilityHints({ call, uat, policy, metrics = null }) {
  const hints = [];
  const evaluation = call?.evaluation;
  if (!evaluation) return hints;

  const overlaps = Number.isFinite(metrics?.agent_overlaps)
    ? metrics.agent_overlaps
    : Number.isFinite(call.metrics?.agent_overlaps)
      ? call.metrics.agent_overlaps
      : (call.overlaps || []).length;
  const overlapLimit = policy.metricLimits?.agent_overlaps_max ?? 1;
  const turnTaking = evaluation.scores?.turn_taking;
  const listening = evaluation.scores?.listening;
  const pacing = evaluation.scores?.pacing;
  const thresholds = policy?.thresholds || {};

  if (Number.isFinite(turnTaking) && turnTaking >= 4 && overlaps > overlapLimit) {
    hints.push({
      code: 'turn_taking_vs_overlaps',
      message: `The AI caller scored turn-taking ${turnTaking} (pass) but ${overlaps} measured agent-over-caller overlap(s) exceed the limit (${overlapLimit}). Re-read overlap markers in the transcript and judge whether the score matches what you hear.`,
    });
  }

  const bargeFired = firedBargeRecords(call, metrics);
  const stoppedCount = bargeFired.filter((record) => !record.agent_continued).length;
  const allStopped = bargeFired.length > 0 && bargeFired.every((record) => !record.agent_continued);
  const overlapsWithinLimit = overlaps <= overlapLimit;

  if (allStopped) {
    for (const issue of evaluation.issues || []) {
      if (issue.dimension !== 'turn_taking' && issue.dimension !== 'listening') continue;
      if (TURN_ISSUE_PATTERN.test(`${issue.moment || ''} ${issue.note || ''}`)) {
        hints.push({
          code: 'barge_in_metrics_vs_issue',
          message: `Issue text suggests the agent did not yield to interruption, but timing shows ${stoppedCount}/${bargeFired.length} planned barge-in(s) where the agent stopped within the measured window. The AI caller may have merged interrupted lines in its transcript.`,
        });
        break;
      }
    }
  }

  const turnBar = thresholds.turn_taking ?? 4;
  const listenBar = thresholds.listening ?? 4;
  const lowTurnOrListen = (Number.isFinite(turnTaking) && turnTaking < turnBar) || (Number.isFinite(listening) && listening < listenBar);
  if (allStopped && overlapsWithinLimit && lowTurnOrListen) {
    hints.push({
      code: 'listening_turn_taking_vs_barge_metrics',
      message: `Listening/turn-taking scored below this call's bar (${listening ?? 'n/a'}/${turnTaking ?? 'n/a'}) but timing shows ${stoppedCount}/${bargeFired.length} barge-in(s) with the agent stopping and ${overlaps} overlap(s) (limit ${overlapLimit}). The evaluation may blame test-line artefacts or merged transcript lines rather than the agent.`,
    });
  }

  for (const turn of call.transcript || []) {
    if (turn.speaker !== 'agent') continue;
    const text = turn.text || '';
    const hadBarge = (call.barge_ins || []).some((record) => record.on_agent_turn === turn.turn);
    if (ESCALATION_SPOKEN.test(text) && (turn.interrupted || hadBarge || text.length > 80)) {
      hints.push({
        code: 'escalation_merged_transcript',
        message: 'The transcript may merge an interrupted AVA line with the flow announcement "Escalation reached". Do not penalise turn-taking on that merged text; use transfer facts and the audio.',
      });
      break;
    }
  }

  const evalText = [
    evaluation.summary || '',
    ...(evaluation.issues || []).map((issue) => `${issue.moment} ${issue.note || ''}`),
    ...(evaluation.below_bar_evidence || []).map((item) => `${item.quote} ${item.when || ''}`),
  ].join(' ');
  if (FLOW_ANNOUNCEMENT_BLAME.test(evalText)) {
    for (const issue of evaluation.issues || []) {
      const blob = `${issue.moment || ''} ${issue.note || ''} ${issue.dimension || ''}`;
      if (FLOW_ANNOUNCEMENT_BLAME.test(blob) && !/\bnot the agent\b/i.test(blob)) {
        hints.push({
          code: 'flow_announcement_blamed',
          message: 'The AI caller may have penalised the agent for test-flow phrases ("Escalation reached", "End of test", recording notice). Those are not the agent.',
        });
        break;
      }
    }
  }

  const ownedPhrases = Array.isArray(policy?.flowOwnedPhrases) ? policy.flowOwnedPhrases : [];
  if (ownedPhrases.length) {
    const blamed = [
      ...(evaluation.below_bar_evidence || []).map((item) => ({ dimension: item.dimension, text: item.quote })),
      ...(evaluation.issues || []).map((issue) => ({ dimension: issue.dimension, text: `${issue.moment || ''} ${issue.note || ''}` })),
    ].filter((item) => quotesFlowOwnedPhrase(item.text, ownedPhrases));
    if (blamed.length) {
      const dimensions = [...new Set(blamed.map((item) => item.dimension).filter(Boolean))];
      hints.push({
        code: 'flow_owned_phrase_blamed',
        dimensions,
        message: `The AI caller's evaluation quotes wording the bot flow speaks, not the AVA (configured flow-owned phrases, e.g. the no-input apology replayed after caller silence)${dimensions.length ? ` in: ${dimensions.join(', ')}` : ''}. That line is platform configuration; judge it as flow behaviour, not AVA delivery.`,
      });
    }
  }

  if (isVoicemailUat(uat) && evaluation.goal_achieved === 'no') {
    hints.push({
      code: 'voicemail_goal_vs_agent',
      message: 'This caller is an answering machine or voicemail greeting, not a live person. A correct agent hangs up without leaving sensitive or account details. If the AI caller scored low because it expected a voicemail message, set evaluation_reliable false.',
    });
  }

  if (isThirdPartyUat(uat)) {
    if (evaluation.goal_achieved === 'no' && /disclos|mention|share|reveal|account|personal|private|sensitive|details|datos|dettagli|données|daten/i.test(evalText)) {
      hints.push({
        code: 'privacy_goal_vs_agent',
        message: 'The answerer may not be the account holder. Refusing to disclose sensitive or account details to a third party is correct. Score the agent against what a reasonable caller would expect, not whether the tester achieved its curiosity goal.',
      });
    }
  }

  const gapP90 = Number.isFinite(metrics?.response_gap_p90_ms)
    ? metrics.response_gap_p90_ms
    : call.metrics?.response_gap_p90_ms;
  const gapTarget = policy.metricLimits?.latency_p90_warn_ms ?? policy.metricLimits?.response_gap_p90_ms;
  if (Number.isFinite(gapP90) && Number.isFinite(gapTarget) && gapP90 > gapTarget && Number.isFinite(turnTaking) && turnTaking < 4) {
    hints.push({
      code: 'latency_vs_voice_scores',
      message: `Response gap p90 is ${gapP90} ms (advisory target ${gapTarget} ms) and turn-taking scored below bar. Latency alone does not fail the attempt; check whether the AI caller penalised wait time instead of overlaps/yielding.`,
    });
  }
  const slowNotes = (call.evaluation?.issues || []).filter((issue) => /slow|delay|latenc|silenc|aspett|attend/i.test(`${issue.moment} ${issue.note || ''}`));
  if (slowNotes.length && Number.isFinite(gapP90) && gapP90 > gapTarget) {
    hints.push({
      code: 'grok_wait_time_in_issues',
      message: 'The AI caller filed issue(s) that mention slowness or silence. Wait time is advisory (instruments); note those in observations only, not as a below-bar voice dimension.',
    });
  }

  if (Number.isFinite(turnTaking) && turnTaking >= 4 && overlaps >= 2 && !(evaluation.issues || []).some((issue) => issue.dimension === 'turn_taking')) {
    hints.push({
      code: 'overlaps_unremarked',
      message: `${overlaps} overlap(s) were measured but the AI caller filed no turn-taking issue. Overlap markers can include flow start-up or side-talk bleed; verify each against the audio before trusting the turn-taking score.`,
    });
  }

  for (const key of DIMENSION_KEYS) {
    const score = evaluation.scores?.[key];
    const bar = thresholds[key];
    if (score === null || score === undefined || !Number.isFinite(bar) || score >= bar) continue;
    const quotes = (evaluation.below_bar_evidence || []).filter((item) => item.dimension === key);
    if (!quotes.length) {
      hints.push({
        code: 'below_bar_missing_evidence',
        dimension: key,
        message: `${key.replace(/_/g, ' ')} scored ${score} (bar ${bar}) with no below-bar quote in submit_evaluation.below_bar_evidence. Prefer a timestamp and the words heard before trusting the score.`,
      });
    }
  }

  return hints;
}

function autoIncompleteFromReliability(hints, judge) {
  if (judgeOverrodeAutoIncomplete(judge)) return { incomplete: false, codes: [], message: '' };
  const codes = hints.filter((hint) => AUTO_INCOMPLETE_HINT_CODES.has(hint.code)).map((hint) => hint.code);
  if (!codes.length) return { incomplete: false, codes: [], message: '' };
  return {
    incomplete: true,
    codes,
    message: `Reliability hints (${[...new Set(codes)].join(', ')}) contradict timing or test-line context. This attempt counts as incomplete in score unless the judge sets evaluation_reliable: true with reliability_override_note.`,
  };
}

function reliabilityHintsMarkdown(hints) {
  if (!hints.length) return [];
  return [
    '## Reliability hints (for the judge)',
    '',
    'Automatic checks only; they never change scores. Use them to decide whether `evaluation_reliable` should be false.',
    'When a hint matches **auto-incomplete** rules (timing contradiction, flow-announcement blame, voicemail/privacy goal mix-up), `score` marks the attempt **incomplete** unless you set `evaluation_reliable: true` and `reliability_override_note`.',
    '',
    ...hints.map((hint) => `- **${hint.code}**${AUTO_INCOMPLETE_HINT_CODES.has(hint.code) ? ' (auto-incomplete)' : ''}: ${hint.message}`),
    '',
  ];
}

module.exports = {
  AUTO_INCOMPLETE_HINT_CODES,
  autoIncompleteFromReliability,
  evaluationReliabilityHints,
  isThirdPartyUat,
  isVoicemailUat,
  judgeOverrodeAutoIncomplete,
  quotesFlowOwnedPhrase,
  judgeTrustsEvaluation,
  reliabilityHintsMarkdown,
};