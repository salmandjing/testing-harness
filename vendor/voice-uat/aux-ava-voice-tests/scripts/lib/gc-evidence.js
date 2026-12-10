'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { GenesysClient } = require('./genesys/genesys-client');
const { listHarnessEntries, resolveMcpCredentials } = require('./genesys/mcp-credentials');
const { normalizeRegion } = require('./genesys/regions');
const { SafeError, registerSecret, scrubText } = require('./scrub');
const { readJson, readJsonIfExists, writeJson } = require('./suite');

// In a round run in waves several slots share a number, so a conversation only matches the
// slot whose call started near it; a slot without a call matches nothing by number.
const SHARED_NUMBER_WINDOW_MS = 10 * 60000;
// Dial-in: Genesys sees the INVITE within seconds of the runner creating the Live session.
const DIAL_IN_MATCH_WINDOW_MS = 2 * 60000;

function digitsOnly(value) {
  return String(value || '').replace(/\D/g, '');
}

function wrapCredentialError(error) {
  return new SafeError(scrubText(String(error?.message || 'Genesys credentials could not be resolved.')).slice(0, 400), 'GENESYS_CREDENTIALS');
}

function harnessEntries(options = {}) {
  try {
    return listHarnessEntries({ configPath: options['mcp-config'] });
  } catch (error) {
    throw wrapCredentialError(error);
  }
}

function genesysClientFor(options = {}) {
  let credentials;
  try {
    credentials = resolveMcpCredentials({ serverName: options['mcp-server'], configPath: options['mcp-config'], source: options.credentials === 'env' ? 'env' : 'mcp' });
  } catch (error) {
    throw wrapCredentialError(error);
  }
  registerSecret(credentials.clientId);
  registerSecret(credentials.clientSecret);
  let region;
  try {
    region = normalizeRegion(credentials.habitat);
  } catch {
    throw new SafeError(`The harness entry "${credentials.serverKey}" has an unrecognized AVA_HABITAT.`, 'GENESYS_REGION');
  }
  const client = new GenesysClient({ region, clientId: credentials.clientId, clientSecret: credentials.clientSecret });
  const entry = credentials.serverKey;
  credentials = null;
  return { client, region: region.key, entry };
}

async function resolveIdentity(client, expectOrg) {
  const { body } = await client.request('GET', '/api/v2/organizations/me');
  const org = { id: body?.id || null, name: body?.name || null };
  if (expectOrg && org.id !== expectOrg) {
    throw new SafeError(`Wrong org: credentials reach ${org.name} (${org.id}) but --expect-org requires ${expectOrg}. Refusing to continue.`, 'WRONG_ORG');
  }
  return org;
}

function roundInterval(roundDir, plan) {
  const callsDir = path.join(roundDir, 'calls');
  const starts = [];
  const ends = [];
  if (fs.existsSync(callsDir)) {
    for (const file of fs.readdirSync(callsDir).filter((name) => name.endsWith('.json'))) {
      const call = readJson(path.join(callsDir, file));
      const start = Date.parse(call.started_at);
      if (Number.isFinite(start)) {
        starts.push(start);
        ends.push(start + Number(call.duration_ms || 0));
      }
    }
  }
  const from = (starts.length ? Math.min(...starts) : Date.parse(plan.created_at)) - 10 * 60000;
  const to = Math.min(Date.now(), (ends.length ? Math.max(...ends) : Date.now()) + 15 * 60000);
  return `${new Date(from).toISOString()}/${new Date(Math.max(to, from + 60000)).toISOString()}`;
}

function sessionAddresses(session) {
  return [session?.dnis, session?.addressTo, session?.addressOther, session?.remoteNameDisplayable].filter(Boolean).map(digitsOnly).filter(Boolean);
}

