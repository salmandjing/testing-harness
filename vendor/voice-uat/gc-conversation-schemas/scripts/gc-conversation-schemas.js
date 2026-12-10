#!/usr/bin/env node
'use strict';

const path = require('path');

const { listHarnessEntries } = require('./lib/mcp-credentials');
const { ApiError, sanitizedText, sanitizedValue } = require('./lib/genesys-client');
const { assertNoInlineSecrets, injectSecrets, scrubText } = require('./lib/secrets');
const {
  SUBSET_MARKER,
  buildOperationIndex,
  loadSubset,
  safetyClassOf,
} = require('./lib/openapi-operations');
const {
  UUID,
  clone,
  createContext,
  executeRequest,
  flagsFrom,
  getActiveContext,
  isPlainObject,
  parseArgs,
  parseBoolean,
  parseInteger,
  readJson,
  readOperation,
  requireId,
  requireOption,
  resolveIdentity,
  safeFileName,
  secretsOf,
  tryRead,
  writeOutputFile,
} = require('./lib/engine');
const {
  DEFAULT_CORE_TYPES,
  DEFAULT_LIMITS,
  avaBindingReview,
  compareSchemas,
  coreTypeRulesFrom,
  exportDocument,
  fieldTable,
  lintSchemaDocument,
  maskRecord,
  navigatorMemoryReview,
  normalizeDocument,
  scaffoldField,
  summarizeSchema,
} = require('./lib/schema-dialect');
const {
  buildSearchBody,
  checkRecordIds,
  checkSearchBody,
  recordSizeWarnings,
  summarizeBulkResponse,
  summarizeSearch,
  usesSearchFlags,
} = require('./lib/records');

const DEPENDENCY_TYPE = 'CONVERSATIONCUSTOMATTRIBUTESCHEMA';
const SCAN_TYPES_DEFAULT = ['bot', 'digitalbot', 'workflow'];
const MAX_SCAN_FLOWS = 1000;
const MAX_SCAN_GUIDES = 500;
const SCAN_CONCURRENCY = 6;
const EXTRACT_DATA_SCHEMA = 'conversation-custom-attribute-events';

const HELP = `gc-conversation-schemas: manage Genesys Cloud conversation custom attribute schemas
(the schemas Navigator short-term memory and conversation attribute actions bind to).

Usage: node gc-conversation-schemas.js <command> [options]

Org selection (every command that calls Genesys Cloud):
  --mcp-server <entry>       AVA harness entry in mcp.json (see harness-entries)
  --expect-org <orgId>       Required except for whoami; the run stops if the credentials reach another org
  --credentials env          Use GENESYS_CLIENT_ID/SECRET + GENESYS_REGION injected by a secret manager

Offline (no credentials):
  help | spec-info | harness-entries | describe --operation-id <id>
  dialect                                       Core types, keywords and limits the linter applies
  validate --file <schema.json> [--strict] [--navigator] [--ava-binding]
                                                Lint a schema file (add --online --schema <ref> to check an update;
                                                --navigator reviews it for use as Navigator short-term memory,
                                                --ava-binding for AVA input and output properties)
  scaffold --title <t> --field name:type[:Title][:key=value] ... [--description <d>] [--required a,b] [--out <file>]
  diff --file <new.json> --against <old.json>   Field-level change report between two schema files

Schemas (<ref> is a schema id or its exact title):
  whoami                                         Org name, id and region; confirm it with the user first
  list [--name <glob>] [--enabled true|false]
  get --schema <ref> [--version <n>] [--full] [--with-definitions]
  versions --schema <ref> [--diff]
  coretypes [--name <coreType>]                  Live core types (string, enum, date, datetime, integer, number, boolean, list, currency)
  limits                                         Org limits and current usage
  search --allow-unstable [--page-size <n>] [--after <cursor>]
  usage --schema <ref> [--scan-saved] [--types bot,digitalbot,workflow|all] [--max-flows <n>]
        [--scan-guides] [--max-guides <n>] [--flow-filter checkedIn|published]
                                                 Flows, guides and agents that bind the schema
  stale-consumers [--schema <ref>] [--name <consumer name>]
                                                 Consumers published against an older or a deleted schema version
  create --file <schema.json> [--disabled]
  update --schema <ref> --file <schema.json> [--enabled true|false] [--allow-breaking]
  add-fields --schema <ref> (--field <spec> ... | --file <fields.json>)
  enable --schema <ref> | disable --schema <ref>
  delete --schema <ref> --allow-unstable [--scan-saved] [--allow-consumers]
  export (--schema <ref> | --all) [--out <file|dir>] [--force]
  apply --file <schema.json> [--allow-breaking]  Create by title, or update it in place; no-op when identical

Custom attribute records (customer data: values are masked unless --show-values):
  record-list --conversation <id>
  record-get --conversation <id> --record <recordId>
  record-put --conversation <id> --file <record.json|records.json> [--schema <ref>] [--secret-env path=ENV]
  record-patch --conversation <id> --file <patch.json|patches.json>
  record-delete --conversation <id> --record <recordId>
  record-search (--file <query.json> | criteria) [--page-size <n>] [--page-number <n>] [--expand attributes,conversation|none]
      criteria (combine freely; at least one):
        --schema <ref> | --conversation <id> | --record <recordId> | --division <id> (not alone)
        --updated-after <date> | --updated-before <date>       updatedAt range
        --where field=value         exact match              --starts-with field=prefix   case-insensitive prefix
        --range field=low..high     number range             --date-range field=from..to  date range
        --has field                 the record has the field  --date-format <Java pattern> for date ranges
      Results stop at 10,000 (page size x page number); Genesys returns no total, read mayHaveMore/nextPage.

Analytics:
  extract-files [--since <iso>] [--until <iso>] [--page-size <n>] [--after <cursor>]
                                                 Data extraction files of custom attribute record events (metadata only)

Writes are planned first. Add --confirm-apply to send; deletes also need --confirm-delete;
high-impact changes (disable, rename, breaking edits, schemas in use, schema delete) need --confirm-high-impact.
`;

const ORG_CONFIRMATION_REQUIRED = 'Confirm the org first: run whoami (add --mcp-server "<entry name>" when there are '
  + 'several harness entries), show the org name, ID and region to the user, and pass --expect-org <orgId> once they confirm.';

function withNavigatorReview(lint, jsonSchema, options) {
  const reviews = [
    ...(options.navigator ? [navigatorMemoryReview(jsonSchema)] : []),
    ...(options['ava-binding'] ? [avaBindingReview(jsonSchema)] : []),
  ];
  return reviews.reduce(
    (merged, review) => ({ errors: [...merged.errors, ...review.errors], warnings: [...merged.warnings, ...review.warnings] }),
    lint,
  );
}

function lintPassed(errors, warnings, options) {
  return errors.length === 0 && (!options.strict || warnings.length === 0);
}

