'use strict';

// SIP & call diagnostics for OpenAI GPT-Live dial-in calls into Genesys Cloud BYOC Cloud.
// Integrates org-pinned gc-telephony (sip-search, trunk-doctor) and gc-quality (conversation-check).

const fs = require('node:fs');
const path = require('node:path');
const { runSiblingCli } = require('./gc-ops');
const { SafeError } = require('./scrub');
const { readJsonIfExists } = require('./suite');
const { summarizeSipMessage } = require('./sip-summary');

function segmentSignals(conversation) {
  const rows = [];
  for (const participant of conversation?.participants || []) {
    for (const session of participant.sessions || []) {
      for (const segment of session.segments || []) {
        rows.push({
          purpose: participant.purpose || null,
          media: session.mediaType || null,
          segmentType: segment.segmentType || null,
          disconnectType: segment.disconnectType || null,
          sip: (segment.sipResponseCodes || []).map(String),
          q850: (segment.q850ResponseCodes || []).map(String),
          errorCode: segment.errorCode || null,
        });
      }
    }
  }
  return rows;
}

function hintsFromSignals(segments, { srtpOffered = null, config = {}, qualityCheck = null } = {}) {
  const codes = new Set(segments.flatMap((row) => row.sip));
  const hints = [];
  const dialNumber = config?.openai?.dial_in?.number || '<dial-in number>';
  const trunkId = config?.genesys?.trunk?.trunk_base_id || '<trunkBaseId>';

  if (codes.has('401') || codes.has('403')) {
    hints.push({
      code: 'dialin_trunk_auth_rejected',
      action: `Genesys BYOC Cloud rejected GPT-Live's inbound INVITE (SIP 401/403). Confirm trunk_sip_authorization_enabled is false and all 5 OpenAI SIP ranges are in trunk_access_acl_allowList via gc-telephony trunk-doctor --trunk-base-id ${trunkId} (or re-run dialin-setup).`,
    });
  }
  if (codes.has('404')) {
    hints.push({
      code: 'dialin_route_not_found',
      action: `Genesys answered SIP 404 for ${dialNumber}. Check that trunk_sip_termination_uri matches config.openai.dial_in.inbound_host, the DID is in a DID pool, and the Call Route maps ${dialNumber} to the published inbound UAT flow (gc-call-routing who-routes --number ${dialNumber}).`,
    });
  }
  if (codes.has('488') || codes.has('606') || srtpOffered === false) {
    hints.push({
      code: 'dialin_media_negotiation',
      action: 'Media/SDP negotiation failed (SIP 488/606). Verify the BYOC Cloud trunk uses TLS on port 5061 with SRTP and allows audio/pcmu and audio/pcma, and never send transport.audio_codec_preferences to /v1/live/sessions.',
    });
  }
  if (codes.has('408') || codes.has('480') || codes.has('503') || codes.has('504')) {
    hints.push({
      code: 'dialin_edge_unreachable_or_timeout',
      action: `Call timed out or edge unavailable (SIP 408/480/503/504). Run gc-telephony trunk-doctor --trunk-base-id ${trunkId} and gc-telephony sip-search for this conversation window.`,
    });
  }
  if (codes.has('486') || codes.has('603')) {
    hints.push({
      code: 'dialin_rejected_or_busy',
      action: 'Genesys Edge or Architect flow declined the call (SIP 486/603). Check trunk capacity limits and inbound UAT flow publish/error state.',
    });
  }
  if (qualityCheck && qualityCheck.recordings_count === 0) {
    hints.push({
      code: 'no_recordings',
      action: 'gc-quality conversation-check reports 0 recordings. Confirm trunk_recording_enabled and trunk_recording_dualChannel are true on the BYOC trunk (dialin-setup) and check recording retention policies via gc-quality quality-policies.',
    });
  }
  if (!hints.length && segments.length) {
    hints.push({
      code: 'ok',
      action: 'No SIP error pattern in analytics segments; inspect gc-evidence, genesys/*.latency.json, gc-telephony sip-search, and gc-journey-management (turn inspection) for post-connect behavior.',
    });
  }
  return hints;
}

async function fetchConversationDetails(client, conversationId) {
  if (!/^[0-9a-f-]{36}$/i.test(conversationId || '')) throw new SafeError('Pass a valid conversation id.', 'ARG_INVALID');
  const { body } = await client.request('GET', `/api/v2/analytics/conversations/${encodeURIComponent(conversationId)}/details`);
  return body;
}

function conversationIdsForRound(voiceDir, roundId) {
  const genesysDir = path.join(voiceDir, 'rounds', roundId, 'genesys');
  if (!fs.existsSync(genesysDir)) return [];
  const ids = [];
  for (const file of fs.readdirSync(genesysDir).filter((name) => name.endsWith('.json'))) {
    const row = readJsonIfExists(path.join(genesysDir, file));
    const id = row?.conversation?.conversation_id;
    if (/^[0-9a-f-]{36}$/i.test(id || '')) ids.push(id);
  }
  return [...new Set(ids)];
}

function searchWindowFor(details) {
  const startMs = Date.parse(details?.conversationStart || '');
  if (!Number.isFinite(startMs)) return null;
  const parsedEnd = Date.parse(details?.conversationEnd || '');
  const endMs = Number.isFinite(parsedEnd) ? parsedEnd : startMs + 15 * 60000;
  return {
    dateStart: new Date(startMs - 5 * 60000).toISOString(),
    dateEnd: new Date(endMs + 5 * 60000).toISOString(),
  };
}

