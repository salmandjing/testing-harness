'use strict';

// Language and speech settings for scaffolded flows. Inbound call flows default
// to en-us spoken by the TTS engine and voice below, written as Archy exports
// them (supportedLanguages.<lang>.textToSpeech.<engine>.voice). Bot flows
// default to en-us with the org's default speech-to-text, which is what a
// language without a speechToText block gets. Languages, engines and voices
// the user names always replace these defaults.

const SPEECH_DEFAULTS_VERIFIED_ON = '2026-10-15';
const DEFAULT_LANGUAGE = 'en-us';
const DEFAULT_TTS = Object.freeze({
  'en-us': Object.freeze({ engine: 'Elevenlabs v4 turbo', voice: 'B - Receptionist & Customer Service' }),
});
const LANGUAGE_PATTERN = /^[a-z]{2,3}(?:-[a-z0-9]{2,8}){0,3}$/;

// Flow types that get DEFAULT_TTS, that accept TTS from the user, and that take STT.
const TTS_DEFAULT_TYPES = new Set(['inboundcall']);
const TTS_TYPES = new Set(['inboundcall', 'inqueuecall', 'outboundcall', 'securecall', 'voicemail']);
const STT_TYPES = new Set(['bot']);
const MAX_SUGGESTIONS = 20;

const sameName = (left, right) => String(left ?? '').trim().toLowerCase() === String(right ?? '').trim().toLowerCase();

function parseLanguages(value) {
  if (value === undefined || value === null || value === true) return [DEFAULT_LANGUAGE];
  const languages = String(value).split(',').map((item) => item.trim().toLowerCase()).filter(Boolean);
  if (!languages.length) throw new Error('--language must name at least one language code, such as en-us.');
  for (const language of languages) {
    if (!LANGUAGE_PATTERN.test(language)) throw new Error(`--language "${language.slice(0, 20)}" is not a language code such as en-us or es-es.`);
  }
  return [...new Set(languages)];
}

// "<lang>=<engine>|<voice>" for --tts, "<lang>=<engine>" for --stt.
function parseLanguagePairs(values, flag, languages, { withVoice }) {
  const pairs = {};
  for (const raw of values || []) {
    const text = String(raw);
    const separator = text.indexOf('=');
    const language = separator > 0 ? text.slice(0, separator).trim().toLowerCase() : '';
    const rest = separator > 0 ? text.slice(separator + 1) : '';
    const [engine, voice, extra] = withVoice ? rest.split('|').map((part) => part.trim()) : [rest.trim()];
    const shape = withVoice ? '"<language>=<engine>|<voice>"' : '"<language>=<engine>"';
    if (!language || !engine || (withVoice && !voice) || extra !== undefined) throw new Error(`${flag} takes ${shape}.`);
    if (!languages.includes(language)) throw new Error(`${flag} names ${language}, which is not in --language (${languages.join(',')}).`);
    if (pairs[language]) throw new Error(`${flag} names ${language} more than once.`);
    pairs[language] = withVoice ? { engine, voice, source: 'user' } : { engine, source: 'user' };
  }
  return pairs;
}

