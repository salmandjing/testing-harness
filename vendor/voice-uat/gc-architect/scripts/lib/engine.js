'use strict';

// Generic CLI engine shared by every gc-architect command: argument parsing,
// credential context, org identity, dry-run plans, validated requests,
// paging, and the resource verbs (list/get/create/update/delete).

const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const { resolveMcpCredentials } = require('./mcp-credentials');
const { resolveTarget } = require('./regions');
const { ApiError, GenesysClient, isSecretKey, sanitizedValue } = require('./genesys-client');
const {
  bodySchemaFor,
  buildOperationIndex,
  classifySafety,
  confirmationsSatisfied,
  missingConfirmations,
  operationParameters,
  pagingMode,
  projectToSchema,
  queryParameterNames,
  requiredConfirmations,
  resolveRef,
  safetyClassOf,
  validateAndBuild,
} = require('./openapi-operations');
const { requireOperation } = require('./resources');
const { assertNoInlineSecrets, injectSecrets, registerSecret, setPath } = require('./secrets');

const BOOLEAN_FLAGS = new Set([
  'help',
  'check-refs',
  'exact',
  'errors-only',
  'confirm-apply',
  'confirm-delete',
  'confirm-high-impact',
  'all',
  'all-types',
  'include-deleted',
  'include-system',
  'create-stubs',
  'no-backup',
  'skip-lint',
  'force',
  'results',
  'cancel',
  'probe',
  'list',
  'system',
  'rebuild',
  'characteristics',
  'capabilities',
  'any-type',
  'allow-consumers',
  'async',
  'raw',
  'strict',
  'all-categories',
  'allow-drop',
  'allow-any-flow',
  'tts-default',
  'require-screen-pop',
  'skip-input-check',
  'reset-descriptions',
  'multi-turn',
]);
const REPEATABLE = new Set(['set', 'unset', 'secret-env', 'query', 'path', 'sub', 'say', 'input', 'intent-category', 'intent', 'route', 'tts', 'stt', 'screen-pop-input', 'input-var', 'output-var', 'json-field', 'require-input']);
const MAX_PAGES = 25;
const SAFE_ID = /^[A-Za-z0-9][A-Za-z0-9._:@+-]{0,127}$/;
const BODY_PATH = /^[A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+)*$/;
const MAX_JSON_BYTES = 5 * 1024 * 1024;

// ---- argument helpers -------------------------------------------------------