// ---- shared reads -------------------------------------------------------------

async function listSchemas(spec, context) {
  const body = await readOperation(spec, context, 'getConversationsCustomattributesSchemas');
  return body?.entities || [];
}

async function orgRules(spec, context) {
  if (context.rules) return context.rules;
  const [limits, coreTypes] = await Promise.all([
    readOperation(spec, context, 'getConversationsCustomattributesSchemasLimits'),
    readOperation(spec, context, 'getConversationsCustomattributesSchemasCoretypes'),
  ]);
  const { selfUri, ...plainLimits } = limits || {};
  context.rules = { limits: { ...DEFAULT_LIMITS, ...plainLimits }, coreTypes: coreTypeRulesFrom(coreTypes) };
  return context.rules;
}

// Deleted schemas stay readable by id but are missing from the list and search, and every PUT is refused.
const DELETED_SCHEMAS = new WeakSet();
const isDeleted = (schema) => DELETED_SCHEMAS.has(schema);

/**
 * Resolve an id or an exact title. A title that only matches case-insensitively must be unique.
 * A deleted schema resolves only by id and only with allowDeleted (reads); writes get a clear refusal.
 */
async function resolveSchema(spec, context, ref, { allowDeleted = false } = {}) {
  const text = String(ref ?? '').trim();
  if (!text) throw new Error('Missing required option --schema.');
  if (UUID.test(text)) {
    const found = await tryRead(spec, context, 'getConversationsCustomattributesSchema', { pathParams: { schemaId: text } });
    if (!found.ok && found.status === 404) throw new Error(`Schema ${text} was not found in ${context.identity?.org?.name || 'this org'}.`);
    if (!found.ok) throw new ApiError(found.message, { status: found.status, code: found.code });
    const listed = (await listSchemas(spec, context)).some((item) => item.id === text);
    if (listed) return found.body;
    if (!allowDeleted) {
      throw new Error(`Schema ${text} ("${found.body?.jsonSchema?.title}") was deleted. Genesys keeps it readable by id but refuses every change; create a new schema instead (the title can be reused).`);
    }
    DELETED_SCHEMAS.add(found.body);
    return found.body;
  }
  const schemas = await listSchemas(spec, context);
  const exact = schemas.filter((item) => item.jsonSchema?.title === text);
  const loose = exact.length ? exact : schemas.filter((item) => String(item.jsonSchema?.title || '').toLowerCase() === text.toLowerCase());
  if (loose.length === 1) {
    return readOperation(spec, context, 'getConversationsCustomattributesSchema', { pathParams: { schemaId: loose[0].id } });
  }
  if (loose.length > 1) {
    const enabled = loose.filter((item) => item.enabled !== false);
    if (enabled.length === 1) return readOperation(spec, context, 'getConversationsCustomattributesSchema', { pathParams: { schemaId: enabled[0].id } });
    throw new Error(`Several schemas are titled "${text}": ${loose.map((item) => `${item.id} (enabled ${item.enabled})`).join(', ')}. Use the id.`);
  }
  const close = schemas.filter((item) => String(item.jsonSchema?.title || '').toLowerCase().includes(text.toLowerCase().slice(0, 6))).map((item) => item.jsonSchema?.title);
  throw new Error(`No schema titled "${text}" in ${context.identity?.org?.name || 'this org'}.${close.length ? ` Similar: ${close.join(', ')}.` : ''}`);
}

function stripDefinitions(jsonSchema) {
  return normalizeDocument({ jsonSchema }).jsonSchema;
}

async function allPages(spec, context, operationId, inputs, maxPages = 25) {
  const entities = [];
  for (let pageNumber = 1; pageNumber <= maxPages; pageNumber += 1) {
    const body = await readOperation(spec, context, operationId, { ...inputs, query: { ...(inputs.query || {}), pageSize: 100, pageNumber } });
    entities.push(...(body?.entities || []));
    if (!body?.pageCount || pageNumber >= body.pageCount) return { entities, truncated: false };
  }
  return { entities, truncated: true };
}

/**
 * Who uses a schema. Dependency tracking only indexes published flow versions;
 * --scan-saved also reads each candidate flow's latest saved configuration and
 * checks its manifest, which catches drafts such as an unpublished Navigator.
 */
// Ids, among the given flows, that Genesys reports as deleted.
async function deletedFlowIds(spec, context, flowIds) {
  const deleted = new Set();
  for (let start = 0; start < flowIds.length; start += 50) {
    const listed = await allPages(spec, context, 'getFlows', { query: { id: flowIds.slice(start, start + 50), deleted: true } });
    for (const flow of listed.entities) if (flow.deleted === true) deleted.add(flow.id);
  }
  return deleted;
}

// Dependency tracking types: every flow type ends in FLOW (WORKFLOW included).
function consumerKind(type) {
  const text = String(type || '').toUpperCase();
  if (text.endsWith('FLOW')) return 'flow';
  if (text.startsWith('GUIDE')) return 'guide';
  if (text.startsWith('AGENTICVIRTUALAGENT')) return 'agentic virtual agent';
  return text ? text.toLowerCase() : 'unknown';
}

function guideVersionId(ref) {
  const fromUri = String(ref?.selfUri || '').split('/').filter(Boolean).pop();
  if (fromUri && !/^versions$/i.test(fromUri)) return fromUri;
  return ref?.version !== undefined && ref?.version !== null ? String(ref.version) : null;
}

// A guide variable binds to a schema field through customConversationAttributes;
// list variables nest more variables under listVariables.
function guideBindings(variables, schemaId, parents = []) {
  const hits = [];
  for (const variable of Array.isArray(variables) ? variables : []) {
    const where = [...parents, variable?.name ?? '?'];
    for (const binding of Array.isArray(variable?.customConversationAttributes) ? variable.customConversationAttributes : []) {
      if (binding?.schema?.id === schemaId) hits.push({ variable: where.join('.'), attribute: binding.attributeName ?? null, scope: variable.scope ?? null });
    }
    if (Array.isArray(variable?.listVariables)) hits.push(...guideBindings(variable.listVariables, schemaId, where));
  }
  return hits;
}

