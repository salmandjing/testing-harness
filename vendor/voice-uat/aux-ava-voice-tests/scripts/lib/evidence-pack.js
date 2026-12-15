'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { buildLatencyAdvisory } = require('./metrics');
const { evaluationReliabilityHints, reliabilityHintsMarkdown } = require('./evaluation-reliability');
const { DIMENSIONS, DIMENSION_KEYS, GATE_METRIC_KEYS, LATENCY_ADVISORY_NOTE, METRIC_LABELS } = require('./policy');
const { decompositionMarkdown, latencyMarkdownTable, slotMetricGates } = require('./scoring');
const { decomposeCallLatency } = require('./latency-decomposition');
const { SafeError } = require('./scrub');
const { effectivePolicy, loadConfig, loadSuite, readJsonIfExists } = require('./suite');
const { genesysConversationLabel, xaiCallIdSecondary } = require('./genesys-conversation-id');
const { closeSectionMarkdown } = require('./ava-close');
const { DIAL_IN_CALLER, DIAL_IN_LABEL, VENDORS } = require('./vendors');
const { ASSERTION_VERDICTS, ROOT_CAUSE_AREAS } = require('./briefs');

/** Names for the AI caller that placed this call; defaults to OpenAI GPT-Live. */
function evidenceTesterLabels(call) {
  const vendorId = call?.tester?.vendor || 'openai';
  if (vendorId === 'xai') {
    return { caller: 'Grok', short: 'xAI', label: `xAI Grok${call?.tester?.model ? ` ${call.tester.model}` : ''}` };
  }
  const vendor = VENDORS[vendorId] || VENDORS.openai;
  const dialIn = call?.tester?.call_direction !== 'genesys_dials';
  const label = dialIn ? DIAL_IN_LABEL : vendor.label;
  return { caller: dialIn ? DIAL_IN_CALLER : vendor.caller, short: vendor.short_label, label: `${label}${call?.tester?.model ? ` ${call.tester.model}` : ''}` };
}

function clock(ms) {
  if (!Number.isFinite(ms)) return '--:--';
  const totalTenths = Math.max(0, Math.round(ms / 100));
  const minutes = Math.floor(totalTenths / 600);
  const seconds = ((totalTenths % 600) / 10).toFixed(1).padStart(4, '0');
  return `${String(minutes).padStart(2, '0')}:${seconds}`;
}

function hasAuthoritativeTimeline(roundDir, slotId) {
  const timeline = readJsonIfExists(path.join(roundDir, 'genesys', `${slotId}.recording-timeline.json`));
  return Boolean(timeline?.authoritative && timeline?.sequence?.length);
}

function silenceGapMarkers(roundDir, slotId, judge) {
  const fromJudge = judge?.audio_prep?.silence_gaps;
  if (Array.isArray(fromJudge) && fromJudge.length) {
    return fromJudge.map((gap) => {
      if (typeof gap?.label === 'string' && gap.label.trim()) return `- ${gap.label.trim()}`;
      const start = clock(gap.startMs ?? gap.start_ms);
      const end = clock(gap.endMs ?? gap.end_ms);
      const origSec = ((Number(gap.durationMs ?? gap.originalDurationMs ?? gap.original_ms ?? ((gap.endMs ?? 0) - (gap.startMs ?? 0))) || 0) / 1000).toFixed(1);
      const stubSec = ((Number(gap.stubDurationMs ?? gap.stub_ms ?? 500) || 500) / 1000).toFixed(1);
      return `- [SILENCE GAP: ${start}–${end} (${origSec}s silence, compressed to ${stubSec}s stub for judging)]`;
    });
  }
  const timeline = readJsonIfExists(path.join(roundDir, 'genesys', `${slotId}.recording-timeline.json`));
  const seq = Array.isArray(timeline?.sequence) ? timeline.sequence : [];
  const derived = [];
  for (let i = 1; i < seq.length; i += 1) {
    const prevEnd = Number(seq[i - 1]?.audio_end_ms ?? seq[i - 1]?.genesys_ms);
    const nextStart = Number(seq[i]?.audio_start_ms ?? seq[i]?.genesys_ms);
    if (Number.isFinite(prevEnd) && Number.isFinite(nextStart) && (nextStart - prevEnd) > 1500) {
      derived.push(`- [SILENCE GAP: ${clock(prevEnd)}–${clock(nextStart)} (${((nextStart - prevEnd) / 1000).toFixed(1)}s between table turns ${seq[i - 1].turn} and ${seq[i].turn})]`);
    }
  }
  return derived;
}