function parseArgs(argv) {
  const command = argv[0] || 'help';
  const options = {};
  for (let index = 1; index < argv.length; index += 1) {
    const token = argv[index];
    if (!token.startsWith('--')) throw new Error(`Unexpected argument: ${token.slice(0, 40)}`);
    const name = token.slice(2);
    if (BOOLEAN_FLAGS.has(name)) {
      options[name] = true;
      continue;
    }
    const value = argv[index + 1];
    if (value === undefined || (value.startsWith('--') && value.length > 2)) throw new Error(`Missing value for --${name}`);
    if (REPEATABLE.has(name)) {
      if (!options[name]) options[name] = [];
      options[name].push(value);
    } else {
      if (options[name] !== undefined) throw new Error(`--${name} was given more than once.`);
      options[name] = value;
    }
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

function requireId(value, name, pattern = SAFE_ID) {
  const text = String(value ?? '').trim();
  if (!pattern.test(text)) throw new Error(`${name} is not a valid id.`);
  return text;
}

function optionalId(options, name) {
  return options[name] === undefined ? undefined : requireId(options[name], `--${name}`);
}

function parseList(value, name) {
  const items = String(value).split(',').map((item) => item.trim()).filter(Boolean);
  if (!items.length) throw new Error(`${name} must contain at least one value.`);
  return [...new Set(items)];
}

function parseBoolean(value, name) {
  const text = String(value).trim().toLowerCase();
  if (['true', 'yes', 'on', '1'].includes(text)) return true;
  if (['false', 'no', 'off', '0'].includes(text)) return false;
  throw new Error(`${name} must be true or false.`);
}

function parseInteger(value, name, { min = 0, max = Number.MAX_SAFE_INTEGER } = {}) {
  const text = String(value).trim();
  if (!/^-?\d+$/.test(text)) throw new Error(`${name} must be an integer.`);
  const number = Number(text);
  if (number < min || number > max) throw new Error(`${name} must be between ${min} and ${max}.`);
  return number;
}

function parseEnum(value, name, allowed) {
  const text = String(value).trim();
  const match = allowed.find((item) => item.toLowerCase() === text.toLowerCase());
  if (!match) throw new Error(`${name} must be one of: ${allowed.join(', ')}.`);
  return match;
}

function parsePairs(list, name) {
  const output = {};
  for (const item of list || []) {
    const separator = String(item).indexOf('=');
    if (separator <= 0) throw new Error(`${name} takes name=value.`);
    const key = item.slice(0, separator).trim();
    const value = item.slice(separator + 1);
    if (output[key] === undefined) output[key] = value;
    else output[key] = [].concat(output[key], value);
  }
  return output;
}

function statFile(filePath, label, maxBytes) {
  const resolved = path.resolve(String(filePath));
  let stat;
  try {
    stat = fs.statSync(resolved);
  } catch {
    throw new Error(`${label} not found: ${resolved}`);
  }
  if (!stat.isFile()) throw new Error(`${label} is not a file: ${resolved}`);
  if (stat.size > maxBytes) throw new Error(`${label} exceeds ${maxBytes} bytes.`);
  return { resolved, size: stat.size };
}

function readJson(filePath, label) {
  const { resolved } = statFile(filePath, label, MAX_JSON_BYTES);
  try {
    return JSON.parse(fs.readFileSync(resolved, 'utf8'));
  } catch (error) {
    if (error instanceof SyntaxError) throw new Error(`${label} is not valid JSON: ${resolved}`);
    throw error;
  }
}

function readObjectBody(filePath, label) {
  const body = readJson(filePath, label);
  if (!body || typeof body !== 'object' || Array.isArray(body)) throw new Error(`${label} must be a JSON object.`);
  return body;
}

function readTextFile(filePath, label, maxBytes) {
  const { resolved, size } = statFile(filePath, label, maxBytes);
  return { resolved, size, text: fs.readFileSync(resolved, 'utf8') };
}

function readBinaryFile(filePath, label, maxBytes) {
  const { resolved, size } = statFile(filePath, label, maxBytes);
  return { resolved, size, buffer: fs.readFileSync(resolved) };
}

function sha256(buffer) {
  return crypto.createHash('sha256').update(buffer).digest('hex');
}

/** Write a local output file; refuses to overwrite unless force is set. */
function writeOutputFile(target, content, { force = false } = {}) {
  const resolved = path.resolve(String(target));
  if (fs.existsSync(resolved)) {
    if (!force) throw new Error(`Refusing to overwrite ${resolved}; pass --force or choose another path.`);
    if (!fs.statSync(resolved).isFile()) throw new Error(`${resolved} exists and is not a file.`);
  }
  fs.mkdirSync(path.dirname(resolved), { recursive: true });
  const buffer = Buffer.isBuffer(content) ? content : Buffer.from(String(content), 'utf8');
  const temporary = `${resolved}.${process.pid}.tmp`;
  fs.writeFileSync(temporary, buffer);
  fs.renameSync(temporary, resolved);
  return { path: resolved, bytes: buffer.length, sha256: sha256(buffer) };
}

function safeFileName(name, fallback = 'flow') {
  const cleaned = String(name || '').normalize('NFKD').replace(/[^A-Za-z0-9._ -]+/g, '_').replace(/\s+/g, ' ').trim().slice(0, 120);
  return cleaned && !/^\.+$/.test(cleaned) ? cleaned : fallback;
}

function flagsFrom(options) {
  return {
    confirmApply: Boolean(options['confirm-apply']),
    confirmDelete: Boolean(options['confirm-delete']),
    confirmHighImpact: Boolean(options['confirm-high-impact']),
  };
}

// ---- object helpers ---------------------------------------------------------

function isPlainObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function clone(value) {
  return value === undefined ? undefined : JSON.parse(JSON.stringify(value));
}

function deepMerge(base, overlay) {
  if (!isPlainObject(base) || !isPlainObject(overlay)) return clone(overlay);
  const output = { ...clone(base) };
  for (const [key, value] of Object.entries(overlay)) {
    output[key] = isPlainObject(value) && isPlainObject(base[key]) ? deepMerge(base[key], value) : clone(value);
  }
  return output;
}

function getPath(value, dottedPath) {
  let cursor = value;
  for (const part of dottedPath.split('.')) {
    if (cursor === null || cursor === undefined) return undefined;
    cursor = cursor[part];
  }
  return cursor;
}

function unsetPath(target, dottedPath) {
  const parts = dottedPath.split('.');
  let cursor = target;
  for (const part of parts.slice(0, -1)) {
    if (!isPlainObject(cursor[part])) return false;
    cursor = cursor[part];
  }
  const last = parts[parts.length - 1];
  if (!(last in cursor)) return false;
  delete cursor[last];
  return true;
}

function isSecretPath(dottedPath) {
  return String(dottedPath).split(/[.[\]]/).filter(Boolean).some((part) => isSecretKey(part));
}

function diffObjects(before, after, prefix = '', output = []) {
  if (isPlainObject(before) && isPlainObject(after)) {
    for (const key of new Set([...Object.keys(before), ...Object.keys(after)])) {
      diffObjects(before[key], after[key], prefix ? `${prefix}.${key}` : key, output);
    }
    return output;
  }
  if (JSON.stringify(before) !== JSON.stringify(after)) output.push({ path: prefix || '(root)', before, after });
  return output;
}

function leafPaths(value, prefix = '', output = []) {
  if (isPlainObject(value) && Object.keys(value).length) {
    for (const [key, child] of Object.entries(value)) leafPaths(child, prefix ? `${prefix}.${key}` : key, output);
  } else if (prefix) {
    output.push(prefix);
  }
  return output;
}

function redactChanges(changes, secrets) {
  return changes.map((change) => (isSecretPath(change.path)
    ? { path: change.path, before: '[REDACTED]', after: '[REDACTED]' }
    : { path: change.path, before: sanitizedValue(change.before, secrets), after: sanitizedValue(change.after, secrets) }));
}

function summarize(record, fields) {
  if (!record || typeof record !== 'object' || !fields) return record;
  const output = {};
  for (const field of fields) {
    const value = getPath(record, field);
    if (value !== undefined) output[field] = value;
  }
  return output;
}

function applySets(body, sets) {
  for (const raw of sets || []) {
    const text = String(raw);
    const jsonIndex = text.indexOf(':=');
    const plainIndex = text.indexOf('=');
    const isJson = jsonIndex > 0 && (plainIndex === -1 || jsonIndex < plainIndex);
    const separator = isJson ? jsonIndex : plainIndex;
    if (separator <= 0) throw new Error('--set takes path=value (string) or path:=json.');
    const bodyPath = text.slice(0, separator).trim();
    if (!BODY_PATH.test(bodyPath)) throw new Error(`--set path is invalid: ${bodyPath}`);
    if (isSecretPath(bodyPath)) {
      throw new Error(
        `--set ${bodyPath} names a secret-bearing field. The value was passed on the command line, `
        + 'so treat it as exposed and rotate it. Supply it with --secret-env '
        + `${bodyPath}=<ENV_VAR> from a secret manager instead.`,
      );
    }
    const rawValue = text.slice(separator + (isJson ? 2 : 1));
    let value = rawValue;
    if (isJson) {
      try {
        value = JSON.parse(rawValue);
      } catch {
        throw new Error(`--set ${bodyPath}:= needs valid JSON.`);
      }
    }
    setPath(body, bodyPath, value);
  }
  return body;
}

// ---- context, plans, requests ----------------------------------------------

let activeContext = null;

function createContext(options, dependencies = {}) {
  const source = options.credentials || 'mcp';
  if (!['mcp', 'env'].includes(source)) {
    throw new Error(`--credentials must be "mcp" or "env", not "${String(source).slice(0, 20)}".`);
  }
  if (source === 'env' && options['mcp-config']) throw new Error('--credentials env and --mcp-config are mutually exclusive.');
  if (source === 'env' && options['mcp-server']) throw new Error('--credentials env and --mcp-server are mutually exclusive.');
  const credentials = (dependencies.resolveCredentials || resolveMcpCredentials)({
    configPath: options['mcp-config'],
    serverName: options['mcp-server'],
    source,
  });
  registerSecret(credentials.clientId);
  registerSecret(credentials.clientSecret);
  const region = (dependencies.resolveRegion || resolveTarget)(credentials, options.region);
  const Client = dependencies.Client || GenesysClient;
  const context = {
    // Only provenance is kept; the credential values live in the client.
    credentialSource: credentials.serverKey,
    mcpConfig: credentials.configPath,
    region,
    identity: null,
    env: dependencies.env || process.env,
    sleep: dependencies.sleep || ((ms) => new Promise((resolve) => { setTimeout(resolve, ms); })),
    now: dependencies.now || (() => Date.now()),
    client: dependencies.client || new Client({ region, clientId: credentials.clientId, clientSecret: credentials.clientSecret }),
  };
  activeContext = context;
  return context;
}

function getActiveContext() {
  return activeContext;
}

function secretsOf(context) {
  return context?.client?.secrets || [];
}

function planFor(request, context, flags, extra = {}) {
  const safety = classifySafety(request);
  return {
    operationId: request.operationId,
    method: request.method,
    path: request.apiPath,
    region: context.region.key,
    // Named in every plan: a write to the right object in the wrong org is
    // indistinguishable from success until someone goes looking.
    org: context.identity?.org ?? null,
    query: sanitizedValue(request.query, secretsOf(context)),
    body: sanitizedValue(request.body, secretsOf(context)),
    permissions: request.permissions,
    safety,
    requiredConfirmations: requiredConfirmations(safety),
    confirmed: confirmationsSatisfied(safety, flags),
    ...extra,
  };
}

/** Plan a request without sending it; used by multi-step commands. */
function planOnly(spec, context, operationId, inputs, flags, extra = {}) {
  const request = validateAndBuild(spec, operationId, inputs);
  const plan = planFor(request, context, flags, extra);
  return { request, plan, missing: missingConfirmations(plan.safety, flags) };
}

async function executeRequest(spec, context, operationId, inputs, flags, extra = {}) {
  const request = validateAndBuild(spec, operationId, inputs);
  const plan = planFor(request, context, flags, extra);
  if (plan.safety.write && !plan.confirmed) {
    return { ok: true, dryRun: true, plan, missingConfirmations: missingConfirmations(plan.safety, flags) };
  }
  const response = await context.client.request(request.method, request.apiPath, { query: request.query, body: request.body });
  const result = {
    ok: true,
    dryRun: false,
    plan,
    response: sanitizedValue(response.body, secretsOf(context)),
    contextId: response.contextId || null,
  };
  // Raw bodies can carry signed URLs; non-enumerable keeps them out of output.
  Object.defineProperty(result, 'rawResponse', { value: response.body, enumerable: false });
  return result;
}

/** Send an already planned and confirmed request; the raw body is returned. */
async function sendPlanned(context, request) {
  const response = await context.client.request(request.method, request.apiPath, { query: request.query, body: request.body });
  return response.body;
}

async function readOperation(spec, context, operationId, inputs = {}, { raw = false } = {}) {
  const request = validateAndBuild(spec, operationId, inputs);
  if (classifySafety(request).write) throw new Error(`${operationId} is a write and cannot be used as a read.`);
  const response = await context.client.request(request.method, request.apiPath, { query: request.query, body: request.body, raw });
  return response.body;
}

function cursorFrom(nextUri) {
  if (!nextUri) return null;
  const params = new URL(nextUri, 'https://api.invalid').searchParams;
  return params.get('after') || params.get('cursor') || null;
}

/** Collect every page of a listing, bounded by maxPages. */
async function fetchAllPages(spec, context, operationId, inputs = {}, maxPages = MAX_PAGES) {
  const mode = pagingMode(spec, operationId);
  const entities = [];
  let truncated = false;
  let total = null;
  let cursor = null;
  let pageNumber = 1;
  let pagesRead = 0;
  for (;;) {
    const query = { ...(inputs.query || {}) };
    if (['after', 'page', 'size-only'].includes(mode)) query.pageSize = 100;
    if (mode === 'after' && cursor) query.after = cursor;
    if (mode === 'cursor' && cursor) query.cursor = cursor;
    if (mode === 'page') query.pageNumber = pageNumber;
    const body = await readOperation(spec, context, operationId, { ...inputs, query });
    pagesRead += 1;
    total = body?.total ?? total;
    const page = Array.isArray(body) ? body : body?.entities || body?.results || [];
    entities.push(...page);
    let morePages;
    if (mode === 'after') {
      cursor = body?.after || cursorFrom(body?.nextUri);
      morePages = Boolean(cursor);
    } else if (mode === 'cursor') {
      cursor = body?.cursor || null;
      morePages = Boolean(cursor);
    } else if (mode === 'page') {
      const pageCount = Number(body?.pageCount) || 0;
      morePages = pageCount ? pageNumber < pageCount : page.length >= 100;
      pageNumber += 1;
    } else {
      morePages = false;
    }
    if (!morePages || page.length === 0) break;
    if (pagesRead >= maxPages) {
      truncated = true;
      break;
    }
  }
  return { entities, total, truncated, pagesRead };
}

/**
 * Establish which org the resolved credentials actually reach. Several orgs are
 * commonly reachable from one workstation, and an id from one org simply 404s
 * in another, which reads as "deleted" rather than "wrong org".
 */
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
      `Wrong org: credentials reach ${identity.org.id} (${identity.org.name}) in ${identity.region}, `
      + `but --expect-org requires ${expected}. Refusing to continue.`,
    );
  }
  return identity;
}

