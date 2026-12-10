'use strict';

// Workflow inputs and outputs: the Archy variable types a workflow declares,
// the input schema Genesys publishes for it, and the input contract a caller
// (an event trigger, a scheduled trigger, another flow, flow-launch) expects it
// to satisfy. Nothing here knows about trigger topics: a contract file names
// the inputs, and the skill that knows the caller (gc-triggers) writes it.

const WORKFLOW_IO_VERIFIED_ON = '2026-10-21';
const CONTRACT_KIND = 'workflow-input-contract';
const FLOW_VARIABLE = /^Flow\.[A-Za-z_][A-Za-z0-9_]*$/;
const JSON_PATH_SEGMENT = /^[A-Za-z_][A-Za-z0-9_]*$/;
const JSON_DATA = 'Flow.jsonData';

// Archy variable and Update Data statement keys per value type. Evidence
// "export" means the key was read from exported workflows on
// WORKFLOW_IO_VERIFIED_ON; "convention" keys follow the same naming and have
// not been observed yet (the import job reports the property if one is wrong).
const VARIABLE_TYPES = Object.freeze({
  string: { variable: 'stringVariable', collection: 'stringCollectionVariable', statement: 'string', collectionStatement: 'stringCollection', schema: 'archString', evidence: 'export', collectionEvidence: 'export', convert: 'ToString' },
  integer: { variable: 'integerVariable', collection: 'integerCollectionVariable', statement: 'integer', collectionStatement: 'integerCollection', schema: 'archInteger', evidence: 'export', collectionEvidence: 'convention', convert: 'ToInt' },
  decimal: { variable: 'decimalVariable', collection: 'decimalCollectionVariable', statement: 'decimal', collectionStatement: 'decimalCollection', schema: 'archDecimal', evidence: 'convention', collectionEvidence: 'convention', convert: 'ToDecimal' },
  boolean: { variable: 'booleanVariable', collection: 'booleanCollectionVariable', statement: 'boolean', collectionStatement: 'booleanCollection', schema: 'archBoolean', evidence: 'convention', collectionEvidence: 'convention', convert: 'ToBool' },
  datetime: { variable: 'dateTimeVariable', collection: 'dateTimeCollectionVariable', statement: 'dateTime', collectionStatement: 'dateTimeCollection', schema: 'archDateTime', evidence: 'convention', collectionEvidence: 'convention', convert: 'ToDateTime' },
  duration: { variable: 'durationVariable', collection: 'durationCollectionVariable', statement: 'duration', collectionStatement: 'durationCollection', schema: 'archDuration', evidence: 'convention', collectionEvidence: 'convention', convert: 'ToDuration' },
  json: { variable: 'jsonVariable', collection: 'jsonCollectionVariable', statement: 'json', collectionStatement: 'jsonCollection', schema: 'archJSON', evidence: 'export', collectionEvidence: 'convention', convert: null },
});

const TYPE_BY_ARCHY_KEY = new Map(Object.entries(VARIABLE_TYPES).flatMap(([type, entry]) => [
  [entry.variable, { type, collection: false, evidence: entry.evidence }],
  [entry.collection, { type, collection: true, evidence: entry.collectionEvidence }],
]));
const TYPE_BY_SCHEMA = new Map(Object.entries(VARIABLE_TYPES).map(([type, entry]) => [entry.schema, type]));

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function firstKey(item) {
  return isPlainObject(item) ? Object.keys(item)[0] : null;
}

function typeLabel(entry) {
  if (!entry || !entry.type) return 'unknown';
  return `${entry.type}${entry.collection ? '[]' : ''}`;
}

/** "string", "integer[]", "json" ... -> { type, collection }. */
function parseTypeSpec(text, where) {
  const raw = String(text ?? '').trim().toLowerCase();
  const collection = raw.endsWith('[]');
  const type = collection ? raw.slice(0, -2) : raw;
  if (!VARIABLE_TYPES[type]) throw new Error(`${where}: unknown type "${text}". Use one of ${Object.keys(VARIABLE_TYPES).join(', ')}, with [] for a collection.`);
  return { type, collection };
}