/** Decide the languages, TTS and STT a new flow of this type gets. */
function speechPlan(type, options = {}) {
  const languages = parseLanguages(options.language);
  const defaultLanguage = languages[0];
  const wantsTts = options['tts-engine'] !== undefined || options['tts-voice'] !== undefined || (options.tts || []).length > 0;
  const wantsStt = options['stt-engine'] !== undefined || (options.stt || []).length > 0;
  if (wantsTts && !TTS_TYPES.has(type)) throw new Error(`${type} flows take no text-to-speech settings here; TTS applies to ${[...TTS_TYPES].join(', ')} flows.`);
  if (wantsStt && !STT_TYPES.has(type)) throw new Error(`${type} flows take no speech-to-text settings here; STT applies to ${[...STT_TYPES].join(', ')} flows.`);
  if (options['tts-default'] && wantsTts) throw new Error('--tts-default keeps the platform default TTS; do not combine it with --tts-engine, --tts-voice or --tts.');

  const tts = parseLanguagePairs(options.tts, '--tts', languages, { withVoice: true });
  if (options['tts-engine'] !== undefined || options['tts-voice'] !== undefined) {
    const engine = String(options['tts-engine'] ?? '').trim();
    const voice = String(options['tts-voice'] ?? '').trim();
    if (!engine) throw new Error('--tts-voice needs --tts-engine.');
    if (!voice) throw new Error('--tts-engine needs --tts-voice; list the voices with lookup --kind tts-voice --engine-id <id>.');
    if (tts[defaultLanguage]) throw new Error(`--tts already sets ${defaultLanguage}; drop --tts-engine/--tts-voice or that --tts entry.`);
    tts[defaultLanguage] = { engine, voice, source: 'user' };
  }
  if (TTS_DEFAULT_TYPES.has(type) && !options['tts-default']) {
    for (const language of languages) {
      if (!tts[language] && DEFAULT_TTS[language]) tts[language] = { ...DEFAULT_TTS[language], source: 'default' };
    }
  }

  const stt = parseLanguagePairs(options.stt, '--stt', languages, { withVoice: false });
  if (options['stt-engine'] !== undefined) {
    const engine = String(options['stt-engine']).trim();
    if (!engine) throw new Error('--stt-engine needs an engine name.');
    if (stt[defaultLanguage]) throw new Error(`--stt already sets ${defaultLanguage}; drop --stt-engine or that --stt entry.`);
    stt[defaultLanguage] = { engine, source: 'user' };
  }
  return { type, languages, defaultLanguage, tts, stt };
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** The supportedLanguages mapping for a plan; base is the template's per-language entry. */
function supportedLanguagesFor(plan, base = { defaultLanguageSkill: { noValue: true } }) {
  const mapping = {};
  for (const language of plan.languages) {
    const entry = JSON.parse(JSON.stringify(isPlainObject(base) ? base : {}));
    delete entry.textToSpeech;
    delete entry.speechToText;
    const tts = plan.tts[language];
    if (tts) entry.textToSpeech = { [tts.engine]: { voice: tts.voice } };
    const stt = plan.stt[language];
    if (stt) entry.speechToText = { engine: { name: stt.engine } };
    mapping[language] = entry;
  }
  return mapping;
}

/** Rewrite the root flow's defaultLanguage and supportedLanguages in place. */
function applySpeechPlan(doc, plan) {
  const rootKey = isPlainObject(doc) ? Object.keys(doc)[0] : null;
  const flow = rootKey ? doc[rootKey] : null;
  if (!isPlainObject(flow) || !isPlainObject(flow.supportedLanguages)) return doc;
  const [base] = Object.values(flow.supportedLanguages);
  if (flow.defaultLanguage !== undefined) flow.defaultLanguage = plan.defaultLanguage;
  flow.supportedLanguages = supportedLanguagesFor(plan, base);
  return doc;
}

function speechSummary(plan) {
  const describe = (settings, platformDefault) => Object.fromEntries(plan.languages.map((language) => [language, settings[language] || platformDefault]));
  const summary = { defaultLanguage: plan.defaultLanguage, languages: plan.languages };
  if (TTS_TYPES.has(plan.type)) summary.textToSpeech = describe(plan.tts, 'platform default');
  if (STT_TYPES.has(plan.type)) summary.speechToText = describe(plan.stt, 'platform default');
  return summary;
}

/**
 * Check the plan's engines and voices against the org. readers: ttsEngines(),
 * ttsVoices(engineId), sttEngines(), each resolving to a list of entities.
 * Skill defaults the org lacks fall back to the platform default TTS; user
 * choices the org lacks are errors with suggestions. Names are normalized to
 * the org's spelling. Mutates plan.tts / plan.stt.
 */
async function verifySpeechPlan(plan, readers) {
  const errors = [];
  const fallbacks = [];
  const warnings = [];
  let ttsEngines = null;
  let sttEngines = null;
  const voiceCache = new Map();
  for (const language of Object.keys(plan.tts)) {
    const choice = plan.tts[language];
    ttsEngines = ttsEngines || await readers.ttsEngines();
    const engine = ttsEngines.find((item) => sameName(item.name, choice.engine));
    const languages = Array.isArray(engine?.languages) ? engine.languages.map((item) => String(item).toLowerCase()) : [];
    let problem = null;
    let available = null;
    let voice = null;
    if (!engine) {
      problem = `The org has no TTS engine named "${choice.engine}".`;
      available = ttsEngines.filter((item) => !Array.isArray(item.languages) || item.languages.some((code) => String(code).toLowerCase() === language)).map((item) => item.name);
    } else {
      // Architect publishes a language the engine does not list, with a warning.
      if (languages.length && !languages.includes(language)) {
        warnings.push({ language, engine: engine.name, reason: `TTS engine "${engine.name}" does not list ${language}; Architect warns that the voice may not match the language.` });
      }
      if (!voiceCache.has(engine.id)) voiceCache.set(engine.id, await readers.ttsVoices(engine.id));
      const voices = voiceCache.get(engine.id);
      voice = voices.find((item) => sameName(item.name, choice.voice));
      if (!voice) {
        problem = `TTS engine "${engine.name}" has no voice named "${choice.voice}".`;
        available = voices.filter((item) => !item.language || String(item.language).toLowerCase() === language).map((item) => item.name);
      }
    }
    if (problem) {
      const finding = { language, engine: choice.engine, voice: choice.voice, reason: problem };
      if (choice.source === 'default') {
        delete plan.tts[language];
        fallbacks.push({ ...finding, now: 'platform default TTS' });
      } else {
        errors.push({ ...finding, available: (available || []).slice(0, MAX_SUGGESTIONS), moreAvailable: Math.max(0, (available || []).length - MAX_SUGGESTIONS) });
      }
      continue;
    }
    plan.tts[language] = { ...choice, engine: engine.name, voice: voice.name, verified: true };
    if (voice.language && String(voice.language).toLowerCase() !== language) {
      warnings.push({ language, engine: engine.name, voice: voice.name, reason: `The voice's language is ${voice.language}; Architect warns that it does not directly match ${language}.` });
    }
  }
  for (const language of Object.keys(plan.stt)) {
    const choice = plan.stt[language];
    sttEngines = sttEngines || await readers.sttEngines();
    const engine = sttEngines.find((item) => sameName(item.name, choice.engine));
    if (!engine) {
      const finding = { language, engine: choice.engine, reason: `The org has no STT engine named "${choice.engine}".` };
      if (choice.source === 'default') {
        delete plan.stt[language];
        fallbacks.push({ ...finding, now: 'platform default STT' });
      } else {
        const names = sttEngines.map((item) => item.name);
        errors.push({ ...finding, available: names.slice(0, MAX_SUGGESTIONS), moreAvailable: Math.max(0, names.length - MAX_SUGGESTIONS) });
      }
      continue;
    }
    plan.stt[language] = { ...choice, engine: engine.name, verified: true };
  }
  return { errors, fallbacks, warnings };
}

function needsVerification(plan) {
  return Object.keys(plan.tts).length > 0 || Object.keys(plan.stt).length > 0;
}

module.exports = {
  DEFAULT_LANGUAGE,
  DEFAULT_TTS,
  SPEECH_DEFAULTS_VERIFIED_ON,
  STT_TYPES,
  TTS_DEFAULT_TYPES,
  TTS_TYPES,
  applySpeechPlan,
  needsVerification,
  parseLanguages,
  speechPlan,
  speechSummary,
  supportedLanguagesFor,
  verifySpeechPlan,
};
