'use strict';

// CLI plumbing shared by every gc-telephony command: argument parsing,
// credential context, org identity, body construction, dry-run plans,
// validated requests and pagination.

const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const { resolveMcpCredentials } = require('./mcp-credentials');
const { resolveTarget } = require('./regions');
const { ApiError, GenesysClient, isSecretKey, sanitizedValue } = require('./genesys-client');
const {
  buildOperationIndex,
  classifySafety,
  missingConfirmations,
  operationParameters,
  requiredConfirmations,
  resolveRef,
  validateAndBuild,
} = require('./openapi-operations');
const { assertNoInlineSecrets, registerSecret, resolveSecretEnv, secretLeaves } = require('./secrets');

const BOOLEAN_FLAGS = new Set([
  'help',
  'confirm-apply',
  'confirm-delete',
  'confirm-high-impact',
  'all',
  'live',
  'force',
  'replace',
  'raw',
  'skip-dependency-scan',
  'enable',
  'disable',
  'add-to-route',
  'allow-custom',
  'route-disabled',
  'fraud-check',
  'wait',
  'latest',
]);
const REPEATABLE = new Set([
  'set', 'unset', 'set-query', 'secret-env', 'path-param', 'id', 'expand', 'header',
  'sip-server', 'allow-ip', 'codec', 'number-range', 'e164-range', 'file-id', 'phone-id', 'test-number',
]);
const SAFE_ID = /^[A-Za-z0-9][A-Za-z0-9._:@+-]{0,127}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const MAX_JSON_BYTES = 5 * 1024 * 1024;
const MAX_PAGES = 50;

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

function parseNumber(value, name, { min = -Infinity, max = Infinity, integer = false } = {}) {
  const text = String(value).trim();
  if (!/^-?\d+(\.\d+)?$/.test(text)) throw new Error(`${name} must be a number.`);
  const number = Number(text);
  if (integer && !Number.isInteger(number)) throw new Error(`${name} must be a whole number.`);
  if (number < min || number > max) throw new Error(`${name} must be between ${min} and ${max}.`);
  return number;
}

function parseList(value, name) {
  const items = (Array.isArray(value) ? value : [value])
    .flatMap((item) => String(item).split(','))
    .map((item) => item.trim())
    .filter(Boolean);
  if (!items.length) throw new Error(`${name} needs at least one value.`);
  return [...new Set(items)];
}

function readJson(filePath, label) {
  const resolved = path.resolve(String(filePath));
  let stat;
  try {
    stat = fs.statSync(resolved);
  } catch {
    throw new Error(`${label} not found: ${resolved}`);
  }
  if (!stat.isFile()) throw new Error(`${label} is not a file: ${resolved}`);
  if (stat.size > MAX_JSON_BYTES) throw new Error(`${label} exceeds ${MAX_JSON_BYTES} bytes.`);
  try {
    return JSON.parse(fs.readFileSync(resolved, 'utf8').replace(/^\uFEFF/, ''));
  } catch (error) {
    if (error instanceof SyntaxError) throw new Error(`${label} is not valid JSON: ${resolved}`);
    throw error;
  }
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
  fs.writeFileSync(temporary, buffer, { mode: 0o600 });
  fs.renameSync(temporary, resolved);
  return { path: resolved, bytes: buffer.length, sha256: sha256(buffer) };
}

function flagsFrom(options) {
  return {
    confirmApply: Boolean(options['confirm-apply']),
    confirmDelete: Boolean(options['confirm-delete']),
    confirmHighImpact: Boolean(options['confirm-high-impact']),
  };
}

function isPlainObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function clone(value) {
  return value === undefined ? undefined : JSON.parse(JSON.stringify(value));
}

// ---- body construction ------------------------------------------------------

// --set uses dotted paths so nested references can be addressed without a file:
//   --set "site.id=<uuid>"  --set "lines[0].lineBaseSettings.id=<uuid>"
function parsePath(expression) {
  const segments = [];
  for (const part of String(expression).split('.')) {
    if (!part) throw new Error(`Malformed path segment in "${expression}".`);
    const match = /^([^[\]]+)((?:\[\d+\])*)$/.exec(part);
    if (!match) throw new Error(`Malformed path segment "${part}" in "${expression}".`);
    segments.push({ key: match[1] });
    for (const bracket of match[2].match(/\d+/g) || []) segments.push({ index: Number(bracket) });
  }
  return segments;
}

