'use strict';

// Navigator evaluation: an instrumented copy of a Navigator bot flow, test sets
// of synthetic utterances with expected intents, the observation of one bot
// session, and the scoring of many (accuracy, per-intent precision and recall,
// confusion, disambiguation, consistency across repeats, latency).

const { ASK_FOR_INTENT_OUTPUTS, classifierCategories } = require('./archy');
const { walkAskForIntent } = require('./navigator');

const EVAL_VARIABLE = 'Flow.NavigatorEvalOutcome';
const EVAL_SUFFIX = ' (eval)';
const LABEL_SEPARATOR = ' >> ';
const SEQUENCE_SEPARATOR = '||';
const ANSWERS = Object.freeze({ yes: 'yes', no: 'no', maxNoInputs: 'silence', maxNoMatches: 'nomatch' });
// On a multi-turn copy a single-turn case would wait at the anything-else
// question after its last step; this answer ends the session so it returns
// what it recorded. The question it answers is not a clarifying question.
const CLOSING_STEP = Object.freeze({ text: 'no', input: '[close] no' });
// Agentic Anything Else asks a built-in "Is there anything else I can help you with
// today?" that is not in the YAML (verified 2026-11-11); its prompt is matched on this part.
const ANYTHING_ELSE_CUE = 'anything else';
const STEP_EVENTS = ['NoInput', 'NoMatch'];
const LIMITS = Object.freeze({ cases: 500, repeats: 10, steps: 10, text: 1000, id: 100, tags: 10 });
const CASE_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;
const PLACEHOLDER = /<[^<>\n]{1,200}>/;
const RESULTS_KIND = 'gc-architect.navigator-eval.results';
// Under load Navigator answers the failure output at once, without consulting its model
// (observed 2026-10-14: about 90 ms against about 600 ms for a real classification).
const FAST_FAILURE_MS = 200;

const isMapping = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
const same = (left, right) => String(left ?? '').trim().toLowerCase() === String(right ?? '').trim().toLowerCase();

// ---- the instrumented copy -------------------------------------------------------------

function outcomeAction(label) {
  return { updateData: { name: 'Record evaluation outcome', statements: [{ string: { variable: EVAL_VARIABLE, value: { lit: label } } }] } };
}

// Multi-turn copies append each step ("<step>||<step>") so a session that
// re-enters Navigator records every classification and every gate answer.
function appendOutcomeAction(label) {
  if (/["\\\r\n]/.test(label) || label.includes(SEQUENCE_SEPARATOR)) {
    throw new Error(`--multi-turn cannot record "${label.slice(0, 100)}": category and intent names must not contain double quotes, backslashes or "${SEQUENCE_SEPARATOR}".`);
  }
  const value = `If(IsNotSetOrEmpty(${EVAL_VARIABLE}), "${label}", Append(${EVAL_VARIABLE}, "${SEQUENCE_SEPARATOR}${label}"))`;
  return { updateData: { name: 'Record evaluation step', statements: [{ string: { variable: EVAL_VARIABLE, value: { exp: value } } }] } };
}

function instrumentedBranch(label, previous, { multiTurn = false, exit = true } = {}) {
  const record = multiTurn ? appendOutcomeAction(label) : outcomeAction(label);
  const branch = { actions: exit ? [record, { exitBotFlow: { name: 'Exit after classification' } }] : [record] };
  return isMapping(previous) && previous.enabled === true ? { enabled: true, ...branch } : branch;
}

// Only entries of an actions list are actions; settingsActionDefaults has keys named like actions.
function forEachAction(value, actionName, visit, inActions = false) {
  if (Array.isArray(value)) {
    for (const item of value) {
      if (inActions && isMapping(item) && isMapping(item[actionName])) visit(item[actionName]);
      forEachAction(item, actionName, visit);
    }
    return;
  }
  if (!isMapping(value)) return;
  for (const [key, child] of Object.entries(value)) forEachAction(child, actionName, visit, key === 'actions');
}

/**
 * The anything-else questions of a flow as the bot says them. Only MakeCommunication
 * literals can be read; an empty list means the question could not be recognised.
 */
function gateQuestions(doc) {
  const flow = doc ? doc[Object.keys(doc)[0]] : null;
  const texts = new Set();
  forEachAction(flow, 'askForBoolean', (action) => {
    const match = /^MakeCommunication\("([^"]+)"\)$/.exec(String(action?.question?.exp || '').trim());
    if (match) texts.add(match[1]);
  });
  forEachAction(flow, 'agenticAnythingElse', () => texts.add(ANYTHING_ELSE_CUE));
  return [...texts];
}

function recognitionFailureTask(flow) {
  const ref = String(flow?.settingsErrorHandling?.recognitionFailureEventHandling?.task?.targetTaskRef || '');
  const refId = /\/task\[([^\]]+)\]$/.exec(ref)?.[1];
  return refId ? (Array.isArray(flow.tasks) ? flow.tasks : []).map((item) => item?.task).find((task) => task?.refId === refId) || null : null;
}

/**
 * Agentic Anything Else answers its own question: leaving the loop records answer:no.
 * Silence or a no-match at that question reaches the recognition failure task, which
 * records answer:silence (the flow cannot tell the two apart). The Ask for Intent inside
 * the loop records its own limits as outputs once they are enabled.
 */
function instrumentAnythingElse(flow) {
  let loops = 0;
  const visit = (value) => {
    if (Array.isArray(value)) {
      for (let position = value.length - 1; position >= 0; position -= 1) {
        if (isMapping(value[position]?.agenticAnythingElse)) {
          value.splice(position + 1, 0, appendOutcomeAction('answer:no'));
          loops += 1;
        }
      }
      value.forEach(visit);
      return;
    }
    if (isMapping(value)) Object.values(value).forEach(visit);
  };
  visit(flow.bots);
  visit(flow.tasks);
  const fallback = loops ? recognitionFailureTask(flow) : null;
  if (fallback) fallback.actions = [appendOutcomeAction('answer:silence'), ...(Array.isArray(fallback.actions) ? fallback.actions : [])];
  return { loops, silence: Boolean(fallback) };
}

/** Yes/no gates record the answer before they act: answer:yes, answer:no, answer:silence, answer:nomatch. */
function instrumentGates(flow) {
  let gates = 0;
  forEachAction(flow, 'askForBoolean', (action) => {
    const outputs = isMapping(action.outputs) ? action.outputs : null;
    if (!outputs) return;
    gates += 1;
    for (const [output, answer] of Object.entries(ANSWERS)) {
      const branch = outputs[output];
      if (!isMapping(branch) || branch.enabled === false) continue;
      outputs[output] = { ...branch, actions: [appendOutcomeAction(`answer:${answer}`), ...(Array.isArray(branch.actions) ? branch.actions : [])] };
    }
  });
  return gates;
}

/**
 * Copy a Navigator bot flow for evaluation: every Agentic Ask for Intent branch
 * records what was chosen in an output variable and exits, so a test session
 * ends right after classification instead of running agents and data actions.
 * With multiTurn, intent branches record and carry on, so the flow re-enters
 * Navigator through its own layout (gate or Agentic Anything Else) and the
 * variable holds the whole sequence; failure and timeout outputs still exit.
 * Classifier, Navigator settings and memory binding stay as they are.
 */