function conversationFacts(conversation) {
  const participants = Array.isArray(conversation?.participants) ? conversation.participants : [];
  const customer = participants.find((participant) => ['customer', 'external'].includes(participant.purpose));
  const customerSessions = Array.isArray(customer?.sessions) ? customer.sessions : [];
  const lastSegment = customerSessions.flatMap((session) => session.segments || []).sort((left, right) => Date.parse(left.segmentEnd || 0) - Date.parse(right.segmentEnd || 0)).pop();
  const flows = [];
  for (const participant of participants.filter((item) => item.purpose === 'ivr' || item.purpose === 'bot')) {
    for (const session of participant.sessions || []) {
      if (!session.flow) continue;
      flows.push({
        name: session.flow.flowName || null,
        type: session.flow.flowType || null,
        entry_reason: session.flow.entryReason || null,
        exit_reason: session.flow.exitReason || null,
        transfer_type: session.flow.transferType || null,
        transfer_target: session.flow.transferTargetName || null,
        outcomes: (session.flow.outcomes || []).map((outcome) => ({ id: outcome.flowOutcomeId || null, value: outcome.flowOutcomeValue || null })),
      });
    }
  }
  const queues = participants.filter((item) => item.purpose === 'acd').map((item) => item.participantName || null).filter(Boolean);
  const agents = participants.filter((item) => item.purpose === 'agent').length;
  const stats = participants.flatMap((participant) => (participant.sessions || []).flatMap((session) => session.mediaEndpointStats || []));
  const mosValues = stats.map((stat) => Number(stat.minMos)).filter(Number.isFinite);
  const latencyValues = stats.map((stat) => Number(stat.maxLatencyMs)).filter(Number.isFinite);
  const firstSession = customerSessions[0] || {};
  return {
    conversation_id: conversation.conversationId,
    conversation_start: conversation.conversationStart || null,
    conversation_end: conversation.conversationEnd || null,
    duration_ms: conversation.conversationEnd && conversation.conversationStart ? Date.parse(conversation.conversationEnd) - Date.parse(conversation.conversationStart) : null,
    customer_disconnect_type: lastSegment?.disconnectType || null,
    flows,
    queues_reached: queues,
    agent_participants: agents,
    media_quality: {
      min_mos: mosValues.length ? Math.min(...mosValues) : null,
      max_latency_ms: latencyValues.length ? Math.max(...latencyValues) : null,
    },
    outbound: {
      campaign_id: firstSession.outboundCampaignId || null,
      contact_list_id: firstSession.outboundContactListId || null,
      contact_id: firstSession.outboundContactId || null,
    },
    dialed_digits: [...new Set(customerSessions.flatMap(sessionAddresses))],
    caller_digits: [...new Set(customerSessions.flatMap((session) => [session.ani, session.addressFrom]).filter(Boolean).map(digitsOnly).filter(Boolean))],
  };
}

async function queryDialInConversations(client, number, interval) {
  const conversations = [];
  for (let pageNumber = 1; pageNumber <= 20; pageNumber += 1) {
    const { body } = await client.request('POST', '/api/v2/analytics/conversations/details/query', {
      retries: 2,
      body: {
        interval,
        order: 'asc',
        orderBy: 'conversationStart',
        paging: { pageSize: 100, pageNumber },
        segmentFilters: [{
          type: 'or',
          predicates: [
            { type: 'dimension', dimension: 'dnis', operator: 'matches', value: `tel:${number}` },
            { type: 'dimension', dimension: 'dnis', operator: 'matches', value: number },
          ],
        }],
      },
    });
    const page = Array.isArray(body?.conversations) ? body.conversations : [];
    conversations.push(...page);
    if (page.length < 100 || conversations.length >= Number(body?.totalHits || 0)) break;
  }
  return conversations;
}

function digitsMatch(values, digits) {
  return values.some((value) => value.endsWith(digits) || (value.length >= 7 && digits.endsWith(value)));
}

async function queryCampaignConversations(client, campaignId, interval) {
  const conversations = [];
  for (let pageNumber = 1; pageNumber <= 20; pageNumber += 1) {
    const { body } = await client.request('POST', '/api/v2/analytics/conversations/details/query', {
      retries: 2,
      body: {
        interval,
        order: 'asc',
        orderBy: 'conversationStart',
        paging: { pageSize: 100, pageNumber },
        segmentFilters: [{ type: 'and', predicates: [{ type: 'dimension', dimension: 'outboundCampaignId', operator: 'matches', value: campaignId }] }],
      },
    });
    const page = Array.isArray(body?.conversations) ? body.conversations : [];
    conversations.push(...page);
    if (page.length < 100 || conversations.length >= Number(body?.totalHits || 0)) break;
  }
  return conversations;
}

