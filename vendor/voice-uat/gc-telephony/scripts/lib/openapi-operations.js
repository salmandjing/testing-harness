'use strict';

const fs = require('fs');
const path = require('path');

const HTTP_METHODS = new Set(['get', 'post', 'put', 'patch', 'delete', 'head', 'options']);
const WRITE_METHODS = new Set(['post', 'put', 'patch', 'delete']);
const MAX_PAGE_SIZE = 100;
const DEFAULT_PAGE_SIZE = 25;
const SUBSET_MARKER = 'x-gc-telephony';

// POSTs that only read: searches and street address validation store nothing.
const READ_SHAPED_IDS = new Set([
  'postTelephonyProvidersEdgesSitesSearch',
  'postTelephonyProvidersEdgesTrunkbasesettingsSearch',
  'postTelephonyProvidersEdgesTrunksSearch',
  'postTelephonyProvidersEdgesAddressvalidation',
  'postLocationsSearch',
  'postUsersSearch',
]);

// Writes whose blast radius is larger than the record they name: they take
// calls down (reboots, service state, unpairing, software updates), change
// connectivity for every trunk or phone that inherits the record (sites, edge
// groups, trunk bases, phone bases, logical interfaces, certificate
// authorities, site connections, number plans, outbound routes), or are
// org-wide (telephony settings, alertable presences, voicemail policy, fraud
// prefixes, default greetings, disaster-recovery number routing and links).
const HIGH_IMPACT_IDS = new Set([
  'putTelephonyProvidersEdgesSite',
  'deleteTelephonyProvidersEdgesSite',
  'putTelephonyProvidersEdgesSiteNumberplans',
  'postTelephonyProvidersEdgesSiteOutboundroutes',
  'putTelephonyProvidersEdgesSiteOutboundroute',
  'deleteTelephonyProvidersEdgesSiteOutboundroute',
  'putTelephonyProvidersEdgesSiteSiteconnections',
  'patchTelephonyProvidersEdgesSiteSiteconnections',
  'putTelephonyProvidersEdge',
  'deleteTelephonyProvidersEdge',
  'postTelephonyProvidersEdgeReboot',
  'postTelephonyProvidersEdgeStatuscode',
  'postTelephonyProvidersEdgeUnpair',
  'postTelephonyProvidersEdgeSoftwareupdate',
  'deleteTelephonyProvidersEdgeSoftwareupdate',
  'postTelephonyProvidersEdgeOfflineconfiguration',
  'postTelephonyProvidersEdgeLogicalinterfaces',
  'putTelephonyProvidersEdgeLogicalinterface',
  'deleteTelephonyProvidersEdgeLogicalinterface',
  'putTelephonyProvidersEdgesEdgegroup',
  'deleteTelephonyProvidersEdgesEdgegroup',
  'putTelephonyProvidersEdgesEdgegroupEdgetrunkbase',
  'putTelephonyProvidersEdgesTrunkbasesetting',
  'deleteTelephonyProvidersEdgesTrunkbasesetting',
  'putTelephonyProvidersEdgesPhonebasesetting',
  'deleteTelephonyProvidersEdgesPhonebasesetting',
  'postTelephonyProvidersEdgesPhoneReboot',
  'postTelephonyProvidersEdgesPhonesReboot',
  'putTelephonyProvidersEdgesDidpool',
  'deleteTelephonyProvidersEdgesDidpool',
  'putTelephonyProvidersEdgesExtensionpool',
  'deleteTelephonyProvidersEdgesExtensionpool',
  'postTelephonyProvidersEdgesCertificateauthorities',
  'putTelephonyProvidersEdgesCertificateauthority',
  'deleteTelephonyProvidersEdgesCertificateauthority',
  'putTelephonyProvidersEdgesAlertablepresences',
  'deleteTelephonyProvidersEdgesAlertablepresences',
  'putTelephonySettings',
  'putVoicemailPolicy',
  'putGreetingsDefaults',
  'postTelephonyPrefixesBulk',
  'postTelephonyNumbersRouting',
  'postTelephonyNumbersRoutingAll',
  'postTelephonyNumbersRoutingReset',
  'postTelephonyOrganizationLink',
  'deleteTelephonyOrganizationLinkTargetOrganizationId',
  'patchTelephonyOrganizationLinkApproveRequestingOrganizationId',
  'deleteLocation',
]);

