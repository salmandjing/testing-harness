#!/usr/bin/env node
'use strict';

// Cross-platform zero-dependency OpenAI credentials helper for aux-ava-voice-tests.
// Works on macOS, Linux, and Windows without calling powershell.exe on macOS/Linux.
// Writes ~/.cursor/openai-realtime.json with chmod 0o600 on POSIX or restricted ACL on Windows.
// Never echoes, logs, or accepts an API key on the command line.

const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const DEFAULT_BASE_URL = 'https://api.openai.com';
const PROJECT_ID_PATTERN = /^proj_[A-Za-z0-9]{8,64}$/;
const HTTPS_URL_PATTERN = /^https:\/\/[A-Za-z0-9.-]+(?::\d+)?$/;
const KEY_SCRUB_PATTERN = /(sk-(?:proj-|svcacct-|admin-)?|xai-)[A-Za-z0-9_-]{12,}/g;

const HELP = `aux-ava-voice-tests OpenAI credentials setup (cross-platform: macOS, Linux, Windows)

Usage: node scripts/credentials-setup.js [options]

Options:
  --config-path <path>   Credential file path (default: ~/.cursor/openai-realtime.json)
  --base-url <url>       OpenAI API base URL (default: https://api.openai.com)
  --project-id <proj_>   Optional OpenAI project id (not required for GPT-Live dial-in)
  --keep-api-key         Keep the stored API key and update only baseUrl / projectId
  --from-env             Read the API key from OPENAI_API_KEY in the current shell environment
  --check                Read-only metadata check (writes nothing, prints no secret)
  --json                 Print metadata summary as JSON
  --help                 Show this help

Security:
  - Run this in your own terminal, never by pasting an API key into chat.
  - Passing --api-key on the command line is refused (process lists & shell history expose args).
  - Prompts hide key input; output prints metadata only (key kind, length, path, permissions).
  - File permissions are restricted to the current user (0600 on macOS/Linux; icacls ACL on Windows).
`;

function scrub(text) {
  return String(text || '').replace(KEY_SCRUB_PATTERN, '***');
}

function defaultConfigPath() {
  return path.join(os.homedir(), '.cursor', 'openai-realtime.json');
}

function classifyKeyKind(key) {
  if (/^sk-proj-[A-Za-z0-9_-]{20,}$/.test(key)) return 'project key (sk-proj-)';
  if (/^sk-svcacct-[A-Za-z0-9_-]{20,}$/.test(key)) return 'service account key (sk-svcacct-)';
  if (/^sk-admin-/.test(key)) return 'admin';
  if (/^sk-[A-Za-z0-9_-]{20,}$/.test(key)) return 'user key (sk-)';
  return 'unexpected';
}

function parseArgs(argv) {
  const options = {
    configPath: process.env.OPENAI_REALTIME_CONFIG_PATH || defaultConfigPath(),
    baseUrl: null,
    projectId: null,
    keepApiKey: false,
    fromEnv: false,
    check: false,
    json: false,
    help: false,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--help' || arg === '-h') { options.help = true; continue; }
    if (arg === '--keep-api-key') { options.keepApiKey = true; continue; }
    if (arg === '--from-env') { options.fromEnv = true; continue; }
    if (arg === '--check') { options.check = true; continue; }
    if (arg === '--json') { options.json = true; continue; }
    if (arg === '--api-key' || arg.startsWith('--api-key=')) {
      throw new Error('Refusing --api-key on the command line (secrets in argv leak via shell history and process lists). Run interactively or use --from-env.');
    }
    const next = () => {
      const value = argv[i + 1];
      if (value === undefined || value.startsWith('--')) throw new Error(`${arg} requires a value.`);
      i += 1;
      return value;
    };
    if (arg === '--config-path') { options.configPath = path.resolve(next()); continue; }
    if (arg === '--base-url') { options.baseUrl = next(); continue; }
    if (arg === '--project-id') { options.projectId = next(); continue; }
    throw new Error(`Unknown option: ${arg}. Run with --help.`);
  }
  return options;
}

function readExisting(configPath) {
  if (!fs.existsSync(configPath)) return null;
  const raw = fs.readFileSync(configPath, 'utf8').replace(/^\uFEFF/, '');
  if (!raw.trim()) return null;
  const parsed = JSON.parse(raw);
  return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : null;
}