async function tryRead(spec, context, operationId, inputs, options) {
  try {
    return { ok: true, body: await readOperation(spec, context, operationId, inputs, options) };
  } catch (error) {
    if (error instanceof ApiError) return { ok: false, status: error.status, message: error.message, code: error.code };
    throw error;
  }
}

/** Poll until done(value) is truthy or the deadline passes. */
async function pollUntil(context, read, done, { timeoutMs = 120000, intervalMs = 2000, maxIntervalMs = 10000 } = {}) {
  const deadline = context.now() + timeoutMs;
  let wait = intervalMs;
  let attempts = 0;
  for (;;) {
    const value = await read();
    attempts += 1;
    if (done(value)) return { value, timedOut: false, attempts };
    if (context.now() + wait > deadline) return { value, timedOut: true, attempts };
    await context.sleep(wait);
    wait = Math.min(Math.round(wait * 1.5), maxIntervalMs);
  }
}

function assertVersion(current, options) {
  const expected = options['expect-version'];
  if (expected === undefined) return;
  if (String(current?.version) !== String(expected)) {
    throw new Error(`Version mismatch: record is at version ${current?.version ?? '<none>'}, --expect-version is ${expected}. Re-read before writing.`);
  }
}

function buildBodyFromInputs(options, context, { requireContent = true } = {}) {
  const body = options.body ? readObjectBody(options.body, 'Request body') : {};
  if (options.body) assertNoInlineSecrets(body, `--body ${path.basename(String(options.body))}`);
  applySets(body, options.set);
  const injected = injectSecrets(body, options['secret-env'], context.env, (value) => context.client.addSecret(value));
  if (requireContent && !Object.keys(body).length) throw new Error('Provide the request with --body <file.json> and/or --set path=value.');
  return { body, injected };
}

