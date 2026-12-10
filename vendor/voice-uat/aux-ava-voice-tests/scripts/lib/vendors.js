'use strict';

const { SafeError } = require('./scrub');

const CATALOGUE_VERIFIED = '2026-12-01';

const OPENAI_SIP_HOSTS = Object.freeze({
  global: 'sip.api.openai.com',
  eu: 'sip-eu.api.openai.com',
  in: 'sip-in.api.openai.com',
});

const GPT_LIVE_USD_PER_MINUTE = 0.05;

// Post-call audio judge & fixture synthesis token pricing (USD per 1M tokens).
const JUDGE_MODEL_PRICES = Object.freeze({
  'gpt-realtime-2.1-mini': Object.freeze({
    audio_in: 10,
    cached_audio_in: 0.30,
    audio_out: 20,
    text_in: 0.60,
    cached_text_in: 0.06,
    text_out: 2.40,
  }),
  'gpt-realtime-2.1': Object.freeze({
    audio_in: 32,
    cached_audio_in: 0.40,
    audio_out: 64,
    text_in: 4.00,
    cached_text_in: 0.40,
    text_out: 24.00,
  }),
  'gpt-audio-1.5': Object.freeze({
    audio_in: 32,
    cached_audio_in: 32,
    audio_out: 64,
    text_in: 2.50,
    cached_text_in: 2.50,
    text_out: 10.00,
  }),
});

const GPT_REALTIME_TOKEN_PRICES = JUDGE_MODEL_PRICES['gpt-realtime-2.1'];

const DIAL_IN_JUDGE_ENGINE = 'realtime-mini-tiered';
const DIAL_IN_PRIMARY_JUDGE_MODEL = 'gpt-realtime-2.1-mini';
const DIAL_IN_ESCALATION_JUDGE_MODEL = 'gpt-realtime-2.1';
const DIAL_IN_REST_JUDGE_MODEL = 'gpt-audio-1.5';
const DIAL_IN_FIXTURE_MODEL = 'gpt-realtime-2.1-mini';
// Kept for backward compatibility with callers referencing DIAL_IN_LISTENER_MODEL.
const DIAL_IN_LISTENER_MODEL = DIAL_IN_PRIMARY_JUDGE_MODEL;
const DIAL_IN_LABEL = 'OpenAI GPT-Live';
const DIAL_IN_CALLER = 'GPT-Live';
const DIAL_IN_PRICE_NOTE = `GPT-Live session time ${GPT_LIVE_USD_PER_MINUTE} USD per active minute, billed per second, plus the unified post-call audio judge (~0.018 USD/call on ${DIAL_IN_PRIMARY_JUDGE_MODEL}; ~0.038 USD/call blended with automatic ${DIAL_IN_ESCALATION_JUDGE_MODEL} escalation on fails/borderlines); check real usage in the OpenAI dashboard.`;

const VENDORS = Object.freeze({
  openai: Object.freeze({
    id: 'openai',
    label: 'OpenAI GPT-Live',
    short_label: 'OpenAI',
    caller: 'GPT-Live',
    available: true,
    default_model: 'gpt-live-1.1',
    models: Object.freeze([
      Object.freeze({
        id: 'gpt-live-1.1',
        label: 'GPT-Live-1.1',
        note: 'Dial-in mode (default): GPT-Live calls the Genesys BYOC Cloud inbound number over TLS+SRTP with DTMF and stereo content capture; the unified post-call audio judge evaluates each call at round-close.',
        usd_per_minute: 0.065,
        price_basis: DIAL_IN_PRICE_NOTE,
        live_usd_per_minute: GPT_LIVE_USD_PER_MINUTE,
        call_direction: 'dial_in',
        sends_dtmf: true,
        recommended: true,
      }),
      Object.freeze({
        id: 'gpt-live-1',
        label: 'GPT-Live-1',
        note: 'Dial-in mode with the first GPT-Live model, at the same price as 1.1; use it only to compare with earlier rounds.',
        usd_per_minute: 0.065,
        price_basis: DIAL_IN_PRICE_NOTE,
        live_usd_per_minute: GPT_LIVE_USD_PER_MINUTE,
        call_direction: 'dial_in',
        sends_dtmf: false,
      }),
    ]),
    default_voice: 'marin',
    recommended_voices: Object.freeze(['marin', 'cedar']),
    credentials: Object.freeze({
      file: '~/.cursor/openai-realtime.json',
      setter: 'scripts/credentials-setup.js',
      setup_window: 'node scripts/credentials-setup.js',
      env_key: 'OPENAI_API_KEY',
      env_flag: '--openai-credentials env',
    }),
    sip: Object.freeze({
      host: OPENAI_SIP_HOSTS.global,
      regional_hosts: OPENAI_SIP_HOSTS,
      transport: 'TLS',
      port: 5061,
      media: 'SRTP',
    }),
    registers_numbers: false,
    sends_dtmf: true,
    language_policy: 'open',
    setup_reference: 'references/OPENAI_SETUP.md',
  }),
  gemini: Object.freeze({
    id: 'gemini',
    label: 'Google Gemini Live',
    available: false,
    unavailable_reason: 'The Gemini Live API is WebSocket only: it has no SIP endpoint, no incoming-call webhook and no way to join a phone call by id. Phone calls need a partner voice platform or a self-hosted media gateway, and the Google Telephony Platform drives a Dialogflow agent instead of a per-call Live session. See references/VENDORS.md.',
    models: Object.freeze([]),
  }),
});

