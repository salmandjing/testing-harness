'use strict';

// The generic resource verbs: list, get, create, update, patch, delete,
// describe, resources, template, search and invoke. Updates merge onto the
// live record, reuse its version, show a structural diff, and read back what
// the server stored.

const fs = require('fs');
const path = require('path');

const {
  ApiError,
  MAX_PAGES,
  applyMutations,
  clone,
  definitionSchema,
  diffObjects,
  entityArray,
  executeRequest,
  fetchAll,
  isPlainObject,
  parseValue,
  pick,
  readBody,
  readJson,
  readOperation,
  requireId,
  requireOption,
  setPath,
  sha256,
  stripReadOnly,
  tryRead,
  writeOutputFile,
} = require('./engine');
const {
  SUBSET_MARKER,
  buildOperationIndex,
  classifySafety,
  operationParameters,
  resolveRef,
  safetyClassOf,
  validateSchema,
} = require('./openapi-operations');
const { BASE_SUMMARY, RESOURCES, findResource, requireOperation, resolveOps } = require('./resources');
const { runChecks } = require('./checks');
const { dependencyScan } = require('./dependencies');
const { assertNoInlineSecrets, withoutSecretValues } = require('./secrets');
const { nonDefaultProperties, propertiesForTrunkWrite, trunkFindings, validateTrunkProperties } = require('./trunks');

const MAX_NUMBER_PLANS = 200;
const MAX_CERTIFICATE_BYTES = 64 * 1024;

// These return credentials or raw SIP and have dedicated commands that write
// to a file instead of printing.
const INVOKE_BLOCKED = new Set([
  'getTelephonyProvidersEdgeSetuppackage',
  'postTelephonyProvidersEdgeOfflineconfiguration',
  'getTelephonySipmessagesConversation',
  'getTelephonySipmessagesConversationHeaders',
  'getTelephonySiptraces',
  'getTelephonySiptracesDownloadDownloadId',
]);

const TEMPLATES = Object.freeze({
  'trunk-base': { op: 'getTelephonyProvidersEdgesTrunkbasesettingsTemplate', query: 'trunkMetabaseId', option: 'metabase-id', definition: 'TrunkBase' },
  'phone-base': { op: 'getTelephonyProvidersEdgesPhonebasesettingsTemplate', query: 'phoneMetabaseId', option: 'metabase-id', definition: 'PhoneBase' },
  phone: { op: 'getTelephonyProvidersEdgesPhonesTemplate', query: 'phoneBaseSettingsId', option: 'phone-base-id', definition: 'Phone' },
  line: { op: 'getTelephonyProvidersEdgesLinesTemplate', query: 'lineBaseSettingsId', option: 'line-base-id', definition: 'Line' },
});

const SEARCH_OPS = Object.freeze({
  site: 'postTelephonyProvidersEdgesSitesSearch',
  'trunk-base': 'postTelephonyProvidersEdgesTrunkbasesettingsSearch',
  trunk: 'postTelephonyProvidersEdgesTrunksSearch',
  location: 'postLocationsSearch',
});

// ---- shared helpers ---------------------------------------------------------

function summarize(resource, record) {
  return pick(record, resource.summaryFields || BASE_SUMMARY);
}

function deepMerge(target, source) {
  if (!isPlainObject(target) || !isPlainObject(source)) return clone(source);
  const output = { ...target };
  for (const [key, value] of Object.entries(source)) {
    output[key] = isPlainObject(value) && isPlainObject(output[key]) ? deepMerge(output[key], value) : clone(value);
  }
  return output;
}

function scopeFor(resource, options) {
  const { ops, variantParams, variant } = resolveOps(resource, options);
  const pathParams = { ...variantParams };
  const missing = [];
  for (const parent of resource.parents || []) {
    if (options[parent.option] === undefined) missing.push(parent);
    else pathParams[parent.param] = requireId(options[parent.option], `--${parent.option}`);
  }
  return { ops, pathParams, missing, variant };
}

function requireScope(resource, scope) {
  if (scope.missing.length) {
    throw new Error(`${resource.label} needs ${scope.missing.map((parent) => `--${parent.option}`).join(' and ')}.`);
  }
}

function idParams(resource, scope, options) {
  if (resource.singleton) return { ...scope.pathParams };
  return { ...scope.pathParams, [resource.idParam]: requireId(requireOption(options, 'id'), '--id') };
}

