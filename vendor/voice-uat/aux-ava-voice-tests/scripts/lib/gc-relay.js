'use strict';

// Conversation attribute evaluation persistence (mode "api" via gc-conversation-schemas CLI
// with safe guarded REST fallback, or mode "off") and SIP header parsing helpers.

const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { siblingScriptPath } = require('./dependencies');
const { runSiblingCli } = require('./gc-ops');
const { SafeError } = require('./scrub');

const RECORD_ID_PATTERN = /^[A-Za-z0-9_-]{1,50}$/;
const UUID_PATTERN = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;
const DIMENSIONS = ['clarity', 'listening', 'turn_taking', 'pacing', 'naturalness', 'brevity', 'empathy_tone', 'confidence'];

function sipHeaderValue(sipHeaders, name) {
  const wanted = name.toLowerCase();
  if (Array.isArray(sipHeaders)) {
    const found = sipHeaders.find((header) => String(header?.name || '').toLowerCase() === wanted);
    return found ? String(found.value ?? '') : null;
  }
  if (sipHeaders && typeof sipHeaders === 'object') {
    const key = Object.keys(sipHeaders).find((item) => item.toLowerCase() === wanted);
    return key ? String(sipHeaders[key] ?? '') : null;
  }
  return null;
}

/** Genesys adds x-inin-cnv (the conversation id) when the trunk sends conversation headers. */
function conversationIdFromSipHeaders(sipHeaders) {
  const value = sipHeaderValue(sipHeaders, 'x-inin-cnv');
  const match = value ? value.match(UUID_PATTERN) : null;
  return match ? match[0].toLowerCase() : null;
}

function evaluationRecordId(roundId, slotId) {
  const id = `voice-uat-${roundId}-${slotId}`.replace(/[^A-Za-z0-9_-]/g, '-').slice(0, 50);
  if (!RECORD_ID_PATTERN.test(id)) throw new SafeError('Could not build a valid record id.', 'RECORD_ID');
  return id;
}

function clip(value, max) {
  if (value === undefined || value === null) return undefined;
  const text = String(value).replace(/\s+/g, ' ').trim();
  return text ? text.slice(0, max) : undefined;
}

function boundedInt(value, min, max) {
  const number = Math.round(Number(value));
  if (!Number.isFinite(number)) return undefined;
  return Math.min(max, Math.max(min, number));
}

function boundedNumber(value, min, max, decimals = 6) {
  const number = Number(value);
  if (!Number.isFinite(number)) return undefined;
  const clamped = Math.min(max, Math.max(min, number));
  return Number(clamped.toFixed(decimals));
}

function testerVoiceLabel(call) {
  const rawVoice = call?.tester_voice;
  const voice = typeof rawVoice === 'object' && rawVoice ? rawVoice.id || rawVoice.name || '' : String(rawVoice || '');
  if (!voice) return undefined;
  const vendor = call?.tester?.vendor || 'openai';
  const model = call?.tester?.model || '';
  return `${voice} · ${vendor === 'openai' ? 'OpenAI' : vendor}${model ? ` ${model}` : ''}`;
}

/**
 * The conversation attribute record for one call, shaped to templates/genesys/evaluation-schema.json.
 * P0 fixes:
 * - Persists calibrated verdict?.metrics_computed (falling back to call?.metrics only if unscored).
 * - Persists openai_session_id, vendor_call_id, judge_model, judge_escalated, judge_cost_usd, trajectory_passed.
 * Missing values are omitted, never sent as null or empty strings.
 */
