'use strict';

// Unified Post-Call Multimodal Audio + Telemetry Judge:
// - Arch D2 (default, engine: 'realtime-mini-tiered'):
//     Pass 1: Single-pass non-interactive WS to gpt-realtime-2.1-mini (audio/pcmu, output_modalities: ['text'],
//             turn_detection: null, forced submit_unified_evaluation tool).
//     Pass 2: Automatic escalation to gpt-realtime-2.1 (reasoning.effort: 'medium', 256K ctx) ONLY on
//             schema failure, must failure, voice gate failure, evaluation_reliable === false, borderline
//             gated voice score (2.5-3.5 / score 3), high emotional load, or >100K context.
// - Arch D3 (optional, engine: 'audio-rest'):
//     POST /v1/chat/completions with gpt-audio-1.5 (modalities: ['text'], input_audio wav, forced tool).
// - Runs at round-close after Layer-0 enrichment (audio-prep + trajectory-validator), writes judge/<slot>.json,
//   and syncs normalized voice scores back into calls/<slot>.json for scorecard/report compatibility.

const fs = require('node:fs');
const path = require('node:path');
const {
  ASSERTION_VERDICTS,
  ROOT_CAUSE_AREAS,
  unifiedEvaluationTool,
  unifiedJudgeInstructions,
} = require('./briefs');
const { BASE_THRESHOLDS, DIMENSION_KEYS, GATE_METRIC_KEYS, METRIC_LABELS } = require('./policy');
const { OpenAiClient, normalizeRealtimeUsage } = require('./openai-client');
const { loadOpenAiSecrets, resolveJudgeConfig } = require('./openai-config');
const { SafeError, scrubText } = require('./scrub');
const { effectivePolicy, loadConfig, loadSuite, readJsonIfExists, writeJson } = require('./suite');
const { genesysConversationIdForSlot } = require('./genesys-conversation-id');
const { tokenCostUsd } = require('./vendors');
const { hasAudio } = require('./wav-pcm');  // edit 16

const PCMU_CHUNK_BYTES = 16000; // 2 seconds of 8 kHz G.711 mu-law per append frame
const PCM_CHUNK_BYTES = 48000;  // 1 second of 24 kHz PCM16LE per append frame
const MAX_TRANSIENT_RETRIES = 1;
const RETRY_DELAY_MS = 2000;
const LARGE_CONTEXT_THRESHOLD = 100000;
const RETRYABLE_WS_ERROR = /^judge_(timeout|socket_|no_evaluation|arguments_unparseable|error_(rate_limit|server_error|internal|session_expired|overloaded))/i;

const defaultSleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function defaultSocketFactory(url, headers) {
  if (typeof WebSocket !== 'function') throw new SafeError('Node.js 22 or later (built-in WebSocket) is required.', 'NODE_VERSION');
  return new WebSocket(url, { headers });
}

function clampScore(value) {
  const number = Number(value);
  return Number.isFinite(number) ? Math.min(5, Math.max(1, Math.round(number))) : null;
}

/** Canonical voice evaluation structure expected by scoring.js, report.js, and gc-relay.js. */
function normalizeEvaluation(raw) {
  const scores = {};
  for (const key of DIMENSION_KEYS) scores[key] = clampScore(raw?.scores?.[key]);
  return {
    goal_achieved: ['yes', 'partial', 'no'].includes(raw?.goal_achieved) ? raw.goal_achieved : null,
    effort: clampScore(raw?.effort),
    scores,
    issues: (Array.isArray(raw?.issues) ? raw.issues : []).slice(0, 20).map((issue) => ({
      dimension: String(issue?.dimension || 'other').slice(0, 40),
      severity: ['minor', 'major', 'critical'].includes(issue?.severity) ? issue.severity : 'minor',
      moment: String(issue?.moment || '').slice(0, 300),
      note: String(issue?.note || '').slice(0, 400),
      ...(ROOT_CAUSE_AREAS.includes(issue?.root_cause_area) ? { root_cause_area: issue.root_cause_area } : {}),
    })),
    highlights: (Array.isArray(raw?.highlights) ? raw.highlights : []).slice(0, 10).map((item) => String(item).slice(0, 300)),
    below_bar_evidence: (Array.isArray(raw?.below_bar_evidence) ? raw.below_bar_evidence : []).slice(0, 16).map((item) => ({
      dimension: DIMENSION_KEYS.includes(item?.dimension) ? item.dimension : String(item?.dimension || '').slice(0, 40),
      quote: String(item?.quote || '').slice(0, 400),
      when: String(item?.when || '').slice(0, 80),
    })).filter((item) => item.dimension && item.quote),
    summary: String(raw?.summary || '').slice(0, 800),
  };
}

function addUsage(first, second) {
  if (!first && !second) return {};
  const keys = new Set([...Object.keys(first || {}), ...Object.keys(second || {})]);
  const out = {};
  for (const key of keys) {
    const sum = (Number(first?.[key]) || 0) + (Number(second?.[key]) || 0);
    if (sum > 0) out[key] = sum;
  }
  return out;
}

function formatClock(ms) {
  if (!Number.isFinite(ms)) return '--:--';
  const totalTenths = Math.max(0, Math.round(ms / 100));
  const minutes = Math.floor(totalTenths / 600);
  const seconds = ((totalTenths % 600) / 10).toFixed(1).padStart(4, '0');
  return `${String(minutes).padStart(2, '0')}:${seconds}`;
}

/**
 * Validates a unified judge verdict locally against schema rules, UAT assertion IDs,
 * canonical enums (pass|fail|not_exercised, 6 root-cause areas), and all 8 voice scores (1-5).
 */