async function scanGuides(spec, context, schemaId, options) {
  const maxGuides = options['max-guides'] ? parseInteger(options['max-guides'], '--max-guides', { min: 1, max: 5000 }) : MAX_SCAN_GUIDES;
  let listed;
  try {
    listed = await allPages(spec, context, 'getGuides', { query: {} });
  } catch (error) {
    if (!(error instanceof ApiError) || ![403, 404].includes(error.status)) throw error;
    return { guideScan: { error: `Guides could not be listed (HTTP ${error.status}); the scan needs aiStudio:guide:view and aiStudio:guideVersion:view.` } };
  }
  const guides = listed.entities.slice(0, maxGuides);
  const jobs = [];
  for (const guide of guides) {
    const labelsByVersion = new Map();
    for (const [label, ref] of [['latestSaved', guide.latestSavedVersion], ['latestProductionReady', guide.latestProductionReadyVersion]]) {
      const versionId = ref ? guideVersionId(ref) : null;
      if (versionId) labelsByVersion.set(versionId, [...(labelsByVersion.get(versionId) || []), label]);
    }
    for (const [versionId, labels] of labelsByVersion) jobs.push({ guide, versionId, labels });
  }
  const hits = new Map();
  let unreadable = 0;
  let next = 0;
  const worker = async () => {
    while (next < jobs.length) {
      const job = jobs[next];
      next += 1;
      const version = await tryRead(spec, context, 'getGuideVersion', { pathParams: { guideId: job.guide.id, versionId: job.versionId } });
      if (!version.ok) {
        unreadable += 1;
        continue;
      }
      const bindings = guideBindings(version.body?.variables, schemaId);
      if (!bindings.length) continue;
      if (!hits.has(job.guide.id)) hits.set(job.guide.id, { id: job.guide.id, name: job.guide.name, type: 'GUIDE', kind: 'guide', status: job.guide.status ?? null, versions: [] });
      hits.get(job.guide.id).versions.push({ version: version.body?.version ?? job.versionId, state: version.body?.state ?? null, labels: job.labels, bindings });
    }
  };
  await Promise.all(Array.from({ length: Math.min(SCAN_CONCURRENCY, jobs.length) }, worker));
  return {
    guideConsumers: [...hits.values()],
    guideScan: { guides: guides.length, of: listed.entities.length, versionsRead: jobs.length - unreadable, unreadable, truncated: listed.entities.length > maxGuides || listed.truncated || undefined },
  };
}

async function schemaUsage(spec, context, schema, options = {}) {
  let published = { entities: [], truncated: false };
  let untracked = false;
  const flowFilter = options['flow-filter'] !== undefined ? String(options['flow-filter']) : undefined;
  try {
    published = await allPages(spec, context, 'getArchitectDependencytrackingConsumingresources', {
      query: { id: schema.id, objectType: DEPENDENCY_TYPE, ...(flowFilter ? { flowFilter } : {}) },
    });
  } catch (error) {
    // Dependency tracking drops a schema once it is deleted (architect.dependency.object.not.found).
    if (!(error instanceof ApiError) || error.status !== 404) throw error;
    untracked = true;
  }
  const byConsumer = new Map();
  for (const item of published.entities) {
    const key = item.id;
    if (!byConsumer.has(key)) byConsumer.set(key, { id: item.id, name: item.name, type: item.type, kind: consumerKind(item.type), versions: [] });
    if (item.version) byConsumer.get(key).versions.push(item.version);
  }
  const flowIds = [...byConsumer.values()].filter((item) => item.kind === 'flow').map((item) => item.id);
  const deletedIds = await deletedFlowIds(spec, context, flowIds);
  const result = {
    publishedConsumers: [...byConsumer.values()].filter((item) => !deletedIds.has(item.id)),
    note: untracked
      ? 'Dependency tracking has no record of this schema (it returns 404 once a schema is deleted).'
      : 'Dependency tracking covers published versions only (flows, and guides or agentic virtual agents where Genesys tracks them).',
    truncated: published.truncated || undefined,
  };
  if (deletedIds.size) {
    result.deletedConsumers = [...byConsumer.values()].filter((item) => deletedIds.has(item.id));
    result.deletedNote = 'Dependency tracking still lists these deleted flows (flow delete is a soft delete); they do not block a schema delete.';
  }
  if (options['scan-guides']) Object.assign(result, await scanGuides(spec, context, schema.id, options));
  if (!options['scan-saved']) {
    result.next = `Add --scan-saved to also check saved (unpublished) bot, digital bot and workflow flows${options['scan-guides'] ? '' : ', and --scan-guides to read guide versions'}.`;
    return result;
  }
  const typesOption = options.types ? String(options.types) : SCAN_TYPES_DEFAULT.join(',');
  const types = typesOption === 'all' ? undefined : typesOption.split(',').map((item) => item.trim()).filter(Boolean);
  const maxFlows = options['max-flows'] ? parseInteger(options['max-flows'], '--max-flows', { min: 1, max: 5000 }) : MAX_SCAN_FLOWS;
  const flows = await allPages(spec, context, 'getFlows', { query: types ? { type: types } : {} });
  const candidates = flows.entities.filter((flow) => !flow.deleted).slice(0, maxFlows);
  const hits = new Array(candidates.length);
  let unreadable = 0;
  let next = 0;
  const worker = async () => {
    while (next < candidates.length) {
      const position = next;
      next += 1;
      const flow = candidates[position];
      const config = await tryRead(spec, context, 'getFlowLatestconfiguration', { pathParams: { flowId: flow.id } });
      if (!config.ok) {
        unreadable += 1;
        continue;
      }
      const refs = config.body?.manifest?.conversationCustomAttributeSchema || [];
      const hit = refs.find((ref) => ref.id === schema.id);
      if (hit) hits[position] = { id: flow.id, name: flow.name, type: flow.type, kind: 'flow', published: Boolean(flow.publishedVersion), context: hit.context };
    }
  };
  await Promise.all(Array.from({ length: Math.min(SCAN_CONCURRENCY, candidates.length) }, worker));
  const saved = hits.filter(Boolean);
  result.savedConsumers = saved;
  result.scanned = { types: types || 'all', flows: candidates.length, of: flows.entities.length, unreadable, truncated: flows.entities.length > maxFlows || flows.truncated || undefined };
  return result;
}

function consumersOf(usage) {
  const ids = new Map();
  for (const item of usage.publishedConsumers || []) ids.set(item.id, item);
  for (const item of [...(usage.savedConsumers || []), ...(usage.guideConsumers || [])]) if (!ids.has(item.id)) ids.set(item.id, item);
  return [...ids.values()].map((item) => ({ id: item.id, name: item.name, type: item.type, kind: item.kind || consumerKind(item.type) }));
}

function usageScopeOf(options) {
  const scope = [options['scan-saved'] ? 'published and saved flows' : 'published flows only (add --scan-saved to include drafts)'];
  scope.push(options['scan-guides'] ? 'guide versions' : 'no guide scan (add --scan-guides)');
  return scope.join('; ');
}

function consumerSummary(consumers) {
  const counts = new Map();
  for (const item of consumers) counts.set(item.kind, (counts.get(item.kind) || 0) + 1);
  return [...counts].map(([kind, count]) => `${count} ${kind}${count === 1 ? '' : 's'}`).join(', ');
}

function lintFailure(lint, extra = {}) {
  const error = lint.errors.some((item) => item.rule === 'update.server-rejects')
    ? 'Genesys refuses these changes to an existing schema; nothing was sent.'
    : 'The schema does not pass the dialect lint; nothing was sent.';
  return { ok: false, error, errors: lint.errors, warnings: lint.warnings, ...extra };
}

