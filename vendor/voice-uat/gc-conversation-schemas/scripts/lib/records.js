'use strict';

// Custom attribute records and record search. The limits are documented by
// Genesys (Conversation Attributes overview and Conversation Attribute Search,
// 2026-11). The record size limits are org defaults Genesys can raise, so they
// only warn.

const { UUID, isPlainObject, requireId } = require('./engine');
const { maskRecord } = require('./schema-dialect');

const RECORD_ID = /^[A-Za-z0-9_-]{1,50}$/;
const RECORD_KILOBYTES = 32;
const CONVERSATION_KILOBYTES = 64;
const SEARCH_PAGE_SIZE_DEFAULT = 25;
const SEARCH_PAGE_SIZE_MAX = 100;
const SEARCH_MAX_RESULTS = 10000;
const SEARCH_EXPAND = ['attributes', 'conversation'];
const RESERVED_FIELDS = ['attributeRecordId', 'conversationId', 'schemaId', 'updatedAt', 'divisionId'];
const SEARCH_FLAGS = ['schema', 'conversation', 'record', 'division', 'updated-after', 'updated-before', 'where', 'starts-with', 'range', 'date-range', 'has', 'expand', 'date-format'];
const DATE_FORMATS = [
  [/^\d{4}-\d{2}-\d{2}$/, 'yyyy-MM-dd'],
  [/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/, "yyyy-MM-dd'T'HH:mm:ssX"],
  [/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/, "yyyy-MM-dd'T'HH:mm:ss.SSSX"],
];

// ---- record writes ------------------------------------------------------------

function checkRecordIds(records, label) {
  const seen = new Set();
  records.forEach((record, index) => {
    const where = records.length > 1 ? `${label}[${index}]` : label;
    const id = record?.id;
    if (typeof id !== 'string' || !RECORD_ID.test(id)) {
      throw new Error(`${where}: the record id must be 1-50 letters, digits, hyphens or underscores (Genesys rule); replace any placeholder.`);
    }
    if (seen.has(id)) throw new Error(`${where}: record id "${id}" appears twice; ids are unique within a conversation.`);
    seen.add(id);
  });
}

function recordSizeWarnings(records) {
  const warnings = [];
  let total = 0;
  records.forEach((record, index) => {
    const bytes = Buffer.byteLength(JSON.stringify(record?.customAttributes ?? {}), 'utf8');
    total += bytes;
    if (bytes > RECORD_KILOBYTES * 1024) {
      warnings.push(`Record ${record?.id ?? index} holds about ${Math.ceil(bytes / 1024)} KB of attributes; Genesys documents a default limit of ${RECORD_KILOBYTES} KB per record.`);
    }
  });
  if (records.length > 1 && total > CONVERSATION_KILOBYTES * 1024) {
    warnings.push(`These records hold about ${Math.ceil(total / 1024)} KB together; Genesys documents a default limit of ${CONVERSATION_KILOBYTES} KB per conversation, including records already stored.`);
  }
  return warnings;
}

// Bulk PUT and PATCH answer 200 even when records fail; each record carries its
// own statusCode. The per-record attributes are dropped: they are customer data.
function summarizeBulkResponse(response) {
  if (!isPlainObject(response?.results)) return null;
  const results = Object.entries(response.results).map(([id, item]) => ({
    id,
    statusCode: item?.statusCode ?? null,
    ...(item?.errorMessage ? { errorMessage: item.errorMessage } : {}),
  }));
  const failed = results.filter((item) => !(item.statusCode >= 200 && item.statusCode < 300)).length;
  return { succeeded: results.length - failed, failed, results };
}

// ---- record search --------------------------------------------------------------

function splitAssignment(item, flag, shape) {
  const text = String(item);
  const separator = text.indexOf('=');
  if (separator <= 0) throw new Error(`${flag} takes ${shape}.`);
  return [text.slice(0, separator).trim(), text.slice(separator + 1)];
}