function validateUnifiedVerdict(verdict, uat = {}) {
  const errors = [];
  if (!verdict || typeof verdict !== 'object' || Array.isArray(verdict)) {
    return { ok: false, errors: ['verdict_not_an_object'] };
  }
  if (!verdict.scores || typeof verdict.scores !== 'object') {
    errors.push('missing_scores_object');
  } else {
    for (const key of DIMENSION_KEYS) {
      const value = Number(verdict.scores[key]);
      if (!Number.isInteger(value) || value < 1 || value > 5) {
        errors.push(`invalid_score:${key}=${verdict.scores[key]}`);
      }
    }
  }
  if (!['yes', 'partial', 'no'].includes(verdict.goal_achieved)) {
    errors.push(`invalid_goal_achieved:${verdict.goal_achieved}`);
  }
  const effort = Number(verdict.effort);
  if (!Number.isInteger(effort) || effort < 1 || effort > 5) {
    errors.push(`invalid_effort:${verdict.effort}`);
  }
  if (typeof verdict.evaluation_reliable !== 'boolean') {
    errors.push(`invalid_evaluation_reliable:${typeof verdict.evaluation_reliable}`);
  }
  if (typeof verdict.summary !== 'string' || !verdict.summary.trim()) {
    errors.push('missing_summary');
  }

  const expectedAssertions = Array.isArray(uat?.assertions) ? uat.assertions : [];
  if (!Array.isArray(verdict.assertions)) {
    errors.push('missing_assertions_array');
  } else {
    const byId = new Map();
    for (const row of verdict.assertions) {
      if (!row || typeof row !== 'object' || !row.id) {
        errors.push('assertion_missing_id');
        continue;
      }
      if (byId.has(row.id)) errors.push(`duplicate_assertion_id:${row.id}`);
      byId.set(row.id, row);
      if (!ASSERTION_VERDICTS.includes(row.verdict)) {
        errors.push(`invalid_assertion_verdict:${row.id}=${row.verdict}`);
      }
      if (typeof row.evidence !== 'string' || !row.evidence.trim()) {
        errors.push(`missing_assertion_evidence:${row.id}`);
      }
      if (row.root_cause_area !== undefined && row.root_cause_area !== null && row.root_cause_area !== '' && !ROOT_CAUSE_AREAS.includes(row.root_cause_area)) {
        errors.push(`invalid_root_cause_area:${row.id}=${row.root_cause_area}`);
      }
    }
    for (const expected of expectedAssertions) {
      if (!byId.has(expected.id)) errors.push(`missing_assertion:${expected.id}`);
    }
  }

  if (Array.isArray(verdict.improvements)) {
    for (const [index, imp] of verdict.improvements.entries()) {
      if (!ROOT_CAUSE_AREAS.includes(imp?.area)) {
        errors.push(`invalid_improvement_area:${index}=${imp?.area}`);
      }
    }
  }

  if (Array.isArray(verdict.below_bar_evidence)) {
    for (const [index, item] of verdict.below_bar_evidence.entries()) {
      if (!DIMENSION_KEYS.includes(item?.dimension)) {
        errors.push(`invalid_below_bar_dimension:${index}=${item?.dimension}`);
      }
      if (typeof item?.quote !== 'string' || !item.quote.trim()) {
        errors.push(`missing_below_bar_quote:${index}`);
      }
    }
  }

  return { ok: errors.length === 0, errors };
}

/**
 * Decides whether Pass 1 (gpt-realtime-2.1-mini) should escalate to Pass 2 (gpt-realtime-2.1,
 * reasoning.effort: 'medium', 256K ctx).
 */
function shouldEscalate(pass1Verdict, context = {}) {
  const reasons = [];
  const uat = context.uat || {};
  const policy = context.policy || {};
  const thresholds = policy.thresholds || BASE_THRESHOLDS;
  const validation = context.validation || validateUnifiedVerdict(pass1Verdict, uat);

  if (!pass1Verdict || !validation.ok) {
    reasons.push('schema_validation_failed');
  }

  if (pass1Verdict && typeof pass1Verdict === 'object') {
    const mustIds = new Set((uat.assertions || []).filter((a) => a.kind === 'must').map((a) => a.id));
    const anyMustFailed = (Array.isArray(pass1Verdict.assertions) ? pass1Verdict.assertions : []).some((row) => {
      const isMust = row?.kind === 'must' || mustIds.has(row?.id);
      return isMust && row?.verdict === 'fail';
    });
    if (anyMustFailed) reasons.push('must_assertion_failed');
    // Testing harness (README, edit 15): a must the first judge could not exercise gets a second look.
    const anyMustUntried = (Array.isArray(pass1Verdict.assertions) ? pass1Verdict.assertions : []).some((row) => (row?.kind === 'must' || mustIds.has(row?.id)) && row?.verdict === 'not_exercised');
    if (anyMustUntried) reasons.push('must_not_exercised');

    let voiceGateFailed = false;
    let borderlineVoice = false;
    for (const dim of DIMENSION_KEYS) {
      const score = Number(pass1Verdict.scores?.[dim]);
      const bar = Number(thresholds[dim] ?? BASE_THRESHOLDS[dim]);
      if (!Number.isFinite(score) || score < bar) {
        voiceGateFailed = true;
      } else if (score >= 2.5 && score <= 3.5) {
        borderlineVoice = true;
      }
    }
    if (voiceGateFailed) reasons.push('voice_gate_failed');
    // Testing harness: a passing score no longer sends a call to the second judge (vendor/voice-uat/README.md, edit 3).

    if (pass1Verdict.evaluation_reliable === false) {
      reasons.push('evaluation_unreliable');
    }
  }

  if (uat.emotional_load === 'high') {
    reasons.push('high_emotional_load');
  }

  const contextChars = Number(context.contextChars) || 0;
  const contextTokens = Number(context.contextTokens) || 0;
  if (contextChars > LARGE_CONTEXT_THRESHOLD || contextTokens > LARGE_CONTEXT_THRESHOLD) {
    reasons.push('large_context');
  }

  return { escalate: reasons.length > 0, reasons };
}

function scopedAvaSpecLines(avaSpecText, ruleRefs) {
  if (!avaSpecText) return ['(ava-spec.md not provided)'];
  const text = String(avaSpecText);
  if (text.length <= 16000) return [text.trim()];
  const lines = text.split(/\r?\n/);
  const matched = [];
  for (const ref of ruleRefs || []) {
    const idx = lines.findIndex((line) => line.includes(`**${ref}**`) || line.startsWith(`- **${ref}**`) || new RegExp(`\\b${ref.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`).test(line));
    if (idx >= 0) matched.push(lines.slice(idx, Math.min(lines.length, idx + 4)).join('\n'));
    else matched.push(`- **${ref}**: (see ava-spec.md)`);
  }
  return matched.length ? matched : [text.slice(0, 16000)];
}

function silenceGapLines(silenceGaps) {
  if (!Array.isArray(silenceGaps) || !silenceGaps.length) return [];
  return [
    '## Compressed Silence Gaps in Audio',
    '',
    ...silenceGaps.map((gap) => {
      if (typeof gap?.label === 'string' && gap.label.trim()) return `- ${gap.label.trim()}`;
      const start = formatClock(gap.startMs ?? gap.start_ms);
      const end = formatClock(gap.endMs ?? gap.end_ms);
      const origSec = ((Number(gap.durationMs ?? gap.originalDurationMs ?? gap.original_ms ?? ((gap.endMs ?? 0) - (gap.startMs ?? 0))) || 0) / 1000).toFixed(1);
      const stubSec = ((Number(gap.stubDurationMs ?? gap.stub_ms ?? 500) || 500) / 1000).toFixed(1);
      return `- [SILENCE GAP: ${start}–${end} (${origSec}s original silence compressed to ${stubSec}s stub)]`;
    }),
    '',
  ];
}