function siblingCommandHints({ conversationId, window, config, pin }) {
  const orgFlags = pin?.orgId
    ? `${pin.entry ? ` --mcp-server "${pin.entry}"` : ''} --expect-org ${pin.orgId}${pin.mcpConfig ? ` --mcp-config "${pin.mcpConfig}"` : ''}`
    : ' --mcp-server "<entry>" --expect-org <orgId>';
  const commands = {
    conversation_check: `gc-quality conversation-check --conversation-id ${conversationId}${orgFlags}`,
  };
  if (window) {
    commands.sip_search = `gc-telephony sip-search --date-start ${window.dateStart} --date-end ${window.dateEnd} --conversation-id ${conversationId}${orgFlags}`;
  }
  const trunkId = config?.genesys?.trunk?.trunk_base_id;
  if (trunkId && !String(trunkId).startsWith('<')) {
    commands.trunk_doctor = `gc-telephony trunk-doctor --trunk-base-id ${trunkId}${orgFlags}`;
  }
  return commands;
}

function summarizeQualityCheck(outcome) {
  if (!outcome) return null;
  if (!outcome.available) return { available: false, note: outcome.reason };
  if (!outcome.ok) return { available: true, ok: false, reason: outcome.reason };
  const data = outcome.json || {};
  const recordings = Array.isArray(data.recordings) ? data.recordings : Array.isArray(data.recordingMetadata) ? data.recordingMetadata : null;
  return {
    available: true,
    ok: true,
    evaluable: data.evaluable ?? null,
    recordings_count: recordings ? recordings.length : (data.recordingCount ?? data.recordingsCount ?? null),
    sta_available: data.sta?.available ?? data.speechAndTextAnalytics?.available ?? null,
    warnings: Array.isArray(data.warnings) ? data.warnings.slice(0, 5) : [],
  };
}

function summarizeSipSearch(outcome) {
  if (!outcome) return null;
  if (!outcome.available) return { available: false, note: outcome.reason };
  if (!outcome.ok) return { available: true, ok: false, reason: outcome.reason };
  const data = outcome.json || {};
  const messages = data.data || data.results || data.messages || data.entities || [];
  return {
    available: true,
    ok: true,
    count: Array.isArray(messages) ? messages.length : (data.count ?? 0),
  };
}

function summarizeTrunkDoctor(outcome) {
  if (!outcome) return null;
  if (!outcome.available) return { available: false, note: outcome.reason };
  if (!outcome.ok) return { available: true, ok: false, reason: outcome.reason };
  const data = outcome.json || {};
  return {
    available: true,
    ok: true,
    healthy: data.healthy ?? data.ok ?? null,
    problems: Array.isArray(data.problems) ? data.problems.slice(0, 5) : Array.isArray(data.issues) ? data.issues.slice(0, 5) : [],
  };
}

async function diagnoseCall({ client, conversationId, sipFile = null, config = {}, pin = null, runSibling = runSiblingCli, deep = false }) {
  const details = await fetchConversationDetails(client, conversationId);
  const segments = segmentSignals(details);
  const window = searchWindowFor(details);
  let sip = null;
  if (sipFile) {
    const text = fs.readFileSync(sipFile, 'utf8');
    sip = summarizeSipMessage(text);
  }

  let qualityCheck = null;
  let sipSearch = null;
  let trunkDoctor = null;
  const hasSipError = segments.some((row) => row.sip.some((code) => Number(code) >= 400));

  if (pin?.orgId) {
    qualityCheck = summarizeQualityCheck(
      await runSibling('gc-quality', ['conversation-check', '--conversation-id', conversationId], pin, { timeoutMs: 30000 }),
    );
    if (window) {
      sipSearch = summarizeSipSearch(
        await runSibling('gc-telephony', ['sip-search', '--date-start', window.dateStart, '--date-end', window.dateEnd, '--conversation-id', conversationId], pin, { timeoutMs: 30000 }),
      );
    }
    const trunkId = config?.genesys?.trunk?.trunk_base_id;
    if ((deep || hasSipError) && trunkId && !String(trunkId).startsWith('<')) {
      trunkDoctor = summarizeTrunkDoctor(
        await runSibling('gc-telephony', ['trunk-doctor', '--trunk-base-id', trunkId], pin, { timeoutMs: 30000 }),
      );
    }
  }

  return {
    conversation_id: conversationId,
    conversationStart: details.conversationStart || null,
    conversationEnd: details.conversationEnd || null,
    originatingDirection: details.originatingDirection || null,
    segments,
    sip_summary: sip ? { srtp_offered: sip.srtpOffered, lines: sip.lines } : null,
    ...(qualityCheck ? { gc_quality_check: qualityCheck } : {}),
    ...(sipSearch ? { gc_telephony_sip_search: sipSearch } : {}),
    ...(trunkDoctor ? { gc_telephony_trunk_doctor: trunkDoctor } : {}),
    sibling_commands: siblingCommandHints({ conversationId, window, config, pin }),
    hints: hintsFromSignals(segments, { srtpOffered: sip?.srtpOffered ?? null, config, qualityCheck }),
  };
}

module.exports = {
  conversationIdsForRound,
  diagnoseCall,
  fetchConversationDetails,
  hintsFromSignals,
  segmentSignals,
};