function queryParamsOf(spec, operationId) {
  const entry = buildOperationIndex(spec).get(operationId);
  return new Set(operationParameters(entry).filter((parameter) => parameter.in === 'query').map((parameter) => parameter.name));
}

function setQueryPairs(options) {
  return (options['set-query'] || []).map((expression) => {
    const separator = expression.indexOf('=');
    if (separator <= 0) throw new Error(`--set-query expects name=value, received "${expression.slice(0, 60)}".`);
    return [expression.slice(0, separator), parseValue(expression.slice(separator + 1))];
  });
}

function buildQuery(spec, operationId, resource, options, { forGet = false } = {}) {
  const allowed = queryParamsOf(spec, operationId);
  const query = {};
  for (const [name, value] of Object.entries(resource.defaultQuery || {})) if (allowed.has(name)) query[name] = value;
  const put = (name, value, source) => {
    if (!allowed.has(name)) throw new Error(`${operationId} does not accept ${source}. Accepted: ${[...allowed].join(', ') || 'none'}.`);
    query[name] = value;
  };
  if (!forGet) {
    if (options.name !== undefined) put('name', String(options.name), '--name');
    if (options['sort-by'] !== undefined) put('sortBy', String(options['sort-by']), '--sort-by');
    if (options['sort-order'] !== undefined) put('sortOrder', String(options['sort-order']), '--sort-order');
    if (options['page-size'] !== undefined) put('pageSize', Number(options['page-size']), '--page-size');
    if (options['page-number'] !== undefined) put('pageNumber', Number(options['page-number']), '--page-number');
  }
  if (options.expand !== undefined) put('expand', options.expand, '--expand');
  for (const [option, param] of Object.entries(resource.filters || {})) {
    if (options[option] === undefined) continue;
    if (forGet && !allowed.has(param)) continue;
    put(param, options[option], `--${option}`);
  }
  for (const [name, value] of setQueryPairs(options)) put(name, value, `--set-query ${name}`);
  return query;
}

function checkHelpers(spec, context, extra = {}) {
  return {
    ...extra,
    listAll: async (operationId, query = {}) => (await fetchAll(spec, context, operationId, { query })).entities,
    read: (operationId, inputs) => readOperation(spec, context, operationId, inputs),
    tryRead: (operationId, inputs) => tryRead(spec, context, operationId, inputs),
  };
}

function locationWritable(record) {
  const output = {
    name: record.name,
    version: record.version,
    state: record.state,
    path: record.path,
    notes: record.notes,
    contactUser: record.contactUser?.id,
    emergencyNumber: record.emergencyNumber ? pick(record.emergencyNumber, ['e164', 'number', 'type']) : undefined,
    address: record.address ? pick(record.address, ['city', 'country', 'state', 'street1', 'street2', 'zipcode']) : undefined,
  };
  return JSON.parse(JSON.stringify(output));
}

function writableBase(spec, resource, record, schema) {
  if (resource.toWritable === 'location') return locationWritable(record);
  if (resource.rawMerge) {
    const output = clone(record) || {};
    delete output.selfUri;
    return output;
  }
  return stripReadOnly(spec, record, schema);
}

function managedRefusal(resource, current) {
  if (resource.managedGuard && current?.managed === true) {
    throw new Error(`${resource.label} ${current.name || current.id} is managed by Genesys (Cloud media / Genesys Cloud Voice) and cannot be changed here.`);
  }
}

function blockedPaths(resource) {
  return resource.blockedSecretPaths || [];
}

/** Read a PEM CA certificate into body.certificate without echoing it. */
function applyCertificateFile(body, options) {
  if (options['certificate-file'] === undefined) return null;
  const resolved = path.resolve(String(options['certificate-file']));
  const stat = fs.statSync(resolved);
  if (!stat.isFile() || stat.size > MAX_CERTIFICATE_BYTES) throw new Error(`--certificate-file must be a PEM file under ${MAX_CERTIFICATE_BYTES} bytes.`);
  const text = fs.readFileSync(resolved, 'utf8');
  if (/PRIVATE KEY/.test(text)) throw new Error('--certificate-file contains a private key. Supply only the public CA certificate.');
  if (!/-----BEGIN CERTIFICATE-----/.test(text)) throw new Error('--certificate-file is not a PEM certificate.');
  body.certificate = text.trim();
  return { file: resolved, bytes: Buffer.byteLength(text), sha256: sha256(Buffer.from(text)) };
}

