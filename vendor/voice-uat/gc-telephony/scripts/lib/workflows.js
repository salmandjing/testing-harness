'use strict';

// Operational telephony workflows that are not plain resource edits: org
// overview and doctor, Edge operations and diagnostics, phones and stations,
// call forwarding, number lookup, fraud prefixes, disaster recovery routing,
// and SIP troubleshooting. Anything that returns credentials or raw SIP is
// written to a local file and only its size and hash are printed.

const {
  ApiError,
  definitionSchema,
  entityArray,
  executeRequest,
  fetchAll,
  parseList,
  parseNumber,
  pick,
  readBody,
  readOperation,
  requireId,
  requireOption,
  sha256,
  stripReadOnly,
  tryRead,
  writeOutputFile,
} = require('./engine');
const { validateAndBuild } = require('./openapi-operations');
const { registerSecret } = require('./secrets');
const { runChecks, overlapping } = require('./checks');
const { checkHelpers } = require('./generic');
const { countOf } = require('./dependencies');

const DIAGNOSTICS = Object.freeze({
  ping: ['postTelephonyProvidersEdgeDiagnosticPing', 'getTelephonyProvidersEdgeDiagnosticPing'],
  nslookup: ['postTelephonyProvidersEdgeDiagnosticNslookup', 'getTelephonyProvidersEdgeDiagnosticNslookup'],
  route: ['postTelephonyProvidersEdgeDiagnosticRoute', 'getTelephonyProvidersEdgeDiagnosticRoute'],
  tracepath: ['postTelephonyProvidersEdgeDiagnosticTracepath', 'getTelephonyProvidersEdgeDiagnosticTracepath'],
});
// SIP trace fields that describe the signalling path without customer
// identity (numbers, display names) or credentials (auth, authUser, msg).
const SIP_SAFE_FIELDS = ['date', 'method', 'replyReason', 'cseq', 'callid', 'reason', 'contentType', 'userAgent', 'sourceIp', 'sourcePort', 'destinationIp', 'destinationPort', 'proto', 'ruriDomain', 'fromDomain', 'toDomain', 'conversationId', 'participantId', 'type'];
const CREDENTIAL_HEADERS = new Set(['authorization', 'proxy-authorization', 'www-authenticate', 'proxy-authenticate', 'authentication-info']);
const IDENTITY_HEADERS = new Set(['from', 'to', 'contact', 'p-asserted-identity', 'p-preferred-identity', 'remote-party-id', 'diversion', 'history-info', 'referred-by', 'refer-to', 'request-uri', 'p-charge-info']);
const POLL_INTERVAL_MS = 3000;

function ref(record) {
  return record ? { id: record.id, name: record.name ?? null } : null;
}

async function guardedRead(spec, context, operationId, inputs = {}) {
  const read = await tryRead(spec, context, operationId, inputs);
  return read.ok ? read.body : { unavailable: `HTTP ${read.status}` };
}

async function guardedCount(spec, context, operationId, query = {}, pathParams = {}) {
  try {
    return await countOf(spec, context, operationId, query, pathParams);
  } catch (error) {
    if (error instanceof ApiError) return { unavailable: `HTTP ${error.status}` };
    throw error;
  }
}

/** A GET whose body must not be parsed into output: returned as text. */
async function rawRead(spec, context, operationId, inputs = {}) {
  const request = validateAndBuild(spec, operationId, inputs);
  const response = await context.client.request(request.method, request.apiPath, { query: request.query, raw: true });
  return { status: response.status, text: typeof response.body === 'string' ? response.body : JSON.stringify(response.body ?? null) };
}

function fileReport(file) {
  return { path: file.path, bytes: file.bytes, sha256: file.sha256 };
}

function isoOption(options, name) {
  const value = String(requireOption(options, name));
  if (Number.isNaN(Date.parse(value))) throw new Error(`--${name} must be an ISO-8601 date-time.`);
  return new Date(value).toISOString();
}

async function sleepFor(context, ms) {
  await context.client.sleep(ms);
}

// ---- overview and doctor -------------------------------------------------------