/** Reads a secret line without echoing characters to the terminal (cross-platform TTY + non-TTY pipe). */
function readHiddenInput(promptText) {
  return new Promise((resolve, reject) => {
    if (!process.stdin.isTTY) {
      let data = '';
      process.stdin.setEncoding('utf8');
      process.stdin.on('data', (chunk) => { data += chunk; });
      process.stdin.on('end', () => resolve(data.split(/\r?\n/)[0] || ''));
      process.stdin.on('error', reject);
      return;
    }

    process.stderr.write(promptText);
    const stdin = process.stdin;
    const wasRaw = Boolean(stdin.isRaw);
    stdin.setRawMode(true);
    stdin.resume();
    stdin.setEncoding('utf8');

    let buffer = '';
    const cleanup = () => {
      stdin.removeListener('data', onData);
      stdin.setRawMode(wasRaw);
      stdin.pause();
    };
    const onData = (chunk) => {
      for (const ch of chunk) {
        if (ch === '\u0003') {
          cleanup();
          process.stderr.write('\n');
          reject(new Error('Cancelled by user.'));
          return;
        }
        if (ch === '\r' || ch === '\n') {
          cleanup();
          process.stderr.write('\n');
          resolve(buffer);
          return;
        }
        if (ch === '\u007f' || ch === '\b') {
          if (buffer.length > 0) buffer = buffer.slice(0, -1);
          continue;
        }
        if (ch >= ' ') buffer += ch;
      }
    };
    stdin.on('data', onData);
  });
}

function protectCredentialFile(filePath) {
  if (process.platform !== 'win32') {
    fs.chmodSync(filePath, 0o600);
    const mode = fs.statSync(filePath).mode & 0o777;
    return mode === 0o600 ? '0600 (owner read/write only)' : `mode ${mode.toString(8)}`;
  }
  const user = process.env.USERDOMAIN && process.env.USERNAME
    ? `${process.env.USERDOMAIN}\\${process.env.USERNAME}`
    : (process.env.USERNAME || os.userInfo().username);
  const acl = spawnSync('icacls', [filePath, '/inheritance:r', '/grant:r', `${user}:(R,W)`], {
    encoding: 'utf8',
    windowsHide: true,
  });
  if (acl.status === 0) return `restricted to ${user} (icacls)`;
  return `warning: icacls exited ${acl.status ?? 'error'}; restrict file access manually`;
}

function writeCredentialFileAtomic(filePath, doc) {
  const dir = path.dirname(filePath);
  fs.mkdirSync(dir, { recursive: true, ...(process.platform !== 'win32' ? { mode: 0o700 } : {}) });
  const tmpPath = `${filePath}.tmp-${process.pid}`;
  const json = `${JSON.stringify(doc, null, 2)}\n`;
  try {
    fs.writeFileSync(tmpPath, json, { encoding: 'utf8', mode: 0o600 });
    fs.renameSync(tmpPath, filePath);
  } catch (error) {
    try { fs.rmSync(tmpPath, { force: true }); } catch { /* ignore */ }
    throw error;
  }
  return protectCredentialFile(filePath);
}

function printResult(payload, asJson) {
  if (asJson) {
    process.stdout.write(`${scrub(JSON.stringify(payload, null, 2))}\n`);
    return;
  }
  if (!payload.ok) {
    process.stderr.write(`${scrub(payload.error)}\n`);
    return;
  }
  const lines = [
    `openai-realtime.json ${payload.action}: ${payload.path}`,
    `openai.apiKey: ${payload.key_status}${payload.key_length ? ` (length ${payload.key_length}, ${payload.key_kind})` : ''}`,
    `openai.baseUrl: ${payload.base_url}`,
    `openai.projectId: ${payload.project_id || 'none (not needed for GPT-Live dial-in)'}`,
    ...(payload.file_access ? [`file access: ${payload.file_access}`] : []),
    ...(payload.warning ? [`warning: ${payload.warning}`] : []),
  ];
  process.stdout.write(`${scrub(lines.join('\n'))}\n`);
}

