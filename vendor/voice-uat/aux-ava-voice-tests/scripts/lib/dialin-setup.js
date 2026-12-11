'use strict';

// One command for the Genesys side of OpenAI GPT-Live dial-in. It reads what the org already has
// with the skill's pinned client, plans every asset (ok, reuse, create, update) and, with confirm,
// runs the sibling skills' own writes in dependency order, saving each id in config.json as soon
// as it exists so a rerun resumes where a failure stopped. The trunk's inbound address is derived
// from its termination identifier and the org's region, then confirmed with a TLS handshake.

const fs = require('node:fs');
const path = require('node:path');
const tls = require('node:tls');
const { OPENAI_SIP_SOURCE_RANGES } = require('./dial-in');
const { runSiblingCli, trunkTransportIsTls } = require('./gc-ops');
const { ALIASES } = require('./genesys/regions');
const { renderGenesysAssets } = require('./render');
const { SafeError, scrubText } = require('./scrub');
const { E164_PATTERN, loadConfig, readJson, writeJson } = require('./suite');
const { DIAL_IN_TRUNK_NAME } = require('./tester-config');
const vendors = require('./vendors');

const TRUNK_PATH = '/api/v2/telephony/providers/edges/trunkbasesettings';
const DID_POOL_PATH = '/api/v2/telephony/providers/edges/didpools';
const SITE_PATH = '/api/v2/telephony/providers/edges/sites';
const IVR_PATH = '/api/v2/architect/ivrs';
const DID_PATH = '/api/v2/telephony/providers/edges/dids';  // edit 8
const SCHEMA_PATH = '/api/v2/conversations/customattributes/schemas';
const FLOW_PATH = '/api/v2/flows';
const DEFAULT_DIAL_IN_NUMBER = '+442079460120';
const OPENAI_PLACEHOLDER_SIP_HOST = vendors.OPENAI_SIP_HOSTS?.global || 'sip.api.openai.com';
// Fictional Ofcom drama DIDs tried in order when the configured one is routed elsewhere.
const SPARE_DIAL_IN_NUMBERS = Object.freeze(Array.from({ length: 10 }, (_, index) => `+44207946012${index}`));
// Regions whose BYOC Cloud inbound domain is not <label>.byoc.<code>.genesys.cloud, or is unverified.
const BYOC_HOST_UNVERIFIED = new Set(['us_east_2', 'eusc_de_east_1', 'dev_use1_ai', 'test_use1_ai']);
const TERMINATION_LABEL = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
const HARNESS_NAME = /^Voice UAT\b/;
const APPLY = ['--confirm-apply', '--confirm-high-impact'];
const REQUIRED_TRUE = Object.freeze(['trunk_sip_conversationHeader', 'trunk_recording_enabled', 'trunk_recording_dualChannel']);
const OMIT_PLUS = Object.freeze([['trunk_outboundIdentity_callingAddress_omitPlusPrefix', '--omit-plus-calling'], ['trunk_outboundIdentity_calledAddress_omitPlusPrefix', '--omit-plus-called']]);

const configured = (value) => (typeof value === 'string' && value && !value.startsWith('<') ? value : null);
const digits = (value) => String(value || '').replace(/\D/g, '');

function byocRegionCode(regionKey) {
  if (BYOC_HOST_UNVERIFIED.has(regionKey)) return null;
  return Object.keys(ALIASES).find((alias) => /^[a-z]{2,4}\d$/.test(alias) && ALIASES[alias] === regionKey) || null;
}

/** BYOC Cloud inbound FQDN for a trunk's Inbound SIP Termination Identifier, or null when it cannot be derived. */
function inboundHostFor(terminationId, regionKey) {
  const code = byocRegionCode(regionKey);
  const label = String(terminationId || '').trim().toLowerCase();
  return code && TERMINATION_LABEL.test(label) ? `${label}.byoc.${code}.genesys.cloud` : null;
}

/** Termination identifiers are unique per region, so new trunks get one derived from the org id. */
function defaultTerminationId(orgId) {
  const hex = String(orgId || '').replace(/[^0-9a-f]/gi, '').slice(0, 8).toLowerCase();
  return `voiceuat${hex || 'openai'}`;
}

/** TLS handshake with certificate verification; reports reachability and the negotiated protocol only. */
function probeTls(host, port = 5061, timeoutMs = 6000) {
  return new Promise((resolve) => {
    const started = Date.now();
    let settled = false;
    let socket = null;
    const done = (result) => {
      if (settled) return;
      settled = true;
      if (socket) socket.destroy();
      resolve({ host, port, ms: Date.now() - started, ...result });
    };
    try {
      socket = tls.connect({ host, port, servername: host, timeout: timeoutMs }, () => done({ reachable: true, authorized: socket.authorized === true, protocol: socket.getProtocol() }));
      socket.on('timeout', () => done({ reachable: false, authorized: false, error: 'timeout' }));
      socket.on('error', (error) => done({ reachable: false, authorized: false, error: String(error?.code || error?.name || 'error').slice(0, 60) }));
    } catch (error) {
      done({ reachable: false, authorized: false, error: String(error?.code || error?.name || 'error').slice(0, 60) });
    }
  });
}