async function commandOverview(spec, context) {
  const edges = await fetchAll(spec, context, 'getTelephonyProvidersEdges').catch((error) => (error instanceof ApiError ? null : Promise.reject(error)));
  const trunks = await fetchAll(spec, context, 'getTelephonyProvidersEdgesTrunks').catch((error) => (error instanceof ApiError ? null : Promise.reject(error)));
  const trunkBases = await fetchAll(spec, context, 'getTelephonyProvidersEdgesTrunkbasesettings').catch((error) => (error instanceof ApiError ? null : Promise.reject(error)));
  const trunkBasesByType = {};
  for (const trunkBase of trunkBases?.entities || []) {
    const type = trunkBase.trunkMetabase?.id || trunkBase.trunkType || 'UNKNOWN';
    trunkBasesByType[type] = (trunkBasesByType[type] || 0) + 1;
  }
  const edgeList = edges?.entities || [];
  const trunkList = trunks?.entities || [];
  const byType = {};
  for (const trunk of trunkList) {
    const bucket = byType[trunk.trunkType || 'UNKNOWN'] || (byType[trunk.trunkType || 'UNKNOWN'] = { total: 0, inService: 0, connected: 0 });
    bucket.total += 1;
    if (trunk.inService) bucket.inService += 1;
    if (trunk.connectedStatus?.connected) bucket.connected += 1;
  }
  return {
    ok: true,
    dryRun: false,
    org: context.identity.org,
    counts: {
      sites: await guardedCount(spec, context, 'getTelephonyProvidersEdgesSites'),
      edgeGroups: await guardedCount(spec, context, 'getTelephonyProvidersEdgesEdgegroups'),
      trunkBases: await guardedCount(spec, context, 'getTelephonyProvidersEdgesTrunkbasesettings'),
      outboundRoutes: await guardedCount(spec, context, 'getTelephonyProvidersEdgesOutboundroutes'),
      phoneBases: await guardedCount(spec, context, 'getTelephonyProvidersEdgesPhonebasesettings'),
      phones: await guardedCount(spec, context, 'getTelephonyProvidersEdgesPhones'),
      phonesOffline: await guardedCount(spec, context, 'getTelephonyProvidersEdgesPhones', { 'status.operationalStatus': 'OFFLINE' }),
      didPools: await guardedCount(spec, context, 'getTelephonyProvidersEdgesDidpools'),
      dids: await guardedCount(spec, context, 'getTelephonyProvidersEdgesDids'),
      extensionPools: await guardedCount(spec, context, 'getTelephonyProvidersEdgesExtensionpools'),
      stations: await guardedCount(spec, context, 'getStations'),
      locations: await guardedCount(spec, context, 'getLocations'),
    },
    edges: edges ? {
      total: edgeList.length,
      managed: edgeList.filter((edge) => edge.managed).length,
      premises: edgeList.filter((edge) => !edge.managed).length,
      offline: edgeList.filter((edge) => !edge.managed && edge.onlineStatus === 'OFFLINE').map(ref),
      notActive: edgeList.filter((edge) => !edge.managed && edge.statusCode && edge.statusCode !== 'ACTIVE').map((edge) => ({ ...ref(edge), statusCode: edge.statusCode })),
    } : { unavailable: true },
    trunkBasesByType: trunkBases ? trunkBasesByType : { unavailable: true },
    trunks: trunks
      ? (trunkList.length ? byType : { instances: 0, note: 'No trunk instances are listed. BYOC Cloud trunks (external_sip_pcv_* in trunkBasesByType) run on Genesys-managed media and may list none; Edge trunks appear once a trunk base is assigned to an Edge.' })
      : { unavailable: true },
    settings: await guardedRead(spec, context, 'getTelephonySettings'),
    mediaRegions: await guardedRead(spec, context, 'getTelephonyMediaregions'),
    cloudCallMetrics: await guardedRead(spec, context, 'getTelephonyCallsMetrics', { query: { metricType: 'cloud' } }),
  };
}

const RANK = { ok: 0, info: 0, warn: 1, fail: 2 };

async function commandDoctor(spec, context) {
  const checks = [];
  const add = (area, status, detail, fix) => checks.push({ area, status, detail, fix });
  const safe = async (area, work) => {
    try {
      await work();
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      add(area, 'warn', `Could not be checked (HTTP ${error.status})${[401, 403].includes(error.status) ? '; the OAuth client lacks the permission' : ''}.`);
    }
  };

  await safe('edges', async () => {
    const edges = (await fetchAll(spec, context, 'getTelephonyProvidersEdges')).entities.filter((edge) => !edge.managed);
    for (const edge of edges) {
      if (edge.onlineStatus === 'OFFLINE') add('edges', 'fail', `Edge ${edge.name} is offline.`, `edge-diagnostic / check power and network; trunk-status --edge-id ${edge.id}`);
      else if (edge.statusCode && edge.statusCode !== 'ACTIVE') add('edges', 'warn', `Edge ${edge.name} status is ${edge.statusCode}.`);
    }
    if (!edges.length) add('edges', 'info', 'No premises Edges (cloud media only).');
    const expired = await tryRead(spec, context, 'getTelephonyProvidersEdgesExpired');
    for (const edge of entityArray(expired.ok ? expired.body : [])) add('edges', 'warn', `Edge ${edge.name || edge.id} is more than four software versions behind.`, `edge-software --edge-id ${edge.id} --latest`);
  });
  await safe('trunks', async () => {
    const trunks = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesTrunks')).entities;
    for (const trunk of trunks) {
      if (trunk.inService === false) add('trunks', 'fail', `Trunk ${trunk.name} (${trunk.trunkType}) is out of service.`, trunk.trunkBase?.id ? `trunk-doctor --trunk-base-id ${trunk.trunkBase.id}` : undefined);
      else if (trunk.connectedStatus?.connected === false) add('trunks', 'fail', `Trunk ${trunk.name} (${trunk.trunkType}) is disconnected.`, trunk.trunkBase?.id ? `trunk-doctor --trunk-base-id ${trunk.trunkBase.id}` : undefined);
      for (const option of trunk.optionsStatus || []) if (option.optionState === false) add('trunks', 'fail', `Trunk ${trunk.name}: no SIP OPTIONS answer from ${option.proxyAddress}.`);
    }
  });
  await safe('phones', async () => {
    const offline = await countOf(spec, context, 'getTelephonyProvidersEdgesPhones', { 'status.operationalStatus': 'OFFLINE' });
    if (offline) add('phones', 'warn', `${offline} phone(s) are offline.`, 'list --resource phone --status OFFLINE --all');
  });
  await safe('sites', async () => {
    const sites = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesSites')).entities.filter((site) => !site.managed);
    for (const site of sites) {
      if (!site.location?.id) add('sites', 'warn', `Site ${site.name} has no location (E911 address).`, `update --resource site --id ${site.id} --set "location.id=<locationId>"`);
    }
  });
  await safe('outbound routes', async () => {
    const routes = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesOutboundroutes')).entities;
    for (const route of routes) {
      if (route.enabled === false) add('outbound routes', 'info', `Route ${route.name}${route.site?.name ? ` (${route.site.name})` : ''} is disabled.`);
      else if (!(route.externalTrunkBases || []).length) add('outbound routes', 'fail', `Route ${route.name} is enabled but has no trunk.`);
    }
  });
  await safe('number pools', async () => {
    const didPools = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesDidpools')).entities;
    for (const pool of didPools) {
      const clashes = overlapping(pool.startPhoneNumber, pool.endPhoneNumber, didPools, 'startPhoneNumber', 'endPhoneNumber', pool.id);
      if (clashes.length) add('number pools', 'fail', `DID pool ${pool.name} overlaps ${clashes.map((item) => item.name).join(', ')}.`);
    }
    const extensionPools = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesExtensionpools')).entities;
    for (const pool of extensionPools) {
      const clashes = overlapping(pool.startNumber, pool.endNumber, extensionPools, 'startNumber', 'endNumber', pool.id);
      if (clashes.length) add('number pools', 'fail', `Extension pool ${pool.name} overlaps ${clashes.map((item) => item.name).join(', ')}.`);
    }
  });
  await safe('certificates', async () => {
    const authorities = entityArray(await readOperation(spec, context, 'getTelephonyProvidersEdgesCertificateauthorities'));
    for (const authority of authorities) {
      for (const detail of authority.certificateDetails || []) {
        if (detail.expired) add('certificates', 'fail', `Certificate authority ${authority.name} expired on ${detail.expirationDate}.`);
        else if (detail.expirationDate && Date.parse(detail.expirationDate) - Date.now() < 30 * 86400000) add('certificates', 'warn', `Certificate authority ${authority.name} expires on ${detail.expirationDate}.`);
      }
    }
  });
  const status = checks.reduce((current, item) => (RANK[item.status] > RANK[current] ? item.status : current), 'ok');
  return { ok: true, dryRun: false, org: context.identity.org, status, failures: checks.filter((item) => item.status === 'fail').length, warnings: checks.filter((item) => item.status === 'warn').length, checks };
}

