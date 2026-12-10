'use strict';

const path = require('node:path');

const SCRIPTS_DIR = path.resolve(__dirname, '..');
const secretRegistry = new Set();
const SECRET_KEY_PATTERN = /secret|password|token|authorization|api_?key|credential|signature/i;

class SafeError extends Error {
  constructor(message, code = 'SAFE_ERROR', details = undefined) {
    super(message);
    this.name = 'SafeError';
    this.code = code;
    this.details = details;
  }
}

function registerSecret(value) {
  if (typeof value === 'string' && value.length >= 6) secretRegistry.add(value);
}

function scrubText(value) {
  let text = String(value ?? '');
  const knownSecrets = [...secretRegistry].sort((left, right) => right.length - left.length);
  for (const secret of knownSecrets) text = text.split(secret).join('***');
  return text
    .replace(/(authorization\s*[:=]\s*)(?:basic|bearer|digest)\s+[^\s"',}]+/gi, '$1***')
    .replace(/\bBearer\s+[A-Za-z0-9._~+/=-]{12,}/g, 'Bearer ***')
    .replace(/whsec_[A-Za-z0-9+/=_-]{6,}/g, 'whsec_***')
    .replace(/\bxai-[A-Za-z0-9_-]{12,}/g, 'xai-***')
    .replace(/\bsk-[A-Za-z0-9_-]{16,}/g, 'sk-***')
    .replace(/(api key provided:\s*)[^\s"',}]+/gi, '$1***')
    .replace(/\b(sk|xai)-[A-Za-z0-9_-]*\*{2,}[A-Za-z0-9_*-]*/g, '$1-***')
    .replace(/(\/integrations\/webhooks\/)[^/\s"'?#<>\\]+(\/events)/gi, '$1***$2')
    .replace(/(\/channels\/)streaming-[A-Za-z0-9_-]+/gi, '$1***')
    .replace(/([?&](?:sig|signature|token|x-amz-signature|x-goog-signature)=)[^&\s"']+/gi, '$1***');
}

function scrubValue(value, depth = 0) {
  if (depth > 8) return '[TRUNCATED]';
  if (value === null || value === undefined) return value;
  if (typeof value === 'string') return scrubText(value);
  if (typeof value === 'number' || typeof value === 'boolean') return value;
  if (Array.isArray(value)) return value.map((item) => scrubValue(item, depth + 1));
  if (typeof value === 'object') {
    const output = {};
    for (const [key, child] of Object.entries(value)) {
      output[key] = SECRET_KEY_PATTERN.test(key) && typeof child === 'string' ? '***' : scrubValue(child, depth + 1);
    }
    return output;
  }
  return scrubText(value);
}

function errorLocation(error) {
  const stack = typeof error?.stack === 'string' ? error.stack.split('\n').slice(1) : [];
  for (const frame of stack) {
    const match = frame.match(/\(?([A-Za-z]:[\\/][^():]+|\/[^():]+):(\d+):\d+\)?\s*$/);
    if (match && path.resolve(match[1]).startsWith(SCRIPTS_DIR)) {
      return `${path.relative(SCRIPTS_DIR, match[1]).split(path.sep).join('/')}:${match[2]}`;
    }
  }
  return 'unknown';
}

const TRUSTED_ERROR_NAMES = new Set(['SafeError', 'ApiError', 'XaiApiError', 'OpenAiApiError']);

function describeError(error) {
  const name = error && typeof error.name === 'string' ? error.name : typeof error;
  if (TRUSTED_ERROR_NAMES.has(name)) {
    return scrubValue({
      type: name,
      code: error.code ?? null,
      status: error.status ?? null,
      message: String(error.message || '').slice(0, 600),
      details: error.details && typeof error.details === 'object' ? error.details : undefined,
    });
  }
  return { type: name, at: errorLocation(error) };
}

function printJson(value) {
  process.stdout.write(`${scrubText(JSON.stringify(value, null, 2))}\n`);
}

function printLine(text) {
  process.stdout.write(`${scrubText(text)}\n`);
}

let guardsInstalled = false;

function installProcessGuards(onFatal) {
  if (guardsInstalled) return;
  guardsInstalled = true;
  const handleFatal = (error) => {
    try {
      printJson({ ok: false, error: describeError(error) });
      if (typeof onFatal === 'function') onFatal();
    } catch {
      process.stdout.write('{"ok":false,"error":{"type":"FatalHandlerFailure"}}\n');
    }
    process.exitCode = 1;
    setTimeout(() => process.exit(1), 50).unref();
  };
  process.on('uncaughtException', handleFatal);
  process.on('unhandledRejection', handleFatal);
}

module.exports = {
  SafeError,
  describeError,
  errorLocation,
  installProcessGuards,
  printJson,
  printLine,
  registerSecret,
  scrubText,
  scrubValue,
};