/** Runs a sibling skill pinned to the confirmed org (--mcp-server + --expect-org + optional --mcp-config). */
function runSibling(skill, args, pin, options = {}) {
  return runSiblingCli(skill, args, pin, options).then(({ ok, dryRun, json, reason }) => ({ ok, dryRun, json, reason }));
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

async function listEntities(client, apiPath, query = {}, maxPages = 10) {
  const entities = [];
  for (let page = 1; page <= maxPages; page += 1) {
    const { body } = await client.request('GET', apiPath, { query: { ...query, pageSize: 100, pageNumber: page } });
    entities.push(...(body?.entities || []));
    if (!body?.pageCount || page >= body.pageCount) break;
  }
  return entities;
}

async function listSchemas(client) {
  const { body } = await client.request('GET', SCHEMA_PATH);
  return body?.entities || [];
}

function trunkProperty(settings, key) {
  return settings?.properties?.[key]?.value?.instance;
}

/** What a trunk lacks for GPT-Live dial-in, as gc-telephony sip-trunk-update options. */
function trunkNeeds(settings, fallbackTerminationId) {
  const flags = [];
  const reasons = [];
  if (!trunkTransportIsTls(settings)) {
    flags.push('--transport', 'TLS');
    reasons.push('transport is not TLS');
  }
  const current = String(trunkProperty(settings, 'trunk_sip_termination_uri') || '').trim();
  if (!current) {
    flags.push('--termination-id', fallbackTerminationId);
    reasons.push('no Inbound SIP Termination Identifier');
  }
  const allowList = (Array.isArray(trunkProperty(settings, 'trunk_access_acl_allowList')) ? trunkProperty(settings, 'trunk_access_acl_allowList') : []).map((entry) => String(entry).trim()).filter(Boolean);
  const missing = OPENAI_SIP_SOURCE_RANGES.filter((range) => !allowList.includes(range));
  if (missing.length) {
    for (const range of [...allowList, ...missing]) flags.push('--allow-ip', range);
    reasons.push(`the allow list lacks ${missing.length} of OpenAI's ${OPENAI_SIP_SOURCE_RANGES.length} SIP ranges`);
  }
  if (trunkProperty(settings, 'trunk_sip_authorization_enabled') === true) {
    flags.push('--inbound-digest', 'false');
    reasons.push('inbound digest is on (GPT-Live sends a throwaway pair)');
  }
  for (const key of REQUIRED_TRUE) {
    if (trunkProperty(settings, key) === true) continue;
    flags.push('--set', `properties.${key}.value.instance=true`);
    reasons.push(`${key} is off`);
  }
  for (const [key, option] of OMIT_PLUS) {
    if (trunkProperty(settings, key) !== true) continue;
    flags.push(option, 'false');
    reasons.push(`${key} is on (caller ids would lose their +)`);
  }
  return { flags, reasons, terminationId: current || fallbackTerminationId };
}

function routeHolds(route, number) {
  return (route?.dnis || []).some((dnis) => digits(dnis) === digits(number));
}

function poolHolds(pool, number) {
  const start = String(pool?.startPhoneNumber || '');
  const end = String(pool?.endPhoneNumber || '');
  if (!E164_PATTERN.test(start) || !E164_PATTERN.test(end) || start.length !== number.length || end.length !== number.length) return false;
  return BigInt(start.slice(1)) <= BigInt(number.slice(1)) && BigInt(number.slice(1)) <= BigInt(end.slice(1));
}

function insideCallerBlock(config, number) {
  const first = String(config?.openai?.numbers?.first || '');
  const count = Number(config?.openai?.numbers?.count || 0);
  if (!E164_PATTERN.test(first) || !(count > 0) || !E164_PATTERN.test(number)) return false;
  const offset = BigInt(number.slice(1)) - BigInt(first.slice(1));
  return offset >= 0n && offset < BigInt(count);
}

async function routesHolding(client, number) {
  const { body } = await client.request('GET', IVR_PATH, { query: { dnis: number, pageSize: 25 } });
  const seen = (body?.entities || []).filter((route) => routeHolds(route, number));
  // Testing harness: a route in a division these credentials cannot see is missing above; the number's DID assignment is org-wide and names it (vendor/voice-uat/README.md, edit 8).
  let dids = [];
  try {
    const answer = await client.request('GET', DID_PATH, { query: { phoneNumber: number, pageSize: 25 } });
    dids = answer?.body?.entities || [];
  } catch {
    dids = [];
  }
  const hidden = dids
    .filter((did) => did?.ownerType === 'IVR_CONFIG' && did.owner?.id && digits(did.phoneNumber) === digits(number) && !seen.some((route) => route.id === did.owner.id))
    .map((did) => ({ id: did.owner.id, name: did.owner.name || null, dnis: [number], openHoursFlow: null, viaDid: true }));
  return [...seen, ...hidden];
}

async function findFlow(client, name, type) {
  if (!name) return null;
  const { body } = await client.request('GET', FLOW_PATH, { query: { name, type, pageSize: 25 } });
  return (body?.entities || []).find((flow) => String(flow.name || '').toLowerCase() === String(name).toLowerCase() && String(flow.type || '').toLowerCase() === type) || null;
}

function shortAvaName(config) {
  return String(config.ava?.name || config.ava?.slug || 'AVA').replace(/\s+AVA$/i, '').slice(0, 40);
}

function setPath(target, dotted, value) {
  const keys = dotted.split('.');
  let node = target;
  for (const key of keys.slice(0, -1)) {
    if (!node[key] || typeof node[key] !== 'object') node[key] = {};
    node = node[key];
  }
  node[keys[keys.length - 1]] = value;
}

function saveConfigValues(voiceDir, values) {
  const entries = Object.entries(values || {});
  if (!entries.length) return [];
  const configPath = path.join(voiceDir, 'config.json');
  const latest = readJson(configPath, 'config.json');
  for (const [dotted, value] of entries) setPath(latest, dotted, value);
  writeJson(configPath, latest);
  return entries.map(([dotted]) => dotted);
}

function commandLine(skill, args) {
  return `${skill} ${args.map((arg) => (/[\s"]/.test(arg) ? `"${arg.replace(/"/g, '\\"')}"` : arg)).join(' ')} <org flags>`;
}