function evalFlow(doc, { name, multiTurn = false } = {}) {
  const rootKey = Object.keys(doc || {})[0];
  if (rootKey !== 'botFlow') throw new Error('navigator-eval-flow works on bot flows (Navigator is bot-flow only).');
  const flow = JSON.parse(JSON.stringify(doc[rootKey]));
  flow.name = name || `${flow.name}${EVAL_SUFFIX}`;
  const variables = Array.isArray(flow.variables) ? flow.variables : [];
  if (!variables.some((item) => item?.stringVariable?.name === EVAL_VARIABLE)) {
    variables.push({ stringVariable: { name: EVAL_VARIABLE, initialValue: { noValue: true }, isInput: false, isOutput: true } });
  }
  flow.variables = variables;
  let askActions = 0;
  let branches = 0;
  let replacedActions = 0;
  const fixed = new Set(ASK_FOR_INTENT_OUTPUTS);
  const countActions = (branch) => (isMapping(branch) && Array.isArray(branch.actions) ? branch.actions.length : 0);
  walkAskForIntent(flow, (action) => {
    askActions += 1;
    const outputs = isMapping(action.outputs) ? action.outputs : {};
    for (const [key, value] of Object.entries(outputs)) {
      if (fixed.has(key)) {
        if (isMapping(value) && value.enabled === false) continue;
        replacedActions += countActions(value);
        outputs[key] = instrumentedBranch(`output:${key}`, value, { multiTurn });
        branches += 1;
        continue;
      }
      if (!isMapping(value)) continue;
      for (const [intent, branch] of Object.entries(value)) {
        replacedActions += countActions(branch);
        value[intent] = instrumentedBranch(`intent:${key}${LABEL_SEPARATOR}${intent}`, branch, { multiTurn, exit: !multiTurn });
        branches += 1;
      }
    }
  });
  if (!askActions) throw new Error('The flow has no agenticAskForIntent action to evaluate.');
  const gates = multiTurn ? instrumentGates(flow) : 0;
  const anythingElse = multiTurn ? instrumentAnythingElse(flow) : { loops: 0, silence: false };
  return { doc: { [rootKey]: flow }, name: flow.name, askForIntentActions: askActions, branches, replacedActions, multiTurn, gates, anythingElse };
}

function isEvalFlow(doc) {
  const flow = doc?.botFlow;
  return Boolean(flow && Array.isArray(flow.variables) && flow.variables.some((item) => item?.stringVariable?.name === EVAL_VARIABLE));
}

function isMultiTurnEvalFlow(doc) {
  let found = false;
  forEachAction(doc?.botFlow, 'updateData', (action) => {
    if (found || !Array.isArray(action.statements)) return;
    found = action.statements.some((statement) => statement?.string?.variable === EVAL_VARIABLE && String(statement.string.value?.exp || '').includes(SEQUENCE_SEPARATOR));
  });
  return found;
}

// ---- test sets ------------------------------------------------------------------------

/** Intent and category names of a flow's classifier. */
function classifierIndex(doc) {
  const flow = doc ? doc[Object.keys(doc)[0]] : null;
  const categories = flow ? classifierCategories(flow) : [];
  const intents = [];
  for (const category of categories) {
    for (const intent of Array.isArray(category.intents) ? category.intents : []) intents.push({ category: String(category.name), intent: String(intent.name), description: intent.description || null });
  }
  return { categories: categories.map((category) => String(category.name)), intents };
}

function categoriesOf(index, intent) {
  return unique((index?.intents || []).filter((item) => same(item.intent, intent)).map((item) => item.category));
}

function unique(values) {
  return [...new Set(values)];
}

function slug(text, fallback) {
  const cleaned = String(text || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);
  return cleaned || fallback;
}

/**
 * What the re-entry starters need from a flow: whether re-entry is a yes/no question, and
 * settingsUserInput.noInputsMax (the question ends on the silence after it; 3 when unset).
 */
function reentrySettings(doc) {
  const flow = doc ? doc[Object.keys(doc)[0]] : null;
  let gate = false;
  forEachAction(flow, 'askForBoolean', () => { gate = true; });
  const max = flow?.settingsUserInput?.noInputsMax?.lit;
  return { gate, noInputsMax: Number.isInteger(max) && max >= 0 ? max : 3 };
}

/** Multi-turn starters: re-entry with yes, no, silence, and a "yes" that already carries the next request. */
function reentrySkeleton(index, { gate = true, noInputsMax = 3 } = {}) {
  const [first, second = index.intents[0]] = index.intents;
  const step = (item) => ({ category: item.category, intent: item.intent });
  const ask = (item) => `<customer request about ${item.intent}>`;
  const withRequest = `<"yes" and a request about ${second.intent} in the same turn>`;
  // Agentic Anything Else records no "yes": a request said with it routes, and a bare "yes" is followed by one.
  const yes = gate ? [{ answer: 'yes' }] : [];
  return [
    { id: 'reentry-yes-1', tags: ['reentry'], say: [ask(first), 'yes', ask(second), 'no'], expect: { sequence: [step(first), ...yes, step(second), { answer: 'no' }] } },
    { id: 'reentry-no-1', tags: ['reentry'], say: [ask(first), 'no'], expect: { sequence: [step(first), { answer: 'no' }] } },
    {
      id: 'reentry-silence-1',
      tags: ['reentry'],
      say: [ask(first), ...Array.from({ length: noInputsMax + 1 }, () => ({ event: 'NoInput' }))],
      expect: { sequence: [step(first), { answer: 'silence' }] },
    },
    {
      id: 'reentry-yes-with-request-1',
      tags: ['reentry'],
      say: gate
        ? [ask(first), withRequest, `<the request about ${second.intent} again, once Navigator asks for it>`, 'no']
        : [ask(first), withRequest, 'no'],
      expect: { sequence: [step(first), ...yes, step(second), { answer: 'no' }] },
    },
  ];
}

function reentryNotes({ gate = true, noInputsMax = 3 } = {}) {
  const silence = `The silence case sends ${noInputsMax + 1} NoInput events: the anything-else question ends on the one after settingsUserInput.noInputsMax (${noInputsMax}).`;
  return gate
    ? `${silence} A yes/no question hears only the "yes", so the request said with it is dropped and Navigator asks again; that case repeats it.`
    : `${silence} Agentic Anything Else routes a request said with the "yes" straight away (verified 2026-11-11), so its sequences have no "yes" step; the copy records leaving the loop as "no" and silence or a no-match at its question as "silence". A request made inside an agent is not carried over, so test that one with the agent, not here.`;
}

/** A starter test set: two cases per intent, one disambiguation case per category with several intents, one out-of-scope case. */
function testSetSkeleton(index, flowName, { multiTurn = false, reentry = {} } = {}) {
  const cases = [];
  for (const item of index.intents) {
    const about = item.description ? `${item.intent}: ${String(item.description).slice(0, 120)}` : item.intent;
    for (const number of [1, 2]) {
      cases.push({ id: `${slug(item.intent, 'intent')}-${number}`, say: [`<customer request about ${about}>`], expect: { category: item.category, intent: item.intent } });
    }
  }
  for (const category of index.categories) {
    const members = index.intents.filter((item) => item.category === category);
    if (members.length < 2) continue;
    cases.push({
      id: `${slug(category, 'category')}-ambiguous-1`,
      tags: ['ambiguous'],
      say: [`<a request that could be ${members[0].intent} or ${members[1].intent}>`, `<the answer to Navigator's question that settles it as ${members[0].intent}>`],
      expect: { category, intent: members[0].intent, clarify: true },
    });
  }
  cases.push({ id: 'out-of-scope-1', tags: ['out-of-scope'], say: ['<a request none of the intents covers>'], expect: { noIntent: true } });
  if (multiTurn) cases.push(...reentrySkeleton(index, reentry));
  return {
    name: `${flowName || 'Navigator'} evaluation`,
    repeats: 3,
    language: 'en-us',
    notes: multiTurn
      ? `Replace every <...> with a synthetic utterance (never real customer text). The reentry cases need an evaluation copy made with navigator-eval-flow --multi-turn, passed as --flow-file; on it, single-turn cases answer "no" to the anything-else question and are judged on their first classification. ${reentryNotes(reentry)} Keep one language per test set.`
      : 'Replace every <...> with a synthetic utterance (never real customer text). Add more cases per intent, paraphrases and typos; keep one language per test set and write another set for each language the flow supports.',
    cases,
  };
}

