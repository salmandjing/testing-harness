'use strict';

// The Genesys Cloud conversation custom attribute schema dialect: a JSON
// Schema draft-04 document whose properties name a Genesys core type through
// allOf/$ref instead of declaring a JSON type, and carry only the validation
// keywords that core type allows. Everything here is offline and pure.

const DRAFT_04 = 'http://json-schema.org/draft-04/schema#';
const MAX_SAFE = 9007199254740991;

// Captured from GET .../schemas/limits and .../schemas/coretypes (2026-10-14,
// eu_central_1). Online commands replace these with the org's live values.
const DEFAULT_LIMITS = Object.freeze({
  minFieldNameCharacters: 1,
  maxFieldNameCharacters: 100,
  minFieldTitleCharacters: 1,
  maxFieldTitleCharacters: 100,
  minFieldDescriptionCharacters: 0,
  maxFieldDescriptionCharacters: 200,
  minSchemaNameCharacters: 1,
  maxSchemaNameCharacters: 50,
  minSchemaDescriptionCharacters: 0,
  maxSchemaDescriptionCharacters: 200,
  maxNumberOfSchemasPerOrg: 50,
  maxNumberOfFieldsPerSchema: 50,
  maxNumberOfFieldsPerOrg: 2500,
});

// key: the #/definitions/<key> name and the coretypes/{coreTypeName} path key.
// bounds: keyword -> [lowest allowed, highest allowed] for the keyword's value.
const DEFAULT_CORE_TYPES = Object.freeze({
  string: { title: 'String', jsonType: 'string', bounds: { minLength: [0, 1000], maxLength: [1, 1000] } },
  enum: { title: 'Enum', jsonType: 'string', keywords: ['enum', '_enumProperties'], count: [1, 50], item: { minLength: [1, 100], maxLength: [1, 100] } },
  date: { title: 'Date', jsonType: 'string', bounds: {} },
  datetime: { title: 'Date Time', jsonType: 'string', bounds: {} },
  integer: { title: 'Integer', jsonType: 'integer', bounds: { minimum: [-MAX_SAFE, MAX_SAFE], maximum: [-MAX_SAFE, MAX_SAFE] } },
  number: { title: 'Number', jsonType: 'number', bounds: { minimum: [-MAX_SAFE, MAX_SAFE], maximum: [-MAX_SAFE, MAX_SAFE] } },
  boolean: { title: 'Boolean', jsonType: 'boolean', bounds: {} },
  list: { title: 'List', jsonType: 'array', keywords: ['items', 'uniqueItems'], bounds: { minItems: [0, 100], maxItems: [1, 100] }, item: { minLength: [1, 100], maxLength: [1, 100] } },
  currency: { title: 'Currency', jsonType: 'object', bounds: {} },
});

const WRAPPER_KEYS = new Set(['jsonSchema', 'enabled', 'id', 'version', 'name', 'dateCreated', 'createdBy', 'selfUri', 'appliesTo', 'x-gc-export']);
const DOCUMENT_KEYS = new Set(['$schema', 'title', 'description', 'required', 'properties']);
const FIELD_BASE_KEYS = new Set(['allOf', 'title', 'description']);

function isPlainObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function coreTypeKey(entity) {
  const fromUri = String(entity?.selfUri || '').split('/').pop();
  if (fromUri && fromUri !== 'coretypes') return fromUri;
  return String(entity?.name || '').toLowerCase().replace(/\s+/g, '');
}

function pair(limits) {
  return limits && Number.isFinite(limits.min) && Number.isFinite(limits.max) ? [limits.min, limits.max] : null;
}

/** Convert a live GET .../coretypes listing into the rule table used by the linter. */
function coreTypeRulesFrom(listing) {
  const rules = {};
  for (const entity of listing?.entities || []) {
    if (entity.current === false) continue;
    const key = coreTypeKey(entity);
    const fallback = DEFAULT_CORE_TYPES[key] || {};
    const fields = entity.validationFields || [];
    const limits = entity.validationLimits || {};
    const rule = { title: entity.name, jsonType: [].concat(entity.schema?.type || fallback.jsonType)[0], bounds: {} };
    if (key === 'enum') {
      rule.keywords = fields.length ? fields : fallback.keywords;
      const minItems = pair(limits.minItems);
      const maxItems = pair(limits.maxItems);
      rule.count = [Math.max(1, minItems ? minItems[0] : 1), maxItems ? maxItems[1] : 50];
    } else {
      const keywords = [];
      for (const field of fields) {
        const bounds = pair(limits[field]);
        if (bounds) rule.bounds[field] = bounds;
        else keywords.push(field);
      }
      if (keywords.length) rule.keywords = keywords;
    }
    const itemLimits = entity.itemValidationLimits;
    if (itemLimits) rule.item = { minLength: pair(itemLimits.minLength) || [1, 100], maxLength: pair(itemLimits.maxLength) || [1, 100] };
    rules[key] = rule;
  }
  return Object.keys(rules).length ? rules : { ...DEFAULT_CORE_TYPES };
}

/**
 * Accept the shapes people actually have: the bare JSON schema the POST takes,
 * the { enabled, jsonSchema } wrapper the PUT and GET use, a gc-create-memory-
 * functions asset ({ name, enabled, jsonSchema }), or an export from this CLI.
 * Server-expanded core type definitions are dropped; the server re-adds them.
 */