function loadDesired(options) {
  const normalized = normalizeDocument(readJson(requireOption(options, 'file'), '--file'));
  return normalized;
}

// ---- schema writes --------------------------------------------------------------

async function planUpdate({ spec, context, options, flags, current, desiredSchema, enabled, notes = [], intent = 'update' }) {
  const rules = await orgRules(spec, context);
  const others = await listSchemas(spec, context);
  const lint = lintSchemaDocument(desiredSchema, { ...rules, others, selfId: current.id, enabled });
  const currentSchema = stripDefinitions(current.jsonSchema);
  const changes = compareSchemas(currentSchema, desiredSchema);
  const findings = [...lint.errors, ...changes.errors];
  if (findings.length) return lintFailure({ errors: findings, warnings: lint.warnings }, { changes });
  const enabledChange = enabled !== current.enabled ? { from: current.enabled, to: enabled } : null;
  if (changes.identical && !enabledChange) {
    return { ok: true, noChange: true, schema: summarizeSchema(current), message: 'The live schema already matches; nothing to send.' };
  }
  if (changes.breaking.length && !options['allow-breaking']) {
    return {
      ok: false,
      error: 'Breaking change: Genesys accepts it, but existing records, flows or search queries can stop working. Re-run with --allow-breaking if that is intended (it also needs --confirm-high-impact).',
      breaking: changes.breaking,
      changes,
    };
  }
  const reasons = [];
  if (changes.breaking.length) reasons.push('breaking change');
  if (changes.renamed) reasons.push(`rename "${changes.renamed.from}" -> "${changes.renamed.to}" (flows bind schemas by title in Archy YAML)`);
  if (enabledChange?.to === false) reasons.push('disable (flows that bind it can no longer be saved or published against it)');
  const usage = await schemaUsage(spec, context, current, options);
  const consumers = consumersOf(usage);
  if (consumers.length) reasons.push(`schema used by ${consumerSummary(consumers)}`);
  const body = { version: current.version, enabled, jsonSchema: desiredSchema };
  const result = await executeRequest(spec, context, 'putConversationsCustomattributesSchema', { pathParams: { schemaId: current.id }, body }, flags, {
    intent,
    target: summarizeSchema(current),
    changes,
    enabledChange,
    consumers,
    warnings: lint.warnings,
    notes: notes.length ? notes : undefined,
    safetyExtra: { highImpact: reasons.length > 0, reasons },
  });
  if (!result.dryRun) result.updated = summarizeSchema(result.response);
  if (!result.dryRun) delete result.response;
  if (consumers.length && desiredSchema && !changes.identical) {
    result.next = 'Genesys pins flows to the schema version they were built with: republish the consumers above to use the new version (stale-consumers lists the ones still on an older version).';
  }
  return result;
}