// ---- Edge operations ------------------------------------------------------------

async function edgeRecord(spec, context, options) {
  const edgeId = requireId(requireOption(options, 'edge-id'), '--edge-id');
  const edge = await readOperation(spec, context, 'getTelephonyProvidersEdge', { pathParams: { edgeId } });
  if (edge.managed) throw new Error(`Edge ${edge.name} is managed by Genesys; it cannot be operated from here.`);
  return { edgeId, edge, before: pick(edge, ['id', 'name', 'onlineStatus', 'statusCode', 'conversationCount', 'callDrainingState', 'softwareVersion', 'site.name']) };
}

function drainSeconds(options) {
  return options['drain-seconds'] === undefined ? undefined : parseNumber(options['drain-seconds'], '--drain-seconds', { min: 0, max: 86400, integer: true });
}

async function commandEdgeService(spec, context, options, flags) {
  const { edgeId, before } = await edgeRecord(spec, context, options);
  const raw = String(requireOption(options, 'in-service')).toLowerCase();
  if (!['true', 'false'].includes(raw)) throw new Error('--in-service must be true or false.');
  const body = { inService: raw === 'true' };
  if (drainSeconds(options) !== undefined) body.callDrainingWaitTimeSeconds = drainSeconds(options);
  const result = await executeRequest(spec, context, 'postTelephonyProvidersEdgeStatuscode', { pathParams: { edgeId }, body }, flags, {
    before,
    warnings: body.inService ? [] : ['Out of service: the Edge stops taking new calls; with call draining, active calls finish first.'],
  });
  if (!result.dryRun) result.after = pick(await readOperation(spec, context, 'getTelephonyProvidersEdge', { pathParams: { edgeId } }), ['statusCode', 'onlineStatus', 'callDrainingState', 'conversationCount']);
  return result;
}

async function commandEdgeReboot(spec, context, options, flags) {
  const { edgeId, before } = await edgeRecord(spec, context, options);
  const body = drainSeconds(options) === undefined ? undefined : { callDrainingWaitTimeSeconds: drainSeconds(options) };
  return executeRequest(spec, context, 'postTelephonyProvidersEdgeReboot', { pathParams: { edgeId }, body }, flags, {
    before,
    warnings: ['A reboot drops every call and phone registration on the Edge until it is back.'],
  });
}

async function commandEdgeUnpair(spec, context, options, flags) {
  const { edgeId, before } = await edgeRecord(spec, context, options);
  return executeRequest(spec, context, 'postTelephonyProvidersEdgeUnpair', { pathParams: { edgeId } }, flags, {
    before,
    warnings: ['Unpairing detaches the physical Edge from the org; it must be paired again (setup package or offline configuration) to return.'],
  });
}

async function commandEdgeSoftware(spec, context, options, flags) {
  const { edgeId, before } = await edgeRecord(spec, context, options);
  const versions = entityArray(await readOperation(spec, context, 'getTelephonyProvidersEdgeSoftwareversions', { pathParams: { edgeId } }));
  let version;
  if (options.latest) version = versions.find((item) => item.latestRelease) || versions[0];
  else {
    const id = String(requireOption(options, 'version-id'));
    version = versions.find((item) => item.id === id);
  }
  if (!version) throw new Error('No matching software version for this Edge; list them with "list --resource edge-software-version --edge-id <id>".');
  if (version.current) return { ok: true, dryRun: false, noop: true, note: `Edge already runs ${version.name || version.edgeVersion}.` };
  const body = { version: { id: version.id } };
  if (options['download-start'] !== undefined) body.downloadStartTime = isoOption(options, 'download-start');
  if (options['execute-start'] !== undefined) body.executeStartTime = isoOption(options, 'execute-start');
  if (options['execute-stop'] !== undefined) body.executeStopTime = isoOption(options, 'execute-stop');
  if (options['execute-on-idle'] !== undefined) body.executeOnIdle = String(options['execute-on-idle']) === 'true';
  if (drainSeconds(options) !== undefined) body.callDrainingWaitTimeSeconds = drainSeconds(options);
  return executeRequest(spec, context, 'postTelephonyProvidersEdgeSoftwareupdate', { pathParams: { edgeId }, body }, flags, {
    before,
    targetVersion: pick(version, ['id', 'name', 'edgeVersion', 'publishDate', 'latestRelease']),
    warnings: ['The Edge restarts services to apply the update; schedule it in a maintenance window (--execute-start/--execute-stop).'],
  });
}

