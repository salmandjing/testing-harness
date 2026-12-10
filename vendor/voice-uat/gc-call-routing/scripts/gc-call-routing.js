#!/usr/bin/env node
'use strict';

const fs = require('fs');
const path = require('path');

const { listHarnessEntries, resolveMcpCredentials } = require('./lib/mcp-credentials');
const { resolveTarget } = require('./lib/regions');
const { ApiError, GenesysClient, sanitizedValue } = require('./lib/genesys-client');
const {
  buildOperationIndex,
  classifySafety,
  confirmationsSatisfied,
  loadSubset,
  missingConfirmations,
  requiredConfirmations,
  validateAndBuild,
} = require('./lib/openapi-operations');
const {
  UUID,
  dnisEntries,
  evaluateScheduleGroupOpenNow,
  findIvrByNumber,
  flowRefId,
  indexIvrNumbers,
  isPublishedInboundFlow,
  normalizeE164,
  normalizeForMatch,
  routesWithoutNumbers,
} = require('./lib/routing-logic');

const BOOLEAN_FLAGS = new Set([
  'confirm-apply',
  'confirm-delete',
  'confirm-high-impact',
  'replace',
  'json',
  'include-empty',
  'skip-flow-check',
]);
const MAX_PAGES = 25;
const ORG_CONFIRMATION_REQUIRED = 'Confirm the org first: run whoami (add --mcp-server "<entry name>" when there are '
  + 'several AVA harness entries), show the org to the user and get their go-ahead, then pass '
  + '--expect-org <orgId> on this and every later command.';

const HELP = `Genesys Cloud call routing (gc-call-routing)

Maps inbound DIDs (phone numbers) to Architect inbound call flows through Call Routes
(Architect IVRs). Dry-run by default; writes need confirmation flags.

Usage: node gc-call-routing.js <command> [options]

Global options
  --credentials mcp|env       Credential source (default mcp)
  --mcp-config <path>         Alternative mcp.json (mcp source only)
  --mcp-server <name>         AVA harness entry when several exist
  --region <region>           Must match AVA_HABITAT
  --expect-org <orgId>        Required for every Genesys API command except whoami / harness-entries
  --backup-dir <path>         Backup folder (default: ./gc-call-routing-backups under cwd)
  --confirm-apply             Execute a write
  --confirm-delete            Also required for destructive operations
  --confirm-high-impact       Also required for high-impact operations

Start here
  harness-entries [--mcp-config <path>]
  whoami [--mcp-server <name>]

High-level routing
  list-routes [--name <fragment>] [--page-size n] [--json]
  routing-map [--json] [--include-empty]
  who-routes --number +E164
  route-number --number +E164 --flow <name|id> [--route <name|id>] [--closed-flow <name|id>]
             [--schedule-group <name|id>] [--division-id <uuid>]
  unroute-number --number +E164 [--route <name|id>]
  doctor

Call route CRUD
  get-route --route-id <uuid> | --route <name>
  create-route --name <text> --flow <name|id> [--body file.json] [--confirm-apply]
  update-route --route-id <uuid> [--flow ...] [--closed-flow ...] [--schedule-group ...]
               [--set-dnis +E164,...] [--body file.json] [--confirm-apply] [--confirm-high-impact]
  delete-route --route-id <uuid> [--confirm-apply --confirm-delete --confirm-high-impact]
  export-route --route-id <uuid> [--out file.json]
  import-route --body file.json [--confirm-apply]
  clone-route --route-id <uuid> --name <newName> [--confirm-apply]
  restore --backup <file.json> [--confirm-apply --confirm-high-impact]

Lookups
  list-dids [--phone-number +E164] [--owner-id <uuid>] [--page-size n]
  list-didpools [--name <fragment>]
  resolve-flow --name <text> | --flow-id <uuid>
  resolve-route --name <text> | --route-id <uuid>

Schedules (Architect)
  list-schedules [--name <fragment>]
  get-schedule --schedule-id <uuid>
  create-schedule --body file.json [--confirm-apply]
  update-schedule --schedule-id <uuid> [--body file.json] [--confirm-apply --confirm-high-impact]
  delete-schedule --schedule-id <uuid> [--confirm-apply --confirm-delete --confirm-high-impact]
  list-schedule-groups [--name <fragment>]
  get-schedule-group --schedule-group-id <uuid> | --schedule-group <name>
  create-schedule-group --body file.json [--confirm-apply]
  update-schedule-group --schedule-group-id <uuid> [--body file.json] [--confirm-apply --confirm-high-impact]
  delete-schedule-group --schedule-group-id <uuid> [--confirm-apply --confirm-delete --confirm-high-impact]
  schedule-open-now --schedule-group-id <uuid> | --schedule-group <name>
  list-emergency-groups [--name <fragment>]
  get-emergency-group --emergency-group-id <uuid>
  create-emergency-group --body file.json [--confirm-apply]
  update-emergency-group --emergency-group-id <uuid> [--body file.json] [--confirm-apply --confirm-high-impact]
  delete-emergency-group --emergency-group-id <uuid> [--confirm-apply --confirm-delete --confirm-high-impact]

Telephony context (read-only)
  list-sites [--name <fragment>]
  list-outbound-routes [--site-id <uuid>]
  list-trunks [--page-size n]

Escape hatch
  invoke --operation-id <allowlisted id> [--path-params file.json] [--query file.json] [--body file.json]

See references/SAFETY.md. Flow logic edits: gc-architect. SMS/message numbers: gc-messaging.
`;

function parseArgs(argv) {
  const command = argv[0] || 'help';
  const options = {};
  for (let index = 1; index < argv.length; index += 1) {
    const token = argv[index];
    if (!token.startsWith('--')) throw new Error(`Unexpected argument: ${token}`);
    const name = token.slice(2);
    if (BOOLEAN_FLAGS.has(name)) {
      options[name] = true;
      continue;
    }
    const value = argv[index + 1];
    if (value === undefined || value.startsWith('--')) throw new Error(`Missing value for --${name}`);
    options[name] = value;
    index += 1;
  }
  return { command, options };
}

function requireOption(options, name) {
  const value = options[name];
  if (value === undefined || value === null || String(value).trim() === '') {
    throw new Error(`Missing required option --${name}.`);
  }
  return value;
}

function requireUuid(value, name) {
  if (!UUID.test(String(value))) throw new Error(`${name} must be a UUID.`);
  return String(value);
}