function vendorIds() {
  return Object.keys(VENDORS);
}

function availableVendorIds() {
  return vendorIds().filter((vendorId) => VENDORS[vendorId].available);
}

function getVendor(vendorId) {
  const normalized = String(vendorId || 'openai').trim().toLowerCase();
  const vendor = VENDORS[normalized];
  if (!vendor) throw new SafeError(`Unknown tester vendor "${vendorId}". Use one of: ${availableVendorIds().join(', ')}.`, 'VENDOR_UNKNOWN');
  if (!vendor.available) throw new SafeError(`${vendor.label} cannot be the tester: ${vendor.unavailable_reason}`, 'VENDOR_UNAVAILABLE');
  return vendor;
}

function findModel(vendor, modelId) {
  return vendor.models.find((model) => model.id === modelId) || null;
}

function costliestModel(vendor) {
  return vendor.models.reduce((best, model) => (model.usd_per_minute > best.usd_per_minute ? model : best), vendor.models[0]);
}

/** GPT-Live models place the call themselves (dial-in mode). */
function isDialInModel(modelId) {
  return /^gpt-live[a-z0-9.-]*$/.test(String(modelId || '')) && !/transcribe/.test(String(modelId));
}

/** Checks a vendor and model pair before it is written to the config. */
function validateTesterChoice(vendorId, modelId) {
  const vendor = getVendor(vendorId || 'openai');
  const model = String(modelId || vendor.default_model).trim();
  if (vendor.id === 'openai' && !isDialInModel(model)) {
    throw new SafeError(
      `"${model}" is not a supported OpenAI dial-in caller model; use one of ${vendor.models.map((entry) => entry.id).join(', ')} (post-call judging models like gpt-realtime-2.1-mini, gpt-realtime-2.1, and gpt-audio-1.5 are configured under config.judge).`,
      'VENDOR_MODEL',
    );
  }
  return { vendor: vendor.id, model, known: Boolean(findModel(vendor, model)) };
}

/** Look up token prices (USD per 1M tokens) for a post-call judge or fixture model. */
function judgeModelPrices(modelId) {
  const id = String(modelId || '').trim().toLowerCase();
  if (JUDGE_MODEL_PRICES[id]) return JUDGE_MODEL_PRICES[id];
  if (id.startsWith('gpt-realtime-2.1-mini') || id.includes('mini')) return JUDGE_MODEL_PRICES['gpt-realtime-2.1-mini'];
  if (id.startsWith('gpt-audio-1.5') || id.startsWith('gpt-audio')) return JUDGE_MODEL_PRICES['gpt-audio-1.5'];
  if (id.startsWith('gpt-realtime')) return JUDGE_MODEL_PRICES['gpt-realtime-2.1'];
  return null;
}

