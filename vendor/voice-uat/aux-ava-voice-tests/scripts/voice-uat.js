#!/usr/bin/env node
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { SafeError, describeError, installProcessGuards, printJson, printLine } = require('./lib/scrub');
const { describeOpenAiConfig, loadOpenAiSecrets, resolveJudgeConfig, resolveOpenAiConfigPath } = require('./lib/openai-config');
const { OpenAiClient } = require('./lib/openai-client');
const { availableVendorIds, catalogue, getVendor, testerOf, validateTesterChoice } = require('./lib/vendors');
const { resolveVoiceDir, loadConfig, validateSuiteFiles, readJsonIfExists, writeJson, ROUND_ID_PATTERN } = require('./lib/suite');
const { planRound } = require('./lib/round-plan');
const { renderGenesysAssets, TARGETS: RENDER_TARGETS } = require('./lib/render');

const SKILL_DIR = path.resolve(__dirname, '..');
const BOOLEAN_FLAGS = new Set([
  'all',
  'confirm-apply',
  'confirm-delete',
  'deep',
  'download-recordings',
  'dry-run',
  'estimate-only',
  'force',
  'help',
  'json',
  'legacy-subagents',
  'live',
  'rejudge',
  'remove-openai-config',
  'skip-persist',
  'skip-rescore',
  'skip-validate',
  'skip-verify',
  'verify',
]);
const REPEATABLE = new Set(['change', 'skill']);

const HELP = `aux-ava-voice-tests CLI (Node 22+, zero dependencies — OpenAI GPT-Live dial-in + Unified Audio Judge)

AI caller & judge (OpenAI GPT-Live direct SIP dial-in + Arch D2 unified multimodal audio+telemetry judge)
  vendors [--slug <s>]                                     model catalogue, prices, OpenAI credential metadata and current suite selection
  tester-set --slug <s> --vendor openai [--model <m>] [--confirm-apply]
                                                           select the suite's OpenAI GPT-Live caller model (default: gpt-live-1.1)
  doctor [--slug <s>] [--openai-config <path>] [--openai-credentials env]
                                                           check Node 22+, required skills, OpenAI credentials metadata, model access and dial-in config
  voices [--slug <s>]                                      voices the OpenAI caller can use (built-in + custom voice_... IDs)
  smoke-check [--slug <s>] [--probes stereo-content,dtmf,judge-calibration] [--dry-run | --live] [--out <path>]
                                                           1-call verification probes for Live stereo content, DTMF send, and unified judge calibration

Genesys side (every network command pins --mcp-server <entry> --expect-org <orgId> [--mcp-config <path>],
defaulting to config.genesys.mcp_server, org_id and mcp_config when --slug is given; writes are dry runs without --confirm-apply)
  harness-entries                                          AVA harness entries in mcp.json (names only)
  whoami --mcp-server <entry>                              org id and name behind an entry
  gc-render --slug <s> [--what all|<targets>]              targets: ${Object.keys(RENDER_TARGETS).join(', ')}
  gc-check --slug <s>                                      validate dial-in trunk, caller-ID block, inbound flow, call route, bot flow and evaluation schema
  dialin-setup --slug <s> [--number +E164] [--termination-id <id>] [--inbound-host <fqdn>] [--skip-validate] [--confirm-apply]
                                                           provision or verify the full Genesys dial-in path via org-pinned sibling skills
                                                           (gc-telephony, gc-architect, gc-call-routing, gc-conversation-schemas), save IDs and run gc-check
  gc-evidence --slug <s> --round <R>                       match dial-in conversations by DNIS & caller ID and collect Genesys evidence
  gc-latency-enrich --slug <s> --round <R> [--recording-poll-ms N] [--download-recordings] [--leg-retry-ms 240000] [--concurrency 6]
                                                           parallel Genesys latency enrichment + canonical dual-channel trunk WAVs (ch0=caller, ch1=AVA)
  call-diagnose --slug <s> --conversation <id> [--sip-file <path>] [--deep]
  call-diagnose --slug <s> --round <R> [--deep]            SIP/Q.850 diagnostics + gc-telephony (sip-search, trunk-doctor) & gc-quality (conversation-check)
  round-persist --slug <s> --round <R> [--confirm-apply] [--verify]
                                                           persist calibrated evaluation records via gc-conversation-schemas (mode api); --verify reads them back immediately

Voice UAT workspace (.ava-lifecycle/<slug>/voice-uat)
  init --slug <s> --ava-name <name> [--model gpt-live-1.1] [--workspace <dir>]
  suite-validate --slug <s>
  round-plan --slug <s> [--round R01] [--only UAT-01,UAT-02] [--attempts N] [--ava-version V] [--purpose smoke|iteration|regression] [--estimate-only]
  run-round --slug <s> --round <R> [--max-wait-minutes 45] place GPT-Live dial-in calls (config.runner.lanes concurrent lanes) and capture Live audio/transcripts
  round-status --slug <s> --round <R>
  round-stop --slug <s> --round <R>
  evidence-pack --slug <s> --round <R>                     build per-slot evidence packs with Layer-0 trajectory validation & silence timeline markers
  round-judge --slug <s> --round <R> [--slots <ids>] [--rejudge] [--engine realtime-mini-tiered|audio-rest] [--concurrency 4]
                                                           run the unified post-call multimodal audio+telemetry judge (Arch D2 default, Arch D3 REST opt-in)
  judge-prompts --slug <s> --round <R> [--legacy-subagents] [--per-judge 4] [--slots <ids>] [--rejudge]
                                                           emit the single lightweight round-triage prompt over finished judge/*.json verdicts
  judge-lint --slug <s> --round <R>
  score --slug <s> --round <R>
  round-close --slug <s> --round <R> [--confirm-apply] [--rejudge] [--engine <e>] [--concurrency N] [--leg-retry-ms N] [--skip-persist] [--skip-verify] [--legacy-subagents]
                                                           after run-round: gc-evidence -> gc-latency-enrich -> evidence-pack -> round-judge -> judge-lint -> score -> round-triage prompt -> round-persist
  round-finish --slug <s> --round <R> [--confirm-apply] [--skip-verify]
                                                           judge-lint -> score -> round-persist (+ immediate --verify in api mode) -> report
  human-review --slug <s> --round <R> --slot <id> --genesys-conversation <uuid> --verdict pass|fail|incomplete --note "<text>" [--pipeline-verdict <s>] [--pipeline-attempt A1]
  loop-note --slug <s> --round <R> --ava-version <V> --change "<text>" [--change ...] [--skill <name> ...] [--note "<text>"]
  report --slug <s>[,<s2>] | --all [--out <file.html>] [--skip-rescore]
                                                           branded HTML dashboard per AVA (voice-uat/report/voice-uat-report.html)

Skills & decommission
  deps [--workspace <dir>]                                 verify every required & when_used sibling skill in dependencies.json
  teardown --slug <s>[,<s2>] | --all [--confirm-delete] [--remove-openai-config]
                                                           delete Genesys assets created by this skill via org-pinned sibling CLIs (gc-call-routing, gc-architect, gc-conversation-schemas, gc-telephony)
  teardown --slug <s>[,<s2>] | --all --verify              confirm everything in teardown-log.json is gone
`;