function fillGreetingOwner(resource, scope, body, context) {
  if (resource.key !== 'greeting') return;
  if (scope.variant === 'user-id') {
    body.ownerType = 'USER';
    body.owner = { id: scope.pathParams.userId };
  } else if (scope.variant === 'group-id') {
    body.ownerType = 'GROUP';
    body.owner = { id: scope.pathParams.groupId };
  } else {
    body.ownerType = 'ORGANIZATION';
    body.owner = { id: context.identity?.org?.id };
  }
}

/** Trunk base bodies are checked against the template of their metabase. */
async function reviewTrunkBase(spec, context, body, options, profile = null) {
  const metabaseId = body?.trunkMetabase?.id;
  if (!metabaseId) throw new Error('A trunk base needs trunkMetabase.id; list them with "list --resource trunk-metabase".');
  const template = await readOperation(spec, context, 'getTelephonyProvidersEdgesTrunkbasesettingsTemplate', { query: { trunkMetabaseId: metabaseId } });
  const errors = validateTrunkProperties(body.properties || {}, template, { allowCustom: Boolean(options['allow-custom']) });
  const findings = trunkFindings(body, { profile, template });
  errors.push(...findings.errors);
  if (errors.length) {
    const error = new Error(`The trunk base was not sent: ${errors.join(' ')}`);
    error.problems = errors;
    throw error;
  }
  return { template, warnings: findings.warnings, highImpact: findings.highImpact };
}

// ---- verbs ------------------------------------------------------------------

async function commandList(spec, context, options) {
  const resource = findResource(requireOption(options, 'resource'));
  if (resource.singleton) throw new Error(`${resource.label} is a single record; use get.`);
  const scope = scopeFor(resource, options);
  let operationId;
  let { pathParams } = scope;
  const listBy = Object.entries(resource.listBy || {}).find(([option]) => options[option] !== undefined);
  if (listBy) {
    operationId = listBy[1].op;
    pathParams = { ...pathParams, [listBy[1].param]: requireId(options[listBy[0]], `--${listBy[0]}`) };
  } else if (scope.missing.length && scope.ops.listAll) {
    operationId = scope.ops.listAll;
  } else {
    requireScope(resource, scope);
    operationId = requireOperation(resource, scope.ops, 'list');
  }
  const query = buildQuery(spec, operationId, resource, listBy ? { ...options, [listBy[0]]: undefined } : options);
  const listing = await fetchAll(spec, context, operationId, { query, pathParams }, { all: Boolean(options.all), maxPages: MAX_PAGES });
  return {
    ok: true,
    dryRun: false,
    resource: resource.key,
    operationId,
    total: listing.total,
    count: listing.entities.length,
    truncated: listing.truncated,
    more: listing.truncated && !options.all ? 'More pages exist; add --all or --page-number.' : undefined,
    entities: options.raw ? listing.entities : listing.entities.map((item) => summarize(resource, item)),
  };
}

async function commandGet(spec, context, options) {
  const resource = findResource(requireOption(options, 'resource'));
  const scope = scopeFor(resource, options);
  requireScope(resource, scope);
  const operationId = requireOperation(resource, scope.ops, 'get');
  const pathParams = idParams(resource, scope, options);
  const query = buildQuery(spec, operationId, resource, options, { forGet: true });
  const record = await readOperation(spec, context, operationId, { pathParams, query });
  return { ok: true, dryRun: false, resource: resource.key, operationId, summary: summarize(resource, record), record };
}

async function probeFailedCreate(spec, context, resource, scope, name) {
  const advice = 'Do not retry blindly. If a record was stored, inspect it by id before creating it again.';
  if (!name || !scope.ops.list) return [{ reason: 'The create failed with a server error and may still have been stored.', advice }];
  try {
    const query = queryParamsOf(spec, scope.ops.list).has('name') ? { name: String(name) } : {};
    const listing = await fetchAll(spec, context, scope.ops.list, { query, pathParams: scope.pathParams }, { maxPages: 5 });
    const stored = listing.entities.filter((item) => String(item.name || '').toLowerCase() === String(name).toLowerCase());
    if (!stored.length) return [{ reason: `The create failed with a server error and no record named "${name}" exists. A retry is reasonable once the cause is understood.` }];
    return [{ reason: `The create failed with a server error, but ${stored.length} record(s) named "${name}" exist.`, stored: stored.map((item) => ({ id: item.id, name: item.name })), advice }];
  } catch {
    return [{ reason: `The create failed with a server error; looking up "${name}" afterwards also failed.`, advice }];
  }
}