function buildEvaluationRecord({ call, slot, uatTitle, avaName, avaVersion, verdict, judge = null }) {
  const evaluation = call?.evaluation || judge?.voice_evaluation || judge || null;
  const metrics = (verdict?.metrics_computed && Object.keys(verdict.metrics_computed).length)
    ? verdict.metrics_computed
    : (call?.metrics || {});
  const bargeIns = Array.isArray(metrics.barge_ins) ? metrics.barge_ins : [];
  const openaiSessionId = call?.openai_session_id || call?.session_id || call?.call_id || null;
  const vendorCallId = call?.vendor_call_id || call?.call_id || openaiSessionId || null;
  const judgeModel = judge?.judge_model || judge?.model || call?.judge?.model || call?.evaluation?.judge_model || null;
  const judgeEscalatedRaw = judge?.escalated ?? judge?.judge_escalated ?? call?.judge?.escalated;
  const judgeCostRaw = judge?.cost_usd ?? judge?.judge_cost_usd ?? call?.judge?.cost_usd;
  const trajectoryPassedRaw = judge?.trajectory?.passed ?? verdict?.trajectory?.passed;

  const record = {
    round_id: clip(slot.round_id || call?.round_id, 10),
    slot_id: clip(slot.slot_id, 40),
    uat_id: clip(slot.uat_id, 20),
    uat_title: clip(uatTitle, 200),
    attempt: boundedInt(slot.attempt, 1, 20),
    ava_name: clip(avaName, 100),
    ava_version: avaVersion === null || avaVersion === undefined ? undefined : clip(avaVersion, 20),
    persona_name: clip(slot.persona_name, 60),
    tester_voice: clip(testerVoiceLabel(call), 40),
    openai_session_id: clip(openaiSessionId, 100),
    vendor_call_id: clip(vendorCallId, 100),
    judge_model: clip(judgeModel, 60),
    judge_escalated: typeof judgeEscalatedRaw === 'boolean' ? judgeEscalatedRaw : undefined,
    judge_cost_usd: judgeCostRaw !== undefined && judgeCostRaw !== null ? boundedNumber(judgeCostRaw, 0, 100, 6) : undefined,
    trajectory_passed: typeof trajectoryPassedRaw === 'boolean' ? trajectoryPassedRaw : undefined,
    ended_by: clip(call?.ended_by, 40),
    duration_seconds: call?.duration_ms !== undefined ? boundedInt((call.duration_ms || 0) / 1000, 0, 7200) : undefined,
    goal_achieved: ['yes', 'partial', 'no'].includes(evaluation?.goal_achieved) ? evaluation.goal_achieved : undefined,
    effort: boundedInt(evaluation?.effort, 1, 5),
    caller_summary: clip(evaluation?.summary, 1000),
    caller_issues: clip((evaluation?.issues || []).map((issue) => `${issue.severity || 'note'} ${issue.dimension || ''}: ${issue.note || issue.moment || ''}`.trim()).join('; '), 1000),
    caller_highlights: clip((evaluation?.highlights || []).join('; '), 1000),
    time_to_first_agent_speech_ms: boundedInt(metrics.time_to_first_agent_speech_ms, 0, 600000),
    response_gap_p90_ms: boundedInt(metrics.response_gap_p90_ms, 0, 600000),
    max_dead_air_ms: boundedInt(metrics.max_dead_air_ms, 0, 600000),
    longest_agent_turn_ms: boundedInt(metrics.longest_agent_turn_ms, 0, 600000),
    agent_overlaps: boundedInt(metrics.agent_overlaps, 0, 1000),
    barge_ins_fired: boundedInt(bargeIns.length, 0, 50),
    barge_ins_ignored: boundedInt(bargeIns.filter((item) => item.agent_continued).length, 0, 50),
    slot_verdict: ['pass', 'fail', 'incomplete'].includes(verdict?.status) ? verdict.status : 'pending',
    failed_checks: clip((verdict?.reasons || []).join('; '), 1000),
    evaluated_at: new Date().toISOString(),
  };
  for (const key of DIMENSIONS) record[key] = boundedInt(evaluation?.scores?.[key], 1, 5);
  for (const key of Object.keys(record)) if (record[key] === undefined) delete record[key];
  return record;
}

function canUseSchemasCli(pin, runSibling) {
  if (!pin?.orgId) return false;
  if (runSibling && runSibling !== runSiblingCli) return true;
  return fs.existsSync(siblingScriptPath('gc-conversation-schemas'));
}

/**
 * Persists evaluation records directly to Genesys Cloud Conversation Custom Attributes.
 * - mode "api": delegates to org-pinned gc-conversation-schemas CLI (`record-put`) when available,
 *   falling back cleanly to guarded REST PUT `/api/v2/conversations/{id}/customattributes`.
 * - mode "off": local-only (does nothing).
 */
