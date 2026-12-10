'use strict';

const { isSecretKey } = require('./genesys-client');

// Every secret value this process has touched (the OAuth client pair, values
// read through --secret-env, signed URLs). The CLI scrubs its final output
// against this set as a last line of defence.
const registry = new Set();

function registerSecret(value) {
  if (typeof value === 'string' && value.length >= 4) registry.add(value);
}

function scrubText(text, extra = []) {
  let output = String(text);
  const secrets = [...registry, ...extra].filter((secret) => typeof secret === 'string' && secret.length >= 4);
  secrets.sort((left, right) => right.length - left.length);
  for (const secret of secrets) output = output.split(secret).join('[REDACTED]');
  return output;
}

function clearRegistry() {
  registry.clear();
}

// Telephony property bags (trunk, phone and line base settings) wrap every
// setting as {"value": {"default": ..., "instance": ...}} next to metadata
// such as type and title. Only the instance is configured data.
function isPropertyBag(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
    && Boolean(value.value) && typeof value.value === 'object' && !Array.isArray(value.value)
    && ('instance' in value.value || 'default' in value.value);
}

/** The leaves of a secret-named field that actually hold a secret value. */
function secretLeaves(value, depth = 0, output = []) {
  if (depth > 24 || value === null || value === undefined) return output;
  if (typeof value === 'string') {
    if (value !== '') output.push(value);
    return output;
  }
  if (typeof value === 'number') {
    output.push(String(value));
    return output;
  }
  if (typeof value !== 'object') return output;
  if (isPropertyBag(value)) return secretLeaves(value.value.instance, depth + 1, output);
  for (const child of Array.isArray(value) ? value : Object.values(value)) secretLeaves(child, depth + 1, output);
  return output;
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
    if (isSecretKey(key)) {
      if (secretLeaves(child).length) output.push(childPath);
    } else {
      findSecretPaths(child, childPath, depth + 1, output);
    }
  }
  return output;
}

/**
 * A copy with every secret-named value emptied: property-bag instances become
 * null (the metadata stays, so the file can be edited and submitted), other
 * secret fields are dropped. Used for files a person will edit.
 */
function withoutSecretValues(value, depth = 0) {
  if (depth > 40 || value === null || value === undefined || typeof value !== 'object') return value;
  if (Array.isArray(value)) return value.map((item) => withoutSecretValues(item, depth + 1));
  const output = {};
  for (const [key, child] of Object.entries(value)) {
    if (!isSecretKey(key)) {
      output[key] = withoutSecretValues(child, depth + 1);
    } else if (isPropertyBag(child)) {
      output[key] = { ...child, value: { ...child.value, instance: null } };
    }
  }
  return output;
}

// Body files and --set values are typed or saved by people and agents, so a
// SIP digest password, voicemail pin or pairing id must never travel that way.
function assertNoInlineSecrets(body, source) {
  const paths = findSecretPaths(body);
  if (paths.length) {
    throw new Error(
      `Secret-bearing field(s) ${paths.join(', ')} cannot be supplied through ${source}. `
      + 'Inject the value with --secret-env "<path>=<ENV_VAR>" from a secret-manager runner (op run, doppler run, ...) instead.',
    );
  }
}

/**
 * Deny-by-key redaction for everything the CLI prints. Unlike the client's
 * sanitizedValue it does not truncate, so a full listing survives intact.
 */
function redactOutput(value, depth = 0) {
  if (depth > 40) return '[TRUNCATED]';
  if (value === null || value === undefined) return value;
  if (typeof value === 'string') return redactString(value);
  if (typeof value !== 'object') return value;
  if (Array.isArray(value)) return value.map((item) => redactOutput(item, depth + 1));
  const output = {};
  for (const [key, child] of Object.entries(value)) {
    if (!isSecretKey(key)) output[key] = redactOutput(child, depth + 1);
    else if (isPropertyBag(child)) output[key] = redactPropertyBag(child);
    else output[key] = secretLeaves(child).length ? '[REDACTED]' : child;
  }
  return output;
}

function redactPropertyBag(bag) {
  const slot = (item) => (secretLeaves(item).length ? '[REDACTED]' : item);
  return { ...bag, value: { ...bag.value, instance: slot(bag.value.instance), default: slot(bag.value.default) } };
}

function redactString(value) {
  return String(value)
    .replace(/(authorization\s*[:=]\s*)(?:basic|bearer)\s+\S+/gi, '$1[REDACTED]')
    .replace(/(authorization\s*[:=]\s*)digest\s+[^\r\n"]+/gi, '$1[REDACTED]')
    .replace(/(https:\/\/[^\s"']*[?&](?:X-Amz-Signature|X-Amz-Credential|X-Amz-Security-Token|Signature|sig)=)[^\s"'&]+/gi, '$1[REDACTED]');
}

const ENV_NAME = /^[A-Za-z_][A-Za-z0-9_]{0,127}$/;

/**
 * Resolve --secret-env "path=ENV_VAR" pairs. The value comes from this
 * process's environment, placed there by a secret-manager runner; it is
 * registered for scrubbing before anything else can see it. Errors name the
 * variable, never the value.
 */
function resolveSecretEnv(expressions = [], env = process.env) {
  const output = [];
  for (const expression of expressions) {
    const separator = String(expression).indexOf('=');
    if (separator <= 0) throw new Error('--secret-env expects "<body path>=<ENV_VAR>".');
    const bodyPath = String(expression).slice(0, separator).trim();
    const name = String(expression).slice(separator + 1).trim();
    if (!ENV_NAME.test(name)) throw new Error(`--secret-env variable name for ${bodyPath} is not a valid environment variable name.`);
    const value = env[name];
    if (typeof value !== 'string' || value === '') throw new Error(`Environment variable ${name} (for ${bodyPath}) is missing or empty.`);
    registerSecret(value);
    output.push({ path: bodyPath, name, value });
  }
  return output;
}

module.exports = {
  assertNoInlineSecrets,
  clearRegistry,
  findSecretPaths,
  isPropertyBag,
  redactOutput,
  registerSecret,
  resolveSecretEnv,
  scrubText,
  secretLeaves,
  withoutSecretValues,
};