async function commandCreate(spec, context, options, flags) {
  const resource = findResource(requireOption(options, 'resource'));
  const scope = scopeFor(resource, options);
  requireScope(resource, scope);
  if (resource.strategy === 'collection') return collectionWrite(spec, context, resource, scope, options, flags, 'create');
  const operationId = requireOperation(resource, scope.ops, 'create');
  const body = readBody(options);
  const certificate = applyCertificateFile(body, options);
  applyMutations(body, options, { blockedSecretPaths: blockedPaths(resource) });
  delete body.id;
  delete body.version;
  fillGreetingOwner(resource, scope, body, context);

  const warnings = await runChecks(resource.checks, body, checkHelpers(spec, context, { mode: 'create', siteId: scope.pathParams.siteId }));
  const safetyExtra = { reasons: [] };
  let trunkReview = null;
  if (resource.key === 'trunk-base') {
    trunkReview = await reviewTrunkBase(spec, context, body, options);
    warnings.push(...trunkReview.warnings);
    if (trunkReview.highImpact.length) {
      safetyExtra.highImpact = true;
      safetyExtra.reasons.push(...trunkReview.highImpact);
    }
  }
  let result;
  try {
    result = await executeRequest(spec, context, operationId, { pathParams: scope.pathParams, body }, flags, {
      resource: resource.key,
      certificate: certificate || undefined,
      nonDefaultProperties: trunkReview ? nonDefaultProperties(body.properties) : undefined,
      warnings: [...warnings, resource.notes].filter(Boolean),
      safetyExtra,
    });
  } catch (error) {
    if (error instanceof ApiError && error.status >= 500) error.problems = await probeFailedCreate(spec, context, resource, scope, body.name);
    throw error;
  }
  if (!result.dryRun && scope.ops.get && resource.idParam && result.response?.id) {
    const verified = await readOperation(spec, context, scope.ops.get, { pathParams: { ...scope.pathParams, [resource.idParam]: result.response.id } });
    result.verification = summarize(resource, verified);
  }
  if (!result.dryRun) result.summary = summarize(resource, result.response);
  delete result.response;
  return result;
}

async function commandUpdate(spec, context, options, flags) {
  const resource = findResource(requireOption(options, 'resource'));
  const scope = scopeFor(resource, options);
  requireScope(resource, scope);
  if (resource.strategy === 'collection') return collectionWrite(spec, context, resource, scope, options, flags, 'update');
  const operationId = requireOperation(resource, scope.ops, 'update');
  const getOperation = requireOperation(resource, scope.ops, 'get');
  const pathParams = idParams(resource, scope, options);
  const current = await readOperation(spec, context, getOperation, { pathParams });
  managedRefusal(resource, current);

  const schema = definitionSchema(spec, resource.definition);
  const base = writableBase(spec, resource, current, schema);
  const overrides = readBody(options);
  if (options.replace && !options.body) throw new Error('--replace requires --body.');
  validateSchema(spec, overrides, schema, 'body', 0, { skipRequired: true });
  const setProbe = {};
  for (const expression of options.set || []) {
    const separator = expression.indexOf('=');
    if (separator > 0) setPath(setProbe, expression.slice(0, separator), parseValue(expression.slice(separator + 1)));
  }
  validateSchema(spec, setProbe, schema, 'body', 0, { skipRequired: true });

  const body = options.replace ? clone(overrides) : deepMerge(clone(base), overrides);
  applyMutations(body, options, { blockedSecretPaths: blockedPaths(resource) });
  if (resource.versioned && current?.version !== undefined) {
    const expected = options['expect-version'];
    if (expected !== undefined && Number(expected) !== Number(current.version)) {
      throw new Error(`Version mismatch: expected ${expected}, the current record is at version ${current.version}.`);
    }
    // The server compares the submitted version with the stored one, so a
    // version copied from a file or an earlier read fails the whole write.
    body.version = current.version;
  }
  // Genesys trunk PUT still expects the resource id in the body even though the
  // OpenAPI schema marks it readOnly; omitting it yields HTTP 400 bad.request.
  if (resource.key === 'trunk-base' && current?.id && body.id === undefined) {
    body.id = current.id;
  }
  const attemptedImmutable = (resource.immutable || []).filter((field) => JSON.stringify(base?.[field]) !== JSON.stringify(body?.[field]));

  const warnings = await runChecks(resource.checks, body, checkHelpers(spec, context, {
    mode: 'update',
    current,
    currentId: current?.id,
    siteId: scope.pathParams.siteId,
  }));
  const safetyExtra = { reasons: [] };
  if (resource.key === 'trunk-base') {
    const review = await reviewTrunkBase(spec, context, body, options);
    warnings.push(...review.warnings);
    if (review.highImpact.length) {
      safetyExtra.highImpact = true;
      safetyExtra.reasons.push(...review.highImpact);
    }
  }

  const changes = diffObjects(base, body).filter((change) => change.path !== 'version');
  if (!changes.length) {
    return { ok: true, dryRun: false, noop: true, resource: resource.key, summary: summarize(resource, current), note: 'The requested values already match the current record.' };
  }
  if (resource.key === 'trunk-base' && body.properties) {
    let template = null;
    if (body?.trunkMetabase?.id) {
      template = await readOperation(spec, context, 'getTelephonyProvidersEdgesTrunkbasesettingsTemplate', { query: { trunkMetabaseId: body.trunkMetabase.id } });
    }
    body.properties = propertiesForTrunkWrite(body.properties, template);
  }
  const result = await executeRequest(spec, context, operationId, { pathParams, body }, flags, {
    resource: resource.key,
    merged: !options.replace,
    version: body.version ?? null,
    changes,
    warnings: [
      options.replace ? 'A literal --replace body erases every property it does not restate. The version was still taken from the live record.' : null,
      attemptedImmutable.length ? `These properties are fixed after creation and the change will be rejected or ignored: ${attemptedImmutable.join(', ')}.` : null,
      ...warnings,
      resource.notes || null,
    ].filter(Boolean),
    safetyExtra,
  }, { allowUnknown: true });

  if (!result.dryRun) {
    const verified = await readOperation(spec, context, getOperation, { pathParams });
    const remaining = diffObjects(writableBase(spec, resource, verified, schema), body).filter((change) => change.path !== 'version');
    result.verification = { summary: summarize(resource, verified), unappliedChanges: remaining };
    if (remaining.length) result.verification.note = 'The read-back differs from the submitted body. The API normalized or ignored these fields.';
  }
  delete result.response;
  return result;
}

