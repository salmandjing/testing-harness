'use strict';

const DOCS_REFERENCE = 'xAI Speech to Speech: Supported Languages (docs.x.ai, verified 2026-11-27)';
const DOCS_VERIFIED = '2026-11-27';

const OPENAI_DOCS_REFERENCE = 'OpenAI Audio / Speech-to-Speech Supported Languages (developers.openai.com, verified 2026-12-02)';
const OPENAI_DOCS_VERIFIED = '2026-12-02';

/**
 * Official 57 languages supported by OpenAI's audio / speech-to-speech voice models
 * (gpt-live-1.1 caller & gpt-realtime-2.1 / gpt-realtime-2.1-mini / gpt-audio-1.5).
 * Regional BCP-47 tags (e.g. es-ES, es-MX, en-GB, pt-BR, fr-CA, ar-SA) are preserved
 * so gpt-live-1.1 can steer regional accents via session.instructions.
 * @type {ReadonlyArray<{code:string,name:string}>}
 */
const OPENAI_SUPPORTED = Object.freeze([
  { code: 'af', name: 'Afrikaans' },
  { code: 'ar', name: 'Arabic' },
  { code: 'hy', name: 'Armenian' },
  { code: 'az', name: 'Azerbaijani' },
  { code: 'be', name: 'Belarusian' },
  { code: 'bs', name: 'Bosnian' },
  { code: 'bg', name: 'Bulgarian' },
  { code: 'ca', name: 'Catalan' },
  { code: 'zh', name: 'Chinese' },
  { code: 'hr', name: 'Croatian' },
  { code: 'cs', name: 'Czech' },
  { code: 'da', name: 'Danish' },
  { code: 'nl', name: 'Dutch' },
  { code: 'en', name: 'English' },
  { code: 'et', name: 'Estonian' },
  { code: 'fi', name: 'Finnish' },
  { code: 'fr', name: 'French' },
  { code: 'gl', name: 'Galician' },
  { code: 'de', name: 'German' },
  { code: 'el', name: 'Greek' },
  { code: 'he', name: 'Hebrew' },
  { code: 'hi', name: 'Hindi' },
  { code: 'hu', name: 'Hungarian' },
  { code: 'is', name: 'Icelandic' },
  { code: 'id', name: 'Indonesian' },
  { code: 'it', name: 'Italian' },
  { code: 'ja', name: 'Japanese' },
  { code: 'kn', name: 'Kannada' },
  { code: 'kk', name: 'Kazakh' },
  { code: 'ko', name: 'Korean' },
  { code: 'lv', name: 'Latvian' },
  { code: 'lt', name: 'Lithuanian' },
  { code: 'mk', name: 'Macedonian' },
  { code: 'ms', name: 'Malay' },
  { code: 'mr', name: 'Marathi' },
  { code: 'mi', name: 'Maori' },
  { code: 'ne', name: 'Nepali' },
  { code: 'no', name: 'Norwegian' },
  { code: 'fa', name: 'Persian' },
  { code: 'pl', name: 'Polish' },
  { code: 'pt', name: 'Portuguese' },
  { code: 'ro', name: 'Romanian' },
  { code: 'ru', name: 'Russian' },
  { code: 'sr', name: 'Serbian' },
  { code: 'sk', name: 'Slovak' },
  { code: 'sl', name: 'Slovenian' },
  { code: 'es', name: 'Spanish' },
  { code: 'sw', name: 'Swahili' },
  { code: 'sv', name: 'Swedish' },
  { code: 'tl', name: 'Tagalog' },
  { code: 'ta', name: 'Tamil' },
  { code: 'th', name: 'Thai' },
  { code: 'tr', name: 'Turkish' },
  { code: 'uk', name: 'Ukrainian' },
  { code: 'ur', name: 'Urdu' },
  { code: 'vi', name: 'Vietnamese' },
  { code: 'cy', name: 'Welsh' },
]);

const OPENAI_SUPPORTED_BY_CODE = new Map(OPENAI_SUPPORTED.map((entry) => [entry.code, entry]));

