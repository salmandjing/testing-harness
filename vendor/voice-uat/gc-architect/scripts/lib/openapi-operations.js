'use strict';

const fs = require('fs');
const path = require('path');

const HTTP_METHODS = new Set(['get', 'post', 'put', 'patch', 'delete', 'head', 'options']);
const WRITE_METHODS = new Set(['post', 'put', 'patch', 'delete']);
const MAX_PAGE_SIZE = 100;
const DEFAULT_PAGE_SIZE = 25;

// POSTs that only read. They start an export or a history/report job, or
// carry a query in the body, and change no configuration, so they run without
// confirmation like any GET.
const READ_SHAPED_IDS = new Set([
  'postFlowsExportJobs',
  'postFlowsValidateJobs',
  'postFlowHistory',
  'postArchitectPromptHistory',
  'postArchitectSystempromptHistory',
  'postFlowsInstancesQuery',
  'postFlowsInstancesJobs',
  'postFlowsDatatableExportJobs',
  'postAnalyticsFlowexecutionsAggregatesQuery',
  'postAnalyticsFlowexecutionsAggregatesJobs',
  'postAnalyticsFlowsAggregatesQuery',
  'postAnalyticsFlowsAggregatesJobs',
  'postAnalyticsFlowsObservationsQuery',
  'postAnalyticsFlowsActivityQuery',
  'postJourneyFlowsPathsQuery',
  'postUsersSearch',
  'postTaskmanagementWorktypesQuery',
  'postTaskmanagementWorkbinsQuery',
]);

// Operations that run flow or bot logic. A workflow or bot can call data
// actions, write external systems and message customers, so a "test run" is
// never side-effect free.
const EXECUTES_LOGIC_IDS = new Set([
  'postFlowsExecutions',
  'postTextbotsBotflowsSessions',
  'postTextbotsBotflowsSessionTurns',
  'postTextbotsBotsExecute',
]);

// Operations whose blast radius is larger than the single record they name:
// they change what live interactions experience (published flows, IVR number
// routing, schedules, emergency re-routing, prompts and grammars used by
// published flows), change org-wide defaults, execute logic, or rename things
// other flows reference by name.
const HIGH_IMPACT_IDS = new Set([
  ...EXECUTES_LOGIC_IDS,
  // Flow lifecycle. Archy import jobs create or overwrite and publish.
  'postFlowsJobs',
  'postFlowsActionsPublish',
  'postFlowsActionsDeactivate',
  'postFlowsActionsRevert',
  'postFlowsActionsUnlock',
  'putFlow',
  'deleteFlow',
  'deleteFlows',
  // Inbound call routing: an IVR claims DNIS numbers and picks the flow.
  'postArchitectIvrs',
  'putArchitectIvr',
  'deleteArchitectIvr',
  'putArchitectIvrIdentityresolution',
  // Open/closed/holiday decisions in every flow that evaluates them.
  'putArchitectSchedule',
  'deleteArchitectSchedule',
  'putArchitectSchedulegroup',
  'deleteArchitectSchedulegroup',
  // An enabled emergency group re-routes every call on its IVRs.
  'postArchitectEmergencygroups',
  'putArchitectEmergencygroup',
  'deleteArchitectEmergencygroup',
  // Prompts are referenced by name; audio changes are heard immediately.
  'putArchitectPrompt',
  'deleteArchitectPrompt',
  'deleteArchitectPrompts',
  'putArchitectPromptResource',
  'deleteArchitectPromptResource',
  'deleteArchitectPromptResourceAudio',
  // System prompt overrides apply to every flow in the org.
  'postArchitectSystempromptResources',
  'putArchitectSystempromptResource',
  'deleteArchitectSystempromptResource',
  // Grammars used by published flows.
  'patchArchitectGrammar',
  'deleteArchitectGrammar',
  'patchArchitectGrammarLanguage',
  'deleteArchitectGrammarLanguage',
  'postArchitectGrammarLanguageFilesDtmf',
  'postArchitectGrammarLanguageFilesVoice',
  'deleteArchitectGrammarLanguageFilesDtmf',
  'deleteArchitectGrammarLanguageFilesVoice',
  // Data table schema changes and deletes break Data Table Lookup actions.
  'putFlowsDatatable',
  'deleteFlowsDatatable',
  // Milestones and outcomes are referenced by published flows.
  'deleteFlowsMilestone',
  // Org-wide flow diagnostics and execution-history retention.
  'putFlowsInstancesSettingsLoglevelsDefault',
  'deleteFlowsInstancesSettingsLoglevelsDefault',
  'patchFlowsInstancesSettingsExecutiondata',
  // Dependency tracking rebuild is org-wide and long-running.
  'postArchitectDependencytrackingBuild',
  // Workitem flow rules start flows automatically.
  'postTaskmanagementWorktypeFlowsDatebasedRules',
  'patchTaskmanagementWorktypeFlowsDatebasedRule',
  'deleteTaskmanagementWorktypeFlowsDatebasedRule',
  'postTaskmanagementWorktypeFlowsOnattributechangeRules',
  'patchTaskmanagementWorktypeFlowsOnattributechangeRule',
  'deleteTaskmanagementWorktypeFlowsOnattributechangeRule',
  'postTaskmanagementWorktypeFlowsOncreateRules',
  'patchTaskmanagementWorktypeFlowsOncreateRule',
  'deleteTaskmanagementWorktypeFlowsOncreateRule',
]);

