'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { SafeError } = require('./scrub');
const { collectLanguageIssues } = require('./languages');
const { VENDORS, testerOf, testerVoice } = require('./vendors');
const {
  BASE_THRESHOLDS,
  CATEGORIES,
  CRITICAL_MIN_ATTEMPTS,
  DEFAULT_METRIC_LIMITS,
  DEPTHS,
  DIMENSION_KEYS,
  EMOTIONAL_LOADS,
  GATE_METRIC_KEYS,
  PRICE_PER_MINUTE_USD,
  VOICE_PROFILES,
  VOICE_EVENT_TYPES,
  requiredPasses,
} = require('./policy');
const { applyFlowGreetingMetricLimits, resolveOutboundGreeting } = require('./flow-greeting');

const UAT_ID_PATTERN = /^UAT-\d{2,3}$/;
const ROUND_ID_PATTERN = /^(R\d{2,3}|NC\d{2})$/;
const REPORT_ROUND_ID_PATTERN = /^R\d{2,3}$/;
const E164_PATTERN = /^\+[1-9]\d{6,14}$/;
const CONFIGURABLE_LATENCY_LIMIT_KEYS = new Set(['latency_p90_warn_ms', 'latency_p90_fail_ms', 'dead_air_fail_ms']);
const ASSERTION_EVIDENCE_TYPES = new Set(['transcript', 'audio', 'genesys', 'metrics', 'tools']);

function readJson(filePath, label = path.basename(filePath)) {
  let text;
  try {
    text = fs.readFileSync(filePath, 'utf8');
  } catch {
    throw new SafeError(`${label} not found at ${filePath}.`, 'FILE_MISSING');
  }
  try {
    return JSON.parse(text.replace(/^\uFEFF/, ''));
  } catch (error) {
    throw new SafeError(`${label} at ${filePath} is not valid JSON (${error.name}).`, 'FILE_INVALID');
  }
}

function readJsonIfExists(filePath) {
  return fs.existsSync(filePath) ? readJson(filePath) : null;
}

const RENAME_RETRY_CODES = new Set(['EPERM', 'EACCES', 'EBUSY']);

function pauseSync(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

function writeJson(filePath, value) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const text = `${JSON.stringify(value, null, 2)}\n`;
  const tempPath = `${filePath}.tmp-${process.pid}`;
  fs.writeFileSync(tempPath, text, 'utf8');
  // Windows: a virus scanner or indexer can hold the target for a moment.
  for (let attempt = 0; ; attempt += 1) {
    try {
      fs.renameSync(tempPath, filePath);
      return;
    } catch (error) {
      if (!RENAME_RETRY_CODES.has(error?.code)) throw error;
      if (attempt >= 5) {
        fs.writeFileSync(filePath, text, 'utf8');
        fs.rmSync(tempPath, { force: true });
        return;
      }
      pauseSync(25 * (attempt + 1));
    }
  }
}

function resolveVoiceDir(options) {
  if (options['voice-dir']) return path.resolve(options['voice-dir']);
  if (!options.slug) throw new SafeError('Pass --slug <ava-slug> (or --voice-dir <path>).', 'ARG_MISSING');
  const workspace = path.resolve(options.workspace || process.cwd());
  return path.join(workspace, '.ava-lifecycle', options.slug, 'voice-uat');
}

function loadConfig(voiceDir) {
  return readJson(path.join(voiceDir, 'config.json'), 'voice-uat/config.json');
}

function loadSuite(voiceDir) {
  const suite = readJson(path.join(voiceDir, 'suite.json'), 'voice-uat/suite.json');
  const uats = new Map();
  for (const uatId of Array.isArray(suite.uats) ? suite.uats : []) {
    uats.set(uatId, readJson(path.join(voiceDir, 'uats', `${uatId}.json`), `uats/${uatId}.json`));
  }
  return { suite, uats };
}

function depthOf(suite) {
  return DEPTHS[suite?.depth] ? suite.depth : 'standard';
}