const HANDLERS = {
  async whoami({ context }) {
    return {
      ok: true,
      identity: context.identity,
      next: 'Show the org name, ID and region to the user and wait for confirmation; then pass --expect-org <orgId> on every other command.',
    };
  },

  async list({ spec, context, options }) {
    let schemas = await listSchemas(spec, context);
    if (options.name) {
      const pattern = new RegExp(`^${String(options.name).replace(/[.+?^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*')}$`, 'i');
      const loose = !String(options.name).includes('*');
      schemas = schemas.filter((item) => (loose ? String(item.jsonSchema?.title || '').toLowerCase().includes(String(options.name).toLowerCase()) : pattern.test(item.jsonSchema?.title || '')));
    }
    if (options.enabled !== undefined) {
      const wanted = parseBoolean(options.enabled, '--enabled');
      schemas = schemas.filter((item) => item.enabled === wanted);
    }
    return { ok: true, org: context.identity.org, count: schemas.length, schemas: schemas.map(summarizeSchema) };
  },

  async get({ spec, context, options }) {
    let schema = await resolveSchema(spec, context, options.schema, { allowDeleted: true });
    const deleted = isDeleted(schema);
    if (options.version !== undefined) {
      const version = parseInteger(options.version, '--version', { min: 1 });
      schema = await readOperation(spec, context, 'getConversationsCustomattributesSchemaVersion', { pathParams: { schemaId: schema.id, versionId: String(version) } });
    }
    const output = { ok: true, schema: { ...summarizeSchema(schema), ...(deleted ? { deleted: true } : {}) }, fields: fieldTable(schema.jsonSchema) };
    if (deleted) output.note = 'This schema was deleted: it is missing from the list and search and can no longer be changed.';
    if (options.full) output.jsonSchema = options['with-definitions'] ? schema.jsonSchema : stripDefinitions(schema.jsonSchema);
    return output;
  },

  async versions({ spec, context, options }) {
    const schema = await resolveSchema(spec, context, options.schema, { allowDeleted: true });
    const body = await readOperation(spec, context, 'getConversationsCustomattributesSchemaVersions', { pathParams: { schemaId: schema.id } });
    const versions = [...(body?.entities || [])].sort((left, right) => left.version - right.version);
    const rows = versions.map((item, index) => {
      const row = { version: item.version, enabled: item.enabled, fields: Object.keys(item.jsonSchema?.properties || {}).length, title: item.jsonSchema?.title, dateCreated: item.dateCreated, createdBy: item.createdBy?.id ?? null };
      if (options.diff && index > 0) {
        const change = compareSchemas(stripDefinitions(versions[index - 1].jsonSchema), stripDefinitions(item.jsonSchema));
        row.changes = { added: change.added, removed: change.removed, changed: change.changed.map((entry) => entry.field), requiredAdded: change.requiredAdded, requiredRemoved: change.requiredRemoved, renamed: change.renamed || undefined, descriptionChanged: change.descriptionChanged || undefined };
        if (versions[index - 1].enabled !== item.enabled) row.changes.enabled = item.enabled;
      }
      return row;
    });
    return { ok: true, schema: { ...summarizeSchema(schema), ...(isDeleted(schema) ? { deleted: true } : {}) }, count: rows.length, versions: rows };
  },

  async coretypes({ spec, context, options }) {
    if (options.name) {
      const name = requireId(options.name, '--name');
      return { ok: true, coreType: await readOperation(spec, context, 'getConversationsCustomattributesSchemasCoretype', { pathParams: { coreTypeName: name } }) };
    }
    const listing = await readOperation(spec, context, 'getConversationsCustomattributesSchemasCoretypes');
    return { ok: true, count: listing?.entities?.length || 0, rules: coreTypeRulesFrom(listing), refFormat: '"allOf": [{ "$ref": "#/definitions/<key>" }]' };
  },

  async limits({ spec, context }) {
    const { limits } = await orgRules(spec, context);
    const schemas = await listSchemas(spec, context);
    const fieldCounts = schemas.map((item) => Object.keys(item.jsonSchema?.properties || {}).length);
    return {
      ok: true,
      limits,
      usage: {
        schemas: schemas.length,
        enabled: schemas.filter((item) => item.enabled !== false).length,
        disabled: schemas.filter((item) => item.enabled === false).length,
        schemasRemaining: limits.maxNumberOfSchemasPerOrg - schemas.length,
        fields: fieldCounts.reduce((sum, count) => sum + count, 0),
        fieldsRemaining: limits.maxNumberOfFieldsPerOrg - fieldCounts.reduce((sum, count) => sum + count, 0),
        largestSchemaFields: fieldCounts.length ? Math.max(...fieldCounts) : 0,
      },
      note: 'Disabled schemas count toward maxNumberOfSchemasPerOrg.',
    };
  },

  async search({ spec, context, options }) {
    const query = {};
    if (options['page-size'] !== undefined) query.pageSize = parseInteger(options['page-size'], '--page-size', { min: 1, max: 100 });
    if (options.after !== undefined) query.after = String(options.after);
    const body = await readOperation(spec, context, 'getConversationsCustomattributesSchemasSearch', { query, allowUnstable: Boolean(options['allow-unstable']) });
    return {
      ok: true,
      unstable: true,
      total: body?.total ?? null,
      schemas: (body?.entities || []).map((item) => ({ id: item.id, title: item.jsonSchema?.title ?? null, version: item.version, enabled: item.enabled, dateCreated: item.dateCreated })),
      after: body?.cursors?.after || null,
    };
  },

  async usage({ spec, context, options }) {
    const schema = await resolveSchema(spec, context, options.schema, { allowDeleted: true });
    const usage = await schemaUsage(spec, context, schema, options);
    return { ok: true, schema: { ...summarizeSchema(schema), ...(isDeleted(schema) ? { deleted: true } : {}) }, ...usage };
  },

  async 'stale-consumers'({ spec, context, options }) {
    const schema = options.schema !== undefined ? await resolveSchema(spec, context, options.schema, { allowDeleted: true }) : null;
    const query = { consumedResources: true, consumedResourceType: [DEPENDENCY_TYPE], ...(options.name ? { name: String(options.name) } : {}) };
    const [updated, deleted] = await Promise.all([
      allPages(spec, context, 'getArchitectDependencytrackingUpdatedresourceconsumers', { query }),
      allPages(spec, context, 'getArchitectDependencytrackingDeletedresourceconsumers', { query }),
    ]);
    let unattributed = 0;
    const pick = (listing, flag) => listing.entities.map((item) => {
      if (!Array.isArray(item.consumedResources)) {
        unattributed += 1;
        return null;
      }
      const schemas = item.consumedResources.filter((resource) => resource?.type === DEPENDENCY_TYPE
        && resource[flag] !== false
        && (!schema || resource.id === schema.id));
      if (!schemas.length) return null;
      return {
        id: item.id,
        name: item.name,
        type: item.type,
        kind: consumerKind(item.type),
        version: item.version ?? null,
        schemas: schemas.map((resource) => ({ id: resource.id, name: resource.name ?? null, version: resource.version ?? null })),
      };
    }).filter(Boolean);
    return {
      ok: true,
      ...(schema ? { schema: summarizeSchema(schema) } : {}),
      updatedConsumers: pick(updated, 'updated'),
      deletedConsumers: pick(deleted, 'deleted'),
      ...(unattributed ? { unattributed } : {}),
      truncated: updated.truncated || deleted.truncated || undefined,
      notes: [
        'updatedConsumers were published against an older schema version; republish them to use the current one.',
        'deletedConsumers still reference a deleted schema; remove the binding or point them at another schema.',
        'Dependency tracking covers published versions only.',
      ],
    };
  },

  async 'extract-files'({ spec, context, options }) {
    const query = { dataSchema: EXTRACT_DATA_SCHEMA };
    if (options.since !== undefined) query.dateStart = String(options.since);
    if (options.until !== undefined) query.dateEnd = String(options.until);
    if (options['page-size'] !== undefined) query.pageSize = String(parseInteger(options['page-size'], '--page-size', { min: 1, max: 100 }));
    if (options.after !== undefined) query.after = String(options.after);
    const listing = await readOperation(spec, context, 'getAnalyticsDataextractionDownloadsMetadata', { query });
    const enabled = Array.isArray(listing?.enabledDataSchemas) ? listing.enabledDataSchemas : [];
    const files = (listing?.entities || []).filter((file) => !file.dataSchema || file.dataSchema === EXTRACT_DATA_SCHEMA);
    let after = null;
    try {
      after = listing?.nextUri ? new URL(listing.nextUri, 'https://placeholder.invalid').searchParams.get('after') : null;
    } catch {
      after = null;
    }
    return {
      ok: true,
      dataSchema: EXTRACT_DATA_SCHEMA,
      enabled: enabled.includes(EXTRACT_DATA_SCHEMA),
      count: files.length,
      files: files.map((file) => ({ id: file.id, dateCreated: file.dateCreated ?? null, dateExpires: file.dateExpires ?? null })),
      after,
      notes: [
        'Each file holds custom attribute record events (customer data); this command lists metadata only.',
        'Genesys keeps extraction files for 72 hours; a download URL is valid for 15 seconds.',
        ...(enabled.includes(EXTRACT_DATA_SCHEMA) ? [] : [`${EXTRACT_DATA_SCHEMA} is not in this org's enabled data schemas; the extraction may need to be enabled first.`]),
      ],
    };
  },

  async validate({ spec, context, options }) {
    const desired = loadDesired(options);
    const rules = await orgRules(spec, context);
    const others = await listSchemas(spec, context);
    const navigator = { ...(options.navigator ? { navigator: true } : {}), ...(options['ava-binding'] ? { avaBinding: true } : {}) };
    if (options.schema) {
      const current = await resolveSchema(spec, context, options.schema);
      const lint = withNavigatorReview(lintSchemaDocument(desired.jsonSchema, { ...rules, others, selfId: current.id, enabled: desired.enabled ?? current.enabled }), desired.jsonSchema, options);
      const changes = compareSchemas(stripDefinitions(current.jsonSchema), desired.jsonSchema);
      const errors = [...lint.errors, ...changes.errors];
      return { ok: lintPassed(errors, lint.warnings, options), mode: 'update', ...navigator, target: summarizeSchema(current), errors, warnings: lint.warnings, changes, notes: desired.notes };
    }
    const lint = withNavigatorReview(lintSchemaDocument(desired.jsonSchema, { ...rules, others, creating: true, enabled: desired.enabled }), desired.jsonSchema, options);
    return { ok: lintPassed(lint.errors, lint.warnings, options), mode: 'create', ...navigator, errors: lint.errors, warnings: lint.warnings, notes: desired.notes };
  },

  async create({ spec, context, options, flags }) {
    const desired = loadDesired(options);
    const enabled = options.disabled ? false : desired.enabled !== false;
    const rules = await orgRules(spec, context);
    const others = await listSchemas(spec, context);
    const lint = lintSchemaDocument(desired.jsonSchema, { ...rules, others, creating: true, enabled });
    if (lint.errors.length) return lintFailure(lint);
    const result = await executeRequest(spec, context, 'postConversationsCustomattributesSchemas', { body: desired.jsonSchema }, flags, {
      intent: 'create',
      fields: fieldTable(desired.jsonSchema).map((field) => `${field.name}:${field.coreType}${field.required ? ' (required)' : ''}`),
      thenDisable: enabled ? undefined : 'A follow-up PUT sets enabled: false (the POST always creates an enabled schema).',
      warnings: lint.warnings,
      notes: desired.notes.length ? desired.notes : undefined,
    });
    if (result.dryRun) return result;
    let created = result.response;
    if (!enabled) {
      const disabled = await executeRequest(spec, context, 'putConversationsCustomattributesSchema', {
        pathParams: { schemaId: created.id },
        body: { version: created.version, enabled: false, jsonSchema: stripDefinitions(created.jsonSchema) },
      }, flags);
      created = disabled.response;
    }
    delete result.response;
    return { ...result, created: summarizeSchema(created), next: `Bind it in a bot flow with settingsBotFlow.conversationAttribute.name: "${created.jsonSchema?.title}" (see gc-architect FLOW_AUTHORING.md, Navigator).` };
  },

  async update({ spec, context, options, flags }) {
    const current = await resolveSchema(spec, context, options.schema);
    const desired = loadDesired(options);
    let enabled = desired.enabled ?? current.enabled;
    if (options.enabled !== undefined) enabled = parseBoolean(options.enabled, '--enabled');
    return planUpdate({ spec, context, options, flags, current, desiredSchema: desired.jsonSchema, enabled, notes: desired.notes });
  },

  async 'add-fields'({ spec, context, options, flags }) {
    const current = await resolveSchema(spec, context, options.schema);
    const rules = await orgRules(spec, context);
    let additions = {};
    if (options.file) {
      const input = readJson(options.file, '--file');
      additions = isPlainObject(input.properties) ? input.properties : input;
    }
    for (const spec_ of options.field || []) {
      const [name, field] = scaffoldField(spec_, rules.coreTypes);
      additions[name] = field;
    }
    if (!Object.keys(additions).length) throw new Error('add-fields needs --field <spec> (repeatable) or --file <fields.json>.');
    const desiredSchema = stripDefinitions(current.jsonSchema);
    const clashes = Object.keys(additions).filter((name) => desiredSchema.properties?.[name]);
    if (clashes.length) throw new Error(`Field(s) already exist: ${clashes.join(', ')}. Use update with a full schema file to change them.`);
    desiredSchema.properties = { ...desiredSchema.properties, ...additions };
    return planUpdate({ spec, context, options, flags, current, desiredSchema, enabled: current.enabled, intent: 'add-fields' });
  },

  async enable({ spec, context, options, flags }) {
    const current = await resolveSchema(spec, context, options.schema);
    return planUpdate({ spec, context, options, flags, current, desiredSchema: stripDefinitions(current.jsonSchema), enabled: true, intent: 'enable' });
  },

  async disable({ spec, context, options, flags }) {
    const current = await resolveSchema(spec, context, options.schema);
    return planUpdate({ spec, context, options, flags, current, desiredSchema: stripDefinitions(current.jsonSchema), enabled: false, intent: 'disable' });
  },

  async delete({ spec, context, options, flags }) {
    if (!options['allow-unstable']) {
      throw new Error('Schema delete is an Unstable Genesys API (the admin UI can only disable schemas). Pass --allow-unstable to use it, or run disable instead.');
    }
    const current = await resolveSchema(spec, context, options.schema, { allowDeleted: true });
    if (isDeleted(current)) {
      return { ok: true, noChange: true, schema: { ...summarizeSchema(current), deleted: true }, message: 'This schema is already deleted; nothing to send.' };
    }
    const usage = await schemaUsage(spec, context, current, options);
    const consumers = consumersOf(usage);
    if (consumers.length && !options['allow-consumers']) {
      return { ok: false, error: `Refusing to delete a schema still used by ${consumerSummary(consumers)}. Remove the bindings first (or pass --allow-consumers).`, consumers };
    }
    const result = await executeRequest(spec, context, 'deleteConversationsCustomattributesSchema', { pathParams: { schemaId: current.id }, allowUnstable: true }, flags, {
      target: summarizeSchema(current),
      consumers,
      usageScope: usageScopeOf(options),
      safetyExtra: { reasons: ['deletes the schema; records written against it lose their schema'] },
    });
    if (result.dryRun) return result;
    delete result.response;
    const after = await tryRead(spec, context, 'getConversationsCustomattributesSchema', { pathParams: { schemaId: current.id } });
    const listed = (await listSchemas(spec, context)).some((item) => item.id === current.id);
    result.verified = {
      deleted: !listed,
      listed,
      readableById: after.ok,
      ...(after.ok ? { version: after.body?.version, enabled: after.body?.enabled } : { status: after.status }),
    };
    if (after.ok && !listed) {
      result.note = 'Soft delete: the schema left the list and search, stays readable by id (disabled, version bumped), refuses every update, and its title is free for a new schema.';
    }
    return result;
  },

  async export({ spec, context, options }) {
    const provenance = { org: context.identity.org.name, orgId: context.identity.org.id, region: context.region.key, exportedAt: new Date().toISOString() };
    const targets = options.all ? await listSchemas(spec, context) : [await resolveSchema(spec, context, options.schema, { allowDeleted: true })];
    if (!options.all && !options.schema) throw new Error('export needs --schema <ref> or --all.');
    const documents = targets.map((entity) => exportDocument(entity, provenance));
    if (!options.out) return { ok: true, count: documents.length, documents };
    if (!options.all) {
      const file = writeOutputFile(options.out, `${JSON.stringify(documents[0], null, 2)}\n`, { force: Boolean(options.force) });
      return { ok: true, count: 1, files: [file] };
    }
    const files = documents.map((document) => writeOutputFile(path.join(String(options.out), `${safeFileName(document.jsonSchema.title)}.schema.json`), `${JSON.stringify(document, null, 2)}\n`, { force: Boolean(options.force) }));
    return { ok: true, count: files.length, files };
  },

  async apply({ spec, context, options, flags }) {
    const desired = loadDesired(options);
    const title = desired.jsonSchema.title;
    const schemas = await listSchemas(spec, context);
    const matches = schemas.filter((item) => item.jsonSchema?.title === title);
    const target = matches.find((item) => item.enabled !== false) || matches[0];
    if (!target) return HANDLERS.create({ spec, context, options, flags });
    const current = await readOperation(spec, context, 'getConversationsCustomattributesSchema', { pathParams: { schemaId: target.id } });
    const enabled = desired.enabled ?? current.enabled;
    return planUpdate({ spec, context, options, flags, current, desiredSchema: desired.jsonSchema, enabled, notes: desired.notes, intent: 'apply' });
  },

  // ---- records ------------------------------------------------------------------

  async 'record-list'({ spec, context, options }) {
    const conversationId = requireId(requireOption(options, 'conversation'), '--conversation');
    const found = await tryRead(spec, context, 'getConversationCustomattributes', { pathParams: { conversationId } });
    if (!found.ok && found.status !== 404) throw new ApiError(found.message, { status: found.status, code: found.code });
    const records = found.ok ? found.body?.results || found.body?.entities || [] : [];
    return { ok: true, conversationId, count: records.length, records: records.map((record) => maskRecord(record, options['show-values'])) };
  },

  async 'record-get'({ spec, context, options }) {
    const conversationId = requireId(requireOption(options, 'conversation'), '--conversation');
    const attributesId = requireId(requireOption(options, 'record'), '--record');
    const record = await readOperation(spec, context, 'getConversationCustomattribute', { pathParams: { conversationId, attributesId } });
    return { ok: true, record: maskRecord(record, options['show-values']) };
  },

  async 'record-put'({ spec, context, options, flags }) {
    const conversationId = requireId(requireOption(options, 'conversation'), '--conversation');
    const input = readJson(requireOption(options, 'file'), '--file');
    const records = Array.isArray(input) ? input : [input];
    assertNoInlineSecrets(records, '--file');
    checkRecordIds(records, '--file');
    if (options['secret-env']) {
      if (records.length !== 1) throw new Error('--secret-env works with a single record file.');
      injectSecrets(records[0], options['secret-env'], context.env);
    }
    if (options.schema) {
      const schema = await resolveSchema(spec, context, options.schema);
      for (const record of records) if (record.schemaId === undefined) record.schemaId = schema.id;
    }
    const operationId = Array.isArray(input) ? 'putConversationCustomattributesBulk' : 'putConversationCustomattributes';
    const warnings = recordSizeWarnings(records);
    const result = await executeRequest(spec, context, operationId, { pathParams: { conversationId }, body: Array.isArray(input) ? records : records[0] }, flags, { records: records.length });
    return finishRecordWrite(result, warnings, options['show-values']);
  },

  async 'record-patch'({ spec, context, options, flags }) {
    const conversationId = requireId(requireOption(options, 'conversation'), '--conversation');
    const input = readJson(requireOption(options, 'file'), '--file');
    assertNoInlineSecrets(input, '--file');
    const records = Array.isArray(input) ? input : [input];
    checkRecordIds(records, '--file');
    const warnings = recordSizeWarnings(records);
    const operationId = Array.isArray(input) ? 'patchConversationCustomattributesBulk' : 'patchConversationCustomattributes';
    const result = await executeRequest(spec, context, operationId, { pathParams: { conversationId }, body: input }, flags, { records: records.length });
    return finishRecordWrite(result, warnings, options['show-values']);
  },

  async 'record-delete'({ spec, context, options, flags }) {
    const conversationId = requireId(requireOption(options, 'conversation'), '--conversation');
    const attributesId = requireId(requireOption(options, 'record'), '--record');
    return executeRequest(spec, context, 'deleteConversationCustomattribute', { pathParams: { conversationId, attributesId } }, flags);
  },

  async 'record-search'({ spec, context, options }) {
    let body;
    let schema = null;
    if (options.file) {
      const mixed = usesSearchFlags(options);
      if (mixed.length) throw new Error(`Use --file or criteria flags, not both (got --${mixed.join(', --')}).`);
      body = readJson(options.file, '--file');
    } else {
      if (options.schema !== undefined) schema = await resolveSchema(spec, context, options.schema, { allowDeleted: true });
      body = buildSearchBody(options, { schemaId: schema?.id });
    }
    if (options['page-size'] !== undefined) body.pageSize = parseInteger(options['page-size'], '--page-size', { min: 1, max: 100 });
    if (options['page-number'] !== undefined) body.pageNumber = parseInteger(options['page-number'], '--page-number', { min: 1 });
    const warnings = checkSearchBody(body);
    const response = await readOperation(spec, context, 'postConversationsCustomattributesSearch', { body });
    const expand = Array.isArray(body.expand) ? body.expand : [];
    return {
      ok: true,
      ...(schema ? { schema: { id: schema.id, title: schema.jsonSchema?.title ?? null } } : {}),
      criteria: { reserved: body.queryReservedFields?.length || 0, custom: body.queryCustomAttributes?.length || 0 },
      expand,
      ...summarizeSearch(response, body, options['show-values']),
      warnings: warnings.length ? warnings : undefined,
      notes: [
        'Search is index-backed: a record written seconds ago may not be found yet; read it with record-get.',
        ...(expand.includes('conversation') && !options['show-values'] ? ['The expanded conversation holds participant data and is masked to its id; add --show-values only when the user asks.'] : []),
      ],
    };
  },
};