// Non-DELETE verbs that discard work irreversibly: revert throws away the
// saved draft of a flow.
const DESTRUCTIVE_IDS = new Set([
  'postFlowsActionsRevert',
]);

// A CSV import in ReplaceAll mode deletes every row that is not in the file.
const REPLACE_ALL_IMPORT_IDS = new Set(['postFlowsDatatableImportCsvJobs']);

function defaultSubsetPath() {
  return path.resolve(__dirname, '..', '..', 'references', 'openapi', 'architect.openapi.json');
}

function loadSubset(filePath = defaultSubsetPath()) {
  const spec = JSON.parse(fs.readFileSync(filePath, 'utf8'));
  if (spec.swagger !== '2.0' || !spec['x-gc-architect']) {
    throw new Error('Bundled Architect OpenAPI subset is invalid.');
  }
  return spec;
}

const indexCache = new WeakMap();

function buildOperationIndex(spec) {
  if (indexCache.has(spec)) return indexCache.get(spec);
  const output = new Map();
  for (const [apiPath, pathItem] of Object.entries(spec.paths || {})) {
    for (const [method, operation] of Object.entries(pathItem || {})) {
      if (!HTTP_METHODS.has(method.toLowerCase()) || !operation?.operationId) continue;
      output.set(operation.operationId, {
        apiPath,
        method: method.toLowerCase(),
        operation,
        pathParameters: pathItem.parameters || [],
      });
    }
  }
  indexCache.set(spec, output);
  return output;
}

function resolveRef(spec, value) {
  if (!value?.$ref) return value;
  const prefix = '#/definitions/';
  if (!value.$ref.startsWith(prefix)) throw new Error(`Unsupported OpenAPI reference: ${value.$ref}`);
  const definition = spec.definitions?.[value.$ref.slice(prefix.length)];
  if (!definition) throw new Error(`Missing OpenAPI definition: ${value.$ref}`);
  return definition;
}

function assertScalar(name, value, schema) {
  if (value === null || value === undefined) return;
  const type = schema.type;
  if (type === 'string' && typeof value !== 'string') throw new Error(`${name} must be a string.`);
  if (type === 'integer' && !Number.isInteger(value)) throw new Error(`${name} must be an integer.`);
  if (type === 'number' && typeof value !== 'number') throw new Error(`${name} must be a number.`);
  if (type === 'boolean' && typeof value !== 'boolean') throw new Error(`${name} must be a boolean.`);
  // Some boolean query parameters (includeFullRoles) list their enum as the strings "true"/"false".
  if (schema.enum && !schema.enum.includes(value) && !(type === 'boolean' && schema.enum.includes(String(value)))) {
    throw new Error(`${name} must be one of: ${schema.enum.join(', ')}.`);
  }
  if (typeof value === 'string' && schema.minLength && value.length < schema.minLength) {
    throw new Error(`${name} is shorter than ${schema.minLength} characters.`);
  }
  if (typeof value === 'string' && schema.maxLength && value.length > schema.maxLength) {
    throw new Error(`${name} is longer than ${schema.maxLength} characters.`);
  }
  if (typeof value === 'number' && schema.minimum !== undefined && value < schema.minimum) {
    throw new Error(`${name} must be at least ${schema.minimum}.`);
  }
  if (typeof value === 'number' && schema.maximum !== undefined && value > schema.maximum) {
    throw new Error(`${name} must be at most ${schema.maximum}.`);
  }
  if (Array.isArray(value) && schema.maxItems && value.length > schema.maxItems) {
    throw new Error(`${name} exceeds maximum item count ${schema.maxItems}.`);
  }
  if (Array.isArray(value) && schema.minItems && value.length < schema.minItems) {
    throw new Error(`${name} needs at least ${schema.minItems} items.`);
  }
}