/** Macro / deprecated ISO-639 subtag mappings to canonical OpenAI base codes. */
const OPENAI_BASE_ALIASES = new Map([
  ['nb', 'no'],
  ['nn', 'no'],
  ['fil', 'tl'],
  ['iw', 'he'],
  ['in', 'id'],
  ['cmn', 'zh'],
  ['yue', 'zh'],
  ['zsm', 'ms'],
]);

/** Internal legacy xAI supported list (retained for legacy/xai compatibility, not default). */
const SUPPORTED = Object.freeze([
  { code: 'en', name: 'English' },
  { code: 'ar-EG', name: 'Arabic (Egypt)', variants: ['ar-EG', 'ar-SA', 'ar-AE'] },
  { code: 'ar-SA', name: 'Arabic (Saudi Arabia)', variants: ['ar-EG', 'ar-SA', 'ar-AE'] },
  { code: 'ar-AE', name: 'Arabic (United Arab Emirates)', variants: ['ar-EG', 'ar-SA', 'ar-AE'] },
  { code: 'bn', name: 'Bengali' },
  { code: 'zh', name: 'Chinese (Simplified)' },
  { code: 'fr', name: 'French' },
  { code: 'de', name: 'German' },
  { code: 'hi', name: 'Hindi' },
  { code: 'id', name: 'Indonesian' },
  { code: 'it', name: 'Italian' },
  { code: 'ja', name: 'Japanese' },
  { code: 'ko', name: 'Korean' },
  { code: 'pt-BR', name: 'Portuguese (Brazil)', variants: ['pt-BR', 'pt-PT'] },
  { code: 'pt-PT', name: 'Portuguese (Portugal)', variants: ['pt-BR', 'pt-PT'] },
  { code: 'ru', name: 'Russian' },
  { code: 'es-MX', name: 'Spanish (Mexico)', variants: ['es-MX', 'es-ES'] },
  { code: 'es-ES', name: 'Spanish (Spain)', variants: ['es-MX', 'es-ES'] },
  { code: 'tr', name: 'Turkish' },
  { code: 'vi', name: 'Vietnamese' },
]);

const SINGLE_VARIANT_BASES = new Set(['en', 'fr', 'de', 'it', 'ja', 'ko', 'ru', 'tr', 'vi', 'hi', 'bn', 'id', 'zh']);
const MULTI_VARIANT_BASES = {
  es: ['es-MX', 'es-ES'],
  pt: ['pt-BR', 'pt-PT'],
  ar: ['ar-EG', 'ar-SA', 'ar-AE'],
};

const ZH_UNSUPPORTED = new Set(['zh-tw', 'zh-hk', 'zh-hant', 'zh-mo']);

