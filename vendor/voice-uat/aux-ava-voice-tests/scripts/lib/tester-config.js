'use strict';

// Config defaults and updates for the OpenAI GPT-Live dial-in tester + unified post-call audio judge.

const {
  DIAL_IN_ESCALATION_JUDGE_MODEL,
  DIAL_IN_JUDGE_ENGINE,
  DIAL_IN_PRIMARY_JUDGE_MODEL,
  DIAL_IN_REST_JUDGE_MODEL,
  getVendor,
  isDialInModel,
} = require('./vendors');

// Dial-in mode (GPT-Live): OpenAI calls config.openai.dial_in.number at the trunk's inbound host;
// config.openai.numbers becomes the block of caller ids that tells the calls apart.
function dialInDefaults() {
  return {
    number: '+442079460120',
    inbound_host: null,
    port: 5061,
    store: true,
    enable_dtmf: true,
    idle_timeout_s: 30,
    wake_policy: null,
    barge_in_mode: 'fixture',
    listener_model: DIAL_IN_PRIMARY_JUDGE_MODEL,
  };
}

function judgeDefaults() {
  return {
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
  };
}

const DIAL_IN_TRUNK_NAME = 'Voice UAT - OpenAI dial-in';
// Dial-in calls run in parallel, one caller id per lane from the block of 10.
const DIAL_IN_LANES = 4;

const VENDOR_GENESYS_DEFAULTS = Object.freeze({
  openai: Object.freeze({
    trunk_name: DIAL_IN_TRUNK_NAME,
    classification: 'Voice UAT OpenAI',
  }),
});

function avaShortName(config) {
  return String(config.ava?.name || '').replace(/\s+AVA$/i, '').slice(0, 40) || '<AVA short name>';
}

function ensureDialInBlock(config, choice, changes) {
  if (getVendor(choice?.vendor || 'openai').id !== 'openai' || !isDialInModel(choice?.model || 'gpt-live-1.1')) return;
  config.openai = config.openai || vendorBlockDefaults('openai');
  if (!config.openai.dial_in) {
    config.openai.dial_in = dialInDefaults();
    changes?.push(`config.openai.dial_in added (dial-in number ${config.openai.dial_in.number}; dialin-setup derives inbound_host from the trunk)`);
  } else {
    config.openai.dial_in = { ...dialInDefaults(), ...config.openai.dial_in };
  }
  if (!config.judge || typeof config.judge !== 'object') {
    config.judge = judgeDefaults();
    changes?.push(`config.judge added (${config.judge.engine}: ${config.judge.primary_model} -> ${config.judge.escalation_model})`);
  } else {
    config.judge = { ...judgeDefaults(), ...config.judge };
  }
  config.genesys = config.genesys || {};
  if (!config.genesys.inbound_flow) {
    const name = `Voice UAT - ${avaShortName(config)} Inbound (dial-in)`;
    config.genesys.inbound_flow = { id: null, name };
    changes?.push(`config.genesys.inbound_flow added ("${name}", rendered by gc-render --what inbound-flow)`);
  }
  if (!config.genesys.call_route) {
    config.genesys.call_route = { id: null, name: `Voice UAT - ${avaShortName(config)} dial-in`, did_pool_id: null };
    changes?.push(`config.genesys.call_route added ("${config.genesys.call_route.name}": the dial-in number to the inbound flow; dialin-setup creates it)`);
  }
}

// Fictional Ofcom drama numbers (020 7946 0000-0999) used as caller IDs to distinguish parallel dial-in calls.
function vendorBlockDefaults(_vendorId = 'openai') {
  return {
    sip_region: 'global',
    numbers: { first: '+442079460110', count: 10 },
    dial_in: dialInDefaults(),
    tester: {
      default_voice: 'marin',
    },
  };
}