async function waitFor(fn, { attempts, delayMs, sleep }) {
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    const found = await fn();
    if (found) return found;
    if (attempt < attempts) await sleep(delayMs);
  }
  return null;
}

// ---- planning ------------------------------------------------------------------------------

async function planTrunk({ client, config, org, terminationId, steps, notes }) {
  const genesys = config.genesys || {};
  const name = configured(genesys.trunk?.name) || DIAL_IN_TRUNK_NAME;
  const fallbackId = terminationId || defaultTerminationId(org.id);
  let trunkId = configured(genesys.trunk?.trunk_base_id);
  let via = 'config';
  let settings = trunkId ? await getOptional(client, `${TRUNK_PATH}/${encodeURIComponent(trunkId)}`) : null;
  if (trunkId && !settings) notes.push(`config.genesys.trunk.trunk_base_id ${trunkId} was not found; looking for "${name}" instead.`);
  if (!settings) {
    const match = (await listEntities(client, TRUNK_PATH, { name })).find((entry) => entry.name === name);
    if (match) {
      settings = await getOptional(client, `${TRUNK_PATH}/${encodeURIComponent(match.id)}`);
      trunkId = match.id;
      via = 'name';
    }
  }
  if (settings) {
    const needs = trunkNeeds(settings, fallbackId);
    if (terminationId && needs.terminationId !== terminationId) notes.push(`The trunk already has the termination identifier "${needs.terminationId}"; --termination-id is ignored.`);
    if (!settings.inboundSite?.id) notes.push('The trunk has no inbound site: set one with gc-telephony sip-trunk-update --inbound-site-id <siteId>.');
    steps.push({
      key: 'trunk',
      label: 'BYOC trunk (inbound from OpenAI)',
      action: needs.flags.length ? 'update' : via === 'config' ? 'ok' : 'reuse',
      name: settings.name || name,
      id: trunkId,
      detail: needs.flags.length ? needs.reasons.join('; ') : 'TLS, termination identifier, all OpenAI SIP ranges allowed, inbound digest off, conversation header and dual-channel recording on',
      sibling: needs.flags.length ? () => ({ skill: 'gc-telephony', args: ['sip-trunk-update', '--id', trunkId, ...needs.flags] }) : null,
      configValues: { 'genesys.trunk.trunk_base_id': trunkId, 'genesys.trunk.name': settings.name || name },
      verify: needs.flags.length ? async () => {
        const after = await getOptional(client, `${TRUNK_PATH}/${encodeURIComponent(trunkId)}`);
        const left = trunkNeeds(after, needs.terminationId);
        return left.flags.length ? `the trunk still reads back: ${left.reasons.join('; ')}` : null;
      } : null,
    });
    return needs.terminationId;
  }
  let siteId = configured(genesys.site?.id);
  let siteName = genesys.site?.name || null;
  if (!siteId) {
    const sites = await listEntities(client, SITE_PATH, {}, 3);
    if (sites.length === 1) {
      siteId = sites[0].id;
      siteName = sites[0].name;
      notes.push(`config.genesys.site is not set: the trunk's inbound site will be "${siteName}", the org's only site.`);
    } else {
      steps.push({
        key: 'trunk',
        label: 'BYOC trunk (inbound from OpenAI)',
        action: 'blocked',
        name,
        detail: `config.genesys.site.id is not set and the org has ${sites.length} sites (${sites.slice(0, 8).map((site) => site.name).join(', ')}); ask the user which site receives the test calls and set config.genesys.site.`,
      });
      return fallbackId;
    }
  }
  const args = [
    'sip-trunk-create', '--profile', 'byoc-carrier', '--name', name, '--transport', 'TLS',
    '--sip-server', `${OPENAI_PLACEHOLDER_SIP_HOST}:5061`, '--codec', 'audio/pcmu', '--codec', 'audio/pcma',
    '--inbound-site-id', siteId, '--termination-id', fallbackId,
    ...OPENAI_SIP_SOURCE_RANGES.flatMap((range) => ['--allow-ip', range]),
    '--inbound-digest', 'false', '--omit-plus-called', 'false', '--omit-plus-calling', 'false',
    ...REQUIRED_TRUE.flatMap((key) => ['--set', `properties.${key}.value.instance=true`]),
  ];
  steps.push({
    key: 'trunk',
    label: 'BYOC trunk (inbound from OpenAI)',
    action: 'create',
    name,
    detail: `TLS trunk "${name}" on site ${siteName || siteId}: termination identifier ${fallbackId}, OpenAI's ${OPENAI_SIP_SOURCE_RANGES.length} SIP ranges allowed, inbound digest off, conversation header and dual-channel recording on (its outbound SIP server is never used in dial-in mode)`,
    sibling: () => ({ skill: 'gc-telephony', args }),
    resolve: async () => {
      const match = (await listEntities(client, TRUNK_PATH, { name })).find((entry) => entry.name === name);
      return match ? { id: match.id, configValues: { 'genesys.trunk.trunk_base_id': match.id, 'genesys.trunk.name': name, 'genesys.trunk.created_by_skill': true, ...(configured(genesys.site?.id) ? {} : { 'genesys.site': { id: siteId, name: siteName } }) } } : null;
    },
  });
  return fallbackId;
}