const NAME_ALIASES = new Map([
  ['afrikaans', 'af'],
  ['arabic', 'ar'],
  ['árabe', 'ar'],
  ['arabic (egypt)', 'ar-EG'],
  ['arabic (saudi arabia)', 'ar-SA'],
  ['arabic (united arab emirates)', 'ar-AE'],
  ['armenian', 'hy'],
  ['azerbaijani', 'az'],
  ['belarusian', 'be'],
  ['bengali', 'bn'],
  ['bosnian', 'bs'],
  ['bulgarian', 'bg'],
  ['catalan', 'ca'],
  ['català', 'ca'],
  ['catalán', 'ca'],
  ['chinese', 'zh'],
  ['chinese (simplified)', 'zh'],
  ['mandarin', 'zh'],
  ['croatian', 'hr'],
  ['czech', 'cs'],
  ['danish', 'da'],
  ['dansk', 'da'],
  ['dutch', 'nl'],
  ['nederlands', 'nl'],
  ['english', 'en'],
  ['inglés', 'en'],
  ['ingles', 'en'],
  ['estonian', 'et'],
  ['finnish', 'fi'],
  ['suomi', 'fi'],
  ['french', 'fr'],
  ['français', 'fr'],
  ['frances', 'fr'],
  ['galician', 'gl'],
  ['galego', 'gl'],
  ['gallego', 'gl'],
  ['german', 'de'],
  ['deutsch', 'de'],
  ['alemán', 'de'],
  ['greek', 'el'],
  ['hebrew', 'he'],
  ['hindi', 'hi'],
  ['hungarian', 'hu'],
  ['magyar', 'hu'],
  ['icelandic', 'is'],
  ['indonesian', 'id'],
  ['italian', 'it'],
  ['italiano', 'it'],
  ['japanese', 'ja'],
  ['japonés', 'ja'],
  ['kannada', 'kn'],
  ['kazakh', 'kk'],
  ['korean', 'ko'],
  ['latvian', 'lv'],
  ['lithuanian', 'lt'],
  ['macedonian', 'mk'],
  ['malay', 'ms'],
  ['marathi', 'mr'],
  ['maori', 'mi'],
  ['māori', 'mi'],
  ['nepali', 'ne'],
  ['norwegian', 'no'],
  ['norsk', 'no'],
  ['persian', 'fa'],
  ['farsi', 'fa'],
  ['polish', 'pl'],
  ['polski', 'pl'],
  ['portuguese', 'pt'],
  ['português', 'pt'],
  ['portuguese (brazil)', 'pt-BR'],
  ['portuguese (portugal)', 'pt-PT'],
  ['português (brasil)', 'pt-BR'],
  ['português (portugal)', 'pt-PT'],
  ['romanian', 'ro'],
  ['russian', 'ru'],
  ['ruso', 'ru'],
  ['serbian', 'sr'],
  ['slovak', 'sk'],
  ['slovenian', 'sl'],
  ['spanish', 'es'],
  ['español', 'es'],
  ['castellano', 'es'],
  ['spanish (mexico)', 'es-MX'],
  ['spanish (spain)', 'es-ES'],
  ['español (méxico)', 'es-MX'],
  ['español (españa)', 'es-ES'],
  ['swahili', 'sw'],
  ['swedish', 'sv'],
  ['svenska', 'sv'],
  ['tagalog', 'tl'],
  ['filipino', 'tl'],
  ['tamil', 'ta'],
  ['thai', 'th'],
  ['turkish', 'tr'],
  ['türkçe', 'tr'],
  ['ukrainian', 'uk'],
  ['urdu', 'ur'],
  ['vietnamese', 'vi'],
  ['welsh', 'cy'],
  ['cymraeg', 'cy'],
  // Common unsupported language names mapped to their ISO tag so we can give a kind, accurate refusal
  ['basque', 'eu'],
  ['euskara', 'eu'],
  ['euskera', 'eu'],
  ['irish', 'ga'],
  ['gaelic', 'gd'],
  ['georgian', 'ka'],
  ['zulu', 'zu'],
  ['xhosa', 'xh'],
  ['esperanto', 'eo'],
  ['latin', 'la'],
  ['quechua', 'qu'],
  ['amharic', 'am'],
  ['burmese', 'my'],
  ['khmer', 'km'],
  ['lao', 'lo'],
  ['maltese', 'mt'],
  ['mongolian', 'mn'],
  ['pashto', 'ps'],
  ['punjabi', 'pa'],
  ['sinhala', 'si'],
  ['somali', 'so'],
  ['telugu', 'te'],
  ['malayalam', 'ml'],
  ['gujarati', 'gu'],
  ['uzbek', 'uz'],
  ['albanian', 'sq'],
]);

function canonicalTag(raw) {
  return String(raw || '').trim().replace(/_/g, '-');
}

function parseTag(tag) {
  const parts = canonicalTag(tag).split('-').filter(Boolean);
  if (!parts.length) return { base: '', region: null, script: null, full: '' };
  const base = parts[0].toLowerCase();
  let region = null;
  let script = null;
  for (const part of parts.slice(1)) {
    if (part.length === 4 && /^[A-Za-z]{4}$/.test(part)) script = part[0].toUpperCase() + part.slice(1).toLowerCase();
    else if (part.length === 2) region = part.toUpperCase();
    else if (part.length === 3) region = part.toUpperCase();
  }
  const full = region ? `${base}-${region}` : base;
  return { base, region, script, full, raw: canonicalTag(tag) };
}

