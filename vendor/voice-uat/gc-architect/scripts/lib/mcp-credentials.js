'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const { normalizeRegion } = require('./regions');

const PREFERRED_KEYS = Object.freeze(['ava-harness', 'user-ava-harness']);
const PLACEHOLDERS = [
  /^\$\{[^}]+\}$/,
  /^\{\{[^}]+\}\}$/,
  /^<[^>]+>$/,
  /^YOUR_/i,
  /^REPLACE_/i,
  /^CHANGEME/i,
  /^TODO/i,
];

function defaultConfigPath() {
  return path.join(os.homedir(), '.cursor', 'mcp.json');
}

function nonPlaceholder(value) {
  const text = String(value ?? '').trim();
  return text && !PLACEHOLDERS.some((pattern) => pattern.test(text)) ? text : null;
}

function firstValue(env, keys) {
  for (const key of keys) {
    const value = nonPlaceholder(env?.[key]);
    if (value) return value;
  }
  return null;
}

function looksLikeHarness(config) {
  const command = String(config?.command || '').toLowerCase();
  const args = Array.isArray(config?.args) ? config.args.join(' ').toLowerCase() : '';
  return `${command} ${args}`.includes('ava-mcp') || `${command} ${args}`.includes('ava_mcp');
}

// ~/.cursor/mcp.json often holds one harness entry per org, and the switch that
// enables one of them in Cursor is not stored in the file, so with several
// entries the caller must name one rather than have the resolver guess.
function selectHarness(mcpServers, configPath, serverName) {
  if (!mcpServers || typeof mcpServers !== 'object') {
    throw new Error(`Cursor MCP config at ${configPath} is missing mcpServers.`);
  }
  const harnessNames = Object.entries(mcpServers).filter(([, config]) => looksLikeHarness(config)).map(([key]) => key);
  if (serverName) {
    if (!Object.prototype.hasOwnProperty.call(mcpServers, serverName) || !looksLikeHarness(mcpServers[serverName])) {
      throw new Error(`No AVA harness entry named "${serverName}" in ${configPath}. `
        + `Harness entries: ${harnessNames.length ? harnessNames.join(', ') : 'none'}.`);
    }
    return { key: serverName, config: mcpServers[serverName] };
  }
  const preferred = PREFERRED_KEYS.filter((key) => mcpServers[key]);
  if (preferred.length > 1) {
    throw new Error(`Ambiguous AVA harness configuration: ${preferred.join(', ')}.`);
  }
  if (preferred.length === 1) return { key: preferred[0], config: mcpServers[preferred[0]] };
  const candidates = Object.entries(mcpServers).filter(([, config]) => looksLikeHarness(config));
  if (candidates.length > 1) {
    throw new Error(`Several AVA harness entries found: ${harnessNames.join(', ')}. `
      + 'Choose one with --mcp-server "<entry name>" (the one enabled in Cursor for this chat); '
      + '"harness-entries" lists them with their regions.');
  }
  if (!candidates.length) throw new Error('No AVA harness MCP server was found.');
  return { key: candidates[0][0], config: candidates[0][1] };
}

/**
 * Take credentials from the process environment instead of the MCP config.
 *
 * The client in `mcp.json` does not always hold the Architect permissions a
 * task needs (architect:flow:publish, architect:job:create,
 * routing:callRoute:edit, ...). A least-privilege integration keeps its own
 * OAuth client in a secret store, and the only safe way to use it is for a
 * helper process to resolve it and place it in this process's environment
 * block, never in a shell or an argument. This is opt-in precisely so a stray
 * GENESYS_CLIENT_ID in someone's shell can never silently redirect a publish
 * to another org.
 */