async function planInboundHost({ config, region, terminationId, inboundHost, probe, steps }) {
  const host = String(inboundHost || '').trim().toLowerCase() || inboundHostFor(terminationId, region);
  if (!host) {
    steps.push({ key: 'inbound_host', label: 'Inbound SIP address GPT-Live dials', action: 'blocked', detail: `The BYOC Cloud inbound domain for region ${region} is not derived automatically: pass --inbound-host <termination id>.byoc.<region domain> (Genesys's BYOC Cloud article lists the domain).` });
    return null;
  }
  const result = await probe(host, 5061);
  const current = String(config.openai?.dial_in?.inbound_host || '').toLowerCase();
  const verdict = result.reachable && result.authorized
    ? `${host}:5061 answered TLS (${result.protocol || 'TLS'}, certificate valid)`
    : `${host}:5061 did not complete a verified TLS handshake from this PC (${result.error || 'certificate not trusted'}); GPT-Live dials it from OpenAI's network, so a firewall here can explain it. The smoke round proves the path.`;
  steps.push({
    key: 'inbound_host',
    label: 'Inbound SIP address GPT-Live dials',
    action: current === host && Number(config.openai?.dial_in?.port || 5061) === 5061 ? 'ok' : 'set',
    name: host,
    detail: verdict,
    probe: { reachable: result.reachable, authorized: result.authorized, protocol: result.protocol || null, ms: result.ms, ...(result.error ? { error: result.error } : {}) },
    configValues: { 'openai.dial_in.inbound_host': host, 'openai.dial_in.port': 5061 },
  });
  return host;
}