function findByCode(code) {
  return SUPPORTED.find((entry) => entry.code === code || (entry.variants || []).includes(code));
}

function closestMulti(base, region) {
  const options = MULTI_VARIANT_BASES[base];
  if (!options) return null;
  if (base === 'es') {
    if (!region || region === '419' || ['US', 'AR', 'CL', 'CO', 'PE'].includes(region)) return 'es-MX';
    if (['ES', 'AD'].includes(region)) return 'es-ES';
    return 'es-ES';
  }
  if (base === 'pt') {
    if (!region || ['BR'].includes(region)) return 'pt-BR';
    if (['PT', 'AO', 'MZ'].includes(region)) return 'pt-PT';
    return 'pt-PT';
  }
  if (base === 'ar') {
    if (region === 'SA') return 'ar-SA';
    if (region === 'AE') return 'ar-AE';
    if (region === 'EG') return 'ar-EG';
    return 'ar-EG';
  }
  return options[0];
}

function supportedCodesList(vendor = 'openai') {
  if (vendor === 'openai') {
    return OPENAI_SUPPORTED.map((entry) => entry.code);
  }
  const codes = new Set();
  for (const entry of SUPPORTED) {
    codes.add(entry.code);
    for (const variant of entry.variants || []) codes.add(variant);
  }
  return [...codes].sort();
}

function normalizeLanguage(raw) {
  const input = String(raw ?? '').trim();
  if (!input) {
    return { status: 'unsupported', input, code: null, name: null, message: 'Language is empty.' };
  }
  const lowerName = input.toLowerCase();
  const alias = NAME_ALIASES.get(lowerName);
  const tag = alias || input;
  const parsed = parseTag(tag);
  const key = parsed.full.toLowerCase();

  if (parsed.base === 'zh') {
    if (ZH_UNSUPPORTED.has(key) || parsed.script === 'Hant') {
      return {
        status: 'unsupported',
        input,
        code: null,
        name: null,
        message: 'Traditional Chinese (zh-TW, zh-Hant) is not supported; legacy xAI lists Chinese (Simplified) only.',
      };
    }
    return { status: 'ok', input, code: 'zh', name: 'Chinese (Simplified)', xaiTranscriptionHint: 'zh' };
  }

  const exact = findByCode(parsed.full) || findByCode(parsed.base);
  if (exact && (exact.code === parsed.full || exact.variants?.includes(parsed.full))) {
    return {
      status: 'ok',
      input,
      code: parsed.full.includes('-') ? parsed.full : exact.code,
      name: findByCode(parsed.full)?.name || exact.name,
      xaiTranscriptionHint: xaiTranscriptionHintFromCode(parsed.full.includes('-') ? parsed.full : exact.code),
    };
  }

  if (SINGLE_VARIANT_BASES.has(parsed.base)) {
    const entry = findByCode(parsed.base);
    return {
      status: 'ok',
      input,
      code: parsed.base,
      name: entry?.name || parsed.base,
      xaiTranscriptionHint: parsed.base === 'en' ? 'en' : parsed.base,
    };
  }

  if (MULTI_VARIANT_BASES[parsed.base]) {
    const supportedSet = MULTI_VARIANT_BASES[parsed.base];
    if (supportedSet.includes(parsed.full)) {
      const entry = findByCode(parsed.full);
      return {
        status: 'ok',
        input,
        code: parsed.full,
        name: entry?.name || parsed.full,
        xaiTranscriptionHint: xaiTranscriptionHintFromCode(parsed.full),
      };
    }
    const approx = closestMulti(parsed.base, parsed.region);
    if (parsed.base === 'es' && parsed.region === 'ES') {
      return { status: 'ok', input, code: 'es-ES', name: 'Spanish (Spain)', xaiTranscriptionHint: 'es-ES' };
    }
    if (parsed.base === 'pt' && parsed.region === 'PT') {
      return { status: 'ok', input, code: 'pt-PT', name: 'Portuguese (Portugal)', xaiTranscriptionHint: 'pt-PT' };
    }
    if (parsed.base === 'ar' && parsed.region && ['EG', 'SA', 'AE'].includes(parsed.region)) {
      const code = `ar-${parsed.region}`;
      const entry = findByCode(code);
      return { status: 'ok', input, code, name: entry?.name || code, xaiTranscriptionHint: code };
    }
    const approxName = findByCode(approx)?.name || approx;
    return {
      status: 'warning',
      input,
      code: approx,
      name: approxName,
      approximates: approx,
      xaiTranscriptionHint: xaiTranscriptionHintFromCode(approx),
      message: `${input} is not a listed variant; the round will use the closest supported accent ${approx} (${approxName}).`,
    };
  }

  if (alias === 'es' || alias === 'pt' || alias === 'ar') {
    const approx = closestMulti(alias, null);
    return {
      status: 'warning',
      input,
      code: approx,
      name: findByCode(approx)?.name || approx,
      approximates: approx,
      xaiTranscriptionHint: xaiTranscriptionHintFromCode(approx),
      message: `${input} has no region; use a listed variant or expect the closest supported accent ${approx}.`,
    };
  }

  return {
    status: 'unsupported',
    input,
    code: null,
    name: null,
    message: `${input} is not supported by legacy xAI Speech to Speech. Supported: ${supportedCodesList('xai').join(', ')}. See ${DOCS_REFERENCE}.`,
  };
}