/** Matches the round's slots to Genesys conversations: by campaign and dialled number, or (dialInNumber) by DNIS and caller id. */
async function collectEvidence({ roundDir, client, campaignId = null, dialInNumber = null }) {
  const plan = readJson(path.join(roundDir, 'plan.json'), 'plan.json');
  const interval = roundInterval(roundDir, plan);
  let conversations;
  try {
    conversations = dialInNumber ? await queryDialInConversations(client, dialInNumber, interval) : await queryCampaignConversations(client, campaignId, interval);
  } catch (error) {
    if (error?.status === 403) throw new SafeError('The harness OAuth client lacks analytics:conversationDetail:view, so conversation evidence cannot be collected. Add the permission or skip Genesys evidence.', 'GENESYS_PERMISSION');
    throw error;
  }
  const facts = conversations.map(conversationFacts);
  const outDir = path.join(roundDir, 'genesys');
  fs.mkdirSync(outDir, { recursive: true });
  const matched = new Set();
  const reservedBySlot = new Map();
  const callsBySlot = new Map();
  for (const slot of plan.slots) {
    const call = readJsonIfExists(path.join(roundDir, 'calls', `${slot.slot_id}.json`));
    callsBySlot.set(slot.slot_id, call);
    if (call?.genesys_conversation_id && !reservedBySlot.has(call.genesys_conversation_id)) {
      reservedBySlot.set(call.genesys_conversation_id, slot.slot_id);
    }
  }
  const perSlot = [];
  for (const slot of plan.slots) {
    const digits = digitsOnly(slot.test_number);
    const candidates = facts.filter((fact) => digitsMatch(dialInNumber ? fact.caller_digits : fact.dialed_digits, digits));
    const call = callsBySlot.get(slot.slot_id);
    const callStart = call ? Date.parse(call.started_at) : null;
    const matchWindowMs = dialInNumber ? DIAL_IN_MATCH_WINDOW_MS : Number(plan.waves || 1) > 1 ? SHARED_NUMBER_WINDOW_MS : null;
    if (matchWindowMs) {
      const nearCall = candidates.filter((fact) => callStart && Math.abs(Date.parse(fact.conversation_start) - callStart) <= matchWindowMs);
      candidates.splice(0, candidates.length, ...nearCall);
    }
    candidates.sort((left, right) => {
      if (!callStart) return Date.parse(right.conversation_start) - Date.parse(left.conversation_start);
      return Math.abs(Date.parse(left.conversation_start) - callStart) - Math.abs(Date.parse(right.conversation_start) - callStart);
    });
    const availableCandidates = candidates.filter(
      (fact) => !matched.has(fact.conversation_id)
        && (!reservedBySlot.has(fact.conversation_id) || reservedBySlot.get(fact.conversation_id) === slot.slot_id),
    );
    const linked = call?.genesys_conversation_id
      ? facts.find((fact) => fact.conversation_id === call.genesys_conversation_id && !matched.has(fact.conversation_id))
      : null;
    const chosen = linked || availableCandidates[0] || null;
    if (chosen) matched.add(chosen.conversation_id);
    const record = { slot_id: slot.slot_id, matched: Boolean(chosen), attempts_seen: candidates.length, conversation: chosen ? { ...chosen, dialed_digits: undefined, caller_digits: undefined } : null };
    writeJson(path.join(outDir, `${slot.slot_id}.json`), record);
    perSlot.push({ slot_id: slot.slot_id, matched: record.matched, conversation_id: chosen?.conversation_id || null, attempts_seen: candidates.length });
  }
  const summary = {
    round_id: plan.round_id,
    ...(dialInNumber ? { mode: 'dial_in', dnis: dialInNumber } : { campaign_id: campaignId }),
    interval,
    conversations_found: facts.length,
    slots_matched: perSlot.filter((item) => item.matched).length,
    slots_unmatched: perSlot.filter((item) => !item.matched).map((item) => item.slot_id),
    unmatched_conversations: facts.filter((fact) => !matched.has(fact.conversation_id)).length,
    collected_at: new Date().toISOString(),
  };
  writeJson(path.join(outDir, '_summary.json'), summary);
  return { summary, perSlot };
}

module.exports = { collectEvidence, conversationFacts, genesysClientFor, harnessEntries, resolveIdentity, roundInterval };
