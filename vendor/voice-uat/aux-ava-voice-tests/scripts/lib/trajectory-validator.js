'use strict';

/**
 * Deterministic Layer-0 tool-trajectory validator for Voice UATs.
 * Inspired by `ava-evaluate`'s `validate_trajectory` semantics: extracts observed tool calls
 * from Genesys bot-flow reporting turns and validates them deterministically against
 * `uat.expected_tools`, `uat.tool_assertions`, `uat.x_eval.expected_tools`, or
 * `uat.x_eval.reference_trajectory` (supports exact sequence, ordered subsequence, set-contains,
 * blocked/forbidden tools, and optional argument matching).
 */

const NON_TOOL_ACTION_TYPES = new Set([
  'askforintent',
  'askforslot',
  'askforboolean',
  'askfornluintent',
  'communicating',
  'sendresponse',
  'playaudio',
  'noop',
  'waitforinput',
]);

function normalizeToolName(name) {
  return String(name || '').trim().toLowerCase();
}

function isPlainObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value) && !(value instanceof RegExp);
}

function extractArgsObject(entry) {
  const candidate = entry?.inputs
    ?? entry?.params
    ?? entry?.parameters
    ?? entry?.arguments
    ?? entry?.args
    ?? entry?.args_subset
    ?? entry?.args_match
    ?? null;
  if (candidate === null || candidate === undefined) return null;
  if (typeof candidate === 'string') {
    const trimmed = candidate.trim();
    if (!trimmed) return null;
    try {
      const parsed = JSON.parse(trimmed);
      return isPlainObject(parsed) ? parsed : { value: parsed };
    } catch {
      return { raw: trimmed };
    }
  }
  return isPlainObject(candidate) ? candidate : null;
}

function extractOutputsValue(entry) {
  const candidate = entry?.outputs ?? entry?.output ?? entry?.result ?? null;
  if (candidate === undefined) return null;
  if (typeof candidate === 'string') {
    const trimmed = candidate.trim();
    if (!trimmed) return null;
    try {
      return JSON.parse(trimmed);
    } catch {
      return trimmed;
    }
  }
  return candidate;
}

/**
 * Extract normalized tool calls in execution order from Genesys reporting turns
 * (raw reportingturns entities, sanitized latency.json reporting_turns, timeline rows,
 * or direct tool-call arrays).
 */