function trajectoryLines(trajectoryResult) {
  if (!trajectoryResult) return ['(No tool trajectory constraints defined for this UAT.)'];
  const lines = [
    `Status: **${trajectoryResult.status || (trajectoryResult.passed ? 'pass' : 'fail')}** (passed: ${Boolean(trajectoryResult.passed)})`,
    trajectoryResult.summary ? `Summary: ${trajectoryResult.summary}` : '',
    `Expected tools: ${Array.isArray(trajectoryResult.expected) && trajectoryResult.expected.length ? JSON.stringify(trajectoryResult.expected) : 'none'}`,
    `Observed tools: ${Array.isArray(trajectoryResult.observed) && trajectoryResult.observed.length ? JSON.stringify(trajectoryResult.observed) : 'none'}`,
  ];
  if (Array.isArray(trajectoryResult.missing) && trajectoryResult.missing.length) {
    lines.push(`Missing required tools: ${JSON.stringify(trajectoryResult.missing)}`);
  }
  if (Array.isArray(trajectoryResult.unexpected) && trajectoryResult.unexpected.length) {
    lines.push(`Unexpected/forbidden tools: ${JSON.stringify(trajectoryResult.unexpected)}`);
  }
  if (Array.isArray(trajectoryResult.argMismatches) && trajectoryResult.argMismatches.length) {
    lines.push(`Argument mismatches: ${JSON.stringify(trajectoryResult.argMismatches)}`);
  }
  return lines.filter(Boolean);
}

function buildAuthoritativeTimelineBlock({ recordingTimeline, genesysLatency, call, policy }) {
  if (recordingTimeline?.sequence?.length) {
    try {
      const { timelineMarkdown } = require('./genesys-authoritative-timeline');
      return [
        '## Authoritative Timeline (Genesys reporting turns — use ONLY these table turn numbers & Genesys times)',
        '',
        ...timelineMarkdown(recordingTimeline, { platformPhrases: policy?.judgePlatformPhrases ?? policy?.platformEndPhrases ?? [] }),  // edit 14
      ];
    } catch {
      // fall through to manual rendering
    }
  }
  const turns = genesysLatency?.reporting_turns || [];
  if (turns.length) {
    return [
      '## Authoritative Timeline (Genesys reporting turns)',
      '',
      '| Turn | Who | Genesys | Text |',
      '| --- | --- | --- | --- |',
      ...turns.flatMap((turn, idx) => {
        const rows = [];
        if (turn.user_input) rows.push(`| ${idx * 2 + 1} | caller | ${formatClock(turn.input_started_ms)} | ${String(turn.user_input).replace(/\|/g, '/')} |`);
        if (turn.bot_prompts) rows.push(`| ${idx * 2 + 2} | ava | ${formatClock(turn.turn_complete_ms ?? turn.ava_processing_start_ms)} | ${String(turn.bot_prompts).replace(/\|/g, '/')} |`);
        return rows;
      }),
    ];
  }
  return [
    '## Call Transcript (fallback — Genesys reporting turns unavailable)',
    '',
    ...(call?.transcript || []).map((t, idx) => `[turn ${idx + 1} ${formatClock(t.start)}] ${t.speaker === 'agent' ? 'AGENT' : 'CALLER'}: ${t.text}`),
  ];
}

function buildBehaviourGatesBlock({ uat, policy, call, roundDir, slotId }) {
  if (!call) return [];
  try {
    const { slotMetricGates } = require('./scoring');
    const { gates } = slotMetricGates({ uat, policy, call, roundDir, slotId });
    return [
      '## Deterministic Behaviour Gates (pass/fail)',
      '',
      '| Metric | Value | Limit | Result |',
      '| --- | --- | --- | --- |',
      ...GATE_METRIC_KEYS.map((key) => {
        const row = gates?.[key] || {};
        return `| ${METRIC_LABELS[key] || key} | ${row.value ?? 'n/a'} | ${row.limit ?? 'n/a'} | ${row.pass === null || row.pass === undefined ? 'not_exercised' : row.pass ? 'pass' : 'FAIL'} |`;
      }),
      '',
    ];
  } catch {
    return [];
  }
}

function buildJudgeUserPrompt({
  slotId,
  uat,
  policy,
  call,
  genesysConvId,
  genesysLatency,
  recordingTimeline,
  audioPrep,
  trajectoryResult,
  avaSpecText,
  roundDir,
}) {
  const ruleRefs = [...new Set((uat.assertions || []).flatMap((a) => a.rule_refs || []))];
  const lines = [
    `# Call Evidence for ${slotId}: ${uat.title || uat.id}`,
    '',
    `Genesys Cloud conversation id: ${genesysConvId || 'pending'}`,
    `Audio source: ${audioPrep.audioSource || 'unknown'} (${formatClock(audioPrep.originalDurationMs)} original -> ${formatClock(audioPrep.trimmedDurationMs)} after silence trimming${Number.isFinite(audioPrep.clippedAtMs) ? `, clipped at ${formatClock(audioPrep.clippedAtMs)}` : ''})`,
    `Call ended by: ${call?.ended_by || 'unknown'}; duration ${Math.round((call?.duration_ms || 0) / 1000)}s.`,
    '',
    ...silenceGapLines(audioPrep.silenceGaps),
    ...buildAuthoritativeTimelineBlock({ recordingTimeline, genesysLatency, call, policy }),
    '',
    ...buildBehaviourGatesBlock({ uat, policy, call, roundDir, slotId }),
    '## Layer-0 Deterministic Tool Trajectory Validation',
    '',
    ...trajectoryLines(trajectoryResult),
    '',
    '## UAT Assertions to Judge (return EVERY id with verdict pass|fail|not_exercised)',
    '',
    ...(uat.assertions || []).map((a) => {
      const meta = [a.kind, a.evidence, a.rule_refs?.length ? `rules:${a.rule_refs.join(',')}` : null, a.metric_gate ? `metric_gate:${a.metric_gate}` : null, a.trigger ? `trigger:${a.trigger}` : null].filter(Boolean).join(', ');
      return `- **${a.id}** [${meta}]: ${a.text}`;
    }),
    '',
    '## Relevant AVA Spec Rules (voice-uat/ava-spec.md)',
    '',
    ...scopedAvaSpecLines(avaSpecText, ruleRefs),
    '',
    'Now call `submit_unified_evaluation` exactly once. Cite "table turn N (Genesys 00:MM.S)" in all evidence and quotes.',
  ];
  return lines.join('\n');
}

