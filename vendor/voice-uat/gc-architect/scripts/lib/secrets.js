'use strict';

const { isSecretKey } = require('./genesys-client');

const ENV_NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;
const BODY_PATH = /^[A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z_][A-Za-z0-9_-]*)*$/;

// Every secret value this process has touched: the OAuth client pair, values
// injected with --secret-env, signed transfer URLs, and anything else
// registered. The CLI scrubs its final output against this set as a last line
// of defence.
const registry = new Set();

function registerSecret(value) {
  if (typeof value === 'string' && value.length >= 4) registry.add(value);
}

function scrubText(text, extra = []) {
  let output = String(text);
  const secrets = [...registry, ...extra].filter((secret) => typeof secret === 'string' && secret.length >= 4);
  // Longest first, so a signed URL is replaced whole before any token inside it.
  secrets.sort((left, right) => right.length - left.length);
  for (const secret of secrets) output = output.split(secret).join('[REDACTED]');
  return output;
}

function clearRegistry() {
  registry.clear();
}

function hasValue(value) {
  if (value === null || value === undefined) return false;
  if (typeof value === 'string') return value !== '';
  if (typeof value === 'object') return Object.keys(value).length > 0;
  return true;
}

/**
 * Paths of secret-named fields that carry a value. Names only: the values are
 * never returned, so the result is safe to put in an error message.
 */
function findSecretPaths(value, prefix = '', depth = 0, output = []) {
  if (depth > 24 || !value || typeof value !== 'object') return output;
  if (Array.isArray(value)) {
    value.forEach((item, index) => findSecretPaths(item, `${prefix}[${index}]`, depth + 1, output));
    return output;
  }
  for (const [key, child] of Object.entries(value)) {
    const childPath = prefix ? `${prefix}.${key}` : key;
    if (isSecretKey(key) && hasValue(child)) output.push(childPath);
    else findSecretPaths(child, childPath, depth + 1, output);
  }
  return output;
}

// Architect request bodies rarely need a credential, but data table rows,
// workflow launch inputs and bot-session inputs are free-form and can be
// handed one. Anything secret-named must come from --secret-env, which reads
// an environment variable a secret manager injected into this process, never
// from a body file or the command line where shells and transcripts keep it.
function assertNoInlineSecrets(body, source) {
  const paths = findSecretPaths(body);
  if (paths.length) {
    throw new Error(
      `Secret-bearing field(s) ${paths.join(', ')} cannot be supplied through ${source}. `
      + 'Remove them and pass each one as --secret-env <bodyPath>=<ENV_VAR>, with the variable '
      + 'injected by a secret manager (for example op run, doppler run, or dotenvx run).',
    );
  }
}

function setPath(target, dottedPath, value) {
  const parts = dottedPath.split('.');
  let cursor = target;
  for (const part of parts.slice(0, -1)) {
    if (['__proto__', 'constructor', 'prototype'].includes(part)) throw new Error(`Refusing unsafe path segment: ${part}`);
    if (!cursor[part] || typeof cursor[part] !== 'object' || Array.isArray(cursor[part])) cursor[part] = {};
    cursor = cursor[part];
  }
  const last = parts[parts.length - 1];
  if (['__proto__', 'constructor', 'prototype'].includes(last)) throw new Error(`Refusing unsafe path segment: ${last}`);
  cursor[last] = value;
}

function parseSecretSpecs(raw) {
  const items = (Array.isArray(raw) ? raw : raw === undefined ? [] : [raw]).map(String);
  return items.map((item) => {
    const separator = item.indexOf('=');
    if (separator <= 0) throw new Error('--secret-env takes <bodyPath>=<ENV_VAR>.');
    const bodyPath = item.slice(0, separator).trim();
    const envName = item.slice(separator + 1).trim();
    if (!BODY_PATH.test(bodyPath)) throw new Error(`--secret-env body path is invalid: ${bodyPath}`);
    if (!ENV_NAME.test(envName)) throw new Error(`--secret-env variable name is invalid: ${envName}`);
    return { bodyPath, envName };
  });
}

/**
 * Copy secret values from the environment into a request body. Reports only
 * which paths were filled from which variable names, never the values.
 */
function injectSecrets(body, raw, env = process.env, addSecret = () => {}) {
  const specs = parseSecretSpecs(raw);
  const injected = [];
  for (const { bodyPath, envName } of specs) {
    const value = env[envName];
    if (typeof value !== 'string' || value === '') {
      throw new Error(`Environment variable ${envName} is not set or is empty; it is required for ${bodyPath}.`);
    }
    if (/^<.*>$/.test(value.trim()) || /^\$\{.*\}$/.test(value.trim())) {
      throw new Error(`Environment variable ${envName} holds a placeholder, not a secret.`);
    }
    registerSecret(value);
    addSecret(value);
    setPath(body, bodyPath, value);
    injected.push({ path: bodyPath, fromEnv: envName });
  }
  return injected;
}

module.exports = {
  assertNoInlineSecrets,
  clearRegistry,
  findSecretPaths,
  injectSecrets,
  parseSecretSpecs,
  registerSecret,
  scrubText,
  setPath,
};