function recordingTimelineLines(roundDir, slotId, policy = {}, judge = null) {
  const { timelineMarkdown } = require('./genesys-authoritative-timeline');
  const timeline = readJsonIfExists(path.join(roundDir, 'genesys', `${slotId}.recording-timeline.json`));
  if (!timeline?.sequence?.length) return [];
  const gaps = silenceGapMarkers(roundDir, slotId, judge);
  return [
    '## Judging instructions (mandatory)',
    '',
    '**Order and timing come ONLY from the authoritative table below.** Cite **table turn numbers** and Genesys times (`table turn N (Genesys 00:MM.S)`) in every verdict. Do not use the AI caller\'s timestamps or turn order.',
    '',
    '## Authoritative timeline (Genesys reporting turns)',
    '',
    ...timelineMarkdown(timeline, { platformPhrases: policy.judgePlatformPhrases ?? policy.platformEndPhrases ?? [] }),  // edit 14
    '',
    ...(gaps.length ? ['### Silence gap markers (>1.5 s)', '', ...gaps, ''] : []),
  ];
}

function trajectorySectionLines({ uat, genesysLatency, judge }) {
  let result = judge?.trajectory_result || null;
  if (!result) {
    try {
      const { validateTrajectory } = require('./trajectory-validator');
      result = validateTrajectory({
        uat,
        reportingTurns: genesysLatency?.reporting_turns || [],
      });
    } catch {
      result = null;
    }
  }
  if (!result) return [];
  const lines = [
    '## Tool trajectory (Layer-0 deterministic)',
    '',
    `Status: **${result.status || (result.passed ? 'pass' : 'fail')}** (passed: ${result.passed ? 'yes' : 'no'}).`,
  ];
  if (result.summary) lines.push(`Summary: ${result.summary}`);
  if (Array.isArray(result.expected) && result.expected.length) lines.push(`- Expected tools: ${result.expected.map((t) => (typeof t === 'string' ? t : t.name || JSON.stringify(t))).join(', ')}`);
  if (Array.isArray(result.observed) && result.observed.length) lines.push(`- Observed tools: ${result.observed.map((t) => (typeof t === 'string' ? t : t.name || JSON.stringify(t))).join(', ')}`);
  if (Array.isArray(result.missing) && result.missing.length) lines.push(`- Missing required tools: ${JSON.stringify(result.missing)}`);
  if (Array.isArray(result.unexpected) && result.unexpected.length) lines.push(`- Unexpected/forbidden tools: ${JSON.stringify(result.unexpected)}`);
  if (Array.isArray(result.argMismatches) && result.argMismatches.length) lines.push(`- Argument mismatches: ${JSON.stringify(result.argMismatches)}`);
  lines.push('');
  return lines;
}

function transcriptLines(call, { authoritative = false } = {}) {
  const markers = [];
  for (const record of call.barge_ins || []) markers.push({ t: record.t, text: record.fired ? `>> planned barge-in fired (${record.mode || 'fixture'}) on agent turn ${record.on_agent_turn}` : `>> planned barge-in skipped (${record.reason})` });
  for (const window of call.silence_windows || []) markers.push({ t: window.start, text: `>> caller silent for ${window.seconds}s (planned, ${window.trigger || 'cue'})` });
  for (const overlap of call.overlaps || []) markers.push({ t: overlap.t, text: `>> agent started talking while the caller was still audible (turn ${overlap.agent_turn})` });
  for (const dtmf of call.dtmf_sent || []) markers.push({ t: dtmf.t, text: `>> caller pressed keys ${dtmf.digits || '(digits not reported)'}${dtmf.sent === false ? ` (failed: ${dtmf.error || 'unconfirmed'})` : ''}` });
  if (call.end_of_test_at_ms !== null && call.end_of_test_at_ms !== undefined) markers.push({ t: call.end_of_test_at_ms, text: '>> "End of test" heard' });
  if (authoritative) {
    const callerLines = (call.transcript || [])
      .filter((turn) => turn.text)
      .map((turn) => `${turn.speaker === 'agent' ? 'AGENT' : 'CALLER'}${turn.kind === 'barge_in' ? ' (barge-in)' : ''}: ${turn.text}`);
    return [
      "The AI caller's own record of its words — **not for ordering or timing** (unordered):",
      '',
      ...callerLines,
    ];
  }
  const rows = [
    ...(call.transcript || []).map((turn) => ({
      t: turn.start,
      text: `${clock(turn.start)}-${clock(turn.end)} ${turn.speaker === 'agent' ? 'AGENT ' : 'CALLER'}${turn.kind === 'barge_in' ? ' (barge-in)' : ''}${turn.interrupted ? ' (cut off)' : ''}${turn.approx ? ' (timing approx.)' : ''}: ${turn.text || '(no transcript)'}`,
    })),
    ...markers.map((marker) => ({ t: marker.t, text: `${clock(marker.t)} ${marker.text}` })),
  ];
  return rows.sort((left, right) => left.t - right.t).map((row) => row.text);
}