function xaiTranscriptionHintFromCode(code) {
  const tag = String(code || 'en');
  const primary = tag.split('-')[0].toLowerCase();
  if (primary === 'es' || primary === 'pt') {
    const region = tag.split('-')[1];
    if (region) return `${primary}-${region.toUpperCase()}`;
  }
  if (primary === 'ar' && tag.includes('-')) return tag;
  return primary;
}

function xaiTranscriptionHint(language) {
  const result = normalizeLanguage(language);
  if (result.status === 'unsupported') return 'en';
  return result.xaiTranscriptionHint || xaiTranscriptionHintFromCode(result.code);
}

function languageDisplayName(tag) {
  try {
    return new Intl.DisplayNames(['en'], { type: 'language' }).of(tag) || tag;
  } catch {
    return tag;
  }
}

function buildKindOpenAiUnsupportedMessage(input, detectedName = null) {
  const label = detectedName && detectedName.toLowerCase() !== String(input).toLowerCase()
    ? `${detectedName} (${input})`
    : String(input);
  const supportedNames = OPENAI_SUPPORTED.map((entry) => entry.name).join(', ');
  return `Sorry, ${label} is not currently supported by the OpenAI voice models used by this skill, so Voice UATs cannot be run in this language through aux-ava-voice-tests. Supported languages (${OPENAI_SUPPORTED.length}): ${supportedNames}.`;
}

/**
 * Validates and normalizes a language tag or name against OpenAI's 57 supported spoken audio
 * languages. Regional tags (e.g. es-ES, es-MX, en-GB, pt-BR) are preserved for accent steering.
 * Any unsupported language returns status='unsupported' with a kind, clear refusal message.
 */
