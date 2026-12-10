'use strict';

// CLI plumbing shared by every gc-conversation-schemas command: argument
// parsing, credential context, org identity, dry-run plans and validated
// requests.

const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const { resolveMcpCredentials } = require('./mcp-credentials');
const { resolveTarget } = require('./regions');
const { ApiError, GenesysClient, sanitizedValue } = require('./genesys-client');
const { classifySafety, missingConfirmations, requiredConfirmations, validateAndBuild } = require('./openapi-operations');
const { registerSecret } = require('./secrets');

const BOOLEAN_FLAGS = new Set([
  'help',
  'confirm-apply',
  'confirm-delete',
  'confirm-high-impact',
  'allow-unstable',
  'allow-breaking',
  'allow-consumers',
  'show-values',
  'full',
  'with-definitions',
  'all',
  'scan-saved',
  'scan-guides',
  'online',
  'force',
  'disabled',
  'diff',
  'strict',
  'navigator',
  'ava-binding',
]);
const REPEATABLE = new Set(['field', 'where', 'starts-with', 'range', 'date-range', 'has', 'secret-env']);
const SAFE_ID = /^[A-Za-z0-9][A-Za-z0-9._:@+-]{0,127}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const MAX_JSON_BYTES = 5 * 1024 * 1024;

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
  const buffer = Buffer.from(String(content), 'utf8');
  const temporary = `${resolved}.${process.pid}.tmp`;
  fs.writeFileSync(temporary, buffer);
  fs.renameSync(temporary, resolved);
  return { path: resolved, bytes: buffer.length, sha256: sha256(buffer) };
}

function safeFileName(name, fallback = 'schema') {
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

function isPlainObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function clone(value) {
  return value === undefined ? undefined : JSON.parse(JSON.stringify(value));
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
    env: dependencies.env || process.env,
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
    unstable: request.unstable || undefined,
    safety,
    requiredConfirmations: requiredConfirmations(safety),
    ...rest,
  };
}

/**
 * Plan a request and send it only when every confirmation it needs is given.
 * Returns { dryRun: true, plan, missingConfirmations } otherwise.
 */
async function executeRequest(spec, context, operationId, inputs, flags, extra = {}) {
  const request = validateAndBuild(spec, operationId, inputs);
  const plan = planFor(request, context, flags, extra);
  const missing = missingConfirmations(plan.safety, flags);
  if (plan.safety.write && missing.length) return { ok: true, dryRun: true, plan, missingConfirmations: missing };
  const response = await context.client.request(request.method, request.apiPath, { query: request.query, body: request.body });
  return { ok: true, dryRun: false, plan, response: response.body, contextId: response.contextId || null };
}

async function readOperation(spec, context, operationId, inputs = {}) {
  const request = validateAndBuild(spec, operationId, inputs);
  if (classifySafety(request).write) throw new Error(`${operationId} is a write and cannot be used as a read.`);
  const response = await context.client.request(request.method, request.apiPath, { query: request.query, body: request.body });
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

module.exports = {
  BOOLEAN_FLAGS,
  REPEATABLE,
  SAFE_ID,
  UUID,
  clone,
  createContext,
  executeRequest,
  flagsFrom,
  getActiveContext,
  isPlainObject,
  parseArgs,
  parseBoolean,
  parseInteger,
  planFor,
  readJson,
  readOperation,
  requireId,
  requireOption,
  resolveIdentity,
  safeFileName,
  secretsOf,
  sha256,
  tryRead,
  writeOutputFile,
};