async function commandEdgeSoftwareCancel(spec, context, options, flags) {
  const { edgeId, before } = await edgeRecord(spec, context, options);
  return executeRequest(spec, context, 'deleteTelephonyProvidersEdgeSoftwareupdate', { pathParams: { edgeId } }, flags, {
    before,
    status: await guardedRead(spec, context, 'getTelephonyProvidersEdgeSoftwareupdate', { pathParams: { edgeId } }),
  });
}

async function commandEdgeDiagnostic(spec, context, options, flags) {
  const { edgeId, before } = await edgeRecord(spec, context, options);
  const kind = String(requireOption(options, 'kind')).toLowerCase();
  const pair = DIAGNOSTICS[kind];
  if (!pair) throw new Error(`--kind must be one of: ${Object.keys(DIAGNOSTICS).join(', ')}.`);
  const host = String(requireOption(options, 'host'));
  if (!/^[A-Za-z0-9.:[\]-]{1,253}$/.test(host)) throw new Error('--host must be a host name or IP address.');
  const result = await executeRequest(spec, context, pair[0], { pathParams: { edgeId }, body: { host } }, flags, {
    before,
    note: `Runs ${kind} from the Edge toward ${host}; nothing is changed on the Edge.`,
  });
  if (result.dryRun) return result;
  const deadline = Date.now() + (options.wait ? 60000 : 15000);
  let outcome = null;
  while (Date.now() < deadline) {
    await sleepFor(context, POLL_INTERVAL_MS);
    const read = await tryRead(spec, context, pair[1], { pathParams: { edgeId } });
    if (read.ok && read.body?.diagnostics) {
      outcome = read.body;
      break;
    }
  }
  result.diagnostic = outcome || { pending: true, note: `Not finished yet; rerun "invoke --operation ${pair[1]} --path-param edgeId=${edgeId}".` };
  delete result.response;
  return result;
}

async function commandEdgeLogs(spec, context, options, flags) {
  const { edgeId, before } = await edgeRecord(spec, context, options);
  if (options['job-id'] !== undefined && options['file-id'] !== undefined) {
    const jobId = requireId(options['job-id'], '--job-id');
    return executeRequest(spec, context, 'postTelephonyProvidersEdgeLogsJobUpload', { pathParams: { edgeId, jobId }, body: { fileIds: parseList(options['file-id'], '--file-id') } }, flags, {
      before,
      warnings: ['Uploaded Edge logs go to Genesys and can contain call metadata; upload only what Support asked for.'],
    });
  }
  if (options['job-id'] !== undefined) {
    const job = await readOperation(spec, context, 'getTelephonyProvidersEdgeLogsJob', { pathParams: { edgeId, jobId: requireId(options['job-id'], '--job-id') } });
    return { ok: true, dryRun: false, edge: before, job: { id: job.id, files: (job.files || []).map((file) => pick(file, ['id', 'name', 'sizeBytes', 'timeModified', 'uploadStatus'])) } };
  }
  const body = {};
  if (options.path !== undefined) body.path = String(options.path);
  if (options.query !== undefined) body.query = String(options.query);
  if (options.recurse !== undefined) body.recurse = String(options.recurse) === 'true';
  return executeRequest(spec, context, 'postTelephonyProvidersEdgeLogsJobs', { pathParams: { edgeId }, body }, flags, {
    before,
    next: 'Then: edge-logs --edge-id <id> --job-id <jobId> to list files, and --file-id <id>... to upload them.',
  });
}

async function commandEdgeOfflineConfig(spec, context, options, flags) {
  const { edgeId, edge, before } = await edgeRecord(spec, context, options);
  const out = requireOption(options, 'out');
  if (!edge.pairingId) throw new Error(`Edge ${edge.name} has no pairing id; it may already be paired.`);
  const body = readBody(options, 'Offline configuration body');
  if (!body.network) throw new Error('The --body file needs a "network" object (the WAN interface settings).');
  body.pairingId = edge.pairingId;
  registerSecret(edge.pairingId);
  if (options['site-id'] !== undefined) body.site = { id: requireId(options['site-id'], '--site-id') };
  const result = await executeRequest(spec, context, 'postTelephonyProvidersEdgeOfflineconfiguration', { pathParams: { edgeId }, body }, flags, {
    before,
    output: `The configuration file is written to ${out}; it lets a device join the org, so keep it out of source control and delete it after use.`,
  });
  if (result.dryRun) return result;
  const url = result.response?.downloadUrl;
  delete result.response;
  if (!url) throw new Error('The offline configuration response had no download URL.');
  const transfer = await context.client.transfer('GET', url);
  result.file = fileReport(writeOutputFile(out, transfer.buffer, { force: Boolean(options.force) }));
  return result;
}