async function commandPatch(spec, context, options, flags) {
  const resource = findResource(requireOption(options, 'resource'));
  const scope = scopeFor(resource, options);
  requireScope(resource, scope);
  const operationId = requireOperation(resource, scope.ops, 'patch');
  const pathParams = idParams(resource, scope, options);
  const current = scope.ops.get ? await readOperation(spec, context, scope.ops.get, { pathParams }) : null;
  managedRefusal(resource, current);
  const body = readBody(options);
  applyMutations(body, options, { blockedSecretPaths: blockedPaths(resource) });
  if (!Object.keys(body).length) throw new Error('A patch needs at least one --set or a --body.');
  if (resource.versioned && current?.version !== undefined && body.version === undefined) body.version = current.version;
  const warnings = await runChecks(resource.checks, { ...(current || {}), ...body }, checkHelpers(spec, context, { mode: 'patch', current, currentId: current?.id }));
  const result = await executeRequest(spec, context, operationId, { pathParams, body }, flags, {
    resource: resource.key,
    before: current ? summarize(resource, current) : undefined,
    changes: current ? diffObjects(pick(current, Object.keys(body)), body).filter((change) => change.path !== 'version') : undefined,
    warnings: [...warnings, resource.notes].filter(Boolean),
  });
  if (!result.dryRun && scope.ops.get) result.verification = summarize(resource, await readOperation(spec, context, scope.ops.get, { pathParams }));
  delete result.response;
  return result;
}