function validateSequence(sequence, where, { index, testCase, problems, warnings, covered }) {
  if (!Array.isArray(sequence) || !sequence.length || sequence.length > LIMITS.steps) {
    problems.push(`${where} must list 1-${LIMITS.steps} steps.`);
    return;
  }
  sequence.forEach((step, position) => {
    const at = `${where}[${position}]`;
    if (!isMapping(step)) {
      problems.push(`${at} must be an object.`);
      return;
    }
    const kinds = ['intent', 'answer', 'output'].filter((key) => step[key] !== undefined);
    if (kinds.length !== 1) {
      problems.push(`${at} needs exactly one of intent (optionally with category), answer, output.`);
      return;
    }
    if (step.category !== undefined && step.intent === undefined) problems.push(`${at}.category only goes with intent.`);
    if (step.answer !== undefined && !Object.values(ANSWERS).includes(step.answer)) problems.push(`${at}.answer must be one of ${Object.values(ANSWERS).join(', ')}.`);
    if (step.output !== undefined && !ASK_FOR_INTENT_OUTPUTS.includes(step.output)) problems.push(`${at}.output must be one of ${ASK_FOR_INTENT_OUTPUTS.join(', ')}.`);
    if (!index || step.intent === undefined) return;
    const categories = categoriesOf(index, step.intent);
    if (!categories.length) problems.push(`${at}.intent "${String(step.intent).slice(0, 100)}" is not in the flow's classifier.`);
    else if (step.category !== undefined && !categories.some((category) => same(category, step.category))) problems.push(`${at}.intent "${step.intent}" is not in category "${String(step.category).slice(0, 100)}".`);
    else if (categories.length > 1 && step.category === undefined) problems.push(`${at}.intent "${step.intent}" exists in ${categories.length} categories; add category.`);
    else covered.add(`${(step.category ?? categories[0]).toLowerCase()}${LABEL_SEPARATOR}${String(step.intent).toLowerCase()}`);
  });
  if (Array.isArray(testCase.say) && testCase.say.length < 2) problems.push(`${where}: a multi-turn case needs at least two say turns.`);
  const last = sequence[sequence.length - 1];
  if (isMapping(last) && last.intent !== undefined) {
    warnings.push(`${where} ends on an intent; end it with the answer that closes the session (for example { "answer": "no" }) so the session ends by itself.`);
  }
}

function validateStep(step, where, problems) {
  if (typeof step === 'string') {
    if (!step.trim()) problems.push(`${where} is empty.`);
    else if (step.length > LIMITS.text) problems.push(`${where} is longer than ${LIMITS.text} characters.`);
    else if (PLACEHOLDER.test(step)) problems.push(`${where} still has a <placeholder>; write the utterance.`);
    return;
  }
  if (!isMapping(step) || !STEP_EVENTS.includes(step.event) || Object.keys(step).length !== 1) {
    problems.push(`${where} must be text or { "event": "${STEP_EVENTS.join('" | "')}" }.`);
  }
}

/** Check a test set's shape, and its expectations against a flow's classifier when one is given. */
function validateTestSet(set, index = null) {
  const problems = [];
  const warnings = [];
  if (!isMapping(set)) return { problems: ['The test set must be a JSON object with a "cases" list.'], warnings, cases: 0 };
  if (set.repeats !== undefined && !(Number.isInteger(set.repeats) && set.repeats >= 1 && set.repeats <= LIMITS.repeats)) problems.push(`repeats must be an integer from 1 to ${LIMITS.repeats}.`);
  if (set.language !== undefined && !/^[a-z]{2,3}(-[a-z0-9]{2,8})*$/i.test(String(set.language))) problems.push('language must be a language code such as en-us.');
  const cases = Array.isArray(set.cases) ? set.cases : null;
  if (!cases || !cases.length) problems.push('cases must be a non-empty list.');
  else if (cases.length > LIMITS.cases) problems.push(`A test set holds at most ${LIMITS.cases} cases.`);
  const seen = new Set();
  const covered = new Set();
  for (const [position, item] of (cases || []).slice(0, LIMITS.cases).entries()) {
    const where = `cases[${position}]`;
    if (!isMapping(item)) {
      problems.push(`${where} must be an object.`);
      continue;
    }
    const id = String(item.id ?? '');
    if (!CASE_ID.test(id)) problems.push(`${where}.id must be 1-${LIMITS.id} letters, digits, dots, dashes or underscores.`);
    else if (seen.has(id)) problems.push(`${where}.id "${id}" is used twice.`);
    seen.add(id);
    if (!Array.isArray(item.say) || !item.say.length || item.say.length > LIMITS.steps) problems.push(`${where}.say must list 1-${LIMITS.steps} customer turns.`);
    else item.say.forEach((step, turn) => validateStep(step, `${where}.say[${turn}]`, problems));
    if (item.tags !== undefined && !(Array.isArray(item.tags) && item.tags.length <= LIMITS.tags && item.tags.every((tag) => typeof tag === 'string' && tag.length && tag.length <= 40))) {
      problems.push(`${where}.tags must be up to ${LIMITS.tags} short strings.`);
    }
    const expect = item.expect;
    if (!isMapping(expect)) {
      problems.push(`${where}.expect is required.`);
      continue;
    }
    const kinds = ['intent', 'output', 'noIntent', 'sequence'].filter((key) => expect[key] !== undefined);
    if (expect.category !== undefined && !kinds.length) kinds.push('category');
    if (kinds.length !== 1) problems.push(`${where}.expect needs exactly one of intent (optionally with category), category, output, noIntent, sequence.`);
    if (expect.sequence !== undefined) {
      if (expect.category !== undefined) problems.push(`${where}.expect.category goes inside the sequence steps.`);
      if (expect.clarify !== undefined || expect.maxClarifications !== undefined) problems.push(`${where}.expect.clarify and maxClarifications do not apply to sequences: every anything-else question is a question too.`);
      validateSequence(expect.sequence, `${where}.expect.sequence`, { index, testCase: item, problems, warnings, covered });
      continue;
    }
    if (expect.output !== undefined && !ASK_FOR_INTENT_OUTPUTS.includes(expect.output)) problems.push(`${where}.expect.output must be one of ${ASK_FOR_INTENT_OUTPUTS.join(', ')}.`);
    if (expect.noIntent !== undefined && expect.noIntent !== true) problems.push(`${where}.expect.noIntent can only be true.`);
    if (expect.clarify !== undefined && typeof expect.clarify !== 'boolean') problems.push(`${where}.expect.clarify must be true or false.`);
    if (expect.maxClarifications !== undefined && !(Number.isInteger(expect.maxClarifications) && expect.maxClarifications >= 0 && expect.maxClarifications <= LIMITS.steps)) {
      problems.push(`${where}.expect.maxClarifications must be an integer from 0 to ${LIMITS.steps}.`);
    }
    if (expect.clarify === true && Array.isArray(item.say) && item.say.length < 2) warnings.push(`${where} expects a clarifying question but gives no answer to it (add a second say turn).`);
    if (!index) continue;
    if (expect.intent !== undefined) {
      const categories = categoriesOf(index, expect.intent);
      if (!categories.length) problems.push(`${where}.expect.intent "${String(expect.intent).slice(0, 100)}" is not in the flow's classifier.`);
      else if (expect.category !== undefined && !categories.some((category) => same(category, expect.category))) problems.push(`${where}.expect.intent "${expect.intent}" is not in category "${String(expect.category).slice(0, 100)}".`);
      else if (categories.length > 1 && expect.category === undefined) problems.push(`${where}.expect.intent "${expect.intent}" exists in ${categories.length} categories; add expect.category.`);
      else covered.add(`${(expect.category ?? categories[0]).toLowerCase()}${LABEL_SEPARATOR}${String(expect.intent).toLowerCase()}`);
    } else if (expect.category !== undefined && !index.categories.some((category) => same(category, expect.category))) {
      problems.push(`${where}.expect.category "${String(expect.category).slice(0, 100)}" is not in the flow's classifier.`);
    }
  }
  if (index) {
    const missing = index.intents.filter((item) => !covered.has(`${item.category.toLowerCase()}${LABEL_SEPARATOR}${item.intent.toLowerCase()}`));
    if (missing.length) warnings.push(`${missing.length} classifier intent(s) have no case: ${missing.slice(0, 20).map((item) => `${item.category} / ${item.intent}`).join('; ')}.`);
  }
  if (cases && !cases.some((item) => item?.expect?.noIntent || item?.expect?.output)) warnings.push('No out-of-scope case (expect.noIntent or expect.output): false positives go unmeasured.');
  if (cases && !cases.some((item) => item?.expect?.clarify === true)) warnings.push('No disambiguation case (expect.clarify: true).');
  return { problems: problems.slice(0, 100), warnings, cases: cases ? cases.length : 0 };
}