function computeClipAtMs({ genesysLatency, recordingTimeline }) {
  const recStart = Date.parse(genesysLatency?.recording?.start_time);
  const convStart = Date.parse(genesysLatency?.conversation_start);
  const recOffset = Number.isFinite(recStart) && Number.isFinite(convStart) ? recStart - convStart : 0;

  // Prefer authoritative timeline's last AVA audio end on recording clock
  const seq = recordingTimeline?.sequence || [];
  let lastAvaRecEnd = null;
  for (const row of seq) {
    if (row?.who === 'ava' && Number.isFinite(row.audio_end_ms)) {
      lastAvaRecEnd = lastAvaRecEnd === null ? row.audio_end_ms : Math.max(lastAvaRecEnd, row.audio_end_ms);
    }
  }
  if (lastAvaRecEnd !== null) return lastAvaRecEnd + 300;

  // Fallback to reporting_turns last turn_complete_ms adjusted by recording offset
  const turns = genesysLatency?.reporting_turns || [];
  let lastTurnComplete = null;
  for (const turn of turns) {
    const end = Number(turn?.turn_complete_ms ?? turn?.ava_processing_start_ms);
    if (Number.isFinite(end)) lastTurnComplete = lastTurnComplete === null ? end : Math.max(lastTurnComplete, end);
  }
  if (lastTurnComplete !== null) return Math.max(0, lastTurnComplete - recOffset) + 300;
  return undefined;
}

/**
 * Single non-interactive pass over OpenAI Realtime WebSocket:
 * streams prepared audio/pcmu (or audio/pcm), commits buffer, sends companion telemetry text,
 * and forces a single submit_unified_evaluation tool call with output_modalities: ['text'].
 */
function runRealtimePassOnce({
  apiKey,
  realtimeBase,
  model,
  instructions,
  userPrompt,
  tool,
  audioBuffer,
  audioFormat,
  sampleRate,
  reasoningEffort = null,
  createSocket = defaultSocketFactory,
  timeoutMs = 120000,
}) {
  return new Promise((resolve) => {
    const outcome = { verdict: null, usage: null, error: null, httpStatus: 0 };
    let socket;
    let settled = false;
    const finish = (error = null, httpStatus = 0) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (error && !outcome.error) outcome.error = error;
      if (httpStatus && !outcome.httpStatus) outcome.httpStatus = httpStatus;
      try {
        socket?.close();
      } catch {
        // already closed
      }
      resolve(outcome);
    };
    const timer = setTimeout(() => finish('judge_timeout', 504), timeoutMs);
    try {
      socket = createSocket(`${realtimeBase}?model=${encodeURIComponent(model)}`, { Authorization: `Bearer ${apiKey}` });
    } catch (error) {
      finish(`judge_socket_${error?.code || error?.name || 'error'}`, 0);
      return;
    }

    const send = (payload) => socket.send(JSON.stringify(payload));
    const inputFormat = audioFormat === 'pcmu' || audioFormat === 'audio/pcmu'
      ? { type: 'audio/pcmu' }
      : { type: 'audio/pcm', rate: Number(sampleRate) || 24000 };
    const chunkBytes = inputFormat.type === 'audio/pcmu' ? PCMU_CHUNK_BYTES : PCM_CHUNK_BYTES;

    socket.addEventListener('open', () => {
      try {
        const sessionPayload = {
          type: 'realtime',
          instructions,
          output_modalities: ['text'],
          audio: {
            input: {
              format: inputFormat,
              turn_detection: null,
            },
          },
          tools: [tool],
          tool_choice: 'auto',
        };
        if (reasoningEffort) sessionPayload.reasoning = { effort: reasoningEffort };

        send({ type: 'session.update', session: sessionPayload });
        for (let offset = 0; offset < audioBuffer.length; offset += chunkBytes) {
          send({
            type: 'input_audio_buffer.append',
            audio: audioBuffer.subarray(offset, offset + chunkBytes).toString('base64'),
          });
        }
        send({ type: 'input_audio_buffer.commit' });
        send({
          type: 'conversation.item.create',
          item: {
            type: 'message',
            role: 'user',
            content: [{ type: 'input_text', text: userPrompt }],
          },
        });
        send({
          type: 'response.create',
          response: {
            output_modalities: ['text'],
            tool_choice: { type: 'function', name: tool.name || 'submit_unified_evaluation' },
          },
        });
      } catch (error) {
        finish(`judge_socket_send_${error?.name || 'error'}`, 0);
      }
    });

    socket.addEventListener('message', (message) => {
      let event;
      try {
        event = JSON.parse(String(message?.data ?? ''));
      } catch {
        return;
      }
      if (event.type === 'response.function_call_arguments.done' && event.name === (tool.name || 'submit_unified_evaluation')) {
        try {
          outcome.verdict = JSON.parse(event.arguments || '{}');
        } catch {
          outcome.error = 'judge_arguments_unparseable';
        }
      } else if (event.type === 'response.done') {
        outcome.usage = normalizeRealtimeUsage(event.response?.usage);
        if (!outcome.verdict && Array.isArray(event.response?.output)) {
          const fnItem = event.response.output.find((item) => item.type === 'function_call' && item.name === (tool.name || 'submit_unified_evaluation'));
          if (fnItem?.arguments) {
            try {
              outcome.verdict = JSON.parse(fnItem.arguments);
            } catch {
              outcome.error = 'judge_arguments_unparseable';
            }
          }
        }
        finish(outcome.verdict ? null : outcome.error || 'judge_no_evaluation');
      } else if (event.type === 'error') {
        const errCode = scrubText(String(event.error?.code || event.error?.type || 'unknown')).slice(0, 60);
        const status = Number(event.error?.status) || 0;
        finish(`judge_error_${errCode}`, status);
      }
    });

    socket.addEventListener('error', () => {
      outcome.error ||= 'judge_socket_error';
    });

    socket.addEventListener('close', () => {
      finish(outcome.verdict ? null : outcome.error || 'judge_socket_closed');
    });
  });
}

async function runRealtimePassWithRetry(params, sleep = defaultSleep) {
  let attempt = 0;
  let totalUsage = null;
  let last = null;
  while (attempt <= MAX_TRANSIENT_RETRIES) {
    attempt += 1;
    last = await runRealtimePassOnce(params);
    totalUsage = addUsage(totalUsage, last.usage);
    if (last.verdict) return { ...last, usage: totalUsage, attempts: attempt };
    const isClient4xx = last.httpStatus >= 400 && last.httpStatus < 500 && last.httpStatus !== 429;
    const retryable = !isClient4xx && RETRYABLE_WS_ERROR.test(String(last.error || ''));
    if (!retryable || attempt > MAX_TRANSIENT_RETRIES) {
      return { ...last, usage: totalUsage, attempts: attempt };
    }
    await sleep(RETRY_DELAY_MS);
  }
  return { ...last, usage: totalUsage, attempts: attempt };
}

