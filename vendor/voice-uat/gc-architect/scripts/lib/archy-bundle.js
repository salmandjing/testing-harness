'use strict';

// Local stand-in for the Archy preprocessor's file includes. Archy lets a flow
// embed objects and arrays from other YAML files:
//
//   - ref: ./common.yaml#/common/tasks/task[sayGoodbye]/actions/disconnect[bye]
//   - refArray: ./common.yaml#/common/tasks/task[playNums]/actions
//
// The Genesys import job (POST /api/v2/flows/jobs) takes one file, so includes
// are resolved here and the bundled flow is written back as a single YAML file.
// Included files are read only from inside includeRoot and only as .yaml/.yml,
// because whatever is bundled gets uploaded to Genesys Cloud.

const fs = require('fs');
const path = require('path');
const { parseYaml, stringifyYaml } = require('./yaml-lite');
const { MAX_YAML_BYTES, applySubstitutions } = require('./archy');

const MAX_INCLUDE_FILES = 50;
const MAX_INCLUDE_DEPTH = 10;
const INCLUDE_EXTENSIONS = new Set(['.yaml', '.yml']);
const POINTER_SEGMENT = /\/([^/[\]]+)(?:\[([^\]]*)\])?/y;

class IncludeError extends Error {
  constructor(message, details = {}) {
    super(message);
    this.name = 'IncludeError';
    this.problems = details;
  }
}

function isPlainObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function includeSpec(item) {
  if (!isPlainObject(item)) return null;
  const keys = Object.keys(item);
  if (keys.length !== 1 || (keys[0] !== 'ref' && keys[0] !== 'refArray')) return null;
  const value = item[keys[0]];
  if (typeof value !== 'string' || !value.includes('#')) return null;
  return { kind: keys[0], value };
}

function hasIncludes(value) {
  if (Array.isArray(value)) return value.some((item) => includeSpec(item) || hasIncludes(item));
  if (!isPlainObject(value)) return false;
  if (includeSpec(value)) return true;
  return Object.values(value).some(hasIncludes);
}

function parsePointer(pointer, where) {
  if (!pointer.startsWith('/')) throw new IncludeError(`${where}: the part after # must start with "/".`);
  const segments = [];
  POINTER_SEGMENT.lastIndex = 0;
  let position = 0;
  while (position < pointer.length) {
    POINTER_SEGMENT.lastIndex = position;
    const match = POINTER_SEGMENT.exec(pointer);
    if (!match) throw new IncludeError(`${where}: cannot read the path after # at character ${position + 1}.`);
    segments.push({ name: match[1], id: match[2] });
    position = POINTER_SEGMENT.lastIndex;
  }
  return segments;
}

// Walk a pointer such as /common/tasks/task[id]/actions. A bracketed segment
// selects the array element { <name>: { refId: <id>, ... } } and yields the whole
// element (so a referenced action keeps its action key); the next plain segment
// then reads inside that element's body.
function navigate(document, segments, where) {
  let current = document;
  let wrapped = null;
  for (const segment of segments) {
    const container = wrapped ? current[wrapped] : current;
    if (segment.id === undefined) {
      if (!isPlainObject(container) || !Object.prototype.hasOwnProperty.call(container, segment.name)) {
        throw new IncludeError(`${where}: "${segment.name}" does not exist at that point of the referenced file.`);
      }
      current = container[segment.name];
      wrapped = null;
      continue;
    }
    if (!Array.isArray(container)) throw new IncludeError(`${where}: "${segment.name}[${segment.id}]" must select from a list.`);
    const found = container.filter((item) => isPlainObject(item) && isPlainObject(item[segment.name]) && String(item[segment.name].refId) === segment.id);
    if (found.length !== 1) {
      throw new IncludeError(`${where}: ${found.length === 0 ? 'no' : 'more than one'} "${segment.name}" with refId "${segment.id}" in the referenced list.`);
    }
    current = found[0];
    wrapped = segment.name;
  }
  return current;
}

function clone(value) {
  return value === undefined ? undefined : JSON.parse(JSON.stringify(value));
}

/**
 * Resolve every ref/refArray include reachable from the main flow file and
 * return the bundled document. readText(absolutePath) returns file text.
 */