/** "jsonData" or "Flow.jsonData" -> "Flow.jsonData". Inputs and outputs live in the Flow scope. */
function flowVariableName(text, where) {
  const raw = String(text ?? '').trim();
  const name = raw.startsWith('Flow.') ? raw : `Flow.${raw}`;
  if (!FLOW_VARIABLE.test(name)) throw new Error(`${where}: "${raw}" is not a valid Flow variable name (letters, digits and underscores; inputs and outputs use the Flow. scope).`);
  return name;
}

/** "name:type" (type optional when a contract supplies it). */
function parseDeclaration(text, where, typeOf = () => null) {
  const raw = String(text ?? '');
  const colon = raw.lastIndexOf(':');
  const namePart = colon > 0 ? raw.slice(0, colon) : raw;
  const name = flowVariableName(namePart, where);
  if (colon > 0) return { name, ...parseTypeSpec(raw.slice(colon + 1), where) };
  const known = typeOf(name);
  if (!known) throw new Error(`${where}: "${raw}" needs a type (name:type), for example jsonData:json or conversationId:string.`);
  return { name, type: known.type, collection: known.collection };
}

function contractEntries(list, where) {
  if (list === undefined) return null;
  if (!Array.isArray(list)) throw new Error(`${where} must be an array.`);
  return list.map((item, index) => {
    if (!isPlainObject(item)) throw new Error(`${where}[${index}] must be an object with name and type.`);
    const name = flowVariableName(item.name, `${where}[${index}].name`);
    return { name, ...parseTypeSpec(item.type, `${where}[${index}].type`) };
  });
}

/**
 * Validates a workflow input contract:
 *   required  inputs the workflow must declare (for example Flow.jsonData: json)
 *   available inputs the caller can set; inputs outside required + available stay NOT_SET
 *   reserved  names the caller sends, so a workflow variable with that name must be an input
 * caller is free text naming who launches the workflow (shown in reports only).
 */
function readContract(data, where = 'Input contract') {
  if (!isPlainObject(data)) throw new Error(`${where} must be a JSON object.`);
  if (data.kind !== undefined && data.kind !== CONTRACT_KIND) throw new Error(`${where}.kind must be "${CONTRACT_KIND}".`);
  if (data.version !== undefined && data.version !== 1) throw new Error(`${where}.version ${data.version} is not supported (expected 1).`);
  const required = contractEntries(data.required, `${where}.required`) || [];
  const available = contractEntries(data.available, `${where}.available`);
  let reserved = [];
  if (data.reserved !== undefined) {
    if (!Array.isArray(data.reserved)) throw new Error(`${where}.reserved must be an array of names.`);
    reserved = data.reserved.map((name, index) => flowVariableName(name, `${where}.reserved[${index}]`));
  }
  const caller = typeof data.caller === 'string' ? data.caller.slice(0, 300) : null;
  return { caller, required, available, reserved };
}

function mergeContract(contract, extraRequired = []) {
  if (!contract && !extraRequired.length) return null;
  const base = contract || { caller: null, required: [], available: null, reserved: [] };
  const required = [...base.required];
  for (const item of extraRequired) if (!required.some((entry) => entry.name === item.name)) required.push(item);
  return { ...base, required };
}

function contractTypeOf(contract) {
  return (name) => [...(contract?.required || []), ...(contract?.available || [])].find((entry) => entry.name === name) || null;
}

/** Variables declared at flow level in Archy YAML. */
function declaredFlowVariables(flow) {
  const output = [];
  for (const item of Array.isArray(flow?.variables) ? flow.variables : []) {
    const key = firstKey(item);
    const body = key ? item[key] : null;
    if (!isPlainObject(body) || typeof body.name !== 'string') continue;
    const known = TYPE_BY_ARCHY_KEY.get(key) || null;
    output.push({
      name: body.name,
      key,
      type: known?.type || null,
      collection: known?.collection || false,
      evidence: known?.evidence || null,
      isInput: body.isInput === true,
      isOutput: body.isOutput === true,
    });
  }
  return output;
}