function normalizeDocument(input) {
  if (!isPlainObject(input)) throw new Error('Schema file must be a JSON object.');
  const notes = [];
  let document;
  let enabled;
  let shape;
  if (isPlainObject(input.jsonSchema)) {
    shape = 'wrapped';
    const unknown = Object.keys(input).filter((key) => !WRAPPER_KEYS.has(key));
    if (unknown.length) throw new Error(`Unknown top-level key(s) next to jsonSchema: ${unknown.join(', ')}.`);
    if (input.enabled !== undefined && typeof input.enabled !== 'boolean') throw new Error('enabled must be true or false.');
    enabled = input.enabled;
    document = JSON.parse(JSON.stringify(input.jsonSchema));
    if (input.name !== undefined && input.name !== document.title) notes.push(`Ignored wrapper name "${input.name}"; the schema is named by jsonSchema.title.`);
  } else {
    shape = 'bare';
    document = JSON.parse(JSON.stringify(input));
  }
  if (document.definitions !== undefined) {
    delete document.definitions;
    notes.push('Dropped the server-expanded definitions block; Genesys adds it back.');
  }
  if (document.$schema === undefined) {
    document.$schema = DRAFT_04;
    notes.push('Added $schema (draft-04).');
  }
  return { jsonSchema: document, enabled, shape, notes };
}

function textLength(value) {
  return typeof value === 'string' ? [...value].length : 0;
}

function checkLength(report, rule, where, value, min, max, label) {
  if (value === undefined) {
    if (min > 0) report.error(rule, where, `${label} is required.`);
    return;
  }
  if (typeof value !== 'string') {
    report.error(rule, where, `${label} must be a string.`);
    return;
  }
  const length = textLength(value);
  if (length < min || length > max) report.error(rule, where, `${label} must be ${min}-${max} characters (has ${length}).`);
}

function checkBound(report, where, keyword, value, bounds, integer) {
  if (typeof value !== 'number' || !Number.isFinite(value) || (integer && !Number.isInteger(value))) {
    report.error('field.constraint', `${where}.${keyword}`, `${keyword} must be ${integer ? 'an integer' : 'a number'}.`);
    return;
  }
  if (bounds && (value < bounds[0] || value > bounds[1])) {
    report.error('field.constraint', `${where}.${keyword}`, `${keyword} must be between ${bounds[0]} and ${bounds[1]} (is ${value}).`);
  }
}

function checkOrder(report, where, field, low, high) {
  if (typeof field[low] === 'number' && typeof field[high] === 'number' && field[low] > field[high]) {
    report.error('field.constraint', where, `${low} (${field[low]}) is greater than ${high} (${field[high]}).`);
  }
}