// ---- resources --------------------------------------------------------------

function resourcePathParams(resource, options, { withId }) {
  const params = {};
  if (resource.parent) {
    params[resource.parent.param] = requireId(requireOption(options, resource.parent.option), `--${resource.parent.option}`);
  }
  if (withId && !resource.singleton) {
    if (!resource.idParam) throw new Error(`Resource ${resource.key} has no single-record form.`);
    params[resource.idParam] = requireId(requireOption(options, 'id'), '--id', resource.idPattern || SAFE_ID);
  }
  return params;
}

function defaultsFor(spec, operationId, defaults) {
  const names = new Set(queryParameterNames(spec, operationId));
  return Object.fromEntries(Object.entries(defaults || {}).filter(([name]) => names.has(name)));
}

function commonQuery(spec, operationId, options, defaults) {
  const names = new Set(queryParameterNames(spec, operationId));
  const query = { ...defaultsFor(spec, operationId, defaults), ...parsePairs(options.query, '--query') };
  if (options.expand && names.has('expand')) query.expand = String(options.expand);
  if (options['include-deleted'] && names.has('deleted')) query.deleted = true;
  return query;
}

function listQuery(spec, resource, operationId, options) {
  const names = new Set(queryParameterNames(spec, operationId));
  const query = commonQuery(spec, operationId, options, resource.listQuery);
  for (const required of resource.listRequires || []) {
    query[required.param] = requireId(requireOption(options, required.option), `--${required.option}`);
  }
  if (options.name && names.has('name')) query.name = String(options.name);
  if (options.type && names.has('type')) query.type = parseList(options.type, '--type').map((item) => item.toLowerCase());
  if (options['division-id'] && names.has('divisionId')) query.divisionId = parseList(options['division-id'], '--division-id');
  if (options['page-size']) query.pageSize = parseInteger(options['page-size'], '--page-size', { min: 1, max: 100 });
  if (options['page-number'] && names.has('pageNumber')) query.pageNumber = parseInteger(options['page-number'], '--page-number', { min: 1 });
  if (options.after && names.has('after')) query.after = String(options.after);
  if (options['sort-by'] && names.has('sortBy')) query.sortBy = String(options['sort-by']);
  if (options['sort-order'] && names.has('sortOrder')) query.sortOrder = String(options['sort-order']);
  return query;
}

