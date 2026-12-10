'use strict';

// A dependency-free YAML reader for the subset Archy reads and writes: block
// mappings and sequences, plain / single-quoted / double-quoted scalars (which
// may span lines), literal and folded block scalars, and single-line flow
// collections. Anchors, aliases, tags and complex keys are refused with
// YamlUnsupportedError rather than guessed at, so lint can say "not checked"
// instead of reporting a wrong structure. Errors carry a line number and never
// echo the offending text, which may hold customer data.

class YamlError extends Error {
  constructor(message, line) {
    super(line ? `${message} (line ${line})` : message);
    this.name = 'YamlError';
    this.line = line || null;
  }
}

class YamlUnsupportedError extends YamlError {
  constructor(message, line) {
    super(message, line);
    this.name = 'YamlUnsupportedError';
  }
}

const NULLS = new Set(['', '~', 'null', 'Null', 'NULL']);
const TRUES = new Set(['true', 'True', 'TRUE']);
const FALSES = new Set(['false', 'False', 'FALSE']);

function resolvePlain(text) {
  if (NULLS.has(text)) return null;
  if (TRUES.has(text)) return true;
  if (FALSES.has(text)) return false;
  if (/^[-+]?[0-9]+$/.test(text)) {
    const number = Number(text);
    return Number.isSafeInteger(number) ? number : text;
  }
  if (/^0x[0-9a-fA-F]+$/.test(text)) return Number.parseInt(text.slice(2), 16);
  if (/^0o[0-7]+$/.test(text)) return Number.parseInt(text.slice(2), 8);
  if (/^[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?$/.test(text)) return Number(text);
  if (/^[-+]?\.(?:inf|Inf|INF)$/.test(text)) return text.startsWith('-') ? -Infinity : Infinity;
  if (/^\.(?:nan|NaN|NAN)$/.test(text)) return Number.NaN;
  return text;
}

function indentOf(line) {
  let count = 0;
  while (count < line.length && line[count] === ' ') count += 1;
  return count;
}

function isIgnorable(line) {
  const trimmed = line.trim();
  return trimmed === '' || trimmed.startsWith('#');
}

// Strip a trailing " # comment" from plain text. A '#' only starts a comment
// when preceded by whitespace.
function stripComment(text) {
  for (let index = 0; index < text.length; index += 1) {
    if (text[index] === '#' && (index === 0 || /\s/.test(text[index - 1]))) return text.slice(0, index).trimEnd();
  }
  return text.trimEnd();
}

const ESCAPES = {
  0: '\0', a: '\x07', b: '\b', t: '\t', '\t': '\t', n: '\n', v: '\v', f: '\f', r: '\r', e: '\x1b',
  ' ': ' ', '"': '"', '/': '/', '\\': '\\', N: '\u0085', _: '\u00a0', L: '\u2028', P: '\u2029',
};

class Reader {
  constructor(text) {
    this.lines = text.split('\n');
    this.index = 0;
  }

  get done() {
    return this.index >= this.lines.length;
  }

  lineNo() {
    return this.index + 1;
  }

  skipIgnorable() {
    while (!this.done) {
      const trimmed = this.lines[this.index].trim();
      if (trimmed === '' || trimmed.startsWith('#')) this.index += 1;
      else break;
    }
  }

  peekIndent() {
    this.skipIgnorable();
    return this.done ? -1 : indentOf(this.lines[this.index]);
  }
}

function checkUnsupported(text, line) {
  const first = text[0];
  if (first === '&') throw new YamlUnsupportedError('YAML anchors are not supported by the local linter', line);
  if (first === '*') throw new YamlUnsupportedError('YAML aliases are not supported by the local linter', line);
  if (first === '!') throw new YamlUnsupportedError('YAML tags are not supported by the local linter', line);
  if (first === '?' && (text.length === 1 || text[1] === ' ')) throw new YamlUnsupportedError('YAML complex keys are not supported by the local linter', line);
  if (first === '%' || first === '@' || first === '`') throw new YamlError('Reserved indicator at the start of a scalar', line);
}

// Parse a quoted scalar that starts at `start` in the current line and may
// continue on later lines. Returns the value and the text after the closing quote.
function readQuoted(reader, text, start, quote, line) {
  let output = '';
  let cursor = start + 1;
  let current = text;
  let pendingBreaks = 0;
  for (;;) {
    while (cursor < current.length) {
      const char = current[cursor];
      if (quote === "'" && char === "'") {
        if (current[cursor + 1] === "'") {
          output += "'";
          cursor += 2;
          continue;
        }
        return { value: output, rest: current.slice(cursor + 1) };
      }
      if (quote === '"' && char === '"') return { value: output, rest: current.slice(cursor + 1) };
      if (quote === '"' && char === '\\') {
        const next = current[cursor + 1];
        if (next === undefined) {
          // Escaped line break: join with the next line, dropping its indentation.
          cursor = current.length;
          pendingBreaks = -1;
          break;
        }
        if (next === 'x' || next === 'u' || next === 'U') {
          const width = next === 'x' ? 2 : next === 'u' ? 4 : 8;
          const hex = current.slice(cursor + 2, cursor + 2 + width);
          if (!new RegExp(`^[0-9a-fA-F]{${width}}$`).test(hex)) throw new YamlError('Invalid escape sequence in a double-quoted scalar', line);
          output += String.fromCodePoint(Number.parseInt(hex, 16));
          cursor += 2 + width;
          continue;
        }
        if (!(next in ESCAPES)) throw new YamlError('Invalid escape sequence in a double-quoted scalar', line);
        output += ESCAPES[next];
        cursor += 2;
        continue;
      }
      output += char;
      cursor += 1;
    }
    // The scalar continues on the next line (line folding).
    reader.index += 1;
    if (reader.done) throw new YamlError('Unterminated quoted scalar', line);
    current = reader.lines[reader.index];
    if (current.trim() === '') {
      if (pendingBreaks >= 0) pendingBreaks += 1;
      cursor = current.length;
      continue;
    }
    if (pendingBreaks === -1) {
      output = output.replace(/[ \t]+$/, '');
    } else {
      output = output.replace(/[ \t]+$/, '');
      output += pendingBreaks > 0 ? '\n'.repeat(pendingBreaks) : ' ';
    }
    pendingBreaks = 0;
    cursor = indentOf(current);
    while (cursor < current.length && current[cursor] === '\t') cursor += 1;
  }
}

function readBlockScalar(reader, header, parentIndent, line) {
  const match = /^([|>])([+-]?)([1-9]?)([+-]?)\s*(?:#.*)?$/.exec(header);
  if (!match) throw new YamlError('Invalid block scalar header', line);
  const style = match[1];
  const chomp = match[2] || match[4] || '';
  const explicit = match[3] ? Number(match[3]) : 0;
  reader.index += 1;
  const collected = [];
  let blockIndent = explicit ? parentIndent + explicit : 0;
  while (!reader.done) {
    const raw = reader.lines[reader.index];
    if (raw.trim() === '') {
      collected.push('');
      reader.index += 1;
      continue;
    }
    const indent = indentOf(raw);
    if (!blockIndent) {
      if (indent <= parentIndent) break;
      blockIndent = indent;
    }
    if (indent < blockIndent) break;
    collected.push(raw.slice(blockIndent));
    reader.index += 1;
  }
  let trailing = 0;
  while (collected.length && collected[collected.length - 1] === '') {
    collected.pop();
    trailing += 1;
  }
  let body;
  if (style === '|') {
    body = collected.join('\n');
  } else {
    body = '';
    for (let index = 0; index < collected.length; index += 1) {
      const current = collected[index];
      if (index === 0) {
        body = current;
        continue;
      }
      const previous = collected[index - 1];
      const moreIndented = /^[ \t]/.test(current) || /^[ \t]/.test(previous);
      if (current === '') body += '\n';
      else if (previous === '' || moreIndented) body += (previous === '' ? '' : '\n') + current;
      else body += ` ${current}`;
    }
  }
  if (!collected.length) return chomp === '+' ? '\n'.repeat(trailing) : '';
  if (chomp === '-') return body;
  if (chomp === '+') return `${body}\n${'\n'.repeat(trailing)}`;
  return `${body}\n`;
}

// ---- flow collections ---------------------------------------------------------

function parseFlow(text, line) {
  let position = 0;
  const skip = () => {
    while (position < text.length && /\s/.test(text[position])) position += 1;
  };
  const scalarUntil = (stops, stopAtColon = false) => {
    const start = position;
    while (position < text.length) {
      const char = text[position];
      if (stops.includes(char)) break;
      if (stopAtColon && char === ':' && (position + 1 >= text.length || /[\s,\]}]/.test(text[position + 1]))) break;
      position += 1;
    }
    return text.slice(start, position).trim();
  };
  const quoted = () => {
    const quote = text[position];
    let output = '';
    position += 1;
    while (position < text.length) {
      const char = text[position];
      if (quote === "'" && char === "'") {
        if (text[position + 1] === "'") {
          output += "'";
          position += 2;
          continue;
        }
        position += 1;
        return output;
      }
      if (quote === '"' && char === '"') {
        position += 1;
        return output;
      }
      if (quote === '"' && char === '\\') {
        const next = text[position + 1];
        if (next === 'x' || next === 'u' || next === 'U') {
          const width = next === 'x' ? 2 : next === 'u' ? 4 : 8;
          output += String.fromCodePoint(Number.parseInt(text.slice(position + 2, position + 2 + width), 16));
          position += 2 + width;
          continue;
        }
        if (!(next in ESCAPES)) throw new YamlError('Invalid escape sequence in a flow scalar', line);
        output += ESCAPES[next];
        position += 2;
        continue;
      }
      output += char;
      position += 1;
    }
    throw new YamlError('Unterminated quoted scalar in a flow collection', line);
  };
  const value = (stops) => {
    skip();
    const char = text[position];
    if (char === '{') return mapping();
    if (char === '[') return sequence();
    if (char === '"' || char === "'") return quoted();
    const raw = scalarUntil(stops);
    if (raw) checkUnsupported(raw, line);
    return resolvePlain(raw);
  };
  const mapping = () => {
    position += 1;
    const output = {};
    skip();
    if (text[position] === '}') {
      position += 1;
      return output;
    }
    for (;;) {
      skip();
      const key = text[position] === '"' || text[position] === "'" ? quoted() : scalarUntil([',', '}'], true);
      skip();
      let child = null;
      if (text[position] === ':') {
        position += 1;
        child = value([',', '}']);
        skip();
      }
      const name = String(key);
      if (Object.prototype.hasOwnProperty.call(output, name)) throw new YamlError('Duplicate key in a flow mapping', line);
      output[name] = child;
      if (text[position] === ',') {
        position += 1;
        continue;
      }
      if (text[position] === '}') {
        position += 1;
        return output;
      }
      throw new YamlError('Malformed flow mapping', line);
    }
  };
  const sequence = () => {
    position += 1;
    const output = [];
    skip();
    if (text[position] === ']') {
      position += 1;
      return output;
    }
    for (;;) {
      output.push(value([',', ']']));
      skip();
      if (text[position] === ',') {
        position += 1;
        continue;
      }
      if (text[position] === ']') {
        position += 1;
        return output;
      }
      throw new YamlError('Malformed flow sequence', line);
    }
  };
  const result = value([]);
  skip();
  const rest = text.slice(position).trim();
  if (rest && !rest.startsWith('#')) throw new YamlError('Unexpected text after a flow collection', line);
  return result;
}