// Not DELETE verbs, but they cannot be taken back: unpairing detaches a
// physical Edge from the org, and the disaster-recovery calls move or reset
// the routing of every number at once.
const DESTRUCTIVE_IDS = new Set([
  'postTelephonyProvidersEdgeUnpair',
  'postTelephonyNumbersRoutingAll',
  'postTelephonyNumbersRoutingReset',
]);

function defaultSubsetPath() {
  return path.resolve(__dirname, '..', '..', 'references', 'openapi', 'telephony.openapi.json');
}

function loadSubset(filePath = defaultSubsetPath()) {
  const spec = JSON.parse(fs.readFileSync(filePath, 'utf8'));
  if (spec.swagger !== '2.0' || !spec[SUBSET_MARKER]) {
    throw new Error('Bundled gc-telephony OpenAPI subset is invalid.');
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
  if (schema.enum && !schema.enum.includes(value)) {
    throw new Error(`${name} must be one of: ${schema.enum.join(', ')}.`);
  }
}

/**
 * Unknown keys are rejected rather than ignored: a typo would otherwise be
 * dropped by the server and reported back as a successful update. A merged
 * update body is validated with allowUnknown, because the live record it was
 * built from may carry fields the definition does not document; the caller's
 * own overrides are validated strictly beforehand.
 */
function validateSchema(spec, value, rawSchema, name = 'body', depth = 0, options = {}) {
  if (depth > 40) throw new Error('OpenAPI schema nesting exceeds validation limit.');
  const schema = resolveRef(spec, rawSchema || {});
  if (schema.allOf) {
    for (const item of schema.allOf) validateSchema(spec, value, item, name, depth + 1, options);
    return;
  }
  assertScalar(name, value, schema);
  if (value === null || value === undefined) return;
  if (schema.type === 'object' && !schema.properties && !schema.additionalProperties) return;
  if (schema.type === 'array') {
    if (!Array.isArray(value)) throw new Error(`${name} must be an array.`);
    for (let index = 0; index < value.length; index += 1) {
      validateSchema(spec, value[index], schema.items || {}, `${name}[${index}]`, depth + 1, options);
    }
    return;
  }
  if (schema.type === 'object' || schema.properties) {
    if (typeof value !== 'object' || Array.isArray(value)) throw new Error(`${name} must be an object.`);
    if (!options.skipRequired) {
      for (const required of schema.required || []) {
        if (schema.properties?.[required]?.readOnly) continue;
        if (value[required] === undefined || value[required] === null) {
          throw new Error(`${name}.${required} is required.`);
        }
      }
    }
    for (const [key, child] of Object.entries(value)) {
      if (schema.properties?.[key]) {
        validateSchema(spec, child, schema.properties[key], `${name}.${key}`, depth + 1, options);
      } else if (schema.additionalProperties && typeof schema.additionalProperties === 'object') {
        validateSchema(spec, child, schema.additionalProperties, `${name}.${key}`, depth + 1, options);
      } else if (schema.properties && !schema.additionalProperties && !options.allowUnknown) {
        throw new Error(`${name}.${key} is not a property of this request.`);
      }
    }
  }
}

function operationParameters(entry) {
  return [...entry.pathParameters, ...(entry.operation.parameters || [])];
}

function coerceQueryValue(value, parameter) {
  if (parameter.type === 'string' && typeof value === 'number' && Number.isFinite(value)) return String(value);
  if (parameter.type === 'string' && typeof value === 'boolean') return String(value);
  if (typeof value !== 'string') return value;
  if (parameter.type === 'integer' && /^-?\d+$/.test(value)) return Number(value);
  if (parameter.type === 'boolean' && (value === 'true' || value === 'false')) return value === 'true';
  if (parameter.type === 'array') return value.split(',').map((item) => item.trim()).filter(Boolean);
  return value;
}

function matchEnumCase(value, allowed) {
  if (!allowed || typeof value !== 'string' || allowed.includes(value)) return value;
  const match = allowed.find((item) => String(item).toLowerCase() === value.toLowerCase());
  return match === undefined ? value : match;
}

function formatQueryArray(name, value, parameter) {
  if (!Array.isArray(value)) return value;
  const format = parameter.collectionFormat || 'csv';
  if (format === 'multi') return value;
  const separators = { csv: ',', ssv: ' ', tsv: '\t', pipes: '|' };
  const separator = separators[format];
  if (!separator) throw new Error(`Unsupported collectionFormat for ${name}: ${format}`);
  return value.join(separator);
}

/** Build a validated request for an allowlisted operation. */
function validateAndBuild(spec, operationId, inputs = {}, options = {}) {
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
    const value = query[name];
    if (parameter.required && (value === undefined || value === null || value === '')) {
      throw new Error(`Missing required query parameter: ${name}`);
    }
    if (parameter.type !== 'array') assertScalar(`query.${name}`, value, parameter);
    if (value !== undefined && value !== null) {
      const itemEnum = parameter.items?.enum;
      if (itemEnum) {
        for (const item of Array.isArray(value) ? value : [value]) {
          if (!itemEnum.includes(item)) throw new Error(`query.${name} values must be one of: ${itemEnum.join(', ')}.`);
        }
      }
      query[name] = formatQueryArray(`query.${name}`, value, parameter);
    }
  }
  if (allowedQuery.has('pageSize') && query.pageSize !== undefined) {
    query.pageSize = Math.min(Math.max(Number(query.pageSize) || DEFAULT_PAGE_SIZE, 1), MAX_PAGE_SIZE);
  }
  if (bodyParameter?.required && inputs.body === undefined) throw new Error(`${operationId} requires a request body.`);
  if (!bodyParameter && inputs.body !== undefined) throw new Error(`${operationId} does not accept a request body.`);
  if (bodyParameter && inputs.body !== undefined) {
    validateSchema(spec, inputs.body, bodyParameter.schema, 'body', 0, { allowUnknown: Boolean(options.allowUnknown) });
  }

  return {
    operationId,
    apiPath,
    method: entry.method.toUpperCase(),
    query,
    body: inputs.body,
    summary: entry.operation.summary || '',
    permissions: entry.operation['x-inin-requires-permissions'] || null,
  };
}