/** Inputs or outputs from a published JSON schema (flow.inputSchema / version.inputSchema). */
function schemaVariables(schema) {
  if (!isPlainObject(schema) || !isPlainObject(schema.properties)) return [];
  return Object.entries(schema.properties).map(([name, property]) => {
    const isArray = property?.type === 'array';
    const ref = isArray ? property.items?.$ref : property?.$ref;
    const definition = typeof ref === 'string' ? ref.split('/').pop() : null;
    return { name, type: TYPE_BY_SCHEMA.get(definition) || null, collection: isArray, schemaType: definition || property?.type || null };
  });
}

function sameType(left, right) {
  return left.type === right.type && Boolean(left.collection) === Boolean(right.collection);
}

/**
 * Compares the inputs a workflow declares with a contract. variables carry
 * isInput; a published schema lists inputs only, so reserved-name conflicts
 * (non-input variables) can only be checked from YAML.
 */
function checkContract(variables, contract, { fromSchema = false } = {}) {
  const problems = [];
  const warnings = [];
  const byName = new Map(variables.map((variable) => [variable.name, variable]));
  const inputs = variables.filter((variable) => fromSchema || variable.isInput);
  for (const wanted of contract.required) {
    const found = byName.get(wanted.name);
    if (!found) problems.push({ rule: 'workflow.input-missing', name: wanted.name, expected: typeLabel(wanted), message: `${wanted.name} (${typeLabel(wanted)}) is not declared; the caller needs it as an input.` });
    else if (!fromSchema && !found.isInput) problems.push({ rule: 'workflow.input-not-input', name: wanted.name, message: `${wanted.name} is declared but not marked isInput: true, so the caller cannot set it.` });
    else if (found.type && !sameType(found, wanted)) problems.push({ rule: 'workflow.input-type', name: wanted.name, expected: typeLabel(wanted), found: typeLabel(found), message: `${wanted.name} is ${typeLabel(found)}; the caller sends ${typeLabel(wanted)}.` });
  }
  if (contract.available) {
    const offered = new Map([...contract.required, ...contract.available].map((entry) => [entry.name, entry]));
    for (const input of inputs) {
      const entry = offered.get(input.name);
      if (!entry) {
        const nearMatch = [...offered.keys()].find((name) => name.toLowerCase() === input.name.toLowerCase());
        warnings.push({ rule: 'workflow.input-unfed', name: input.name, nearMatch: nearMatch || undefined, message: nearMatch
          ? `${input.name} differs only in letter case from ${nearMatch}; names are case-sensitive, so it stays NOT_SET.`
          : `${input.name} is an input the caller never sets; it stays NOT_SET.` });
      } else if (input.type && !sameType(input, entry) && !contract.required.some((item) => item.name === input.name)) {
        problems.push({ rule: 'workflow.input-type', name: input.name, expected: typeLabel(entry), found: typeLabel(input), message: `${input.name} is ${typeLabel(input)}; the caller sends ${typeLabel(entry)}.` });
      }
    }
  }
  if (!fromSchema) {
    for (const name of contract.reserved) {
      const found = byName.get(name);
      if (found && !found.isInput) problems.push({ rule: 'workflow.reserved-name', name, message: `${name} is a non-input variable with the name of a field the caller sends; the workflow does not run. Mark it isInput: true or rename it.` });
    }
  }
  return { problems, warnings };
}

/**
 * Lint rules for workflow YAML. Without a contract only the Flow.jsonData
 * shape is checked: a trigger with data format Json needs exactly that input.
 */