function flowBalanced(text) {
  let depth = 0;
  let quote = null;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (quote) {
      if (quote === '"' && char === '\\') index += 1;
      else if (char === quote) quote = null;
      continue;
    }
    if (char === '"' || char === "'") quote = char;
    else if (char === '{' || char === '[') depth += 1;
    else if (char === '}' || char === ']') depth -= 1;
    else if (char === '#' && depth === 0) break;
  }
  return depth <= 0 && !quote;
}

// ---- block structure ---------------------------------------------------------

// Locate the ": " that separates a plain or quoted key from its value.
function splitKey(content, line) {
  if (content[0] === '"' || content[0] === "'") {
    const quote = content[0];
    let index = 1;
    let key = '';
    while (index < content.length) {
      const char = content[index];
      if (quote === "'" && char === "'") {
        if (content[index + 1] === "'") {
          key += "'";
          index += 2;
          continue;
        }
        break;
      }
      if (quote === '"' && char === '"') break;
      if (quote === '"' && char === '\\') {
        const next = content[index + 1];
        if (!(next in ESCAPES)) throw new YamlError('Invalid escape sequence in a quoted key', line);
        key += ESCAPES[next];
        index += 2;
        continue;
      }
      key += char;
      index += 1;
    }
    if (index >= content.length) throw new YamlError('Unterminated quoted key', line);
    const after = content.slice(index + 1);
    const colon = /^\s*:(?:\s|$)/.exec(after);
    if (!colon) return null;
    return { key, rest: after.slice(colon[0].length).trim() };
  }
  for (let index = 0; index < content.length; index += 1) {
    const char = content[index];
    if (char === '#' && index > 0 && /\s/.test(content[index - 1])) return null;
    if (char === ':' && (index + 1 === content.length || content[index + 1] === ' ' || content[index + 1] === '\t')) {
      const key = content.slice(0, index).trim();
      if (!key) return null;
      return { key, rest: content.slice(index + 1).trim() };
    }
  }
  return null;
}