function extractObservedToolCalls(reportingTurns) {
  const list = Array.isArray(reportingTurns) ? reportingTurns : [];
  const observed = [];

  list.forEach((turn, idx) => {
    if (!turn) return;
    if (typeof turn === 'string') {
      const name = turn.trim();
      if (name) observed.push({ name, turn_index: idx + 1, status: null, duration_ms: null, args: null, outputs: null, source: 'direct' });
      return;
    }
    if (typeof turn !== 'object') return;

    const turnIndex = turn.turn_index ?? turn._index ?? turn.turn ?? (idx + 1);
    const rawCalls = Array.isArray(turn.toolCalls)
      ? turn.toolCalls
      : Array.isArray(turn.tools)
        ? turn.tools
        : null;

    const seenInTurn = new Set();
    if (rawCalls) {
      for (const call of rawCalls) {
        if (!call) continue;
        if (typeof call === 'string') {
          const name = call.trim();
          if (!name) continue;
          seenInTurn.add(normalizeToolName(name));
          observed.push({ name, turn_index: turnIndex, status: null, duration_ms: null, args: null, outputs: null, source: 'toolCalls' });
          continue;
        }
        if (typeof call !== 'object') continue;
        const name = String(call.toolName || call.name || call.actionName || call.tool || '').trim();
        if (!name) continue;
        seenInTurn.add(normalizeToolName(name));
        const durationRaw = Number(call.durationMs ?? call.duration_ms ?? call.latencyMs ?? call.latency_ms);
        observed.push({
          name,
          turn_index: turnIndex,
          status: call.status ?? null,
          duration_ms: Number.isFinite(durationRaw) ? durationRaw : null,
          args: extractArgsObject(call),
          outputs: extractOutputsValue(call),
          source: 'toolCalls',
        });
      }
    }

    // Direct tool-call object passed in array (no reporting-turn wrapper fields).
    const isDirectToolObj = !rawCalls
      && (turn.toolName || turn.name)
      && turn.bot_prompts === undefined
      && turn.botPrompts === undefined
      && turn.user_input === undefined
      && turn.userInput === undefined;
    if (isDirectToolObj) {
      const name = String(turn.toolName || turn.name).trim();
      if (name) {
        const durationRaw = Number(turn.durationMs ?? turn.duration_ms ?? turn.latencyMs ?? turn.latency_ms);
        observed.push({
          name,
          turn_index: turnIndex,
          status: turn.status ?? null,
          duration_ms: Number.isFinite(durationRaw) ? durationRaw : null,
          args: extractArgsObject(turn),
          outputs: extractOutputsValue(turn),
          source: 'direct',
        });
      }
      return;
    }

    // Action-level tool/data-action entry on reporting turns when not already emitted via toolCalls.
    const actionName = String(turn.actionName || turn.action_name || '').trim();
    if (actionName && !seenInTurn.has(normalizeToolName(actionName))) {
      const actionType = String(turn.actionType || turn.action_type || '').trim().toLowerCase();
      const hasToolPayload = extractArgsObject(turn) !== null || extractOutputsValue(turn) !== null;
      const isNonToolStep = actionType && NON_TOOL_ACTION_TYPES.has(actionType.replace(/[^a-z]/g, ''));
      if (!isNonToolStep || hasToolPayload) {
        const durationRaw = Number(turn.tool_ms ?? turn.durationMs ?? turn.duration_ms);
        observed.push({
          name: actionName,
          turn_index: turnIndex,
          status: turn.status ?? turn.askActionResult ?? turn.ask_result ?? null,
          duration_ms: Number.isFinite(durationRaw) ? durationRaw : null,
          args: extractArgsObject(turn),
          outputs: extractOutputsValue(turn),
          source: 'actionName',
        });
      }
    }
  });

  return observed;
}

function normalizeExpectedItem(item, index) {
  if (typeof item === 'string') {
    const name = item.trim();
    if (!name) return null;
    return { name, args: null, match: 'subset', order: null, required: true, blocked: false, index };
  }
  if (!item || typeof item !== 'object') return null;
  const name = String(item.name || item.tool || item.toolName || item.actionName || '').trim();
  if (!name) return null;
  const args = extractArgsObject(item);
  const blocked = Boolean(item.blocked === true || item.forbidden === true || item.must_not_call === true);
  const required = blocked ? false : item.required !== false && item.optional !== true;
  const match = String(item.match || item.arg_match || 'subset').toLowerCase();
  const order = Number.isFinite(Number(item.order)) ? Number(item.order) : null;
  return { name, args, match, order, required, blocked, index };
}

/**
 * Resolve expected trajectory spec from explicit `expectedTools` or UAT fields
 * (`expected_tools`, `tool_assertions`, `x_eval.expected_tools`, `x_eval.reference_trajectory`).
 */