async function commandDelete(spec, context, options, flags) {
  const resource = findResource(requireOption(options, 'resource'));
  const scope = scopeFor(resource, options);
  requireScope(resource, scope);
  if (resource.strategy === 'collection') return collectionWrite(spec, context, resource, scope, options, flags, 'delete');
  const operationId = requireOperation(resource, scope.ops, 'remove');
  const pathParams = idParams(resource, scope, options);
  const current = scope.ops.get ? await readOperation(spec, context, scope.ops.get, { pathParams }) : null;
  managedRefusal(resource, current);
  const dependencies = options['skip-dependency-scan'] || !resource.dependencyScan
    ? { applicable: Boolean(resource.dependencyScan), skipped: Boolean(options['skip-dependency-scan']) }
    : await dependencyScan(spec, context, resource, pathParams[resource.idParam], current);

  // A dry run still shows the scan; only an actual apply is blocked, so the
  // user sees what they would break before deciding.
  if (dependencies.references?.length && options['confirm-apply'] && !options.force) {
    throw new Error(`${resource.label} ${current?.name || pathParams[resource.idParam]} is still referenced (${dependencies.references.length} reference(s), see a dry run). Detach them first, or pass --force to delete anyway.`);
  }
  const result = await executeRequest(spec, context, operationId, { pathParams }, flags, {
    resource: resource.key,
    before: current ? summarize(resource, current) : undefined,
    dependencies,
    warning: resource.singleton
      ? 'This removes the overrides and restores the platform defaults.'
      : 'This delete cannot be undone through the Platform API.',
  });
  if (!result.dryRun && !resource.singleton && scope.ops.get) {
    const read = await tryRead(spec, context, scope.ops.get, { pathParams });
    result.verification = read.ok
      ? { absent: false, state: read.body?.state ?? null, note: 'The record is still readable; deletes of telephony objects are often asynchronous or soft (state "deleted").' }
      : { absent: read.status === 404, status: read.status };
  }
  delete result.response;
  return result;
}

// ---- number plans: the whole list is replaced at once --------------------------

function keepId(stripped, original) {
  return original?.id ? { id: original.id, ...stripped } : stripped;
}

async function writableNumberPlans(spec, context, siteId) {
  const plans = entityArray(await readOperation(spec, context, 'getTelephonyProvidersEdgesSiteNumberplans', { pathParams: { siteId } }));
  const schema = definitionSchema(spec, 'NumberPlan');
  return { plans, writable: plans.map((plan) => keepId(stripReadOnly(spec, plan, schema), plan)) };
}

function planSummary(plan) {
  return pick(plan, ['id', 'name', 'classification', 'matchType', 'match', 'normalizedFormat', 'numbers', 'digitLength', 'priority']);
}

async function collectionWrite(spec, context, resource, scope, options, flags, mode) {
  const siteId = scope.pathParams.siteId;
  const { writable } = await writableNumberPlans(spec, context, siteId);
  const schema = definitionSchema(spec, 'NumberPlan');
  let next;
  let changes;
  let destructive = false;
  if (mode === 'create') {
    const body = readBody(options);
    applyMutations(body, options);
    delete body.id;
    delete body.version;
    validateSchema(spec, body, schema, 'body');
    if (writable.some((plan) => String(plan.name).toLowerCase() === String(body.name).toLowerCase())) throw new Error(`Site already has a number plan named "${body.name}"; use update.`);
    next = [...writable, body];
    changes = [{ path: '(new number plan)', after: planSummary(body) }];
  } else {
    const id = requireId(requireOption(options, 'id'), '--id');
    const index = writable.findIndex((plan) => plan.id === id);
    if (index === -1) throw new Error(`Number plan ${id} is not on site ${siteId}.`);
    if (mode === 'update') {
      const overrides = readBody(options);
      validateSchema(spec, overrides, schema, 'body', 0, { skipRequired: true });
      const merged = applyMutations(deepMerge(clone(writable[index]), overrides), options);
      changes = diffObjects(writable[index], merged).filter((change) => change.path !== 'version');
      if (!changes.length) return { ok: true, dryRun: false, noop: true, resource: resource.key, summary: planSummary(writable[index]) };
      next = writable.map((plan, position) => (position === index ? merged : plan));
    } else {
      destructive = true;
      changes = [{ path: '(removed number plan)', before: planSummary(writable[index]) }];
      next = writable.filter((_, position) => position !== index);
    }
  }
  if (next.length > MAX_NUMBER_PLANS) throw new Error(`A site holds at most ${MAX_NUMBER_PLANS} number plans.`);
  const result = await executeRequest(spec, context, 'putTelephonyProvidersEdgesSiteNumberplans', { pathParams: { siteId }, body: next }, flags, {
    resource: resource.key,
    strategy: 'The whole number plan list is replaced; every plan not listed is removed.',
    plansBefore: writable.length,
    plansAfter: next.length,
    changes,
    warnings: [resource.notes, 'Number plans decide the classification of every dialed number at the site; check them afterwards with dial-trace.'],
    safetyExtra: destructive ? { destructive: true, reasons: ['A number plan is removed from the site.'] } : undefined,
  }, { allowUnknown: true });
  if (!result.dryRun) {
    const after = await writableNumberPlans(spec, context, siteId);
    result.verification = { plans: after.plans.length, list: after.plans.map(planSummary) };
  }
  delete result.response;
  return result;
}