function normalizeOpenAiLanguage(raw) {
  const input = String(raw ?? '').trim();
  if (!input) {
    return {
      status: 'unsupported',
      input,
      code: null,
      name: null,
      message: 'Language is empty. Please specify one of the 57 supported OpenAI voice languages (for example en-GB, es-ES, fr-FR, or de-DE).',
    };
  }
  const alias = NAME_ALIASES.get(input.toLowerCase());
  const candidate = canonicalTag(alias || input);
  let canonical;
  try {
    [canonical] = Intl.getCanonicalLocales(candidate);
  } catch {
    canonical = null;
  }
  if (!canonical) {
    return {
      status: 'unsupported',
      input,
      code: null,
      name: null,
      message: buildKindOpenAiUnsupportedMessage(input),
    };
  }
  const parsed = parseTag(canonical);
  const mappedBase = OPENAI_BASE_ALIASES.get(parsed.base) || parsed.base;
  const entry = OPENAI_SUPPORTED_BY_CODE.get(mappedBase);
  if (!entry) {
    const pretty = languageDisplayName(parsed.full || parsed.base);
    const detectedName = pretty && pretty.toLowerCase() !== parsed.base.toLowerCase() ? pretty : null;
    return {
      status: 'unsupported',
      input,
      code: null,
      name: detectedName,
      message: buildKindOpenAiUnsupportedMessage(input, detectedName),
    };
  }
  const code = parsed.region ? `${parsed.base}-${parsed.region}` : parsed.base;
  const displayName = parsed.region ? languageDisplayName(code) : entry.name;
  return {
    status: 'ok',
    input,
    code,
    base: mappedBase,
    name: displayName || entry.name,
    transcriptionLanguage: mappedBase,
  };
}

function normalizeLanguageFor(vendor, raw) {
  return (vendor || 'openai') === 'xai' ? normalizeLanguage(raw) : normalizeOpenAiLanguage(raw);
}

/** Transcription language setting for the tester session: an ISO-639-1 code for OpenAI (or legacy xAI hint). */
function transcriptionLanguageFor(vendor, language) {
  if (vendor === 'xai') return xaiTranscriptionHint(language);
  const result = normalizeOpenAiLanguage(language);
  return result.status === 'unsupported' ? null : result.transcriptionLanguage;
}

function collectLanguageIssues({ suite, uats, uatFilter = null, vendor = 'openai' }) {
  const issues = [];
  const add = (where, raw) => {
    const result = normalizeLanguageFor(vendor, raw);
    if (result.status === 'unsupported') {
      issues.push({ level: 'error', where, input: raw, ...result });
    } else if (result.status === 'warning') {
      issues.push({ level: 'warning', where, input: raw, ...result });
    }
  };
  if (suite?.ava?.language) add('suite.ava.language', suite.ava.language);
  for (const uat of uats) {
    if (uatFilter && !uatFilter.includes(uat.id)) continue;
    if (uat.language) add(`${uat.id}.language`, uat.language);
  }
  return issues;
}

function supportedLanguagesSummary(vendor = 'openai') {
  if (vendor === 'xai') {
    return {
      vendor: 'xai',
      docs_reference: DOCS_REFERENCE,
      verified: DOCS_VERIFIED,
      count: supportedCodesList('xai').length,
      codes: supportedCodesList('xai'),
      languages: SUPPORTED.map((entry) => ({ code: entry.code, name: entry.name })),
    };
  }
  return {
    vendor: 'openai',
    docs_reference: OPENAI_DOCS_REFERENCE,
    verified: OPENAI_DOCS_VERIFIED,
    count: OPENAI_SUPPORTED.length,
    codes: OPENAI_SUPPORTED.map((entry) => entry.code),
    languages: OPENAI_SUPPORTED.map((entry) => ({ code: entry.code, name: entry.name })),
    policy: 'Supported across OpenAI audio and speech-to-speech voice models (57 languages; regional BCP-47 tags like es-ES, es-MX, en-GB, pt-BR are preserved for accent steering). Unsupported languages are kindly refused before calling.',
    unsupported_guidance: 'If a requested language is not in this 57-language list, politely explain that the language is not currently supported by the OpenAI voice models and that Voice UATs cannot be run in that language through this skill.',
  };
}

module.exports = {
  DOCS_REFERENCE,
  DOCS_VERIFIED,
  OPENAI_DOCS_REFERENCE,
  OPENAI_DOCS_VERIFIED,
  OPENAI_SUPPORTED,
  SUPPORTED,
  buildKindOpenAiUnsupportedMessage,
  collectLanguageIssues,
  languageDisplayName,
  normalizeLanguage,
  normalizeLanguageFor,
  normalizeOpenAiLanguage,
  supportedCodesList,
  supportedLanguagesSummary,
  transcriptionLanguageFor,
  xaiTranscriptionHint,
  xaiTranscriptionHintFromCode,
};