function parseArgs(argv) {
  const options = {};
  const positionals = [];
  let passthrough = [];
  for (let index = 0; index < argv.length; index += 1) {
    const token = argv[index];
    if (token === '--') {
      passthrough = argv.slice(index + 1);
      break;
    }
    if (token.startsWith('--')) {
      const key = token.slice(2);
      if (BOOLEAN_FLAGS.has(key)) {
        options[key] = true;
        continue;
      }
      const value = argv[index + 1];
      if (value === undefined || value.startsWith('--')) throw new SafeError(`--${key} needs a value.`, 'ARG_MISSING');
      index += 1;
      if (REPEATABLE.has(key)) options[key] = [...(options[key] || []), value];
      else options[key] = value;
    } else positionals.push(token);
  }
  return { command: positionals[0] || 'help', options, passthrough };
}

function openAiSourceOptions(options) {
  return { configPath: options['openai-config'], source: options['openai-credentials'] === 'env' ? 'env' : 'file' };
}

const OPENAI_KEY_STEP = 'API key: open https://platform.openai.com/api-keys in your test project (billing enabled), click "Create new secret key" (project key sk-proj-..., allowing Live API, Realtime, and model listing), and copy it. Admin keys (sk-admin-) are refused.';
const OPENAI_RUN_SETUP_STEP = 'Run the cross-platform credentials helper in your own terminal (never paste the key into chat). Input is hidden and the file is locked to your user (chmod 0600 on macOS/Linux; restricted ACL on Windows).';

/** Cross-platform Node.js credentials setup guidance (macOS, Linux, Windows — never calls powershell.exe on macOS/Linux). */
function credentialsSetup(options, reason) {
  const sourceOptions = openAiSourceOptions(options);
  if (sourceOptions.source === 'env') return null;
  const scriptPath = path.join(__dirname, 'credentials-setup.js');
  const args = [`"${scriptPath}"`];
  if (sourceOptions.configPath) args.push('--config-path', `"${path.resolve(sourceOptions.configPath)}"`);
  return {
    vendor: 'openai',
    reason,
    command: `node ${args.join(' ')}`,
    tell_user: [OPENAI_KEY_STEP, OPENAI_RUN_SETUP_STEP],
    how: 'Give the user the tell_user steps and the cross-platform `node scripts/credentials-setup.js` command so they paste their OpenAI project key in their own terminal (never in chat). Once they say done, run doctor again.',
  };
}

function openAiClientFrom(options) {
  const secrets = loadOpenAiSecrets(openAiSourceOptions(options));
  return { client: new OpenAiClient({ apiKey: secrets.apiKey, baseUrl: secrets.baseUrl }), secrets };
}

/** The suite config when --slug or --voice-dir names one that exists, else null. */
function optionalConfig(options) {
  if (!options.slug && !options['voice-dir']) return null;
  let voiceDir;
  try {
    voiceDir = resolveVoiceDir(options);
  } catch {
    return null;
  }
  return fs.existsSync(path.join(voiceDir, 'config.json')) ? loadConfig(voiceDir) : null;
}

function credentialSummary(description) {
  const keyEntry = Object.entries(description.keys || {}).find(([name]) => /apiKey|API_KEY/.test(name));
  return {
    file: description.path || null,
    source: description.source || null,
    ready: Boolean(description.ok && keyEntry?.[1]?.state === 'set' && !/^admin/.test(keyEntry?.[1]?.format || '')),
    key_state: description.ok ? keyEntry?.[1]?.state || 'missing' : 'file missing or unreadable',
    key_format: keyEntry?.[1]?.format || null,
  };
}

function requireRound(options) {
  if (!ROUND_ID_PATTERN.test(options.round || '')) throw new SafeError('Pass --round R01 (two or three digits).', 'ARG_MISSING');
  return options.round;
}

async function commandDeps(options) {
  const { checkDependencies } = require('./lib/dependencies');
  const result = checkDependencies({ workspace: path.resolve(options.workspace || process.cwd()) });
  printJson(result);
  if (result.stop) process.exitCode = 1;
}

async function doctorOpenAi(options, config) {
  const facts = { openaiConfig: describeOpenAiConfig(openAiSourceOptions(options)), openai: null };
  const problems = [];
  const warnings = [];
  const keyFacts = Object.values(facts.openaiConfig.keys || {})[0];
  const vendor = getVendor('openai');
  const tester = config ? testerOf(config) : null;
  const judgeCfg = config?.judge || config?.openai?.judge ? resolveJudgeConfig(config?.judge ? config : { ...config, judge: config?.openai?.judge }) : resolveJudgeConfig({});
  const primaryJudge = judgeCfg.primary_model;
  const escalationJudge = judgeCfg.escalation_model;
  const restJudge = judgeCfg.rest_model;
  const callerModel = tester?.model || vendor.default_model || 'gpt-live-1.1';
  const requiredModels = [...new Set([callerModel, primaryJudge, escalationJudge])];
  const optionalModels = judgeCfg.engine === 'audio-rest' ? [restJudge] : [];

  if (keyFacts?.state === 'set' && !/^admin/.test(keyFacts.format || '')) {
    try {
      const { client } = openAiClientFrom(options);
      const models = await client.listModels();
      facts.openai = {
        reachable: true,
        realtimeModels: models.filter((model) => /realtime|^gpt-live|^gpt-audio/i.test(model)).sort(),
        catalogueModels: Object.fromEntries((vendor.models || []).map((model) => [model.id, models.includes(model.id)])),
        requiredModels: Object.fromEntries(requiredModels.map((model) => [model, models.includes(model)])),
        ...(optionalModels.length ? { restJudgeModels: Object.fromEntries(optionalModels.map((model) => [model, models.includes(model)])) } : {}),
      };
    } catch (error) {
      facts.openai = { reachable: false, error: describeError(error) };
    }
  }

  let setup = null;
  const keyRefused = [401, 403].includes(facts.openai?.error?.status);
  if (!facts.openaiConfig.ok) {
    problems.push('openai-realtime.json is missing or unreadable: run `node scripts/credentials-setup.js` (credentials_setup).');
    setup = credentialsSetup(options, 'openai-realtime.json is missing or unreadable');
  } else if (keyFacts?.state !== 'set') {
    problems.push('The OpenAI API key is not set (or is a placeholder): run `node scripts/credentials-setup.js` (credentials_setup).');
    setup = credentialsSetup(options, 'the OpenAI API key is not set');
  }
  if (/^admin/.test(keyFacts?.format || '')) {
    problems.push('The stored OpenAI key is an admin key: replace it with a project key (sk-proj-...) via `node scripts/credentials-setup.js`.');
    setup = credentialsSetup(options, 'the stored key is an admin key');
  }
  if (facts.openai && !facts.openai.reachable) {
    problems.push(keyRefused ? 'The OpenAI API refused the stored key: store a valid project key via `node scripts/credentials-setup.js`.' : 'The OpenAI API was unreachable.');
    if (keyRefused) setup = credentialsSetup(options, 'the OpenAI API refused the stored key');
  }
  if (facts.openai?.reachable) {
    const missingRequired = Object.entries(facts.openai.requiredModels || {}).filter(([, listed]) => !listed).map(([model]) => model);
    if (missingRequired.length) {
      problems.push(`OpenAI project does not list required dial-in/judge model(s): ${missingRequired.join(', ')} (check project Limits & model access in platform.openai.com).`);
    }
    const missingRest = Object.entries(facts.openai.restJudgeModels || {}).filter(([, listed]) => !listed).map(([model]) => model);
    if (missingRest.length) {
      problems.push(`Configured audio-rest judge model is not listed in this OpenAI project: ${missingRest.join(', ')}.`);
    }
  }
  if (config) {
    try {
      const { dialInSettings } = require('./lib/dial-in');
      const settings = dialInSettings(config);
      facts.dial_in = {
        number: settings.number,
        provider_url: settings.providerUrl,
        caller_model: callerModel,
        judge_engine: judgeCfg.engine || 'realtime-mini-tiered',
        primary_judge: primaryJudge,
        escalation_judge: escalationJudge,
      };
    } catch (error) {
      problems.push(`${error.message} (run dialin-setup --slug <s> to configure the Genesys BYOC Cloud dial-in path).`);
    }
  }
  warnings.push('Dial-in mode: OpenAI GPT-Live calls the Genesys inbound UAT flow over TLS+SRTP; dialin-setup --slug <s> provisions & verifies the Genesys side, and smoke-check --slug <s> probes stereo content, DTMF, and judge calibration.');
  return { configured: facts.openaiConfig.ok, problems, warnings, facts, setup };
}