/**
 * Words the bot flow (not the AVA) speaks mid-call, such as the no-input apology it plays before
 * replaying the last AVA prompt after caller silence. Taken from config so the tester can be told
 * and reliability hints can spot the judge blaming the AVA for them. Phrases under three words
 * are dropped because the AVA may say them too.
 */
function flowOwnedPhrases(config = {}) {
  const genesys = config?.genesys || {};
  const phrases = [genesys.bot_settings?.no_input_apology, ...(Array.isArray(genesys.flow_owned_phrases) ? genesys.flow_owned_phrases : [])];
  return [...new Set(phrases
    .filter((phrase) => typeof phrase === 'string' && phrase.trim().split(/\s+/).length >= 3)
    .map((phrase) => phrase.trim()))];
}

/**
 * Lines the AVA platform itself says when the AVA ends or hands over the conversation (for
 * example Genesys's localized end_conversation goodbye). Genesys reports them as bot prompts, so
 * without this list judges read them as the AVA's own words.
 */
function platformEndPhrases(config = {}) {
  const phrases = Array.isArray(config?.genesys?.platform_end_phrases) ? config.genesys.platform_end_phrases : [];
  return [...new Set(phrases.filter((phrase) => typeof phrase === 'string' && phrase.trim()).map((phrase) => phrase.trim()))];
}

/** Extract expected tool trajectory spec from UAT top-level fields, falling back to ava-test x_eval extension. */
function expectedToolsOf(uat = {}) {
  const raw = uat.expected_tools
    ?? uat.tool_assertions
    ?? uat.x_eval?.expected_tools
    ?? uat.x_eval?.tool_assertions
    ?? uat.x_eval?.reference_trajectory
    ?? null;
  if (!raw) return [];
  if (!Array.isArray(raw)) return raw;
  const seen = new Set();
  const out = [];
  for (const item of raw) {
    if (typeof item === 'string' && item.trim()) {
      const name = item.trim();
      const key = `str:${name.toLowerCase()}`;
      if (!seen.has(key)) {
        seen.add(key);
        out.push({ name });
      }
    } else if (item && typeof item === 'object' && (item.name || item.tool)) {
      out.push({ ...item, name: String(item.name || item.tool).trim() });
    }
  }
  return out;
}

function effectivePolicy(uat, suite = {}, config = {}) {
  const depth = DEPTHS[depthOf(suite)];
  const load = EMOTIONAL_LOADS[uat.emotional_load] || EMOTIONAL_LOADS.neutral;
  const voiceProfileKey = suite?.ava?.voice_profile || config?.ava?.voice_profile || 'standard';
  const profile = VOICE_PROFILES[voiceProfileKey] || VOICE_PROFILES.standard;
  const thresholds = { ...BASE_THRESHOLDS, ...profile, ...load.thresholds, ...(suite.thresholds || {}), ...(uat.thresholds || {}) };
  const critical = uat.critical === true;
  let attempts = Number(uat.attempts || suite.defaults?.attempts || depth.attempts);
  let successThreshold = Number(uat.success_threshold ?? suite.defaults?.success_threshold ?? depth.successThreshold);
  if (critical) {
    attempts = Math.max(attempts, CRITICAL_MIN_ATTEMPTS);
    successThreshold = 1;
  }
  const configScoringLimits = config?.scoring && typeof config.scoring === 'object'
    ? Object.fromEntries(Object.entries(config.scoring).filter(([key]) => CONFIGURABLE_LATENCY_LIMIT_KEYS.has(key) || key in DEFAULT_METRIC_LIMITS))
    : {};
  const metricLimits = { ...DEFAULT_METRIC_LIMITS, ...configScoringLimits, ...(suite.metric_limits || {}), ...(uat.metric_limits || {}) };
  const metricContext = applyFlowGreetingMetricLimits(config, suite, uat, metricLimits);
  const thresholdContext = {};
  if (profile.naturalness === 4) {
    thresholdContext.naturalness = { reason: `premium voice profile (\`ava.voice_profile: ${voiceProfileKey}\` in config or suite)` };
  }
  return {
    attempts,
    successThreshold,
    requiredPasses: requiredPasses(attempts, successThreshold),
    critical,
    thresholds,
    everyAttempt: [...new Set([...(load.everyAttempt || []), ...(Array.isArray(uat.every_attempt) ? uat.every_attempt : [])])],
    metricLimits,
    metricContext,
    thresholdContext,
    voiceProfile: voiceProfileKey,
    outboundGreetingConfigured: Boolean(resolveOutboundGreeting(config)),
    noInputTimeoutMs: Number(config?.genesys?.bot_settings?.no_inputs_timeout_seconds) > 0
      ? Number(config.genesys.bot_settings.no_inputs_timeout_seconds) * 1000
      : null,
    flowOwnedPhrases: flowOwnedPhrases(config),
    platformEndPhrases: platformEndPhrases(config),
    // Testing harness (README, edit 14): the AVA's own exit and transfer messages are its words to the judge.
    judgePlatformPhrases: config?.genesys?.end_phrases_are_ava === true ? [] : platformEndPhrases(config),
    maxCallSeconds: Number(uat.max_call_seconds || suite.defaults?.max_call_seconds || 300),
  };
}

