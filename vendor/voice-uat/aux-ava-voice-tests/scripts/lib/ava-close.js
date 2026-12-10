'use strict';

const LOCALE_CLOSE_PATTERNS = Object.freeze({
  en: [
    /\bthank you for (your time|calling)\b/i,
    /\bthanks for (your time|calling)\b/i,
    /\bhave a (great|good|nice|wonderful) (day|evening|rest of your day)\b/i,
    /\bgoodbye\b/i,
  ],
  es: [
    /\bgracias por (tu|su) tiempo\b/i,
    /\bgracias por llamar\b/i,
    /\bque tengas? un buen d[ií]a\b/i,
    /\bque tenga un buen d[ií]a\b/i,
    /\bhasta pronto\b/i,
    /\badi[oó]s\b/i,
  ],
  it: [
    /\bgrazie per (il suo|la sua|il tuo) tempo\b/i,
    /\bgrazie per aver chiamato\b/i,
    /\bbuona giornata\b/i,
    /\barrivederci\b/i,
  ],
  fr: [
    /\bmerci pour votre (temps|appel)\b/i,
    /\bbonne journ[ée]e\b/i,
    /\bau revoir\b/i,
  ],
  de: [
    /\bvielen dank f[üu]r (ihre zeit|ihren anruf)\b/i,
    /\bsch[öo]nen tag noch\b/i,
    /\bauf wiedersehen\b/i,
  ],
  pt: [
    /\bobrigad[oa] pelo seu tempo\b/i,
    /\bobrigad[oa] por ligar\b/i,
    /\btenha um (bom|ótimo) dia\b/i,
    /\bat[ée] logo\b/i,
  ],
  nl: [
    /\bbedankt voor (uw tijd|het bellen)\b/i,
    /\bfijne dag( nog)?\b/i,
    /\btot ziens\b/i,
  ],
  platform: [
    /\bEnd of test\b/i,
  ],
});

const CLOSE_PATTERNS = Object.freeze(
  Object.values(LOCALE_CLOSE_PATTERNS).flat(),
);

function normalizePhrase(text) {
  return String(text || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim();
}

function baseLocale(language) {
  if (!language || typeof language !== 'string') return null;
  const base = language.trim().split(/[-_]/)[0].toLowerCase();
  return base && Object.prototype.hasOwnProperty.call(LOCALE_CLOSE_PATTERNS, base) && base !== 'platform'
    ? base
    : null;
}

function resolvePlatformPhrases(options = {}) {
  const cfg = options?.genesys ? options : options?.config;
  const fromConfig = Array.isArray(cfg?.genesys?.platform_end_phrases) ? cfg.genesys.platform_end_phrases : [];
  const explicit = Array.isArray(options?.platformEndPhrases) ? options.platformEndPhrases : [];
  return [...new Set([...fromConfig, ...explicit].filter((p) => typeof p === 'string' && p.trim()).map((p) => p.trim()))];
}

function closePatternsFor({ language = null } = {}) {
  const loc = baseLocale(language);
  if (loc) {
    return [...LOCALE_CLOSE_PATTERNS[loc], ...LOCALE_CLOSE_PATTERNS.platform];
  }
  return CLOSE_PATTERNS;
}

function matchesCloseTurn(text, { patterns, normalizedPlatformPhrases }) {
  if (!text) return false;
  if (normalizedPlatformPhrases.length) {
    const normText = normalizePhrase(text);
    if (normText && normalizedPlatformPhrases.some((phrase) => normText.includes(phrase))) {
      return true;
    }
  }
  return patterns.some((pattern) => pattern.test(text));
}

function findAvaCloseMs(call, options = {}) {
  const transcript = call?.transcript || [];
  const cfg = options?.genesys ? options : options?.config;
  const language = options?.language || call?.language || cfg?.ava?.language || null;
  const patterns = closePatternsFor({ language });
  const normalizedPlatformPhrases = resolvePlatformPhrases(options)
    .map(normalizePhrase)
    .filter(Boolean);

  let closeMs = null;
  let quote = null;
  for (const turn of transcript) {
    if (turn.speaker !== 'agent' || !turn.text) continue;
    if (matchesCloseTurn(turn.text, { patterns, normalizedPlatformPhrases })) {
      const candidate = turn.start;
      if (closeMs === null || candidate < closeMs) {
        closeMs = candidate;
        quote = turn.text.slice(0, 160);
      }
    }
  }
  if (call?.end_of_test_at_ms != null && (closeMs === null || call.end_of_test_at_ms < closeMs)) {
    closeMs = call.end_of_test_at_ms;
    quote = quote || 'End of test (runner)';
  }
  return { close_ms: closeMs, quote };
}

function callerAfterClose(call, closeMs) {
  if (closeMs == null) return [];
  return (call?.transcript || []).filter((t) => (t.speaker === 'tester' || t.speaker === 'caller') && t.start >= closeMs);
}

function closeSectionMarkdown(call, options = {}) {
  const { close_ms, quote } = findAvaCloseMs(call, options);
  if (close_ms == null) {
    return ['## AVA conversation end', '', 'No platform close or goodbye line detected in the transcript.', ''];
  }
  const after = callerAfterClose(call, close_ms);
  return [
    '## AVA conversation end (for judging)',
    '',
    `**AVA / platform close begins ~${(close_ms / 1000).toFixed(1)} s** (${quote ? `"${quote}"` : 'marker'}).`,
    'Caller speech **after** this point is **not** part of the AVA conversation (platform disconnect, test flow, or post-close tail).',
    after.length
      ? `After close, the caller had **${after.length}** transcribed turn(s); if an assertion or its \`trigger\` depends only on that speech, judge **not_exercised**, not fail.`
      : 'No caller turns after close.',
    '',
  ];
}

module.exports = {
  CLOSE_PATTERNS,
  LOCALE_CLOSE_PATTERNS,
  callerAfterClose,
  closePatternsFor,
  closeSectionMarkdown,
  findAvaCloseMs,
};