function resolveEnvCredentials(env = process.env) {
  const clientId = firstValue(env, ['GENESYS_CLIENT_ID', 'AVA_CLIENT_ID']);
  const clientSecret = firstValue(env, ['GENESYS_CLIENT_SECRET', 'AVA_CLIENT_SECRET']);
  const habitat = firstValue(env, ['AVA_HABITAT', 'GENESYS_HABITAT', 'GENESYS_REGION']);
  const missing = [];
  if (!clientId) missing.push('GENESYS_CLIENT_ID or AVA_CLIENT_ID');
  if (!clientSecret) missing.push('GENESYS_CLIENT_SECRET or AVA_CLIENT_SECRET');
  if (!habitat) missing.push('AVA_HABITAT, GENESYS_HABITAT, or GENESYS_REGION');
  if (missing.length) {
    throw new Error(`--credentials env requires: ${missing.join(', ')}.`);
  }
  return { clientId, clientSecret, habitat, configPath: null, serverKey: '<environment>' };
}

function readMcpConfig(configPath) {
  try {
    return JSON.parse(fs.readFileSync(configPath, 'utf8'));
  } catch (error) {
    if (error?.code === 'ENOENT') throw new Error(`Cursor MCP config not found at ${configPath}.`);
    if (error instanceof SyntaxError) throw new Error(`Cursor MCP config at ${configPath} is malformed JSON.`);
    throw new Error(`Unable to read Cursor MCP config at ${configPath}.`);
  }
}

/**
 * Names of the AVA harness entries, for asking the user which org to use.
 * Only the entry name, the region key, and whether the entry is complete
 * leave this function; credential values never do.
 */
function listHarnessEntries(options = {}) {
  const configPath = path.resolve(options.configPath || defaultConfigPath());
  const parsed = readMcpConfig(configPath);
  if (!parsed?.mcpServers || typeof parsed.mcpServers !== 'object') {
    throw new Error(`Cursor MCP config at ${configPath} is missing mcpServers.`);
  }
  const entries = [];
  for (const [name, config] of Object.entries(parsed.mcpServers)) {
    if (!looksLikeHarness(config)) continue;
    const env = config?.env && typeof config.env === 'object' ? config.env : {};
    const habitat = firstValue(env, ['AVA_HABITAT']);
    let region = null;
    if (habitat) {
      try {
        region = normalizeRegion(habitat).key;
      } catch {
        region = 'unrecognized';
      }
    }
    entries.push({
      name,
      region,
      complete: Boolean(firstValue(env, ['GENESYS_CLIENT_ID', 'AVA_CLIENT_ID'])
        && firstValue(env, ['GENESYS_CLIENT_SECRET', 'AVA_CLIENT_SECRET']) && habitat),
    });
  }
  return { configPath, entries };
}

function resolveMcpCredentials(options = {}) {
  if (options.source === 'env') return resolveEnvCredentials(options.env);
  if (options.source && options.source !== 'mcp') {
    throw new Error(`Unknown credential source: ${options.source}. Use "mcp" or "env".`);
  }
  const configPath = path.resolve(options.configPath || defaultConfigPath());
  const parsed = readMcpConfig(configPath);
  const { key, config } = selectHarness(parsed.mcpServers, configPath, options.serverName);
  const env = config?.env;
  if (!env || typeof env !== 'object') {
    throw new Error(`AVA harness "${key}" has no env configuration.`);
  }
  const clientId = firstValue(env, ['GENESYS_CLIENT_ID', 'AVA_CLIENT_ID']);
  const clientSecret = firstValue(env, ['GENESYS_CLIENT_SECRET', 'AVA_CLIENT_SECRET']);
  const habitat = firstValue(env, ['AVA_HABITAT']);
  const missing = [];
  if (!clientId) missing.push('GENESYS_CLIENT_ID or AVA_CLIENT_ID');
  if (!clientSecret) missing.push('GENESYS_CLIENT_SECRET or AVA_CLIENT_SECRET');
  if (!habitat) missing.push('AVA_HABITAT');
  if (missing.length) {
    throw new Error(`AVA harness "${key}" is missing or has placeholder values for: ${missing.join(', ')}.`);
  }
  return { clientId, clientSecret, habitat, configPath, serverKey: key };
}

module.exports = {
  defaultConfigPath,
  firstValue,
  listHarnessEntries,
  looksLikeHarness,
  nonPlaceholder,
  resolveEnvCredentials,
  resolveMcpCredentials,
  selectHarness,
};
