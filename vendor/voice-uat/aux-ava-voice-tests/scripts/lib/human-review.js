'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { readJson, readJsonIfExists, writeJson } = require('./suite');
const { genesysConversationIdForSlot, normalizeGenesysConversationId } = require('./genesys-conversation-id');

function humanReviewPath(roundDir) {
  return path.join(roundDir, 'human-review.json');
}

function loadHumanReview(roundDir) {
  return readJsonIfExists(humanReviewPath(roundDir)) || { round_id: path.basename(roundDir), reviews: [] };
}

function saveHumanReview(roundDir, data) {
  writeJson(humanReviewPath(roundDir), data);
  return data;
}

function summarizeHumanAgreement(reviews = []) {
  const decided = reviews.filter((row) => row.agrees === true || row.agrees === false);
  const agreed = decided.filter((row) => row.agrees === true);
  return {
    reviewed: reviews.length,
    decided: decided.length,
    agreed: agreed.length,
    agreement_rate: decided.length ? Number((agreed.length / decided.length).toFixed(2)) : null,
  };
}

function upsertReview(roundDir, entry) {
  const genesysId = normalizeGenesysConversationId(entry.genesys_conversation_id);
  if (!genesysId) throw new Error('genesys_conversation_id required (UUID).');
  const data = loadHumanReview(roundDir);
  data.round_id = path.basename(roundDir);
  const row = {
    slot_id: entry.slot_id,
    genesys_conversation_id: genesysId,
    human_verdict: entry.human_verdict,
    human_note: entry.human_note || '',
    pipeline_verdict: entry.pipeline_verdict || null,
    pipeline_attempt: entry.pipeline_attempt || null,
    agrees: typeof entry.agrees === 'boolean' ? entry.agrees : entry.human_verdict === entry.pipeline_verdict,
    recorded_at: entry.recorded_at || new Date().toISOString(),
  };
  const index = data.reviews.findIndex((item) => item.genesys_conversation_id === genesysId || item.slot_id === row.slot_id);
  if (index >= 0) data.reviews[index] = { ...data.reviews[index], ...row };
  else data.reviews.push(row);
  return saveHumanReview(roundDir, data);
}

function enrichReviewsFromScorecard(roundDir, scorecard) {
  const data = loadHumanReview(roundDir);
  if (!data.stats && data.reviews?.length) data.stats = summarizeHumanAgreement(data.reviews);
  const genesysDir = path.join(roundDir, 'genesys');
  const callsDir = path.join(roundDir, 'calls');
  for (const attempt of scorecard?.attempts || []) {
    const genesys = readJsonIfExists(path.join(genesysDir, `${attempt.slot_id}.json`));
    const call = readJsonIfExists(path.join(callsDir, `${attempt.slot_id}.json`));
    const gid = genesysConversationIdForSlot({ call, genesys });
    if (!gid) continue;
    const existing = data.reviews.find((row) => row.slot_id === attempt.slot_id || row.genesys_conversation_id === gid);
    if (existing && existing.human_verdict) continue;
    if (!existing) {
      data.reviews.push({
        slot_id: attempt.slot_id,
        genesys_conversation_id: gid,
        human_verdict: null,
        pipeline_verdict: attempt.status,
        pipeline_attempt: attempt.attempt,
        agrees: null,
      });
    }
  }
  data.stats = summarizeHumanAgreement(data.reviews);
  return data;
}

module.exports = {
  enrichReviewsFromScorecard,
  humanReviewPath,
  loadHumanReview,
  saveHumanReview,
  summarizeHumanAgreement,
  upsertReview,
};