async function main() {
  const options = parseArgs(process.argv.slice(2));
  if (options.help) {
    process.stdout.write(HELP);
    return;
  }

  let existing = null;
  try {
    existing = readExisting(options.configPath);
  } catch {
    if (options.check) {
      printResult({ ok: false, error: `${options.configPath} is not valid JSON.` }, options.json);
      process.exitCode = 1;
      return;
    }
    existing = null;
  }

  const storedBaseUrl = typeof existing?.openai?.baseUrl === 'string' && HTTPS_URL_PATTERN.test(existing.openai.baseUrl.replace(/\/+$/, ''))
    ? existing.openai.baseUrl.replace(/\/+$/, '')
    : DEFAULT_BASE_URL;
  const storedProjectId = typeof existing?.openai?.projectId === 'string' && PROJECT_ID_PATTERN.test(existing.openai.projectId.trim())
    ? existing.openai.projectId.trim()
    : null;
  const storedApiKey = typeof existing?.openai?.apiKey === 'string' ? existing.openai.apiKey.trim() : '';

  if (options.check) {
    const keySet = storedApiKey.length >= 20 && !/^sk-(?:proj-)?x+$/i.test(storedApiKey);
    const keyKind = keySet ? classifyKeyKind(storedApiKey) : null;
    const mode = fs.existsSync(options.configPath) && process.platform !== 'win32'
      ? `0${(fs.statSync(options.configPath).mode & 0o777).toString(8)}`
      : null;
    printResult({
      ok: Boolean(existing && keySet && keyKind !== 'admin'),
      action: 'checked',
      path: options.configPath,
      key_status: !existing ? 'file missing' : keySet ? 'set' : 'missing or placeholder',
      key_length: keySet ? storedApiKey.length : 0,
      key_kind: keyKind,
      base_url: storedBaseUrl,
      project_id: storedProjectId,
      file_access: mode,
      ...(keyKind === 'admin' ? { error: 'Stored key is an admin key (sk-admin-); replace it with a project key (sk-proj-).' } : {}),
    }, options.json);
    if (!existing || !keySet || keyKind === 'admin') process.exitCode = 1;
    return;
  }

  const baseUrl = options.baseUrl ? options.baseUrl.trim().replace(/\/+$/, '') : storedBaseUrl;
  if (!HTTPS_URL_PATTERN.test(baseUrl)) {
    throw new Error('Base URL must be an https URL such as https://api.openai.com. Nothing was written.');
  }

  let projectId = storedProjectId;
  if (options.projectId !== null) {
    const trimmed = options.projectId.trim();
    if (trimmed && !PROJECT_ID_PATTERN.test(trimmed)) {
      throw new Error('Project ID must match proj_<alphanumeric> (leave omitted for GPT-Live dial-in). Nothing was written.');
    }
    projectId = trimmed || null;
  }

  let apiKey = '';
  let keyStatus = 'stored';
  if (options.keepApiKey) {
    if (!storedApiKey) throw new Error('--keep-api-key was given, but no stored openai.apiKey exists. Nothing was written.');
    apiKey = storedApiKey;
    keyStatus = 'kept';
  } else if (options.fromEnv) {
    apiKey = String(process.env.OPENAI_API_KEY || '').trim();
    if (!apiKey) throw new Error('--from-env was given, but OPENAI_API_KEY is empty. Nothing was written.');
  } else {
    if (!options.json && process.stdin.isTTY) {
      process.stderr.write([
        'OpenAI API key setup for aux-ava-voice-tests (input hidden)',
        '  1. Open https://platform.openai.com/api-keys in your test project (with billing enabled).',
        '  2. Create a project secret key (sk-proj-...) with Live API, Realtime, and model listing access.',
        '  3. Paste it below (nothing is echoed or shown to the agent). Admin keys (sk-admin-) are refused.',
        '',
      ].join('\n'));
    }
    apiKey = (await readHiddenInput('Paste your OpenAI project API key (input hidden): ')).trim();
  }

  if (apiKey.length < 20) {
    throw new Error('The value entered is too short to be an OpenAI API key. Nothing was written.');
  }
  const keyKind = classifyKeyKind(apiKey);
  if (keyKind === 'admin') {
    throw new Error('Admin keys (sk-admin-) are refused. Create a project key (sk-proj-...) instead. Nothing was written.');
  }
  const keyLength = apiKey.length;

  const doc = {
    description: 'OpenAI credentials for the aux-ava-voice-tests skill. Secret file: never open, print, copy or commit it.',
    openai: {
      apiKey,
      baseUrl,
      projectId,
    },
  };
  const fileAccess = writeCredentialFileAtomic(options.configPath, doc);
  apiKey = '';

  printResult({
    ok: true,
    action: 'written',
    path: options.configPath,
    key_status: keyStatus,
    key_length: keyLength,
    key_kind: keyKind,
    base_url: baseUrl,
    project_id: projectId,
    file_access: fileAccess,
    ...(keyKind === 'unexpected' ? { warning: 'The key does not match standard OpenAI prefixes (sk-proj-/sk-svcacct-/sk-); verify you pasted the right key.' } : {}),
  }, options.json);
}

main().catch((error) => {
  const asJson = process.argv.includes('--json');
  printResult({ ok: false, error: scrub(error?.message || 'credentials-setup failed. Nothing secret was printed.') }, asJson);
  process.exitCode = 1;
});