function parseList(value, name) {
  const items = String(value).split(',').map((item) => item.trim()).filter(Boolean);
  if (!items.length) throw new Error(`${name} must contain at least one value.`);
  return [...new Set(items)];
}

function readJson(filePath, label) {
  const resolved = path.resolve(filePath);
  const stat = fs.statSync(resolved);
  if (!stat.isFile()) throw new Error(`${label} is not a file: ${resolved}`);
  if (stat.size > 5 * 1024 * 1024) throw new Error(`${label} exceeds 5 MiB.`);
  try {
    return JSON.parse(fs.readFileSync(resolved, 'utf8'));
  } catch (error) {
    if (error instanceof SyntaxError) throw new Error(`${label} is not valid JSON: ${resolved}`);
    throw error;
  }
}

function flagsFrom(options) {
  return {
    confirmApply: Boolean(options['confirm-apply']),
    confirmDelete: Boolean(options['confirm-delete']),
    confirmHighImpact: Boolean(options['confirm-high-impact']),
  };
}

function backupDir(options) {
  return path.resolve(String(options['backup-dir'] || path.join(process.cwd(), 'gc-call-routing-backups')));
}

function stamp() {
  return new Date().toISOString().replace(/[:.]/g, '-');
}

function writeBackupRecord(options, label, record) {
  const dir = backupDir(options);
  fs.mkdirSync(dir, { recursive: true });
  const safe = String(record?.name || record?.id || 'route').replace(/[^\w.-]+/g, '_').slice(0, 80);
  const filePath = path.join(dir, `${safe}.${label}.${stamp()}.json`);
  fs.writeFileSync(filePath, `${JSON.stringify(record, null, 2)}\n`);
  return filePath;
}

function summarizeRoute(ivr, flowsById = {}, groupsById = {}) {
  const openId = flowRefId(ivr.openHoursFlow);
  const closedId = flowRefId(ivr.closedHoursFlow);
  const groupId = flowRefId(ivr.scheduleGroup);
  return {
    id: ivr.id,
    name: ivr.name,
    division: ivr.division ? { id: ivr.division.id, name: ivr.division.name } : null,
    dnis: dnisEntries(ivr).map((d) => d.number),
    openHoursFlow: openId ? { id: openId, name: flowsById[openId]?.name || null } : null,
    closedHoursFlow: closedId ? { id: closedId, name: flowsById[closedId]?.name || null } : null,
    scheduleGroup: groupId ? { id: groupId, name: groupsById[groupId]?.name || null } : null,
    version: ivr.version ?? null,
  };
}

function createContext(options, dependencies = {}) {
  const credentialSource = options.credentials === 'env' ? 'env' : 'mcp';
  const credentials = (dependencies.resolveCredentials || resolveMcpCredentials)({
    configPath: options['mcp-config'],
    serverName: options['mcp-server'],
    source: credentialSource,
  });
  const region = (dependencies.resolveRegion || resolveTarget)(credentials, options.region);
  const Client = dependencies.Client || GenesysClient;
  return {
    credentials,
    credentialSource: credentials.serverKey === '<environment>' ? '<environment>' : credentials.serverKey,
    mcpConfig: credentials.configPath,
    region,
    client: dependencies.client || new Client({
      region,
      clientId: credentials.clientId,
      clientSecret: credentials.clientSecret,
    }),
  };
}

async function readOperation(spec, context, operationId, inputs = {}) {
  const request = validateAndBuild(spec, operationId, inputs);
  const response = await context.client.request(request.method, request.apiPath, {
    query: request.query,
    body: request.body,
  });
  return response.body;
}

async function fetchAllPages(spec, context, operationId, inputs = {}, maxPages = MAX_PAGES) {
  const entities = [];
  let pageNumber = 1;
  let truncated = false;
  for (;;) {
    const body = await readOperation(spec, context, operationId, {
      ...inputs,
      query: { ...(inputs.query || {}), pageSize: 100, pageNumber },
    });
    const page = body?.entities || [];
    entities.push(...page);
    const pageCount = Number(body?.pageCount) || 0;
    const morePages = pageCount ? pageNumber < pageCount : page.length >= 100;
    if (!morePages || page.length === 0) break;
    if (pageNumber >= maxPages) {
      truncated = true;
      break;
    }
    pageNumber += 1;
  }
  return { entities, truncated, pagesRead: pageNumber };
}

async function resolveIdentity(spec, context, options) {
  const org = await readOperation(spec, context, 'getOrganizationsMe');
  const identity = {
    org: { id: org?.id || null, name: org?.name ?? null, domain: org?.domain ?? null },
    region: context.region.key,
    apiBase: context.region.apiBase,
    credentialSource: context.credentialSource,
    mcpConfig: context.mcpConfig,
  };
  const expected = options['expect-org'];
  if (expected && String(expected) !== identity.org.id) {
    throw new Error(
      `Wrong org: credentials reach ${identity.org.id} (${identity.org.name}), `
      + `but --expect-org requires ${expected}.`,
    );
  }
  return identity;
}

function planFor(request, region, flags, extra = {}) {
  const safety = classifySafety(request);
  return {
    operationId: request.operationId,
    method: request.method,
    path: request.apiPath,
    region: region.key,
    query: sanitizedValue(request.query),
    body: sanitizedValue(request.body),
    safety,
    requiredConfirmations: requiredConfirmations(safety),
    confirmed: confirmationsSatisfied(safety, flags),
    ...extra,
  };
}

async function executeRequest(spec, context, operationId, inputs, flags, extra = {}) {
  const request = validateAndBuild(spec, operationId, inputs);
  const plan = planFor(request, context.region, flags, extra);
  if (plan.safety.write && !plan.confirmed) {
    return {
      ok: true,
      dryRun: true,
      plan,
      missingConfirmations: missingConfirmations(plan.safety, flags),
    };
  }
  const response = await context.client.request(request.method, request.apiPath, {
    query: request.query,
    body: request.body,
  });
  return {
    ok: true,
    dryRun: false,
    plan,
    response: sanitizedValue(response.body, context.client.secrets),
    contextId: response.contextId || null,
  };
}

async function getRoute(spec, context, routeId) {
  const body = await readOperation(spec, context, 'getArchitectIvr', { pathParams: { ivrId: routeId } });
  if (!body?.id) throw new Error(`Call route ${routeId} did not return a valid record.`);
  return body;
}