function splitRange(text, flag) {
  const separator = text.indexOf('..');
  if (separator < 0) throw new Error(`${flag} takes field=start..end (one side may be empty).`);
  return [text.slice(0, separator).trim() || undefined, text.slice(separator + 2).trim() || undefined];
}

function dateFormatOf(values, flag, explicitFormat) {
  if (explicitFormat) return String(explicitFormat);
  const formats = new Set(values.filter(Boolean).map((value) => DATE_FORMATS.find(([pattern]) => pattern.test(value))?.[1]));
  if (formats.size !== 1 || formats.has(undefined)) {
    throw new Error(`${flag}: write dates as 2026-11-23, 2026-11-23T10:00:00Z or 2026-11-23T10:00:00.000Z (the same shape on both sides), or pass --date-format with a Java date pattern.`);
  }
  return [...formats][0];
}

function rangeCriterion(type, field, startValue, endValue, flag, explicitFormat) {
  if (!field) throw new Error(`${flag} needs a field name.`);
  if (!startValue && !endValue) throw new Error(`${flag} needs a start, an end, or both.`);
  const criterion = { type, fields: [field] };
  if (startValue) criterion.startValue = startValue;
  if (endValue) criterion.endValue = endValue;
  if (type === 'DATE_RANGE') criterion.dateFormat = dateFormatOf([startValue, endValue], flag, explicitFormat);
  return criterion;
}

function parseExpand(value) {
  if (value === undefined) return ['attributes'];
  const items = String(value).split(',').map((item) => item.trim().toLowerCase()).filter(Boolean);
  if (items.length === 1 && items[0] === 'none') return [];
  if (!items.length || items.some((item) => !SEARCH_EXPAND.includes(item))) {
    throw new Error(`--expand takes ${SEARCH_EXPAND.join(', ')} (comma-separated) or none.`);
  }
  return [...new Set(items)];
}

function usesSearchFlags(options) {
  return SEARCH_FLAGS.filter((flag) => options[flag] !== undefined);
}

function buildSearchBody(options, { schemaId } = {}) {
  const reserved = [];
  const custom = [];
  if (schemaId) reserved.push({ type: 'EXACT', fields: ['schemaId'], value: schemaId });
  if (options.conversation !== undefined) reserved.push({ type: 'EXACT', fields: ['conversationId'], value: requireId(options.conversation, '--conversation', UUID) });
  if (options.record !== undefined) reserved.push({ type: 'EXACT', fields: ['attributeRecordId'], value: requireId(options.record, '--record') });
  if (options.division !== undefined) reserved.push({ type: 'EXACT', fields: ['divisionId'], value: requireId(options.division, '--division', UUID) });
  if (options['updated-after'] !== undefined || options['updated-before'] !== undefined) {
    const after = options['updated-after'] === undefined ? undefined : String(options['updated-after']).trim();
    const before = options['updated-before'] === undefined ? undefined : String(options['updated-before']).trim();
    reserved.push(rangeCriterion('DATE_RANGE', 'updatedAt', after, before, '--updated-after/--updated-before', options['date-format']));
  }
  for (const item of options.where || []) {
    const [field, value] = splitAssignment(item, '--where', 'field=value');
    custom.push({ type: 'EXACT', fields: [field], value });
  }
  for (const item of options['starts-with'] || []) {
    const [field, value] = splitAssignment(item, '--starts-with', 'field=prefix');
    if (!value) throw new Error('--starts-with needs a prefix after "=".');
    custom.push({ type: 'SIMPLE', fields: [field], value });
  }
  for (const item of options.range || []) {
    const [field, text] = splitAssignment(item, '--range', 'field=start..end');
    custom.push(rangeCriterion('RANGE', field, ...splitRange(text, '--range'), '--range'));
  }
  for (const item of options['date-range'] || []) {
    const [field, text] = splitAssignment(item, '--date-range', 'field=start..end');
    custom.push(rangeCriterion('DATE_RANGE', field, ...splitRange(text, '--date-range'), '--date-range', options['date-format']));
  }
  const required = (options.has || []).map((item) => String(item).trim()).filter(Boolean);
  if (required.length) custom.push({ type: 'REQUIRED_FIELDS', fields: required });
  const body = {};
  if (reserved.length) body.queryReservedFields = reserved;
  if (custom.length) body.queryCustomAttributes = custom;
  body.expand = parseExpand(options.expand);
  return body;
}