function looksLikeMappingEntry(content) {
  if (content[0] === '{' || content[0] === '[') return false;
  if (content.startsWith('- ') || content === '-') return false;
  try {
    return Boolean(splitKey(content, 0));
  } catch {
    return false;
  }
}

function isSequenceLine(content) {
  return content === '-' || content.startsWith('- ');
}

function parseBlock(reader, indent) {
  reader.skipIgnorable();
  if (reader.done) return null;
  const raw = reader.lines[reader.index];
  const content = raw.slice(indent);
  if (isSequenceLine(content)) return parseSequence(reader, indent);
  if (looksLikeMappingEntry(content)) return parseMapping(reader, indent);
  // A bare scalar as a block value (for example the whole document).
  const line = reader.lineNo();
  return parseInlineValue(reader, content.trim(), indent - 1, line);
}

function parseMapping(reader, indent) {
  const output = {};
  for (;;) {
    reader.skipIgnorable();
    if (reader.done) break;
    const raw = reader.lines[reader.index];
    const current = indentOf(raw);
    if (current < indent) break;
    const line = reader.lineNo();
    if (raw.slice(0, current).includes('\t') || /^\t/.test(raw.slice(current))) throw new YamlError('Tabs are not allowed for indentation', line);
    if (current > indent) throw new YamlError('Unexpected indentation', line);
    const content = raw.slice(current);
    if (content === '---' || content === '...') break;
    if (isSequenceLine(content)) break;
    if (content[0] === '?' && (content.length === 1 || content[1] === ' ')) throw new YamlUnsupportedError('YAML complex keys are not supported by the local linter', line);
    const entry = splitKey(content, line);
    if (!entry) throw new YamlError('Expected "key: value"', line);
    if (entry.key[0] === '&' || entry.key[0] === '*' || entry.key[0] === '!') checkUnsupported(entry.key, line);
    if (Object.prototype.hasOwnProperty.call(output, entry.key)) throw new YamlError('Duplicate mapping key', line);
    output[entry.key] = parseValue(reader, entry.rest, indent, line);
  }
  return output;
}