function parseValue(raw) {
  const text = String(raw);
  if (text === 'null') return null;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

function pathHasSecretKey(expression) {
  return parsePath(expression).some((segment) => segment.key !== undefined && isSecretKey(segment.key));
}

function setPath(target, expression, value) {
  const segments = parsePath(expression);
  let node = target;
  for (let index = 0; index < segments.length - 1; index += 1) {
    const segment = segments[index];
    const next = segments[index + 1];
    const key = segment.key ?? segment.index;
    if (node[key] === undefined || node[key] === null) node[key] = next.index === undefined ? {} : [];
    node = node[key];
    if (typeof node !== 'object') throw new Error(`Cannot descend into non-object at "${expression}".`);
  }
  const last = segments[segments.length - 1];
  node[last.key ?? last.index] = value;
}

function getPath(target, expression) {
  let node = target;
  for (const segment of parsePath(expression)) {
    if (node === undefined || node === null) return undefined;
    node = node[segment.key ?? segment.index];
  }
  return node;
}

function unsetPath(target, expression) {
  const segments = parsePath(expression);
  let node = target;
  for (let index = 0; index < segments.length - 1; index += 1) {
    const key = segments[index].key ?? segments[index].index;
    node = node?.[key];
    if (node === undefined || node === null) return false;
  }
  const last = segments[segments.length - 1];
  const key = last.key ?? last.index;
  if (Array.isArray(node) && typeof key === 'number') {
    if (key >= node.length) return false;
    node.splice(key, 1);
    return true;
  }
  if (!(key in (node || {}))) return false;
  delete node[key];
  return true;
}

/**
 * Apply --set / --unset, then --secret-env. A secret-named path is refused on
 * --set, so the only way a credential enters a body is from the environment
 * of a secret-manager runner, and it is registered for scrubbing on the way.
 */
function applyMutations(body, options, { blockedSecretPaths = [] } = {}) {
  for (const expression of options.set || []) {
    const separator = expression.indexOf('=');
    if (separator <= 0) throw new Error(`--set expects path=value, received "${expression.slice(0, 60)}".`);
    const target = expression.slice(0, separator);
    if (pathHasSecretKey(target)) {
      throw new Error(`--set cannot write the secret-bearing field ${target}; use --secret-env "${target}=<ENV_VAR>".`);
    }
    setPath(body, target, parseValue(expression.slice(separator + 1)));
  }
  for (const expression of options.unset || []) unsetPath(body, expression);
  for (const entry of resolveSecretEnv(options['secret-env'] || [])) {
    if (blockedSecretPaths.some((blocked) => blocked.test(entry.path))) {
      throw new Error(`${entry.path} cannot be written by gc-telephony.`);
    }
    setPath(body, entry.path, entry.value);
  }
  return body;
}

/** Read a --body file and refuse any secret-bearing field in it. */
function readBody(options, label = 'Request body', { array = false } = {}) {
  const body = options.body ? readJson(options.body, label) : (array ? [] : {});
  if (array ? !Array.isArray(body) : !isPlainObject(body)) {
    throw new Error(`${label} must be a JSON ${array ? 'array' : 'object'}.`);
  }
  assertNoInlineSecrets(body, '--body');
  return body;
}

function definitionSchema(spec, name) {
  const schema = spec.definitions?.[name];
  if (!schema) throw new Error(`Bundled subset has no definition named ${name}.`);
  return schema;
}

// A read-only property is rejected or ignored on write, but a few are also
// required, so those must survive the strip.
function stripReadOnly(spec, value, rawSchema, depth = 0) {
  if (depth > 30 || value === null || value === undefined) return value;
  const schema = resolveRef(spec, rawSchema || {});
  if (schema.allOf) {
    return schema.allOf.reduce((current, item) => stripReadOnly(spec, current, item, depth + 1), value);
  }
  if (schema.type === 'array') {
    if (!Array.isArray(value)) return value;
    return value.map((item) => stripReadOnly(spec, item, schema.items || {}, depth + 1));
  }
  if (!schema.properties || typeof value !== 'object' || Array.isArray(value)) return value;
  const required = new Set(schema.required || []);
  const output = {};
  for (const [key, child] of Object.entries(value)) {
    const property = schema.properties[key];
    // Swagger puts readOnly on the property alongside $ref, so the flag is lost
    // if the reference is resolved before it is read.
    const readOnly = property?.readOnly === true || resolveRef(spec, property || {}).readOnly === true;
    if (property && readOnly && !required.has(key)) continue;
    if (key === 'selfUri') continue;
    output[key] = property ? stripReadOnly(spec, child, property, depth + 1) : child;
  }
  return output;
}

function pick(record, fields) {
  if (!record || typeof record !== 'object') return record;
  const output = {};
  for (const field of fields) {
    const value = field.includes('.') ? getPath(record, field) : record[field];
    if (value !== undefined) output[field] = value;
  }
  if (output.id === undefined && record.id !== undefined) output.id = record.id;
  return output;
}

// A structural diff keeps the plan honest for records like a trunk base,
// where a single --set can otherwise hide inside a 150-property replacement.
// A path that passes through a secret-named key reports only that it changed.
function diffObjects(before, after, prefix = '', changes = [], depth = 0, secretPath = false) {
  if (depth > 14) return changes;
  const keys = new Set([...Object.keys(before || {}), ...Object.keys(after || {})]);
  for (const key of keys) {
    const childPath = prefix ? `${prefix}.${key}` : key;
    const childSecret = secretPath || isSecretKey(key);
    const left = before?.[key];
    const right = after?.[key];
    if (JSON.stringify(left) === JSON.stringify(right)) continue;
    const bothPlainObjects = isPlainObject(left) && isPlainObject(right);
    if (bothPlainObjects) diffObjects(left, right, childPath, changes, depth + 1, childSecret);
    else if (childSecret) changes.push({ path: childPath, before: left === undefined ? undefined : '[REDACTED]', after: right === undefined ? undefined : '[REDACTED]' });
    else changes.push({ path: childPath, before: sanitizedValue(left), after: sanitizedValue(right) });
  }
  return changes;
}

// Values under secret-named keys (signed URLs, SIP auth fields, pairing ids)
// are registered as they arrive, so the final scrub removes them even if they
// resurface under a harmless key later.
function registerSecretValues(value, depth = 0) {
  if (depth > 30 || value === null || value === undefined || typeof value !== 'object') return;
  if (Array.isArray(value)) {
    for (const item of value) registerSecretValues(item, depth + 1);
    return;
  }
  for (const [key, child] of Object.entries(value)) {
    if (isSecretKey(key)) {
      for (const leaf of secretLeaves(child)) if (leaf.length >= 8) registerSecret(leaf);
    } else {
      registerSecretValues(child, depth + 1);
    }
  }
}

// ---- context, identity, requests --------------------------------------------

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

function planFor(request, context, extra = {}) {
  const { safetyExtra, ...rest } = extra;
  const safety = classifySafety(request, safetyExtra);
  return {
    operationId: request.operationId,
    method: request.method,
    path: request.apiPath,
    region: context.region.key,
    // Named in every plan: a write to the right object in the wrong org is
    // indistinguishable from success until someone goes looking.
    org: context.identity?.org ?? null,
    query: Object.keys(request.query || {}).length ? request.query : undefined,
    body: sanitizedValue(request.body, secretsOf(context)),
    permissions: request.permissions?.permissions || null,
    safety,
    requiredConfirmations: requiredConfirmations(safety),
    ...rest,
  };
}

function requestOptions(request) {
  return { query: request.query, body: request.body };
}

/** Validate and plan a request without sending it. */
function planRequest(spec, context, operationId, inputs, extra = {}, buildOptions = {}) {
  const request = validateAndBuild(spec, operationId, inputs, buildOptions);
  return { request, plan: planFor(request, context, extra) };
}

async function sendPlanned(context, planned) {
  const response = await context.client.request(planned.request.method, planned.request.apiPath, requestOptions(planned.request));
  registerSecretValues(response.body);
  return { body: response.body, status: response.status, contextId: response.contextId || null };
}

/**
 * Plan a request and send it only when every confirmation it needs is given.
 * Returns { dryRun: true, plan, missingConfirmations } otherwise.
 */
async function executeRequest(spec, context, operationId, inputs, flags, extra = {}, buildOptions = {}) {
  const planned = planRequest(spec, context, operationId, inputs, extra, buildOptions);
  const missing = missingConfirmations(planned.plan.safety, flags);
  if (planned.plan.safety.write && missing.length) return { ok: true, dryRun: true, plan: planned.plan, missingConfirmations: missing };
  const response = await sendPlanned(context, planned);
  return { ok: true, dryRun: false, plan: planned.plan, status: response.status, response: response.body, contextId: response.contextId };
}

async function readOperation(spec, context, operationId, inputs = {}) {
  const request = validateAndBuild(spec, operationId, inputs);
  if (classifySafety(request).write) throw new Error(`${operationId} is a write and cannot be used as a read.`);
  const response = await context.client.request(request.method, request.apiPath, requestOptions(request));
  registerSecretValues(response.body);
  return response.body;
}

async function tryRead(spec, context, operationId, inputs) {
  try {
    return { ok: true, body: await readOperation(spec, context, operationId, inputs) };
  } catch (error) {
    if (error instanceof ApiError) return { ok: false, status: error.status, message: error.message, code: error.code };
    throw error;
  }
}

/**
 * Establish which org the resolved credentials actually reach. An id from one
 * org simply 404s in another, which reads as "deleted" rather than "wrong org".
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

// ---- pagination -------------------------------------------------------------

function entityArray(body) {
  if (Array.isArray(body)) return body;
  for (const key of ['entities', 'results', 'items']) if (Array.isArray(body?.[key])) return body[key];
  return [];
}

function cursorFrom(uri, name) {
  if (!uri) return null;
  try {
    return new URL(uri, 'https://api.invalid').searchParams.get(name);
  } catch {
    return null;
  }
}

function hasQueryParam(spec, operationId, name) {
  const entry = buildOperationIndex(spec).get(operationId);
  return Boolean(entry) && operationParameters(entry).some((item) => item.in === 'query' && item.name === name);
}

/** Read every page of a listing, by page number or by cursor. */
async function fetchAll(spec, context, operationId, { query = {}, pathParams = {} } = {}, { all = true, maxPages = MAX_PAGES } = {}) {
  const paged = hasQueryParam(spec, operationId, 'pageNumber');
  const cursor = hasQueryParam(spec, operationId, 'after');
  const sized = hasQueryParam(spec, operationId, 'pageSize');
  const entities = [];
  let pageNumber = Number(query.pageNumber) || 1;
  let after = query.after || null;
  let pages = 0;
  let total = null;
  let truncated = false;
  for (;;) {
    const pageQuery = { ...query };
    if (sized && pageQuery.pageSize === undefined) pageQuery.pageSize = 100;
    if (paged) pageQuery.pageNumber = pageNumber;
    if (cursor && after) pageQuery.after = after;
    const body = await readOperation(spec, context, operationId, { query: pageQuery, pathParams });
    pages += 1;
    const current = entityArray(body);
    entities.push(...current);
    total = body?.total ?? total;
    let more = false;
    if (cursor) {
      after = cursorFrom(body?.nextUri, 'after') || body?.after || null;
      more = Boolean(after) && current.length > 0;
    } else if (paged) {
      const size = Number(pageQuery.pageSize) || 25;
      more = body?.pageCount ? pageNumber < body.pageCount : current.length >= size;
    }
    if (!all || !more || !current.length) {
      truncated = !all && more;
      break;
    }
    if (pages >= maxPages) {
      truncated = true;
      break;
    }
    pageNumber += 1;
  }
  return { entities, total: total ?? entities.length, pages, truncated };
}

module.exports = {
  ApiError,
  BOOLEAN_FLAGS,
  MAX_PAGES,
  REPEATABLE,
  SAFE_ID,
  UUID,
  applyMutations,
  clone,
  createContext,
  cursorFrom,
  definitionSchema,
  diffObjects,
  entityArray,
  executeRequest,
  fetchAll,
  flagsFrom,
  getActiveContext,
  getPath,
  hasQueryParam,
  isPlainObject,
  parseArgs,
  parseList,
  parseNumber,
  parsePath,
  parseValue,
  pathHasSecretKey,
  pick,
  planFor,
  planRequest,
  readBody,
  readJson,
  readOperation,
  registerSecretValues,
  requireId,
  requireOption,
  resolveIdentity,
  secretsOf,
  sendPlanned,
  setPath,
  sha256,
  stripReadOnly,
  tryRead,
  unsetPath,
  writeOutputFile,
};