// ---- observing and judging one session ----------------------------------------------------

function parseStep(text) {
  if (text.startsWith('intent:')) {
    const body = text.slice('intent:'.length);
    const split = body.indexOf(LABEL_SEPARATOR);
    return split < 0 ? { kind: 'intent', category: null, intent: body } : { kind: 'intent', category: body.slice(0, split), intent: body.slice(split + LABEL_SEPARATOR.length) };
  }
  if (text.startsWith('output:')) return { kind: 'output', output: text.slice('output:'.length) };
  if (text.startsWith('answer:')) return { kind: 'answer', answer: text.slice('answer:'.length) };
  return null;
}

/** One outcome label, or { kind: 'sequence', steps } for what a multi-turn copy recorded. */
function parseOutcome(value) {
  const text = String(value ?? '');
  if (text.includes(SEQUENCE_SEPARATOR) || text.startsWith('answer:')) {
    const steps = text.split(SEQUENCE_SEPARATOR).map(parseStep);
    return steps.every(Boolean) ? { kind: 'sequence', steps } : null;
  }
  return parseStep(text);
}

function stepsOf(observed) {
  if (observed.kind === 'sequence') return observed.steps;
  return ['intent', 'output', 'answer'].includes(observed.kind) ? [observed] : [];
}

function stepMatches(expected, observed) {
  if (!isMapping(expected) || !observed) return false;
  if (expected.intent !== undefined) {
    return observed.kind === 'intent' && same(observed.intent, expected.intent) && (expected.category === undefined || !observed.category || same(observed.category, expected.category));
  }
  if (expected.answer !== undefined) return observed.kind === 'answer' && same(observed.answer, expected.answer);
  return observed.kind === 'output' && observed.output === expected.output;
}

function stepLabel(step) {
  if (step.intent !== undefined || step.kind === 'intent') return step.category ? `${step.category} / ${step.intent}` : String(step.intent);
  if (step.answer !== undefined) return `answer:${step.answer}`;
  return `output:${step.output}`;
}

function outcomeVariable(exit) {
  const variables = exit?.outputData?.variables;
  if (!isMapping(variables)) return undefined;
  const key = Object.keys(variables).find((name) => name === EVAL_VARIABLE || name.endsWith('NavigatorEvalOutcome'));
  return key ? variables[key] : undefined;
}

/**
 * What a bot session did: the classification (from the instrumented outcome
 * variable, else the exit's activeIntent), how many questions the bot asked
 * after the first customer turn, and how long classification took.
 */
function observeSession(transcript, { index = null, stepsGiven = 0, error = null } = {}) {
  if (error) return { kind: 'error', error, clarifications: 0, questions: [], latencyMs: null, source: null, unusedSteps: 0 };
  const turns = Array.isArray(transcript) ? transcript : [];
  const firstInput = turns.findIndex((turn) => turn.input !== null && turn.input !== undefined);
  const end = turns.findIndex((turn) => ['Exit', 'Disconnect'].includes(turn.nextActionType));
  const last = turns[turns.length - 1];
  const after = firstInput < 0 ? [] : turns.slice(firstInput, end < 0 ? turns.length : end + 1);
  let asked = after.filter((turn) => turn.nextActionType === 'WaitForInput');
  let timed = after;
  const closingAt = turns.findIndex((turn) => turn.input === CLOSING_STEP.input);
  if (firstInput >= 0 && closingAt > firstInput) {
    // The last question before the closing answer is the anything-else gate: classification ended there.
    const beforeClose = turns.slice(firstInput, closingAt);
    const gateAt = beforeClose.map((turn) => turn.nextActionType).lastIndexOf('WaitForInput');
    asked = beforeClose.slice(0, gateAt < 0 ? beforeClose.length : gateAt).filter((turn) => turn.nextActionType === 'WaitForInput');
    timed = gateAt < 0 ? beforeClose : beforeClose.slice(0, gateAt + 1);
  }
  const latencyMs = firstInput < 0 || end < 0 ? null : timed.reduce((total, turn) => total + (Number(turn.ms) || 0), 0);
  const base = {
    clarifications: asked.length,
    questions: asked.slice(0, 3).map((turn) => (turn.prompts || []).join(' ').slice(0, 300)),
    latencyMs,
    unusedSteps: Math.max(0, stepsGiven - turns.filter((turn) => turn.input !== null && turn.input !== undefined && turn.input !== CLOSING_STEP.input).length),
  };
  if (end < 0) return { kind: last?.nextActionType === 'WaitForInput' ? 'stalled' : 'unfinished', source: null, ...base };
  const exitTurn = turns[end];
  base.exitTurnMs = Number.isFinite(Number(exitTurn.ms)) ? Number(exitTurn.ms) : null;
  if (exitTurn.nextActionType === 'Disconnect') return { kind: 'disconnect', reason: exitTurn.disconnect?.reason || null, source: null, ...base };
  const parsed = parseOutcome(outcomeVariable(exitTurn.exit));
  if (parsed) {
    for (const step of stepsOf(parsed)) {
      if (step.kind === 'intent' && !step.category) step.category = categoriesOf(index, step.intent).length === 1 ? categoriesOf(index, step.intent)[0] : null;
    }
    return { ...parsed, source: 'outcome-variable', reason: exitTurn.exit?.reason || null, ...base };
  }
  const active = exitTurn.exit?.activeIntent;
  if (active) {
    const categories = categoriesOf(index, active);
    return { kind: 'intent', intent: String(active), category: categories.length === 1 ? categories[0] : null, source: 'activeIntent', reason: exitTurn.exit?.reason || null, ...base };
  }
  return { kind: 'exit-no-intent', source: null, reason: exitTurn.exit?.reason || null, ...base };
}

/** A failure output answered faster than a model call: most likely throttling, not a classification. */
function isFastFailure(observed) {
  return observed.kind === 'output' && observed.output === 'failure' && Number.isFinite(observed.exitTurnMs) && observed.exitTurnMs < FAST_FAILURE_MS;
}

/**
 * Worth another session: a throttled failure output, or an Error exit. An evaluation copy's
 * branches run no agents or data actions, so an Error exit there is the platform's (seen
 * 2026-11-11 at random turns of Agentic Anything Else sessions), not a classification.
 */
function isRetryable(observed) {
  return isFastFailure(observed) || observed.reason === 'Error';
}

function expectedLabel(expect, index) {
  if (Array.isArray(expect.sequence)) {
    return expect.sequence.map((step) => {
      if (!isMapping(step) || step.intent === undefined || step.category !== undefined) return isMapping(step) ? stepLabel(step) : '?';
      const categories = categoriesOf(index, step.intent);
      return stepLabel({ ...step, category: categories.length === 1 ? categories[0] : undefined });
    }).join(' → ');
  }
  if (expect.intent !== undefined) {
    const categories = expect.category !== undefined ? [expect.category] : categoriesOf(index, expect.intent);
    return categories.length === 1 ? `${categories[0]} / ${expect.intent}` : String(expect.intent);
  }
  if (expect.category !== undefined) return `${expect.category} / *`;
  if (expect.output !== undefined) return `output:${expect.output}`;
  return 'no intent';
}