function finishRecordWrite(result, warnings, showValues) {
  if (warnings.length) result.warnings = warnings;
  if (!showValues && result.plan?.body) {
    const body = result.plan.body;
    result.plan.body = Array.isArray(body) ? body.map((record) => maskRecord(record, false)) : maskRecord(body, false);
  }
  const bulk = result.dryRun === false ? summarizeBulkResponse(result.response) : null;
  if (bulk) {
    result.response = bulk;
    if (bulk.failed) {
      result.ok = false;
      result.error = `${bulk.failed} of ${bulk.results.length} records failed; Genesys answers bulk writes with 200 and reports each record's status in response.results.`;
    }
  }
  return result;
}

// ---- offline commands --------------------------------------------------------------

const OFFLINE_HANDLERS = {
  dialect() {
    return {
      ok: true,
      document: { $schema: 'http://json-schema.org/draft-04/schema#', keys: ['$schema', 'title', 'description', 'required', 'properties'] },
      field: { base: ['allOf: [{ "$ref": "#/definitions/<core type>" }]', 'title', 'description'], noTypeKeyword: true },
      coreTypes: DEFAULT_CORE_TYPES,
      limits: DEFAULT_LIMITS,
      rules: [
        'The schema name is jsonSchema.title; it must be unique across enabled schemas.',
        'Fields added after creation must be optional (not in required).',
        'Disabled schemas still count toward the 50-schema limit.',
        'List items must be single tokens (no whitespace): the list core type pattern is ^[\\S]+$.',
        'Documented, warned only: enum values hold letters, digits and spaces; enum titles and field titles are unique; string fields set minLength and maxLength; uniqueItems only changes from true to false.',
        'Currency limits (documented, warned only): properties.amount { _minValue, _maxValue } as decimal strings of at most 17 characters, properties.currencyType { minLength, maxLength } between 3 and 5.',
        'Flows are pinned to the schema version they were built with: republish them after a schema update (stale-consumers lists them).',
      ],
      source: 'Captured from the live limits and coretypes endpoints (2026-10-14) and the Genesys CA Schema Management documentation (2026-11); online commands use the org\'s values.',
    };
  },

  validate(options) {
    const desired = loadDesired(options);
    const lint = withNavigatorReview(lintSchemaDocument(desired.jsonSchema, {}), desired.jsonSchema, options);
    const hints = [
      'Run with --online --expect-org <orgId> to check title uniqueness and org limits too.',
      ...(options.navigator ? [] : ['Add --navigator if the schema is (or will be) bound as Navigator short-term memory.']),
      ...(options['ava-binding'] ? [] : ['Add --ava-binding if an AVA will read or write its fields.']),
    ];
    return {
      ok: lintPassed(lint.errors, lint.warnings, options),
      mode: 'offline',
      ...(options.navigator ? { navigator: true } : {}),
      ...(options['ava-binding'] ? { avaBinding: true } : {}),
      errors: lint.errors,
      warnings: lint.warnings,
      notes: desired.notes,
      fields: fieldTable(desired.jsonSchema),
      next: hints.join(' '),
    };
  },

  scaffold(options) {
    const title = requireOption(options, 'title');
    if (!options.field?.length) throw new Error('scaffold needs at least one --field name:type[:Title][:key=value].');
    const properties = {};
    for (const spec of options.field) {
      const [name, field] = scaffoldField(spec);
      if (properties[name]) throw new Error(`--field ${name} is given twice.`);
      properties[name] = field;
    }
    const jsonSchema = { $schema: 'http://json-schema.org/draft-04/schema#', title, ...(options.description ? { description: options.description } : {}), properties };
    if (options.required) jsonSchema.required = String(options.required).split(',').map((item) => item.trim()).filter(Boolean);
    const document = { enabled: true, jsonSchema };
    const lint = lintSchemaDocument(jsonSchema, {});
    const output = { ok: lint.errors.length === 0, errors: lint.errors, warnings: lint.warnings };
    if (options.out) output.file = writeOutputFile(options.out, `${JSON.stringify(document, null, 2)}\n`, { force: Boolean(options.force) });
    else output.document = document;
    return output;
  },

  diff(options) {
    const next = normalizeDocument(readJson(requireOption(options, 'file'), '--file'));
    const previous = normalizeDocument(readJson(requireOption(options, 'against'), '--against'));
    const changes = compareSchemas(previous.jsonSchema, next.jsonSchema);
    return { ok: changes.errors.length === 0, changes, enabledChange: previous.enabled !== next.enabled ? { from: previous.enabled, to: next.enabled } : null };
  },
};