function fieldCoreType(field) {
  if (!Array.isArray(field?.allOf) || field.allOf.length !== 1) return null;
  const ref = field.allOf[0]?.$ref;
  const match = typeof ref === 'string' && ref.match(/^#\/definitions\/([A-Za-z0-9_-]+)$/);
  return match ? match[1] : null;
}

// Documented by Genesys (CA Schema Management, 2026-11): enum values hold
// letters, digits and spaces only. Not verified live, so the linter warns.
const ENUM_VALUE_CHARACTERS = /^[A-Za-z0-9 ]+$/;

function lintEnum(report, where, field, rule) {
  const values = field.enum;
  if (!Array.isArray(values) || !values.length) {
    report.error('field.enum', `${where}.enum`, 'An enum field needs a non-empty enum array of strings.');
    return;
  }
  const [minCount, maxCount] = rule.count || [1, 50];
  if (values.length < minCount || values.length > maxCount) report.error('field.enum', `${where}.enum`, `enum must have ${minCount}-${maxCount} values (has ${values.length}).`);
  const seen = new Set();
  const item = rule.item || { minLength: [1, 100], maxLength: [1, 100] };
  values.forEach((value, index) => {
    if (typeof value !== 'string') {
      report.error('field.enum', `${where}.enum[${index}]`, 'enum values must be strings.');
      return;
    }
    if (seen.has(value)) report.error('field.enum', `${where}.enum[${index}]`, `Duplicate enum value "${value}".`);
    seen.add(value);
    const length = textLength(value);
    if (length < item.minLength[0] || length > item.maxLength[1]) report.error('field.enum', `${where}.enum[${index}]`, `enum values must be ${item.minLength[0]}-${item.maxLength[1]} characters.`);
    if (length && !ENUM_VALUE_CHARACTERS.test(value)) report.warn('field.enum-value', `${where}.enum[${index}]`, `"${value}": Genesys documents that enum values hold letters, digits and spaces only (no "_", "-", "%", "+" or accented letters). Use camelCase, for example "${value.replace(/[^A-Za-z0-9]+(.)?/g, (match, next) => (next ? next.toUpperCase() : ''))}".`);
  });
  const labels = field._enumProperties;
  if (labels === undefined) {
    report.warn('field.enum-labels', where, 'No _enumProperties: the admin UI shows raw enum values instead of titles.');
    return;
  }
  if (!isPlainObject(labels)) {
    report.error('field.enum-labels', `${where}._enumProperties`, '_enumProperties must map each enum value to { "title": "..." }.');
    return;
  }
  const titles = new Map();
  for (const [value, label] of Object.entries(labels)) {
    if (!seen.has(value)) report.error('field.enum-labels', `${where}._enumProperties.${value}`, `"${value}" is not one of the enum values.`);
    else if (!isPlainObject(label) || typeof label.title !== 'string' || !label.title.trim()) report.error('field.enum-labels', `${where}._enumProperties.${value}`, 'Each enum label needs a non-empty title.');
    else if (titles.has(label.title.trim().toLowerCase())) report.warn('field.enum-labels', `${where}._enumProperties.${value}`, `"${value}" has the same title as "${titles.get(label.title.trim().toLowerCase())}"; Genesys documents that enum titles must be unique.`);
    else titles.set(label.title.trim().toLowerCase(), value);
  }
  const missing = [...seen].filter((value) => !Object.prototype.hasOwnProperty.call(labels, value));
  if (missing.length) report.warn('field.enum-labels', `${where}._enumProperties`, `No title for: ${missing.join(', ')}.`);
}

// Documented shape (CA Schema Management, 2026-11): amount takes _minValue and
// _maxValue as decimal strings (an amount is a string of at most 17 characters),
// currencyType takes minLength and maxLength between 3 and 5 (ISO-4217 codes).
const CURRENCY_PARTS = {
  amount: { _minValue: 'decimal', _maxValue: 'decimal' },
  currencyType: { minLength: [3, 5], maxLength: [3, 5] },
};
const DECIMAL_STRING = /^-?\d+(\.\d+)?$/;
const MAX_AMOUNT_CHARACTERS = 17;

function lintCurrency(report, where, field) {
  if (field.properties === undefined) return;
  if (!isPlainObject(field.properties)) {
    report.warn('field.currency', `${where}.properties`, 'Currency limits go in properties: { amount: { _minValue, _maxValue }, currencyType: { minLength, maxLength } }.');
    return;
  }
  for (const [part, limits] of Object.entries(field.properties)) {
    const allowed = CURRENCY_PARTS[part];
    const at = `${where}.properties.${part}`;
    if (!allowed) {
      report.warn('field.currency', at, `Currency fields have only amount and currencyType parts, not "${part}".`);
      continue;
    }
    if (!isPlainObject(limits)) {
      report.warn('field.currency', at, `${part} must be an object with ${Object.keys(allowed).join(' and ')}.`);
      continue;
    }
    for (const [keyword, value] of Object.entries(limits)) {
      const bounds = allowed[keyword];
      if (!bounds) report.warn('field.currency', `${at}.${keyword}`, `${part} takes only ${Object.keys(allowed).join(' and ')}, not ${keyword}.`);
      else if (bounds === 'decimal' && (typeof value !== 'string' || !DECIMAL_STRING.test(value) || value.length > MAX_AMOUNT_CHARACTERS)) report.warn('field.currency', `${at}.${keyword}`, `${keyword} is a decimal number written as a string of at most ${MAX_AMOUNT_CHARACTERS} characters, for example "10000".`);
      else if (Array.isArray(bounds) && (!Number.isInteger(value) || value < bounds[0] || value > bounds[1])) report.warn('field.currency', `${at}.${keyword}`, `${keyword} must be an integer between ${bounds[0]} and ${bounds[1]}.`);
    }
    const low = part === 'amount' ? Number(limits._minValue) : limits.minLength;
    const high = part === 'amount' ? Number(limits._maxValue) : limits.maxLength;
    if (Number.isFinite(low) && Number.isFinite(high) && low > high) report.error('field.constraint', at, `${part}: the minimum (${low}) is greater than the maximum (${high}).`);
  }
}

function lintList(report, where, field, rule) {
  if (field.items !== undefined) {
    if (!isPlainObject(field.items)) {
      report.error('field.list', `${where}.items`, 'items must be an object with minLength/maxLength.');
    } else {
      const item = rule.item || { minLength: [1, 100], maxLength: [1, 100] };
      for (const [key, value] of Object.entries(field.items)) {
        if (!['minLength', 'maxLength'].includes(key)) report.error('field.list', `${where}.items.${key}`, `List items only take minLength and maxLength, not ${key}.`);
        else checkBound(report, `${where}.items`, key, value, item[key], true);
      }
      checkOrder(report, `${where}.items`, field.items, 'minLength', 'maxLength');
    }
  }
  if (field.uniqueItems !== undefined && typeof field.uniqueItems !== 'boolean') report.error('field.list', `${where}.uniqueItems`, 'uniqueItems must be true or false.');
}

function lintField(report, name, field, rules, limits) {
  const where = `properties.${name}`;
  checkLength(report, 'field.name', where, name, limits.minFieldNameCharacters, limits.maxFieldNameCharacters, 'Field name');
  if (!/^[A-Za-z][A-Za-z0-9_]*$/.test(name)) report.warn('field.name-style', where, 'Field names are safest as letters, digits and underscores starting with a letter (they become attribute keys in flows and search).');
  if (!isPlainObject(field)) {
    report.error('field.shape', where, 'Each property must be an object.');
    return;
  }
  if (field.type !== undefined) {
    report.error('field.type', `${where}.type`, 'Do not declare type: name a core type with "allOf": [{ "$ref": "#/definitions/<core type>" }].');
  }
  const key = fieldCoreType(field);
  if (!key) {
    report.error('field.core-type', `${where}.allOf`, 'Each property needs exactly one "allOf": [{ "$ref": "#/definitions/<core type>" }].');
    return;
  }
  const rule = rules[key];
  if (!rule) {
    report.error('field.core-type', `${where}.allOf`, `Unknown core type "${key}". Known: ${Object.keys(rules).join(', ')}.`);
    return;
  }
  checkLength(report, 'field.title', `${where}.title`, field.title, limits.minFieldTitleCharacters, limits.maxFieldTitleCharacters, 'Field title');
  if (field.description !== undefined) checkLength(report, 'field.description', `${where}.description`, field.description, limits.minFieldDescriptionCharacters, limits.maxFieldDescriptionCharacters, 'Field description');
  const allowed = new Set([...FIELD_BASE_KEYS, ...Object.keys(rule.bounds || {}), ...(rule.keywords || [])]);
  for (const keyword of Object.keys(field)) {
    if (keyword === 'type') continue;
    if (!allowed.has(keyword) && !(key === 'currency' && keyword === 'properties')) {
      report.error('field.unknown-key', `${where}.${keyword}`, `${rule.title} fields do not take "${keyword}". Allowed: ${[...allowed].filter((item) => !FIELD_BASE_KEYS.has(item)).join(', ') || 'no validation keywords'}.`);
    }
  }
  for (const [keyword, bounds] of Object.entries(rule.bounds || {})) {
    if (field[keyword] !== undefined) checkBound(report, where, keyword, field[keyword], bounds, key !== 'number');
  }
  checkOrder(report, where, field, 'minLength', 'maxLength');
  checkOrder(report, where, field, 'minimum', 'maximum');
  checkOrder(report, where, field, 'minItems', 'maxItems');
  if (key === 'string' && (field.minLength === undefined || field.maxLength === undefined)) {
    report.warn('field.string-bounds', where, `Genesys documents that string fields need both minLength and maxLength; set ${['minLength', 'maxLength'].filter((keyword) => field[keyword] === undefined).join(' and ')}.`);
  }
  if (key === 'enum') lintEnum(report, where, field, rule);
  if (key === 'list') lintList(report, where, field, rule);
  if (key === 'currency') lintCurrency(report, where, field);
}

function createReport() {
  const errors = [];
  const warnings = [];
  return {
    errors,
    warnings,
    error(rule, where, message) { errors.push({ rule, path: where, message }); },
    warn(rule, where, message) { warnings.push({ rule, path: where, message }); },
  };
}

/**
 * Lint a normalized jsonSchema. context.others: the org's other schemas (live)
 * for title uniqueness and org-wide counts; context.creating: a new schema.
 */
function lintSchemaDocument(jsonSchema, context = {}) {
  const limits = { ...DEFAULT_LIMITS, ...(context.limits || {}) };
  const rules = context.coreTypes || DEFAULT_CORE_TYPES;
  const report = createReport();
  if (!isPlainObject(jsonSchema)) {
    report.error('schema.shape', '(root)', 'The schema must be a JSON object.');
    return { errors: report.errors, warnings: report.warnings };
  }
  if (jsonSchema.$schema !== DRAFT_04) report.error('schema.dialect', '$schema', `$schema must be "${DRAFT_04}".`);
  for (const key of Object.keys(jsonSchema)) {
    if (!DOCUMENT_KEYS.has(key)) report.error('schema.unknown-key', key, `Conversation schemas only take ${[...DOCUMENT_KEYS].join(', ')}; "${key}" is not supported.`);
  }
  checkLength(report, 'schema.title', 'title', jsonSchema.title, Math.max(1, limits.minSchemaNameCharacters), limits.maxSchemaNameCharacters, 'Schema title');
  if (jsonSchema.description !== undefined) checkLength(report, 'schema.description', 'description', jsonSchema.description, limits.minSchemaDescriptionCharacters, limits.maxSchemaDescriptionCharacters, 'Schema description');
  const properties = jsonSchema.properties;
  if (!isPlainObject(properties) || !Object.keys(properties).length) {
    report.error('schema.properties', 'properties', 'The schema needs at least one property.');
  } else {
    const count = Object.keys(properties).length;
    if (count > limits.maxNumberOfFieldsPerSchema) report.error('schema.field-count', 'properties', `At most ${limits.maxNumberOfFieldsPerSchema} fields per schema (has ${count}).`);
    for (const [name, field] of Object.entries(properties)) lintField(report, name, field, rules, limits);
    const titles = new Map();
    for (const [name, field] of Object.entries(properties)) {
      const title = typeof field?.title === 'string' ? field.title.trim().toLowerCase() : '';
      if (!title) continue;
      if (titles.has(title)) report.warn('field.title-unique', `properties.${name}.title`, `"${name}" has the same title as "${titles.get(title)}"; Genesys documents that field titles must be unique within a schema.`);
      else titles.set(title, name);
    }
  }
  if (jsonSchema.required !== undefined) {
    if (!Array.isArray(jsonSchema.required)) {
      report.error('schema.required', 'required', 'required must be an array of property names.');
    } else {
      const seen = new Set();
      for (const name of jsonSchema.required) {
        if (typeof name !== 'string' || !isPlainObject(properties) || !properties[name]) report.error('schema.required', 'required', `"${name}" is not a property.`);
        if (seen.has(name)) report.error('schema.required', 'required', `"${name}" is listed twice.`);
        seen.add(name);
      }
    }
  }
  if (Array.isArray(context.others)) {
    const title = jsonSchema.title;
    const clash = context.others.find((other) => other.enabled !== false && other.jsonSchema?.title === title && other.id !== context.selfId);
    if (clash && context.enabled !== false) report.error('schema.title-unique', 'title', `An enabled schema is already titled "${title}" (${clash.id}). Titles must be unique across enabled schemas.`);
    if (context.creating && context.others.length >= limits.maxNumberOfSchemasPerOrg) {
      report.error('org.schema-count', '(org)', `The org already has ${context.others.length} schemas (limit ${limits.maxNumberOfSchemasPerOrg}, disabled ones count). Disable or delete one first.`);
    }
    const otherFields = context.others.filter((other) => other.id !== context.selfId).reduce((sum, other) => sum + Object.keys(other.jsonSchema?.properties || {}).length, 0);
    const mine = isPlainObject(properties) ? Object.keys(properties).length : 0;
    if (otherFields + mine > limits.maxNumberOfFieldsPerOrg) report.error('org.field-count', '(org)', `The org would have ${otherFields + mine} fields across schemas (limit ${limits.maxNumberOfFieldsPerOrg}).`);
  }
  return { errors: report.errors, warnings: report.warnings };
}

// Navigator fills its short-term memory record from the conversation, so what
// the customer says can end up in any field. Fields a flow or agent would trust
// (identity checks, entitlements, risk flags, routing priority) and secrets do
// not belong in a schema bound as short-term memory.
const FLAG_PREFIXES = new Set(['is', 'has', 'was', 'can', 'should', 'allow', 'allowed']);
const TRUST_WORD = /^(verif\w*|authent\w*|authori[sz]\w*|auth|vip|tier|priority|eligib\w*|approv\w*|consent\w*|fraud\w*|risk\w*|block\w*|kyc|aml|entitle\w*|trust\w*|whitelist\w*|allowlist\w*)$/;
const SECRET_WORD = /^(password\w*|passcode\w*|passwd|pin|otp|cvv\d*|cvc\d*|pan|ssn|secret\w*|iban)$/;
const DECISION_VALUES = new Set(['approved', 'authenticated', 'authorized', 'authorised', 'verified', 'eligible', 'ineligible', 'vip', 'fraud', 'fraudulent', 'blocked', 'denied', 'rejected', 'escalated', 'transferred', 'resolved']);
// An agent Navigator routes to does not receive the customer's words, only the
// memory fields it reads, so one field has to carry the current request.
const REQUEST_WORD = /^(requests?|requested|reason|needs?|asks?|asking|query|queries|enquir\w*|inquir\w*|utterances?)$/;

function nameWords(name) {
  return String(name).replace(/([a-z0-9])([A-Z])/g, '$1 $2').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
}

/**
 * Review a schema for use as Navigator short-term memory: required fields
 * (errors: Navigator fills the record a little at a time), and fields a
 * customer could set that a flow might trust, secret-like names, missing
 * descriptions and no field for the customer's current request (warnings).
 */
function navigatorMemoryReview(jsonSchema) {
  const report = createReport();
  const properties = isPlainObject(jsonSchema?.properties) ? jsonSchema.properties : {};
  const required = Array.isArray(jsonSchema?.required) ? jsonSchema.required.filter((name) => properties[name]) : [];
  if (required.length) {
    report.error('navigator.required', 'required', `Navigator fills the memory record a little at a time, so every attribute must be optional. Remove ${required.join(', ')} from required.`);
  }
  const holdsRequest = Object.entries(properties).some(([name, field]) => isPlainObject(field) && fieldCoreType(field) === 'string' && nameWords(name).some((word) => REQUEST_WORD.test(word)));
  if (!holdsRequest) {
    report.warn('navigator.request-field', 'properties', 'No string field holds what the customer is asking for or telling us right now. An agentic virtual agent that Navigator routes to does not receive the customer\'s words, only the memory fields it reads, so a request that fits no field (a follow-up, news about an earlier matter) reaches it as nothing: it opens blind, or answers from older context it was given. Add an optional string field such as customer_request ("What the customer is asking for or telling us right now, in their own words, including news about an earlier matter"), and bind it to every AVA\'s Start Context.');
  }
  for (const [name, field] of Object.entries(properties)) {
    if (!isPlainObject(field)) continue;
    const where = `properties.${name}`;
    const words = nameWords(name);
    const titleWords = nameWords(field.title || '');
    const coreType = fieldCoreType(field);
    const trustWords = [...words, ...titleWords].filter((word) => TRUST_WORD.test(word));
    const reasons = [];
    if (trustWords.length) reasons.push(`its name suggests a check or entitlement (${[...new Set(trustWords)].join(', ')})`);
    if (coreType === 'boolean' || FLAG_PREFIXES.has(words[0])) reasons.push(coreType === 'boolean' ? 'it is a boolean flag' : `it reads as a flag (${words[0]}_...)`);
    const decisions = (Array.isArray(field.enum) ? field.enum : []).filter((value) => DECISION_VALUES.has(String(value).toLowerCase()));
    if (decisions.length) reasons.push(`its values record decisions (${decisions.join(', ')})`);
    if (reasons.length) {
      report.warn('navigator.overwrite-risk', where, `"${name}": ${reasons.join('; ')}. Navigator fills this record from the conversation, so a customer saying "I'm already verified" can set it. Never let a flow or agent skip a check, grant access or raise priority on it; keep flow-owned facts in a separate schema that only the flow writes (Update Conversation Attribute), or rename the field to say the value is customer-stated.`);
    }
    if (words.some((word) => SECRET_WORD.test(word)) || (words.includes('card') && words.includes('number'))) {
      report.warn('navigator.secret-like', where, `"${name}" looks like it could hold a secret or payment data. Navigator memory is passed to every agent it calls and is readable through the records API; keep PINs, passwords, OTPs and card data out of it and collect them in a secure flow.`);
    }
    if (typeof field.description !== 'string' || !field.description.trim()) {
      report.warn('navigator.description', `${where}.description`, `"${name}" has no description. A model filling memory from the conversation only has the field's name, title and description to go on; say what belongs in it and in what form.`);
    }
  }
  return { errors: report.errors, warnings: report.warnings };
}

// An agentic virtual agent property reads a field (InputData, Start Context in
// AI Studio) or writes one (OutputData, End Context) through a
// CustomConversationAttributes target. The AVA harness 1.7.0 (ava-navigator,
// cca-ava-binding) binds only these core types and refuses a schema with any
// required field outright.
const AVA_BINDABLE_TYPES = new Set(['string', 'boolean', 'integer', 'number']);

/**
 * Review a schema for binding fields to AVA input and output properties:
 * required fields (errors: the whole schema is refused), and fields of core
 * types an AVA can never read or write (warnings).
 */
function avaBindingReview(jsonSchema) {
  const report = createReport();
  const properties = isPlainObject(jsonSchema?.properties) ? jsonSchema.properties : {};
  const required = Array.isArray(jsonSchema?.required) ? jsonSchema.required.filter((name) => properties[name]) : [];
  if (required.length) {
    report.error('ava.required', 'required', `A schema with a required field cannot be bound to any AVA property, not only that field. Remove ${required.join(', ')} from required.`);
  }
  for (const [name, field] of Object.entries(properties)) {
    if (!isPlainObject(field)) continue;
    const coreType = fieldCoreType(field);
    if (coreType && !AVA_BINDABLE_TYPES.has(coreType)) {
      const detail = coreType === 'date' ? 'an AVA can never read or write a date field' : `AVA properties bind only string, boolean, integer and number fields`;
      report.warn('ava.unbindable-type', `properties.${name}`, `"${name}" is ${coreType}: ${detail}. Use another type for a field an AVA reads or writes, or keep this one for flows only.`);
    }
  }
  return { errors: report.errors, warnings: report.warnings };
}

// Keyword, narrowing direction, and the PUT error code Genesys returns for it (null: not yet observed).
const NARROWING = [
  ['maxLength', 'decreased', 'new.maximum.value.invalid'], ['minLength', 'increased', 'new.minimum.value.invalid'],
  ['maxItems', 'decreased', null], ['minItems', 'increased', null],
  ['maximum', 'decreased', 'new.maximum.value.invalid'], ['minimum', 'increased', 'new.minimum.value.invalid'],
];

const SERVER_REJECTS_ADVICE = 'Existing fields can only be widened: add a new optional field, or create a new schema.';

/**
 * Compare the live schema with a desired one and classify every change.
 * errors: changes Genesys refuses on an existing schema (PUT returns 400
 * dynamic.schema.incompatible.json.schema.update), so they are never sent.
 * breaking: changes Genesys accepts that can still break records, flows or searches.
 */
function compareSchemas(current, desired) {
  const before = current?.properties || {};
  const after = desired?.properties || {};
  const requiredBefore = new Set(current?.required || []);
  const requiredAfter = new Set(desired?.required || []);
  const result = { added: [], removed: [], changed: [], requiredAdded: [], requiredRemoved: [], renamed: null, descriptionChanged: false, breaking: [], errors: [] };
  const rejects = (where, message, serverCode) => result.errors.push({ rule: 'update.server-rejects', path: where, serverCode, message: `${message} ${SERVER_REJECTS_ADVICE}` });
  for (const name of Object.keys(after)) {
    if (!before[name]) {
      result.added.push(name);
      if (requiredAfter.has(name)) result.errors.push({ rule: 'update.required-new-field', path: `required`, serverCode: 'new.field.cannot.be.required', message: `"${name}" is new: fields added after a schema is created must be optional.` });
      continue;
    }
    if (JSON.stringify(before[name]) === JSON.stringify(after[name])) continue;
    const changes = [];
    const typeBefore = fieldCoreType(before[name]);
    const typeAfter = fieldCoreType(after[name]);
    if (typeBefore !== typeAfter) {
      changes.push(`core type ${typeBefore} -> ${typeAfter}`);
      rejects(`properties.${name}`, `"${name}": the core type cannot change (${typeBefore} -> ${typeAfter}).`, 'invalid.new.value');
    }
    for (const [keyword, direction, serverCode] of NARROWING) {
      const was = before[name][keyword];
      const now = after[name][keyword];
      if (was === now) continue;
      changes.push(`${keyword} ${was ?? '-'} -> ${now ?? '-'}`);
      if (typeof now !== 'number') continue;
      if (typeof was === 'number' && (direction === 'decreased' ? now < was : now > was) && serverCode) {
        rejects(`properties.${name}.${keyword}`, `"${name}": ${keyword} cannot be ${direction} (${was} -> ${now}).`, serverCode);
      } else if (was === undefined || (direction === 'decreased' ? now < was : now > was)) {
        result.breaking.push(`${name}: ${keyword} ${direction} (${was ?? 'unset'} -> ${now}); existing records may no longer validate, and Genesys may refuse it`);
      }
    }
    const enumBefore = before[name].enum || [];
    const enumAfter = new Set(after[name].enum || []);
    const droppedValues = enumBefore.filter((value) => !enumAfter.has(value));
    if (droppedValues.length) {
      changes.push(`enum values removed: ${droppedValues.join(', ')}`);
      rejects(`properties.${name}.enum`, `"${name}": enum values cannot be removed (${droppedValues.join(', ')}).`, 'enum.value.cannot.be.removed');
    }
    for (const [keyword, direction] of [['maxLength', 'decreased'], ['minLength', 'increased']]) {
      const was = before[name].items?.[keyword];
      const now = after[name].items?.[keyword];
      if (typeof now === 'number' && (typeof was !== 'number' || (direction === 'decreased' ? now < was : now > was))) {
        result.breaking.push(`${name}: items.${keyword} ${direction} (${was ?? 'unset'} -> ${now}); existing list items may no longer validate, and Genesys may refuse it`);
      }
    }
    if (before[name].uniqueItems !== true && after[name].uniqueItems === true) {
      result.breaking.push(`${name}: uniqueItems turned on; Genesys documents that uniqueItems can only change from true to false, so it may refuse it`);
    }
    for (const [part, keyword, direction] of CURRENCY_NARROWING) {
      const wasRaw = before[name].properties?.[part]?.[keyword];
      const nowRaw = after[name].properties?.[part]?.[keyword];
      const was = wasRaw === undefined ? undefined : Number(wasRaw);
      const now = nowRaw === undefined ? undefined : Number(nowRaw);
      if (!Number.isFinite(now) || was === now) continue;
      if (was === undefined || (Number.isFinite(was) && (direction === 'decreased' ? now < was : now > was))) {
        result.breaking.push(`${name}: ${part}.${keyword} ${direction} (${wasRaw ?? 'unset'} -> ${nowRaw}); existing records may no longer validate, and Genesys may refuse it`);
      }
    }
    const addedValues = [...enumAfter].filter((value) => !enumBefore.includes(value));
    if (addedValues.length) changes.push(`enum values added: ${addedValues.join(', ')}`);
    const reported = new Set(['allOf', 'enum', ...NARROWING.map(([keyword]) => keyword)]);
    for (const keyword of new Set([...Object.keys(before[name]), ...Object.keys(after[name])])) {
      if (reported.has(keyword)) continue;
      if (JSON.stringify(before[name][keyword]) !== JSON.stringify(after[name][keyword])) changes.push(keyword);
    }
    if (JSON.stringify(enumBefore) !== JSON.stringify(after[name].enum || []) && !droppedValues.length && !addedValues.length) changes.push('enum order');
    result.changed.push({ field: name, changes });
  }
  for (const name of Object.keys(before)) {
    if (!after[name]) {
      result.removed.push(name);
      rejects(`properties.${name}`, `"${name}": fields cannot be removed from a schema.`, 'cannot.remove.property');
    }
  }
  for (const name of requiredAfter) {
    if (!requiredBefore.has(name) && before[name]) {
      result.requiredAdded.push(name);
      result.breaking.push(`${name}: became required; existing records without it no longer validate`);
    }
  }
  for (const name of requiredBefore) if (!requiredAfter.has(name)) result.requiredRemoved.push(name);
  if ((current?.title ?? null) !== (desired?.title ?? null)) result.renamed = { from: current?.title ?? null, to: desired?.title ?? null };
  result.descriptionChanged = (current?.description ?? null) !== (desired?.description ?? null);
  result.identical = !result.added.length && !result.removed.length && !result.changed.length
    && !result.requiredAdded.length && !result.requiredRemoved.length && !result.renamed && !result.descriptionChanged;
  return result;
}

const CURRENCY_NARROWING = [
  ['amount', '_minValue', 'increased'],
  ['amount', '_maxValue', 'decreased'],
  ['currencyType', 'minLength', 'increased'],
  ['currencyType', 'maxLength', 'decreased'],
];

function fieldConstraints(field) {
  const output = {};
  for (const key of ['minLength', 'maxLength', 'minimum', 'maximum', 'minItems', 'maxItems', 'uniqueItems']) {
    if (field?.[key] !== undefined) output[key] = field[key];
  }
  if (field?.items) output.items = field.items;
  if (field?.properties) output.properties = field.properties;
  if (Array.isArray(field?.enum)) output.enum = field.enum;
  return output;
}

function fieldTable(jsonSchema) {
  const required = new Set(jsonSchema?.required || []);
  return Object.entries(jsonSchema?.properties || {}).map(([name, field]) => ({
    name,
    coreType: fieldCoreType(field),
    title: field?.title ?? null,
    required: required.has(name),
    constraints: fieldConstraints(field),
  }));
}

function summarizeSchema(entity) {
  const jsonSchema = entity?.jsonSchema || {};
  return {
    id: entity?.id ?? null,
    title: jsonSchema.title ?? null,
    version: entity?.version ?? null,
    enabled: entity?.enabled ?? null,
    fields: Object.keys(jsonSchema.properties || {}).length,
    required: jsonSchema.required || [],
    description: jsonSchema.description ?? null,
    dateCreated: entity?.dateCreated ?? null,
  };
}

/** Portable form for promotion between orgs: no ids, no server-expanded definitions. */
function exportDocument(entity, provenance = {}) {
  const { jsonSchema } = normalizeDocument({ jsonSchema: entity.jsonSchema });
  return {
    enabled: entity.enabled !== false,
    jsonSchema,
    'x-gc-export': { schemaId: entity.id, version: entity.version, ...provenance },
  };
}

function humanTitle(name) {
  const words = String(name).replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/[_-]+/g, ' ').trim().toLowerCase();
  return words ? words[0].toUpperCase() + words.slice(1) : name;
}