class EvaluationStore {
  constructor({ mode = 'api', client, schemaId = null, pin = null, runSibling = runSiblingCli }) {
    if (mode === 'workflow') {
      throw new SafeError('Evaluation mode "workflow" has been removed (uat-save-evaluation.yaml is retired). Set config.genesys.evaluation_store.mode to "api" or "off".', 'CONFIG_INVALID');
    }
    if (!['api', 'off'].includes(mode)) throw new SafeError('config.genesys.evaluation_store.mode must be api or off.', 'CONFIG_INVALID');
    if (mode === 'api' && !schemaId) throw new SafeError('Evaluation mode api needs config.genesys.evaluation_schema.id.', 'CONFIG_INCOMPLETE');
    this.mode = mode;
    this.client = client;
    this.schemaId = schemaId;
    this.pin = pin;
    this.runSibling = runSibling || runSiblingCli;
  }

  async save({ conversationId, recordId, record }) {
    if (this.mode === 'off') return { sent: false, mode: 'off' };
    if (!conversationId || !UUID_PATTERN.test(conversationId)) return { sent: false, mode: this.mode, reason: 'no_conversation_id' };
    if (!RECORD_ID_PATTERN.test(recordId)) throw new SafeError('Invalid record id.', 'RECORD_ID');

    const payload = { id: recordId, schemaId: this.schemaId, customAttributes: record };

    if (canUseSchemasCli(this.pin, this.runSibling)) {
      const tmpPath = path.join(os.tmpdir(), `voice-uat-record-${crypto.randomUUID()}.json`);
      try {
        fs.writeFileSync(tmpPath, `${JSON.stringify(payload, null, 2)}\n`, { encoding: 'utf8', mode: 0o600 });
        const outcome = await this.runSibling(
          'gc-conversation-schemas',
          ['record-put', '--conversation', conversationId, '--file', tmpPath, '--schema', this.schemaId, '--confirm-apply'],
          this.pin,
        );
        if (outcome.ok && !outcome.dryRun) {
          return { sent: true, mode: 'api', via: 'gc-conversation-schemas', status: 200 };
        }
        if (outcome.available !== false) {
          throw new SafeError(`gc-conversation-schemas record-put failed: ${outcome.reason || 'unknown error'}`, 'PERSIST_FAILED', { status: outcome.json?.error?.status || null });
        }
      } finally {
        fs.rmSync(tmpPath, { force: true });
      }
    }

    const { status } = await this.client.request('PUT', `/api/v2/conversations/${encodeURIComponent(conversationId)}/customattributes`, {
      body: payload,
    });
    return { sent: true, mode: 'api', via: 'rest', status };
  }
}

async function readEvaluationRecord(client, conversationId, recordId, { pin = null, runSibling = runSiblingCli } = {}) {
  if (canUseSchemasCli(pin, runSibling)) {
    const outcome = await runSibling(
      'gc-conversation-schemas',
      ['record-get', '--conversation', conversationId, '--record', recordId, '--show-values'],
      pin,
    );
    if (outcome.ok && outcome.json?.record) {
      const body = outcome.json.record;
      const attributes = body.customAttributes || {};
      return {
        found: true,
        via: 'gc-conversation-schemas',
        slot_verdict: attributes.slot_verdict || null,
        fields: Object.keys(attributes).length,
        updated: body.dateModified || body.updatedAt || null,
      };
    }
    const status = outcome.json?.error?.status || outcome.json?.status || null;
    if (status === 404 || /\b404\b|not found/i.test(outcome.reason || '')) {
      return { found: false, via: 'gc-conversation-schemas' };
    }
    if (outcome.available !== false && !client) {
      throw new SafeError(`gc-conversation-schemas record-get failed: ${outcome.reason || 'unknown error'}`, 'READ_FAILED', { status });
    }
  }

  try {
    const { body } = await client.request('GET', `/api/v2/conversations/${encodeURIComponent(conversationId)}/customattributes/${encodeURIComponent(recordId)}`);
    const attributes = body?.customAttributes || {};
    return { found: true, via: 'rest', slot_verdict: attributes.slot_verdict || null, fields: Object.keys(attributes).length, updated: body?.dateModified || body?.updatedAt || null };
  } catch (error) {
    if (error?.status === 404) return { found: false, via: 'rest' };
    throw error;
  }
}

module.exports = {
  DIMENSIONS,
  EvaluationStore,
  buildEvaluationRecord,
  conversationIdFromSipHeaders,
  evaluationRecordId,
  readEvaluationRecord,
  sipHeaderValue,
};