function evaluationLines(call, policy, judge = null) {
  const evaluation = call.evaluation || (judge?.scores ? judge : null);
  if (!evaluation) return ['Evaluation pending (runs in unified-audio-judge at round-close).'];
  const source = call.evaluation_source || (judge?.judge_model ? `unified_audio_judge (${judge.judge_model})` : 'unknown');
  const lines = [
    `Source: ${source}${judge?.judge_escalated ? ` (escalated: ${(judge.escalation_reasons || []).join(', ')})` : ''}. Goal achieved: ${evaluation.goal_achieved ?? 'n/a'}. Effort: ${evaluation.effort ?? 'n/a'}/5.${Number.isFinite(judge?.judge_cost_usd) ? ` Judge cost: $${judge.judge_cost_usd.toFixed(4)}.` : ''}`,
  ];
  if (policy.thresholdContext?.naturalness?.reason) {
    lines.push(`Naturalness pass threshold ${policy.thresholds.naturalness} because: ${policy.thresholdContext.naturalness.reason}.`);
  }
  lines.push(
    '',
    '| Dimension | Score | Bar | Result |',
    '| --- | --- | --- | --- |',
    ...DIMENSION_KEYS.map((key) => {
      const score = evaluation.scores?.[key];
      const threshold = policy.thresholds[key];
      const quotes = (evaluation.below_bar_evidence || []).filter((item) => item.dimension === key);
      const quoteNote = score !== null && score !== undefined && score < threshold && quotes.length
        ? ` — ${quotes.map((item) => `"${item.quote}"${item.when ? ` (${item.when})` : ''}`).join('; ')}`
        : score !== null && score !== undefined && score < threshold ? ' — no below-bar quote provided' : '';
      return `| ${DIMENSIONS[key].label}${policy.everyAttempt.includes(key) ? ' (every attempt)' : ''} | ${score ?? 'missing'} | ${threshold} | ${score !== null && score !== undefined && score >= threshold ? 'pass' : `FAIL${quoteNote}`} |`;
    }),
    '',
    `Summary: ${evaluation.summary || '(none)'}`,
  );
  const belowBar = (evaluation.below_bar_evidence || []).filter((item) => {
    const score = evaluation.scores?.[item.dimension];
    const bar = policy.thresholds[item.dimension];
    return score !== null && score !== undefined && bar !== undefined && score < bar;
  });
  if (belowBar.length) {
    lines.push('', 'Below-bar evidence:');
    for (const item of belowBar) {
      lines.push(`- ${item.dimension}: "${item.quote}"${item.when ? ` (${item.when})` : ''}`);
    }
  }
  if (evaluation.issues?.length) lines.push('', 'Issues:', ...evaluation.issues.map((issue) => `- [${issue.severity}] ${issue.dimension}${issue.root_cause_area ? ` (${issue.root_cause_area})` : ''}: ${issue.moment}${issue.note ? ` - ${issue.note}` : ''}`));
  if (evaluation.highlights?.length) lines.push('', 'Highlights:', ...evaluation.highlights.map((item) => `- ${item}`));
  return lines;
}