async function resolveRouteByName(spec, context, name) {
  const { entities } = await fetchAllPages(spec, context, 'getArchitectIvrs', { query: { name } });
  const exact = entities.filter((item) => String(item.name || '').toLowerCase() === name.toLowerCase());
  if (exact.length !== 1) {
    const error = new Error(exact.length ? `Ambiguous route name: ${name}` : `No route named: ${name}`);
    error.problems = [{ name, candidates: entities.slice(0, 10).map((e) => ({ id: e.id, name: e.name })) }];
    throw error;
  }
  return getRoute(spec, context, exact[0].id);
}

async function resolveRouteRef(spec, context, options) {
  if (options['route-id']) return getRoute(spec, context, requireUuid(options['route-id'], 'route-id'));
  if (options.route) return resolveRouteByName(spec, context, options.route);
  return null;
}

async function resolveFlowRef(spec, context, options, label = 'flow') {
  const idKey = label === 'flow' ? 'flow-id' : `${label}-id`;
  const nameKey = label === 'flow' ? 'flow' : label;
  if (options[idKey]) {
    const flow = await readOperation(spec, context, 'getFlow', { pathParams: { flowId: options[idKey] } });
    return assertInboundPublished(flow, options['skip-flow-check']);
  }
  const name = options[nameKey];
  if (!name) throw new Error(`Missing --${nameKey} or --${idKey}.`);
  const { entities } = await fetchAllPages(spec, context, 'getFlows', { query: { name, type: ['inboundcall'] } });
  const exact = entities.filter((item) => String(item.name || '').toLowerCase() === name.toLowerCase());
  if (exact.length !== 1) {
    const error = new Error(exact.length ? `Ambiguous flow name: ${name}` : `No inbound flow named: ${name}`);
    error.problems = [{ name, candidates: entities.slice(0, 10).map((e) => ({ id: e.id, name: e.name, type: e.type })) }];
    throw error;
  }
  const flow = await readOperation(spec, context, 'getFlow', { pathParams: { flowId: exact[0].id } });
  return assertInboundPublished(flow, options['skip-flow-check']);
}

function assertInboundPublished(flow, skip = false) {
  if (skip) return flow;
  if (String(flow?.type || '').toLowerCase() !== 'inboundcall') {
    throw new Error(`Flow ${flow?.id} (${flow?.name}) is type ${flow?.type}; call routes require inboundcall.`);
  }
  if (!isPublishedInboundFlow(flow)) {
    throw new Error(`Flow ${flow?.id} (${flow?.name}) is not published; refuse to route traffic to it.`);
  }
  return flow;
}

async function loadAllRoutes(spec, context) {
  return fetchAllPages(spec, context, 'getArchitectIvrs', {});
}

/** List IVRs with DNIS merged from telephony DID ownership (list IVRs often omit dnis). */
async function loadRoutesWithDnis(spec, context) {
  const { entities, truncated } = await loadAllRoutes(spec, context);
  const { byOwner, numberOwners, truncated: didTruncated } = await loadDidRoutingIndex(spec, context);
  const merged = entities.map((ivr) => {
    const fromDid = byOwner.get(ivr.id) || [];
    const fromIvr = dnisEntries(ivr).map((d) => d.number);
    const numbers = [...new Set([...fromIvr, ...fromDid])];
    return {
      ...ivr,
      dnis: numbers.map((number) => ({ number, type: 'E164' })),
    };
  });
  return {
    entities: merged,
    truncated: truncated || didTruncated,
    byOwner,
    numberOwners,
  };
}

/** Inbound numbers on list IVRs are often omitted; index DIDs by IVR owner id. */
async function loadDidRoutingIndex(spec, context) {
  const { entities, truncated } = await fetchAllPages(spec, context, 'getTelephonyProvidersEdgesDids', {});
  const byOwner = new Map();
  const numberOwners = new Map();
  for (const did of entities) {
    const ownerId = did.owner?.id;
    const ownerType = String(did.ownerType || '').toUpperCase();
    if (!ownerId || !ownerType.includes('IVR')) continue;
    const list = byOwner.get(ownerId) || [];
    list.push(did.phoneNumber);
    byOwner.set(ownerId, list);
    const norm = normalizeE164(did.phoneNumber);
    const key = norm.valid ? norm.e164 : did.phoneNumber;
    const owners = numberOwners.get(key) || [];
    owners.push({ ownerId, ownerType, didId: did.id, raw: did.phoneNumber });
    numberOwners.set(key, owners);
  }
  return { byOwner, numberOwners, truncated };
}

function attachDnisFromIndex(routeSummaries, byOwner) {
  return routeSummaries.map((row) => ({
    ...row,
    dnis: byOwner.get(row.id) || row.dnis || [],
  }));
}

async function loadFlowIndex(spec, context, ivrs) {
  const ids = new Set();
  for (const ivr of ivrs) {
    [flowRefId(ivr.openHoursFlow), flowRefId(ivr.closedHoursFlow), flowRefId(ivr.holidayHoursFlow)]
      .filter(Boolean).forEach((id) => ids.add(id));
  }
  const flowsById = {};
  for (const id of ids) {
    try {
      flowsById[id] = await readOperation(spec, context, 'getFlow', { pathParams: { flowId: id } });
    } catch (error) {
      flowsById[id] = { id, name: null, missing: true, error: error.message };
    }
  }
  return flowsById;
}

function mergeIvr(current, patch) {
  const next = { ...current, ...patch };
  next.version = current.version;
  // GET returns null for unset references; the IVR PUT schema rejects null, and omitting a field clears it.
  for (const key of Object.keys(next)) {
    if (next[key] === null || next[key] === undefined) delete next[key];
  }
  return next;
}

function stripUndefined(object) {
  const output = { ...object };
  for (const key of Object.keys(output)) {
    if (output[key] === undefined) delete output[key];
  }
  return output;
}

async function homeDivision(spec, context) {
  const home = await readOperation(spec, context, 'getAuthorizationDivisionsHome');
  if (!home?.id) throw new Error('Could not resolve the home division.');
  return { id: home.id, name: home.name };
}

function buildDnisList(current, numbers) {
  const existing = dnisEntries(current);
  const out = [...existing];
  for (const number of numbers) {
    const norm = normalizeE164(number);
    if (!norm.valid) throw new Error(`Invalid E.164: ${number}`);
    if (out.some((entry) => normalizeForMatch(entry.number, norm.e164))) continue;
    out.push({ number: norm.e164 });
  }
  return out.map((entry) => entry.number);
}