async function commandDoctor(options) {
  const { checkDependencies } = require('./lib/dependencies');
  const { supportedLanguagesSummary } = require('./lib/languages');
  const skills = checkDependencies({ workspace: path.resolve(options.workspace || process.cwd()) });
  const config = optionalConfig(options);
  const report = {
    vendor_scope: 'openai',
    skills: { ok: skills.ok, stop: skills.stop, message: skills.message, skills_root: skills.skills_root, required: skills.required, when_used: skills.when_used, blocking: skills.blocking, later: skills.later },
    node: { version: process.version, ok: Number(process.versions.node.split('.')[0]) >= 22, builtInWebSocket: typeof WebSocket === 'function' },
  };
  const problems = [];
  const warnings = [];
  if (skills.stop) problems.push(skills.message);
  else if (skills.later.length) warnings.push(skills.message);
  if (!report.node.ok || !report.node.builtInWebSocket) problems.push('Node.js 22 or later is required.');

  const result = await doctorOpenAi(options, config);
  Object.assign(report, result.facts);
  problems.push(...result.problems);
  warnings.push(...result.warnings);
  const readyVendors = result.problems.length ? [] : ['openai'];

  printJson({
    ok: problems.length === 0,
    problems,
    warnings,
    ready_vendors: readyVendors,
    ...(result.setup ? { credentials_setup: [result.setup] } : {}),
    supported_languages: supportedLanguagesSummary('openai'),
    ...report,
  });
}

async function commandVoices() {
  const { openAiVoiceList } = require('./lib/openai-client');
  printJson({
    ok: true,
    vendor: 'openai',
    voices: openAiVoiceList(),
    note: 'A custom voice object ({ id: "voice_..." }) from the same OpenAI project also works as a persona voice (and is preserved in barge-in fixture synthesis).',
  });
}

async function commandVendors(options) {
  const config = optionalConfig(options);
  let selected = null;
  let selectionProblem = null;
  if (config) {
    try {
      const tester = testerOf(config);
      selected = { vendor: tester.vendor, vendor_label: tester.vendor_label, model: tester.model, usd_per_minute: tester.usd_per_minute, explicit: Boolean(config.tester?.vendor) };
    } catch (error) {
      selectionProblem = describeError(error);
    }
  }
  const summary = credentialSummary(describeOpenAiConfig(openAiSourceOptions(options)));
  const setup = summary.ready ? null : credentialsSetup(options, `openai credentials are not ready (${summary.key_state})`);
  if (setup) {
    summary.setup_command = setup.command;
    summary.setup_tell_user = setup.tell_user;
  }
  printJson({
    ok: true,
    vendors: catalogue(),
    available: availableVendorIds(),
    credentials: { openai: summary },
    selected,
    ...(selectionProblem ? { selection_problem: selectionProblem } : {}),
    next: summary.ready
      ? 'OpenAI credentials are ready. Use init (default: openai / gpt-live-1.1) or tester-set to configure the suite.'
      : 'OpenAI credentials are not ready: give the user setup_tell_user and setup_command (`node scripts/credentials-setup.js`) so they save their project key locally, then run doctor.',
  });
}

function commandTesterSet(options) {
  const { applyTesterChoice, nextStepsAfterSwitch } = require('./lib/tester-config');
  const voiceDir = resolveVoiceDir(options);
  const vendor = options.vendor || 'openai';
  const choice = validateTesterChoice(vendor, options.model);
  const configPath = path.join(voiceDir, 'config.json');
  if (!fs.existsSync(configPath)) throw new SafeError('config.json not found: run init first.', 'CONFIG_MISSING');
  const config = loadConfig(voiceDir);
  const before = { vendor: String(config.tester?.vendor || 'openai'), model: config.tester?.model || null };
  const result = applyTesterChoice(config, choice);
  const priced = testerOf(config);
  const after = { vendor: priced.vendor, model: priced.model, known_model: priced.known_model, call_direction: 'dial_in', usd_per_minute: priced.usd_per_minute, price_basis: priced.price_basis };
  if (!options['confirm-apply']) {
    printJson({ ok: true, dryRun: true, before, after, changes: result.changes, hint: 'Re-run with --confirm-apply after the user approves.' });
    return;
  }
  writeJson(configPath, config);
  printJson({ ok: true, before, after, changes: result.changes, next: result.vendorChanged ? nextStepsAfterSwitch(choice.vendor, choice.model) : ['Model updated: run round-plan to review the cost estimate.'] });
}

function commandInit(options) {
  const voiceDir = resolveVoiceDir(options);
  if (!options['ava-name']) throw new SafeError('Pass --ava-name "<AVA name>".', 'ARG_MISSING');
  const vendor = options.vendor || 'openai';
  const choice = validateTesterChoice(vendor, options.model);
  fs.mkdirSync(path.join(voiceDir, 'uats'), { recursive: true });
  fs.mkdirSync(path.join(voiceDir, 'rounds'), { recursive: true });
  const created = [];
  const notes = [];
  const configPath = path.join(voiceDir, 'config.json');
  if (!fs.existsSync(configPath)) {
    const config = JSON.parse(fs.readFileSync(path.join(SKILL_DIR, 'templates', 'voice-uat-config.example.json'), 'utf8'));
    const shortName = options['ava-name'].replace(/\s+AVA$/i, '').slice(0, 40);
    config.ava.slug = options.slug || path.basename(path.dirname(voiceDir));
    config.ava.name = options['ava-name'];
    if (config.ava.test_copy) config.ava.test_copy.name = `${options['ava-name']} - Voice UAT`;
    for (const key of ['bot_flow', 'inbound_flow', 'call_route']) {
      if (config.genesys?.[key]?.name) {
        config.genesys[key].name = config.genesys[key].name.replace('<AVA short name>', shortName);
      }
    }
    require('./lib/tester-config').initTesterConfig(config, choice);
    writeJson(configPath, config);
    created.push('config.json');
  } else if (options.vendor || options.model) {
    notes.push('config.json already exists and was not changed: use tester-set to switch the model.');
  }
  const suitePath = path.join(voiceDir, 'suite.json');
  if (!fs.existsSync(suitePath)) {
    const suite = JSON.parse(fs.readFileSync(path.join(SKILL_DIR, 'templates', 'suite.example.json'), 'utf8'));
    suite.ava.slug = options.slug || path.basename(path.dirname(voiceDir));
    suite.ava.name = options['ava-name'];
    suite.uats = [];
    writeJson(suitePath, suite);
    created.push('suite.json');
  }
  const tester = testerOf(loadConfig(voiceDir));
  printJson({ ok: true, voiceDir, created, tester: { vendor: tester.vendor, model: tester.model, usd_per_minute: tester.usd_per_minute }, ...(notes.length ? { notes } : {}), next: 'Fill config.json (non-secret ids only) and author uats/*.json, then suite-validate and dialin-setup.' });
}