function clientFilters(spec, operationId, entities, options) {
  const applied = [];
  let output = entities;
  if (options.name && !queryParameterNames(spec, operationId).includes('name')) {
    const needle = String(options.name).toLowerCase();
    output = output.filter((item) => String(item.name || '').toLowerCase().includes(needle));
    applied.push(`name contains "${options.name}"`);
  }
  if (options['exact-name']) {
    output = output.filter((item) => item.name === options['exact-name']);
    applied.push('exact name match');
  }
  return { entities: output, applied };
}

async function listEntities(spec, context, operationId, inputs, options) {
  if (options.all) {
    const result = await fetchAllPages(spec, context, operationId, inputs);
    return { entities: result.entities, meta: { total: result.total, truncated: result.truncated, pagesRead: result.pagesRead } };
  }
  const body = await readOperation(spec, context, operationId, inputs);
  return {
    entities: Array.isArray(body) ? body : body?.entities || [],
    meta: {
      total: body?.total ?? null,
      pageNumber: body?.pageNumber ?? null,
      pageCount: body?.pageCount ?? null,
      nextCursor: body?.after || cursorFrom(body?.nextUri),
      hasMore: Boolean(body?.nextUri || body?.after),
    },
  };
}

async function commandList(spec, context, resource, options, operationId = requireOperation(resource, 'list')) {
  const pathParams = resourcePathParams(resource, options, { withId: false });
  const query = listQuery(spec, resource, operationId, options);
  const { entities, meta } = await listEntities(spec, context, operationId, { pathParams, query }, options);
  const filtered = clientFilters(spec, operationId, entities, options);
  return {
    ok: true,
    dryRun: false,
    resource: resource.key,
    operationId,
    ...meta,
    clientFilters: filtered.applied,
    count: filtered.entities.length,
    entities: sanitizedValue(filtered.entities.map((item) => summarize(item, resource.summaryFields)), secretsOf(context)),
  };
}

