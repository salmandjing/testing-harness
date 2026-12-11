'use strict';

// Org-pinned Genesys verification and sibling CLI runner for OpenAI GPT-Live dial-in mode.
// All Genesys writes and specialized diagnostics delegate through org-pinned sibling skills
// (gc-telephony, gc-call-routing, gc-architect, gc-conversation-schemas, gc-quality).

const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { siblingScriptPath } = require('./dependencies');
const { OPENAI_SIP_SOURCE_RANGES, dialInSettings } = require('./dial-in');
const { scrubText } = require('./scrub');
const { loadConfig, numberBlock, numberSettings, readJson } = require('./suite');
const { resolveJudgeConfig } = require('./openai-config');
const { testerOf } = require('./vendors');

function siblingReason(json, code) {
  const parts = [];
  const message = json?.error?.message || (typeof json?.error === 'string' ? json.error : null) || json?.message;
  if (message) parts.push(String(message));
  if (Array.isArray(json?.missingConfirmations) && json.missingConfirmations.length) parts.push(`missing ${json.missingConfirmations.join(' ')}`);
  for (const key of ['problems', 'errors']) {
    if (!Array.isArray(json?.[key]) || !json[key].length) continue;
    parts.push(json[key].slice(0, 3).map((item) => (typeof item === 'string' ? item : item?.message || item?.detail || item?.rule || '')).filter(Boolean).join('; '));
  }
  // Testing harness: a failed Archy job says why in job.messages (vendor/voice-uat/README.md, edit 5).
  const job = json?.job && typeof json.job === 'object' ? json.job : null;
  if (job && job.ok === false) {
    const said = Array.isArray(job.messages) ? job.messages : [];
    const errors = said.filter((item) => item?.type === 'Error');
    parts.push(job.timedOut ? 'Archy job timed out' : `Archy job ${job.status || 'failed'}`);
    for (const item of (errors.length ? errors : said).slice(0, 3)) {
      const detail = (item?.details || []).map((d) => d?.errorMessage || d?.statusMessage).filter(Boolean)[0];
      parts.push([item?.text, detail].filter(Boolean).join(': '));
    }
  }
  if (!parts.filter(Boolean).length) parts.push(`exit ${code}`);
  return scrubText(parts.filter(Boolean).join(' | ')).slice(0, 400);
}

function parseJsonTail(text) {
  const body = String(text || '').trim();
  if (!body || !body.includes('{')) return null;
  try {
    return JSON.parse(body.slice(body.indexOf('{')));
  } catch {
    const start = body.lastIndexOf('\n{');
    if (start < 0) return null;
    try {
      return JSON.parse(body.slice(start + 1));
    } catch {
      return null;
    }
  }
}

/**
 * Runs a sibling gc-* skill pinned to the confirmed org (--mcp-server + --expect-org + optional --mcp-config).
 * Never prints secrets or raw stdout; returns { ok, dryRun, code, json, reason, available }.
 */