function observedLabel(observed) {
  if (observed.kind === 'sequence') return observed.steps.map(stepLabel).join(' → ');
  if (observed.kind === 'intent') return observed.category ? `${observed.category} / ${observed.intent}` : String(observed.intent);
  if (observed.kind === 'output') return `output:${observed.output}`;
  if (observed.kind === 'answer') return `answer:${observed.answer}`;
  return observed.kind;
}

function judgeRun(expect, observed) {
  let classification;
  if (Array.isArray(expect.sequence)) {
    const steps = stepsOf(observed);
    classification = steps.length === expect.sequence.length && expect.sequence.every((step, position) => stepMatches(step, steps[position]));
  } else if (expect.intent !== undefined) {
    classification = observed.kind === 'intent' && same(observed.intent, expect.intent)
      && (expect.category === undefined || !observed.category || same(observed.category, expect.category));
  } else if (expect.category !== undefined) {
    classification = observed.kind === 'intent' && same(observed.category, expect.category);
  } else if (expect.output !== undefined) {
    classification = observed.kind === 'output' && observed.output === expect.output;
  } else {
    classification = !['intent', 'error'].includes(observed.kind);
  }
  let clarify = null;
  if (observed.kind !== 'error') {
    if (expect.clarify === true) clarify = observed.clarifications >= 1;
    if (expect.clarify === false) clarify = observed.clarifications === 0;
    if (expect.maxClarifications !== undefined) clarify = (clarify ?? true) && observed.clarifications <= expect.maxClarifications;
  }
  return { pass: Boolean(classification) && clarify !== false, classification: Boolean(classification), clarify };
}

/**
 * One scored run. An observed intent whose category is unknown takes the
 * expected label when the intent matches. A single-turn case run on a
 * multi-turn copy is judged on the first recorded step.
 */
function buildRun(testCase, repeat, recorded, index = null) {
  const expect = testCase.expect;
  const observed = !Array.isArray(expect.sequence) && recorded.kind === 'sequence' && recorded.steps.length
    ? { ...recorded, ...recorded.steps[0], sequence: recorded.steps.map(stepLabel) }
    : recorded;
  if (observed !== recorded) delete observed.steps;
  const judgement = judgeRun(expect, observed);
  const wanted = expectedLabel(expect, index);
  const seen = observed.kind === 'intent' && !observed.category && expect.intent !== undefined && same(observed.intent, expect.intent) ? wanted : observedLabel(observed);
  return { caseId: testCase.id, repeat, tags: testCase.tags || [], expect, observed, judgement, expectedLabel: wanted, observedLabel: seen };
}

// ---- scoring -----------------------------------------------------------------------------

const ratio = (part, whole) => (whole ? Math.round((part / whole) * 1000) / 1000 : null);

function percentile(sorted, fraction) {
  if (!sorted.length) return null;
  return sorted[Math.min(sorted.length - 1, Math.max(0, Math.ceil(fraction * sorted.length) - 1))];
}

/** Multi-turn cases: whole-sequence pass rate, first classification, and how often each gate answer was recorded where expected. */
function reentrySummary(scored) {
  const runs = scored.filter((run) => Array.isArray(run.expect.sequence));
  if (!runs.length) return null;
  const answers = {};
  for (const run of runs) {
    const steps = stepsOf(run.observed);
    run.expect.sequence.forEach((step, position) => {
      if (!isMapping(step) || step.answer === undefined) return;
      const entry = answers[step.answer] || (answers[step.answer] = { expected: 0, recorded: 0 });
      entry.expected += 1;
      if (stepMatches(step, steps[position])) entry.recorded += 1;
    });
  }
  const passed = runs.filter((run) => run.judgement.pass).length;
  return {
    runs: runs.length,
    passed,
    accuracy: ratio(passed, runs.length),
    firstStepCorrect: ratio(runs.filter((run) => stepMatches(run.expect.sequence[0], stepsOf(run.observed)[0])).length, runs.length),
    answers: Object.fromEntries(Object.entries(answers).map(([answer, entry]) => [answer, { ...entry, rate: ratio(entry.recorded, entry.expected) }])),
  };
}

/** Score evaluation runs: every run carries caseId, repeat, tags, expect, observed, judgement and both labels. */
function scoreRuns(runs) {
  const scored = runs.filter((run) => run.observed.kind !== 'error');
  const passed = scored.filter((run) => run.judgement.pass).length;
  const classified = scored.filter((run) => run.judgement.classification).length;
  const byCase = new Map();
  for (const run of runs) byCase.set(run.caseId, [...(byCase.get(run.caseId) || []), run]);
  const repeated = [...byCase.values()].filter((items) => items.filter((run) => run.observed.kind !== 'error').length > 1);
  const consistent = repeated.filter((items) => new Set(items.filter((run) => run.observed.kind !== 'error').map((run) => run.observedLabel)).size === 1);

  const confusion = {};
  const misclassified = {};
  for (const run of scored) {
    confusion[run.expectedLabel] = confusion[run.expectedLabel] || {};
    confusion[run.expectedLabel][run.observedLabel] = (confusion[run.expectedLabel][run.observedLabel] || 0) + 1;
    if (!run.judgement.classification) {
      misclassified[run.expectedLabel] = misclassified[run.expectedLabel] || {};
      misclassified[run.expectedLabel][run.observedLabel] = true;
    }
  }

  const labels = unique(scored.flatMap((run) => [run.expect.intent !== undefined ? run.expectedLabel : null, run.observed.kind === 'intent' ? run.observedLabel : null]).filter(Boolean)).sort();
  const perIntent = labels.map((label) => {
    const truePositive = scored.filter((run) => run.expectedLabel === label && run.judgement.classification && run.observed.kind === 'intent').length;
    const predicted = scored.filter((run) => run.observed.kind === 'intent' && run.observedLabel === label).length;
    const support = scored.filter((run) => run.expectedLabel === label).length;
    const precision = ratio(truePositive, predicted);
    const recall = ratio(truePositive, support);
    let f1 = null;
    if (precision !== null && recall !== null) f1 = precision + recall ? Math.round(((2 * precision * recall) / (precision + recall)) * 1000) / 1000 : 0;
    return { intent: label, support, predicted, truePositive, precision, recall, f1 };
  });

  // Multi-turn sessions ask "anything else?" and classify several times, so they stay out of question and latency figures.
  const singleTurn = scored.filter((run) => !Array.isArray(run.expect.sequence));
  const wantsQuestion = singleTurn.filter((run) => run.expect.clarify === true);
  const wantsNone = singleTurn.filter((run) => run.expect.clarify === false);
  const askedAny = singleTurn.filter((run) => run.observed.clarifications > 0);
  const clarification = {
    runsWithQuestions: askedAny.length,
    questionRate: ratio(askedAny.length, singleTurn.length),
    meanQuestions: singleTurn.length ? Math.round((singleTurn.reduce((total, run) => total + run.observed.clarifications, 0) / singleTurn.length) * 100) / 100 : null,
    expected: wantsQuestion.length,
    askedWhenExpected: ratio(wantsQuestion.filter((run) => run.observed.clarifications > 0).length, wantsQuestion.length),
    resolvedAfterQuestion: ratio(wantsQuestion.filter((run) => run.observed.clarifications > 0 && run.judgement.classification).length, wantsQuestion.filter((run) => run.observed.clarifications > 0).length),
    unexpectedQuestions: wantsNone.filter((run) => run.observed.clarifications > 0).length,
  };

  const outcomes = {};
  for (const run of runs) {
    const key = ['intent', 'sequence'].includes(run.observed.kind) ? run.observed.kind : observedLabel(run.observed);
    outcomes[key] = (outcomes[key] || 0) + 1;
  }
  const latencies = singleTurn.map((run) => run.observed.latencyMs).filter((value) => Number.isFinite(value)).sort((left, right) => left - right);
  const tags = unique(runs.flatMap((run) => run.tags || [])).sort();
  const byTag = Object.fromEntries(tags.map((tag) => {
    const tagged = scored.filter((run) => (run.tags || []).includes(tag));
    return [tag, { runs: tagged.length, accuracy: ratio(tagged.filter((run) => run.judgement.pass).length, tagged.length) }];
  }));
  const sources = {};
  for (const run of scored) if (run.observed.source) sources[run.observed.source] = (sources[run.observed.source] || 0) + 1;
  const fastFailures = scored.filter((run) => isFastFailure(run.observed)).length;
  const retried = runs.filter((run) => (run.attempts || 1) > 1).length;

  return {
    reentry: reentrySummary(scored),
    throttling: {
      fastFailures,
      retriedRuns: retried,
      suspected: fastFailures > 0,
      note: fastFailures ? `${fastFailures} session(s) answered the failure output in under ${FAST_FAILURE_MS} ms, faster than a model call; rerun with a larger --pace-ms before trusting these results.` : null,
    },
    totals: {
      runs: runs.length,
      scored: scored.length,
      errors: runs.length - scored.length,
      passed,
      accuracy: ratio(passed, scored.length),
      classificationAccuracy: ratio(classified, scored.length),
      cases: byCase.size,
      casesAlwaysPassed: [...byCase.values()].filter((items) => items.every((run) => run.observed.kind !== 'error' && run.judgement.pass)).length,
      consistency: ratio(consistent.length, repeated.length),
      inconsistentCases: repeated.filter((items) => !consistent.includes(items)).map((items) => items[0].caseId).slice(0, 50),
    },
    perIntent,
    confusion,
    misclassified,
    clarification,
    outcomes,
    byTag,
    latencyMs: { p50: percentile(latencies, 0.5), p95: percentile(latencies, 0.95), max: latencies.length ? latencies[latencies.length - 1] : null, measured: latencies.length },
    classificationSource: sources,
    failures: runs.filter((run) => run.observed.kind === 'error' || !run.judgement.pass).slice(0, 50).map((run) => ({
      caseId: run.caseId,
      repeat: run.repeat,
      expected: run.expectedLabel,
      observed: run.observed.kind === 'error' ? `error: ${run.observed.error}` : run.observedLabel,
      clarifications: run.observed.clarifications,
      firstQuestion: run.observed.questions?.[0] || null,
      ...(run.judgement.clarify === false ? { clarifyCheck: 'failed' } : {}),
    })),
  };
}

