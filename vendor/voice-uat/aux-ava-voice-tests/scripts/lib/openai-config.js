'use strict';

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { SafeError, registerSecret } = require('./scrub');
const { DEFAULT_OPENAI_BASE_URL } = require('./openai-client');
const {
  DIAL_IN_ESCALATION_JUDGE_MODEL,
  DIAL_IN_JUDGE_ENGINE,
  DIAL_IN_PRIMARY_JUDGE_MODEL,
  DIAL_IN_REST_JUDGE_MODEL,
  OPENAI_PROJECT_ID_PATTERN,
} = require('./vendors');

const KNOWN_TOP_LEVEL_KEYS = new Set(['$schema', 'description', 'openai']);
const ENV_KEYS = Object.freeze({ apiKey: 'OPENAI_API_KEY', projectId: 'OPENAI_PROJECT_ID' });
const CONFIG_FILE_NAME = 'openai-realtime.json';
const PLACEHOLDER_PATTERNS = [
  /^\$\{[^}]+\}$/,
  /^\{\{[^}]+\}\}$/,
  /^<[^>]+>$/,
  /^YOUR_/i,
  /^REPLACE_/i,
  /^CHANGEME/i,
  /^TODO/i,
  /^sk-(?:proj-)?x+$/i,
];

const DEFAULT_JUDGE_CONFIG = Object.freeze({
  engine: DIAL_IN_JUDGE_ENGINE,
  primary_model: DIAL_IN_PRIMARY_JUDGE_MODEL,
  escalation_model: DIAL_IN_ESCALATION_JUDGE_MODEL,
  escalation_reasoning_effort: 'medium',
  rest_model: DIAL_IN_REST_JUDGE_MODEL,
  concurrency: 4,
  trim_silence: true,
  max_silence_ms: 1500,
  stub_silence_ms: 500,
  audio_format: 'pcmu',
});

const DEFAULT_OPENAI_SUITE_CONFIG = Object.freeze({
  vendor: 'openai',
  mode: 'dial_in',
  caller_model: 'gpt-live-1.1',
  default_voice: 'marin',
  store: true,
  enable_dtmf: true,
  judge: DEFAULT_JUDGE_CONFIG,
});

function isPlaceholderValue(value) {
  const text = String(value ?? '').trim();
  return text !== '' && PLACEHOLDER_PATTERNS.some((pattern) => pattern.test(text));
}

function classifySecretValue(value) {
  if (value === undefined || value === null || String(value).trim() === '') return 'missing';
  if (typeof value !== 'string') return 'invalid_type';
  return isPlaceholderValue(value) ? 'placeholder' : 'set';
}

function resolveJudgeConfig(config = {}) {
  const raw = config?.judge || {};
  const legacyListener = config?.openai?.dial_in?.listener_model;
  const engine = raw.engine === 'audio-rest' ? 'audio-rest' : DEFAULT_JUDGE_CONFIG.engine;
  const concurrency = Math.max(1, Math.min(16, Math.round(Number(raw.concurrency ?? DEFAULT_JUDGE_CONFIG.concurrency) || DEFAULT_JUDGE_CONFIG.concurrency)));
  const maxSilenceMs = Math.max(500, Math.round(Number(raw.max_silence_ms ?? DEFAULT_JUDGE_CONFIG.max_silence_ms) || DEFAULT_JUDGE_CONFIG.max_silence_ms));
  const stubSilenceMs = Math.max(100, Math.min(maxSilenceMs, Math.round(Number(raw.stub_silence_ms ?? DEFAULT_JUDGE_CONFIG.stub_silence_ms) || DEFAULT_JUDGE_CONFIG.stub_silence_ms)));
  return {
    engine,
    primary_model: String(raw.primary_model || legacyListener || DEFAULT_JUDGE_CONFIG.primary_model).trim(),
    escalation_model: String(raw.escalation_model || DEFAULT_JUDGE_CONFIG.escalation_model).trim(),
    escalation_reasoning_effort: String(raw.escalation_reasoning_effort || DEFAULT_JUDGE_CONFIG.escalation_reasoning_effort).trim(),
    rest_model: String(raw.rest_model || DEFAULT_JUDGE_CONFIG.rest_model).trim(),
    concurrency,
    trim_silence: raw.trim_silence !== false,
    max_silence_ms: maxSilenceMs,
    stub_silence_ms: stubSilenceMs,
    audio_format: raw.audio_format === 'wav' ? 'wav' : 'pcmu',
  };
}

function defaultOpenAiConfigPath() {
  return path.join(os.homedir(), '.cursor', CONFIG_FILE_NAME);
}

function resolveOpenAiConfigPath(explicitPath) {
  return path.resolve(explicitPath || process.env.OPENAI_REALTIME_CONFIG_PATH || defaultOpenAiConfigPath());
}

function keyState(value) {
  return classifySecretValue(value);
}