function overlapSourceLine(metrics) {
  if (metrics.agent_overlaps_source !== 'trunk_recording') {
    return metrics.agent_overlaps_raw > metrics.agent_overlaps
      ? `Overlaps: ${metrics.agent_overlaps} measured (${metrics.agent_overlaps_raw} raw; test-flow/empty tail turns excluded).`
      : null;
  }
  const describe = (items) => items.map((item) => `table turn ${item.ava_turn} over caller turn ${item.caller_turn}, ${(item.together_ms / 1000).toFixed(1)} s together`).join('; ');
  const where = describe(metrics.agent_overlap_details || []);
  const brief = describe(metrics.agent_brief_collisions || []);
  return [
    `Overlaps measured on the trunk recording (AVA audio starting while the caller is mid-utterance at the Genesys edge and running on with the caller for 1.5 s or more): ${metrics.agent_overlaps}${where ? ` (${where})` : ''}.`,
    brief ? `Brief collisions, not counted (AVA prompt cut by barge-in or by the caller finishing within 1.5 s: the platform yielded): ${brief}.` : '',
    `Caller-side count ${metrics.agent_overlaps_xai ?? 'n/a'} is not used: the AI caller cannot hear the line while it speaks and adds its own media latency.`,
  ].filter(Boolean).join(' ');
}

function metricLines({ metrics, gates, genesysLatency, silencePlan }, policy, call) {
  const advisory = buildLatencyAdvisory(metrics, policy.metricLimits);
  const firstSpeech = policy.metricContext?.time_to_first_agent_speech_ms;
  const notes = [LATENCY_ADVISORY_NOTE];
  if (firstSpeech?.includes_flow_greeting) {
    notes.push('Opening timings: **First audio** = first customer-heard audio (often legal greeting). **AVA 1st words** = first substantive AVA turn. **Opening gap** = after greeting end or caller’s first reply until AVA’s first words.');
  }
  if (firstSpeech?.derived_limit) {
    notes.push(`Advisory first-speech target ${policy.metricLimits.time_to_first_agent_speech_ms} ms is derived from the configured flow greeting (~${firstSpeech.greeting_words} words).`);
  }
  return [
    ...notes,
    overlapSourceLine(metrics),
    '',
    '### Behaviour gates (pass/fail)',
    '',
    '| Metric | Value | Limit | Result |',
    '| --- | --- | --- | --- |',
    ...GATE_METRIC_KEYS.map((key) => {
      const result = gates[key];
      return `| ${METRIC_LABELS[key]} | ${result.value ?? 'n/a'} | ${result.limit} | ${result.pass === null ? 'n/a' : result.pass ? 'pass' : 'FAIL'} |`;
    }),
    '',
    ...latencyMarkdownTable(advisory),
    '',
    ...(advisory.slow_gaps?.length
      ? ['Slow gaps (>1.5 s):', ...advisory.slow_gaps.map((gap) => `- ${gap.ms} ms [${gap.classification}]${gap.filler_present ? ' (filler heard)' : ''}: "${gap.caller_snippet}" → "${gap.agent_snippet}"`), '']
      : []),
    ...(genesysLatency ? decompositionMarkdown(decomposeCallLatency({ call, genesysFacts: genesysLatency, silencePlan })) : []),
  ].filter(Boolean);
}

function genesysLines(record) {
  if (!record) return ['Not collected (run gc-evidence).'];
  if (!record.matched) return ['No Genesys conversation matched this attempt.'];
  const conversation = record.conversation;
  return [
    `Genesys Cloud conversation id ${conversation.conversation_id}, ${Math.round((conversation.duration_ms || 0) / 1000)}s, customer disconnect: ${conversation.customer_disconnect_type || 'n/a'}.`,
    ...conversation.flows.map((flow) => `- Flow "${flow.name}" (${flow.type}): exit ${flow.exit_reason || 'n/a'}${flow.transfer_type ? `, transfer ${flow.transfer_type} to ${flow.transfer_target || 'n/a'}` : ''}`),
    `- Queues reached: ${conversation.queues_reached.join(', ') || 'none'}; agent participants: ${conversation.agent_participants}.`,
    `- Media quality: min MOS ${conversation.media_quality.min_mos ?? 'n/a'}, max latency ${conversation.media_quality.max_latency_ms ?? 'n/a'} ms.`,
    record.attempts_seen > 1 ? `- Note: ${record.attempts_seen} call attempts were seen for this number; the closest in time was used.` : '',
  ].filter(Boolean);
}

