'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { SafeError, scrubText } = require('./scrub');
const { readJsonIfExists, writeJson } = require('./suite');
const { siblingScriptPath } = require('./dependencies');
const { runSiblingCli } = require('./gc-ops');

const HARNESS_NAME = /^Voice UAT\b/;

// Dependency order: call route first (unroutes DID & removes inbound-flow consumer),
// then inbound flow -> bot flow, then evaluation schema, then site routing and BYOC trunk last.
const KIND_ORDER = [
  'call_route',
  'inbound_flow',
  'bot_flow',
  'evaluation_schema',
  'outbound_route',
  'number_plan',
  'trunk_base',
];

const LABELS = Object.freeze({
  call_route: 'Call route (dial-in number to the inbound UAT flow)',
  inbound_flow: 'Inbound call flow (dial-in)',
  bot_flow: 'Bot flow',
  evaluation_schema: 'Conversation schema',
  outbound_route: 'Site outbound route',
  number_plan: 'Site number plan',
  trunk_base: 'BYOC trunk',
});

const enc = encodeURIComponent;
const PATHS = Object.freeze({
  call_route: (id) => `/api/v2/architect/ivrs/${enc(id)}`,
  inbound_flow: (id) => `/api/v2/flows/${enc(id)}`,
  bot_flow: (id) => `/api/v2/flows/${enc(id)}`,
  evaluation_schema: (id) => `/api/v2/conversations/customattributes/schemas/${enc(id)}`,
  trunk_base: (id) => `/api/v2/telephony/providers/edges/trunkbasesettings/${enc(id)}`,
});

// Every supported Genesys delete delegates through the org-pinned sibling skill that owns
// backups, dependency/consumer checks, and confirmation guards.
const VIA = Object.freeze({
  call_route: 'gc-call-routing',
  inbound_flow: 'gc-architect',
  bot_flow: 'gc-architect',
  evaluation_schema: 'gc-conversation-schemas',
  outbound_route: 'gc-telephony',
  number_plan: 'gc-telephony',
  trunk_base: 'gc-telephony',
});