function commandSuiteValidate(options) {
  const result = validateSuiteFiles(resolveVoiceDir(options));
  printJson({ ok: result.ok, ...result });
  if (!result.ok) process.exitCode = 1;
}

function commandGcRender(options) {
  const result = renderGenesysAssets(resolveVoiceDir(options), options.what || 'all');
  printJson({ ok: true, ...result });
}

function commandRoundPlan(options) {
  const { plan, roundDir } = planRound({
    voiceDir: resolveVoiceDir(options),
    roundId: options.round,
    only: options.only,
    attempts: options.attempts,
    avaVersion: options['ava-version'] ?? null,
    purpose: options.purpose || 'iteration',
    estimateOnly: Boolean(options['estimate-only']),
  });
  if (options['estimate-only']) {
    printJson({ ok: true, estimate_only: true, calls: plan.slots.length, ...(plan.smoke_uat ? { smoke_uat: plan.smoke_uat } : {}), full_round: plan.full_round, certifies: plan.certifies, estimate: plan.estimate, warnings: plan.warnings, note: 'Nothing was written; plan the round without --estimate-only to run it.' });
    return;
  }
  printJson({
    ok: true,
    roundDir,
    round: plan.round_id,
    calls: plan.slots.length,
    ...(plan.smoke_uat ? { smoke_uat: plan.smoke_uat } : {}),
    full_round: plan.full_round,
    certifies: plan.certifies,
    estimate: plan.estimate,
    warnings: plan.warnings,
  });
}

function testAvaName(config) {
  return config.ava?.mode === 'direct' ? config.ava?.name : config.ava?.test_copy?.name || config.ava?.name;
}

function evaluationStoreFor(config, client, pin = null) {
  const { EvaluationStore } = require('./lib/gc-relay');
  const mode = config.genesys?.evaluation_store?.mode || 'api';
  return new EvaluationStore({ mode, client, schemaId: config.genesys?.evaluation_schema?.id || null, pin });
}

async function commandRunRound(options) {
  const { RoundRunner } = require('./lib/round-runner');
  const { dialInSettings } = require('./lib/dial-in');
  const voiceDir = resolveVoiceDir(options);
  const roundId = requireRound(options);
  const roundDir = path.join(voiceDir, 'rounds', roundId);
  const config = loadConfig(voiceDir);
  const tester = testerOf(config);
  if (!tester.dial_in) throw new SafeError('run-round requires OpenAI GPT-Live dial-in mode: switch with tester-set --vendor openai --model gpt-live-1.1.', 'NOT_DIAL_IN');
  const dialIn = dialInSettings(config);
  const { client, secrets } = openAiClientFrom(options);
  const { client: genesys, entry, org, mcpConfig } = await pinnedGenesys(options);
  const pin = { entry, orgId: org.id, mcpConfig };
  const evaluationStore = evaluationStoreFor(config, genesys, pin);
  const runner = new RoundRunner({
    roundDir,
    vendor: tester.vendor,
    vendorClient: client,
    apiKey: secrets.apiKey,
    genesys,
    evaluationStore,
    avaName: testAvaName(config),
    maxWaitMinutes: options['max-wait-minutes'] || config.runner?.max_wait_minutes || 45,
    dialIn: { providerUrl: dialIn.providerUrl },
    lanes: config.runner?.lanes || 4,
    dialGapSeconds: config.runner?.dial_gap_seconds ?? 2,
  });
  const stopFile = path.join(roundDir, 'STOP');
  if (fs.existsSync(stopFile)) fs.unlinkSync(stopFile);
  await runner.run();
}

async function commandRoundJudge(options) {
  const { judgeRound } = require('./lib/unified-audio-judge');
  const voiceDir = resolveVoiceDir(options);
  const roundId = requireRound(options);
  const roundDir = path.join(voiceDir, 'rounds', roundId);
  const only = String(options.slots || '').split(',').map((item) => item.trim()).filter(Boolean);
  const concurrency = options.concurrency !== undefined ? Number(options.concurrency) : undefined;
  if (concurrency !== undefined && (!Number.isInteger(concurrency) || concurrency < 1 || concurrency > 16)) {
    throw new SafeError('--concurrency must be an integer from 1 to 16.', 'ARG_INVALID');
  }
  const { client, secrets } = openAiClientFrom(options);
  const result = await judgeRound({
    voiceDir,
    roundId,
    roundDir,
    openaiClient: client,
    apiKey: secrets.apiKey,
    baseUrl: secrets.baseUrl,
    only: only.length ? only : undefined,
    rejudge: Boolean(options.rejudge),
    concurrency,
    engine: options.engine || undefined,
  });
  printJson(result);
  if (!result.ok) process.exitCode = 1;
}

async function commandSmokeCheck(options) {
  const { runSmokeCheck } = require('./lib/smoke-check');
  const config = optionalConfig(options);
  const voiceDir = config ? resolveVoiceDir(options) : null;
  const live = Boolean(options.live) && !options['dry-run'];
  const probes = options.probes ? String(options.probes).split(',').map((item) => item.trim()).filter(Boolean) : undefined;
  let openaiClient = null;
  let apiKey = null;
  let baseUrl = null;
  let genesysClient = null;
  if (live) {
    const openAi = openAiClientFrom(options);
    openaiClient = openAi.client;
    apiKey = openAi.secrets.apiKey;
    baseUrl = openAi.secrets.baseUrl;
    if (config || options['expect-org']) {
      genesysClient = (await pinnedGenesys(options)).client;
    }
  }
  const result = await runSmokeCheck({
    config,
    voiceDir,
    probes,
    dryRun: !live,
    live,
    openaiClient,
    genesysClient,
    apiKey,
    baseUrl,
    out: () => {},
  });
  if (options.out) {
    const outFile = path.resolve(options.out);
    fs.mkdirSync(path.dirname(outFile), { recursive: true });
    writeJson(outFile, result);
  }
  printJson(result);
  if (!result.ok) process.exitCode = 1;
}