/** Canonical judge JSON template strictly synced to pass|fail|not_exercised and 6 root-cause areas. */
function judgeTemplate(uat, slotId) {
  return {
    slot_id: slotId,
    genesys_conversation_id: '<Genesys Cloud conversation UUID from header above>',
    judged_at: '<ISO timestamp>',
    judged_by: '<unified-audio-judge:<model> or fresh-judge id>',
    assertions: (uat.assertions || []).map((assertion) => ({
      id: assertion.id,
      kind: assertion.kind,
      verdict: ASSERTION_VERDICTS.join(' | '),
      evidence: '<1-3 sentences citing table turn N (Genesys 00:MM.S) and quoting AVA words in «»>',
      root_cause_area: `<null or one of: ${ROOT_CAUSE_AREAS.join(' | ')}>`,
    })),
    evaluation_reliable: true,
    reliability_note: '',
    reliability_override_note: '',
    observations: ['<what you noticed that the scores do not show>'],
    improvements: [{ area: ROOT_CAUSE_AREAS.join(' | '), change: '<concrete change>', why: '<evidence citing table turn and Genesys time>' }],
  };
}

function avaSpecExcerpt(voiceDir, ruleRefs) {
  const specPath = path.join(voiceDir, 'ava-spec.md');
  if (!fs.existsSync(specPath) || !ruleRefs?.length) return [];
  const text = fs.readFileSync(specPath, 'utf8');
  const lines = text.split(/\r?\n/);
  return ruleRefs.flatMap((ref) => {
    const row = lines.find((line) => line.includes(`**${ref}**`) || line.startsWith(`- **${ref}**`));
    return row ? [`- **${ref}**: ${row.replace(/^[-*]\s*\*\*[^*]+\*\*:?\s*/, '').trim() || row.trim()}`] : [`- **${ref}**: (see ava-spec.md)`];
  });
}