const SCAFFOLD_DEFAULTS = {
  string: { minLength: 0, maxLength: 100 },
  enum: {},
  date: {},
  datetime: {},
  integer: {},
  number: {},
  boolean: {},
  list: { items: { minLength: 1, maxLength: 100 }, minItems: 0, maxItems: 20, uniqueItems: true },
  currency: {},
};

/**
 * Parse "name:coretype[:Title][:key=value...]" into [name, property]. Enum
 * values come as values=a|b|c; numeric keywords are parsed as numbers.
 */
function scaffoldField(spec, rules = DEFAULT_CORE_TYPES) {
  const parts = String(spec).split(':');
  const [name, type] = parts;
  if (!name || !type) throw new Error(`--field "${spec}" must look like name:coretype[:Title][:key=value].`);
  if (!rules[type]) throw new Error(`--field "${spec}": unknown core type "${type}". Known: ${Object.keys(rules).join(', ')}.`);
  let title = humanTitle(name);
  const field = { allOf: [{ $ref: `#/definitions/${type}` }], title, ...JSON.parse(JSON.stringify(SCAFFOLD_DEFAULTS[type] || {})) };
  for (const part of parts.slice(2)) {
    const separator = part.indexOf('=');
    if (separator === -1) {
      title = part;
      field.title = part;
      continue;
    }
    const key = part.slice(0, separator);
    const raw = part.slice(separator + 1);
    if (key === 'values') {
      const values = raw.split('|').map((item) => item.trim()).filter(Boolean);
      field.enum = values;
      field._enumProperties = Object.fromEntries(values.map((value) => [value, { title: humanTitle(value) }]));
    } else if (key === 'description') {
      field.description = raw;
    } else if (key === 'itemMaxLength' || key === 'itemMinLength') {
      field.items = { ...(field.items || {}), [key === 'itemMaxLength' ? 'maxLength' : 'minLength']: Number(raw) };
    } else if (key === 'uniqueItems') {
      field.uniqueItems = raw === 'true';
    } else if (/^-?\d+(\.\d+)?$/.test(raw)) {
      field[key] = Number(raw);
    } else {
      throw new Error(`--field "${spec}": ${key}=${raw} is not a number.`);
    }
  }
  if (type === 'enum' && !field.enum) throw new Error(`--field "${spec}": enum fields need values=a|b|c.`);
  return [name, field];
}