async function commandSetupPackage(spec, context, options) {
  const { edgeId, before } = await edgeRecord(spec, context, options);
  const out = requireOption(options, 'out');
  const raw = await rawRead(spec, context, 'getTelephonyProvidersEdgeSetuppackage', { pathParams: { edgeId } });
  let keys = [];
  try {
    const parsed = JSON.parse(raw.text);
    keys = Object.keys(parsed || {});
  } catch {
    keys = ['(not JSON)'];
  }
  const file = writeOutputFile(out, raw.text, { force: Boolean(options.force) });
  return {
    ok: true,
    dryRun: false,
    edge: before,
    file: fileReport(file),
    contains: keys,
    warning: 'The setup package holds the pairing token for this Edge. Move it to the virtual Edge host, then delete the file; never commit or paste it.',
  };
}

// ---- phones and stations ----------------------------------------------------------

async function commandPhoneReboot(spec, context, options, flags) {
  if (options.id !== undefined && (options['phone-id'] || options['site-id'] !== undefined)) throw new Error('Use --id for one phone, or --phone-id.../--site-id for many.');
  if (options.id !== undefined) {
    const ids = Array.isArray(options.id) ? options.id : [options.id];
    if (ids.length !== 1) throw new Error('Give one --id, or several --phone-id.');
    const phoneId = requireId(ids[0], '--id');
    const phone = await readOperation(spec, context, 'getTelephonyProvidersEdgesPhone', { pathParams: { phoneId } });
    return executeRequest(spec, context, 'postTelephonyProvidersEdgesPhoneReboot', { pathParams: { phoneId } }, flags, {
      phone: pick(phone, ['id', 'name', 'site.name', 'status.operationalStatus', 'webRtcUser.name']),
      warnings: ['A reboot drops the active call on this phone.'],
    });
  }
  const body = {};
  if (options['phone-id']) body.phoneIds = parseList(options['phone-id'], '--phone-id').map((id) => requireId(id, '--phone-id'));
  if (options['site-id'] !== undefined) body.siteId = requireId(options['site-id'], '--site-id');
  if (!body.phoneIds && !body.siteId) throw new Error('Give --id, --phone-id... or --site-id.');
  const affected = body.siteId ? await countOf(spec, context, 'getTelephonyProvidersEdgesPhones', { 'site.id': body.siteId }) : body.phoneIds.length;
  return executeRequest(spec, context, 'postTelephonyProvidersEdgesPhonesReboot', { body }, flags, {
    affectedPhones: affected,
    warnings: [`${affected} phone(s) reboot and drop their active calls.`],
  });
}

async function findWebRtcPhoneBase(spec, context, options) {
  if (options['phone-base-id'] !== undefined) {
    return readOperation(spec, context, 'getTelephonyProvidersEdgesPhonebasesetting', { pathParams: { phoneBaseId: requireId(options['phone-base-id'], '--phone-base-id') } });
  }
  const bases = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesPhonebasesettings')).entities;
  const webrtc = bases.filter((base) => /webrtc/i.test(base.phoneMetaBase?.id || '') || /webrtc/i.test(base.phoneMetaBase?.name || '') || /webrtc/i.test(base.name || ''));
  if (webrtc.length === 1) return webrtc[0];
  const error = new Error(webrtc.length ? 'Several WebRTC phone base settings exist; pass --phone-base-id.' : 'No WebRTC phone base settings exist; create one from the WebRTC phone make and model first.');
  error.problems = webrtc.map(ref);
  throw error;
}

async function commandWebRtcPhone(spec, context, options, flags) {
  const userId = requireId(requireOption(options, 'user-id'), '--user-id');
  const siteId = requireId(requireOption(options, 'site-id'), '--site-id');
  const user = await readOperation(spec, context, 'getUser', { pathParams: { userId } });
  const site = await readOperation(spec, context, 'getTelephonyProvidersEdgesSite', { pathParams: { siteId } });
  const base = await findWebRtcPhoneBase(spec, context, options);
  const existing = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesPhones', { query: { 'webRtcUser.id': userId } })).entities;
  if (existing.length && !options.force) {
    return { ok: false, dryRun: false, reason: `${user.name} already has ${existing.length} WebRTC phone(s).`, existing: existing.map((phone) => pick(phone, ['id', 'name', 'site.name'])), fix: 'Pass --force to create another, or reuse the existing phone.' };
  }
  const template = await readOperation(spec, context, 'getTelephonyProvidersEdgesPhonesTemplate', { query: { phoneBaseSettingsId: base.id } });
  const body = stripReadOnly(spec, template, definitionSchema(spec, 'Phone'));
  body.name = String(options.name || `${user.name} WebRTC`);
  body.site = { id: site.id };
  body.phoneBaseSettings = { id: base.id };
  body.webRtcUser = { id: user.id };
  delete body.id;
  delete body.version;
  const result = await executeRequest(spec, context, 'postTelephonyProvidersEdgesPhones', { body }, flags, {
    user: ref(user),
    site: ref(site),
    phoneBase: ref(base),
  }, { allowUnknown: true });
  if (!result.dryRun) {
    result.phone = pick(result.response, ['id', 'name', 'state', 'site.name', 'webRtcUser.name']);
    result.next = `The user picks the phone in Genesys Cloud (Calls > Phone), or set it as default: station-default --user-id ${user.id} --station-id <stationId from "list --resource station --webrtc-user-id ${user.id}">`;
    delete result.response;
  }
  return result;
}

async function userStation(spec, context, userId) {
  const stations = await guardedRead(spec, context, 'getUserStation', { pathParams: { userId } });
  return stations?.unavailable ? stations : {
    associated: ref(stations.associatedStation),
    default: ref(stations.defaultStation),
    effective: ref(stations.effectiveStation),
    lastAssociated: ref(stations.lastAssociatedStation),
  };
}