function normalizeExpectedSpec({ uat = null, expectedTools = undefined } = {}) {
  const rawSource = expectedTools !== undefined && expectedTools !== null
    ? expectedTools
    : uat?.expected_tools
      ?? uat?.tool_assertions
      ?? uat?.x_eval?.expected_tools
      ?? uat?.x_eval?.reference_trajectory
      ?? null;

  if (!rawSource) {
    return { mode: 'none', allowUnexpected: true, items: [], forbidden: [] };
  }

  let mode = null;
  let allowUnexpected = null;
  let rawItems = [];
  let rawForbidden = [];

  if (Array.isArray(rawSource)) {
    rawItems = rawSource;
  } else if (typeof rawSource === 'object') {
    mode = rawSource.mode ? String(rawSource.mode).toLowerCase() : null;
    if (typeof rawSource.allow_unexpected === 'boolean') allowUnexpected = rawSource.allow_unexpected;
    if (typeof rawSource.strict === 'boolean' && rawSource.strict) allowUnexpected = false;
    if (Array.isArray(rawSource.sequence)) {
      rawItems = rawSource.sequence;
      if (!mode) mode = 'sequence';
    } else if (Array.isArray(rawSource.exact)) {
      rawItems = rawSource.exact;
      if (!mode) mode = 'exact';
    } else if (Array.isArray(rawSource.contains)) {
      rawItems = rawSource.contains;
      if (!mode) mode = 'contains';
    } else if (Array.isArray(rawSource.tools)) {
      rawItems = rawSource.tools;
    } else if (Array.isArray(rawSource.expected)) {
      rawItems = rawSource.expected;
    } else if (Array.isArray(rawSource.reference_trajectory)) {
      rawItems = rawSource.reference_trajectory;
    }
    if (Array.isArray(rawSource.forbidden)) rawForbidden = rawForbidden.concat(rawSource.forbidden);
    if (Array.isArray(rawSource.blocked)) rawForbidden = rawForbidden.concat(rawSource.blocked);
  }

  const normalizedItems = rawItems.map(normalizeExpectedItem).filter(Boolean);
  const blockedFromItems = normalizedItems.filter((item) => item.blocked);
  const activeItems = normalizedItems.filter((item) => !item.blocked);
  const forbidden = [
    ...blockedFromItems.map((item) => item.name),
    ...rawForbidden.map((entry) => (typeof entry === 'string' ? entry.trim() : String(entry?.name || entry?.tool || '').trim())).filter(Boolean),
  ];

  if (!activeItems.length && !forbidden.length) {
    return { mode: 'none', allowUnexpected: true, items: [], forbidden: [] };
  }

  const hasExplicitOrder = activeItems.some((item) => item.order !== null);
  if (!mode) {
    const uatMode = uat?.trajectory_mode ?? uat?.x_eval?.trajectory_mode ?? null;
    mode = uatMode ? String(uatMode).trim().toLowerCase() : (hasExplicitOrder ? 'ordered' : 'contains');
  }
  if (mode === 'exact_sequence') mode = 'exact';
  if (mode === 'set') mode = 'contains';

  if (allowUnexpected === null) {
    allowUnexpected = mode !== 'exact';
  }

  // Sort items by explicit order when provided (preserving original index on ties).
  const orderedItems = hasExplicitOrder
    ? [...activeItems].sort((a, b) => (a.order ?? Infinity) - (b.order ?? Infinity) || a.index - b.index)
    : activeItems;

  return { mode, allowUnexpected, items: orderedItems, forbidden };
}

function valuesMatch(expectedVal, actualVal, matchMode = 'subset') {
  if (matchMode === 'presence') {
    if (actualVal === undefined || actualVal === null) return false;
    if (typeof actualVal === 'string' && actualVal.trim() === '') return false;
    return true;
  }
  if (expectedVal instanceof RegExp) {
    return actualVal !== undefined && actualVal !== null && expectedVal.test(String(actualVal));
  }
  if (isPlainObject(expectedVal) && typeof expectedVal.regex === 'string') {
    const re = new RegExp(expectedVal.regex, expectedVal.flags || 'i');
    return actualVal !== undefined && actualVal !== null && re.test(String(actualVal));
  }
  if (expectedVal === actualVal) return true;
  if (expectedVal === null || expectedVal === undefined || actualVal === null || actualVal === undefined) {
    return expectedVal === actualVal;
  }
  if (typeof expectedVal === 'string' && typeof actualVal === 'string') {
    return expectedVal.trim().toLowerCase() === actualVal.trim().toLowerCase();
  }
  if ((typeof expectedVal === 'string' && typeof actualVal === 'number')
    || (typeof expectedVal === 'number' && typeof actualVal === 'string')) {
    return String(expectedVal).trim() === String(actualVal).trim();
  }
  if (Array.isArray(expectedVal) && Array.isArray(actualVal)) {
    if (expectedVal.length !== actualVal.length) return false;
    return expectedVal.every((v, idx) => valuesMatch(v, actualVal[idx], matchMode));
  }
  if (isPlainObject(expectedVal) && isPlainObject(actualVal)) {
    return Object.entries(expectedVal).every(([k, v]) => valuesMatch(v, actualVal[k], matchMode));
  }
  return false;
}