async function commandGet(spec, context, resource, options) {
  const operationId = requireOperation(resource, 'get');
  const pathParams = resourcePathParams(resource, options, { withId: true });
  const query = commonQuery(spec, operationId, options, resource.getQuery);
  const record = await readOperation(spec, context, operationId, { pathParams, query });
  return {
    ok: true,
    dryRun: false,
    resource: resource.key,
    operationId,
    summary: sanitizedValue(summarize(record, resource.summaryFields), secretsOf(context)),
    record: sanitizedValue(record, secretsOf(context)),
  };
}

function readBackParams(resource, pathParams, created) {
  const params = resource.parent ? { [resource.parent.param]: pathParams[resource.parent.param] } : {};
  if (resource.singleton) return params;
  const id = resource.idParam === 'languageCode' ? created?.language : resource.idParam === 'rowId' ? created?.key : created?.id;
  if (!id) return null;
  params[resource.idParam] = String(id);
  return params;
}

async function commandCreate(spec, context, resource, options, flags) {
  const operationId = requireOperation(resource, 'create');
  const pathParams = resourcePathParams(resource, options, { withId: false });
  const { body, injected } = buildBodyFromInputs(options, context);
  const query = commonQuery(spec, operationId, options);
  const result = await executeRequest(spec, context, operationId, { pathParams, query, body }, flags, { resource: resource.key, secretFieldsFromEnv: injected });
  if (!result.dryRun && resource.get) {
    const params = readBackParams(resource, pathParams, result.rawResponse);
    if (params) {
      const read = await tryRead(spec, context, resource.get, { pathParams: params, query: defaultsFor(spec, resource.get, resource.getQuery) });
      result.verification = read.ok
        ? { readBack: true, summary: sanitizedValue(summarize(read.body, resource.summaryFields), secretsOf(context)) }
        : { readBack: false, status: read.status, message: read.message };
    }
  }
  return result;
}

function updateBody(spec, resource, operationId, current, overrides, options) {
  if (resource.updateMode === 'patch') {
    if (options.unset?.length) throw new Error(`${resource.key} updates are partial (PATCH); --unset is not supported. Use --set path:=null if the API accepts null.`);
    const body = clone(overrides);
    for (const field of resource.patchCarry || []) {
      if (body[field] === undefined && current?.[field] !== undefined) body[field] = current[field];
    }
    const changes = leafPaths(overrides)
      .map((leaf) => ({ path: leaf, before: getPath(current, leaf), after: getPath(overrides, leaf) }))
      .filter((change) => isSecretPath(change.path) || JSON.stringify(change.before) !== JSON.stringify(change.after));
    return { body, changes };
  }
  const schema = bodySchemaFor(spec, operationId);
  const base = projectToSchema(spec, current || {}, schema);
  const body = deepMerge(base, overrides);
  for (const target of options.unset || []) {
    if (!BODY_PATH.test(target)) throw new Error(`--unset path is invalid: ${target}`);
    unsetPath(body, target);
  }
  if (resource.versioned && current?.version !== undefined) body.version = current.version;
  return { body, changes: diffObjects(base, body) };
}