async function commandStation(spec, context, options, flags, action) {
  if (action === 'disassociate') {
    const stationId = requireId(requireOption(options, 'station-id'), '--station-id');
    const station = await readOperation(spec, context, 'getStation', { pathParams: { stationId } });
    return executeRequest(spec, context, 'deleteStationAssociateduser', { pathParams: { stationId } }, flags, {
      station: pick(station, ['id', 'name', 'type', 'status', 'userId']),
      warnings: ['The user is logged off this station and receives no calls on it until they pick a station again.'],
    });
  }
  const userId = requireId(requireOption(options, 'user-id'), '--user-id');
  const before = await userStation(spec, context, userId);
  let operationId;
  const pathParams = { userId };
  if (action === 'associate' || action === 'default') {
    pathParams.stationId = requireId(requireOption(options, 'station-id'), '--station-id');
    await readOperation(spec, context, 'getStation', { pathParams: { stationId: pathParams.stationId } });
    operationId = action === 'associate' ? 'putUserStationAssociatedstationStationId' : 'putUserStationDefaultstationStationId';
  } else {
    const which = String(requireOption(options, 'which')).toLowerCase();
    if (!['associated', 'default'].includes(which)) throw new Error('--which must be associated or default.');
    operationId = which === 'associated' ? 'deleteUserStationAssociatedstation' : 'deleteUserStationDefaultstation';
  }
  const result = await executeRequest(spec, context, operationId, { pathParams }, flags, { before });
  if (!result.dryRun) result.after = await userStation(spec, context, userId);
  return result;
}

async function commandForwarding(spec, context, options, flags) {
  const userId = requireId(requireOption(options, 'user-id'), '--user-id');
  if (options.enable && options.disable) throw new Error('--enable and --disable cannot be combined.');
  const current = await readOperation(spec, context, 'getUserCallforwarding', { pathParams: { userId } });
  const body = {};
  if (options.enable) body.enabled = true;
  if (options.disable) body.enabled = false;
  if (options.to !== undefined || options['to-station'] !== undefined) {
    const targets = [];
    if (options.to !== undefined) targets.push({ type: 'PHONENUMBER', value: String(options.to) });
    if (options['to-station'] !== undefined) targets.push({ type: 'STATION', value: requireId(options['to-station'], '--to-station') });
    body.calls = [{ targets }];
  }
  if (options.voicemail !== undefined) body.voicemail = String(options.voicemail).toUpperCase();
  if (!Object.keys(body).length) throw new Error('Give --enable, --disable, --to, --to-station or --voicemail.');
  const warnings = await runChecks('callForwarding', { ...current, ...body }, checkHelpers(spec, context));
  const result = await executeRequest(spec, context, 'patchUserCallforwarding', { pathParams: { userId }, body }, flags, {
    before: pick(current, ['enabled', 'phoneNumber', 'calls', 'voicemail']),
    warnings,
  });
  if (!result.dryRun) result.after = pick(await readOperation(spec, context, 'getUserCallforwarding', { pathParams: { userId } }), ['enabled', 'phoneNumber', 'calls', 'voicemail', 'modifiedDate']);
  delete result.response;
  return result;
}

// ---- numbers ------------------------------------------------------------------

async function ownerDetail(spec, context, ownerType, owner) {
  if (!owner?.id) return null;
  if (ownerType === 'IVR_CONFIG') {
    const ivr = await tryRead(spec, context, 'getArchitectIvr', { pathParams: { ivrId: owner.id } });
    return ivr.ok ? { type: 'call route', ...pick(ivr.body, ['id', 'name', 'openHoursFlow.name', 'closedHoursFlow.name', 'holidayHoursFlow.name', 'scheduleGroup.name']) } : { type: 'call route', id: owner.id };
  }
  if (ownerType === 'USER') {
    const user = await tryRead(spec, context, 'getUser', { pathParams: { userId: owner.id } });
    return { type: 'user', id: owner.id, name: user.ok ? user.body.name : owner.name ?? null };
  }
  if (ownerType === 'GROUP') {
    const group = await tryRead(spec, context, 'getGroup', { pathParams: { groupId: owner.id } });
    return { type: 'group', id: owner.id, name: group.ok ? group.body.name : owner.name ?? null };
  }
  return { type: ownerType?.toLowerCase() || 'unknown', id: owner.id, name: owner.name ?? null };
}

async function commandNumberLookup(spec, context, options) {
  const number = String(requireOption(options, 'number')).trim();
  const output = { ok: true, dryRun: false, number };
  if (number.startsWith('+')) {
    const dids = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesDids', { query: { phoneNumber: number } })).entities.filter((did) => did.phoneNumber === number);
    output.did = dids.length ? { ...pick(dids[0], ['id', 'phoneNumber', 'ownerType', 'didPool.id', 'didPool.name']), owner: await ownerDetail(spec, context, dids[0].ownerType, dids[0].owner) } : null;
    const pools = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesDidpools')).entities;
    output.didPools = overlapping(number, number, pools, 'startPhoneNumber', 'endPhoneNumber', null).map((pool) => ({ ...pool, provider: pools.find((item) => item.id === pool.id)?.provider ?? null }));
    if (!output.didPools.length) output.note = 'No DID pool contains this number: Genesys Cloud rejects calls to it and it cannot be assigned. Create a DID pool first.';
    else if (!output.did) output.note = 'The number is in a pool but unassigned: inbound calls to it have no destination. Assign it to a call route (gc-call-routing) or a user (gc-user-management).';
  } else if (/^\d{1,15}$/.test(number)) {
    const extensions = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesExtensions', { query: { number } })).entities.filter((item) => item.number === number);
    output.extension = extensions.length ? { ...pick(extensions[0], ['id', 'number', 'ownerType', 'extensionPool.id']), owner: await ownerDetail(spec, context, extensions[0].ownerType, extensions[0].owner) } : null;
    const pools = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesExtensionpools')).entities;
    output.extensionPools = overlapping(number, number, pools, 'startNumber', 'endNumber', null);
    if (!output.extensionPools.length) output.note = 'No extension pool contains this extension; it cannot be assigned until a pool covers it.';
  } else {
    throw new Error('--number must be E.164 (+ and digits) or an extension (digits only).');
  }
  if (options['fraud-check'] && number.startsWith('+')) output.fraudCheck = await guardedRead(spec, context, 'getTelephonyPrefixesSimulateCall', { query: { number } });
  return output;
}