function validateToolSpecs(spec, fieldName, push) {
  let list = spec;
  if (spec && typeof spec === 'object' && !Array.isArray(spec)) {
    const arrayKey = ['sequence', 'exact', 'contains', 'tools', 'expected', 'reference_trajectory'].find((k) => Array.isArray(spec[k]));
    if (!arrayKey && !Array.isArray(spec.forbidden) && !Array.isArray(spec.blocked)) {
      push(`${fieldName} object must define one of sequence, exact, contains, tools, expected, reference_trajectory, forbidden, or blocked`);
      return;
    }
    list = arrayKey ? spec[arrayKey] : [];
  } else if (!Array.isArray(spec)) {
    push(`${fieldName} must be an array or trajectory object`);
    return;
  }
  list.forEach((item, index) => {
    if (typeof item === 'string') {
      if (!item.trim()) push(`${fieldName}[${index}] must be a non-empty tool name`);
      return;
    }
    if (!item || typeof item !== 'object' || Array.isArray(item)) {
      push(`${fieldName}[${index}] must be a tool name string or an object with name/tool`);
      return;
    }
    const toolName = item.name || item.tool;
    if (!toolName || typeof toolName !== 'string' || !toolName.trim()) {
      push(`${fieldName}[${index}] requires a non-empty name (or tool) string`);
    }
    if (item.args_match !== undefined && (!item.args_match || typeof item.args_match !== 'object' || Array.isArray(item.args_match))) {
      push(`${fieldName}[${index}].args_match must be an object`);
    }
    if (item.args_subset !== undefined && (!item.args_subset || typeof item.args_subset !== 'object' || Array.isArray(item.args_subset))) {
      push(`${fieldName}[${index}].args_subset must be an object`);
    }
    if (item.required !== undefined && typeof item.required !== 'boolean') {
      push(`${fieldName}[${index}].required must be true or false`);
    }
    if (item.forbidden !== undefined && typeof item.forbidden !== 'boolean') {
      push(`${fieldName}[${index}].forbidden must be true or false`);
    }
  });
}