// Jackson's JsonNode leaks into the spec as an object of boolean flags
// ("array", "null", "textual"...). Values typed with it are free-form JSON.
// JsonSchemaDocument is a JSON Schema: data table schemas and flow input and
// output schemas carry arbitrary schema keywords ("x-...", "$id", "format",
// "minLength", nested "items") that the definition does not list.
const FREE_FORM_REFS = new Set(['#/definitions/JsonNode', '#/definitions/JsonSchemaDocument']);

// Unknown keys are rejected rather than ignored: a typo in --set would
// otherwise be dropped by the server and reported back as a successful update.
// Required properties marked readOnly are skipped because Genesys marks the
// server-assigned id of some request bodies as both.
function validateSchema(spec, value, rawSchema, name = 'body', depth = 0) {
  if (depth > 40) throw new Error('OpenAPI schema nesting exceeds validation limit.');
  if (FREE_FORM_REFS.has(rawSchema?.$ref)) return;
  const schema = resolveRef(spec, rawSchema || {});
  if (schema.allOf) {
    for (const item of schema.allOf) validateSchema(spec, value, item, name, depth + 1);
    return;
  }
  assertScalar(name, value, schema);
  if (value === null || value === undefined) return;
  // The Genesys definition renders Java Object (data table row values, flow
  // input maps) as a bare object type, which accepts any JSON value.
  if (schema.type === 'object' && !schema.properties && !schema.additionalProperties) return;
  if (schema.type === 'array') {
    if (!Array.isArray(value)) throw new Error(`${name} must be an array.`);
    for (let index = 0; index < value.length; index += 1) {
      validateSchema(spec, value[index], schema.items || {}, `${name}[${index}]`, depth + 1);
    }
    return;
  }
  if (schema.type === 'object' || schema.properties) {
    if (typeof value !== 'object' || Array.isArray(value)) throw new Error(`${name} must be an object.`);
    for (const required of schema.required || []) {
      if (schema.properties?.[required]?.readOnly) continue;
      if (value[required] === undefined || value[required] === null) {
        throw new Error(`${name}.${required} is required.`);
      }
    }
    for (const [key, child] of Object.entries(value)) {
      if (schema.properties?.[key]) {
        validateSchema(spec, child, schema.properties[key], `${name}.${key}`, depth + 1);
      } else if (schema.additionalProperties && typeof schema.additionalProperties === 'object') {
        validateSchema(spec, child, schema.additionalProperties, `${name}.${key}`, depth + 1);
      } else if (schema.properties && !schema.additionalProperties) {
        throw new Error(`${name}.${key} is not a property of this request.`);
      }
    }
  }
}

// Keeps only what a request schema declares and does not mark readOnly. A GET
// response carries server-maintained fields (version metadata, lock holders,
// dates), so a merge must be projected onto the request schema before it is
// sent back.
function projectToSchema(spec, value, rawSchema, depth = 0) {
  if (depth > 40 || value === null || value === undefined) return value;
  if (FREE_FORM_REFS.has(rawSchema?.$ref)) return value;
  const schema = resolveRef(spec, rawSchema || {});
  if (schema.allOf) {
    return schema.allOf.reduce((acc, item) => ({ ...acc, ...projectToSchema(spec, value, item, depth + 1) }), {});
  }
  if (schema.type === 'array') {
    return Array.isArray(value) ? value.map((item) => projectToSchema(spec, item, schema.items || {}, depth + 1)) : value;
  }
  if (schema.properties && value && typeof value === 'object' && !Array.isArray(value)) {
    const output = {};
    for (const [key, child] of Object.entries(value)) {
      const property = schema.properties[key];
      if (!property || property.readOnly) continue;
      output[key] = projectToSchema(spec, child, property, depth + 1);
    }
    return output;
  }
  return value;
}

function operationParameters(entry) {
  return [...entry.pathParameters, ...(entry.operation.parameters || [])];
}

function bodySchemaFor(spec, operationId) {
  const entry = buildOperationIndex(spec).get(operationId);
  if (!entry) throw new Error(`Operation is not allowlisted: ${operationId}`);
  return operationParameters(entry).find((parameter) => parameter.in === 'body')?.schema || null;
}

function queryParameterNames(spec, operationId) {
  const entry = buildOperationIndex(spec).get(operationId);
  if (!entry) return [];
  return operationParameters(entry).filter((parameter) => parameter.in === 'query').map((parameter) => parameter.name);
}

function pagingMode(spec, operationId) {
  const names = new Set(queryParameterNames(spec, operationId));
  if (names.has('after')) return 'after';
  if (names.has('cursor')) return 'cursor';
  if (names.has('pageNumber')) return 'page';
  return names.has('pageSize') ? 'size-only' : 'none';
}