async function runRestPassWithRetry({ openaiClient, model, audioBuffer, systemPrompt, userPrompt, tool }, sleep = defaultSleep) {
  let attempt = 0;
  let totalUsage = null;
  const audioBase64 = audioBuffer.toString('base64');
  while (attempt <= MAX_TRANSIENT_RETRIES) {
    attempt += 1;
    try {
      const completion = await openaiClient.createAudioChatCompletion({
        model,
        audioBase64,
        audioFormat: 'wav',
        systemPrompt,
        userPrompt,
        tools: [tool],
        toolChoice: { type: 'function', name: tool.name || 'submit_unified_evaluation' },
      });
      totalUsage = addUsage(totalUsage, completion.usage);
      const rawArgs = completion.toolCall?.function?.arguments;
      if (rawArgs) {
        try {
          return { verdict: JSON.parse(rawArgs), usage: totalUsage, error: null, attempts: attempt };
        } catch {
          return { verdict: null, usage: totalUsage, error: 'judge_arguments_unparseable', attempts: attempt };
        }
      }
      return { verdict: null, usage: totalUsage, error: 'judge_no_evaluation', attempts: attempt };
    } catch (error) {
      const status = Number(error?.status) || 0;
      const isClient4xx = status >= 400 && status < 500 && status !== 429;
      if (isClient4xx || attempt > MAX_TRANSIENT_RETRIES) {
        return {
          verdict: null,
          usage: totalUsage,
          error: `judge_rest_error_${error?.code || status || error?.name || 'unknown'}`,
          attempts: attempt,
        };
      }
      await sleep(RETRY_DELAY_MS);
    }
  }
  return { verdict: null, usage: totalUsage, error: 'judge_rest_exhausted', attempts: attempt };
}

function normalizeFinalVerdict({
  rawVerdict,
  uat,
  policy,
  slotId,
  genesysConvId,
  engine,
  finalModel,
  escalated,
  escalationReasons,
  passRecords,
  totalUsage,
  totalCostUsd,
  audioPrep,
  trajectoryResult,
}) {
  const evalNorm = normalizeEvaluation(rawVerdict);
  const uatAssertionMap = new Map((uat.assertions || []).map((a) => [a.id, a]));
  const rawAssertionMap = new Map((Array.isArray(rawVerdict?.assertions) ? rawVerdict.assertions : []).map((a) => [a.id, a]));
  const normalizedAssertions = (uat.assertions || []).map((spec) => {
    const found = rawAssertionMap.get(spec.id);
    const verdict = ASSERTION_VERDICTS.includes(found?.verdict) ? found.verdict : 'not_exercised';
    const area = ROOT_CAUSE_AREAS.includes(found?.root_cause_area) ? found.root_cause_area : null;
    return {
      id: spec.id,
      kind: spec.kind,
      verdict,
      evidence: String(found?.evidence || (verdict === 'not_exercised' ? 'Not exercised during this call.' : '')).slice(0, 1000),
      root_cause_area: verdict === 'fail' ? area : null,
    };
  });
  // Keep any extra assertions if uat.assertions was empty
  if (!normalizedAssertions.length && Array.isArray(rawVerdict?.assertions)) {
    for (const row of rawVerdict.assertions) {
      if (!row?.id || uatAssertionMap.has(row.id)) continue;
      const verdict = ASSERTION_VERDICTS.includes(row.verdict) ? row.verdict : 'not_exercised';
      normalizedAssertions.push({
        id: String(row.id),
        kind: ['must', 'should'].includes(row.kind) ? row.kind : 'must',
        verdict,
        evidence: String(row.evidence || '').slice(0, 1000),
        root_cause_area: verdict === 'fail' && ROOT_CAUSE_AREAS.includes(row.root_cause_area) ? row.root_cause_area : null,
      });
    }
  }

  const thresholds = policy?.thresholds || BASE_THRESHOLDS;
  const voiceDimensions = {};
  for (const dim of DIMENSION_KEYS) {
    const score = evalNorm.scores[dim];
    const bar = Number(thresholds[dim] ?? BASE_THRESHOLDS[dim]);
    const detail = rawVerdict?.voice_dimensions?.[dim];
    voiceDimensions[dim] = {
      score,
      threshold: bar,
      pass: score !== null && score >= bar,
      evidence: detail?.evidence ? String(detail.evidence).slice(0, 400) : '',
      timestamps: Array.isArray(detail?.timestamps) ? detail.timestamps.slice(0, 6).map((t) => String(t).slice(0, 80)) : [],
    };
  }

  const reliabilityNotes = String(rawVerdict?.reliability_notes ?? rawVerdict?.reliability_note ?? '').slice(0, 600);
  const improvements = (Array.isArray(rawVerdict?.improvements) ? rawVerdict.improvements : [])
    .filter((item) => ROOT_CAUSE_AREAS.includes(item?.area) && item?.change)
    .slice(0, 12)
    .map((item) => ({
      area: item.area,
      change: String(item.change).slice(0, 400),
      why: String(item.why || '').slice(0, 400),
    }));
  const observations = (Array.isArray(rawVerdict?.observations) ? rawVerdict.observations : [])
    .slice(0, 12)
    .map((item) => String(item).slice(0, 400));

  return {
    evalNorm,
    judgeRecord: {
      slot_id: slotId,
      genesys_conversation_id: genesysConvId || null,
      judged_at: new Date().toISOString(),
      judged_by: `unified-audio-judge:${finalModel}`,
      judge_engine: engine,
      judge_model: finalModel,
      judge_escalated: escalated,
      escalation_reasons: escalationReasons,
      judge_usage: totalUsage,
      judge_passes: passRecords,
      judge_cost_usd: totalCostUsd,
      audio_prep: {
        audio_source: audioPrep.audioSource || null,
        format: audioPrep.format || null,
        sample_rate: audioPrep.sampleRate || null,
        original_duration_ms: audioPrep.originalDurationMs ?? null,
        trimmed_duration_ms: audioPrep.trimmedDurationMs ?? null,
        clipped_at_ms: audioPrep.clippedAtMs ?? null,
        silence_gaps: Array.isArray(audioPrep.silenceGaps) ? audioPrep.silenceGaps : [],
      },
      trajectory_passed: trajectoryResult?.passed ?? null,
      trajectory_result: trajectoryResult || null,
      goal_achieved: evalNorm.goal_achieved,
      effort: evalNorm.effort,
      scores: evalNorm.scores,
      voice_dimensions: voiceDimensions,
      below_bar_evidence: evalNorm.below_bar_evidence,
      issues: evalNorm.issues,
      highlights: evalNorm.highlights,
      summary: evalNorm.summary,
      assertions: normalizedAssertions,
      evaluation_reliable: typeof rawVerdict?.evaluation_reliable === 'boolean' ? rawVerdict.evaluation_reliable : true,
      reliability_note: reliabilityNotes,
      reliability_notes: reliabilityNotes,
      reliability_override_note: '',
      observations,
      improvements,
    },
  };
}

/**
 * Evaluates a single call slot with the unified multimodal audio + telemetry judge.
 * Uses shared contracts: prepareJudgeAudio (./audio-prep) and validateTrajectory (./trajectory-validator).
 */