function validateUat(uat, fileId) {
  const errors = [];
  const warnings = [];
  const push = (list, message) => list.push(`${uat?.id || fileId}: ${message}`);
  if (!uat || typeof uat !== 'object') return { errors: [`${fileId}: not a JSON object`], warnings };
  if (!UAT_ID_PATTERN.test(uat.id || '')) push(errors, 'id must look like UAT-01');
  if (fileId && uat.id !== fileId) push(errors, `id does not match file name ${fileId}.json`);
  for (const field of ['title', 'goal', 'scenario']) if (!uat[field] || typeof uat[field] !== 'string') push(errors, `${field} is required`);
  if (!CATEGORIES.includes(uat.category)) push(errors, `category must be one of ${CATEGORIES.join(', ')}`);
  if (uat.emotional_load && !EMOTIONAL_LOADS[uat.emotional_load]) push(errors, `emotional_load must be one of ${Object.keys(EMOTIONAL_LOADS).join(', ')}`);
  if (!uat.why_voice) push(warnings, 'why_voice is empty: say what this UAT checks that a text test cannot');
  const persona = uat.persona || {};
  if (!persona.name || !persona.opening_line) push(errors, 'persona.name and persona.opening_line are required');
  if (persona.speech_rate !== undefined && !(persona.speech_rate >= 0.7 && persona.speech_rate <= 1.5)) push(errors, 'persona.speech_rate must be between 0.7 and 1.5');
  if (persona.facts && (typeof persona.facts !== 'object' || Array.isArray(persona.facts))) push(errors, 'persona.facts must be an object of name: value');
  for (const [factName, factValue] of Object.entries(persona.facts || {})) {
    if (/\b\d{13,19}\b/.test(String(factValue).replace(/[\s-]/g, ''))) push(errors, `persona.facts.${factName} looks like a full card or account number: use short fictional test data`);
  }
  const events = Array.isArray(uat.voice_events) ? uat.voice_events : [];
  events.forEach((event, index) => {
    const spec = VOICE_EVENT_TYPES[event?.type];
    if (!spec) return push(errors, `voice_events[${index}].type ${event?.type} is unknown`);
    for (const field of spec.required) if (event[field] === undefined || event[field] === '') push(errors, `voice_events[${index}] (${event.type}) needs ${field}`);
    if (event.type === 'silence' && !(event.seconds >= 3 && event.seconds <= 30)) push(errors, `voice_events[${index}] silence seconds must be 3-30`);
    if (event.type === 'silence' && event.expect_reprompt !== undefined && typeof event.expect_reprompt !== 'boolean') push(errors, `voice_events[${index}] expect_reprompt must be true or false`);
    if (event.type === 'silence' && event.unannounced !== undefined && typeof event.unannounced !== 'boolean') push(errors, `voice_events[${index}] unannounced must be true or false`);
    if (event.type === 'silence' && event.on_agent_turn !== undefined && !(Number.isInteger(event.on_agent_turn) && event.on_agent_turn >= 1)) {
      push(errors, `voice_events[${index}] silence on_agent_turn must be an integer >= 1`);
    }
    if (event.type === 'dtmf' && !/^[0-9*#A-D]{1,32}$/i.test(String(event.digits || ''))) push(errors, `voice_events[${index}] dtmf digits must be 0-9, *, # or A-D`);
    if (event.type === 'dtmf' && event.on_agent_turn !== undefined && !(Number.isInteger(event.on_agent_turn) && event.on_agent_turn >= 1)) {
      push(errors, `voice_events[${index}] dtmf on_agent_turn must be an integer >= 1`);
    }
    if (event.type === 'barge_in' && !(Number.isInteger(event.on_agent_turn) && event.on_agent_turn >= 2)) {
      push(errors, `voice_events[${index}] barge_in on_agent_turn must be >= 2 (never during flow-only greeting; wait until after the agent's initial greeting)`);
    }
    if (event.type === 'barge_in' && event.mode !== undefined && !['fixture', 'native'].includes(event.mode)) {
      push(errors, `voice_events[${index}] barge_in mode must be "fixture" or "native"`);
    }
  });
  if (!events.length && uat.category !== 'functional') push(warnings, 'no voice_events: consider a barge-in, silence, dtmf, self-correction or emotion shift');

  // Optional tool trajectory & ava-test x_eval interoperability blocks
  if (uat.expected_tools !== undefined) validateToolSpecs(uat.expected_tools, 'expected_tools', (msg) => push(errors, msg));
  if (uat.tool_assertions !== undefined) validateToolSpecs(uat.tool_assertions, 'tool_assertions', (msg) => push(errors, msg));
  if (uat.x_eval !== undefined) {
    if (!uat.x_eval || typeof uat.x_eval !== 'object' || Array.isArray(uat.x_eval)) {
      push(errors, 'x_eval must be a JSON object');
    } else {
      if (uat.x_eval.expected_tools !== undefined) validateToolSpecs(uat.x_eval.expected_tools, 'x_eval.expected_tools', (msg) => push(errors, msg));
      if (uat.x_eval.tool_assertions !== undefined) validateToolSpecs(uat.x_eval.tool_assertions, 'x_eval.tool_assertions', (msg) => push(errors, msg));
    }
  }
  if (uat.voice !== undefined && (!uat.voice || typeof uat.voice !== 'object' || Array.isArray(uat.voice))) {
    push(errors, 'voice extension block must be a JSON object');
  }

  const assertions = Array.isArray(uat.assertions) ? uat.assertions : [];
  if (!assertions.length) push(errors, 'at least one assertion is required');
  const assertionIds = new Set();
  assertions.forEach((assertion, index) => {
    if (!assertion?.id || assertionIds.has(assertion.id)) push(errors, `assertions[${index}] needs a unique id`);
    assertionIds.add(assertion?.id);
    if (!['must', 'should'].includes(assertion?.kind)) push(errors, `assertions[${index}].kind must be must or should`);
    if (!assertion?.text) push(errors, `assertions[${index}].text is required`);
    if (assertion?.evidence && !ASSERTION_EVIDENCE_TYPES.has(assertion.evidence)) {
      push(errors, `assertions[${index}].evidence must be one of ${[...ASSERTION_EVIDENCE_TYPES].join(', ')}`);
    }
    if (assertion?.metric_gate !== undefined && !GATE_METRIC_KEYS.includes(assertion.metric_gate)) {
      push(errors, `assertions[${index}] (${assertion.id}) metric_gate must be one of ${GATE_METRIC_KEYS.join(', ')}`);
    }
    if (assertion?.kind === 'must') {
      if (!Array.isArray(assertion.rule_refs) || !assertion.rule_refs.length) {
        push(errors, `assertions[${index}] (${assertion.id}) must have rule_refs[] linking to voice-uat/ava-spec.md`);
      }
      if (assertion.trigger !== undefined && (typeof assertion.trigger !== 'string' || !assertion.trigger.trim())) {
        push(errors, `assertions[${index}] (${assertion.id}) trigger must be a non-empty string when present`);
      }
    }
  });
  if (!assertions.some((assertion) => assertion?.kind === 'must')) push(warnings, 'no must assertion: the UAT can only fail on voice scores and metrics');
  const repromptSilence = events.some((event) => event.type === 'silence' && (typeof event.expect_reprompt === 'boolean' ? event.expect_reprompt : Number(event.seconds) >= 8));
  if (repromptSilence && !assertions.some((assertion) => assertion?.metric_gate === 'reprompt_latency_ms')) {
    push(warnings, 'silence expects a re-prompt but no assertion has metric_gate "reprompt_latency_ms" (bind it so judge-lint can catch verdicts that contradict the gate)');
  }
  const repromptGateMs = Number(uat.metric_limits?.reprompt_latency_ms ?? DEFAULT_METRIC_LIMITS.reprompt_latency_ms);
  events.forEach((event, index) => {
    if (event.type !== 'silence' || event.expect_reprompt === false || !(Number(event.seconds) >= 8)) return;
    if (Number(event.seconds) * 1000 >= repromptGateMs) return;
    push(warnings, `voice_events[${index}] silence of ${event.seconds} s is shorter than the ${repromptGateMs / 1000} s re-prompt gate, so the gate reports "not exercised": use at least ${Math.ceil(repromptGateMs / 1000) + 3} s (longer than the bot flow's no-input timeout plus the AVA's reply), or set expect_reprompt false`);
  });
  for (const [key, value] of Object.entries(uat.thresholds || {})) {
    if (!DIMENSION_KEYS.includes(key)) push(errors, `thresholds.${key} is not a voice dimension`);
    else if (!(Number.isInteger(value) && value >= 1 && value <= 5)) push(errors, `thresholds.${key} must be an integer 1-5`);
  }
  for (const key of Object.keys(uat.metric_limits || {})) {
    if (!(key in DEFAULT_METRIC_LIMITS) && !CONFIGURABLE_LATENCY_LIMIT_KEYS.has(key)) push(errors, `metric_limits.${key} is unknown`);
  }
  if (uat.attempts !== undefined && !(Number.isInteger(uat.attempts) && uat.attempts >= 1 && uat.attempts <= 7)) push(errors, 'attempts must be an integer 1-7');
  if (uat.success_threshold !== undefined && !(uat.success_threshold > 0 && uat.success_threshold <= 1)) push(errors, 'success_threshold must be in (0, 1]');
  if (uat.critical && uat.success_threshold !== undefined && uat.success_threshold < 1) push(warnings, 'critical UATs always use success_threshold 1.0; the value given is ignored');
  if (!['contained', 'escalated', 'either'].includes(uat.expected_outcome?.end_state || 'either')) push(errors, 'expected_outcome.end_state must be contained, escalated or either');
  const lang = uat.language;
  if (lang !== undefined && lang !== null && String(lang).trim() === '') push(errors, 'language must be a non-empty BCP-47 tag or name, or omit it to use the suite default');
  return { errors, warnings };
}

function validateSuiteFiles(voiceDir) {
  const errors = [];
  const warnings = [];
  if (!fs.existsSync(path.join(voiceDir, 'ava-spec.md'))) {
    warnings.push('suite: voice-uat/ava-spec.md is missing (derive UATs from published AVA definition first)');
  }
  const suite = readJson(path.join(voiceDir, 'suite.json'), 'voice-uat/suite.json');
  if (!Array.isArray(suite.uats) || !suite.uats.length) errors.push('suite.json: uats must list at least one UAT id');
  if (suite.depth && !DEPTHS[suite.depth]) errors.push(`suite.json: depth must be one of ${Object.keys(DEPTHS).join(', ')}`);
  const coverage = Object.fromEntries(CATEGORIES.map((category) => [category, 0]));
  const eventUse = {};
  let critical = 0;
  let totalAttempts = 0;
  const ids = new Set();
  const uatList = [];
  for (const uatId of suite.uats || []) {
    if (ids.has(uatId)) errors.push(`suite.json: ${uatId} is listed twice`);
    ids.add(uatId);
    let uat;
    try {
      uat = readJson(path.join(voiceDir, 'uats', `${uatId}.json`), `uats/${uatId}.json`);
    } catch (error) {
      errors.push(error.message);
      continue;
    }
    uatList.push(uat);
    const result = validateUat(uat, uatId);
    errors.push(...result.errors);
    warnings.push(...result.warnings);
    if (coverage[uat.category] !== undefined) coverage[uat.category] += 1;
    for (const event of uat.voice_events || []) eventUse[event.type] = (eventUse[event.type] || 0) + 1;
    const policy = effectivePolicy(uat, suite);
    if (policy.critical) critical += 1;
    totalAttempts += policy.attempts;
  }
  for (const category of ['functional', 'empathy', 'voice_cx', 'robustness']) {
    if (!coverage[category]) warnings.push(`suite: no ${category} UAT`);
  }
  if (!eventUse.barge_in) warnings.push('suite: no UAT tests barge-in');
  if (!eventUse.silence) warnings.push('suite: no UAT tests caller silence and re-prompting');
  let tester = null;
  try {
    tester = testerOf(readJsonIfExists(path.join(voiceDir, 'config.json')) || {});
  } catch (error) {
    errors.push(`config.json: ${error.message}`);
  }
  if (tester) {
    const vendorShort = VENDORS[tester.vendor]?.short_label || tester.vendor_label;
    for (const issue of collectLanguageIssues({ suite, uats: uatList, vendor: tester.vendor })) {
      const line = `${issue.where}: ${issue.message || issue.input}`;
      if (issue.level === 'error') errors.push(`${vendorShort} language: ${line}`);
      else warnings.push(`${vendorShort} language: ${line}`);
    }
    errors.push(...testerCapabilityErrors(uatList, tester));
    const mappedVoices = uatList
      .map((uat) => ({ id: uat.id, voice: testerVoice(tester.vendor, uat.persona?.voice, tester.default_voice) }))
      .filter((entry) => entry.voice.mapped_from)
      .map((entry) => `${entry.id} ${entry.voice.mapped_from} -> ${entry.voice.label}`);
    if (mappedVoices.length) warnings.push(`persona voices mapped to closest ${tester.vendor_label} voice (${mappedVoices.join(', ')}). Informational: the calls run as planned.`);
  }
  return {
    ok: errors.length === 0,
    errors,
    warnings,
    summary: { uats: ids.size, depth: depthOf(suite), critical, totalAttempts, coverage, voiceEvents: eventUse, tester: tester ? { vendor: tester.vendor, model: tester.model } : null },
  };
}

/** Voice events the selected tester cannot perform (DTMF is enabled by default for gpt-live-1.1). */
function testerCapabilityErrors(uats, tester) {
  if (tester.sends_dtmf) return [];
  return uats
    .filter((uat) => (uat.voice_events || []).some((event) => event?.type === 'dtmf'))
    .map((uat) => `${uat.id}: has a dtmf voice event, but DTMF is disabled for ${tester.vendor_label} ${tester.model}; use gpt-live-1.1 with config.openai.dial_in.enable_dtmf: true or remove the event`);
}

function incrementE164(base, offset) {
  const digits = base.slice(1);
  const next = (BigInt(digits) + BigInt(offset)).toString();
  if (next.length !== digits.length) throw new SafeError('The number block overflows its digit length; pick a different first number.', 'NUMBER_BLOCK');
  return `+${next}`;
}

/** The test caller-id number block of the OpenAI dial-in suite (config.openai.numbers, else config.numbers). */
function numberSettings(config) {
  const vendor = String(config?.tester?.vendor || 'openai').toLowerCase();
  const own = config?.[vendor]?.numbers;
  if (own && typeof own === 'object') return { first: own.first, count: own.count, key: `config.${vendor}.numbers` };
  if (config?.numbers && typeof config.numbers === 'object') return { first: config.numbers.first, count: config.numbers.count, key: 'config.numbers' };
  return { first: undefined, count: undefined, key: `config.${vendor}.numbers` };
}

function numberBlock(config) {
  const settings = numberSettings(config);
  const count = Number(settings.count || 0);
  if (!E164_PATTERN.test(settings.first || '')) throw new SafeError(`${settings.key}.first must be an E.164 number such as +442079460110.`, 'NUMBER_BLOCK');
  if (!(count >= 1 && count <= 1000)) throw new SafeError(`${settings.key}.count must be 1-1000.`, 'NUMBER_BLOCK');
  return Array.from({ length: count }, (_, index) => incrementE164(settings.first, index));
}

/** Helper kept for compatibility with SIP header prefix checks. */
function relayNumberShape(firstE164) {
  const first = String(firstE164 || '').trim();
  if (!E164_PATTERN.test(first)) throw new SafeError('relayNumberShape needs a valid E.164 first number.', 'NUMBER_BLOCK');
  const digits = first.slice(1);
  return { test_number_prefix: `+${digits.slice(0, digits.length - 3)}`, number_length: first.length };
}

function listRoundIds(voiceDir) {
  const roundsDir = path.join(voiceDir, 'rounds');
  if (!fs.existsSync(roundsDir)) return [];
  return fs.readdirSync(roundsDir).filter((name) => REPORT_ROUND_ID_PATTERN.test(name)).sort();
}

function nextRoundId(voiceDir) {
  const ids = listRoundIds(voiceDir);
  const last = ids.length ? Number(ids[ids.length - 1].slice(1)) : 0;
  return `R${String(last + 1).padStart(2, '0')}`;
}

function parseOnlyList(only) {
  if (!only) return null;
  return String(only).split(',').map((item) => item.trim()).filter(Boolean);
}

module.exports = {
  E164_PATTERN,
  ROUND_ID_PATTERN,
  UAT_ID_PATTERN,
  depthOf,
  effectivePolicy,
  expectedToolsOf,
  listRoundIds,
  loadConfig,
  loadSuite,
  nextRoundId,
  numberBlock,
  numberSettings,
  relayNumberShape,
  testerCapabilityErrors,
  parseOnlyList,
  readJson,
  readJsonIfExists,
  resolveVoiceDir,
  validateSuiteFiles,
  validateUat,
  writeJson,
  flowOwnedPhrases,
  platformEndPhrases,
  PRICE_PER_MINUTE_USD,
};
