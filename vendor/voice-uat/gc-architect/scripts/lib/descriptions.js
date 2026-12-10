'use strict';

// Classification-quality checks for taxonomy descriptions. An LLM classifier
// (Navigator's Agentic Ask for Intent among others) chooses between intents
// using their names and descriptions, so descriptions that are thin, repeat
// the name, duplicate each other, share example phrases, or barely differ
// from a sibling make intents hard to tell apart. Offline and pure.
//
// The Navigator rules mirror the ava-navigator draft contract of the AVA
// harness 1.7.0 (contracts/navigator_draft_contracts.py and
// tools/navigator_draft.py), so a taxonomy that passes here also passes
// preview_navigator and build_navigator.

const MIN_WORDS = 6;
const MIN_CHARACTERS = 30;
const SIMILAR_SIBLINGS = 0.75;
const NAVIGATOR_DESCRIPTION_MIN = 80;
const NAVIGATOR_DESCRIPTION_MAX = 500;
const NAVIGATOR_NAME_MAX = 80;
const NAVIGATOR_NODE_CEILING = 100;
const NAVIGATOR_RESERVED_NAMES = Object.freeze({
  category: new Set(['failure', 'timeout', 'maxnoinputs', 'maxnomatches']),
  intent: new Set(['maxnoinputs', 'maxnomatches']),
});
const STOP_WORDS = new Set([
  'a', 'about', 'also', 'an', 'and', 'any', 'are', 'as', 'asks', 'at', 'be', 'by', 'can', 'customer', 'customers',
  'etc', 'excludes', 'for', 'from', 'has', 'have', 'help', 'in', 'includes', 'including', 'intent', 'intents', 'is',
  'it', 'its', 'needs', 'of', 'on', 'or', 'other', 'such', 'that', 'the', 'their', 'them', 'they', 'this', 'to',
  'use', 'used', 'wants', 'want', 'when', 'with', 'who', 'would', 'you', 'your',
]);
const PERSON_WORDS = new Set([
  'agent', 'agents', 'person', 'people', 'human', 'humans', 'representative', 'representatives', 'rep', 'reps',
  'operator', 'operators', 'advisor', 'adviser', 'advisors', 'advisers', 'somebody', 'someone', 'anybody', 'anyone',
  'consultant', 'colleague', 'staff',
]);
const REACH_WORDS = new Set([
  'speak', 'speaking', 'talk', 'talking', 'reach', 'connect', 'transfer', 'transferred', 'escalate', 'escalated',
  'put', 'pass', 'get', 'see', 'contact',
]);
const QUOTED = /["\u201c\u201d\u00ab\u00bb]([^"\u201c\u201d\u00ab\u00bb]{3,120})["\u201c\u201d\u00ab\u00bb]/g;

function normalizedText(value) {
  return String(value ?? '').toLocaleLowerCase('en-US').replace(/\s+/g, ' ').trim();
}

/** Lowercase, letters, digits and spaces only: how the harness compares descriptions. */
function bareText(value) {
  return normalizedText(value).replace(/[^\p{L}\p{N} ]/gu, '').replace(/\s+/g, ' ').trim();
}

function words(value) {
  return normalizedText(value).match(/[\p{L}\p{N}]+/gu) || [];
}

function contentWords(value) {
  return new Set(words(value).filter((word) => word.length > 2 && !STOP_WORDS.has(word)));
}

function jaccard(left, right) {
  if (!left.size || !right.size) return 0;
  let shared = 0;
  for (const word of left) if (right.has(word)) shared += 1;
  return shared / (left.size + right.size - shared);
}

function quotedPhrases(value) {
  return [...String(value ?? '').matchAll(QUOTED)].map((match) => normalizedText(match[1])).filter(Boolean);
}

/** A reach verb followed within four words by a person word ("talk to an agent"). */
function asksForPerson(value) {
  const tokens = String(value ?? '').toLowerCase().match(/[a-z0-9]+/g) || [];
  return tokens.some((word, index) => REACH_WORDS.has(word) && tokens.slice(index + 1, index + 5).some((next) => PERSON_WORDS.has(next)));
}

function lintNavigatorEntries(entries, warn) {
  const length = [];
  const longNames = [];
  const reserved = [];
  const person = [];
  for (const entry of entries) {
    const text = String(entry.description ?? '').trim();
    if (text && (text.length < NAVIGATOR_DESCRIPTION_MIN || text.length > NAVIGATOR_DESCRIPTION_MAX)) length.push(entry.label);
    if (String(entry.name ?? '').trim().length > NAVIGATOR_NAME_MAX) longNames.push(entry.label);
    const compact = normalizedText(entry.name).replace(/\s+/g, '');
    if (NAVIGATOR_RESERVED_NAMES[entry.kind]?.has(compact)) reserved.push(entry.label);
    if (entry.kind === 'intent' && (asksForPerson(entry.name) || asksForPerson(entry.description))) person.push(entry.label);
  }
  if (length.length) {
    warn('navigator.description-length', `${length.length} description(s) fall outside the ${NAVIGATOR_DESCRIPTION_MIN}-${NAVIGATOR_DESCRIPTION_MAX} characters Navigator accepts: its intent classifier rejects shorter descriptions at publish, and the AVA harness (ava-navigator) refuses longer ones.`, length);
  }
  if (longNames.length) {
    warn('navigator.name-length', `${longNames.length} name(s) are longer than ${NAVIGATOR_NAME_MAX} characters, which the AVA harness (ava-navigator) refuses.`, longNames);
  }
  if (reserved.length) {
    warn('navigator.reserved-name', `${reserved.length} name(s) collide with Agentic Ask for Intent's fixed outputs (failure, timeout, Max No Inputs, Max No Matches). Rename them.`, reserved);
  }
  if (person.length) {
    warn('navigator.person-request', `${person.length} intent(s) look like a request for a person. Navigator handles that request before classification and exits the flow, so such an intent only wins by accident; handle it in the entry flow's exit branch instead.`, person);
  }
  const byGroup = new Map();
  for (const entry of entries) {
    const group = entry.kind === 'category' ? entry.name : entry.group;
    const members = byGroup.get(group) || { category: null, intents: [] };
    if (entry.kind === 'category') members.category = entry;
    else members.intents.push(entry);
    byGroup.set(group, members);
  }
  for (const [group, members] of byGroup) {
    const owners = new Map();
    for (const entry of [members.category, ...members.intents].filter(Boolean)) {
      const key = bareText(entry.description);
      if (key) owners.set(key, [...(owners.get(key) || []), entry.label]);
    }
    for (const labels of owners.values()) {
      if (labels.length > 1 && members.category && labels.includes(members.category.label)) {
        warn('navigator.category-duplicate', `A category and its intents need distinct descriptions for Navigator; ${labels.length} entries of "${group}" share one (ignoring case and punctuation).`, labels);
      }
    }
    if (members.category && members.intents.length === 1) {
      warn('navigator.single-intent', `Category "${group}" holds a single intent, so Navigator has nothing to tell it apart from; a sibling is usually missing.`, [members.intents[0].label]);
    }
    if (1 + members.intents.length > NAVIGATOR_NODE_CEILING) {
      warn('navigator.node-ceiling', `Category "${group}" has ${members.intents.length} intents; a Navigator flow takes at most ${NAVIGATOR_NODE_CEILING} nodes (the category plus ${NAVIGATOR_NODE_CEILING - 1} intents).`, [group]);
    }
  }
}

/**
 * entries: [{ kind: 'category' | 'intent', label, name, description, group }]
 * (group: the category an intent belongs to). Returns warnings only.
 * options.navigator adds the Navigator rules (description and name lengths,
 * reserved names, requests for a person, category duplicates, node ceiling).
 */
function lintEntries(entries, options = {}) {
  const warnings = [];
  const warn = (rule, message, names) => warnings.push({ rule, message, ...(names ? { names: names.slice(0, 20) } : {}) });
  const thin = [];
  const nameOnly = [];
  for (const entry of entries) {
    const text = String(entry.description ?? '').trim();
    if (!text) continue;
    const descriptionWords = contentWords(text);
    const nameWords = contentWords(entry.name);
    if (normalizedText(text) === normalizedText(entry.name) || (descriptionWords.size && [...descriptionWords].every((word) => nameWords.has(word)))) {
      nameOnly.push(entry.label);
    } else if (words(text).length < MIN_WORDS || text.length < MIN_CHARACTERS) {
      thin.push(entry.label);
    }
  }
  if (nameOnly.length) {
    warn('description.name-only', `${nameOnly.length} description(s) only restate the name, so they give the classifier nothing to decide with. Say when to use the entry, what it covers, and how it differs from its closest neighbour.`, nameOnly);
  }
  if (thin.length) {
    warn('description.thin', `${thin.length} description(s) are shorter than ${MIN_WORDS} words or ${MIN_CHARACTERS} characters. State the customer goal, the variants it includes, and what it excludes.`, thin);
  }
  for (const kind of ['category', 'intent']) {
    const byText = new Map();
    for (const entry of entries.filter((item) => item.kind === kind)) {
      const key = normalizedText(entry.description);
      if (!key) continue;
      byText.set(key, [...(byText.get(key) || []), entry.label]);
    }
    for (const labels of byText.values()) {
      if (labels.length > 1) warn('description.duplicate', `${labels.length} ${kind === 'category' ? 'categories' : 'intents'} share the same description, so the classifier cannot tell them apart. Give each its own scope and boundary.`, labels);
    }
  }
  const phrases = new Map();
  for (const entry of entries.filter((item) => item.kind === 'intent')) {
    for (const phrase of new Set(quotedPhrases(entry.description))) phrases.set(phrase, [...(phrases.get(phrase) || []), entry.label]);
  }
  for (const [phrase, labels] of phrases) {
    if (labels.length > 1) warn('description.shared-example', `The example phrase "${phrase.slice(0, 80)}" appears in ${labels.length} intents; an utterance matching it has no single best intent. Keep each example in one intent.`, labels);
  }
  const groups = new Map();
  for (const entry of entries.filter((item) => item.kind === 'intent')) groups.set(entry.group, [...(groups.get(entry.group) || []), entry]);
  for (const members of groups.values()) {
    for (let left = 0; left < members.length; left += 1) {
      for (let right = left + 1; right < members.length; right += 1) {
        const a = members[left];
        const b = members[right];
        if (normalizedText(a.description) === normalizedText(b.description)) continue;
        const similarity = jaccard(contentWords(a.description), contentWords(b.description));
        if (similarity >= SIMILAR_SIBLINGS) {
          warn('description.similar', `"${a.name}" and "${b.name}" have nearly the same description (${Math.round(similarity * 100)}% shared words). Spell out the boundary between them.`, [a.label, b.label]);
        }
      }
    }
  }
  if (options.navigator) lintNavigatorEntries(entries, warn);
  return warnings;
}

/** Warnings for a normalized desired state ({ categories: [{ name, description, intents }] }). */
function lintTaxonomyDescriptions(desired, options = {}) {
  const entries = [];
  for (const category of desired.categories || []) {
    entries.push({ kind: 'category', label: category.name, name: category.name, description: category.description, group: null });
    for (const intent of category.intents || []) {
      entries.push({ kind: 'intent', label: `${category.name} / ${intent.name}`, name: intent.name, description: intent.description, group: category.name });
    }
  }
  return lintEntries(entries, options);
}

module.exports = {
  MIN_CHARACTERS,
  MIN_WORDS,
  NAVIGATOR_DESCRIPTION_MAX,
  NAVIGATOR_DESCRIPTION_MIN,
  NAVIGATOR_NAME_MAX,
  NAVIGATOR_NODE_CEILING,
  SIMILAR_SIBLINGS,
  asksForPerson,
  contentWords,
  jaccard,
  lintEntries,
  lintTaxonomyDescriptions,
  quotedPhrases,
};