// A Swagger array query parameter is only sent as repeated keys when its
// collectionFormat is "multi"; anything else must be flattened before transport.
function formatQueryArray(name, value, parameter) {
  if (!Array.isArray(value)) return value;
  const format = parameter.collectionFormat || 'csv';
  if (format === 'multi') return value;
  const separators = { csv: ',', ssv: ' ', tsv: '\t', pipes: '|' };
  const separator = separators[format];
  if (!separator) throw new Error(`Unsupported collectionFormat for ${name}: ${format}`);
  return value.join(separator);
}

function coerceQueryValue(value, parameter) {
  if (parameter.type === 'string' && typeof value === 'number' && Number.isFinite(value)) return String(value);
  if (typeof value !== 'string') return value;
  if (parameter.type === 'integer' && /^-?\d+$/.test(value)) return Number(value);
  if (parameter.type === 'number' && value.trim() !== '' && Number.isFinite(Number(value))) return Number(value);
  if (parameter.type === 'boolean' && (value === 'true' || value === 'false')) return value === 'true';
  if (parameter.type === 'array') return value.split(',').map((item) => item.trim()).filter(Boolean);
  return value;
}

// Some flow filters take lowercase enums (getFlows type) and others uppercase
// (dependency tracking objectType); accept either case from the caller.
function matchEnumCase(value, allowed) {
  if (!allowed || typeof value !== 'string' || allowed.includes(value)) return value;
  const match = allowed.find((item) => String(item).toLowerCase() === value.toLowerCase());
  return match === undefined ? value : match;
}

function validateAndBuild(spec, operationId, inputs = {}) {
  const entry = buildOperationIndex(spec).get(operationId);
  if (!entry) throw new Error(`Operation is not allowlisted: ${operationId}`);
  if (entry.operation.deprecated) throw new Error(`Deprecated operation is blocked: ${operationId}`);
  const pathParams = inputs.pathParams || {};
  const query = { ...(inputs.query || {}) };
  const allowedPath = new Map();
  const allowedQuery = new Map();
  let bodyParameter = null;
  for (const parameter of operationParameters(entry)) {
    if (parameter.in === 'path') allowedPath.set(parameter.name, parameter);
    if (parameter.in === 'query') allowedQuery.set(parameter.name, parameter);
    if (parameter.in === 'body') bodyParameter = parameter;
  }
  for (const key of Object.keys(pathParams)) {
    if (!allowedPath.has(key)) throw new Error(`Unknown path parameter for ${operationId}: ${key}`);
  }
  for (const key of Object.keys(query)) {
    if (!allowedQuery.has(key)) {
      throw new Error(`Unknown query parameter for ${operationId}: ${key}. Allowed: ${[...allowedQuery.keys()].join(', ') || 'none'}.`);
    }
  }
  let apiPath = entry.apiPath;
  for (const [name, parameter] of allowedPath) {
    const value = pathParams[name];
    if (parameter.required && (value === undefined || value === null || value === '')) {
      throw new Error(`Missing required path parameter: ${name}`);
    }
    assertScalar(`path.${name}`, value, parameter);
    apiPath = apiPath.replace(`{${name}}`, encodeURIComponent(String(value)));
  }
  if (apiPath.includes('{')) throw new Error(`Not all path parameters were resolved for ${operationId}.`);
  for (const [name, parameter] of allowedQuery) {
    if (query[name] !== undefined) query[name] = coerceQueryValue(query[name], parameter);
    if (parameter.type !== 'array' && query[name] !== undefined) query[name] = matchEnumCase(query[name], parameter.enum);
    if (parameter.type === 'array' && Array.isArray(query[name])) {
      query[name] = query[name].map((item) => matchEnumCase(item, parameter.items?.enum));
    }
    const value = query[name];
    if (parameter.required && (value === undefined || value === null || value === ''
      || (Array.isArray(value) && value.length === 0))) {
      throw new Error(`Missing required query parameter: ${name}`);
    }
    if (parameter.type !== 'array') assertScalar(`query.${name}`, value, parameter);
    if (value !== undefined && value !== null) {
      if (parameter.type === 'array' && !Array.isArray(value)) {
        throw new Error(`query.${name} must be an array.`);
      }
      const itemEnum = parameter.items?.enum;
      if (itemEnum) {
        for (const item of Array.isArray(value) ? value : [value]) {
          if (!itemEnum.includes(item)) {
            throw new Error(`query.${name} values must be one of: ${itemEnum.join(', ')}.`);
          }
        }
      }
      query[name] = formatQueryArray(`query.${name}`, value, parameter);
    }
  }
  if (allowedQuery.has('pageSize')) {
    const parameter = allowedQuery.get('pageSize');
    const ceiling = Math.min(parameter.maximum ?? MAX_PAGE_SIZE, MAX_PAGE_SIZE);
    const size = Math.min(Math.max(Number(query.pageSize) || DEFAULT_PAGE_SIZE, 1), ceiling);
    query.pageSize = parameter.type === 'string' ? String(size) : size;
  }
  if (bodyParameter?.required && inputs.body === undefined) throw new Error(`${operationId} requires a request body.`);
  if (!bodyParameter && inputs.body !== undefined) throw new Error(`${operationId} does not accept a request body.`);
  if (bodyParameter && inputs.body !== undefined) validateSchema(spec, inputs.body, bodyParameter.schema, 'body');

  return {
    operationId,
    apiPath,
    method: entry.method.toUpperCase(),
    query,
    body: inputs.body,
    summary: entry.operation.summary || '',
    scopes: (entry.operation.security || []).flatMap((item) => Object.values(item).flat()),
    permissions: entry.operation['x-inin-requires-permissions'] || null,
  };
}