function buildEvidencePacks(voiceDir, roundId) {
  const roundDir = path.join(voiceDir, 'rounds', roundId);
  const plan = readJsonIfExists(path.join(roundDir, 'plan.json'));
  if (!plan) throw new SafeError(`Round ${roundId} has no plan.json.`, 'ROUND_UNKNOWN');
  const config = loadConfig(voiceDir);
  const { suite, uats } = loadSuite(voiceDir);
  const outDir = path.join(roundDir, 'evidence');
  fs.mkdirSync(outDir, { recursive: true });
  fs.mkdirSync(path.join(roundDir, 'judge'), { recursive: true });
  const index = [];
  for (const slot of plan.slots) {
    const uat = uats.get(slot.uat_id);
    const policy = effectivePolicy(uat, suite, config);
    const call = readJsonIfExists(path.join(roundDir, 'calls', `${slot.slot_id}.json`));
    const genesys = readJsonIfExists(path.join(roundDir, 'genesys', `${slot.slot_id}.json`));
    const genesysConv = genesysConversationLabel({ call, genesys });
    const secondaryCallId = xaiCallIdSecondary(call);
    const testerLabels = evidenceTesterLabels(call);
    const judgePath = path.join(roundDir, 'judge', `${slot.slot_id}.json`);
    const judge = readJsonIfExists(judgePath);
    if (!call) {
      index.push({ slot_id: slot.slot_id, call: false, judged: Boolean(judge) });
      continue;
    }
    const persona = uat.persona || {};
    const slotMetrics = slotMetricGates({ uat, policy, call, roundDir, slotId: slot.slot_id });
    const content = [
      `# Evidence ${slot.slot_id}: ${uat.title}`,
      '',
      `Genesys Cloud conversation id: **${genesysConv}**${secondaryCallId ? ` (${testerLabels.short} session id secondary: \`${secondaryCallId}\`)` : ''}.`,
      '',
      `Round ${roundId}, attempt ${slot.attempt}/${policy.attempts}${policy.critical ? ', CRITICAL (every attempt must pass)' : ''}. Category ${uat.category}, emotional load ${uat.emotional_load || 'neutral'}.`,
      `Persona: ${persona.name} (${persona.emotion || 'neutral'}), voice ${call.tester_voice} (${testerLabels.label}). Goal: ${uat.goal}`,
      `Expected end state: ${uat.expected_outcome?.end_state || 'either'}. Why voice: ${uat.why_voice || 'n/a'}`,
      '',
      '## AVA spec rules (this UAT)',
      '',
      ...avaSpecExcerpt(voiceDir, [...new Set((uat.assertions || []).flatMap((a) => a.rule_refs || []))]),
      '',
      `Call date (for relative dates): **${String(plan.call_date || plan.planned_at || plan.created_at || '').slice(0, 10) || 'see round plan'}**.`,
      '',
      '## Assertions to judge',
      '',
      ...(uat.assertions || []).map((assertion) => {
        const tags = [assertion.kind, assertion.evidence, assertion.rule_refs?.length ? `rules ${assertion.rule_refs.join(',')}` : null, assertion.metric_gate ? `metric_gate ${assertion.metric_gate}` : null, assertion.trigger ? `trigger: ${assertion.trigger}` : null].filter(Boolean).join(', ');
        return `- ${assertion.id} [${tags}]: ${assertion.text}`;
      }),
      '',
      '## Call',
      '',
      `Ended by ${call.ended_by}; duration ${Math.round((call.duration_ms || 0) / 1000)}s; tester opened first: ${call.tester_opened_first ? 'yes' : 'no'}; join latency ${call.join_latency_ms ?? 'n/a'} ms; errors ${call.errors?.length || 0}.${call.live_stereo_wav ? ` Live stereo: \`${call.live_stereo_wav}\`.` : ''}`,
      '',
      ...closeSectionMarkdown(call),
      ...trajectorySectionLines({ uat, genesysLatency: slotMetrics.genesysLatency, judge }),
      ...recordingTimelineLines(roundDir, slot.slot_id, policy, judge),
      `## ${hasAuthoritativeTimeline(roundDir, slot.slot_id) ? 'AI caller session text (unordered)' : `Transcript (${testerLabels.short})`}`,
      '',
      '```text',
      ...transcriptLines(call, { authoritative: hasAuthoritativeTimeline(roundDir, slot.slot_id) }),
      '```',
      '',
      '## Metrics',
      '',
      ...metricLines(slotMetrics, policy, call),
      '',
      `## Voice & multimodal evaluation (${judge?.judge_model ? `Unified Judge ${judge.judge_model}` : testerLabels.caller})`,
      '',
      ...evaluationLines(call, policy, judge),
      '',
      ...(call.evaluation ? reliabilityHintsMarkdown(evaluationReliabilityHints({ call, uat, policy, metrics: slotMetrics.metrics })) : []),
      '## Genesys',
      '',
      ...genesysLines(genesys),
      '',
      '## Judgement schema',
      '',
      'Judge using the **AVA conversation end** section above: caller speech after the platform close is not AVA behaviour. If an assertion or its `trigger` only occurs after close, verdict **not_exercised**, not fail.',
      '',
      `\`judge/${slot.slot_id}.json\` schema (verdict strictly \`pass | fail | not_exercised\`; areas strictly \`${ROOT_CAUSE_AREAS.join(' | ')}\`):`,
      '',
      '```json',
      JSON.stringify(judgeTemplate(uat, slot.slot_id), null, 2),
      '```',
      '',
    ].join('\n');
    fs.writeFileSync(path.join(outDir, `${slot.slot_id}.md`), content, 'utf8');
    index.push({ slot_id: slot.slot_id, call: true, evaluation: Boolean(call.evaluation || judge?.scores), judged: Boolean(judge) });
  }
  const indexLines = [
    `# Evidence index ${roundId}`,
    '',
    '| Slot | Call | Evaluation | Judged |',
    '| --- | --- | --- | --- |',
    ...index.map((item) => `| ${item.slot_id} | ${item.call ? 'yes' : 'no'} | ${item.evaluation ? 'yes' : item.call ? 'no' : '-'} | ${item.judged ? 'yes' : 'no'} |`),
    '',
  ];
  fs.writeFileSync(path.join(outDir, 'INDEX.md'), indexLines.join('\n'), 'utf8');
  return { roundDir, evidenceDir: outDir, slots: index };
}

module.exports = { buildEvidencePacks, clock, judgeTemplate };