// The value after "key:" (or after "- ") whose parent sits at parentIndent.
function parseValue(reader, rest, parentIndent, line) {
  if (rest === '' || rest.startsWith('#')) {
    reader.index += 1;
    const next = reader.peekIndent();
    if (next === -1) return null;
    const content = reader.lines[reader.index].slice(next);
    if (next > parentIndent) return parseBlock(reader, next);
    if (next === parentIndent && isSequenceLine(content)) return parseSequence(reader, parentIndent);
    return null;
  }
  return parseInlineValue(reader, rest, parentIndent, line);
}

function parseInlineValue(reader, rest, parentIndent, line) {
  checkUnsupported(rest, line);
  if (rest[0] === '|' || rest[0] === '>') return readBlockScalar(reader, rest, parentIndent < 0 ? 0 : parentIndent, line);
  if (rest[0] === '"' || rest[0] === "'") {
    // `rest` is always a suffix of the current line (key and indentation removed).
    const raw = reader.lines[reader.index];
    const base = raw.endsWith(rest) ? raw : raw.trimEnd();
    const start = base.length - rest.length;
    const { value, rest: after } = readQuoted(reader, base, start, rest[0], line);
    const tail = after.trim();
    if (tail && !tail.startsWith('#')) {
      throw new YamlError('Unexpected text after a quoted scalar', reader.lineNo());
    }
    reader.index += 1;
    return value;
  }
  if (rest[0] === '{' || rest[0] === '[') {
    let text = rest;
    while (!flowBalanced(text)) {
      reader.index += 1;
      if (reader.done) throw new YamlError('Unterminated flow collection', line);
      text += ` ${reader.lines[reader.index].trim()}`;
    }
    reader.index += 1;
    return parseFlow(text, line);
  }
  let text = stripComment(rest);
  reader.index += 1;
  // Multi-line plain scalar: continuation lines are indented past the parent.
  while (!reader.done) {
    const raw = reader.lines[reader.index];
    if (isIgnorable(raw)) {
      if (raw.trim().startsWith('#')) break;
      let look = reader.index + 1;
      while (look < reader.lines.length && reader.lines[look].trim() === '') look += 1;
      if (look >= reader.lines.length || indentOf(reader.lines[look]) <= parentIndent) break;
      const continuation = reader.lines[look].slice(indentOf(reader.lines[look]));
      if (looksLikeMappingEntry(continuation) || isSequenceLine(continuation)) break;
      text += '\n'.repeat(look - reader.index);
      reader.index = look;
      text += stripComment(reader.lines[reader.index].trim());
      reader.index += 1;
      continue;
    }
    const indent = indentOf(raw);
    if (indent <= parentIndent) break;
    const continuation = raw.slice(indent);
    if (looksLikeMappingEntry(continuation) || isSequenceLine(continuation)) {
      throw new YamlError('A scalar value cannot be followed by nested content', reader.lineNo());
    }
    text += ` ${stripComment(continuation)}`;
    reader.index += 1;
  }
  return resolvePlain(text);
}