/** Sets the OpenAI GPT-Live dial-in tester + unified judge defaults on a freshly created config (init). */
function initTesterConfig(config, choice = {}) {
  const vendor = getVendor(choice.vendor || 'openai').id;
  const model = choice.model || 'gpt-live-1.1';
  config.tester = { vendor, model, mode: 'dial_in' };
  delete config.xai;
  config.openai = { ...vendorBlockDefaults(vendor), ...(config.openai || {}) };
  config.judge = { ...judgeDefaults(), ...(config.judge || {}) };
  ensureDialInBlock(config, { vendor, model });
  const names = VENDOR_GENESYS_DEFAULTS.openai;
  config.genesys = config.genesys || {};
  config.genesys.trunk = { ...(config.genesys.trunk || {}), name: DIAL_IN_TRUNK_NAME, trunk_base_id: null, verified: false };
  config.genesys.number_plan = { ...(config.genesys.number_plan || {}), classification: names.classification };
  config.genesys.evaluation_store = { ...(config.genesys.evaluation_store || {}), mode: 'api' };
  config.runner = { ...(config.runner || {}), lanes: Number(config.runner?.lanes || DIAL_IN_LANES) };
  return config;
}

/** Updates an existing suite's tester model/config; returns what changed (names only). */
function applyTesterChoice(config, choice = {}) {
  const vendor = getVendor(choice.vendor || 'openai').id;
  const model = choice.model || 'gpt-live-1.1';
  const previous = String(config.tester?.vendor || 'openai').toLowerCase();
  const changes = [];
  config.tester = { vendor, model, mode: 'dial_in' };
  changes.push(`config.tester set to ${vendor} ${model} (mode: dial_in)`);
  if (!config.openai || typeof config.openai !== 'object') {
    config.openai = vendorBlockDefaults(vendor);
    changes.push(`config.openai added with defaults (caller id block ${config.openai.numbers.first}, count ${config.openai.numbers.count})`);
  } else if (!config.openai.numbers) {
    config.openai.numbers = vendorBlockDefaults(vendor).numbers;
    changes.push(`config.openai.numbers added (${config.openai.numbers.first}, count ${config.openai.numbers.count})`);
  }
  ensureDialInBlock(config, { vendor, model }, changes);
  if (Number(config.runner?.lanes || 1) < DIAL_IN_LANES) {
    config.runner = { ...(config.runner || {}), lanes: DIAL_IN_LANES };
    changes.push(`config.runner.lanes set to ${DIAL_IN_LANES} (dial-in calls run in parallel, one caller id per lane)`);
  }
  const vendorChanged = previous !== vendor;
  if (vendorChanged) {
    config.genesys = config.genesys || {};
    const parked = { ...(config.genesys.vendor_assets || {}) };
    parked[previous] = { trunk: config.genesys.trunk || null, number_plan: config.genesys.number_plan || null };
    const restored = parked[vendor];
    delete parked[vendor];
    const names = VENDOR_GENESYS_DEFAULTS.openai;
    config.genesys.trunk = { ...(restored?.trunk || { name: DIAL_IN_TRUNK_NAME, trunk_base_id: null }), verified: false };
    config.genesys.number_plan = restored?.number_plan || { classification: names.classification };
    config.genesys.vendor_assets = parked;
    changes.push(`genesys.trunk and genesys.number_plan of ${previous} parked under genesys.vendor_assets.${previous}`);
    changes.push(restored ? `genesys.trunk and genesys.number_plan of ${vendor} restored` : `genesys.trunk set to "${config.genesys.trunk.name}" (not provisioned yet)`);
  }
  return { previous, vendor, vendorChanged, changes };
}

function nextStepsAfterSwitch(_vendor = 'openai', _model = 'gpt-live-1.1') {
  return [
    'Run doctor --slug <s>; if the OpenAI key is missing or refused, run "node scripts/credentials-setup.js" (cross-platform) or set OPENAI_API_KEY with --openai-credentials env.',
    'Run dialin-setup --slug <s> (dry run): plans the TLS BYOC trunk with OpenAI\'s SIP ranges, inbound SIP host, DID pool, evaluation schema, bot & inbound flows, and call route. Confirm with the user, then re-run with --confirm-apply.',
    'Optionally run smoke-check --slug <s> (dry run, then --live) to verify stereo-content, dtmf, and judge-calibration probes, then run a smoke round and the full round.',
  ];
}

module.exports = {
  DIAL_IN_LANES,
  DIAL_IN_TRUNK_NAME,
  VENDOR_GENESYS_DEFAULTS,
  applyTesterChoice,
  dialInDefaults,
  initTesterConfig,
  judgeDefaults,
  nextStepsAfterSwitch,
  vendorBlockDefaults,
};