async function planNumberAndPool({ client, config, voiceDir, explicitNumber, inboundFlowId, steps, notes }) {
  const genesys = config.genesys || {};
  const routeId = configured(genesys.call_route?.id);
  let number = String(explicitNumber || config.openai?.dial_in?.number || DEFAULT_DIAL_IN_NUMBER).trim();
  if (!E164_PATTERN.test(number)) throw new SafeError('The dial-in number must be E.164 (for example +442079460120).', 'DIAL_IN_CONFIG');
  if (insideCallerBlock(config, number)) throw new SafeError('The dial-in number lies inside config.openai.numbers, the caller ids that tell dial-in calls apart. Pick a number outside that block (--number).', 'DIAL_IN_CONFIG');
  const ours = (route) => route.id === routeId || (inboundFlowId && route.openHoursFlow?.id === inboundFlowId)
    || (route.viaDid && Boolean(route.name) && route.name === configured(genesys.call_route?.name));  // edit 8: our own route, seen only by its DID
  let owners = await routesHolding(client, number);
  let foreign = owners.find((route) => !ours(route));
  if (foreign) {
    if (explicitNumber || routeId) {
      steps.push({ key: 'did_pool', label: 'Dial-in number and DID pool', action: 'blocked', name: number, detail: `${number} is already routed by "${foreign.name}" to ${foreign.openHoursFlow?.name || 'another flow'}; pick another fictional number with --number (moving it off that route is high impact).` });
      return { number, owners: [] };
    }
    const taken = number;
    let spare = null;
    for (const candidate of SPARE_DIAL_IN_NUMBERS) {
      if (candidate === taken || insideCallerBlock(config, candidate)) continue;
      const holders = await routesHolding(client, candidate);
      if (!holders.length) {
        spare = candidate;
        break;
      }
    }
    if (!spare) {
      steps.push({ key: 'did_pool', label: 'Dial-in number and DID pool', action: 'blocked', name: taken, detail: `${taken} and every spare fictional number from ${SPARE_DIAL_IN_NUMBERS[0]} to ${SPARE_DIAL_IN_NUMBERS[SPARE_DIAL_IN_NUMBERS.length - 1]} are routed already; pick one with --number.` });
      return { number: taken, owners: [] };
    }
    notes.push(`${taken} is routed by "${foreign.name}" (another suite's dial-in); this suite uses ${spare} instead.`);
    number = spare;
    owners = [];
    foreign = null;
  }
  const pools = await listEntities(client, DID_POOL_PATH);
  const configuredPoolId = configured(genesys.call_route?.did_pool_id);
  const pool = pools.find((entry) => entry.id === configuredPoolId && poolHolds(entry, number)) || pools.find((entry) => poolHolds(entry, number));
  const numberValues = { 'openai.dial_in.number': number };
  if (pool) {
    steps.push({
      key: 'did_pool',
      label: 'Dial-in number and DID pool',
      action: pool.id === configuredPoolId && number === config.openai?.dial_in?.number ? 'ok' : 'reuse',
      name: number,
      id: pool.id,
      detail: `${number} is in DID pool ${pool.startPhoneNumber}${pool.endPhoneNumber !== pool.startPhoneNumber ? `-${pool.endPhoneNumber}` : ''} (${pool.provider || 'provider unknown'})`,
      configValues: { ...numberValues, 'genesys.call_route.did_pool_id': pool.id },
    });
    return { number, owners };
  }
  const bodyFile = path.join(voiceDir, 'genesys', 'did-pool.json');
  steps.push({
    key: 'did_pool',
    label: 'Dial-in number and DID pool',
    action: 'create',
    name: number,
    detail: `a one-number DID pool for the fictional ${number} (provider PURE_CLOUD)`,
    prepare: () => {
      fs.mkdirSync(path.dirname(bodyFile), { recursive: true });
      writeJson(bodyFile, { name: `Voice UAT - OpenAI dial-in ${number}`, startPhoneNumber: number, endPhoneNumber: number, provider: 'PURE_CLOUD', description: 'Voice UAT - OpenAI dial-in (fictional test number)' });
    },
    sibling: () => ({ skill: 'gc-telephony', args: ['create', '--resource', 'did-pool', '--body', bodyFile] }),
    resolve: async () => {
      const created = (await listEntities(client, DID_POOL_PATH)).find((entry) => poolHolds(entry, number));
      return created ? { id: created.id, configValues: { ...numberValues, 'genesys.call_route.did_pool_id': created.id } } : null;
    },
  });
  return { number, owners };
}

async function planSchema({ client, config, voiceDir, steps }) {
  const genesys = config.genesys || {};
  const mode = genesys.evaluation_store?.mode || 'api';
  if (mode === 'off') return;
  const title = configured(genesys.evaluation_schema?.name) || 'Voice UAT Evaluation';
  const schemaId = configured(genesys.evaluation_schema?.id);
  const existing = schemaId ? await getOptional(client, `${SCHEMA_PATH}/${encodeURIComponent(schemaId)}`) : null;
  const byTitle = existing ? null : (await listSchemas(client)).find((schema) => schema.jsonSchema?.title === title && schema.enabled !== false);
  if (existing || byTitle) {
    const found = existing || byTitle;
    steps.push({ key: 'evaluation_schema', label: 'Evaluation schema', action: existing ? 'ok' : 'reuse', name: title, id: found.id, detail: `"${found.jsonSchema?.title || title}" ${found.enabled === false ? 'is DISABLED' : 'is enabled'} (mode api)`, configValues: { 'genesys.evaluation_schema.id': found.id } });
    return;
  }
  steps.push({
    key: 'evaluation_schema',
    label: 'Evaluation schema',
    action: 'create',
    name: title,
    detail: `"${title}", the conversation attribute schema each call's evaluation is saved under (mode api)`,
    prepare: () => renderReady(voiceDir, 'evaluation-schema'),
    sibling: (state) => ({ skill: 'gc-conversation-schemas', args: ['apply', '--file', state.files['evaluation-schema']] }),
    validate: (state) => ({ skill: 'gc-conversation-schemas', args: ['validate', '--file', state.files['evaluation-schema']] }),
    resolve: async () => {
      const created = (await listSchemas(client)).find((schema) => schema.jsonSchema?.title === title && schema.enabled !== false);
      return created ? { id: created.id, configValues: { 'genesys.evaluation_schema.id': created.id, 'genesys.evaluation_schema.name': title, 'genesys.evaluation_schema.created_by_skill': true } } : null;
    },
  });
}

/** Renders one target; returns its file or throws naming the config keys still missing. */
function renderReady(voiceDir, target) {
  const { results } = renderGenesysAssets(voiceDir, target);
  const result = results[0];
  if (!result.ready) throw new SafeError(`${target} cannot be rendered yet; set ${result.missing.join(', ')} in config.json or suite.json first.`, 'CONFIG_INCOMPLETE');
  return result.file;
}