function lintWorkflow(flow, contract, error, warn) {
  const variables = declaredFlowVariables(flow);
  const jsonData = variables.find((variable) => variable.name === JSON_DATA);
  if (jsonData && !jsonData.isInput) warn('workflow.jsondata-not-input', `${JSON_DATA} is declared but not marked isInput: true. A trigger with data format Json sends the event into it and is disabled when it is not an input.`);
  if (jsonData && jsonData.type && jsonData.type !== 'json') warn('workflow.jsondata-type', `${JSON_DATA} is ${typeLabel(jsonData)}; triggers with data format Json need it as a JSON variable (jsonVariable).`);
  const unverified = [...new Set(variables.filter((variable) => variable.evidence === 'convention').map((variable) => variable.key))];
  if (unverified.length) warn('workflow.variable-unverified', `Variable key(s) ${unverified.join(', ')} follow Archy naming but were not observed in an export (verified: jsonVariable, stringVariable, integerVariable, stringCollectionVariable on ${WORKFLOW_IO_VERIFIED_ON}). If the import job rejects one, create the variable in Architect, export, and copy its key.`);
  const summary = {
    inputs: variables.filter((variable) => variable.isInput).map((variable) => ({ name: variable.name, type: typeLabel(variable) })),
    outputs: variables.filter((variable) => variable.isOutput).map((variable) => ({ name: variable.name, type: typeLabel(variable) })),
    jsonDataInput: Boolean(jsonData && jsonData.isInput && jsonData.type === 'json'),
  };
  if (contract) {
    const { problems, warnings } = checkContract(variables, contract);
    for (const item of problems) error(item.rule, item.message, { name: item.name });
    for (const item of warnings) warn(item.rule, item.message, { name: item.name });
    summary.contract = { caller: contract.caller, required: contract.required.length, available: contract.available ? contract.available.length : null, reserved: contract.reserved.length, problems: problems.length, warnings: warnings.length };
  }
  return summary;
}

/** --json-field <path>=<Flow.variable>[:type]: one Update Data statement reading Flow.jsonData. */
function parseJsonField(text, where) {
  const match = /^([^=]+)=([^:]+)(?::(.+))?$/.exec(String(text ?? '').trim());
  if (!match) throw new Error(`${where} must be <path>=<Flow.variable>[:type], for example conversationId=Flow.conversation_id or queue.id=Flow.queue_id:string; got "${text}".`);
  const segments = match[1].trim().split('.');
  if (!segments.every((segment) => JSON_PATH_SEGMENT.test(segment))) throw new Error(`${where}: "${match[1]}" must be property names joined by dots (no array indexes or wildcards).`);
  const variable = flowVariableName(match[2], where);
  const { type, collection } = parseTypeSpec(match[3] || 'string', where);
  if (collection) throw new Error(`${where}: collections cannot be read with GetJsonObjectProperty in one statement; read the JSON array (type json) and loop over it.`);
  return { path: segments, variable, type };
}

function jsonPropertyExpression(pathSegments, source = JSON_DATA) {
  return pathSegments.reduce((expression, segment) => `GetJsonObjectProperty(${expression}, ${JSON.stringify(segment)})`, source);
}

function extractionExpression(field) {
  const read = jsonPropertyExpression(field.path);
  const convert = VARIABLE_TYPES[field.type].convert;
  return convert ? `${convert}(${read})` : read;
}

function variableItem({ name, type, collection }, { isInput = false, isOutput = false } = {}) {
  const entry = VARIABLE_TYPES[type];
  return { [collection ? entry.collection : entry.variable]: { name, initialValue: { noValue: true }, isInput, isOutput } };
}

/**
 * Builds the variables and the initial state of a workflow from declarations:
 * inputs, outputs, and fields read out of Flow.jsonData. Returns the new
 * workflow body (the template's own variables and logic are replaced).
 */
function workflowFromDeclarations(base, { inputs = [], outputs = [], jsonFields = [], reserved = [] }) {
  const flow = { ...base };
  const seen = new Map();
  const add = (declaration, flags) => {
    const previous = seen.get(declaration.name);
    if (previous) {
      if (!sameType(previous.declaration, declaration)) throw new Error(`${declaration.name} is declared twice with different types (${typeLabel(previous.declaration)} and ${typeLabel(declaration)}).`);
      Object.assign(previous.flags, { isInput: previous.flags.isInput || flags.isInput, isOutput: previous.flags.isOutput || flags.isOutput });
      return;
    }
    seen.set(declaration.name, { declaration, flags: { ...flags } });
  };
  for (const input of inputs) add(input, { isInput: true });
  for (const output of outputs) add(output, { isOutput: true });
  if (jsonFields.length) {
    const source = seen.get(JSON_DATA);
    if (!source || !source.flags.isInput || source.declaration.type !== 'json' || source.declaration.collection) {
      throw new Error(`--json-field reads ${JSON_DATA}; declare it as an input first (--input-var jsonData:json, or a contract that requires it).`);
    }
  }
  for (const field of jsonFields) {
    if (field.variable === JSON_DATA) throw new Error(`--json-field cannot write ${JSON_DATA}.`);
    if (reserved.includes(field.variable) && !seen.get(field.variable)?.flags.isInput) {
      throw new Error(`--json-field target ${field.variable} has the name of a field the caller sends; a non-input variable with that name stops the workflow. Choose another name.`);
    }
    add({ name: field.variable, type: field.type, collection: false }, {});
  }
  if (!seen.size) throw new Error('Nothing to declare: pass --input-var, --output-var, --json-field or --input-contract.');
  flow.variables = [...seen.values()].map(({ declaration, flags }) => variableItem(declaration, flags));
  const actions = [];
  if (jsonFields.length) {
    actions.push({
      updateData: {
        name: 'Read the input JSON',
        statements: jsonFields.map((field) => ({ [VARIABLE_TYPES[field.type].statement]: { variable: field.variable, value: { exp: extractionExpression(field) } } })),
      },
    });
  }
  actions.push({ endWorkflow: { name: 'End Workflow' } });
  flow.startUpRef = '/workflow/states/state[Initial State_10]';
  flow.states = [{ state: { name: 'Initial State', refId: 'Initial State_10', actions } }];
  delete flow.tasks;
  return flow;
}