function runSiblingCli(skill, args, pin, { timeoutMs = 240000 } = {}) {
  const script = siblingScriptPath(skill);
  if (!fs.existsSync(script)) {
    return Promise.resolve({ ok: false, dryRun: false, available: false, code: null, json: null, reason: `${skill} is not installed next to this skill` });
  }
  if (!pin?.orgId) {
    return Promise.resolve({ ok: false, dryRun: false, available: true, code: null, json: null, reason: `cannot run ${skill}: missing --expect-org org pin` });
  }
  const org = [
    ...(pin.entry ? ['--mcp-server', pin.entry] : []),
    '--expect-org', pin.orgId,
    ...(pin.mcpConfig ? ['--mcp-config', pin.mcpConfig] : []),
  ];
  return new Promise((resolve) => {
    const child = spawn(process.execPath, [script, ...args, ...org], { stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
    let output = '';
    let errorOutput = '';
    const timer = setTimeout(() => child.kill(), timeoutMs);
    child.stdout.on('data', (chunk) => {
      if (output.length < 16 * 1024 * 1024) output += chunk.toString('utf8');
    });
    child.stderr.on('data', (chunk) => {
      if (errorOutput.length < 1024 * 1024) errorOutput += chunk.toString('utf8');
    });
    child.on('error', () => {
      clearTimeout(timer);
      resolve({ ok: false, dryRun: false, available: true, code: null, json: null, reason: `could not start ${skill}` });
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      const json = parseJsonTail(output) || parseJsonTail(errorOutput);
      const ok = code === 0 && json?.ok === true;
      resolve({ ok, dryRun: json?.dryRun === true, available: true, code: code ?? 1, json, reason: ok ? null : siblingReason(json, code) });
    });
  });
}

async function getOptional(client, apiPath, query) {
  try {
    const { body } = await client.request('GET', apiPath, query ? { query } : {});
    return body;
  } catch (error) {
    if (error?.status === 404) return null;
    throw error;
  }
}

function evaluationSchemaFields() {
  const template = readJson(path.join(__dirname, '..', '..', 'templates', 'genesys', 'evaluation-schema.json'));
  return Object.keys(template.jsonSchema.properties);
}

function trunkTransportIsTls(trunkSettings) {
  const properties = trunkSettings?.properties || {};
  for (const [key, entry] of Object.entries(properties)) {
    const instance = entry?.value?.instance;
    if (/transport|protocol|signaling/i.test(key) && String(instance).toUpperCase() === 'TLS') return true;
  }
  const servers = properties.trunk_transport_serverProxyList?.value?.instance;
  if (Array.isArray(servers) && servers.some((item) => /:5061\b/.test(String(item)))) return true;
  return false;
}

function checkDialInTrunk({ config, trunkSettings, add }) {
  const propertyValue = (key) => trunkSettings?.properties?.[key]?.value?.instance;
  const tls = trunkTransportIsTls(trunkSettings);
  add('trunk uses TLS', tls, tls ? 'TLS (required for OpenAI GPT-Live SRTP)' : 'Transport is not TLS: OpenAI GPT-Live requires TLS on port 5061 with SRTP. Update with dialin-setup or gc-telephony sip-trunk-update.');
  const host = String(config.openai?.dial_in?.inbound_host || '').toLowerCase();
  const identifier = String(propertyValue('trunk_sip_termination_uri') || '').toLowerCase();
  if (host) {
    const matches = Boolean(identifier) && host.split('.')[0] === identifier;
    add('trunk inbound SIP termination identifier', matches, matches ? `${identifier} matches config.openai.dial_in.inbound_host` : `The trunk's Inbound SIP Termination Identifier is "${identifier || 'empty'}", but config.openai.dial_in.inbound_host is ${host}; they must agree (GENESYS_SETUP.md, OpenAI dial-in).`);
  }
  const allowList = (Array.isArray(propertyValue('trunk_access_acl_allowList')) ? propertyValue('trunk_access_acl_allowList') : []).map((entry) => String(entry).trim());
  const missing = OPENAI_SIP_SOURCE_RANGES.filter((range) => !allowList.includes(range));
  add('trunk admits OpenAI SIP', missing.length === 0, missing.length ? `The trunk's inbound allow list lacks ${missing.join(', ')}; Genesys refuses GPT-Live calls from those OpenAI ranges (GENESYS_SETUP.md, OpenAI dial-in).` : `all ${OPENAI_SIP_SOURCE_RANGES.length} OpenAI SIP ranges are on the allow list`, missing.length === OPENAI_SIP_SOURCE_RANGES.length ? 'error' : 'warning');
  const digest = propertyValue('trunk_sip_authorization_enabled') === true;
  add('trunk inbound digest off', !digest, digest ? 'Inbound digest authorization is on, but GPT-Live sends a throwaway password per call: turn it off and rely on the allow list.' : 'inbound digest authorization is off (the allow list admits OpenAI)');
  const conversationHeader = propertyValue('trunk_sip_conversationHeader') === true;
  add('trunk sends conversation header', conversationHeader, conversationHeader ? 'trunk_sip_conversationHeader is on' : 'trunk_sip_conversationHeader is off: enable it via dialin-setup or gc-telephony sip-trunk-update.', 'warning');
  const dualRecording = propertyValue('trunk_recording_enabled') === true && propertyValue('trunk_recording_dualChannel') === true;
  add('trunk dual-channel recording', dualRecording, dualRecording ? 'trunk recording and dual-channel WAV capture are enabled' : 'trunk_recording_enabled / trunk_recording_dualChannel is off: audio judge and calibrated latency need dual-channel trunk WAVs.', 'warning');
}

async function checkDialInRouting({ config, genesys, client, add }) {
  let settings = null;
  try {
    settings = dialInSettings(config);
    add('dial-in target', true, `GPT-Live calls ${settings.number} at ${settings.providerUrl}`);
  } catch (error) {
    add('dial-in target', false, error.message);
  }
  const flowId = genesys.inbound_flow?.id;
  if (!flowId) {
    add('inbound flow', false, 'config.genesys.inbound_flow.id is not set (run dialin-setup, or gc-render --what inbound-flow then gc-architect flow-import)');
  } else {
    const flow = await getOptional(client, `/api/v2/flows/${encodeURIComponent(flowId)}`);
    const typeOk = String(flow?.type || '').toLowerCase() === 'inboundcall';
    add('inbound flow', Boolean(flow) && typeOk && Boolean(flow.publishedVersion), flow ? `${flow.name}: type ${flow.type}, ${flow.publishedVersion ? `published v${flow.publishedVersion.version ?? flow.publishedVersion.id ?? ''}` : 'NOT published'}` : 'not found');
  }
  const routeId = genesys.call_route?.id;
  if (!routeId) {
    add('call route', false, 'config.genesys.call_route.id is not set (map the dial-in number to the inbound flow with dialin-setup or gc-call-routing)');
    return;
  }
  const route = await getOptional(client, `/api/v2/architect/ivrs/${encodeURIComponent(routeId)}`);
  if (!route) {
    add('call route', false, 'not found');
    return;
  }
  const problems = [];
  const digits = (value) => String(value || '').replace(/\D/g, '');
  if (settings && !(route.dnis || []).some((dnis) => digits(dnis) === digits(settings.number))) problems.push(`does not list ${settings.number}`);
  if (flowId && route.openHoursFlow?.id !== flowId) problems.push('open hours do not go to the inbound UAT flow');
  if (route.scheduleGroup?.id) problems.push('has a schedule group, so closed or holiday hours could send test calls elsewhere');
  add('call route', problems.length === 0, `${route.name}: ${(route.dnis || []).length} number(s)${problems.length ? `; ${problems.join('; ')}` : `, ${settings?.number || 'the dial-in number'} goes to the inbound UAT flow`}`);
}

async function checkEvaluationStorage({ genesys, client, add }) {
  const mode = genesys.evaluation_store?.mode || 'api';
  if (mode === 'off') {
    add('evaluation storage', false, 'config.genesys.evaluation_store.mode is off: evaluations stay local only', 'warning');
    return;
  }
  if (mode !== 'api') {
    add('evaluation storage', false, `config.genesys.evaluation_store.mode is "${mode}" (unsupported): set it to "api" (direct via gc-conversation-schemas) or "off".`);
    return;
  }
  const schemaId = genesys.evaluation_schema?.id;
  if (!schemaId) {
    add('evaluation schema', false, 'config.genesys.evaluation_schema.id is not set (create it with dialin-setup or gc-conversation-schemas apply from the rendered evaluation-schema.json)');
    return;
  }
  const schema = await getOptional(client, `/api/v2/conversations/customattributes/schemas/${encodeURIComponent(schemaId)}`);
  if (!schema) {
    add('evaluation schema', false, 'not found');
    return;
  }
  const present = Object.keys(schema.jsonSchema?.properties || {});
  const missing = evaluationSchemaFields().filter((field) => !present.includes(field));
  const titleOk = !genesys.evaluation_schema.name || schema.jsonSchema?.title === genesys.evaluation_schema.name;
  const problems = [];
  if (schema.enabled === false) problems.push('disabled');
  if (missing.length) problems.push(`missing fields ${missing.join(', ')} (add them with gc-conversation-schemas add-fields or apply)`);
  if (!titleOk) problems.push(`title is "${schema.jsonSchema?.title}", config says "${genesys.evaluation_schema.name}"`);
  add('evaluation schema', problems.length === 0, problems.length ? problems.join('; ') : `${schema.jsonSchema?.title}: enabled, ${present.length} fields (mode api)`);
}

function checkSummary(checks) {
  const errors = checks.filter((check) => check.severity === 'error').length;
  return { ready: errors === 0, errors, warnings: checks.filter((check) => check.severity === 'warning').length, checks };
}

/** Validates every Genesys asset for an OpenAI GPT-Live dial-in suite. */
async function checkAssets({ voiceDir, client }) {
  const config = loadConfig(voiceDir);
  const genesys = config.genesys || {};
  const checks = [];
  const add = (item, ok, detail, severity = 'error') => checks.push({ item, ok, severity: ok ? 'ok' : severity, detail });

  const tester = testerOf(config);
  const judgeCfg = resolveJudgeConfig(config);
  const judgeModel = judgeCfg.primary_model || config?.openai?.judge?.primary_model || tester.listener_model || 'gpt-realtime-2.1-mini';
  add('AI caller & judge', Boolean(tester.dial_in), tester.dial_in
    ? `${tester.vendor_label}, caller ${tester.model} (dial-in), unified audio judge ${judgeModel}`
    : `${tester.vendor_label} ${tester.model} is not a GPT-Live dial-in model: switch with tester-set --vendor openai --model gpt-live-1.1`);

  if (genesys.trunk?.trunk_base_id) {
    const trunkSettings = await getOptional(client, `/api/v2/telephony/providers/edges/trunkbasesettings/${encodeURIComponent(genesys.trunk.trunk_base_id)}`);
    if (!trunkSettings) add('Voice UAT trunk', false, `trunk base ${genesys.trunk.trunk_base_id} not found`);
    else checkDialInTrunk({ config, trunkSettings, add });
  } else {
    add('Voice UAT trunk', false, 'config.genesys.trunk.trunk_base_id is not set: run dialin-setup so gc-check can verify the trunk admits OpenAI SIP', 'warning');
  }

  try {
    const numbers = numberBlock(config);
    add('caller id block', true, `${numbers.length} caller ids from ${numbers[0]} to ${numbers[numbers.length - 1]} tell dial-in calls apart`);
  } catch (error) {
    add('caller id block', false, error?.code === 'NUMBER_BLOCK' ? error.message : `${numberSettings(config).key} is invalid`);
  }

  await checkDialInRouting({ config, genesys, client, add });

  const botFlowId = genesys.bot_flow?.id;
  if (!botFlowId) add('bot flow', false, 'config.genesys.bot_flow.id is not set');
  else {
    const flow = await getOptional(client, `/api/v2/flows/${encodeURIComponent(botFlowId)}`);
    add('bot flow', Boolean(flow) && String(flow.type || '').toLowerCase() === 'bot' && Boolean(flow.publishedVersion), flow ? `${flow.name}: type ${flow.type}, ${flow.publishedVersion ? `published v${flow.publishedVersion.version ?? flow.publishedVersion.id ?? ''}` : 'NOT published'}` : 'not found');
  }

  if (genesys.queue?.id) {
    const queue = await getOptional(client, `/api/v2/routing/queues/${encodeURIComponent(genesys.queue.id)}`);
    add('escalation queue', Boolean(queue), queue ? queue.name : 'not found');
  }

  await checkEvaluationStorage({ genesys, client, add });
  return checkSummary(checks);
}

module.exports = {
  checkAssets,
  checkDialInRouting,
  checkDialInTrunk,
  checkEvaluationStorage,
  runSiblingCli,
  siblingReason,  // exported for the harness's test (edit 5)
  trunkTransportIsTls,
};