// ---- report ----------------------------------------------------------------------------------

const percent = (value) => (value === null || value === undefined ? 'n/a' : `${Math.round(value * 1000) / 10}%`);
const cell = (value) => String(value ?? '').replace(/\|/g, '\\|').replace(/\r?\n/g, ' ');

function targetText(meta) {
  const org = meta.target?.org;
  const parts = [];
  if (org) parts.push(`Org: ${cell(org.name || 'unnamed')} (${cell(org.id || '?')})`);
  if (meta.target?.region) parts.push(`region ${cell(meta.target.region)}`);
  parts.push(`language ${cell(meta.language || 'flow default')}`);
  return `${parts.join(', ')}.`;
}

function renderReport(score, meta = {}) {
  const lines = [];
  const { totals } = score;
  lines.push(`# Navigator evaluation: ${cell(meta.flowName || 'flow')}`, '');
  lines.push(`Test set: ${cell(meta.testSetName || 'unnamed')} (${totals.cases} cases, ${meta.repeats || 1} repeat(s), ${totals.runs} sessions). Run: ${cell(meta.startedAt || '')}.`, '');
  lines.push(targetText(meta), '');
  lines.push('## Summary', '');
  lines.push(`- Pass rate (classification and clarification checks): ${percent(totals.accuracy)} (${totals.passed}/${totals.scored})`);
  lines.push(`- Classification accuracy: ${percent(totals.classificationAccuracy)}`);
  lines.push(`- Cases that passed on every repeat: ${totals.casesAlwaysPassed}/${totals.cases}`);
  lines.push(`- Consistency across repeats: ${percent(totals.consistency)}${totals.inconsistentCases.length ? ` (varied: ${totals.inconsistentCases.map(cell).join(', ')})` : ''}`);
  lines.push(`- Session errors: ${totals.errors}`);
  lines.push(`- Classification latency: p50 ${score.latencyMs.p50 ?? 'n/a'} ms, p95 ${score.latencyMs.p95 ?? 'n/a'} ms`);
  lines.push(`- Sessions retried after an instant failure (throttling) or an Error exit: ${score.throttling?.retriedRuns ?? 0}`, '');
  if (score.throttling?.suspected) lines.push(`> **Suspected throttling:** ${score.throttling.note}`, '');
  lines.push('## Per intent', '', '| Intent | Support | Precision | Recall | F1 |', '| --- | ---: | ---: | ---: | ---: |');
  for (const row of score.perIntent) lines.push(`| ${cell(row.intent)} | ${row.support} | ${percent(row.precision)} | ${percent(row.recall)} | ${percent(row.f1)} |`);
  lines.push('', '## Disambiguation', '');
  const clarification = score.clarification;
  lines.push(`- Sessions where Navigator asked at least one question: ${clarification.runsWithQuestions} (${percent(clarification.questionRate)}), mean ${clarification.meanQuestions ?? 'n/a'} per session`);
  lines.push(`- Asked when a question was expected: ${percent(clarification.askedWhenExpected)} of ${clarification.expected}`);
  lines.push(`- Correct after asking: ${percent(clarification.resolvedAfterQuestion)}`);
  lines.push(`- Questions where none was expected: ${clarification.unexpectedQuestions}`, '');
  if (score.reentry) {
    const { reentry } = score;
    lines.push('## Re-entry (multi-turn cases)', '');
    lines.push(`- Whole sequence as expected: ${percent(reentry.accuracy)} (${reentry.passed}/${reentry.runs})`);
    lines.push(`- First classification correct: ${percent(reentry.firstStepCorrect)}`);
    for (const [answer, entry] of Object.entries(reentry.answers)) lines.push(`- "${cell(answer)}" recorded where expected: ${percent(entry.rate)} (${entry.recorded}/${entry.expected})`);
    lines.push('');
  }
  lines.push('## Confusion (expected → observed)', '', '| Expected | Observed | Sessions |', '| --- | --- | ---: |');
  for (const [expected, row] of Object.entries(score.confusion)) {
    for (const [observed, count] of Object.entries(row)) lines.push(`| ${cell(expected)} | ${cell(observed)}${score.misclassified?.[expected]?.[observed] ? ' ✗' : ''} | ${count} |`);
  }
  if (Object.keys(score.byTag).length) {
    lines.push('', '## By tag', '', '| Tag | Sessions | Pass rate |', '| --- | ---: | ---: |');
    for (const [tag, row] of Object.entries(score.byTag)) lines.push(`| ${cell(tag)} | ${row.runs} | ${percent(row.accuracy)} |`);
  }
  if (score.failures.length) {
    lines.push('', '## Failures', '', '| Case | Repeat | Expected | Observed | Questions | First question |', '| --- | ---: | --- | --- | ---: | --- |');
    for (const row of score.failures) lines.push(`| ${cell(row.caseId)} | ${row.repeat} | ${cell(row.expected)} | ${cell(row.observed)}${row.clarifyCheck ? ' (clarification check failed)' : ''} | ${row.clarifications} | ${cell(row.firstQuestion || '')} |`);
  }
  lines.push('');
  return lines.join('\n');
}

// ---- comparing two evaluations ------------------------------------------------------------

function casePassRates(runs) {
  const byCase = new Map();
  for (const run of runs || []) {
    if (run.observed.kind === 'error') continue;
    const entry = byCase.get(run.caseId) || { runs: 0, passed: 0 };
    entry.runs += 1;
    if (run.judgement.pass) entry.passed += 1;
    byCase.set(run.caseId, entry);
  }
  return byCase;
}