// Returns warnings; throws for queries Genesys documents as refused.
function checkSearchBody(body) {
  if (!isPlainObject(body)) throw new Error('The search query must be a JSON object.');
  const reserved = Array.isArray(body.queryReservedFields) ? body.queryReservedFields : [];
  const custom = Array.isArray(body.queryCustomAttributes) ? body.queryCustomAttributes : [];
  if (!reserved.length && !custom.length) {
    throw new Error('Give at least one criterion: --schema, --conversation, --record, --updated-after/--updated-before, --where, --starts-with, --range, --date-range or --has.');
  }
  const reservedFields = reserved.flatMap((criterion) => (Array.isArray(criterion?.fields) ? criterion.fields : []));
  if (!custom.length && reservedFields.length && reservedFields.every((field) => field === 'divisionId') && reserved.every((criterion) => !criterion?.group)) {
    throw new Error('Genesys does not search by divisionId alone; add another criterion, for example --schema or --updated-after.');
  }
  const pageSize = body.pageSize ?? SEARCH_PAGE_SIZE_DEFAULT;
  const pageNumber = body.pageNumber ?? 1;
  if (!Number.isInteger(pageSize) || pageSize < 1 || pageSize > SEARCH_PAGE_SIZE_MAX) throw new Error(`pageSize must be 1-${SEARCH_PAGE_SIZE_MAX}.`);
  if (!Number.isInteger(pageNumber) || pageNumber < 1) throw new Error('pageNumber must be 1 or more.');
  if (pageSize * pageNumber > SEARCH_MAX_RESULTS) {
    throw new Error(`Search stops at ${SEARCH_MAX_RESULTS} results (pageSize x pageNumber); narrow the criteria, for example with --updated-after.`);
  }
  const unknown = [...new Set(reservedFields.filter((field) => !RESERVED_FIELDS.includes(field)))];
  return unknown.length ? [`queryReservedFields only documents ${RESERVED_FIELDS.join(', ')}; ${unknown.join(', ')} belongs in queryCustomAttributes if it is a schema field.`] : [];
}

function maskSearchResult(record, showValues) {
  const masked = maskRecord(record, showValues);
  if (showValues || !isPlainObject(masked?.conversation)) return masked;
  return { ...masked, conversation: { id: masked.conversation.id ?? null, valuesMasked: true } };
}

// Genesys omits total and pageCount from this search, so a full page is the
// only sign that another page may follow.
function summarizeSearch(response, body, showValues) {
  const results = Array.isArray(response?.results) ? response.results : [];
  const pageSize = response?.pageSize ?? body.pageSize ?? SEARCH_PAGE_SIZE_DEFAULT;
  const pageNumber = response?.pageNumber ?? body.pageNumber ?? 1;
  const mayHaveMore = results.length >= pageSize;
  return {
    pageNumber,
    pageSize,
    returned: results.length,
    ...(response?.total !== undefined ? { total: response.total } : {}),
    mayHaveMore,
    nextPage: mayHaveMore && (pageNumber + 1) * pageSize <= SEARCH_MAX_RESULTS ? pageNumber + 1 : null,
    results: results.map((record) => maskSearchResult(record, showValues)),
  };
}

module.exports = {
  CONVERSATION_KILOBYTES,
  RECORD_ID,
  RECORD_KILOBYTES,
  RESERVED_FIELDS,
  SEARCH_EXPAND,
  SEARCH_MAX_RESULTS,
  buildSearchBody,
  checkRecordIds,
  checkSearchBody,
  recordSizeWarnings,
  summarizeBulkResponse,
  summarizeSearch,
  usesSearchFlags,
};