function bundleFlowFile(mainFile, options = {}) {
  const readText = options.readText || ((file) => fs.readFileSync(file, 'utf8'));
  const substitutions = options.substitutions || {};
  const maxFiles = options.maxFiles || MAX_INCLUDE_FILES;
  const mainPath = path.resolve(mainFile);
  const includeRoot = fs.realpathSync(path.resolve(options.includeRoot || path.dirname(mainPath)));
  const documents = new Map();
  const applied = new Set();
  const files = [];

  function relativeName(file) {
    return path.relative(includeRoot, file).split(path.sep).join('/') || path.basename(file);
  }

  function load(file) {
    if (documents.has(file)) return documents.get(file);
    if (documents.size >= maxFiles) throw new IncludeError(`More than ${maxFiles} files are included; refusing to continue.`);
    const text = readText(file);
    if (Buffer.byteLength(text, 'utf8') > MAX_YAML_BYTES) throw new IncludeError(`${relativeName(file)} exceeds ${MAX_YAML_BYTES} bytes.`);
    const substituted = applySubstitutions(text, substitutions);
    substituted.applied.forEach((name) => applied.add(name));
    let document;
    try {
      document = parseYaml(substituted.text);
    } catch (caught) {
      throw new IncludeError(`${relativeName(file)}: ${caught.message}`, { file: relativeName(file), line: caught.line });
    }
    documents.set(file, document);
    files.push(relativeName(file));
    return document;
  }

  function targetFile(fromFile, filePart, where) {
    if (!filePart) return fromFile;
    if (path.isAbsolute(filePart) || /^[A-Za-z]:/.test(filePart)) throw new IncludeError(`${where}: use a path relative to the including file.`);
    const candidate = path.resolve(path.dirname(fromFile), filePart);
    if (!INCLUDE_EXTENSIONS.has(path.extname(candidate).toLowerCase())) throw new IncludeError(`${where}: only .yaml and .yml files can be included.`);
    if (!fs.existsSync(candidate)) throw new IncludeError(`${where}: ${filePart} does not exist.`);
    const real = fs.realpathSync(candidate);
    const inside = path.relative(includeRoot, real);
    if (inside.startsWith('..') || path.isAbsolute(inside)) {
      throw new IncludeError(`${where}: ${filePart} is outside the include root; pass --include-root to allow a wider folder.`);
    }
    return real;
  }

  function resolveValue(value, fromFile, stack) {
    if (Array.isArray(value)) {
      const output = [];
      for (const item of value) {
        const spec = includeSpec(item);
        if (spec && spec.kind === 'refArray') {
          const resolved = resolveInclude(spec, fromFile, stack);
          if (!Array.isArray(resolved)) throw new IncludeError(`refArray ${spec.value} does not point at a list.`);
          output.push(...resolved);
        } else if (spec) output.push(resolveInclude(spec, fromFile, stack));
        else output.push(resolveValue(item, fromFile, stack));
      }
      return output;
    }
    if (!isPlainObject(value)) return value;
    const spec = includeSpec(value);
    if (spec) {
      if (spec.kind === 'refArray') throw new IncludeError(`refArray ${spec.value} must be an item of a list.`);
      return resolveInclude(spec, fromFile, stack);
    }
    const output = {};
    for (const [key, child] of Object.entries(value)) output[key] = resolveValue(child, fromFile, stack);
    return output;
  }

  function resolveInclude(spec, fromFile, stack) {
    const where = `${relativeName(fromFile)}: ${spec.kind} ${spec.value}`;
    const hash = spec.value.indexOf('#');
    const filePart = spec.value.slice(0, hash).trim();
    const pointer = spec.value.slice(hash + 1).trim();
    const file = targetFile(fromFile, filePart, where);
    if (spec.kind === 'refArray' && file === fromFile) throw new IncludeError(`${where}: Archy only embeds arrays from a different file.`);
    const key = `${file}#${pointer}`;
    if (stack.includes(key)) throw new IncludeError(`${where}: include cycle detected.`);
    if (stack.length >= MAX_INCLUDE_DEPTH) throw new IncludeError(`${where}: includes nest more than ${MAX_INCLUDE_DEPTH} levels deep.`);
    const target = navigate(load(file), parsePointer(pointer, where), where);
    return resolveValue(clone(target), file, [...stack, key]);
  }

  const mainDocument = load(mainPath);
  const included = hasIncludes(mainDocument);
  const bundled = included ? resolveValue(mainDocument, mainPath, [mainPath]) : mainDocument;
  return {
    document: bundled,
    bundled: included,
    files,
    includeRoot,
    applied: [...applied].sort(),
    unused: Object.keys(substitutions).filter((name) => !applied.has(name)).sort(),
    text: included ? stringifyYaml(bundled) : null,
  };
}

module.exports = {
  IncludeError,
  MAX_INCLUDE_DEPTH,
  MAX_INCLUDE_FILES,
  bundleFlowFile,
  hasIncludes,
  includeSpec,
  navigate,
  parsePointer,
};