function diffArgs(expectedItem, observedCall) {
  if (!expectedItem.args || !Object.keys(expectedItem.args).length) return [];
  const mismatches = [];
  const actualArgs = observedCall?.args;
  for (const [key, expectedVal] of Object.entries(expectedItem.args)) {
    const hasKey = isPlainObject(actualArgs) && Object.prototype.hasOwnProperty.call(actualArgs, key);
    const actualVal = hasKey ? actualArgs[key] : undefined;
    if (!valuesMatch(expectedVal, actualVal, expectedItem.match)) {
      mismatches.push({
        tool: expectedItem.name,
        key,
        expected: expectedItem.match === 'presence' ? '<present>' : expectedVal,
        observed: actualVal,
        turn_index: observedCall?.turn_index ?? null,
        reason: !actualArgs
          ? 'observed_tool_args_unavailable'
          : !hasKey
            ? 'missing_argument'
            : expectedItem.match === 'presence'
              ? 'empty_argument'
              : 'argument_value_mismatch',
      });
    }
  }
  return mismatches;
}

/**
 * Validate observed Genesys reporting-turn tool calls against expected UAT tool assertions.
 *
 * @param {object} options
 * @param {object} [options.uat]
 * @param {Array}  [options.reportingTurns]
 * @param {Array|object} [options.expectedTools]
 * @returns {{
 *   passed: boolean,
 *   status: 'pass'|'fail'|'not_applicable',
 *   expected: string[],
 *   observed: string[],
 *   missing: string[],
 *   unexpected: string[],
 *   argMismatches: Array<object>,
 *   summary: string,
 *   mode: string,
 *   order_ok: boolean,
 *   blocked_violations: string[],
 *   observed_calls: Array<object>,
 * }}
 */