async function judgeSlot(options = {}) {
  const {
    voiceDir = null,
    roundId = null,
    slotId,
    slot = null,
    rejudge = false,
    writeFiles = true,
    createSocket = defaultSocketFactory,
    sleep = defaultSleep,
  } = options;

  if (!slotId) throw new SafeError('judgeSlot requires slotId.', 'ARG_MISSING');
  const roundDir = options.roundDir || (voiceDir && roundId ? path.join(voiceDir, 'rounds', roundId) : null);
  const config = options.config || (voiceDir ? loadConfig(voiceDir) : {});
  const judgeCfg = resolveJudgeConfig(config);
  const engine = options.engine || judgeCfg.engine;
  const primaryModel = options.primaryModel || judgeCfg.primary_model;
  const escalationModel = options.escalationModel || judgeCfg.escalation_model;
  const restModel = options.restModel || judgeCfg.rest_model;
  const trimSilence = options.trimSilence !== undefined ? Boolean(options.trimSilence) : judgeCfg.trim_silence;

  let suite = options.suite || null;
  let uat = options.uat || null;
  if ((!suite || !uat) && voiceDir) {
    const loaded = loadSuite(voiceDir);
    suite ||= loaded.suite;
    const uatId = slot?.uat_id || slotId.replace(/-A\d+$/, '');
    uat ||= loaded.uats.get(uatId);
  }
  if (!uat) throw new SafeError(`UAT definition could not be resolved for slot ${slotId}.`, 'UAT_UNKNOWN');
  const policy = options.policy || effectivePolicy(uat, suite || {}, config);

  const callPath = roundDir ? path.join(roundDir, 'calls', `${slotId}.json`) : null;
  const judgePath = roundDir ? path.join(roundDir, 'judge', `${slotId}.json`) : null;
  const call = options.call ?? (callPath ? readJsonIfExists(callPath) : null);
  if (!call && !options.audioPrep) {
    return { ok: false, skipped: true, slot_id: slotId, error: 'no_call_record', cost_usd: 0 };
  }
  if (!rejudge && writeFiles && judgePath && fs.existsSync(judgePath)) {
    const existing = readJsonIfExists(judgePath);
    if (existing?.judge_model) {
      return {
        ok: true,
        skipped: true,
        slot_id: slotId,
        engine: existing.judge_engine || engine,
        model: existing.judge_model,
        escalated: Boolean(existing.judge_escalated),
        escalation_reasons: existing.escalation_reasons || [],
        usage: existing.judge_usage || {},
        cost_usd: Number(existing.judge_cost_usd) || 0,
        verdict: existing,
        trajectory: existing.trajectory_result || null,
        audio_prep: existing.audio_prep || null,
        error: null,
      };
    }
  }

  const genesys = options.genesys ?? (roundDir ? readJsonIfExists(path.join(roundDir, 'genesys', `${slotId}.json`)) : null);
  const genesysLatency = options.genesysLatency ?? (roundDir ? readJsonIfExists(path.join(roundDir, 'genesys', `${slotId}.latency.json`)) : null);
  const recordingTimeline = options.recordingTimeline ?? (roundDir ? readJsonIfExists(path.join(roundDir, 'genesys', `${slotId}.recording-timeline.json`)) : null);
  const genesysConvId = genesysConversationIdForSlot({ call, genesys, latency: genesysLatency });
  const avaSpecText = options.avaSpecText ?? (voiceDir && fs.existsSync(path.join(voiceDir, 'ava-spec.md'))
    ? fs.readFileSync(path.join(voiceDir, 'ava-spec.md'), 'utf8')
    : '');

  // Layer 0a: Deterministic tool trajectory validation (resolves uat.expected_tools / tool_assertions / x_eval directly)
  let trajectoryResult = options.trajectoryResult || null;
  if (!trajectoryResult) {
    const { validateTrajectory } = require('./trajectory-validator');
    trajectoryResult = validateTrajectory({
      uat,
      reportingTurns: genesysLatency?.reporting_turns || [],
    });
  }

  // Layer 0b: Audio preparation (stereo/legs/live-stereo -> clipped + silence-trimmed audio)
  let audioPrep = options.audioPrep || null;
  if (!audioPrep) {
    const { prepareJudgeAudio } = require('./audio-prep');
    const audioDir = roundDir ? path.join(roundDir, 'audio', 'genesys') : null;
    // Testing harness (README, edit 16): a recording kept with no audio in it is no candidate.
    const candidate = (p) => (p && fs.existsSync(p) && hasAudio(fs.readFileSync(p)) ? p : null);
    const stereoWavPath = candidate(audioDir && path.join(audioDir, `${slotId}.stereo.wav`)) || candidate(audioDir && path.join(audioDir, `${slotId}.wav`));
    const leg0WavPath = candidate(audioDir && path.join(audioDir, `${slotId}.leg0.wav`));
    const leg1WavPath = candidate(audioDir && path.join(audioDir, `${slotId}.leg1.wav`));
    const liveStereoWavPath = candidate(roundDir && call?.live_stereo_wav && path.resolve(roundDir, call.live_stereo_wav))
      || candidate(roundDir && path.join(roundDir, 'recordings', `${slotId}.live-stereo.wav`));

    if (!stereoWavPath && !leg0WavPath && !leg1WavPath && !liveStereoWavPath) {
      return { ok: false, skipped: false, slot_id: slotId, engine, model: null, escalated: false, escalation_reasons: [], usage: {}, cost_usd: 0, verdict: null, trajectory: trajectoryResult, audio_prep: null, error: 'judge_no_audio_available' };
    }

    const clipAtMs = computeClipAtMs({ genesysLatency, recordingTimeline });
    audioPrep = prepareJudgeAudio({
      stereoWavPath,
      leg0WavPath,
      leg1WavPath,
      liveStereoWavPath,
      reportingTurns: genesysLatency?.reporting_turns || [],
      channelRoles: genesysLatency?.recording_download?.channel_roles || null,
      clipAtMs,
      maxSilenceMs: trimSilence ? judgeCfg.max_silence_ms : Number.MAX_SAFE_INTEGER,
      stubSilenceMs: judgeCfg.stub_silence_ms,
      format: engine === 'audio-rest' ? 'wav' : 'pcmu',
    });
  }

  if (!audioPrep?.audioBuffer?.length) {
    return { ok: false, skipped: false, slot_id: slotId, engine, model: null, escalated: false, escalation_reasons: [], usage: {}, cost_usd: 0, verdict: null, trajectory: trajectoryResult, audio_prep: null, error: 'judge_audio_prep_empty' };
  }

  // Build OpenAI client / credentials
  let openaiClient = options.openaiClient || null;
  let apiKey = options.apiKey || openaiClient?.apiKey || null;
  let baseUrl = options.baseUrl || openaiClient?.baseUrl || undefined;
  if (!apiKey) {
    const secrets = loadOpenAiSecrets();
    apiKey = secrets.apiKey;
    baseUrl ||= secrets.baseUrl;
  }
  if (!openaiClient) {
    openaiClient = new OpenAiClient({ apiKey, baseUrl, createSocket, sleep });
  }

  const plan = roundDir ? readJsonIfExists(path.join(roundDir, 'plan.json')) : null;
  const roundDate = String(plan?.call_date || call?.started_at || plan?.created_at || '').slice(0, 10) || null;
  const tool = unifiedEvaluationTool(policy);
  const systemPrompt = unifiedJudgeInstructions({ uat, suite: suite || {}, config, policy, roundDate });
  const userPrompt = buildJudgeUserPrompt({
    slotId,
    uat,
    policy,
    call,
    genesysConvId,
    genesysLatency,
    recordingTimeline,
    audioPrep,
    trajectoryResult,
    avaSpecText,
    roundDir,
  });
  const contextChars = systemPrompt.length + userPrompt.length;

  const passRecords = [];
  let totalUsage = {};
  let totalCostUsd = 0;
  let finalVerdictRaw = null;
  let finalModel = engine === 'audio-rest' ? restModel : primaryModel;
  let escalated = false;
  let escalationReasons = [];
  let finalError = null;

  if (engine === 'audio-rest') {
    const restOutcome = await runRestPassWithRetry({
      openaiClient,
      model: restModel,
      audioBuffer: audioPrep.audioBuffer,
      systemPrompt,
      userPrompt,
      tool,
    }, sleep);
    const passCost = tokenCostUsd(restModel, restOutcome.usage);
    passRecords.push({ pass: 1, engine: 'audio-rest', model: restModel, attempts: restOutcome.attempts, ok: Boolean(restOutcome.verdict), usage: restOutcome.usage || {}, cost_usd: passCost, error: restOutcome.error || null });
    totalUsage = addUsage(totalUsage, restOutcome.usage);
    totalCostUsd += passCost;
    finalVerdictRaw = restOutcome.verdict;
    finalError = restOutcome.error;
  } else {
    // Arch D2: Pass 1 on gpt-realtime-2.1-mini, conditional Pass 2 escalation to gpt-realtime-2.1 (reasoning: medium)
    let skipPass1ForContext = contextChars > LARGE_CONTEXT_THRESHOLD * 3;
    let pass1Outcome = null;
    if (!skipPass1ForContext) {
      pass1Outcome = await runRealtimePassWithRetry({
        apiKey,
        realtimeBase: openaiClient.realtimeBase(),
        model: primaryModel,
        instructions: systemPrompt,
        userPrompt,
        tool,
        audioBuffer: audioPrep.audioBuffer,
        audioFormat: audioPrep.format || 'pcmu',
        sampleRate: audioPrep.sampleRate || 8000,
        createSocket,
        sleep,
      }, sleep);
      const pass1Cost = tokenCostUsd(primaryModel, pass1Outcome.usage);
      passRecords.push({ pass: 1, engine: 'realtime-ws', model: primaryModel, attempts: pass1Outcome.attempts, ok: Boolean(pass1Outcome.verdict), usage: pass1Outcome.usage || {}, cost_usd: pass1Cost, error: pass1Outcome.error || null });
      totalUsage = addUsage(totalUsage, pass1Outcome.usage);
      totalCostUsd += pass1Cost;
      finalVerdictRaw = pass1Outcome.verdict;
      finalError = pass1Outcome.error;
    }

    const validation = validateUnifiedVerdict(finalVerdictRaw, uat);
    const decision = skipPass1ForContext
      ? { escalate: true, reasons: ['large_context'] }
      : shouldEscalate(finalVerdictRaw, { uat, policy, validation, contextChars, trajectoryResult });

    if (decision.escalate) {
      escalated = true;
      escalationReasons = decision.reasons;
      const escalationEffort = judgeCfg.escalation_reasoning_effort || 'medium';
      const pass2Outcome = await runRealtimePassWithRetry({
        apiKey,
        realtimeBase: openaiClient.realtimeBase(),
        model: escalationModel,
        instructions: systemPrompt,
        userPrompt,
        tool,
        audioBuffer: audioPrep.audioBuffer,
        audioFormat: audioPrep.format || 'pcmu',
        sampleRate: audioPrep.sampleRate || 8000,
        reasoningEffort: escalationEffort,
        createSocket,
        sleep,
      }, sleep);
      const pass2Cost = tokenCostUsd(escalationModel, pass2Outcome.usage);
      passRecords.push({ pass: 2, engine: 'realtime-ws', model: escalationModel, reasoning_effort: escalationEffort, attempts: pass2Outcome.attempts, ok: Boolean(pass2Outcome.verdict), usage: pass2Outcome.usage || {}, cost_usd: pass2Cost, error: pass2Outcome.error || null });
      totalUsage = addUsage(totalUsage, pass2Outcome.usage);
      totalCostUsd += pass2Cost;
      if (pass2Outcome.verdict) {
        finalVerdictRaw = pass2Outcome.verdict;
        finalModel = escalationModel;
        finalError = null;
      } else if (!finalVerdictRaw) {
        finalError = pass2Outcome.error || finalError || 'judge_escalation_failed';
      }
    }
  }

  totalCostUsd = Number(totalCostUsd.toFixed(6));
  if (!finalVerdictRaw) {
    return {
      ok: false,
      skipped: false,
      slot_id: slotId,
      engine,
      model: finalModel,
      escalated,
      escalation_reasons: escalationReasons,
      usage: { passes: passRecords, total: totalUsage },
      cost_usd: totalCostUsd,
      verdict: null,
      trajectory: trajectoryResult,
      audio_prep: {
        audioSource: audioPrep.audioSource,
        originalDurationMs: audioPrep.originalDurationMs,
        trimmedDurationMs: audioPrep.trimmedDurationMs,
        clippedAtMs: audioPrep.clippedAtMs,
        silenceGapsCount: Array.isArray(audioPrep.silenceGaps) ? audioPrep.silenceGaps.length : 0,
      },
      error: finalError || 'judge_no_evaluation',
    };
  }

  const { evalNorm, judgeRecord } = normalizeFinalVerdict({
    rawVerdict: finalVerdictRaw,
    uat,
    policy,
    slotId,
    genesysConvId,
    engine,
    finalModel,
    escalated,
    escalationReasons,
    passRecords,
    totalUsage,
    totalCostUsd,
    audioPrep,
    trajectoryResult,
  });

  if (writeFiles && roundDir) {
    writeJson(path.join(roundDir, 'judge', `${slotId}.json`), judgeRecord);
    if (call && callPath && fs.existsSync(callPath)) {
      const updatedCall = {
        ...call,
        evaluation: evalNorm,
        evaluation_source: 'unified_audio_judge',
        judging_deferred: false,
        tester: {
          ...(call.tester || {}),
          judge_model: finalModel,
          listener_model: finalModel,
        },
        judge: {
          engine,
          model: finalModel,
          escalated,
          escalation_reasons: escalationReasons,
          cost_usd: totalCostUsd,
          trajectory_passed: trajectoryResult?.passed ?? null,
        },
        usage: {
          ...(call.usage || {}),
          judge: {
            model: finalModel,
            passes: passRecords.map((p) => ({ model: p.model, ...(p.usage || {}) })),
            ...totalUsage,
          },
        },
      };
      writeJson(callPath, updatedCall);
    }
  }

  return {
    ok: true,
    skipped: false,
    slot_id: slotId,
    engine,
    model: finalModel,
    escalated,
    escalation_reasons: escalationReasons,
    usage: { passes: passRecords, total: totalUsage },
    cost_usd: totalCostUsd,
    verdict: judgeRecord,
    trajectory: trajectoryResult,
    audio_prep: {
      audioSource: audioPrep.audioSource,
      originalDurationMs: audioPrep.originalDurationMs,
      trimmedDurationMs: audioPrep.trimmedDurationMs,
      clippedAtMs: audioPrep.clippedAtMs,
      silenceGapsCount: Array.isArray(audioPrep.silenceGaps) ? audioPrep.silenceGaps.length : 0,
    },
    error: null,
  };
}