function nestedArrayCount(value) {
  if (Array.isArray(value)) return value.length + value.reduce((sum, item) => sum + nestedArrayCount(item), 0);
  if (value && typeof value === 'object') {
    return Object.values(value).reduce((sum, item) => sum + nestedArrayCount(item), 0);
  }
  return 0;
}

function classifySafety(request) {
  const method = request.method.toLowerCase();
  const readShaped = READ_SHAPED_IDS.has(request.operationId);
  const write = WRITE_METHODS.has(method) && !readShaped;
  const replaceAll = REPLACE_ALL_IMPORT_IDS.has(request.operationId) && request.body?.importMode === 'ReplaceAll';
  const destructive = method === 'delete' || DESTRUCTIVE_IDS.has(request.operationId) || replaceAll;
  const executesLogic = EXECUTES_LOGIC_IDS.has(request.operationId);
  const highImpact = write && (HIGH_IMPACT_IDS.has(request.operationId) || replaceAll || nestedArrayCount(request.body) > 50);
  return { write, destructive, highImpact, executesLogic };
}

function safetyClassOf(spec, operationId) {
  const entry = buildOperationIndex(spec).get(operationId);
  if (!entry) return null;
  const safety = classifySafety({ operationId, method: entry.method.toUpperCase(), body: undefined });
  if (!safety.write) return READ_SHAPED_IDS.has(operationId) ? 'read (POST query/job)' : 'read';
  if (safety.destructive && safety.highImpact) return 'destructive + high-impact';
  if (safety.destructive) return 'destructive';
  if (safety.executesLogic) return 'high-impact (executes flow/bot logic)';
  if (safety.highImpact) return 'high-impact';
  if (REPLACE_ALL_IMPORT_IDS.has(operationId)) return 'write (destructive + high-impact with importMode ReplaceAll)';
  return 'write';
}

function requiredConfirmations(safety) {
  const flags = [];
  if (safety.write) flags.push('--confirm-apply');
  if (safety.destructive) flags.push('--confirm-delete');
  if (safety.highImpact) flags.push('--confirm-high-impact');
  return flags;
}

function confirmationsSatisfied(safety, flags = {}) {
  return (!safety.write || Boolean(flags.confirmApply))
    && (!safety.destructive || Boolean(flags.confirmDelete))
    && (!safety.highImpact || Boolean(flags.confirmHighImpact));
}

function missingConfirmations(safety, flags = {}) {
  return requiredConfirmations(safety).filter((flag) => {
    if (flag === '--confirm-apply') return !flags.confirmApply;
    if (flag === '--confirm-delete') return !flags.confirmDelete;
    if (flag === '--confirm-high-impact') return !flags.confirmHighImpact;
    return true;
  });
}

module.exports = {
  DEFAULT_PAGE_SIZE,
  DESTRUCTIVE_IDS,
  EXECUTES_LOGIC_IDS,
  HIGH_IMPACT_IDS,
  MAX_PAGE_SIZE,
  READ_SHAPED_IDS,
  REPLACE_ALL_IMPORT_IDS,
  bodySchemaFor,
  buildOperationIndex,
  classifySafety,
  confirmationsSatisfied,
  defaultSubsetPath,
  formatQueryArray,
  loadSubset,
  missingConfirmations,
  nestedArrayCount,
  operationParameters,
  pagingMode,
  projectToSchema,
  queryParameterNames,
  requiredConfirmations,
  resolveRef,
  safetyClassOf,
  validateAndBuild,
  validateSchema,
};