async function commandUpdate(spec, context, resource, options, flags) {
  const operationId = requireOperation(resource, 'update');
  const getOperationId = requireOperation(resource, 'get');
  const pathParams = resourcePathParams(resource, options, { withId: true });
  const getQuery = defaultsFor(spec, getOperationId, resource.getQuery);
  const current = await readOperation(spec, context, getOperationId, { pathParams, query: getQuery });
  assertVersion(current, options);
  const overrides = options.body ? readObjectBody(options.body, 'Request body') : {};
  if (options.body) assertNoInlineSecrets(overrides, `--body ${path.basename(String(options.body))}`);
  applySets(overrides, options.set);
  const injected = injectSecrets(overrides, options['secret-env'], context.env, (value) => context.client.addSecret(value));
  if (!Object.keys(overrides).length && !(options.unset || []).length) {
    throw new Error('Nothing to change: pass --body, --set, --unset, or --secret-env.');
  }
  const { body, changes } = updateBody(spec, resource, operationId, current, overrides, options);
  if (!changes.length) {
    return { ok: true, dryRun: false, noChanges: true, resource: resource.key, message: 'The requested values already match the current record.' };
  }
  const result = await executeRequest(spec, context, operationId, { pathParams, body }, flags, {
    resource: resource.key,
    updateMode: resource.updateMode,
    changes: redactChanges(changes, secretsOf(context)),
    secretFieldsFromEnv: injected,
    expectedVersion: current?.version ?? null,
  });
  if (!result.dryRun) {
    const after = await readOperation(spec, context, getOperationId, { pathParams, query: getQuery });
    const comparable = resource.updateMode === 'put' ? projectToSchema(spec, after, bodySchemaFor(spec, operationId)) : after;
    const unapplied = changes
      .filter((change) => !isSecretPath(change.path) && change.path !== 'version')
      .filter((change) => JSON.stringify(getPath(comparable, change.path)) !== JSON.stringify(change.after))
      .map((change) => change.path);
    result.verification = { unappliedChanges: unapplied, secretFieldsNotEchoed: injected.map((item) => item.path) };
    if (unapplied.length) result.ok = false;
  }
  return result;
}

async function verifyDeleted(spec, context, resource, pathParams) {
  if (!resource.get) return null;
  const read = await tryRead(spec, context, resource.get, { pathParams });
  if (!read.ok) return { deleted: read.status === 404 || read.status === 410, status: read.status };
  const state = read.body?.state || read.body?.status || null;
  if (read.body?.deleted === true || ['deleted', 'Deleted', 'inactive'].includes(state)) return { deleted: true, state };
  return { deleted: false, state, note: 'Record is still readable; deletion may complete asynchronously.' };
}

/**
 * Generic delete. `guard` (optional) runs after the current record is read and
 * may throw to refuse, or return extra plan fields and a `before` hook result.
 */
async function commandDelete(spec, context, resource, options, flags, guard) {
  const operationId = requireOperation(resource, 'remove');
  const pathParams = resourcePathParams(resource, options, { withId: true });
  const query = commonQuery(spec, operationId, options, resource.removeQuery);
  let current = null;
  if (resource.get) current = await readOperation(spec, context, resource.get, { pathParams, query: defaultsFor(spec, resource.get, resource.getQuery) });
  const guarded = guard ? await guard({ spec, context, resource, pathParams, current, options, flags }) : {};
  const result = await executeRequest(spec, context, operationId, { pathParams, query }, flags, {
    resource: resource.key,
    before: current ? sanitizedValue(summarize(current, resource.summaryFields), secretsOf(context)) : null,
    ...(guarded.plan || {}),
  });
  if (!result.dryRun) {
    if (guarded.afterApply) result.backup = guarded.afterApply;
    result.verification = await verifyDeleted(spec, context, resource, pathParams);
  }
  return result;
}

// ---- describe ---------------------------------------------------------------