function specInfo(spec) {
  const meta = spec[SUBSET_MARKER];
  const index = buildOperationIndex(spec);
  return {
    ok: true,
    source: meta.canonicalSource,
    fetchedAt: meta.fetchedAt,
    sourceSha256: meta.sourceSha256,
    operations: index.size,
    unstableOperations: meta.unstableOperations,
    groups: meta.groups,
    license: spec.info?.license || null,
  };
}

function describeOperation(spec, operationId) {
  const entry = buildOperationIndex(spec).get(operationId);
  if (!entry) throw new Error(`Operation is not allowlisted: ${String(operationId).slice(0, 80)}`);
  const parameters = [...entry.pathParameters, ...(entry.operation.parameters || [])].map((parameter) => ({
    name: parameter.name,
    in: parameter.in,
    required: Boolean(parameter.required),
    type: parameter.type || parameter.schema?.$ref?.split('/').pop() || parameter.schema?.type || null,
  }));
  return {
    operationId,
    method: entry.method.toUpperCase(),
    path: entry.apiPath,
    summary: entry.operation.summary || '',
    safety: safetyClassOf(spec, operationId),
    unstable: Boolean(entry.operation['x-gc-unstable']),
    verified: entry.operation['x-gc-verified'] || undefined,
    permissions: entry.operation['x-inin-requires-permissions']?.permissions || [],
    parameters,
  };
}