/** Compute exact USD cost from token counts for a specific judge or fixture model. */
function tokenCostUsd(modelId, usage) {
  if (!usage || typeof usage !== 'object') return 0;
  const prices = judgeModelPrices(modelId);
  if (!prices) return 0;
  const count = (key) => Math.max(0, Number(usage[key]) || 0);
  const cachedAudio = count('cached_audio_tokens');
  const cachedText = count('cached_text_tokens');
  const uncachedAudio = Math.max(0, count('input_audio_tokens') - cachedAudio);
  const uncachedText = Math.max(0, count('input_text_tokens') - cachedText);
  const cachedAudioRate = prices.cached_audio_in ?? prices.audio_in;
  const cachedTextRate = prices.cached_text_in ?? prices.text_in;
  const usd = (
    uncachedAudio * prices.audio_in
    + cachedAudio * cachedAudioRate
    + uncachedText * prices.text_in
    + cachedText * cachedTextRate
    + count('output_audio_tokens') * prices.audio_out
    + count('output_text_tokens') * prices.text_out
  ) / 1e6;
  return Number(usd.toFixed(6));
}

/** The tester vendor and model a config selects; defaults to OpenAI GPT-Live-1.1 dial-in. */
function testerOf(config) {
  const vendor = getVendor(config?.tester?.vendor || 'openai');
  const choice = validateTesterChoice(vendor.id, config?.tester?.model || vendor.default_model);
  const known = findModel(vendor, choice.model);
  const priced = known || costliestModel(vendor);
  const settings = config?.[vendor.id]?.tester || {};
  const dialIn = vendor.id === 'openai' && isDialInModel(choice.model);
  const modelSupportsDtmf = known ? Boolean(known.sends_dtmf) : vendor.sends_dtmf;
  const dtmfEnabled = modelSupportsDtmf && config?.openai?.dial_in?.enable_dtmf !== false;
  const judgeConfig = config?.judge || {};
  const primaryJudgeModel = judgeConfig.primary_model || config?.openai?.dial_in?.listener_model || DIAL_IN_PRIMARY_JUDGE_MODEL;
  return {
    vendor: vendor.id,
    vendor_label: dialIn ? DIAL_IN_LABEL : vendor.label,
    caller: dialIn ? DIAL_IN_CALLER : vendor.caller,
    model: choice.model,
    model_label: known?.label || choice.model,
    known_model: Boolean(known),
    usd_per_minute: priced.usd_per_minute,
    price_basis: known ? priced.price_basis : `${choice.model} is not in the catalogue (verified ${CATALOGUE_VERIFIED}); priced like ${priced.id}. ${priced.price_basis}`,
    default_voice: settings.default_voice || vendor.default_voice,
    sends_dtmf: dtmfEnabled,
    registers_numbers: vendor.registers_numbers,
    language_policy: vendor.language_policy,
    dial_in: dialIn,
    blocked: null,
    listener_model: primaryJudgeModel,
    judge_engine: judgeConfig.engine || DIAL_IN_JUDGE_ENGINE,
    judge_primary_model: primaryJudgeModel,
    judge_escalation_model: judgeConfig.escalation_model || DIAL_IN_ESCALATION_JUDGE_MODEL,
    judge_rest_model: judgeConfig.rest_model || DIAL_IN_REST_JUDGE_MODEL,
  };
}

/** Price facts for a recorded tester ({vendor, model} from a plan or call). */
function testerPrice(testerRef) {
  const requestedVendor = String(testerRef?.vendor || 'openai').trim().toLowerCase();
  if (requestedVendor === 'xai') {
    return {
      vendor: 'xai',
      vendor_label: 'xAI Grok (historical)',
      model: testerRef?.model || 'grok-voice',
      usd_per_minute: 0.08,
      price_basis: 'Historical xAI Grok round',
      token_prices: null,
    };
  }
  const vendor = VENDORS[requestedVendor] && VENDORS[requestedVendor].available ? VENDORS[requestedVendor] : VENDORS.openai;
  const modelId = testerRef?.model || vendor.default_model;
  const model = findModel(vendor, modelId) || costliestModel(vendor);
  const vendorLabel = vendor.id === 'openai' && isDialInModel(modelId) ? DIAL_IN_LABEL : vendor.label;
  return {
    vendor: vendor.id,
    vendor_label: vendorLabel,
    model: modelId,
    usd_per_minute: model.usd_per_minute,
    price_basis: model.price_basis,
    token_prices: judgeModelPrices(modelId) || null,
  };
}