/** Kind of OpenAI key from its documented prefix only; never prints any part of the key. */
function openAiKeyKind(text) {
  if (/^sk-proj-[A-Za-z0-9_-]{20,}$/.test(text)) return 'project key (sk-proj-)';
  if (/^sk-svcacct-[A-Za-z0-9_-]{20,}$/.test(text)) return 'service account key (sk-svcacct-)';
  if (/^sk-admin-[A-Za-z0-9_-]{20,}$/.test(text)) return 'admin key: do not use it here, create a project key';
  if (/^sk-[A-Za-z0-9_-]{20,}$/.test(text)) return 'user key (sk-)';
  return 'unexpected';
}

function readOpenAiConfigFile(configPath) {
  let rawText;
  try {
    rawText = fs.readFileSync(configPath, 'utf8');
  } catch {
    throw new SafeError(
      `${CONFIG_FILE_NAME} was not found or is unreadable at ${configPath}. Run "node scripts/credentials-setup.js" (or set ${ENV_KEYS.apiKey} with --openai-credentials env) to store the OpenAI API key.`,
      'OPENAI_CONFIG_MISSING',
    );
  }
  try {
    const parsed = JSON.parse(rawText.replace(/^\uFEFF/, ''));
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('not an object');
    return parsed;
  } catch {
    throw new SafeError(`${CONFIG_FILE_NAME} at ${configPath} is not a valid JSON object (contents not shown).`, 'OPENAI_CONFIG_INVALID');
  }
}

// The project id is an identifier, not a secret, but only a well-formed one is ever reported.
function projectIdFacts(rawValue) {
  const text = typeof rawValue === 'string' ? rawValue.trim() : '';
  if (!text) return { state: 'missing' };
  return OPENAI_PROJECT_ID_PATTERN.test(text) ? { state: 'set', value: text } : { state: 'invalid' };
}

function sourceValues(options = {}) {
  if (options.source === 'env') {
    return { source: 'env', configPath: null, apiKey: process.env[ENV_KEYS.apiKey], projectId: process.env[ENV_KEYS.projectId], baseUrl: DEFAULT_OPENAI_BASE_URL, unknownKeys: [] };
  }
  const configPath = resolveOpenAiConfigPath(options.configPath);
  const parsed = readOpenAiConfigFile(configPath);
  return {
    source: 'file',
    configPath,
    apiKey: parsed.openai?.apiKey,
    projectId: parsed.openai?.projectId,
    baseUrl: typeof parsed.openai?.baseUrl === 'string' && parsed.openai.baseUrl.startsWith('https://') ? parsed.openai.baseUrl.replace(/\/+$/, '') : DEFAULT_OPENAI_BASE_URL,
    unknownKeys: Object.keys(parsed).filter((key) => !KNOWN_TOP_LEVEL_KEYS.has(key)),
  };
}

function loadOpenAiSecrets(options = {}) {
  const values = sourceValues(options);
  const apiKeyName = values.source === 'env' ? ENV_KEYS.apiKey : 'openai.apiKey';
  const apiKeyState = keyState(values.apiKey);
  if (apiKeyState !== 'set') {
    throw new SafeError(`${apiKeyName} is ${apiKeyState} in ${values.source === 'env' ? 'the process environment' : values.configPath}.`, 'OPENAI_API_KEY_UNAVAILABLE');
  }
  const apiKey = values.apiKey.trim();
  registerSecret(apiKey);
  return { apiKey, baseUrl: values.baseUrl, projectId: projectIdFacts(values.projectId).value || null, source: values.source, configPath: values.configPath };
}

function describeOpenAiConfig(options = {}) {
  let values;
  try {
    values = sourceValues(options);
  } catch (error) {
    return {
      source: options.source === 'env' ? 'env' : 'file',
      path: options.source === 'env' ? null : resolveOpenAiConfigPath(options.configPath),
      ok: false,
      problem: error.code || 'OPENAI_CONFIG_UNREADABLE',
    };
  }
  const state = keyState(values.apiKey);
  const keyFacts = { state };
  if (state === 'set') {
    const trimmed = values.apiKey.trim();
    keyFacts.length = trimmed.length;
    keyFacts.format = openAiKeyKind(trimmed);
  }
  const description = {
    source: values.source,
    path: values.configPath,
    ok: true,
    keys: { [values.source === 'env' ? ENV_KEYS.apiKey : 'openai.apiKey']: keyFacts },
    project_id: { name: values.source === 'env' ? ENV_KEYS.projectId : 'openai.projectId', ...projectIdFacts(values.projectId) },
    baseUrl: values.baseUrl,
    unknownTopLevelKeys: values.unknownKeys,
  };
  values = null;
  return description;
}

module.exports = {
  CONFIG_FILE_NAME,
  DEFAULT_JUDGE_CONFIG,
  DEFAULT_OPENAI_SUITE_CONFIG,
  ENV_KEYS,
  classifySecretValue,
  defaultOpenAiConfigPath,
  describeOpenAiConfig,
  isPlaceholderValue,
  loadOpenAiSecrets,
  openAiKeyKind,
  resolveJudgeConfig,
  resolveOpenAiConfigPath,
};