function removeDnis(current, number) {
  const norm = normalizeE164(number);
  return dnisEntries(current).filter((entry) => !normalizeForMatch(entry.number, norm.valid ? norm.e164 : number))
    .map((entry) => entry.number);
}

async function routeNumber(spec, context, options, flags) {
  const norm = normalizeE164(requireOption(options, 'number'));
  if (!norm.valid) throw new Error(norm.reason || 'Invalid number');
  const flow = await resolveFlowRef(spec, context, options);
  let route = null;
  if (options['route-id'] || options.route) route = await resolveRouteRef(spec, context, options);
  const allRoutes = (await loadRoutesWithDnis(spec, context)).entities;
  const conflicts = findIvrByNumber(allRoutes, norm.e164).filter((hit) => !route || hit.ivrId !== route.id);

  let closedFlow = null;
  if (options['closed-flow'] || options['closed-flow-id']) {
    closedFlow = await resolveFlowRef(spec, context, {
      'closed-flow': options['closed-flow'],
      'closed-flow-id': options['closed-flow-id'],
    }, 'closed-flow');
  }
  let scheduleGroup = null;
  if (options['schedule-group'] || options['schedule-group-id']) {
    scheduleGroup = await resolveScheduleGroupRef(spec, context, options);
  }

  const planBody = {
    number: norm.e164,
    targetRoute: route ? { id: route.id, name: route.name } : { create: true, name: options.route || `${flow.name} (${norm.e164})` },
    openHoursFlow: { id: flow.id, name: flow.name },
    closedHoursFlow: closedFlow ? { id: closedFlow.id, name: closedFlow.name } : null,
    scheduleGroup: scheduleGroup ? { id: scheduleGroup.id, name: scheduleGroup.name } : null,
    conflicts,
  };

  if (!flags.confirmApply) {
    return {
      ok: true,
      dryRun: true,
      plan: planBody,
      steps: route
        ? ['Backup route', conflicts.length ? 'Remove number from conflicting route(s)' : null, 'Add DNIS to target route', 'Verify read-back']
        : ['Create call route', 'Assign DNIS', 'Verify read-back'],
      missingConfirmations: missingConfirmations({ write: true, destructive: false, highImpact: Boolean(route || conflicts.length) }, flags),
    };
  }
  if ((route || conflicts.length) && !flags.confirmHighImpact) {
    return {
      ok: false,
      dryRun: true,
      plan: planBody,
      error: 'Changing an existing call route is high impact: nothing was applied.',
      missingConfirmations: missingConfirmations({ write: true, destructive: false, highImpact: true }, flags),
    };
  }
  const requireApplied = (result, what) => {
    if (result?.dryRun) throw new Error(`${what} was not applied (missing ${(result.missingConfirmations || []).join(', ') || 'confirmations'}).`);
    return result;
  };

  const backups = [];
  let target = route;
  if (!target) {
    const division = options['division-id']
      ? { id: options['division-id'] }
      : await homeDivision(spec, context);
    const createBody = stripUndefined({
      name: options.route || `${flow.name} (${norm.e164})`,
      division,
      openHoursFlow: { id: flow.id },
      closedHoursFlow: closedFlow ? { id: closedFlow.id } : undefined,
      scheduleGroup: scheduleGroup ? { id: scheduleGroup.id } : undefined,
      dnis: [norm.e164],
    });
    const created = requireApplied(await executeRequest(spec, context, 'postArchitectIvrs', { body: createBody }, flags), 'Creating the call route');
    target = created.response;
    backups.push({ action: 'create', route: target });
  } else {
    backups.push(writeBackupRecord(options, 'pre-route-number', target));
    for (const hit of conflicts) {
      const other = await getRoute(spec, context, hit.ivrId);
      backups.push(writeBackupRecord(options, 'pre-unroute-conflict', other));
      const cleaned = mergeIvr(other, { dnis: removeDnis(other, norm.e164) });
      await executeRequest(spec, context, 'putArchitectIvr', {
        pathParams: { ivrId: other.id },
        body: cleaned,
      }, { confirmApply: true, confirmHighImpact: true, confirmDelete: false });
    }
    const merged = mergeIvr(target, {
      openHoursFlow: { id: flow.id },
      closedHoursFlow: closedFlow ? { id: closedFlow.id } : target.closedHoursFlow,
      scheduleGroup: scheduleGroup ? { id: scheduleGroup.id } : target.scheduleGroup,
      dnis: buildDnisList(target, [norm.e164]),
    });
    requireApplied(await executeRequest(spec, context, 'putArchitectIvr', {
      pathParams: { ivrId: target.id },
      body: merged,
    }, flags), 'Updating the call route');
    target = await getRoute(spec, context, target.id);
  }

  const verify = dnisEntries(target).some((d) => normalizeForMatch(d.number, norm.e164));
  return {
    ok: true,
    dryRun: false,
    plan: planBody,
    backups,
    verification: { dnisPresent: verify, routeId: target.id, routeName: target.name },
  };
}

async function resolveScheduleGroupRef(spec, context, options) {
  if (options['schedule-group-id']) {
    return readOperation(spec, context, 'getArchitectSchedulegroup', {
      pathParams: { scheduleGroupId: options['schedule-group-id'] },
    });
  }
  const name = requireOption(options, 'schedule-group');
  const { entities } = await fetchAllPages(spec, context, 'getArchitectSchedulegroups', { query: { name } });
  const exact = entities.filter((item) => String(item.name || '').toLowerCase() === name.toLowerCase());
  if (exact.length !== 1) throw new Error(exact.length ? `Ambiguous schedule group: ${name}` : `No schedule group: ${name}`);
  return readOperation(spec, context, 'getArchitectSchedulegroup', { pathParams: { scheduleGroupId: exact[0].id } });
}