function describeSchema(spec, rawSchema) {
  if (!rawSchema) return null;
  const ref = rawSchema.$ref || rawSchema.items?.$ref || null;
  const schema = resolveRef(spec, rawSchema.items && rawSchema.type === 'array' ? rawSchema.items : rawSchema);
  const properties = Object.entries(schema.properties || {}).map(([name, property]) => {
    const resolved = property.$ref ? null : property;
    return {
      name,
      type: property.$ref ? property.$ref.replace('#/definitions/', '') : property.type || 'object',
      required: (schema.required || []).includes(name) && !property.readOnly,
      readOnly: Boolean(property.readOnly),
      secret: isSecretKey(name),
      enum: resolved?.enum || resolved?.items?.enum,
    };
  });
  return { definition: ref ? ref.replace('#/definitions/', '') : schema.type || null, array: rawSchema.type === 'array', properties };
}

function describeOperation(spec, operationId) {
  const entry = buildOperationIndex(spec).get(operationId);
  if (!entry) throw new Error(`Operation is not allowlisted: ${operationId}`);
  const parameters = operationParameters(entry);
  const body = parameters.find((parameter) => parameter.in === 'body');
  return {
    operationId,
    method: entry.method.toUpperCase(),
    path: entry.apiPath,
    summary: entry.operation.summary || '',
    safetyClass: safetyClassOf(spec, operationId),
    permissions: entry.operation['x-inin-requires-permissions'] || null,
    pathParameters: parameters.filter((parameter) => parameter.in === 'path').map((parameter) => parameter.name),
    queryParameters: parameters.filter((parameter) => parameter.in === 'query').map((parameter) => ({
      name: parameter.name,
      required: Boolean(parameter.required),
      type: parameter.type,
      enum: parameter.enum || parameter.items?.enum,
    })),
    body: body ? { required: Boolean(body.required), ...describeSchema(spec, body.schema) } : null,
    pagingMode: pagingMode(spec, operationId),
  };
}

const DESCRIBE_VERBS = [['list', 'list'], ['get', 'get'], ['create', 'create'], ['update', 'update'], ['delete', 'remove'],
  ['delete-many', 'removeMany'], ['divisionviews', 'divisionViews'], ['divisionview', 'divisionView']];

function describeResource(spec, resource) {
  const verbs = {};
  for (const [verb, key] of DESCRIBE_VERBS) {
    if (resource[key]) verbs[verb] = describeOperation(spec, resource[key]);
  }
  return {
    key: resource.key,
    aliases: resource.aliases,
    label: resource.label,
    group: resource.group,
    idOption: resource.singleton ? null : resource.idParam ? `--id (${resource.idParam})` : null,
    parentOption: resource.parent ? `--${resource.parent.option}` : null,
    singleton: Boolean(resource.singleton),
    listRequires: (resource.listRequires || []).map((item) => `--${item.option}`),
    updateMode: resource.updateMode || null,
    patchCarry: resource.patchCarry || [],
    versioned: Boolean(resource.versioned),
    secretFields: resource.secretFields,
    summaryFields: resource.summaryFields,
    notes: resource.notes,
    operations: verbs,
  };
}

module.exports = {
  BODY_PATH,
  BOOLEAN_FLAGS,
  DESCRIBE_VERBS,
  MAX_PAGES,
  REPEATABLE,
  SAFE_ID,
  applySets,
  assertVersion,
  buildBodyFromInputs,
  clientFilters,
  clone,
  commandCreate,
  commandDelete,
  commandGet,
  commandList,
  commandUpdate,
  commonQuery,
  createContext,
  cursorFrom,
  deepMerge,
  defaultsFor,
  describeOperation,
  describeResource,
  describeSchema,
  diffObjects,
  executeRequest,
  fetchAllPages,
  flagsFrom,
  getActiveContext,
  getPath,
  isPlainObject,
  isSecretPath,
  leafPaths,
  listEntities,
  listQuery,
  optionalId,
  parseArgs,
  parseBoolean,
  parseEnum,
  parseInteger,
  parseList,
  parsePairs,
  planFor,
  planOnly,
  pollUntil,
  readBinaryFile,
  readJson,
  readObjectBody,
  readOperation,
  readTextFile,
  redactChanges,
  requireId,
  requireOption,
  resolveIdentity,
  resourcePathParams,
  safeFileName,
  secretsOf,
  sendPlanned,
  sha256,
  summarize,
  tryRead,
  unsetPath,
  updateBody,
  writeOutputFile,
};