async function commandPrefixesBulk(spec, context, options, flags) {
  const body = readBody(options, 'Prefixes body');
  if (!Array.isArray(body.entities) || !body.entities.length) throw new Error('The body needs "entities": [{"countryCode", "number", "type": "Allow|Block", "action": "Add|Delete"}].');
  const problems = [];
  body.entities.forEach((entry, index) => {
    if (!/^\+?\d{1,4}$/.test(String(entry?.countryCode ?? ''))) problems.push(`entities[${index}].countryCode must be a country calling code.`);
    if (entry?.number !== undefined && !/^\d{0,15}$/.test(String(entry.number))) problems.push(`entities[${index}].number must be digits.`);
  });
  if (problems.length) throw Object.assign(new Error(problems.join(' ')), { problems });
  const deletes = body.entities.filter((entry) => entry.action === 'Delete').length;
  const allows = body.entities.filter((entry) => entry.type === 'Allow' && entry.action !== 'Delete').length;
  return executeRequest(spec, context, 'postTelephonyPrefixesBulk', { body }, flags, {
    entries: body.entities.length,
    warnings: [
      allows ? `${allows} Allow prefix(es) open dialing to those destinations for every user in the org.` : null,
      deletes ? `${deletes} prefix(es) are removed from the fraud lists.` : null,
    ].filter(Boolean),
  });
}

async function commandPrefixSimulate(spec, context, options) {
  const number = String(requireOption(options, 'number')).trim();
  if (!/^\+\d{6,15}$/.test(number)) throw new Error('--number must be E.164 (+ and digits).');
  return { ok: true, dryRun: false, number, result: await readOperation(spec, context, 'getTelephonyPrefixesSimulateCall', { query: { number } }) };
}

// ---- disaster recovery ------------------------------------------------------------

async function commandDisasterRecovery(spec, context, options, flags, action) {
  const reasons = [];
  let operationId;
  let body;
  let pathParams = {};
  if (action === 'route') {
    operationId = 'postTelephonyNumbersRouting';
    body = readBody(options, 'Number routing body', { array: true });
    if (!body.length) throw new Error('The body is a JSON array of {"organizationId", "numberId", "targetRegion"}.');
    reasons.push(`${body.length} number(s) change the org that answers them.`);
  } else if (action === 'route-all') {
    operationId = 'postTelephonyNumbersRoutingAll';
    body = {
      sourceOrganizationId: requireId(requireOption(options, 'source-org-id'), '--source-org-id'),
      switchOrganizationId: requireId(requireOption(options, 'switch-org-id'), '--switch-org-id'),
      targetRegion: String(requireOption(options, 'target-region')),
    };
    reasons.push('Every number of the source org is answered by the switch org from now on.');
  } else if (action === 'reset') {
    operationId = 'postTelephonyNumbersRoutingReset';
    body = { resetOrganizationId: requireId(requireOption(options, 'org-id'), '--org-id') };
    reasons.push('Every number returns to its owning org.');
  } else if (action === 'link-create') {
    operationId = 'postTelephonyOrganizationLink';
    body = { targetOrganizationId: requireId(requireOption(options, 'target-org-id'), '--target-org-id'), targetRegion: String(requireOption(options, 'target-region')) };
  } else if (action === 'link-approve') {
    operationId = 'patchTelephonyOrganizationLinkApproveRequestingOrganizationId';
    pathParams = { requestingOrganizationId: requireId(requireOption(options, 'requesting-org-id'), '--requesting-org-id') };
    const approve = String(requireOption(options, 'approve')).toLowerCase();
    if (!['true', 'false'].includes(approve)) throw new Error('--approve must be true or false.');
    body = { approval: approve === 'true' };
  } else if (action === 'link-delete') {
    operationId = 'deleteTelephonyOrganizationLinkTargetOrganizationId';
    pathParams = { targetOrganizationId: requireId(requireOption(options, 'target-org-id'), '--target-org-id') };
  } else {
    throw new Error(`Unknown disaster recovery action ${action}.`);
  }
  return executeRequest(spec, context, operationId, { pathParams, body }, flags, {
    links: await guardedRead(spec, context, 'getTelephonyOrganizationLink'),
    safetyExtra: { reasons },
  });
}

// ---- SIP troubleshooting ------------------------------------------------------------

function sipFilters(options) {
  const query = {};
  for (const [option, param] of [['conversation-id', 'conversationId'], ['call-id', 'callId'], ['to-user', 'toUser'], ['from-user', 'fromUser'], ['participant-id', 'participantId']]) {
    if (options[option] !== undefined) query[param] = String(options[option]);
  }
  return query;
}

function sipWindow(options) {
  const dateStart = isoOption(options, 'date-start');
  const dateEnd = isoOption(options, 'date-end');
  if (Date.parse(dateEnd) <= Date.parse(dateStart)) throw new Error('--date-end must be after --date-start.');
  return { dateStart, dateEnd };
}