const ONLINE_COMMANDS = new Set(Object.keys(HANDLERS));

async function runCommand(command, options, dependencies = {}) {
  const spec = dependencies.spec || loadSubset(options.spec);
  if (!command || ['help', '--help', '-h'].includes(command) || options.help) return { text: HELP };
  if (command === 'spec-info') return specInfo(spec);
  if (command === 'describe') return { ok: true, operation: describeOperation(spec, requireOption(options, 'operation-id')) };
  if (command === 'harness-entries') {
    if (options.credentials === 'env') throw new Error('harness-entries reads mcp.json; it does not apply to --credentials env.');
    const listing = (dependencies.listHarnessEntries || listHarnessEntries)({ configPath: options['mcp-config'] });
    return {
      ok: true,
      mcpConfig: listing.configPath,
      entries: listing.entries,
      next: listing.entries.length > 1
        ? 'Use the entry whose MCP server is enabled in this chat, or ask the user which org to use; then run whoami --mcp-server "<entry name>".'
        : 'Run whoami and confirm the org with the user.',
    };
  }
  if (OFFLINE_HANDLERS[command] && !(command === 'validate' && options.online)) return OFFLINE_HANDLERS[command](options);
  if (!ONLINE_COMMANDS.has(command)) throw new Error(`Unknown command: ${String(command).slice(0, 40)}. Run "help".`);
  if (command === 'search' && !options['allow-unstable']) {
    throw new Error('search uses an Unstable Genesys API (not in the public spec). Pass --allow-unstable, or use list.');
  }
  if (command !== 'whoami' && !options['expect-org']) throw new Error(ORG_CONFIRMATION_REQUIRED);

  const context = createContext(options, dependencies);
  const flags = flagsFrom(options);
  context.identity = await resolveIdentity(spec, context, options);
  return HANDLERS[command]({ spec, context, options, flags });
}

function finalText(result) {
  const text = result.text !== undefined ? result.text : `${JSON.stringify(result, null, 2)}\n`;
  return scrubText(text, secretsOf(getActiveContext()));
}

async function main() {
  try {
    const { command, options } = parseArgs(process.argv.slice(2));
    const result = await runCommand(command, options);
    process.stdout.write(finalText(result));
    if (result && result.ok === false) process.exitCode = 1;
  } catch (error) {
    const output = error instanceof ApiError ? error.toJSON() : { name: error?.name || 'Error', message: sanitizedText(String(error?.message || error), secretsOf(getActiveContext())) };
    const text = `${JSON.stringify({ ok: false, error: sanitizedValue(output, secretsOf(getActiveContext())) }, null, 2)}\n`;
    process.stderr.write(scrubText(text, secretsOf(getActiveContext())));
    process.exitCode = 1;
  }
}

if (require.main === module) main();

module.exports = { HANDLERS, HELP, OFFLINE_HANDLERS, finalText, runCommand, schemaUsage };