// ---- catalog and discovery ------------------------------------------------------

function writableFields(spec, definitionName) {
  if (!definitionName) return null;
  const schema = resolveRef(spec, spec.definitions?.[definitionName] || {});
  const required = new Set(schema.required || []);
  const output = {};
  for (const [key, property] of Object.entries(schema.properties || {})) {
    if (property.readOnly || key === 'selfUri') continue;
    const target = property.$ref ? property.$ref.split('/').pop() : property.type === 'array' && property.items?.$ref ? `${property.items.$ref.split('/').pop()}[]` : property.type;
    output[key] = `${target || 'object'}${property.enum ? ` (${property.enum.join('|')})` : ''}${required.has(key) ? ' required' : ''}`;
  }
  return output;
}

function commandDescribe(spec, options) {
  const resource = findResource(requireOption(options, 'resource'));
  const index = buildOperationIndex(spec);
  const describeOps = (ops) => Object.fromEntries(Object.entries(ops).filter(([, id]) => id).map(([verb, id]) => {
    const entry = index.get(id);
    return [verb, { operationId: id, method: entry.method.toUpperCase(), path: entry.apiPath, safety: safetyClassOf(spec, id) }];
  }));
  return {
    ok: true,
    dryRun: false,
    resource: resource.key,
    label: resource.label,
    aliases: resource.aliases || [],
    parents: (resource.parents || []).map((parent) => `--${parent.option}`),
    variants: Object.fromEntries(Object.entries(resource.variants || {}).map(([option, variant]) => [`--${option}`, describeOps(variant.ops)])),
    listBy: Object.fromEntries(Object.entries(resource.listBy || {}).map(([option, item]) => [`--${option}`, item.op])),
    singleton: Boolean(resource.singleton),
    operations: describeOps(resource.ops),
    filters: Object.fromEntries(Object.entries(resource.filters || {}).map(([option, param]) => [`--${option}`, param])),
    versioned: Boolean(resource.versioned),
    immutable: resource.immutable || [],
    writableFields: writableFields(spec, resource.createDefinition || resource.definition),
    summaryFields: resource.summaryFields || BASE_SUMMARY,
    notes: resource.notes || null,
  };
}

function commandResources() {
  return {
    ok: true,
    dryRun: false,
    count: RESOURCES.length,
    resources: RESOURCES.map((resource) => ({
      key: resource.key,
      label: resource.label,
      verbs: Object.keys(resource.ops).filter((verb) => resource.ops[verb]).map((verb) => ({ remove: 'delete', listAll: 'list', replaceAll: 'create/update/delete' }[verb] || verb)),
      needs: (resource.parents || []).map((parent) => `--${parent.option}`),
      variants: Object.keys(resource.variants || {}).map((option) => `--${option}`),
    })),
  };
}

function commandEndpoints(spec) {
  const marker = spec[SUBSET_MARKER];
  const index = buildOperationIndex(spec);
  const groups = {};
  for (const [group, ids] of Object.entries(marker.groups)) {
    groups[group] = ids.map((id) => {
      const entry = index.get(id);
      return { operationId: id, method: entry.method.toUpperCase(), path: entry.apiPath, safety: safetyClassOf(spec, id), permissions: entry.operation['x-inin-requires-permissions']?.permissions || [] };
    });
  }
  return { ok: true, dryRun: false, fetchedAt: marker.fetchedAt, sourceSha256: marker.sourceSha256, operations: index.size, groups, excluded: marker.excluded };
}

function commandSpecInfo(spec, options) {
  const operationId = requireOption(options, 'operation');
  const entry = buildOperationIndex(spec).get(String(operationId));
  if (!entry) throw new Error(`${operationId} is not allowlisted. Run "endpoints".`);
  const body = operationParameters(entry).find((parameter) => parameter.in === 'body');
  const bodyName = body?.schema?.$ref?.split('/').pop() || (body?.schema?.items?.$ref ? `${body.schema.items.$ref.split('/').pop()}[]` : null);
  return {
    ok: true,
    dryRun: false,
    operationId,
    method: entry.method.toUpperCase(),
    path: entry.apiPath,
    summary: entry.operation.summary,
    description: entry.operation.description,
    safety: safetyClassOf(spec, operationId),
    permissions: entry.operation['x-inin-requires-permissions'] || null,
    parameters: operationParameters(entry).filter((parameter) => parameter.in !== 'body').map((parameter) => ({ name: parameter.name, in: parameter.in, type: parameter.type, required: Boolean(parameter.required), enum: parameter.enum || parameter.items?.enum })),
    body: bodyName,
    bodyFields: bodyName ? writableFields(spec, bodyName.replace(/\[\]$/, '')) : null,
    invokeBlocked: INVOKE_BLOCKED.has(operationId) || undefined,
  };
}