/**
 * Judges all called slots in a round concurrently (default concurrency = 4),
 * writing judge/<slot>.json, syncing voice scores to calls/<slot>.json, and
 * aggregating exact token usage and dynamic USD cost.
 */
async function judgeRound(options = {}) {
  const {
    voiceDir,
    roundId,
    only = [],
    rejudge = false,
    createSocket = defaultSocketFactory,
    sleep = defaultSleep,
    log = () => {},
  } = options;

  const roundDir = options.roundDir || (voiceDir && roundId ? path.join(voiceDir, 'rounds', roundId) : null);
  if (!roundDir) throw new SafeError('judgeRound requires voiceDir + roundId (or roundDir).', 'ARG_MISSING');
  const plan = readJsonIfExists(path.join(roundDir, 'plan.json'));
  if (!plan?.slots?.length) throw new SafeError(`Round ${roundId || path.basename(roundDir)} has no plan.json slots.`, 'NO_PLAN');

  const config = options.config || (voiceDir ? loadConfig(voiceDir) : {});
  const judgeCfg = resolveJudgeConfig(config);
  const engine = options.engine || judgeCfg.engine;
  const concurrency = Math.max(1, Math.min(16, Math.round(Number(options.concurrency ?? judgeCfg.concurrency) || 4)));
  const { suite, uats } = options.suite && options.uats ? { suite: options.suite, uats: options.uats } : loadSuite(voiceDir);
  const avaSpecText = voiceDir && fs.existsSync(path.join(voiceDir, 'ava-spec.md'))
    ? fs.readFileSync(path.join(voiceDir, 'ava-spec.md'), 'utf8')
    : '';

  let openaiClient = options.openaiClient || null;
  let apiKey = options.apiKey || openaiClient?.apiKey || null;
  let baseUrl = options.baseUrl || openaiClient?.baseUrl || undefined;
  if (!apiKey) {
    const secrets = loadOpenAiSecrets();
    apiKey = secrets.apiKey;
    baseUrl ||= secrets.baseUrl;
  }
  if (!openaiClient) {
    openaiClient = new OpenAiClient({ apiKey, baseUrl, createSocket, sleep });
  }

  const wanted = Array.isArray(only) && only.length ? new Set(only) : null;
  const targetSlots = plan.slots.filter((slot) => !wanted || wanted.has(slot.slot_id) || wanted.has(slot.uat_id));
  fs.mkdirSync(path.join(roundDir, 'judge'), { recursive: true });

  const results = new Array(targetSlots.length);
  let cursor = 0;

  const worker = async () => {
    while (cursor < targetSlots.length) {
      const idx = cursor;
      cursor += 1;
      const slot = targetSlots[idx];
      const uat = uats.get(slot.uat_id);
      if (!uat) {
        results[idx] = { ok: false, skipped: false, slot_id: slot.slot_id, error: `uat_unknown:${slot.uat_id}`, cost_usd: 0 };
        continue;
      }
      try {
        results[idx] = await judgeSlot({
          voiceDir,
          roundDir,
          roundId: plan.round_id,
          slotId: slot.slot_id,
          slot,
          uat,
          suite,
          config,
          avaSpecText,
          openaiClient,
          apiKey,
          baseUrl,
          engine,
          primaryModel: judgeCfg.primary_model,
          escalationModel: judgeCfg.escalation_model,
          restModel: judgeCfg.rest_model,
          trimSilence: judgeCfg.trim_silence,
          rejudge: rejudge || Boolean(wanted),
          writeFiles: true,
          createSocket,
          sleep,
        });
        log('slot_judged', {
          slot_id: slot.slot_id,
          ok: results[idx].ok,
          skipped: results[idx].skipped,
          model: results[idx].model,
          escalated: results[idx].escalated,
          cost_usd: results[idx].cost_usd,
        });
      } catch (error) {
        results[idx] = {
          ok: false,
          skipped: false,
          slot_id: slot.slot_id,
          engine,
          model: null,
          escalated: false,
          escalation_reasons: [],
          usage: {},
          cost_usd: 0,
          verdict: null,
          error: scrubText(error?.message || error?.code || error?.name || 'judge_slot_failed').slice(0, 200),
        };
      }
    }
  };

  await Promise.all(Array.from({ length: Math.min(concurrency, Math.max(1, targetSlots.length)) }, () => worker()));

  let totalUsage = {};
  let totalCostUsd = 0;
  let judged = 0;
  let skipped = 0;
  let failed = 0;
  let escalated = 0;
  const errors = [];

  for (const res of results) {
    if (!res) continue;
    totalCostUsd += Number(res.cost_usd) || 0;
    totalUsage = addUsage(totalUsage, res.usage?.total || res.usage);
    if (res.skipped) skipped += 1;
    else if (res.ok) {
      judged += 1;
      if (res.escalated) escalated += 1;
    } else {
      failed += 1;
      errors.push({ slot_id: res.slot_id, error: res.error || 'unknown' });
    }
  }

  return {
    ok: failed === 0,
    round_id: plan.round_id,
    engine,
    primary_model: judgeCfg.primary_model,
    escalation_model: judgeCfg.escalation_model,
    rest_model: judgeCfg.rest_model,
    concurrency,
    slots_total: targetSlots.length,
    judged,
    skipped,
    failed,
    escalated,
    cost_usd: Number(totalCostUsd.toFixed(4)),
    usage: totalUsage,
    results,
    errors,
  };
}

module.exports = {
  LARGE_CONTEXT_THRESHOLD,
  MAX_TRANSIENT_RETRIES,
  addUsage,
  buildJudgeUserPrompt,
  computeClipAtMs,
  judgeRound,
  judgeSlot,
  normalizeEvaluation,
  runRealtimePassOnce,
  runRealtimePassWithRetry,
  shouldEscalate,
  validateUnifiedVerdict,
};