async function commandRoundPersist(options) {
  const { persistRound, verifyRound } = require('./lib/gc-persist');
  const voiceDir = resolveVoiceDir(options);
  const roundId = requireRound(options);
  const config = loadConfig(voiceDir);
  const { client, entry, org, mcpConfig } = await pinnedGenesys(options);
  const pin = { entry, orgId: org.id, mcpConfig };
  if (options.verify) {
    const result = await verifyRound({ voiceDir, roundId, client, pin });
    printJson({ ok: result.all_found, org, ...result });
    if (!result.all_found) process.exitCode = 1;
    return;
  }
  const store = evaluationStoreFor(config, client, pin);
  const result = await persistRound({ voiceDir, roundId, store, avaName: testAvaName(config), confirm: Boolean(options['confirm-apply']) });
  printJson({
    ok: result.totals.failed === 0,
    org,
    ...result,
    next: options['confirm-apply']
      ? (store.mode === 'off' ? 'evaluation_store.mode is off: records stay local only.' : 'Run round-persist --verify to confirm the records in Genesys (api mode writes synchronously; no wait required).')
      : 'Re-run with --confirm-apply.',
  });
  if (result.totals.failed) process.exitCode = 1;
}

function commandRoundStatus(options) {
  const roundDir = path.join(resolveVoiceDir(options), 'rounds', requireRound(options));
  const status = readJsonIfExists(path.join(roundDir, 'status.json'));
  const plan = readJsonIfExists(path.join(roundDir, 'plan.json'));
  const callsDir = path.join(roundDir, 'calls');
  const calls = fs.existsSync(callsDir) ? fs.readdirSync(callsDir).filter((name) => name.endsWith('.json')).length : 0;
  printJson({ ok: Boolean(plan), status, planned: plan?.slots?.length || 0, callsWritten: calls, missed_slots: status?.missed_slots || [] });
}

function commandRoundStop(options) {
  const roundDir = path.join(resolveVoiceDir(options), 'rounds', requireRound(options));
  fs.writeFileSync(path.join(roundDir, 'STOP'), new Date().toISOString(), 'utf8');
  printJson({ ok: true, message: 'STOP file written; the runner hangs up active GPT-Live calls and exits within a few seconds.' });
}

async function commandHarnessEntries(options) {
  const { harnessEntries } = require('./lib/gc-evidence');
  printJson({ ok: true, ...harnessEntries(options) });
}

async function commandWhoami(options) {
  const { genesysClientFor, resolveIdentity } = require('./lib/gc-evidence');
  const { client, region, entry } = genesysClientFor(options);
  const org = await resolveIdentity(client, options['expect-org']);
  printJson({ ok: true, entry, region, org });
}

function configuredValue(value) {
  return typeof value === 'string' && value && !value.startsWith('<') ? value : null;
}

async function pinnedGenesys(options) {
  const { genesysClientFor, resolveIdentity } = require('./lib/gc-evidence');
  const pin = { ...options };
  if ((!pin['mcp-server'] || !pin['expect-org']) && (options.slug || options['voice-dir'])) {
    let config = null;
    try {
      config = loadConfig(resolveVoiceDir(options));
    } catch {
      config = null;
    }
    pin['mcp-server'] ||= configuredValue(config?.genesys?.mcp_server);
    pin['mcp-config'] ||= configuredValue(config?.genesys?.mcp_config);
    pin['expect-org'] ||= configuredValue(config?.genesys?.org_id);
  }
  if (!pin['expect-org']) throw new SafeError('Pass --expect-org <orgId> or set config.genesys.org_id (confirm the org with whoami first).', 'ARG_MISSING');
  const { client, entry, region } = genesysClientFor(pin);
  const org = await resolveIdentity(client, pin['expect-org']);
  return { client, entry, org, region, mcpConfig: pin['mcp-config'] || null };
}

async function commandGcCheck(options) {
  const { checkAssets } = require('./lib/gc-ops');
  const { client, org } = await pinnedGenesys(options);
  const voiceDir = resolveVoiceDir(options);
  const result = await checkAssets({ voiceDir, client });
  printJson({ ok: result.ready, org, ...result });
  if (!result.ready) process.exitCode = 1;
}

function gcCheckSummary(result) {
  return {
    ready: result.ready,
    errors: result.errors,
    warnings: result.warnings,
    failing: result.checks.filter((check) => check.severity !== 'ok').map((check) => ({ item: check.item, severity: check.severity, detail: check.detail })),
  };
}

async function commandDialInSetup(options) {
  const setup = require('./lib/dialin-setup');
  const { checkAssets } = require('./lib/gc-ops');
  const voiceDir = resolveVoiceDir(options);
  const { client, entry, org, region, mcpConfig } = await pinnedGenesys(options);
  const pin = { entry, orgId: org.id, mcpConfig };
  const plan = await setup.planDialInSetup({
    voiceDir,
    client,
    region,
    org,
    number: options.number || null,
    terminationId: options['termination-id'] || null,
    inboundHost: options['inbound-host'] || null,
  });
  const writes = plan.steps.filter((step) => ['create', 'update'].includes(step.action));
  const blockedAtPlan = plan.steps.filter((step) => step.action === 'blocked');
  if (!options['confirm-apply'] || blockedAtPlan.length) {
    await setup.validatePlan({ steps: plan.steps, pin, skipValidate: Boolean(options['skip-validate']) });
    const blocked = plan.steps.filter((step) => step.action === 'blocked');
    const failedChecks = plan.steps.filter((step) => (step.validation || []).some((check) => check.ok === false));
    const configOnly = plan.steps.filter((step) => ['reuse', 'set'].includes(step.action));
    let next;
    if (blocked.length) next = `Resolve the blocked step${blocked.length === 1 ? '' : 's'} (${blocked.map((step) => step.step || step.key).join(', ')}) as each detail says, then run dialin-setup again.`;
    else if (failedChecks.length) next = `A gc-* dry run refused ${failedChecks.map((step) => step.key).join(', ')}: fix what its reason says (for example publish the AVA test copy first), then run dialin-setup again.`;
    else if (writes.length) next = `Show the user this plan (${writes.length} Genesys write${writes.length === 1 ? '' : 's'}: ${writes.map((step) => `${step.action} ${step.key}`).join(', ')}). After approval re-run with --confirm-apply: it runs them in order, saves every id in config.json and runs gc-check.`;
    else if (configOnly.length) next = 'Nothing to create in Genesys. Re-run with --confirm-apply to save the reused ids and the inbound address in config.json (no Genesys writes); it then runs gc-check.';
    else next = 'Everything is in place: run gc-check or smoke-check, then round-plan --purpose smoke.';
    printJson({
      ok: blocked.length === 0 && failedChecks.length === 0,
      dryRun: true,
      org,
      region,
      dial_in_number: plan.number,
      writes: writes.length,
      steps: plan.steps.map(setup.stepView),
      ...(plan.notes.length ? { notes: plan.notes } : {}),
      ...(options['confirm-apply'] && blockedAtPlan.length ? { refused: 'Nothing was applied: a step is blocked.' } : {}),
      next,
    });
    if (blocked.length || failedChecks.length) process.exitCode = 1;
    return;
  }
  const result = await setup.applyPlan({ steps: plan.steps, voiceDir, pin });
  const check = result.stopped_at ? null : gcCheckSummary(await checkAssets({ voiceDir, client }));
  const failed = plan.steps.find((step) => step.key === result.stopped_at);
  printJson({
    ok: !result.stopped_at && Boolean(check?.ready),
    dryRun: false,
    org,
    region,
    dial_in_number: plan.number,
    steps: plan.steps.map(setup.stepView),
    saved_to_config: result.saved,
    ...(plan.notes.length ? { notes: plan.notes } : {}),
    ...(result.stopped_at ? { stopped_at: result.stopped_at } : {}),
    ...(check ? { gc_check: check } : {}),
    next: result.stopped_at
      ? `Stopped at ${result.stopped_at}: ${failed?.reason || 'see the step'}. Earlier steps are saved; fix the cause and run dialin-setup again (it resumes).`
      : check.ready
        ? 'The Genesys side is ready. Next: smoke-check --slug <s> --dry-run (or round-plan --slug <s> --purpose smoke), then run-round.'
        : 'Provisioned, but gc-check still reports problems (gc_check.failing): fix them, then run gc-check again.',
  });
  if (result.stopped_at || !check?.ready) process.exitCode = 1;
}