/**
 * USD for one call: GPT-Live billed seconds plus dynamic judge/listener and fixture synthesis tokens.
 * Returns null when billed seconds/tokens are unavailable.
 */
function usageCostUsd(testerRef, usage, _callMinutes = 0) {
  if (!usage || typeof usage !== 'object') return null;
  if (!testerRef || testerRef.vendor === 'openai' || isDialInModel(testerRef.model)) {
    return dialInCostUsd(usage, {
      judgeModel: testerRef?.judge_model || testerRef?.listener_model,
      listenerModel: testerRef?.listener_model,
      fixtureModel: testerRef?.fixture_model,
    });
  }
  const prices = testerPrice(testerRef).token_prices;
  if (!prices) return null;
  return Number(tokenCostUsd(testerRef.model, usage).toFixed(4));
}

/**
 * Dial-in call cost: GPT-Live billed seconds + post-call audio judge tokens (priced dynamically per
 * actual judge model or per pass) + any fixture synthesis tokens. Returns null without billed seconds.
 */
function dialInCostUsd(usage, options = {}) {
  const seconds = Number(usage?.live_seconds);
  if (!Number.isFinite(seconds) || seconds < 0) return null;

  const liveUsd = (seconds / 60) * GPT_LIVE_USD_PER_MINUTE;

  let judgeUsd = 0;
  const judgeBlock = usage?.judge;
  const listenerBlock = usage?.listener;
  if (judgeBlock && typeof judgeBlock === 'object') {
    if (Array.isArray(judgeBlock.passes) && judgeBlock.passes.length) {
      for (const pass of judgeBlock.passes) {
        const model = pass?.model || judgeBlock.model || options.judgeModel || options.listenerModel || DIAL_IN_PRIMARY_JUDGE_MODEL;
        judgeUsd += tokenCostUsd(model, pass?.usage || pass);
      }
    } else {
      const model = judgeBlock.model || options.judgeModel || options.listenerModel || DIAL_IN_PRIMARY_JUDGE_MODEL;
      judgeUsd += tokenCostUsd(model, judgeBlock);
    }
  } else if (listenerBlock && typeof listenerBlock === 'object') {
    const model = listenerBlock.model || options.listenerModel || options.judgeModel || DIAL_IN_PRIMARY_JUDGE_MODEL;
    judgeUsd += tokenCostUsd(model, listenerBlock);
  }

  let fixtureUsd = 0;
  const fixtureBlock = usage?.fixture || usage?.fixtures;
  if (fixtureBlock && typeof fixtureBlock === 'object') {
    const model = fixtureBlock.model || options.fixtureModel || DIAL_IN_FIXTURE_MODEL;
    fixtureUsd += tokenCostUsd(model, fixtureBlock);
  }

  return Number((liveUsd + judgeUsd + fixtureUsd).toFixed(4));
}

function openAiSipHost(config) {
  const region = String(config?.openai?.sip_region || 'global').toLowerCase();
  const host = OPENAI_SIP_HOSTS[region];
  if (!host) throw new SafeError(`config.openai.sip_region must be one of ${Object.keys(OPENAI_SIP_HOSTS).join(', ')}.`, 'OPENAI_SIP_REGION');
  return host;
}

/** The SIP host metadata for this config's tester. */
function testerSipTarget(config) {
  const tester = testerOf(config);
  const vendor = VENDORS[tester.vendor];
  const host = openAiSipHost(config);
  return { vendor: tester.vendor, host, transport: vendor.sip.transport, port: vendor.sip.port, media: vendor.sip.media };
}

const OPENAI_PROJECT_ID_PATTERN = /^proj_[A-Za-z0-9]{8,64}$/;
const CUSTOM_VOICE_ID_PATTERN = /^voice_[A-Za-z0-9_-]+$/;

const OPENAI_FLAGSHIP_VOICES = Object.freeze(['marin', 'cedar']);
const OPENAI_VOICES = new Set(['marin', 'cedar', 'alloy', 'ash', 'ballad', 'coral', 'echo', 'sage', 'shimmer', 'verse']);
// Legacy voice names mapped to closest OpenAI built-in voice so existing UAT files run cleanly.
const VOICE_EQUIVALENTS = Object.freeze({
  eve: 'marin',
  ara: 'coral',
  leo: 'cedar',
  rex: 'ash',
  sal: 'alloy',
});

