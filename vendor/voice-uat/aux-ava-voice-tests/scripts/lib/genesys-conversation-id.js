'use strict';

const PENDING = 'Genesys id pending';
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function normalizeGenesysConversationId(value) {
  const raw = String(value || '').trim();
  if (!raw) return null;
  return UUID_PATTERN.test(raw) ? raw.toLowerCase() : null;
}

function genesysConversationIdForSlot({ call, genesys, latency }) {
  const fromEvidence = normalizeGenesysConversationId(genesys?.conversation?.conversation_id);
  const fromCall = normalizeGenesysConversationId(call?.genesys_conversation_id);
  const fromLatency = normalizeGenesysConversationId(latency?.conversation_id);
  return fromEvidence || fromCall || fromLatency || null;
}

function genesysConversationLabel(ctx) {
  return genesysConversationIdForSlot(ctx) || PENDING;
}

function xaiCallIdSecondary(call) {
  const id = call?.call_id;
  return typeof id === 'string' && id.length ? id : null;
}

module.exports = {
  PENDING,
  genesysConversationIdForSlot,
  genesysConversationLabel,
  normalizeGenesysConversationId,
  xaiCallIdSecondary,
};