async function commandGcEvidence(options) {
  const { collectEvidence } = require('./lib/gc-evidence');
  const voiceDir = resolveVoiceDir(options);
  const roundDir = path.join(voiceDir, 'rounds', requireRound(options));
  const config = loadConfig(voiceDir);
  const plan = readJsonIfExists(path.join(roundDir, 'plan.json'));
  const dialInNumber = plan?.dial_in?.number || config.openai?.dial_in?.number || null;
  if (!dialInNumber) throw new SafeError('No dial-in number in plan.json or config.openai.dial_in.number (run dialin-setup first).', 'ARG_MISSING');
  const { client, org } = await pinnedGenesys(options);
  const result = await collectEvidence({ roundDir, client, dialInNumber });
  printJson({ ok: true, org, ...result.summary });
}

async function commandGcLatencyEnrich(options) {
  const { enrichRoundLatency } = require('./lib/gc-latency-enrich');
  const voiceDir = resolveVoiceDir(options);
  const roundDir = path.join(voiceDir, 'rounds', requireRound(options));
  const config = loadConfig(voiceDir);
  const botFlowId = options['bot-flow-id'] || config.genesys?.bot_flow?.id;
  if (!botFlowId) throw new SafeError('No bot flow id: pass --bot-flow-id or set config.genesys.bot_flow.id.', 'ARG_MISSING');
  const recordingPollMaxMs = options['recording-poll-ms'] !== undefined ? Number(options['recording-poll-ms']) : 300000;
  const downloadRecordings = Boolean(options['download-recordings']);
  const legRetryMs = options['leg-retry-ms'] !== undefined ? Number(options['leg-retry-ms']) : 240000;
  const concurrency = options.concurrency !== undefined ? Number(options.concurrency) : undefined;
  if (!Number.isFinite(legRetryMs) || legRetryMs < 0) throw new SafeError('--leg-retry-ms must be 0 or more.', 'ARG_INVALID');
  if (concurrency !== undefined && (!Number.isInteger(concurrency) || concurrency < 1 || concurrency > 16)) {
    throw new SafeError('--concurrency must be an integer from 1 to 16.', 'ARG_INVALID');
  }
  const { client, org } = await pinnedGenesys(options);
  const result = await enrichRoundLatency({
    roundDir,
    client,
    botFlowId,
    recordingPollMaxMs,
    downloadRecordings,
    legRetryMs,
    ...(concurrency !== undefined ? { concurrency } : {}),
    config,
  });
  printJson({ ok: true, org, ...result, next: 'Run evidence-pack and round-judge (or round-close) to score with calibrated trunk audio.' });
}

function commandJudgePrompts(options) {
  const { renderJudgePrompts } = require('./lib/judge-prompts');
  const only = String(options.slots || '').split(',').map((item) => item.trim()).filter(Boolean);
  const result = renderJudgePrompts({
    voiceDir: resolveVoiceDir(options),
    roundId: requireRound(options),
    perJudge: options['per-judge'] ?? undefined,
    only,
    rejudge: Boolean(options.rejudge),
    legacySubagents: Boolean(options['legacy-subagents']),
  });
  printJson({ ok: true, ...result });
}

async function commandRoundClose(options) {
  const { cliStepRunner, roundClose } = require('./lib/pipeline');
  requireRound(options);
  const result = await roundClose({
    runStep: cliStepRunner(__filename, options),
    confirm: Boolean(options['confirm-apply']),
    legRetryMs: options['leg-retry-ms'] ?? null,
    rejudge: Boolean(options.rejudge),
    engine: options.engine ?? null,
    concurrency: options.concurrency !== undefined ? Number(options.concurrency) : null,
    legacySubagents: Boolean(options['legacy-subagents']),
    perJudge: options['per-judge'] ?? null,
    skipPersist: Boolean(options['skip-persist']),
    skipVerify: Boolean(options['skip-verify']),
  });
  printJson({ round: options.round, ...result });
  if (!result.ok) process.exitCode = 1;
}

async function commandRoundFinish(options) {
  const { cliStepRunner, roundFinish } = require('./lib/pipeline');
  requireRound(options);
  const result = await roundFinish({
    runStep: cliStepRunner(__filename, options),
    confirm: Boolean(options['confirm-apply']),
    verify: !options['skip-verify'],
  });
  printJson({ round: options.round, ...result });
  if (!result.ok) process.exitCode = 1;
}

function commandEvidencePack(options) {
  const { buildEvidencePacks } = require('./lib/evidence-pack');
  const result = buildEvidencePacks(resolveVoiceDir(options), requireRound(options));
  printJson({ ok: true, evidenceDir: result.evidenceDir, slots: result.slots, next: 'Run round-judge to evaluate each slot with the unified audio+telemetry judge, then score.' });
}

function commandJudgeLint(options) {
  const voiceDir = resolveVoiceDir(options);
  const roundId = requireRound(options);
  const roundDir = path.join(voiceDir, 'rounds', roundId);
  const { lintRoundJudges } = require('./lib/judge-lint');
  const plan = readJsonIfExists(path.join(roundDir, 'plan.json'));
  if (!plan?.slots?.length) throw new SafeError(`Round ${roundId} has no plan.json slots.`, 'NO_PLAN');
  const { effectivePolicy, loadSuite } = require('./lib/suite');
  const { slotMetricGates } = require('./lib/scoring');
  const config = loadConfig(voiceDir);
  const { suite, uats } = loadSuite(voiceDir);
  const gatesForSlot = (slot) => {
    const uat = uats.get(slot.uat_id);
    const call = readJsonIfExists(path.join(roundDir, 'calls', `${slot.slot_id}.json`));
    if (!uat || !call) return null;
    const policy = effectivePolicy(uat, suite, config);
    return { uat, gates: slotMetricGates({ uat, policy, call, roundDir, slotId: slot.slot_id }).gates };
  };
  const rows = lintRoundJudges(roundDir, plan.slots, { gatesForSlot });
  const failed = rows.filter((row) => !row.ok);
  printJson({ ok: failed.length === 0, round: roundId, slots: rows.length, failed: failed.length, results: rows });
  if (failed.length) process.exitCode = 1;
}