/** extra.highImpact / extra.destructive let a command raise the class for a request-specific reason. */
function classifySafety(request, extra = {}) {
  const method = request.method.toLowerCase();
  const write = WRITE_METHODS.has(method) && !READ_SHAPED_IDS.has(request.operationId);
  const destructive = write && (method === 'delete' || DESTRUCTIVE_IDS.has(request.operationId) || Boolean(extra.destructive));
  const bulk = Array.isArray(request.body) && request.body.length > 50;
  const highImpact = write && (HIGH_IMPACT_IDS.has(request.operationId) || bulk || Boolean(extra.highImpact));
  return { write, destructive, highImpact, reasons: extra.reasons || [] };
}

function safetyClassOf(spec, operationId) {
  const entry = buildOperationIndex(spec).get(operationId);
  if (!entry) return null;
  const safety = classifySafety({ operationId, method: entry.method.toUpperCase(), body: undefined });
  if (!safety.write) return READ_SHAPED_IDS.has(operationId) ? 'read (POST query)' : 'read';
  if (safety.destructive && safety.highImpact) return 'destructive + high-impact';
  if (safety.destructive) return 'destructive';
  if (safety.highImpact) return 'high-impact';
  return 'write';
}

function requiredConfirmations(safety) {
  const flags = [];
  if (safety.write) flags.push('--confirm-apply');
  if (safety.destructive) flags.push('--confirm-delete');
  if (safety.highImpact) flags.push('--confirm-high-impact');
  return flags;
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
  HIGH_IMPACT_IDS,
  MAX_PAGE_SIZE,
  READ_SHAPED_IDS,
  SUBSET_MARKER,
  buildOperationIndex,
  classifySafety,
  defaultSubsetPath,
  loadSubset,
  missingConfirmations,
  operationParameters,
  requiredConfirmations,
  resolveRef,
  safetyClassOf,
  validateAndBuild,
  validateSchema,
};