async function commandSipSearch(spec, context, options) {
  const filters = sipFilters(options);
  delete filters.participantId;
  if (!Object.keys(filters).length) throw new Error('Give at least one of --conversation-id, --call-id, --to-user, --from-user.');
  const body = await readOperation(spec, context, 'getTelephonySiptraces', { query: { ...filters, ...sipWindow(options) } });
  const records = Array.isArray(body?.data) ? body.data : [];
  const methods = {};
  for (const record of records) {
    const key = record.method || record.replyReason || 'unknown';
    methods[key] = (methods[key] || 0) + 1;
  }
  return {
    ok: true,
    dryRun: false,
    count: body?.count ?? records.length,
    byMethodOrReply: methods,
    ladder: records.slice(0, 200).map((record) => pick(record, SIP_SAFE_FIELDS)),
    truncated: records.length > 200,
    note: 'Caller and callee numbers, auth fields and raw messages are left out; use sip-download or sip-message (written to a file) for the full exchange.',
  };
}

async function commandSipDownload(spec, context, options, flags) {
  const out = requireOption(options, 'out');
  let downloadId = options['download-id'] !== undefined ? requireId(options['download-id'], '--download-id') : null;
  const result = { ok: true, dryRun: false };
  if (!downloadId) {
    const body = { ...sipFilters(options), ...sipWindow(options) };
    if (Object.keys(body).length <= 2) throw new Error('Give at least one of --conversation-id, --call-id, --to-user, --from-user, --participant-id.');
    const started = await executeRequest(spec, context, 'postTelephonySiptracesDownload', { body }, flags, {
      output: `The PCAP is written to ${out}. It contains full SIP and customer numbers; keep it local and delete it after use.`,
    });
    if (started.dryRun) return started;
    downloadId = started.response?.downloadId;
    if (!downloadId) throw new Error('The PCAP request returned no download id.');
    result.downloadId = downloadId;
  }
  const deadline = Date.now() + (options.wait ? 120000 : 20000);
  let url = null;
  while (Date.now() < deadline) {
    const response = await context.client.request('GET', `/api/v2/telephony/siptraces/download/${encodeURIComponent(downloadId)}`);
    if (response.status === 200 && response.body?.url) {
      url = response.body.url;
      break;
    }
    await sleepFor(context, POLL_INTERVAL_MS);
  }
  if (!url) return { ...result, pending: true, next: `sip-download --download-id ${downloadId} --out ${out} --wait` };
  registerSecret(url);
  const transfer = await context.client.transfer('GET', url);
  result.file = fileReport(writeOutputFile(out, transfer.buffer, { force: Boolean(options.force) }));
  return result;
}

async function commandSipMessage(spec, context, options) {
  const conversationId = requireId(requireOption(options, 'conversation-id'), '--conversation-id');
  const out = requireOption(options, 'out');
  const raw = await rawRead(spec, context, 'getTelephonySipmessagesConversation', { pathParams: { conversationId } });
  let message = raw.text;
  try {
    message = String(JSON.parse(raw.text)?.message ?? '');
  } catch {
    // Not JSON: keep the raw text.
  }
  const file = writeOutputFile(out, message, { force: Boolean(options.force) });
  return {
    ok: true,
    dryRun: false,
    conversationId,
    file: fileReport(file),
    lines: message.split(/\r?\n/).length,
    note: 'The raw SIP message can carry customer numbers and Authorization headers; it is in the file only.',
  };
}

async function commandSipHeaders(spec, context, options) {
  const conversationId = requireId(requireOption(options, 'conversation-id'), '--conversation-id');
  const names = parseList(requireOption(options, 'header'), '--header');
  const refused = names.filter((name) => CREDENTIAL_HEADERS.has(name.toLowerCase()));
  if (refused.length) throw new Error(`Credential headers are never returned: ${refused.join(', ')}.`);
  const identity = names.filter((name) => IDENTITY_HEADERS.has(name.toLowerCase()));
  if (identity.length && !options.out) throw new Error(`${identity.join(', ')} carry customer identity; add --out <file> to write them to a file instead of printing.`);
  const raw = await rawRead(spec, context, 'getTelephonySipmessagesConversationHeaders', { pathParams: { conversationId }, query: { keys: names } });
  let headers = {};
  try {
    headers = JSON.parse(raw.text)?.headers || {};
  } catch {
    headers = {};
  }
  const selected = {};
  for (const name of names) {
    const match = Object.keys(headers).find((key) => key.toLowerCase() === name.toLowerCase());
    if (match !== undefined) selected[match] = headers[match];
  }
  if (options.out) {
    const file = writeOutputFile(options.out, `${JSON.stringify(selected, null, 2)}\n`, { force: Boolean(options.force) });
    return { ok: true, dryRun: false, conversationId, file: fileReport(file), headersFound: Object.keys(selected) };
  }
  return { ok: true, dryRun: false, conversationId, sipHeaders: selected, missing: names.filter((name) => !Object.keys(selected).some((key) => key.toLowerCase() === name.toLowerCase())) };
}

module.exports = {
  CREDENTIAL_HEADERS,
  IDENTITY_HEADERS,
  SIP_SAFE_FIELDS,
  commandDisasterRecovery,
  commandDoctor,
  commandEdgeDiagnostic,
  commandEdgeLogs,
  commandEdgeOfflineConfig,
  commandEdgeReboot,
  commandEdgeService,
  commandEdgeSoftware,
  commandEdgeSoftwareCancel,
  commandEdgeUnpair,
  commandForwarding,
  commandNumberLookup,
  commandOverview,
  commandPhoneReboot,
  commandPrefixSimulate,
  commandPrefixesBulk,
  commandSetupPackage,
  commandSipDownload,
  commandSipHeaders,
  commandSipMessage,
  commandSipSearch,
  commandStation,
  commandWebRtcPhone,
  rawRead,
  sha256,
};