function commandScore(options) {
  const { scoreRound } = require('./lib/scoring');
  const scorecard = scoreRound(resolveVoiceDir(options), requireRound(options));
  printJson({
    ok: true,
    round: scorecard.round_id,
    suite_pass: scorecard.suite_pass,
    certifies: scorecard.certifies,
    totals: scorecard.totals,
    human_review: scorecard.human_review,
    uats: scorecard.uats.map((item) => ({ uat: item.uat_id, status: item.status, passes: `${item.passes}/${item.attempts}`, need: item.required, top_reason: item.top_reasons[0]?.reason || null })),
    attempts: scorecard.attempts.map((item) => ({
      slot: item.slot_id,
      genesys_conversation_id: item.genesys_conversation_label,
      tester_call_id: item.tester_call_id || null,
      status: item.status,
    })),
    improvement_themes: scorecard.improvement_themes.map((theme) => ({ theme: theme.label, count: theme.count, route: theme.suggested_skills })),
    cost: scorecard.cost,
  });
}

function commandHumanReview(options) {
  const { upsertReview, summarizeHumanAgreement } = require('./lib/human-review');
  const roundId = requireRound(options);
  const voiceDir = resolveVoiceDir(options);
  const roundDir = path.join(voiceDir, 'rounds', roundId);
  if (!options.slot || !options['genesys-conversation'] || !options.verdict) {
    throw new SafeError('human-review needs --slot, --genesys-conversation, --verdict, and --note.', 'ARG_MISSING');
  }
  const data = upsertReview(roundDir, {
    slot_id: options.slot,
    genesys_conversation_id: options['genesys-conversation'],
    human_verdict: options.verdict,
    human_note: options.note || '',
    pipeline_verdict: options['pipeline-verdict'] || null,
    pipeline_attempt: options['pipeline-attempt'] || null,
  });
  printJson({ ok: true, round: roundId, file: path.join(roundDir, 'human-review.json'), stats: summarizeHumanAgreement(data.reviews) });
}

function commandLoopNote(options) {
  const voiceDir = resolveVoiceDir(options);
  const roundId = requireRound(options);
  const logPath = path.join(voiceDir, 'loop-log.json');
  const log = readJsonIfExists(logPath) || { entries: [] };
  const entry = log.entries.find((item) => item.round_id === roundId) || { round_id: roundId, changes: [], skills: [] };
  if (!log.entries.includes(entry)) log.entries.push(entry);
  if (options['ava-version']) entry.ava_version = options['ava-version'];
  entry.changes.push(...(options.change || []));
  entry.skills = [...new Set([...(entry.skills || []), ...(options.skill || [])])];
  if (options.note) entry.note = options.note;
  entry.updated_at = new Date().toISOString();
  log.entries.sort((left, right) => left.round_id.localeCompare(right.round_id));
  writeJson(logPath, log);
  printJson({ ok: true, round: roundId, changes: entry.changes.length, skills: entry.skills });
}

async function commandCallDiagnose(options) {
  const { diagnoseCall, conversationIdsForRound } = require('./lib/call-diagnose');
  const voiceDir = resolveVoiceDir(options);
  const config = loadConfig(voiceDir);
  const { client, entry, org, mcpConfig } = await pinnedGenesys(options);
  const pin = { entry, orgId: org.id, mcpConfig };
  const sipFile = options['sip-file'] || null;
  let conversationIds = [];
  if (options.conversation) conversationIds = [String(options.conversation)];
  else if (options.round) conversationIds = conversationIdsForRound(voiceDir, options.round);
  else throw new SafeError('Pass --conversation <id> or --round <R>.', 'ARG_MISSING');
  if (!conversationIds.length) throw new SafeError('No conversation ids found for that round (run gc-evidence first).', 'NOT_FOUND');
  const results = [];
  for (const conversationId of conversationIds) {
    results.push(await diagnoseCall({ client, conversationId, sipFile, config, pin, deep: Boolean(options.deep) }));
  }
  printJson({ ok: true, org, count: results.length, results });
}

function reportVoiceDirs(options) {
  if (options['voice-dir']) return [path.resolve(options['voice-dir'])];
  const lifecycle = path.join(path.resolve(options.workspace || process.cwd()), '.ava-lifecycle');
  let slugs = String(options.slug || '').split(',').map((item) => item.trim()).filter(Boolean);
  if (options.all) slugs = fs.existsSync(lifecycle) ? fs.readdirSync(lifecycle).filter((name) => fs.existsSync(path.join(lifecycle, name, 'voice-uat', 'suite.json'))).sort() : [];
  if (!slugs.length) throw new SafeError('Pass --slug <ava-slug>[,<ava-slug>...] or --all (or --voice-dir <path>).', 'ARG_MISSING');
  return slugs.map((slug) => path.join(lifecycle, slug, 'voice-uat'));
}

function commandReport(options) {
  const { renderPortfolio, renderReport, staleScorecardRounds } = require('./lib/report');
  const { scoreRound } = require('./lib/scoring');
  const voiceDirs = reportVoiceDirs(options);
  if (options.out && voiceDirs.length > 1) throw new SafeError('--out works with one AVA; omit it to write each report next to its suite.', 'ARG_CONFLICT');
  const reports = voiceDirs.map((voiceDir) => {
    const rescored = options['skip-rescore'] ? [] : staleScorecardRounds(voiceDir).filter((roundId) => fs.existsSync(path.join(voiceDir, 'rounds', roundId, 'plan.json')));
    for (const roundId of rescored) scoreRound(voiceDir, roundId);
    const { html, certified, finalRound, model } = renderReport(voiceDir, { round: options.round });
    const file = path.resolve(options.out || path.join(voiceDir, 'report', 'voice-uat-report.html'));
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, html, 'utf8');
    return {
      voiceDir,
      summary: {
        slug: model.slug,
        file,
        final_round: finalRound,
        certified,
        uats_passing: `${model.uats.pass}/${model.uats.total}`,
        latest_versions: model.latest_versions,
        rounds: model.rounds.length,
        rescored,
        not_certified_because: model.not_certified_because,
        bytes: Buffer.byteLength(html),
      },
    };
  });
  let portfolio = null;
  if (reports.length > 1) {
    const lifecycle = path.dirname(path.dirname(reports[0].voiceDir));
    portfolio = path.join(lifecycle, 'voice-uat-portfolio.html');
    const targets = reports.map((item) => ({ voiceDir: item.voiceDir, href: path.relative(lifecycle, item.summary.file).split(path.sep).join('/') }));
    fs.writeFileSync(portfolio, renderPortfolio(targets).html, 'utf8');
  }
  const single = reports.length === 1 ? reports[0].summary : null;
  printJson({ ok: true, ...(single ? { file: single.file, final_round: single.final_round, certified: single.certified } : {}), reports: reports.map((item) => item.summary), portfolio });
}

/** Deletes a credentials file and its backups (<name>.*) without reading them. */
function removeCredentialFile(configPath) {
  const dir = path.dirname(configPath);
  const base = path.basename(configPath);
  const targets = fs.existsSync(dir) ? fs.readdirSync(dir).filter((name) => name === base || name.startsWith(`${base}.`)) : [];
  for (const name of targets) fs.rmSync(path.join(dir, name), { force: true });
  return { removed: targets, dir };
}