async function whoRoutes(spec, context, options) {
  const norm = normalizeE164(requireOption(options, 'number'));
  if (!norm.valid) throw new Error(norm.reason || 'Invalid number');
  const didList = await readOperation(spec, context, 'getTelephonyProvidersEdgesDids', {
    query: { phoneNumber: norm.e164, pageSize: 25 },
  });
  const did = (didList?.entities || [])[0] || null;
  const { entities: routes, numberOwners } = await loadRoutesWithDnis(spec, context);
  const ivrHits = findIvrByNumber(routes, norm.e164);
  const ownerHits = numberOwners.get(norm.e164) || [];
  let owner = null;
  if (did?.owner?.id) {
    owner = { type: did.ownerType || did.owner?.type || 'unknown', id: did.owner.id };
    if (String(did.ownerType || '').toUpperCase().includes('IVR')) {
      try {
        owner.route = summarizeRoute(await getRoute(spec, context, did.owner.id));
      } catch { /* ignore */ }
    }
  }
  return {
    ok: true,
    dryRun: false,
    number: norm.e164,
    did: did ? {
      id: did.id,
      phoneNumber: did.phoneNumber,
      ownerType: did.ownerType,
      ownerId: did.owner?.id || null,
      didPool: did.didPool?.name || null,
    } : null,
    ivrReferences: ivrHits,
    didOwnerHits: ownerHits,
    owner,
  };
}

async function routingMap(spec, context, options) {
  const { entities, truncated } = await loadAllRoutes(spec, context);
  const flowsById = await loadFlowIndex(spec, context, entities);
  const groups = (await fetchAllPages(spec, context, 'getArchitectSchedulegroups', {})).entities;
  const groupsById = Object.fromEntries(groups.map((g) => [g.id, g]));
  const { byOwner, numberOwners, truncated: didTruncated } = await loadDidRoutingIndex(spec, context);
  const duplicateNumbers = [...numberOwners.entries()]
    .filter(([, owners]) => new Set(owners.map((o) => o.ownerId)).size > 1)
    .map(([number, owners]) => ({ number, owners }));
  let rows = attachDnisFromIndex(entities.map((ivr) => summarizeRoute(ivr, flowsById, groupsById)), byOwner);
  if (!options['include-empty']) rows = rows.filter((row) => row.dnis.length);
  return {
    ok: true,
    dryRun: false,
    truncated: truncated || didTruncated,
    duplicateNumbers: duplicateNumbers.slice(0, 50),
    routes: rows,
    total: rows.length,
  };
}

async function doctor(spec, context) {
  const { entities: routes, truncated } = await loadAllRoutes(spec, context);
  const flowsById = await loadFlowIndex(spec, context, routes);
  const { byOwner, numberOwners, truncated: didTruncated } = await loadDidRoutingIndex(spec, context);
  const { duplicates } = indexIvrNumbers(routes);
  const duplicateNumbers = [...numberOwners.entries()]
    .filter(([, owners]) => new Set(owners.map((o) => o.ownerId)).size > 1)
    .map(([number, owners]) => ({ number, owners }));
  const empty = attachDnisFromIndex(routes.map((r) => ({ id: r.id, name: r.name, dnis: dnisEntries(r).map((d) => d.number) })), byOwner)
    .filter((r) => !r.dnis.length);
  const flowProblems = [];
  for (const ivr of routes) {
    for (const [label, ref] of [
      ['openHoursFlow', ivr.openHoursFlow],
      ['closedHoursFlow', ivr.closedHoursFlow],
      ['holidayHoursFlow', ivr.holidayHoursFlow],
    ]) {
      const id = flowRefId(ref);
      if (!id) continue;
      const flow = flowsById[id];
      if (!flow || flow.missing) {
        flowProblems.push({ routeId: ivr.id, routeName: ivr.name, field: label, flowId: id, issue: 'missing' });
      } else if (String(flow.type).toLowerCase() !== 'inboundcall') {
        flowProblems.push({ routeId: ivr.id, routeName: ivr.name, field: label, flowId: id, issue: 'wrong-type', type: flow.type });
      } else if (!isPublishedInboundFlow(flow)) {
        flowProblems.push({ routeId: ivr.id, routeName: ivr.name, field: label, flowId: id, issue: 'not-published' });
      }
    }
  }
  let unroutedPool = [];
  try {
    const poolDids = await readOperation(spec, context, 'getTelephonyProvidersEdgesDidpoolsDids', {
      query: { pageSize: 100, pageNumber: 1, type: 'UNASSIGNED' },
    });
    unroutedPool = (poolDids?.entities || []).filter((d) => !d.owner?.id).slice(0, 50);
  } catch (error) {
    unroutedPool = [{ error: 'did-pool-listing-unavailable', message: error.message }];
  }

  return {
    ok: true,
    dryRun: false,
    truncated: truncated || didTruncated,
    findings: {
      duplicateDnisAcrossRoutes: duplicates,
      duplicateNumbersAcrossOwners: duplicateNumbers,
      routesWithNoNumbers: empty.slice(0, 100),
      flowProblems: flowProblems.slice(0, 200),
      didPoolSamplesWithoutOwner: unroutedPool.map((d) => ({ id: d.id, number: d.phoneNumber })),
    },
    summary: {
      routeCount: routes.length,
      duplicateDnis: duplicates.length,
      emptyRoutes: empty.length,
      flowProblems: flowProblems.length,
    },
  };
}