/**
 * The voice the OpenAI session uses for a persona: accepts built-in names, custom voice IDs
 * ("voice_..."), or custom voice objects ({ id: "voice_..." }). Legacy names map to the closest
 * OpenAI voice and unknown names fall back to the default.
 */
function testerVoice(_vendorId, requested, defaultVoice = 'marin') {
  const fallback = typeof defaultVoice === 'object' && defaultVoice?.id
    ? { voice: { id: String(defaultVoice.id).trim() }, label: String(defaultVoice.id).trim() }
    : { voice: String(defaultVoice || 'marin').trim().toLowerCase(), label: String(defaultVoice || 'marin').trim().toLowerCase() };

  if (requested && typeof requested === 'object' && typeof requested.id === 'string') {
    const id = requested.id.trim();
    if (CUSTOM_VOICE_ID_PATTERN.test(id)) return { voice: { id }, label: id, custom: true };
    return fallback;
  }

  const name = String(requested || '').trim();
  if (!name) return fallback;
  const lower = name.toLowerCase();
  if (OPENAI_VOICES.has(lower)) return { voice: lower, label: lower };
  if (CUSTOM_VOICE_ID_PATTERN.test(name)) return { voice: { id: name }, label: name, custom: true };
  const mapped = VOICE_EQUIVALENTS[lower] || fallback.voice;
  const label = typeof mapped === 'object' && mapped?.id ? mapped.id : String(mapped);
  return { voice: mapped, label, mapped_from: name };
}

/** Catalogue as plain data for the vendors command and the start-of-conversation question. */
function catalogue() {
  return vendorIds().map((vendorId) => {
    const vendor = VENDORS[vendorId];
    if (!vendor.available) return { id: vendor.id, label: vendor.label, available: false, reason: vendor.unavailable_reason };
    return {
      id: vendor.id,
      label: vendor.label,
      available: true,
      default_model: vendor.default_model,
      default_voice: vendor.default_voice,
      recommended_voices: vendor.recommended_voices || [vendor.default_voice],
      models: vendor.models.map((model) => ({
        id: model.id,
        label: model.label,
        usd_per_minute: model.usd_per_minute,
        recommended: Boolean(model.recommended),
        call_direction: model.call_direction || 'dial_in',
        sends_dtmf: Boolean(model.sends_dtmf),
        note: model.note,
      })),
      judge_models: JUDGE_MODEL_PRICES,
      sip: { host: vendor.sip.host, transport: vendor.sip.transport, port: vendor.sip.port, media: vendor.sip.media },
      sends_dtmf: vendor.sends_dtmf,
      registers_numbers: vendor.registers_numbers,
      credentials: { file: vendor.credentials.file, setter: vendor.credentials.setter },
      setup_reference: vendor.setup_reference,
    };
  });
}

module.exports = {
  CATALOGUE_VERIFIED,
  CUSTOM_VOICE_ID_PATTERN,
  DIAL_IN_CALLER,
  DIAL_IN_ESCALATION_JUDGE_MODEL,
  DIAL_IN_FIXTURE_MODEL,
  DIAL_IN_JUDGE_ENGINE,
  DIAL_IN_LABEL,
  DIAL_IN_LISTENER_MODEL,
  DIAL_IN_PRIMARY_JUDGE_MODEL,
  DIAL_IN_REST_JUDGE_MODEL,
  GPT_LIVE_USD_PER_MINUTE,
  GPT_REALTIME_TOKEN_PRICES,
  JUDGE_MODEL_PRICES,
  OPENAI_FLAGSHIP_VOICES,
  OPENAI_PROJECT_ID_PATTERN,
  OPENAI_SIP_HOSTS,
  OPENAI_VOICES,
  VENDORS,
  availableVendorIds,
  catalogue,
  dialInCostUsd,
  getVendor,
  isDialInModel,
  judgeModelPrices,
  openAiSipHost,
  testerOf,
  testerPrice,
  testerSipTarget,
  testerVoice,
  tokenCostUsd,
  usageCostUsd,
  validateTesterChoice,
  vendorIds,
};
