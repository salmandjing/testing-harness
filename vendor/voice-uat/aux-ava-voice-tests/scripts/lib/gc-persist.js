'use strict';

// After a round: persist each slot's calibrated evaluation record directly to Genesys Cloud
// Conversation Custom Attributes via gc-conversation-schemas CLI (with guarded REST fallback).
// Mode "api" writes synchronously, so --verify can run immediately without sleeping.

const fs = require('node:fs');
const path = require('node:path');
const { SafeError } = require('./scrub');
const { readJson, readJsonIfExists, writeJson } = require('./suite');
const { buildEvaluationRecord, evaluationRecordId, readEvaluationRecord } = require('./gc-relay');

function loadRound(voiceDir, roundId) {
  const roundDir = path.join(voiceDir, 'rounds', roundId);
  const plan = readJsonIfExists(path.join(roundDir, 'plan.json'));
  if (!plan) throw new SafeError(`Round ${roundId} has no plan.json.`, 'ROUND_UNKNOWN');
  const titles = new Map();
  const contacts = readJsonIfExists(path.join(roundDir, 'contacts.json')) || [];
  for (const contact of contacts) {
    if (contact?.data?.slot_id && contact?.data?.title) titles.set(contact.data.slot_id, contact.data.title);
  }
  const scorecard = readJsonIfExists(path.join(roundDir, 'scorecard.json'));
  const verdicts = new Map((scorecard?.attempts || []).map((attempt) => [attempt.slot_id, attempt]));
  return { roundDir, plan, titles, verdicts, scored: Boolean(scorecard) };
}

function conversationFor(roundDir, slotId, call) {
  if (call?.genesys_conversation_id) return { id: call.genesys_conversation_id, source: call.conversation_id_source || 'sip_header' };
  const evidence = readJsonIfExists(path.join(roundDir, 'genesys', `${slotId}.json`));
  const id = evidence?.conversation?.conversation_id || null;
  return { id, source: id ? 'gc_evidence' : null };
}

async function persistRound({ voiceDir, roundId, store, avaName, confirm }) {
  const { roundDir, plan, titles, verdicts, scored } = loadRound(voiceDir, roundId);
  const rows = [];
  for (const slot of plan.slots) {
    const callPath = path.join(roundDir, 'calls', `${slot.slot_id}.json`);
    if (!fs.existsSync(callPath)) {
      rows.push({ slot_id: slot.slot_id, state: 'no_call' });
      continue;
    }
    const call = readJson(callPath);
    const judge = readJsonIfExists(path.join(roundDir, 'judge', `${slot.slot_id}.json`));
    if (!call.evaluation && !judge) {
      rows.push({ slot_id: slot.slot_id, state: 'no_evaluation' });
      continue;
    }
    const conversation = conversationFor(roundDir, slot.slot_id, call);
    if (!conversation.id) {
      rows.push({ slot_id: slot.slot_id, state: 'no_conversation_id', hint: 'run gc-evidence first' });
      continue;
    }
    const brief = readJsonIfExists(path.join(roundDir, 'briefs', `${slot.slot_id}.json`));
    const recordId = evaluationRecordId(plan.round_id, slot.slot_id);
    const record = buildEvaluationRecord({
      call,
      slot: { ...slot, round_id: plan.round_id, persona_name: brief?.persona_name || null },
      uatTitle: titles.get(slot.slot_id) || brief?.uat_title || slot.title || null,
      avaName,
      avaVersion: plan.ava_version,
      verdict: verdicts.get(slot.slot_id) || null,
      judge,
    });
    if (!confirm) {
      rows.push({ slot_id: slot.slot_id, state: 'would_send', record_id: recordId, conversation_source: conversation.source, slot_verdict: record.slot_verdict, fields: Object.keys(record).length });
      continue;
    }
    try {
      const saved = await store.save({ conversationId: conversation.id, recordId, record });
      call.genesys_conversation_id = conversation.id;
      call.conversation_id_source = conversation.source;
      call.gc_record = {
        state: saved.sent ? 'sent' : saved.reason || 'skipped',
        mode: saved.mode,
        ...(saved.via ? { via: saved.via } : {}),
        record_id: recordId,
        slot_verdict: record.slot_verdict,
        sent_at: new Date().toISOString(),
      };
      writeJson(callPath, call);
      rows.push({ slot_id: slot.slot_id, state: call.gc_record.state, via: saved.via || null, record_id: recordId, slot_verdict: record.slot_verdict });
    } catch (error) {
      rows.push({ slot_id: slot.slot_id, state: 'failed', code: error?.code || null, status: error?.status || error?.details?.status || null });
    }
  }
  const count = (state) => rows.filter((row) => row.state === state).length;
  return {
    round: plan.round_id,
    mode: store.mode,
    scored,
    dryRun: !confirm,
    totals: { slots: rows.length, sent: count('sent'), would_send: count('would_send'), failed: count('failed'), no_conversation_id: count('no_conversation_id'), no_evaluation: count('no_evaluation'), no_call: count('no_call') },
    rows,
    ...(scored ? {} : { note: 'No scorecard yet: records carry slot_verdict pending. Re-run round-persist after score to add the verdicts.' }),
  };
}

async function verifyRound({ voiceDir, roundId, client, pin = null }) {
  const { roundDir, plan } = loadRound(voiceDir, roundId);
  const rows = [];
  for (const slot of plan.slots) {
    const call = readJsonIfExists(path.join(roundDir, 'calls', `${slot.slot_id}.json`));
    const judge = readJsonIfExists(path.join(roundDir, 'judge', `${slot.slot_id}.json`));
    const conversation = conversationFor(roundDir, slot.slot_id, call);
    if ((!call?.evaluation && !judge) || !conversation.id) {
      rows.push({ slot_id: slot.slot_id, state: 'not_applicable' });
      continue;
    }
    const recordId = evaluationRecordId(plan.round_id, slot.slot_id);
    try {
      const found = await readEvaluationRecord(client, conversation.id, recordId, { pin });
      const expected = call.gc_record?.slot_verdict || null;
      rows.push({
        slot_id: slot.slot_id,
        state: found.found ? (expected && found.slot_verdict !== expected ? 'stale' : 'found') : 'missing',
        via: found.via || null,
        record_id: recordId,
        slot_verdict: found.slot_verdict || null,
        fields: found.fields || 0,
      });
    } catch (error) {
      rows.push({ slot_id: slot.slot_id, state: 'read_failed', status: error?.status || null });
    }
  }
  const count = (state) => rows.filter((row) => row.state === state).length;
  const applicable = rows.filter((row) => row.state !== 'not_applicable').length;
  return { round: plan.round_id, totals: { applicable, found: count('found'), stale: count('stale'), missing: count('missing'), read_failed: count('read_failed') }, all_found: applicable > 0 && count('found') === applicable, rows };
}

module.exports = { persistRound, verifyRound };