/** Before (baseline) and after (current) for the headline metrics, each intent that moved, and the cases that improved or regressed. */
function compareScores(current, baseline, { runs = [], baselineRuns = [] } = {}) {
  const metric = (after, before) => ({
    before: before ?? null,
    after: after ?? null,
    delta: Number.isFinite(after) && Number.isFinite(before) ? Math.round((after - before) * 1000) / 1000 : null,
  });
  const intents = new Map();
  for (const row of baseline.perIntent) intents.set(row.intent, { before: row });
  for (const row of current.perIntent) intents.set(row.intent, { ...(intents.get(row.intent) || {}), after: row });
  const perIntent = [...intents.entries()].map(([intent, { before, after }]) => ({
    intent,
    recall: metric(after?.recall, before?.recall),
    precision: metric(after?.precision, before?.precision),
    f1: metric(after?.f1, before?.f1),
  })).filter((row) => [row.recall, row.precision, row.f1].some((item) => item.delta !== 0))
    .sort((left, right) => Math.abs(right.f1.delta ?? 1) - Math.abs(left.f1.delta ?? 1));
  const before = casePassRates(baselineRuns);
  const after = casePassRates(runs);
  const improved = [];
  const regressed = [];
  for (const [caseId, entry] of after) {
    const previous = before.get(caseId);
    if (!previous) continue;
    const change = entry.passed / entry.runs - previous.passed / previous.runs;
    if (change > 0) improved.push(caseId);
    else if (change < 0) regressed.push(caseId);
  }
  return {
    accuracy: metric(current.totals.accuracy, baseline.totals.accuracy),
    classificationAccuracy: metric(current.totals.classificationAccuracy, baseline.totals.classificationAccuracy),
    consistency: metric(current.totals.consistency, baseline.totals.consistency),
    questionRate: metric(current.clarification.questionRate, baseline.clarification.questionRate),
    reentry: current.reentry || baseline.reentry ? metric(current.reentry?.accuracy, baseline.reentry?.accuracy) : null,
    latencyP50Ms: metric(current.latencyMs.p50, baseline.latencyMs.p50),
    perIntent: perIntent.slice(0, 50),
    cases: {
      compared: [...after.keys()].filter((caseId) => before.has(caseId)).length,
      onlyInCurrent: [...after.keys()].filter((caseId) => !before.has(caseId)).length,
      improved: improved.slice(0, 50),
      regressed: regressed.slice(0, 50),
    },
  };
}

function renderComparison(comparison, meta = {}) {
  const change = (item, points = true) => {
    if (item.delta === null) return 'n/a';
    if (!points) return `${item.delta > 0 ? '+' : ''}${item.delta}`;
    return `${item.delta > 0 ? '+' : ''}${Math.round(item.delta * 1000) / 10} pts`;
  };
  const lines = ['## Compared with the baseline', ''];
  lines.push(`Baseline: ${cell(meta.baselineFile || 'baseline')} (run ${cell(meta.baselineStartedAt || '?')}).`, '');
  for (const warning of meta.warnings || []) lines.push(`> **Check:** ${cell(warning)}`, '');
  lines.push('| Metric | Baseline | Now | Change |', '| --- | ---: | ---: | ---: |');
  const rows = [
    ['Pass rate', comparison.accuracy], ['Classification accuracy', comparison.classificationAccuracy],
    ['Consistency', comparison.consistency], ['Question rate', comparison.questionRate],
    ...(comparison.reentry ? [['Re-entry sequences', comparison.reentry]] : []),
  ];
  for (const [name, item] of rows) lines.push(`| ${name} | ${percent(item.before)} | ${percent(item.after)} | ${change(item)} |`);
  lines.push(`| Latency p50 (ms) | ${comparison.latencyP50Ms.before ?? 'n/a'} | ${comparison.latencyP50Ms.after ?? 'n/a'} | ${change(comparison.latencyP50Ms, false)} |`, '');
  if (comparison.perIntent.length) {
    lines.push('### Intents that moved', '', '| Intent | Recall | Precision | F1 |', '| --- | --- | --- | --- |');
    const pair = (item) => `${percent(item.before)} → ${percent(item.after)}`;
    for (const row of comparison.perIntent) lines.push(`| ${cell(row.intent)} | ${pair(row.recall)} | ${pair(row.precision)} | ${pair(row.f1)} |`);
    lines.push('');
  }
  const { cases } = comparison;
  lines.push('### Cases', '');
  lines.push(`- Compared: ${cases.compared} (only in this run: ${cases.onlyInCurrent})`);
  lines.push(`- Improved: ${cases.improved.length ? cases.improved.map(cell).join(', ') : 'none'}`);
  lines.push(`- Regressed: ${cases.regressed.length ? cases.regressed.map(cell).join(', ') : 'none'}`, '');
  return lines.join('\n');
}

// ---- tuning ------------------------------------------------------------------------------------

const NO_CLASSIFICATION = new Set(['output', 'exit-no-intent']);

/**
 * Where to tune after an evaluation, from the failed runs: intents Navigator
 * mistook for others, intents it missed, out-of-scope requests it routed,
 * sessions that never classified, and multi-turn divergences. descriptions maps
 * "Category / Intent" to { runtime, org } so competing descriptions sit side by side.
 */
function tuningPlan(runs, score, { descriptions = new Map() } = {}) {
  const describe = (label) => descriptions.get(label) || null;
  const scored = runs.filter((run) => run.observed.kind !== 'error');
  const supportOf = new Map();
  for (const run of scored) supportOf.set(run.expectedLabel, (supportOf.get(run.expectedLabel) || 0) + 1);
  const confused = new Map();
  const missed = new Map();
  const falsePositives = new Map();
  const sessionProblems = [];
  const divergences = [];
  for (const run of scored) {
    if (run.judgement.classification) continue;
    const { expect, observed } = run;
    if (Array.isArray(expect.sequence)) {
      const steps = stepsOf(observed);
      const at = expect.sequence.findIndex((step, position) => !stepMatches(step, steps[position]));
      if (at >= 0) divergences.push({ caseId: run.caseId, repeat: run.repeat, step: at, expected: stepLabel(expect.sequence[at]), observed: steps[at] ? stepLabel(steps[at]) : observed.kind === 'sequence' ? 'nothing more' : observed.kind });
      continue;
    }
    if (expect.intent !== undefined || expect.category !== undefined) {
      if (observed.kind === 'intent') {
        const key = `${run.expectedLabel}\u0000${run.observedLabel}`;
        const entry = confused.get(key) || { expected: run.expectedLabel, observed: run.observedLabel, sessions: 0, cases: new Set() };
        entry.sessions += 1;
        entry.cases.add(run.caseId);
        confused.set(key, entry);
      } else if (NO_CLASSIFICATION.has(observed.kind)) {
        const entry = missed.get(run.expectedLabel) || { expected: run.expectedLabel, sessions: 0, observed: {}, cases: new Set() };
        entry.sessions += 1;
        entry.observed[run.observedLabel] = (entry.observed[run.observedLabel] || 0) + 1;
        entry.cases.add(run.caseId);
        missed.set(run.expectedLabel, entry);
      } else {
        sessionProblems.push({ caseId: run.caseId, repeat: run.repeat, observed: run.observedLabel });
      }
    } else if (observed.kind === 'intent') {
      const entry = falsePositives.get(run.observedLabel) || { intent: run.observedLabel, sessions: 0, cases: new Set() };
      entry.sessions += 1;
      entry.cases.add(run.caseId);
      falsePositives.set(run.observedLabel, entry);
    }
  }
  const bySessions = (left, right) => right.sessions - left.sessions;
  const cases = (entry) => [...entry.cases].slice(0, 20);
  const nameOf = (label) => String(label).split(' / ').pop();
  return {
    confusions: [...confused.values()].sort(bySessions).slice(0, 30).map((entry) => ({
      expected: entry.expected,
      observed: entry.observed,
      sessions: entry.sessions,
      share: ratio(entry.sessions, supportOf.get(entry.expected)),
      cases: cases(entry),
      descriptions: { expected: describe(entry.expected), observed: describe(entry.observed) },
      advice: `Navigator chose "${nameOf(entry.observed)}" for "${nameOf(entry.expected)}" requests. Make the two descriptions exclusive: say what ${nameOf(entry.expected)} covers that ${nameOf(entry.observed)} does not, and the reverse, and keep example phrases specific to one of them. If customers mean both, merge them or let a clarifying question decide.`,
    })),
    missed: [...missed.values()].sort(bySessions).slice(0, 30).map((entry) => ({
      expected: entry.expected,
      sessions: entry.sessions,
      share: ratio(entry.sessions, supportOf.get(entry.expected)),
      observed: entry.observed,
      cases: cases(entry),
      description: describe(entry.expected),
      advice: `Navigator found no intent for "${nameOf(entry.expected)}" requests. Widen its description with the customer's goal in their own words and the common variants, and check the test utterances are in the flow's language.`,
    })),
    falsePositives: [...falsePositives.values()].sort(bySessions).slice(0, 30).map((entry) => ({
      intent: entry.intent,
      sessions: entry.sessions,
      cases: cases(entry),
      description: describe(entry.intent),
      advice: `Requests outside the taxonomy went to "${nameOf(entry.intent)}". Narrow its description: say what it does not cover.`,
    })),
    sessionProblems: sessionProblems.slice(0, 30),
    reentry: divergences.length ? { failingRuns: divergences.length, divergences: divergences.slice(0, 30) } : null,
    weakIntents: score.perIntent.filter((row) => row.f1 !== null && row.f1 < 0.8).map((row) => ({ intent: row.intent, support: row.support, precision: row.precision, recall: row.recall, f1: row.f1 })),
    clarification: {
      unexpectedQuestions: score.clarification.unexpectedQuestions,
      askedWhenExpected: score.clarification.askedWhenExpected,
      advice: score.clarification.unexpectedQuestions
        ? 'Navigator asked clarifying questions on requests that should route at once: the intents it hesitates between are too close; differentiate their descriptions.'
        : null,
    },
  };
}