/** Inputs removed, added or retyped between two declarations (YAML before and after an import). */
function inputChanges(before, after) {
  const beforeInputs = new Map(before.filter((variable) => variable.isInput).map((variable) => [variable.name, variable]));
  const afterAll = new Map(after.map((variable) => [variable.name, variable]));
  const afterInputs = new Map(after.filter((variable) => variable.isInput).map((variable) => [variable.name, variable]));
  const removed = [];
  const retyped = [];
  for (const [name, variable] of beforeInputs) {
    const next = afterInputs.get(name);
    if (!next) removed.push({ name, type: typeLabel(variable), now: afterAll.has(name) ? 'not an input' : 'removed' });
    else if (variable.type && next.type && !sameType(variable, next)) retyped.push({ name, from: typeLabel(variable), to: typeLabel(next) });
  }
  const added = [...afterInputs.keys()].filter((name) => !beforeInputs.has(name));
  return { removed, retyped, added, breaking: removed.length + retyped.length > 0 };
}

/** Checks flow-launch inputData against the published input schema. */
function checkLaunchInputs(inputData, schemaInputs) {
  const known = new Map(schemaInputs.map((input) => [input.name, input]));
  const unknown = [];
  const notes = [];
  for (const [name, value] of Object.entries(inputData)) {
    const input = known.get(name);
    if (!input) {
      const nearMatch = [...known.keys()].find((candidate) => candidate.toLowerCase() === name.toLowerCase() || candidate.toLowerCase() === `flow.${name}`.toLowerCase());
      unknown.push({ name, didYouMean: nearMatch || undefined });
      continue;
    }
    if (input.collection && !Array.isArray(value)) notes.push(`${name} is a ${typeLabel(input)} collection; pass a JSON array in --input-file.`);
    else if (!input.collection && input.type === 'json' && (value === null || typeof value !== 'object')) notes.push(`${name} is JSON; pass an object in --input-file.`);
    else if (!input.collection && ['integer', 'decimal'].includes(input.type) && typeof value === 'string') notes.push(`${name} is ${input.type}; --input sends "${value}" as a string, use --input-file for a number.`);
    else if (!input.collection && input.type === 'boolean' && typeof value === 'string') notes.push(`${name} is boolean; --input sends "${value}" as a string, use --input-file for true/false.`);
  }
  return { unknown, notes, declared: schemaInputs.map((input) => ({ name: input.name, type: typeLabel(input) })) };
}

module.exports = {
  CONTRACT_KIND,
  JSON_DATA,
  VARIABLE_TYPES,
  WORKFLOW_IO_VERIFIED_ON,
  checkContract,
  checkLaunchInputs,
  contractTypeOf,
  declaredFlowVariables,
  extractionExpression,
  flowVariableName,
  inputChanges,
  lintWorkflow,
  mergeContract,
  parseDeclaration,
  parseJsonField,
  parseTypeSpec,
  readContract,
  schemaVariables,
  typeLabel,
  workflowFromDeclarations,
};