async function planFlow({ client, config, voiceDir, key, type, target, label, steps, sleep }) {
  const genesys = config.genesys || {};
  const entry = genesys[key] || {};
  const name = configured(entry.name);
  const flowId = configured(entry.id);
  if (!name && !flowId) {
    steps.push({ key, label, action: 'blocked', detail: `config.genesys.${key}.name is empty.` });
    return;
  }
  const cloned = key === 'bot_flow' && entry.source === 'clone';
  const flow = flowId ? await getOptional(client, `${FLOW_PATH}/${encodeURIComponent(flowId)}`) : await findFlow(client, name, type);
  if (flow) {
    const typeOk = String(flow.type || '').toLowerCase() === type;
    const published = Boolean(flow.publishedVersion);
    const stampOwnedClone = cloned && config.ava?.mode !== 'direct' && entry.created_by_skill !== false && HARNESS_NAME.test(flow.name || '');
    steps.push({
      key,
      label,
      action: !typeOk || !published ? 'blocked' : flowId ? 'ok' : 'reuse',
      name: flow.name,
      id: flow.id,
      detail: !typeOk ? `"${flow.name}" is a ${flow.type} flow, not ${type}` : published ? `"${flow.name}" is published` : `"${flow.name}" is not published: publish it with gc-architect flow-action --action publish`,
      configValues: {
        [`genesys.${key}.id`]: flow.id,
        ...(stampOwnedClone ? { [`genesys.${key}.created_by_skill`]: true } : {}),
      },
    });
    return;
  }
  steps.push({
    key,
    label,
    action: 'create',
    name,
    detail: cloned ? `import the cloned production bot flow (${path.join('genesys', 'uat-bot.yaml')}) as "${name}"` : `render ${target} from config.json and import "${name}" (Archy publishes on import)`,
    prepare: () => {
      if (!cloned) return renderReady(voiceDir, target);
      const file = path.join(voiceDir, 'genesys', 'uat-bot.yaml');
      if (!fs.existsSync(file)) throw new SafeError('config.genesys.bot_flow.source is clone but genesys/uat-bot.yaml is missing: clone the production bot flow first (GENESYS_SETUP.md).', 'CONFIG_INCOMPLETE');
      return file;
    },
    sibling: (state) => ({ skill: 'gc-architect', args: ['flow-import', '--file', state.files[target], '--check-refs'] }),
    lint: (state) => ({ skill: 'gc-architect', args: ['flow-lint', '--file', state.files[target]] }),
    validate: (state) => (key === 'inbound_flow' && state.pending.has('bot_flow') ? null : { skill: 'gc-architect', args: ['flow-refs', '--file', state.files[target]] }),
    validateSkipReason: 'references are checked at apply time (--check-refs), once the bot flow exists',
    resolve: async () => {
      const created = await waitFor(() => findFlow(client, name, type), { attempts: 18, delayMs: 5000, sleep });
      // P0 fix: always stamp created_by_skill: true (including cloned bot flows) so teardown cleans them reliably.
      return created ? { id: created.id, configValues: { [`genesys.${key}.id`]: created.id, [`genesys.${key}.created_by_skill`]: true } } : null;
    },
  });
}