function removeOpenAiConfig(options) {
  return removeCredentialFile(resolveOpenAiConfigPath(options['openai-config']));
}

async function commandTeardown(options) {
  const teardown = require('./lib/teardown');
  const workspace = path.resolve(options.workspace || process.cwd());
  const slugs = String(options.slug || '').split(',').map((item) => item.trim()).filter(Boolean);
  const entries = teardown.collectTeardownEntries({ slugs, all: Boolean(options.all), workspace });
  const plan = teardown.teardownTargets(entries);
  const pinOptions = { ...options, slug: undefined, 'mcp-server': options['mcp-server'] || plan.mcpServer, 'mcp-config': options['mcp-config'] || plan.mcpConfig, 'expect-org': options['expect-org'] || plan.orgId };
  const { client, entry, org, mcpConfig } = await pinnedGenesys(pinOptions);
  const view = (row) => ({ what: teardown.LABELS[row.kind] || row.kind, name: row.name, id: row.id, via: row.via || null, ...(row.slugs ? { used_by: row.slugs } : {}), ...(row.reason ? { reason: row.reason } : {}) });

  if (options.verify) {
    const logged = entries.flatMap((item) => (readJsonIfExists(path.join(item.voiceDir, 'teardown-log.json'))?.runs || []).flatMap((run) => run.results || []));
    const unique = [...new Map(logged.map((item) => [`${item.kind}:${item.id}`, item])).values()];
    if (!unique.length) throw new SafeError('No teardown-log.json entries to verify. Run teardown --confirm-delete first.', 'NO_TEARDOWN_LOG');
    const result = await teardown.verifyTeardown(client, unique);
    printJson({ ok: result.all_gone, org, ...result, still_present: result.still_present.map(view) });
    if (!result.all_gone) process.exitCode = 1;
    return;
  }

  const resolved = await teardown.resolveTeardown(client, plan);
  const openAiNote = 'Revoke the OpenAI project API key in https://platform.openai.com/api-keys if no longer needed (pass --remove-openai-config to delete the local credential file).';
  const pick = (decision) => resolved.filter((row) => row.decision === decision).map(view);
  const blocked = resolved.filter((row) => row.decision === 'blocked');

  if (!options['confirm-delete']) {
    printJson({
      ok: blocked.length === 0,
      dryRun: true,
      org,
      slugs: entries.map((item) => item.slug),
      would_delete: pick('delete'),
      already_gone: pick('already_gone'),
      keep: [...pick('keep'), ...plan.keepAlways.map((item) => ({ what: item.kind, name: item.name, id: item.id, reason: item.reason }))],
      blocked: blocked.map(view),
      openai_config: options['remove-openai-config'] ? 'will be deleted (never read)' : 'kept',
      openai_dashboard: openAiNote,
      next: 'Show this plan to the user; after approval re-run with --confirm-delete, then teardown --verify.',
    });
    return;
  }
  if (blocked.length) throw new SafeError(`Teardown refused: ${blocked.map((row) => `${row.name} (${row.reason})`).join('; ')}.`, 'TEARDOWN_BLOCKED');

  const pin = { entry, orgId: org.id, mcpConfig };
  const results = await teardown.executeTeardown({ client, resolved, siblingDelete: (row) => teardown.runSiblingDelete(row, pin) });
  const openAiConfig = options['remove-openai-config'] ? removeOpenAiConfig(options) : 'kept';
  const at = new Date().toISOString();
  for (const item of entries) {
    writeJson(path.join(item.voiceDir, 'config.json'), teardown.decommissionConfig(item.config, results, at));
    teardown.writeTeardownLog(item.voiceDir, { at, org, results: results.filter((row) => (row.slugs || []).includes(item.slug)), openai_config: openAiConfig });
  }
  const failed = results.filter((row) => row.result === 'failed');
  printJson({
    ok: failed.length === 0,
    org,
    deleted: results.filter((row) => row.result === 'deleted').map(view),
    already_gone: results.filter((row) => row.result === 'already_gone').map(view),
    kept: results.filter((row) => row.result === 'kept').map(view),
    failed: failed.map((row) => ({ ...view(row), status: row.status || null, code: row.code || null })),
    openai_config: openAiConfig,
    openai_dashboard: openAiNote,
    next: 'Run teardown --verify to confirm all deleted telephony, routing, flow and schema objects are gone.',
  });
  if (failed.length) process.exitCode = 1;
}

const COMMANDS = {
  deps: commandDeps,
  teardown: commandTeardown,
  doctor: commandDoctor,
  vendors: commandVendors,
  'tester-set': commandTesterSet,
  voices: commandVoices,
  'smoke-check': commandSmokeCheck,
  'harness-entries': commandHarnessEntries,
  whoami: commandWhoami,
  'gc-check': commandGcCheck,
  'dialin-setup': commandDialInSetup,
  init: commandInit,
  'suite-validate': commandSuiteValidate,
  'gc-render': commandGcRender,
  'round-plan': commandRoundPlan,
  'run-round': commandRunRound,
  'round-status': commandRoundStatus,
  'round-stop': commandRoundStop,
  'gc-evidence': commandGcEvidence,
  'gc-latency-enrich': commandGcLatencyEnrich,
  'call-diagnose': commandCallDiagnose,
  'evidence-pack': commandEvidencePack,
  'round-judge': commandRoundJudge,
  'judge-prompts': commandJudgePrompts,
  'judge-lint': commandJudgeLint,
  'round-persist': commandRoundPersist,
  'round-close': commandRoundClose,
  'round-finish': commandRoundFinish,
  score: commandScore,
  'human-review': commandHumanReview,
  'loop-note': commandLoopNote,
  report: commandReport,
};

// Diagnostics always run, and stopping or probing must stay possible with an incomplete install.
const UNGATED_COMMANDS = new Set(['deps', 'doctor', 'vendors', 'tester-set', 'voices', 'round-stop', 'smoke-check']);
const COMMAND_SKILLS = Object.freeze({
  report: ['genesys-branding'],
  teardown: ['gc-telephony', 'gc-architect', 'gc-call-routing', 'gc-conversation-schemas'],
  'dialin-setup': ['gc-telephony', 'gc-architect', 'gc-call-routing', 'gc-conversation-schemas'],
});

function skillsNeededBy(command) {
  const { requiredSkillNames } = require('./lib/dependencies');
  if (UNGATED_COMMANDS.has(command)) return [];
  return COMMAND_SKILLS[command] || requiredSkillNames();
}

async function main() {
  installProcessGuards();
  const { command, options, passthrough } = parseArgs(process.argv.slice(2));
  if (command === 'help' || command === '--help' || options.help) {
    printLine(HELP);
    return;
  }
  const handler = COMMANDS[command];
  if (!handler) throw new SafeError(`Unknown command ${command}. Run "help".`, 'UNKNOWN_COMMAND');
  const needed = skillsNeededBy(command);
  if (needed.length) require('./lib/dependencies').requireSkills(needed, { command, workspace: path.resolve(options.workspace || process.cwd()) });
  await handler(options, passthrough);
}

main().catch((error) => {
  printJson({ ok: false, error: describeError(error) });
  process.exitCode = 1;
});