function parseSequence(reader, indent) {
  const output = [];
  for (;;) {
    reader.skipIgnorable();
    if (reader.done) break;
    const raw = reader.lines[reader.index];
    const current = indentOf(raw);
    if (current < indent) break;
    const line = reader.lineNo();
    if (current > indent) throw new YamlError('Unexpected indentation in a sequence', line);
    const content = raw.slice(current);
    if (!isSequenceLine(content)) break;
    const after = content === '-' ? '' : content.slice(2);
    const itemOffset = after.length - after.trimStart().length;
    const itemIndent = current + 2 + itemOffset;
    const item = after.trimStart();
    if (item === '' || item.startsWith('#')) {
      reader.index += 1;
      const next = reader.peekIndent();
      if (next > current) output.push(parseBlock(reader, next));
      else output.push(null);
      continue;
    }
    if (isSequenceLine(item) || looksLikeMappingEntry(item)) {
      // Re-read the item as if it began on its own line at itemIndent.
      reader.lines[reader.index] = `${' '.repeat(itemIndent)}${item}`;
      output.push(isSequenceLine(item) ? parseSequence(reader, itemIndent) : parseMapping(reader, itemIndent));
      continue;
    }
    output.push(parseInlineValue(reader, item, current, line));
  }
  return output;
}