/**
 * The intents a tuning plan points at, cut from a gc-customer-intents export with their
 * categories, as a desired-state file to edit and plan. It holds only these entries, so it
 * must never be planned with --prune.
 */
function tuningSubset(taxonomy, plan) {
  const wanted = new Set([
    ...plan.confusions.flatMap((item) => [item.expected, item.observed]),
    ...plan.missed.map((item) => item.expected),
    ...plan.falsePositives.map((item) => item.intent),
    ...plan.weakIntents.map((item) => item.intent),
  ]);
  const found = new Set();
  const categories = [];
  for (const category of Array.isArray(taxonomy?.categories) ? taxonomy.categories : []) {
    if (!isMapping(category)) continue;
    const intents = (Array.isArray(category.intents) ? category.intents : []).filter((intent) => isMapping(intent) && wanted.has(`${category.name} / ${intent.name}`));
    if (!intents.length) continue;
    if (!category.id || intents.some((intent) => !intent.id)) {
      throw new Error('The taxonomy file has entries without an id; cut the subset from a gc-customer-intents export, which carries them (without ids, plan would create new intents).');
    }
    for (const intent of intents) found.add(`${category.name} / ${intent.name}`);
    categories.push({ ...category, intents: intents.map((intent) => ({ ...intent })) });
  }
  return {
    desired: { version: taxonomy?.version ?? 1, ...(isMapping(taxonomy?.target) ? { target: taxonomy.target } : {}), categories },
    intents: found.size,
    unmatched: [...wanted].filter((label) => !found.has(label)).sort(),
  };
}

function renderTuning(plan, meta = {}) {
  const lines = [`# Navigator tuning worksheet: ${cell(meta.flowName || 'flow')}`, ''];
  lines.push(`From ${cell(meta.resultsFile || 'results')} (run ${cell(meta.startedAt || '?')}). ${targetText(meta)}`, '');
  lines.push('Change one thing at a time, rerun the same test set, and compare with navigator-eval-report --baseline.', '');
  const text = (value) => (value ? cell(value) : '_none_');
  if (plan.confusions.length) {
    lines.push('## Mistaken for another intent', '');
    for (const item of plan.confusions) {
      lines.push(`### ${cell(item.expected)} → ${cell(item.observed)} (${item.sessions} sessions, ${percent(item.share)})`, '');
      lines.push(`- ${cell(item.advice)}`);
      lines.push(`- ${cell(item.expected)} (runtime): ${text(item.descriptions.expected?.runtime)}`);
      if (item.descriptions.expected?.org !== undefined) lines.push(`- ${cell(item.expected)} (org): ${text(item.descriptions.expected.org)}`);
      lines.push(`- ${cell(item.observed)} (runtime): ${text(item.descriptions.observed?.runtime)}`);
      if (item.descriptions.observed?.org !== undefined) lines.push(`- ${cell(item.observed)} (org): ${text(item.descriptions.observed.org)}`);
      lines.push(`- Cases: ${item.cases.map(cell).join(', ')}`, '');
    }
  }
  if (plan.missed.length) {
    lines.push('## No intent found', '');
    for (const item of plan.missed) {
      lines.push(`- **${cell(item.expected)}** (${item.sessions} sessions, ${percent(item.share)}; ${Object.entries(item.observed).map(([label, count]) => `${cell(label)} ×${count}`).join(', ')}): ${cell(item.advice)} Runtime description: ${text(item.description?.runtime)}`);
    }
    lines.push('');
  }
  if (plan.falsePositives.length) {
    lines.push('## Out-of-scope requests that were routed', '');
    for (const item of plan.falsePositives) lines.push(`- **${cell(item.intent)}** (${item.sessions} sessions): ${cell(item.advice)} Runtime description: ${text(item.description?.runtime)}`);
    lines.push('');
  }
  if (plan.reentry) {
    lines.push('## Re-entry divergences', '', '| Case | Repeat | Step | Expected | Observed |', '| --- | ---: | ---: | --- | --- |');
    for (const item of plan.reentry.divergences) lines.push(`| ${cell(item.caseId)} | ${item.repeat} | ${item.step + 1} | ${cell(item.expected)} | ${cell(item.observed)} |`);
    lines.push('');
  }
  if (plan.sessionProblems.length) {
    lines.push('## Sessions that never classified', '', 'Check the case steps and the flow layout before tuning descriptions.', '');
    for (const item of plan.sessionProblems) lines.push(`- ${cell(item.caseId)} (repeat ${item.repeat}): ${cell(item.observed)}`);
    lines.push('');
  }
  if (plan.descriptionWarnings?.length) {
    lines.push('## Description checks', '');
    for (const warning of plan.descriptionWarnings) lines.push(`- ${cell(warning.message)}${warning.names ? ` (${warning.names.map(cell).join('; ')})` : ''}`);
    lines.push('');
  }
  if (plan.clarification.advice) lines.push('## Clarifying questions', '', cell(plan.clarification.advice), '');
  return lines.join('\n');
}

module.exports = {
  ANSWERS,
  CLOSING_STEP,
  EVAL_SUFFIX,
  EVAL_VARIABLE,
  FAST_FAILURE_MS,
  LIMITS,
  RESULTS_KIND,
  SEQUENCE_SEPARATOR,
  STEP_EVENTS,
  buildRun,
  classifierIndex,
  compareScores,
  evalFlow,
  expectedLabel,
  gateQuestions,
  isEvalFlow,
  isFastFailure,
  isRetryable,
  isMultiTurnEvalFlow,
  judgeRun,
  observeSession,
  observedLabel,
  parseOutcome,
  reentrySettings,
  renderComparison,
  renderReport,
  renderTuning,
  scoreRuns,
  testSetSkeleton,
  tuningPlan,
  tuningSubset,
  validateTestSet,
};