async function planRoute({ client, config, number, owners, inboundFlowId, steps, sleep }) {
  const genesys = config.genesys || {};
  const routeId = configured(genesys.call_route?.id);
  let route = routeId ? await getOptional(client, `${IVR_PATH}/${encodeURIComponent(routeId)}`) : null;
  if (!route) {
    // edit 9: our own route, seen only by its DID (not listed yet): read it by its id, never make a second
    const mine = owners.find((candidate) => candidate.viaDid && candidate.name && candidate.name === configured(genesys.call_route?.name));
    if (mine) route = (await getOptional(client, `${IVR_PATH}/${encodeURIComponent(mine.id)}`)) || mine;
  }
  if (!route) route = owners.find((candidate) => !inboundFlowId || candidate.openHoursFlow?.id === inboundFlowId) || null;
  const baseName = configured(genesys.call_route?.name) || `Voice UAT - ${shortAvaName(config)} dial-in`;
  let name = baseName;
  if (!route) {
    const sameName = (await listEntities(client, IVR_PATH, { name: baseName }, 2)).find((candidate) => candidate.name === baseName);
    if (sameName) {
      const perAva = `Voice UAT - ${shortAvaName(config)} dial-in`;
      name = baseName === perAva ? `${perAva} ${number.slice(-4)}` : perAva;
    }
  }
  const label = 'Call route (dial-in number to the inbound flow)';
  if (route) {
    const problems = [];
    if (!routeHolds(route, number)) problems.push(`does not list ${number}`);
    if (!inboundFlowId) problems.push('its open hours must move to the inbound UAT flow created above');
    else if (route.openHoursFlow?.id !== inboundFlowId) problems.push('open hours do not go to the inbound UAT flow');
    if (route.scheduleGroup?.id) {
      steps.push({ key: 'call_route', label, action: 'blocked', name: route.name, id: route.id, detail: `"${route.name}" has a schedule group, so closed or holiday hours could send test calls elsewhere; remove it (gc-call-routing update-route) or let dialin-setup create a new route by clearing config.genesys.call_route.id.` });
      return;
    }
    steps.push({
      key: 'call_route',
      label,
      action: problems.length ? 'update' : routeId ? 'ok' : 'reuse',
      name: route.name,
      id: route.id,
      detail: problems.length ? `"${route.name}" ${problems.join('; ')}` : `"${route.name}" sends ${number} to the inbound UAT flow at any hour`,
      sibling: problems.length ? (state) => ({ skill: 'gc-call-routing', args: ['route-number', '--number', number, '--flow-id', state.ids.inbound_flow || '<inbound flow id>', '--route-id', route.id] }) : null,
      validate: problems.length ? (state) => (state.ids.inbound_flow ? { skill: 'gc-call-routing', args: ['route-number', '--number', number, '--flow-id', state.ids.inbound_flow, '--route-id', route.id] } : null) : null,
      validateSkipReason: 'checked at apply time, once the inbound flow exists',
      configValues: { 'genesys.call_route.id': route.id, 'genesys.call_route.name': route.name },
      verify: problems.length ? async (state) => {
        const after = await getOptional(client, `${IVR_PATH}/${encodeURIComponent(route.id)}`);
        return routeHolds(after, number) && after?.openHoursFlow?.id === state.ids.inbound_flow ? null : 'the route does not read back with the number and the inbound flow';
      } : null,
    });
    return;
  }
  steps.push({
    key: 'call_route',
    label,
    action: 'create',
    name,
    detail: `"${name}": ${number} to the inbound UAT flow at any hour (no schedule group)`,
    sibling: (state) => ({ skill: 'gc-call-routing', args: ['create-route', '--name', name, '--flow-id', state.ids.inbound_flow || '<inbound flow id>', '--set-dnis', number] }),
    validate: (state) => (state.ids.inbound_flow ? { skill: 'gc-call-routing', args: ['create-route', '--name', name, '--flow-id', state.ids.inbound_flow, '--set-dnis', number] } : null),
    validateSkipReason: 'checked at apply time, once the inbound flow exists',
    resolve: async () => {
      const created = await waitFor(async () => (await routesHolding(client, number))[0], { attempts: 18, delayMs: 5000, sleep });  // edit 9
      return created ? { id: created.id, configValues: { 'genesys.call_route.id': created.id, 'genesys.call_route.name': created.name || name, 'genesys.call_route.created_by_skill': true } } : null;
    },
  });
}

async function planDialInSetup({ voiceDir, client, region, org, number = null, terminationId = null, inboundHost = null, probe = probeTls, sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms)) }) {
  const config = loadConfig(voiceDir);
  if (!vendors.testerOf(config).dial_in) throw new SafeError('dialin-setup is for OpenAI GPT-Live suites (dial-in mode): switch with tester-set --vendor openai --model gpt-live-1.1 first.', 'NOT_DIAL_IN');
  if (terminationId && !TERMINATION_LABEL.test(String(terminationId).toLowerCase())) throw new SafeError('--termination-id must be lowercase letters, digits and inner hyphens (one DNS label).', 'ARG_INVALID');
  const steps = [];
  const notes = [];
  const configuredInbound = configured(config.genesys?.inbound_flow?.id);
  const inboundFlowId = configuredInbound || (await findFlow(client, configured(config.genesys?.inbound_flow?.name), 'inboundcall'))?.id || null;
  const usedTerminationId = await planTrunk({ client, config, org, terminationId, steps, notes });
  await planInboundHost({ config, region, terminationId: usedTerminationId, inboundHost, probe, steps });
  const { number: dialNumber, owners } = await planNumberAndPool({ client, config, voiceDir, explicitNumber: number, inboundFlowId, steps, notes });
  await planSchema({ client, config, voiceDir, steps });
  await planFlow({ client, config, voiceDir, key: 'bot_flow', type: 'bot', target: 'bot-flow', label: 'UAT bot flow (calls the AVA)', steps, sleep });
  await planFlow({ client, config, voiceDir, key: 'inbound_flow', type: 'inboundcall', target: 'inbound-flow', label: 'Inbound UAT flow (answers GPT-Live)', steps, sleep });
  await planRoute({ client, config, number: dialNumber, owners, inboundFlowId, steps, sleep });
  if (!configured(config.genesys?.queue?.id)) notes.push('No escalation queue is set: escalations are announced ("Escalation reached") instead of transferred.');
  return { config, steps, notes, number: dialNumber };
}

function stepView(step) {
  return {
    step: step.key,
    label: step.label,
    action: step.action,
    ...(step.name ? { name: step.name } : {}),
    ...(step.id ? { id: step.id } : {}),
    detail: step.detail,
    ...(step.probe ? { probe: step.probe } : {}),
    ...(step.command ? { command: step.command } : {}),
    ...(step.validation ? { validation: step.validation } : {}),
    ...(step.result ? { result: step.result } : {}),
    ...(step.reason ? { reason: step.reason } : {}),
  };
}