function describeValue(value) {
  if (value === null) return { type: 'null' };
  if (Array.isArray(value)) return { type: 'list', items: value.length };
  if (typeof value === 'string') return { type: 'string', length: [...value].length };
  if (typeof value === 'object') return { type: 'object', keys: Object.keys(value).length };
  return { type: typeof value };
}

/** Records hold customer data: by default only field names and value shapes leave the CLI. */
function maskRecord(record, showValues) {
  if (!isPlainObject(record) || showValues) return record;
  const masked = { ...record };
  if (isPlainObject(record.customAttributes)) {
    masked.customAttributes = Object.fromEntries(Object.entries(record.customAttributes).map(([key, value]) => [key, describeValue(value)]));
    masked.valuesMasked = true;
  }
  return masked;
}

module.exports = {
  AVA_BINDABLE_TYPES,
  DEFAULT_CORE_TYPES,
  DEFAULT_LIMITS,
  DRAFT_04,
  avaBindingReview,
  compareSchemas,
  coreTypeKey,
  coreTypeRulesFrom,
  exportDocument,
  fieldCoreType,
  fieldTable,
  humanTitle,
  lintSchemaDocument,
  maskRecord,
  navigatorMemoryReview,
  normalizeDocument,
  scaffoldField,
  summarizeSchema,
};