async function runCommand(command, options, dependencies = {}) {
  const spec = dependencies.spec || loadSubset();
  if (command === 'help') return { ok: true, text: `${HELP}\n` };
  if (command === 'spec-info') {
    const metadataPath = path.resolve(__dirname, '..', 'references', 'openapi', 'metadata.json');
    const metadata = fs.existsSync(metadataPath) ? JSON.parse(fs.readFileSync(metadataPath, 'utf8')) : null;
    const index = buildOperationIndex(spec);
    return {
      ok: true,
      operations: [...index.keys()].sort(),
      operationCount: index.size,
      metadata: metadata ? { fetchedAt: metadata.fetchedAt, subset: metadata.subset, full: metadata.full } : null,
    };
  }
  if (command === 'harness-entries') {
    const listing = (dependencies.listHarnessEntries || listHarnessEntries)({ configPath: options['mcp-config'] });
    return { ok: true, mcpConfig: listing.configPath, entries: listing.entries };
  }

  const needsOrg = !['whoami', 'harness-entries', 'help', 'spec-info'].includes(command);
  if (needsOrg && !options['expect-org']) throw new Error(ORG_CONFIRMATION_REQUIRED);

  const context = createContext(options, dependencies);
  if (command === 'whoami') {
    context.identity = await resolveIdentity(spec, context, options);
    const { org, region } = context.identity;
    const via = context.credentialSource === '<environment>'
      ? 'credentials from the environment'
      : `the AVA harness entry "${context.credentialSource}"`;
    const flags = [
      options['mcp-server'] ? `--mcp-server "${options['mcp-server']}"` : null,
      `--expect-org ${org.id}`,
    ].filter(Boolean).join(' ');
    return {
      ok: true,
      dryRun: false,
      org,
      region,
      credentialSource: context.credentialSource,
      confirmation: `You are connected to the Genesys Cloud org "${org.name}" (org ID ${org.id}, region ${region}) through ${via}. Do you want to proceed with this org?`,
      next: `Once confirmed, add ${flags} to every later command.`,
    };
  }

  context.identity = await resolveIdentity(spec, context, options);
  const flags = flagsFrom(options);

  if (command === 'list-routes') {
    const query = {};
    if (options.name) query.name = options.name;
    const { entities, truncated } = await fetchAllPages(spec, context, 'getArchitectIvrs', { query });
    const flowsById = await loadFlowIndex(spec, context, entities);
    const { byOwner, truncated: didTruncated } = await loadDidRoutingIndex(spec, context);
    const rows = attachDnisFromIndex(entities.map((ivr) => summarizeRoute(ivr, flowsById, {})), byOwner);
    return { ok: true, dryRun: false, truncated: truncated || didTruncated, routes: rows };
  }
  if (command === 'routing-map') return routingMap(spec, context, options);
  if (command === 'who-routes') return whoRoutes(spec, context, options);
  if (command === 'route-number') return routeNumber(spec, context, options, flags);
  if (command === 'doctor') return doctor(spec, context);

  if (command === 'get-route') {
    const route = await resolveRouteRef(spec, context, {
      'route-id': options['route-id'],
      route: options.route || options.name,
    }) || await resolveRouteByName(spec, context, requireOption(options, 'route'));
    return { ok: true, dryRun: false, route: sanitizedValue(route) };
  }

  if (command === 'create-route') {
    const division = options['division-id']
      ? { id: options['division-id'] }
      : await homeDivision(spec, context);
    const body = stripUndefined(options.body ? readJson(options.body, 'Body') : {
      name: requireOption(options, 'name'),
      openHoursFlow: { id: (await resolveFlowRef(spec, context, options)).id },
      division,
    });
    if (options['set-dnis']) body.dnis = buildDnisList({ dnis: [] }, parseList(options['set-dnis'], '--set-dnis'));
    return executeRequest(spec, context, 'postArchitectIvrs', { body }, flags, { intent: 'create-route' });
  }

  if (command === 'update-route') {
    const routeId = requireUuid(requireOption(options, 'route-id'), 'route-id');
    const current = await getRoute(spec, context, routeId);
    const backup = writeBackupRecord(options, 'pre-update', current);
    const patch = {};
    if (options.flow || options['flow-id']) patch.openHoursFlow = { id: (await resolveFlowRef(spec, context, options)).id };
    if (options['closed-flow'] || options['closed-flow-id']) {
      patch.closedHoursFlow = { id: (await resolveFlowRef(spec, context, {
        'closed-flow': options['closed-flow'],
        'closed-flow-id': options['closed-flow-id'],
      }, 'closed-flow')).id };
    }
    if (options['schedule-group'] || options['schedule-group-id']) {
      patch.scheduleGroup = { id: (await resolveScheduleGroupRef(spec, context, options)).id };
    }
    if (options['set-dnis']) patch.dnis = buildDnisList(current, parseList(options['set-dnis'], '--set-dnis'));
    if (options.body) Object.assign(patch, readJson(options.body, 'Body'));
    const body = options.replace ? patch : mergeIvr(current, patch);
    const result = await executeRequest(spec, context, 'putArchitectIvr', {
      pathParams: { ivrId: routeId },
      body,
    }, flags, { backup, before: summarizeRoute(current) });
    if (!result.dryRun) {
      result.verification = summarizeRoute(await getRoute(spec, context, routeId));
    }
    return result;
  }

  if (command === 'delete-route') {
    const routeId = requireUuid(requireOption(options, 'route-id'), 'route-id');
    const current = await getRoute(spec, context, routeId);
    const backup = writeBackupRecord(options, 'pre-delete', current);
    const { byOwner } = await loadDidRoutingIndex(spec, context);
    const assignedNumbers = [
      ...new Set([
        ...dnisEntries(current).map((d) => d.number),
        ...(byOwner.get(routeId) || []),
      ]),
    ].filter(Boolean);
    if (assignedNumbers.length) {
      throw new Error(
        `Refusing to delete a route that still has inbound numbers (${assignedNumbers.slice(0, 5).join(', ')}`
        + `${assignedNumbers.length > 5 ? ', …' : ''}); unroute first.`,
      );
    }
    const result = await executeRequest(spec, context, 'deleteArchitectIvr', { pathParams: { ivrId: routeId } }, flags, { backup });
    return result;
  }

  if (command === 'export-route') {
    const route = options['route-id']
      ? await getRoute(spec, context, requireUuid(options['route-id'], 'route-id'))
      : await resolveRouteByName(spec, context, requireOption(options, 'route'));
    const out = options.out ? path.resolve(options.out) : null;
    if (out) fs.writeFileSync(out, `${JSON.stringify(route, null, 2)}\n`);
    return { ok: true, dryRun: false, route: sanitizedValue(route), written: out };
  }

  if (command === 'import-route') {
    const body = readJson(requireOption(options, 'body'), 'Import body');
    return executeRequest(spec, context, 'postArchitectIvrs', { body }, flags);
  }

  if (command === 'clone-route') {
    const source = await getRoute(spec, context, requireUuid(requireOption(options, 'route-id'), 'route-id'));
    const cloneBody = mergeIvr(source, {
      id: undefined,
      name: requireOption(options, 'name'),
      dnis: [],
      dateCreated: undefined,
      dateModified: undefined,
      version: undefined,
    });
    delete cloneBody.selfUri;
    return executeRequest(spec, context, 'postArchitectIvrs', { body: cloneBody }, flags, { clonedFrom: source.id });
  }

  if (command === 'restore') {
    const backup = readJson(requireOption(options, 'backup'), 'Backup');
    const routeId = backup.id;
    if (!routeId) throw new Error('Backup JSON must include id.');
    const result = await executeRequest(spec, context, 'putArchitectIvr', {
      pathParams: { ivrId: routeId },
      body: backup,
    }, flags, { restore: true });
    return result;
  }

  if (command === 'unroute-number') {
    const norm = normalizeE164(requireOption(options, 'number'));
    if (!norm.valid) throw new Error(norm.reason || 'Invalid number');
    const route = await resolveRouteRef(spec, context, options);
    const hits = route
      ? [{ ivrId: route.id, ivrName: route.name }]
      : findIvrByNumber((await loadRoutesWithDnis(spec, context)).entities, norm.e164);
    if (!hits.length) return { ok: true, dryRun: false, message: 'Number is not on any call route.' };
    const results = [];
    for (const hit of hits) {
      const current = await getRoute(spec, context, hit.ivrId);
      const backup = writeBackupRecord(options, 'pre-unroute', current);
      const body = mergeIvr(current, { dnis: removeDnis(current, norm.e164) });
      results.push(await executeRequest(spec, context, 'putArchitectIvr', {
        pathParams: { ivrId: hit.ivrId },
        body,
      }, flags, { backup }));
    }
    return { ok: true, dryRun: results.some((r) => r.dryRun), results };
  }

  if (command === 'list-dids') {
    const query = { pageSize: options['page-size'] ? Number(options['page-size']) : 25 };
    if (options['phone-number']) query.phoneNumber = normalizeE164(options['phone-number']).e164 || options['phone-number'];
    if (options['owner-id']) query['owner.id'] = options['owner-id'];
    const body = await readOperation(spec, context, 'getTelephonyProvidersEdgesDids', { query });
    return { ok: true, dryRun: false, listing: sanitizedValue(body) };
  }

  if (command === 'list-didpools') {
    const query = options.name ? { name: options.name } : {};
    const { entities, truncated } = await fetchAllPages(spec, context, 'getTelephonyProvidersEdgesDidpools', { query });
    return { ok: true, dryRun: false, truncated, pools: entities.map((p) => ({ id: p.id, name: p.name })) };
  }

  if (command === 'resolve-flow') {
    const flow = options['flow-id']
      ? await readOperation(spec, context, 'getFlow', { pathParams: { flowId: requireUuid(options['flow-id'], 'flow-id') } })
      : await resolveFlowRef(spec, context, { flow: requireOption(options, 'name') });
    return { ok: true, dryRun: false, flow: { id: flow.id, name: flow.name, type: flow.type, published: isPublishedInboundFlow(flow) } };
  }

  if (command === 'resolve-route') {
    const route = options['route-id']
      ? await getRoute(spec, context, requireUuid(options['route-id'], 'route-id'))
      : await resolveRouteByName(spec, context, requireOption(options, 'name'));
    return { ok: true, dryRun: false, route: summarizeRoute(route) };
  }

  if (command === 'list-schedules') {
    const query = options.name ? { name: options.name } : {};
    const { entities, truncated } = await fetchAllPages(spec, context, 'getArchitectSchedules', { query });
    return { ok: true, dryRun: false, truncated, schedules: entities.map((s) => ({ id: s.id, name: s.name })) };
  }

  if (command === 'list-schedule-groups') {
    const query = options.name ? { name: options.name } : {};
    const { entities, truncated } = await fetchAllPages(spec, context, 'getArchitectSchedulegroups', { query });
    return { ok: true, dryRun: false, truncated, scheduleGroups: entities.map((s) => ({ id: s.id, name: s.name, timeZone: s.timeZone })) };
  }

  if (command === 'get-schedule') {
    const scheduleId = requireUuid(requireOption(options, 'schedule-id'), 'schedule-id');
    const schedule = await readOperation(spec, context, 'getArchitectSchedule', { pathParams: { scheduleId } });
    return { ok: true, dryRun: false, schedule: sanitizedValue(schedule) };
  }

  if (command === 'create-schedule') {
    const body = readJson(requireOption(options, 'body'), 'Body');
    return executeRequest(spec, context, 'postArchitectSchedules', { body }, flags);
  }

  if (command === 'update-schedule') {
    const scheduleId = requireUuid(requireOption(options, 'schedule-id'), 'schedule-id');
    const current = await readOperation(spec, context, 'getArchitectSchedule', { pathParams: { scheduleId } });
    const backup = writeBackupRecord(options, 'pre-update-schedule', current);
    const body = options.replace
      ? readJson(requireOption(options, 'body'), 'Body')
      : { ...current, ...readJson(requireOption(options, 'body'), 'Body'), version: current.version };
    const result = await executeRequest(spec, context, 'putArchitectSchedule', {
      pathParams: { scheduleId },
      body,
    }, flags, { backup });
    return result;
  }

  if (command === 'delete-schedule') {
    const scheduleId = requireUuid(requireOption(options, 'schedule-id'), 'schedule-id');
    const current = await readOperation(spec, context, 'getArchitectSchedule', { pathParams: { scheduleId } });
    const backup = writeBackupRecord(options, 'pre-delete-schedule', current);
    return executeRequest(spec, context, 'deleteArchitectSchedule', { pathParams: { scheduleId } }, flags, { backup });
  }

  if (command === 'get-schedule-group') {
    const group = options['schedule-group-id']
      ? await readOperation(spec, context, 'getArchitectSchedulegroup', {
        pathParams: { scheduleGroupId: requireUuid(options['schedule-group-id'], 'schedule-group-id') },
      })
      : await resolveScheduleGroupRef(spec, context, { 'schedule-group': requireOption(options, 'schedule-group') });
    return { ok: true, dryRun: false, scheduleGroup: sanitizedValue(group) };
  }

  if (command === 'create-schedule-group') {
    const body = readJson(requireOption(options, 'body'), 'Body');
    return executeRequest(spec, context, 'postArchitectSchedulegroups', { body }, flags);
  }

  if (command === 'update-schedule-group') {
    const scheduleGroupId = requireUuid(requireOption(options, 'schedule-group-id'), 'schedule-group-id');
    const current = await readOperation(spec, context, 'getArchitectSchedulegroup', { pathParams: { scheduleGroupId } });
    const backup = writeBackupRecord(options, 'pre-update-schedule-group', current);
    const body = options.replace
      ? readJson(requireOption(options, 'body'), 'Body')
      : { ...current, ...readJson(requireOption(options, 'body'), 'Body'), version: current.version };
    return executeRequest(spec, context, 'putArchitectSchedulegroup', {
      pathParams: { scheduleGroupId },
      body,
    }, flags, { backup });
  }

  if (command === 'delete-schedule-group') {
    const scheduleGroupId = requireUuid(requireOption(options, 'schedule-group-id'), 'schedule-group-id');
    const current = await readOperation(spec, context, 'getArchitectSchedulegroup', { pathParams: { scheduleGroupId } });
    const backup = writeBackupRecord(options, 'pre-delete-schedule-group', current);
    return executeRequest(spec, context, 'deleteArchitectSchedulegroup', { pathParams: { scheduleGroupId } }, flags, { backup });
  }

  if (command === 'list-emergency-groups') {
    const query = options.name ? { name: options.name } : {};
    const { entities, truncated } = await fetchAllPages(spec, context, 'getArchitectEmergencygroups', { query });
    return { ok: true, dryRun: false, truncated, emergencyGroups: entities.map((g) => ({ id: g.id, name: g.name })) };
  }

  if (command === 'get-emergency-group') {
    const emergencyGroupId = requireUuid(requireOption(options, 'emergency-group-id'), 'emergency-group-id');
    const group = await readOperation(spec, context, 'getArchitectEmergencygroup', { pathParams: { emergencyGroupId } });
    return { ok: true, dryRun: false, emergencyGroup: sanitizedValue(group) };
  }

  if (command === 'create-emergency-group') {
    const body = readJson(requireOption(options, 'body'), 'Body');
    return executeRequest(spec, context, 'postArchitectEmergencygroups', { body }, flags);
  }

  if (command === 'update-emergency-group') {
    const emergencyGroupId = requireUuid(requireOption(options, 'emergency-group-id'), 'emergency-group-id');
    const current = await readOperation(spec, context, 'getArchitectEmergencygroup', { pathParams: { emergencyGroupId } });
    const backup = writeBackupRecord(options, 'pre-update-emergency-group', current);
    const body = options.replace
      ? readJson(requireOption(options, 'body'), 'Body')
      : { ...current, ...readJson(requireOption(options, 'body'), 'Body'), version: current.version };
    return executeRequest(spec, context, 'putArchitectEmergencygroup', {
      pathParams: { emergencyGroupId },
      body,
    }, flags, { backup });
  }

  if (command === 'delete-emergency-group') {
    const emergencyGroupId = requireUuid(requireOption(options, 'emergency-group-id'), 'emergency-group-id');
    const current = await readOperation(spec, context, 'getArchitectEmergencygroup', { pathParams: { emergencyGroupId } });
    const backup = writeBackupRecord(options, 'pre-delete-emergency-group', current);
    return executeRequest(spec, context, 'deleteArchitectEmergencygroup', { pathParams: { emergencyGroupId } }, flags, { backup });
  }

  if (command === 'schedule-open-now') {
    const group = options['schedule-group-id']
      ? await readOperation(spec, context, 'getArchitectSchedulegroup', { pathParams: { scheduleGroupId: requireUuid(options['schedule-group-id'], 'schedule-group-id') } })
      : await resolveScheduleGroupRef(spec, context, { 'schedule-group': requireOption(options, 'schedule-group') });
    const scheduleIds = [
      ...(group.openSchedules || []),
      ...(group.closedSchedules || []),
      ...(group.holidaySchedules || []),
    ].map(flowRefId).filter(Boolean);
    const schedulesById = {};
    for (const id of scheduleIds) {
      schedulesById[id] = await readOperation(spec, context, 'getArchitectSchedule', { pathParams: { scheduleId: id } });
    }
    return {
      ok: true,
      dryRun: false,
      scheduleGroup: { id: group.id, name: group.name, timeZone: group.timeZone },
      evaluation: evaluateScheduleGroupOpenNow(group, schedulesById),
    };
  }

  if (command === 'list-sites') {
    const query = options.name ? { name: options.name } : {};
    const { entities, truncated } = await fetchAllPages(spec, context, 'getTelephonyProvidersEdgesSites', { query });
    return { ok: true, dryRun: false, truncated, sites: entities.map((s) => ({ id: s.id, name: s.name })) };
  }

  if (command === 'list-outbound-routes') {
    if (options['site-id']) {
      const siteId = requireUuid(options['site-id'], 'site-id');
      const body = await readOperation(spec, context, 'getTelephonyProvidersEdgesSiteOutboundroutes', { pathParams: { siteId } });
      return { ok: true, dryRun: false, routes: body?.entities || body };
    }
    const { entities, truncated } = await fetchAllPages(spec, context, 'getTelephonyProvidersEdgesOutboundroutes', {});
    return { ok: true, dryRun: false, truncated, routes: entities };
  }

  if (command === 'list-trunks') {
    const query = { pageSize: options['page-size'] ? Number(options['page-size']) : 25 };
    const body = await readOperation(spec, context, 'getTelephonyProvidersEdgesTrunks', { query });
    return { ok: true, dryRun: false, listing: sanitizedValue(body) };
  }

  if (command === 'invoke') {
    const operationId = requireOption(options, 'operation-id');
    if (!buildOperationIndex(spec).has(operationId)) throw new Error(`Operation is not allowlisted: ${operationId}`);
    const pathParams = options['path-params'] ? readJson(options['path-params'], 'Path parameters') : {};
    const query = options.query ? readJson(options.query, 'Query parameters') : {};
    const body = options.body ? readJson(options.body, 'Request body') : undefined;
    return executeRequest(spec, context, operationId, { pathParams, query, body }, flags);
  }

  throw new Error(`Unknown command: ${command}. Run "help".`);
}

async function main() {
  try {
    const { command, options } = parseArgs(process.argv.slice(2));
    const result = await runCommand(command, options);
    if (result.text) process.stdout.write(result.text);
    else process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
  } catch (error) {
    const output = error instanceof ApiError ? error.toJSON() : { name: error.name, message: error.message };
    if (error.problems) output.problems = error.problems;
    process.stderr.write(`${JSON.stringify({ ok: false, error: sanitizedValue(output) }, null, 2)}\n`);
    process.exitCode = 1;
  }
}

if (require.main === module) main();

module.exports = {
  HELP,
  createContext,
  executeRequest,
  flagsFrom,
  parseArgs,
  runCommand,
  normalizeE164,
  evaluateScheduleGroupOpenNow,
  indexIvrNumbers,
};