function initialState(steps) {
  const ids = {};
  for (const step of steps) if (step.id) ids[step.key] = step.id;
  return { ids, files: {}, pending: new Set(steps.filter((step) => step.action === 'create').map((step) => step.key)) };
}

function prepareStep(step, state) {
  if (!step.prepare) return;
  const file = step.prepare();
  const target = { bot_flow: 'bot-flow', inbound_flow: 'inbound-flow', evaluation_schema: 'evaluation-schema' }[step.key];
  if (file && target) state.files[target] = file;
}

/** Dry run: the plan plus sibling dry runs and lints for every write that can be checked before it runs. */
async function validatePlan({ steps, pin, run = runSibling, skipValidate = false }) {
  const state = initialState(steps);
  for (const step of steps) {
    if (!['create', 'update'].includes(step.action)) continue;
    try {
      prepareStep(step, state);
    } catch (error) {
      step.action = 'blocked';
      step.detail = `${step.detail}. ${error?.message || 'cannot be prepared'}`;
      continue;
    }
    const write = step.sibling?.(state);
    if (write) step.command = commandLine(write.skill, [...write.args, ...APPLY]);
    if (skipValidate) continue;
    const checks = [];
    for (const builder of [step.lint, step.validate || (step.action === 'update' || step.key === 'trunk' || step.key === 'did_pool' ? step.sibling : null)]) {
      if (!builder) continue;
      const call = builder(state);
      if (!call) {
        checks.push({ check: 'deferred', ok: null, reason: step.validateSkipReason || 'checked at apply time' });
        continue;
      }
      const outcome = await run(call.skill, call.args, pin);
      checks.push({ check: `${call.skill} ${call.args[0]}`, ok: outcome.ok, ...(outcome.ok ? {} : { reason: outcome.reason }) });
    }
    if (checks.length) step.validation = checks;
  }
  return steps;
}

/** Apply: runs each write in order, resolves and saves its id, and stops at the first failure. */
async function applyPlan({ steps, voiceDir, pin, run = runSibling }) {
  const state = initialState(steps);
  const saved = [];
  // A blocked step needs the user first; writing the steps before it would leave a half-built path.
  const blocked = steps.find((step) => step.action === 'blocked');
  if (blocked) {
    blocked.result = 'blocked';
    return { steps, saved, stopped_at: blocked.key, ids: state.ids };
  }
  for (let index = 0; index < steps.length; index += 1) {
    const step = steps[index];
    if (!['create', 'update'].includes(step.action)) {
      saved.push(...saveConfigValues(voiceDir, step.configValues));
      step.result = step.action === 'set' ? 'saved' : 'kept';
      continue;
    }
    try {
      prepareStep(step, state);
      const write = step.sibling(state);
      step.command = commandLine(write.skill, [...write.args, ...APPLY]);
      const outcome = await run(write.skill, [...write.args, ...APPLY], pin);
      if (!outcome.ok || outcome.dryRun) {
        step.result = 'failed';
        step.reason = outcome.reason || 'the sibling skill did not apply the change';
        return { steps, saved, stopped_at: step.key, ids: state.ids };
      }
      if (step.resolve) {
        const resolved = await step.resolve(state);
        if (!resolved?.id) {
          step.result = 'failed';
          step.reason = 'applied, but the new object could not be found by name yet; run dialin-setup again in a minute to pick it up';
          return { steps, saved, stopped_at: step.key, ids: state.ids };
        }
        step.id = resolved.id;
        state.ids[step.key] = resolved.id;
        saved.push(...saveConfigValues(voiceDir, resolved.configValues));
      } else {
        saved.push(...saveConfigValues(voiceDir, step.configValues));
      }
      state.pending.delete(step.key);
      if (step.verify) {
        const problem = await step.verify(state);
        if (problem) {
          step.result = 'failed';
          step.reason = problem;
          return { steps, saved, stopped_at: step.key, ids: state.ids };
        }
      }
      step.result = step.action === 'create' ? 'created' : 'updated';
    } catch (error) {
      step.result = 'failed';
      step.reason = scrubText(error?.code === 'CONFIG_INCOMPLETE' ? error.message : `${error?.name || 'Error'}${error?.status ? ` (HTTP ${error.status})` : ''}`).slice(0, 300);
      return { steps, saved, stopped_at: step.key, ids: state.ids };
    }
  }
  return { steps, saved: [...new Set(saved)], stopped_at: null, ids: state.ids };
}

module.exports = {
  DEFAULT_DIAL_IN_NUMBER,
  DIAL_IN_TRUNK_NAME,
  SPARE_DIAL_IN_NUMBERS,
  applyPlan,
  byocRegionCode,
  defaultTerminationId,
  inboundHostFor,
  planDialInSetup,
  probeTls,
  routesHolding,  // exported for the harness's test (edit 8)
  runSibling,
  stepView,
  trunkNeeds,
  validatePlan,
};