function parseYaml(source) {
  const text = String(source ?? '').replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n');
  const reader = new Reader(text);
  reader.skipIgnorable();
  while (!reader.done && /^(?:%|---\s*(?:#.*)?$)/.test(reader.lines[reader.index].trim())) {
    if (reader.lines[reader.index].trim().startsWith('%')) throw new YamlUnsupportedError('YAML directives are not supported by the local linter', reader.lineNo());
    reader.index += 1;
    reader.skipIgnorable();
  }
  if (reader.done) return null;
  const firstIndent = indentOf(reader.lines[reader.index]);
  const value = parseBlock(reader, firstIndent);
  reader.skipIgnorable();
  if (!reader.done) {
    const trimmed = reader.lines[reader.index].trim();
    if (trimmed === '...') return value;
    if (trimmed === '---') throw new YamlUnsupportedError('Multiple YAML documents are not supported; Archy reads one flow per file', reader.lineNo());
    throw new YamlError('Unexpected content after the document', reader.lineNo());
  }
  return value;
}

// ---- writer -------------------------------------------------------------------------
// Emits the subset parseYaml reads, in the layout Archy exports use (2-space indent,
// "- key:" sequence items). Strings that YAML 1.1 or 1.2 would read as anything other
// than the same string are double-quoted, so "yes", "no", "on", "0123" stay strings.

const YAML_SPECIAL_WORD = /^(?:true|false|yes|no|on|off|y|n|null|~)$/i;
const YAML_NUMBER_LIKE = /^(?:[-+]?(?:\d[\d_]*(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?|[-+]?\.(?:inf|nan)|0[xXoObB][0-9a-fA-F_]+|\d+(?::\d+)+)$/i;

function needsQuotes(text) {
  if (text === '') return true;
  if (/^\s|\s$/.test(text)) return true;
  if (/[\u0000-\u001f\u007f\u2028\u2029]/.test(text)) return true;
  if (/^[-?:,[\]{}#&*!|>'"%@`]/.test(text)) return true;
  if (/: |:$| #|\{\{|[[\]{}]|^\//.test(text)) return true;
  if (YAML_SPECIAL_WORD.test(text) || YAML_NUMBER_LIKE.test(text)) return true;
  return false;
}

function scalarText(value) {
  if (value === null || value === undefined) return 'null';
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) throw new TypeError('Cannot write a non-finite number as YAML.');
    return String(value);
  }
  const text = String(value);
  return needsQuotes(text) ? JSON.stringify(text) : text;
}

function isCollection(value) {
  return value !== null && typeof value === 'object';
}

function isEmptyCollection(value) {
  return Array.isArray(value) ? value.length === 0 : Object.keys(value).length === 0;
}

function emitMapping(object, indent, lines) {
  const pad = ' '.repeat(indent);
  for (const [key, value] of Object.entries(object)) {
    const keyText = scalarText(key);
    if (!isCollection(value)) lines.push(`${pad}${keyText}: ${scalarText(value)}`);
    else if (isEmptyCollection(value)) lines.push(`${pad}${keyText}: ${Array.isArray(value) ? '[]' : '{}'}`);
    else {
      lines.push(`${pad}${keyText}:`);
      if (Array.isArray(value)) emitSequence(value, indent + 2, lines);
      else emitMapping(value, indent + 2, lines);
    }
  }
}

function emitSequence(array, indent, lines) {
  const pad = ' '.repeat(indent);
  for (const item of array) {
    if (!isCollection(item)) lines.push(`${pad}- ${scalarText(item)}`);
    else if (isEmptyCollection(item)) lines.push(`${pad}- ${Array.isArray(item) ? '[]' : '{}'}`);
    else if (Array.isArray(item)) {
      lines.push(`${pad}-`);
      emitSequence(item, indent + 2, lines);
    } else {
      const start = lines.length;
      emitMapping(item, indent + 2, lines);
      lines[start] = `${pad}- ${lines[start].slice(indent + 2)}`;
    }
  }
}

function stringifyYaml(value) {
  const lines = [];
  if (!isCollection(value)) return `${scalarText(value)}\n`;
  if (isEmptyCollection(value)) return Array.isArray(value) ? '[]\n' : '{}\n';
  if (Array.isArray(value)) emitSequence(value, 0, lines);
  else emitMapping(value, 0, lines);
  return `${lines.join('\n')}\n`;
}

module.exports = {
  YamlError,
  YamlUnsupportedError,
  parseYaml,
  resolvePlain,
  stringifyYaml,
};