async function commandTemplate(spec, context, options) {
  const key = findResource(requireOption(options, 'resource')).key;
  const template = TEMPLATES[key];
  if (!template) throw new Error(`Templates exist for: ${Object.keys(TEMPLATES).join(', ')}.`);
  const record = await readOperation(spec, context, template.op, { query: { [template.query]: requireId(requireOption(options, template.option), `--${template.option}`) } });
  const editable = withoutSecretValues(stripReadOnly(spec, record, definitionSchema(spec, template.definition)));
  if (options.out) {
    const file = writeOutputFile(options.out, `${JSON.stringify(editable, null, 2)}\n`, { force: Boolean(options.force) });
    return { ok: true, dryRun: false, resource: key, file, next: `Edit the file, then: create --resource ${key} --body ${file.path}` };
  }
  return { ok: true, dryRun: false, resource: key, template: editable };
}

async function commandSearch(spec, context, options) {
  const key = String(requireOption(options, 'resource'));
  const operationId = SEARCH_OPS[findResource(key).key];
  if (!operationId) throw new Error(`Search exists for: ${Object.keys(SEARCH_OPS).join(', ')}.`);
  let body;
  if (options.body) {
    body = readJson(options.body, 'Search body');
    assertNoInlineSecrets(body, '--body');
  } else {
    const field = String(requireOption(options, 'field'));
    const value = String(requireOption(options, 'value'));
    body = {
      pageSize: Number(options['page-size'] || 25),
      pageNumber: Number(options['page-number'] || 1),
      query: [{ type: String(options['match-type'] || 'CONTAINS').toUpperCase(), fields: [field], value }],
    };
  }
  const response = await readOperation(spec, context, operationId, { body });
  return { ok: true, dryRun: false, operationId, total: response?.total ?? null, pageCount: response?.pageCount ?? null, results: entityArray(response) };
}

async function commandInvoke(spec, context, options, flags) {
  const operationId = String(requireOption(options, 'operation'));
  if (INVOKE_BLOCKED.has(operationId)) throw new Error(`${operationId} returns credentials or raw SIP; use its dedicated command, which writes to a file.`);
  const pathParams = {};
  for (const expression of options['path-param'] || []) {
    const separator = expression.indexOf('=');
    if (separator <= 0) throw new Error('--path-param expects name=value.');
    pathParams[expression.slice(0, separator)] = requireId(expression.slice(separator + 1), `--path-param ${expression.slice(0, separator)}`);
  }
  const query = Object.fromEntries(setQueryPairs(options));
  let body;
  if (options.body || options.set || options['secret-env']) {
    body = options.body ? readJson(options.body, 'Request body') : {};
    assertNoInlineSecrets(body, '--body');
    if (isPlainObject(body)) applyMutations(body, options);
  }
  const entry = buildOperationIndex(spec).get(operationId);
  if (!entry) throw new Error(`${operationId} is not allowlisted. Run "endpoints".`);
  const write = classifySafety({ operationId, method: entry.method.toUpperCase() }).write;
  if (!write) {
    return { ok: true, dryRun: false, operationId, response: await readOperation(spec, context, operationId, { pathParams, query, body }) };
  }
  return executeRequest(spec, context, operationId, { pathParams, query, body }, flags, {
    warnings: ['invoke bypasses the merge, checks and read-back of the resource verbs; prefer update/create where a resource exists.'],
  });
}

module.exports = {
  INVOKE_BLOCKED,
  TEMPLATES,
  checkHelpers,
  commandCreate,
  commandDelete,
  commandDescribe,
  commandEndpoints,
  commandGet,
  commandInvoke,
  commandList,
  commandPatch,
  commandResources,
  commandSearch,
  commandSpecInfo,
  commandTemplate,
  commandUpdate,
  deepMerge,
  planSummary,
  reviewTrunkBase,
  summarize,
  writableNumberPlans,
};