function voiceDirsFrom(workspace) {
  const root = path.join(workspace, '.ava-lifecycle');
  if (!fs.existsSync(root)) return [];
  return fs.readdirSync(root, { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && !entry.name.startsWith('_'))
    .map((entry) => ({ slug: entry.name, voiceDir: path.join(root, entry.name, 'voice-uat') }))
    .filter(({ voiceDir }) => fs.existsSync(path.join(voiceDir, 'config.json')));
}

/** Every voice-uat config to tear down: --slug a,b or --all (all slugs of the workspace). */
function collectTeardownEntries({ slugs, all, workspace }) {
  const available = voiceDirsFrom(workspace);
  const chosen = all ? available : available.filter(({ slug }) => slugs.includes(slug));
  const missing = all ? [] : slugs.filter((slug) => !available.some((entry) => entry.slug === slug));
  if (missing.length) throw new SafeError(`No voice-uat config for: ${missing.join(', ')}.`, 'NO_CONFIG');
  if (!chosen.length) throw new SafeError('No voice-uat config found. Pass --slug <s>[,<s2>] or --all.', 'NO_CONFIG');
  return chosen.map((entry) => ({ ...entry, config: JSON.parse(fs.readFileSync(path.join(entry.voiceDir, 'config.json'), 'utf8')) }));
}

const notOwned = (asset) => Boolean(asset) && (asset.reused === true || asset.created_by_skill === false);

/** Candidate steps from the configs (ids only; nothing is trusted until resolveTeardown reads it live). */
function teardownTargets(entries) {
  if (!entries.length) throw new SafeError('No voice-uat config to tear down.', 'NO_CONFIG');
  const orgIds = [...new Set(entries.map(({ config }) => config.genesys?.org_id).filter((id) => id && !String(id).startsWith('<')))];
  if (orgIds.length !== 1) throw new SafeError('teardown works on one org at a time: the selected configs name different (or no) org ids.', 'CONFIG_INVALID');
  const steps = new Map();
  const add = (slug, step) => {
    if (!step.id || String(step.id).startsWith('<')) return;
    const key = `${step.kind}:${step.id}`;
    if (steps.has(key)) steps.get(key).slugs.push(slug);
    else steps.set(key, { ...step, slugs: [slug] });
  };
  const keepAlways = [];
  for (const { slug, config } of entries) {
    const genesys = config.genesys || {};
    for (const kind of ['call_route', 'inbound_flow']) {
      const asset = genesys[kind];
      add(slug, { kind, id: asset?.id, expected: asset?.name, keepReason: notOwned(asset) ? 'reused, not created by this skill' : null });
    }
    if (genesys.call_route?.did_pool_id) {
      keepAlways.push({
        kind: 'did_pool',
        id: genesys.call_route.did_pool_id,
        name: config.openai?.dial_in?.number || null,
        reason: 'DID pools can hold other numbers: remove the dial-in number\'s pool in Telephony > DID Numbers if nothing else uses it',
      });
    }
    const bot = genesys.bot_flow;
    const botOwned = config.ava?.mode !== 'direct' && bot?.created_by_skill !== false && (bot?.created_by_skill === true || bot?.source === 'template');
    add(slug, { kind: 'bot_flow', id: bot?.id, expected: bot?.name, keepReason: botOwned ? null : 'production bot flow (direct mode or not imported by this skill)' });
    add(slug, { kind: 'evaluation_schema', id: genesys.evaluation_schema?.id, expected: genesys.evaluation_schema?.name, keepReason: notOwned(genesys.evaluation_schema) ? 'reused, not created by this skill' : null });

    for (const assets of [{ trunk: genesys.trunk, number_plan: genesys.number_plan }, ...Object.values(genesys.vendor_assets || {})]) {
      if (genesys.site?.id && assets?.number_plan?.classification) {
        add(slug, {
          kind: 'site_routing',
          id: `${genesys.site.id}|${assets.number_plan.classification}`,
          siteId: genesys.site.id,
          classification: assets.number_plan.classification,
          trunkBaseId: assets.trunk?.trunk_base_id || null,
        });
      }
      add(slug, { kind: 'trunk_base', id: assets?.trunk?.trunk_base_id, expected: assets?.trunk?.name, keepReason: notOwned(assets?.trunk) ? 'reused, not created by this skill' : null });
    }
    if (config.ava?.agent_id) keepAlways.push({ kind: 'ava', id: config.ava.agent_id, name: config.ava.name, reason: 'AVAs are never deleted by this skill' });
    if (config.ava?.test_copy?.agent_id) keepAlways.push({ kind: 'ava', id: config.ava.test_copy.agent_id, name: config.ava.test_copy.name, reason: 'AVAs are never deleted by this skill; remove the test copy in Genesys if it is no longer needed' });
    if (genesys.site?.id) keepAlways.push({ kind: 'site', id: genesys.site.id, name: genesys.site.name, reason: 'shared site: only Voice UAT routes and number plans are removed' });
    if (genesys.queue?.id) keepAlways.push({ kind: 'queue', id: genesys.queue.id, name: genesys.queue.name, reason: 'existing queue' });
  }
  const uniqueKeeps = [...new Map(keepAlways.map((item) => [`${item.kind}:${item.id}`, item])).values()];
  return {
    orgId: orgIds[0],
    mcpServer: entries.map(({ config }) => config.genesys?.mcp_server).find((value) => value && !String(value).startsWith('<')) || null,
    mcpConfig: entries.map(({ config }) => config.genesys?.mcp_config).find(Boolean) || null,
    steps: [...steps.values()],
    keepAlways: uniqueKeeps,
  };
}

// Architect answers 410 (architect.flow.deleted) for a deleted flow; everything else 404.
const GONE_STATUSES = new Set([404, 410]);

async function getOptional(client, apiPath, query) {
  try {
    return (await client.request('GET', apiPath, query ? { query } : {})).body;
  } catch (error) {
    if (GONE_STATUSES.has(error?.status)) return null;
    throw error;
  }
}

function liveName(kind, body) {
  if (!body) return null;
  if (kind === 'evaluation_schema') return body.name || body.jsonSchema?.title || null;
  return body.name || null;
}

const isGone = (body) => !body || body.state === 'deleted' || body.deleted === true;

async function resolveSiteRouting(client, step) {
  const rows = [];
  const base = { slugs: step.slugs, siteId: step.siteId, via: 'gc-telephony' };
  const routes = await getOptional(client, `/api/v2/telephony/providers/edges/sites/${enc(step.siteId)}/outboundroutes`, { pageSize: 100 });
  for (const route of routes?.entities || []) {
    const classes = route.classificationTypes || [];
    const trunks = route.externalTrunkBases || [];
    const touches = classes.includes(step.classification) || Boolean(step.trunkBaseId && trunks.some((trunk) => trunk.id === step.trunkBaseId));
    if (!touches || route.state === 'deleted') continue;
    const harnessOnly = HARNESS_NAME.test(route.name || '')
      && classes.every((name) => name === step.classification)
      && trunks.every((trunk) => trunk.id === step.trunkBaseId || HARNESS_NAME.test(trunk.name || ''));
    rows.push({ ...base, kind: 'outbound_route', id: route.id, name: route.name || null, decision: harnessOnly ? 'delete' : 'keep', reason: harnessOnly ? null : 'route also carries other classifications or trunks: remove the Voice UAT part by hand' });
  }
  const plansBody = await getOptional(client, `/api/v2/telephony/providers/edges/sites/${enc(step.siteId)}/numberplans`);
  const plans = Array.isArray(plansBody) ? plansBody : plansBody?.entities || [];
  for (const plan of plans.filter((item) => item.classification === step.classification && item.state !== 'deleted')) {
    const owned = HARNESS_NAME.test(plan.name || '');
    rows.push({ ...base, kind: 'number_plan', id: plan.id, name: plan.name || null, decision: owned ? 'delete' : 'keep', reason: owned ? null : `number plan "${plan.name}" is not a Voice UAT name` });
  }
  return rows;
}

/**
 * Reads every candidate live and decides: delete (exists, Voice UAT name, created by this skill),
 * already_gone, or keep (reused, production or a non-Voice UAT name).
 */
async function resolveTeardown(client, plan) {
  const resolved = [];
  for (const step of plan.steps) {
    if (step.kind === 'site_routing') {
      resolved.push(...await resolveSiteRouting(client, step));
      continue;
    }
    const body = await getOptional(client, PATHS[step.kind](step.id));
    const name = liveName(step.kind, body);
    const dnis = step.kind === 'call_route' && Array.isArray(body?.dnis) ? body.dnis.filter(Boolean) : [];
    const row = {
      kind: step.kind,
      id: step.id,
      name: name || step.expected || null,
      slugs: step.slugs,
      via: VIA[step.kind] || 'api',
      ...(dnis.length ? { dnis } : {}),
    };
    if (isGone(body)) {
      resolved.push({ ...row, decision: 'already_gone', reason: null });
      continue;
    }
    if (step.keepReason) {
      resolved.push({ ...row, decision: 'keep', reason: step.keepReason });
      continue;
    }
    if (!HARNESS_NAME.test(name || '')) {
      resolved.push({ ...row, decision: 'keep', reason: `live name "${name || '(none)'}" is not a Voice UAT name` });
      continue;
    }
    resolved.push({ ...row, decision: 'delete', reason: null });
  }
  return resolved
    .map((row, index) => ({ row, index }))
    .sort((left, right) => (KIND_ORDER.indexOf(left.row.kind) - KIND_ORDER.indexOf(right.row.kind)) || (left.index - right.index))
    .map(({ row }) => row);
}

/** Builds the org-pinned sibling CLI delete command (and pre-steps such as unroute-number for call routes). */
function siblingCommand(step, pin) {
  const org = [
    ...(pin?.entry ? ['--mcp-server', pin.entry] : []),
    '--expect-org', pin.orgId,
    ...(pin?.mcpConfig ? ['--mcp-config', pin.mcpConfig] : []),
  ];
  const confirmDelete = ['--confirm-apply', '--confirm-delete', '--confirm-high-impact'];

  if (step.kind === 'call_route') {
    const script = siblingScriptPath('gc-call-routing');
    const preCommands = (step.dnis || []).map((number) => ({
      skill: 'gc-call-routing',
      script,
      args: ['unroute-number', '--number', number, '--route-id', step.id, ...org, '--confirm-apply', '--confirm-high-impact'],
      cliArgs: ['unroute-number', '--number', number, '--route-id', step.id, '--confirm-apply', '--confirm-high-impact'],
    }));
    return {
      skill: 'gc-call-routing',
      script,
      args: ['delete-route', '--route-id', step.id, ...org, ...confirmDelete],
      cliArgs: ['delete-route', '--route-id', step.id, ...confirmDelete],
      ...(preCommands.length ? { preCommands } : {}),
    };
  }
  if (step.kind === 'inbound_flow' || step.kind === 'bot_flow') {
    const cliArgs = ['delete', '--resource', 'flow', '--id', step.id, ...confirmDelete];
    return {
      skill: 'gc-architect',
      script: siblingScriptPath('gc-architect'),
      args: [...cliArgs.slice(0, 5), ...org, ...confirmDelete],
      cliArgs,
    };
  }
  if (step.kind === 'evaluation_schema') {
    const cliArgs = ['delete', '--schema', step.id, '--allow-unstable', '--scan-saved', ...confirmDelete];
    return {
      skill: 'gc-conversation-schemas',
      script: siblingScriptPath('gc-conversation-schemas'),
      args: ['delete', '--schema', step.id, '--allow-unstable', '--scan-saved', ...org, ...confirmDelete],
      cliArgs,
    };
  }
  const resource = { outbound_route: 'outbound-route', number_plan: 'number-plan', trunk_base: 'trunk-base' }[step.kind];
  if (!resource) throw new SafeError(`No sibling skill handles ${step.kind}.`, 'TEARDOWN_INVALID');
  const baseArgs = ['delete', '--resource', resource, '--id', step.id, ...(step.siteId && resource !== 'trunk-base' ? ['--site-id', step.siteId] : [])];
  return {
    skill: 'gc-telephony',
    script: siblingScriptPath('gc-telephony'),
    args: [...baseArgs, ...org, ...confirmDelete],
    cliArgs: [...baseArgs, ...confirmDelete],
  };
}

/** Runs the sibling skill's own delete (with backups, consumer checks, read-back) and keeps only ok and a short reason. */
async function runSiblingDelete(step, pin, { runCli = runSiblingCli } = {}) {
  const spec = siblingCommand(step, pin);
  if (!fs.existsSync(spec.script)) {
    return { ok: false, detail: `${path.basename(spec.script)} is not installed next to this skill` };
  }
  for (const pre of spec.preCommands || []) {
    const preOutcome = await runCli(pre.skill, pre.cliArgs, pin);
    if (!preOutcome.ok || preOutcome.dryRun) {
      return { ok: false, detail: scrubText(`pre-delete unroute failed: ${preOutcome.reason || 'dry run'}`).slice(0, 240) };
    }
  }
  const outcome = await runCli(spec.skill, spec.cliArgs, pin);
  const ok = outcome.ok && !outcome.dryRun;
  return { ok, detail: ok ? null : scrubText(String(outcome.reason || 'sibling delete did not apply')).slice(0, 240) };
}

/** Deletes the resolved "delete" rows in dependency order. A failure is recorded and the rest continue. */
async function executeTeardown({ client, resolved, siblingDelete }) {
  const results = [];
  for (const row of resolved) {
    const summary = { kind: row.kind, id: row.id, name: row.name, slugs: row.slugs, via: row.via, ...(row.siteId ? { siteId: row.siteId } : {}) };
    if (row.decision !== 'delete') {
      results.push({ ...summary, result: row.decision === 'keep' ? 'kept' : row.decision, reason: row.reason || null });
      continue;
    }
    try {
      if (row.via === 'api') {
        if (!PATHS[row.kind]) throw new SafeError(`No guarded REST path for ${row.kind}.`, 'TEARDOWN_INVALID');
        await client.request('DELETE', PATHS[row.kind](row.id));
        results.push({ ...summary, result: 'deleted' });
      } else {
        const outcome = await siblingDelete(row);
        results.push({ ...summary, result: outcome.ok ? 'deleted' : 'failed', reason: outcome.detail || null });
      }
    } catch (error) {
      results.push({ ...summary, result: GONE_STATUSES.has(error?.status) ? 'already_gone' : 'failed', status: error?.status || null, code: error?.code || null });
    }
  }
  return results;
}

/** After teardown the logged objects must be gone (404, or a soft-deleted state). */
async function verifyTeardown(client, logged) {
  const rows = [];
  for (const item of logged.filter((entry) => ['deleted', 'already_gone'].includes(entry.result))) {
    let present;
    if (item.kind === 'outbound_route' || item.kind === 'number_plan') {
      const listPath = item.kind === 'outbound_route' ? 'outboundroutes' : 'numberplans';
      const body = await getOptional(client, `/api/v2/telephony/providers/edges/sites/${enc(item.siteId)}/${listPath}`, item.kind === 'outbound_route' ? { pageSize: 100 } : undefined);
      const list = Array.isArray(body) ? body : body?.entities || [];
      present = list.some((entry) => entry.id === item.id && entry.state !== 'deleted');
    } else if (item.kind === 'evaluation_schema') {
      const body = await getOptional(client, PATHS.evaluation_schema(item.id));
      present = Boolean(body) && body.deleted !== true && body.state !== 'deleted' && body.enabled !== false;
    } else if (PATHS[item.kind]) {
      present = !isGone(await getOptional(client, PATHS[item.kind](item.id)));
    } else {
      present = false;
    }
    rows.push({ kind: item.kind, id: item.id, name: item.name, gone: !present });
  }
  return { all_gone: rows.every((row) => row.gone), checked: rows.length, still_present: rows.filter((row) => !row.gone) };
}

/** Clears the ids of removed objects, so the next run re-provisions instead of reusing ghosts. */
function decommissionConfig(config, results, at) {
  const removed = new Set(results.filter((item) => ['deleted', 'already_gone'].includes(item.result)).map((item) => `${item.kind}:${item.id}`));
  const genesys = config.genesys || {};
  const clear = (asset, kind, key = 'id') => {
    if (asset?.[key] && removed.has(`${kind}:${asset[key]}`)) asset[key] = null;
  };
  for (const kind of ['call_route', 'inbound_flow', 'bot_flow']) clear(genesys[kind], kind);
  clear(genesys.evaluation_schema, 'evaluation_schema');
  for (const trunk of [genesys.trunk, ...Object.values(genesys.vendor_assets || {}).map((assets) => assets?.trunk)]) {
    if (trunk?.trunk_base_id && removed.has(`trunk_base:${trunk.trunk_base_id}`)) {
      trunk.trunk_base_id = null;
      trunk.verified = false;
    }
  }
  config.decommissioned = {
    at,
    removed: results.filter((item) => item.result === 'deleted').length,
    note: 'Genesys Voice UAT test assets were removed by teardown via sibling gc-* CLIs. Rounds, scorecards and reports are kept; run dialin-setup to re-provision.',
  };
  return config;
}

function writeTeardownLog(voiceDir, entry) {
  const logPath = path.join(voiceDir, 'teardown-log.json');
  const log = readJsonIfExists(logPath) || { runs: [] };
  log.runs.push(entry);
  writeJson(logPath, log);
  return logPath;
}

module.exports = {
  HARNESS_NAME,
  KIND_ORDER,
  LABELS,
  VIA,
  collectTeardownEntries,
  decommissionConfig,
  executeTeardown,
  resolveTeardown,
  runSiblingDelete,
  siblingCommand,
  teardownTargets,
  verifyTeardown,
  writeTeardownLog,
};