function validateTrajectory({ uat = null, reportingTurns = [], expectedTools = undefined } = {}) {
  const observedCalls = extractObservedToolCalls(reportingTurns);
  const observedNames = observedCalls.map((call) => call.name);
  const spec = normalizeExpectedSpec({ uat, expectedTools });

  if (spec.mode === 'none') {
    return {
      passed: true,
      status: 'not_applicable',
      expected: [],
      observed: observedNames,
      missing: [],
      unexpected: [],
      argMismatches: [],
      summary: observedNames.length
        ? `Trajectory not applicable: no expected tools configured (observed ${observedNames.length}: ${observedNames.join(', ')}).`
        : 'Trajectory not applicable: no expected tools configured.',
      mode: 'none',
      order_ok: true,
      blocked_violations: [],
      observed_calls: observedCalls,
    };
  }

  const expectedNames = spec.items.map((item) => item.name);
  const expectedNormSet = new Set(expectedNames.map(normalizeToolName));
  const forbiddenNormSet = new Set(spec.forbidden.map(normalizeToolName));

  const blockedViolations = [];
  for (const call of observedCalls) {
    if (forbiddenNormSet.has(normalizeToolName(call.name))) {
      blockedViolations.push(call.name);
    }
  }

  const unexpected = [];
  for (const call of observedCalls) {
    const norm = normalizeToolName(call.name);
    if (!expectedNormSet.has(norm) && !forbiddenNormSet.has(norm)) {
      unexpected.push(call.name);
    }
  }

  const missing = [];
  const argMismatches = [];
  let orderOk = true;

  if (spec.mode === 'exact') {
    const requiredItems = spec.items.filter((item) => item.required);
    const maxLen = Math.max(requiredItems.length, observedCalls.length);
    for (let i = 0; i < maxLen; i += 1) {
      const exp = requiredItems[i];
      const obs = observedCalls[i];
      if (exp && !obs) {
        missing.push(exp.name);
        orderOk = false;
      } else if (!exp && obs) {
        orderOk = false;
      } else if (exp && obs) {
        if (normalizeToolName(exp.name) !== normalizeToolName(obs.name)) {
          orderOk = false;
          // Check if expected tool appears anywhere else to distinguish missing vs out-of-order.
          const foundElsewhere = observedCalls.some((c) => normalizeToolName(c.name) === normalizeToolName(exp.name));
          if (!foundElsewhere) missing.push(exp.name);
        } else {
          argMismatches.push(...diffArgs(exp, obs));
        }
      }
    }
  } else {
    // 'contains' or 'sequence'/'ordered'
    const usedObserved = new Set();
    let lastMatchedIndex = -1;

    for (const exp of spec.items) {
      const normExp = normalizeToolName(exp.name);
      const matchingIndices = [];
      for (let i = 0; i < observedCalls.length; i += 1) {
        if (!usedObserved.has(i) && normalizeToolName(observedCalls[i].name) === normExp) {
          matchingIndices.push(i);
        }
      }
      if (!matchingIndices.length) {
        if (exp.required) missing.push(exp.name);
        continue;
      }

      // Prefer an occurrence that preserves order (index > lastMatchedIndex) AND matches args cleanly.
      const inOrderIndices = matchingIndices.filter((i) => i > lastMatchedIndex);
      const candidatePool = (spec.mode === 'sequence' || spec.mode === 'ordered') && inOrderIndices.length
        ? inOrderIndices
        : matchingIndices;

      let chosenIdx = candidatePool[0];
      let bestDiffs = diffArgs(exp, observedCalls[chosenIdx]);
      for (const idx of candidatePool.slice(1)) {
        const diffs = diffArgs(exp, observedCalls[idx]);
        if (diffs.length < bestDiffs.length) {
          chosenIdx = idx;
          bestDiffs = diffs;
        }
      }

      if ((spec.mode === 'sequence' || spec.mode === 'ordered') && chosenIdx < lastMatchedIndex) {
        orderOk = false;
      }
      usedObserved.add(chosenIdx);
      if (chosenIdx > lastMatchedIndex) lastMatchedIndex = chosenIdx;
      argMismatches.push(...bestDiffs);
    }
  }

  const unexpectedFailed = !spec.allowUnexpected && unexpected.length > 0;
  const passed = missing.length === 0
    && blockedViolations.length === 0
    && argMismatches.length === 0
    && orderOk
    && !unexpectedFailed;

  const status = passed ? 'pass' : 'fail';
  const parts = [];
  if (missing.length) parts.push(`missing [${missing.join(', ')}]`);
  if (blockedViolations.length) parts.push(`blocked tool called [${blockedViolations.join(', ')}]`);
  if (!orderOk) parts.push(`order mismatch (expected [${expectedNames.join(' -> ')}], observed [${observedNames.join(' -> ')}])`);
  if (unexpectedFailed) parts.push(`unexpected [${unexpected.join(', ')}]`);
  if (argMismatches.length) {
    parts.push(`arg mismatch (${argMismatches.map((m) => `${m.tool}.${m.key}`).join(', ')})`);
  }

  const summary = passed
    ? `Trajectory pass (${spec.mode}): matched ${expectedNames.length} expected tool(s)${unexpected.length ? ` (+${unexpected.length} extra)` : ''}.`
    : `Trajectory fail (${spec.mode}): ${parts.join('; ')}.`;

  return {
    passed,
    status,
    expected: expectedNames,
    observed: observedNames,
    missing,
    unexpected,
    argMismatches,
    summary,
    mode: spec.mode,
    order_ok: orderOk,
    blocked_violations: blockedViolations,
    observed_calls: observedCalls,
  };
}

module.exports = {
  extractObservedToolCalls,
  normalizeExpectedSpec,
  validateTrajectory,
};
