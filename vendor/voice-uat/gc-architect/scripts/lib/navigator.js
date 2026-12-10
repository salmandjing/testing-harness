'use strict';

// Navigator (beta) generators. Navigator is the agentic front door of bot flows
// (Archy refuses it in digital bot flows): Agentic Ask for Intent classifies the customer's request
// against the org's customer intent taxonomy (linked in settingsIntentClassifier)
// and branches per intent; short-term memory binds a conversation schema
// (settingsBotFlow.conversationAttribute). Layouts mirror Navigator exports.

const crypto = require('crypto');
const { ASK_FOR_INTENT_OUTPUTS, INTENT_SOURCE, classifierCategories, linkedSourceId } = require('./archy');

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
// Every export carries settingsIntentClassifier.version; new classifiers start where Architect starts.
const CLASSIFIER_VERSION = '1.0';
const byName = (left, right) => String(left.name).localeCompare(String(right.name));
const SELECTION_HELP = 'Pick categories with --intent-category <name|id>, single intents with --intent <name|id> (both repeatable), or --all-categories.';

function asList(value) {
  if (value === undefined || value === null) return [];
  return (Array.isArray(value) ? value : [value]).map((item) => String(item).trim()).filter(Boolean);
}

function matchOne(entities, ref, label) {
  if (UUID.test(ref)) {
    const hit = entities.find((item) => item.id === ref);
    if (!hit) throw new Error(`No ${label} has id ${ref}.`);
    return hit;
  }
  const exact = entities.filter((item) => item.name === ref);
  const hits = exact.length ? exact : entities.filter((item) => String(item.name).toLowerCase() === ref.toLowerCase());
  if (hits.length === 1) return hits[0];
  if (hits.length > 1) throw new Error(`${hits.length} ${label}s are named "${ref}"; pass its id instead.`);
  const near = entities.filter((item) => String(item.name).toLowerCase().includes(ref.toLowerCase())).slice(0, 10).map((item) => item.name);
  throw new Error(`No ${label} is named "${ref}".${near.length ? ` Similar: ${near.join('; ')}.` : ''}`);
}

/**
 * Choose categories and intents from the org taxonomy. A category brings all
 * of its intents; an intent brings only itself (plus its category).
 */
function selectTaxonomy(categories, intents, { categoryRefs = [], intentRefs = [], all = false } = {}) {
  const chosenCategories = new Map();
  const chosenIntents = new Map();
  const wholeCategories = new Set();
  const pickCategory = (category) => chosenCategories.set(category.id, category);
  if (all) categories.forEach((category) => { pickCategory(category); wholeCategories.add(category.id); });
  for (const ref of asList(categoryRefs)) {
    const category = matchOne(categories, ref, 'customer intent category');
    pickCategory(category);
    wholeCategories.add(category.id);
  }
  for (const ref of asList(intentRefs)) {
    const intent = matchOne(intents, ref, 'customer intent');
    const category = categories.find((item) => item.id === intent.category?.id);
    if (!category) throw new Error(`Customer intent "${intent.name}" belongs to no category the org lists.`);
    pickCategory(category);
    chosenIntents.set(intent.id, intent);
  }
  if (!chosenCategories.size) throw new Error(`Nothing selected. ${SELECTION_HELP}`);
  for (const intent of intents) {
    if (wholeCategories.has(intent.category?.id)) chosenIntents.set(intent.id, intent);
  }
  const selected = [...chosenCategories.values()].sort(byName).map((category) => ({
    category,
    intents: [...chosenIntents.values()].filter((intent) => intent.category?.id === category.id).sort(byName),
  }));
  const reserved = selected.filter((item) => ASK_FOR_INTENT_OUTPUTS.includes(item.category.name)).map((item) => item.category.name);
  if (reserved.length) throw new Error(`Category name(s) ${reserved.join(', ')} collide with Agentic Ask for Intent's fixed outputs; rename them in the org first.`);
  return selected;
}

// The entry's own description is what Navigator classifies with at runtime;
// source.description mirrors the org taxonomy it was built from. A description
// that differs from its source description was tuned in the flow and survives
// a re-sync, as do keys this skill does not write. Without a source
// description there is nothing to tell a tuned one apart, so the org wins.
function isTuned(previous) {
  return isMapping(previous) && typeof previous.description === 'string' && previous.description.trim() !== ''
    && isMapping(previous.source) && typeof previous.source.description === 'string'
    && previous.description !== previous.source.description;
}

function classifierEntry(entity, localId, previous = null, { resetDescriptions = false } = {}) {
  const kept = isMapping(previous) ? { ...previous } : {};
  delete kept.intents;
  const entry = { ...kept, id: localId, name: entity.name };
  if (!resetDescriptions && isTuned(previous)) entry.description = previous.description;
  else if (entity.description) entry.description = entity.description;
  else delete entry.description;
  entry.source = { ...(isMapping(previous?.source) ? previous.source : {}), name: INTENT_SOURCE, id: entity.id };
  if (entity.description) entry.source.description = entity.description;
  else delete entry.source.description;
  return entry;
}

/** Classifier entries already in a flow, keyed by the org id they link to. */
function entriesOf(flow) {
  const entries = new Map();
  for (const category of classifierCategories(flow)) {
    if (linkedSourceId(category)) entries.set(linkedSourceId(category), category);
    for (const intent of Array.isArray(category.intents) ? category.intents : []) {
      if (isMapping(intent) && linkedSourceId(intent)) entries.set(linkedSourceId(intent), intent);
    }
  }
  return entries;
}

/** Local ids already in a flow, keyed by the org id they link to, so a re-sync keeps them stable. */
function localIdsOf(flow) {
  const ids = new Map();
  for (const [sourceId, entry] of entriesOf(flow)) if (typeof entry.id === 'string') ids.set(sourceId, entry.id);
  return ids;
}

/**
 * report (optional): receives keptOverrides (flow-tuned descriptions kept) and
 * updatedFromOrg (entries whose description now follows a changed org description).
 */
function buildClassifier(selection, { previousIds = new Map(), previousEntries = new Map(), randomId = crypto.randomUUID, resetDescriptions = false, report = null } = {}) {
  const idFor = (entity) => previousIds.get(entity.id) || randomId();
  const make = (entity, label) => {
    const previous = previousEntries.get(entity.id) || null;
    const entry = classifierEntry(entity, idFor(entity), previous, { resetDescriptions });
    if (report && previous) {
      if (!resetDescriptions && isTuned(previous)) report.keptOverrides.push(label);
      else if ((previous.description ?? null) !== (entry.description ?? null)) report.updatedFromOrg.push(label);
    }
    return entry;
  };
  return {
    categories: selection.map(({ category, intents }) => ({
      ...make(category, category.name),
      intents: intents.map((intent) => make(intent, `${category.name} / ${intent.name}`)),
    })),
  };
}

/** Branches of an existing Agentic Ask for Intent, keyed by the org intent id they belong to. */
function branchesBySource(flow, outputs) {
  const branches = new Map();
  if (!outputs || typeof outputs !== 'object') return branches;
  for (const category of classifierCategories(flow)) {
    const group = outputs[category.name];
    if (!group || typeof group !== 'object') continue;
    for (const intent of Array.isArray(category.intents) ? category.intents : []) {
      const sourceId = linkedSourceId(intent);
      if (sourceId && group[intent.name] !== undefined) branches.set(sourceId, { branch: group[intent.name], label: `${category.name} / ${intent.name}` });
    }
  }
  return branches;
}

function hasActions(branch) {
  return Boolean(branch && Array.isArray(branch.actions) && branch.actions.length);
}

/**
 * Outputs for an Agentic Ask for Intent: one branch per classifier intent plus
 * the fixed outputs. Previous branches are carried over by org intent id, so
 * renamed intents keep their actions; routes give a branch new actions.
 */
function buildAskOutputs(classifier, { previous = new Map(), previousFixed = {}, routes = new Map() } = {}) {
  const outputs = {};
  const kept = new Set();
  for (const category of classifier.categories) {
    outputs[category.name] = {};
    for (const intent of category.intents) {
      const sourceId = intent.source.id;
      if (routes.has(sourceId)) outputs[category.name][intent.name] = routes.get(sourceId);
      else if (previous.has(sourceId)) {
        outputs[category.name][intent.name] = previous.get(sourceId).branch;
        kept.add(sourceId);
      } else outputs[category.name][intent.name] = { none: true };
    }
  }
  outputs.failure = previousFixed.failure ?? { none: true };
  outputs.timeout = previousFixed.timeout ?? { none: true };
  outputs.maxNoInputs = previousFixed.maxNoInputs ?? { enabled: false };
  outputs.maxNoMatches = previousFixed.maxNoMatches ?? { enabled: false };
  const dropped = [...previous.entries()]
    .filter(([sourceId, item]) => !kept.has(sourceId) && !routes.has(sourceId) && hasActions(item.branch))
    .map(([, item]) => item.label);
  return { outputs, dropped };
}

function callVirtualAgentBranch(virtualAgentName) {
  return {
    actions: [{
      callAgenticVirtualAgent: {
        name: `Call ${virtualAgentName}`.slice(0, 100),
        agenticVirtualAgent: { [virtualAgentName]: { ver_latestPublished: { inputs: {}, exitReason: { noValue: true } } } },
      },
    }],
  };
}

// The same rules as gc-conversation-schemas validate --navigator: attributes a
// customer can set through Navigator memory that a flow might trust, and secrets.
const MEMORY_FLAG_PREFIXES = new Set(['is', 'has', 'was', 'can', 'should', 'allow', 'allowed']);
const MEMORY_TRUST_WORD = /^(verif\w*|authent\w*|authori[sz]\w*|auth|vip|tier|priority|eligib\w*|approv\w*|consent\w*|fraud\w*|risk\w*|block\w*|kyc|aml|entitle\w*|trust\w*|whitelist\w*|allowlist\w*)$/;
const MEMORY_SECRET_WORD = /^(password\w*|passcode\w*|passwd|pin|otp|cvv\d*|cvc\d*|pan|ssn|secret\w*|iban)$/;
const MEMORY_DECISION_VALUES = new Set(['approved', 'authenticated', 'authorized', 'authorised', 'verified', 'eligible', 'ineligible', 'vip', 'fraud', 'fraudulent', 'blocked', 'denied', 'rejected', 'escalated', 'transferred', 'resolved']);

function memoryNameWords(name) {
  return String(name).replace(/([a-z0-9])([A-Z])/g, '$1 $2').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
}

/** [{ attribute, reasons }] with reasons from trusted-name, flag, decision-values, secret-like. */
function memoryOverwriteRisks(jsonSchema) {
  const properties = isMapping(jsonSchema?.properties) ? jsonSchema.properties : {};
  const risks = [];
  for (const [name, field] of Object.entries(properties)) {
    if (!isMapping(field)) continue;
    const words = memoryNameWords(name);
    const ref = Array.isArray(field.allOf) && field.allOf.length === 1 ? field.allOf[0]?.$ref : null;
    const coreType = typeof ref === 'string' ? (/^#\/definitions\/([A-Za-z0-9_-]+)$/.exec(ref) || [])[1] || null : null;
    const reasons = [];
    if ([...words, ...memoryNameWords(field.title || '')].some((word) => MEMORY_TRUST_WORD.test(word))) reasons.push('trusted-name');
    if (coreType === 'boolean' || MEMORY_FLAG_PREFIXES.has(words[0])) reasons.push('flag');
    if ((Array.isArray(field.enum) ? field.enum : []).some((value) => MEMORY_DECISION_VALUES.has(String(value).toLowerCase()))) reasons.push('decision-values');
    if (words.some((word) => MEMORY_SECRET_WORD.test(word)) || (words.includes('card') && words.includes('number'))) reasons.push('secret-like');
    if (reasons.length) risks.push({ attribute: name, reasons });
  }
  return risks;
}

const ROUTE_VARIABLE = 'Flow.NavigatorRoute';
const ROUTE_CODE = /^[A-Za-z0-9_.:-]{1,50}$/;
const DEFAULT_TRANSFER_MESSAGES = {
  transfer: "One moment, I'm connecting you with someone who can help.",
  transferFailure: "Sorry, I can't connect you right now. Please try again later.",
};

/** "<intent>=<agent>" or "<intent>=ava:<agent>", "<intent>=queue:<queue>", "<intent>=exit:<code>". */
function parseRoute(pair) {
  const text = String(pair);
  const split = text.indexOf('=');
  if (split < 1 || split === text.length - 1) {
    throw new Error('--route takes "<intent name or id>=<target>": an agentic virtual agent name (or ava:<name>), queue:<queue name>, or exit:<code>.');
  }
  const target = text.slice(split + 1).trim();
  const match = /^(ava|queue|exit):(.*)$/i.exec(target);
  const kind = match ? match[1].toLowerCase() : 'ava';
  const value = (match ? match[2] : target).trim();
  if (!value) throw new Error(`--route "${text}": the ${kind} target is empty.`);
  if (kind === 'exit' && !ROUTE_CODE.test(value)) throw new Error(`--route "${text}": exit codes are 1-50 letters, digits, _ . : or -.`);
  return { intentRef: text.slice(0, split).trim(), kind, value };
}

function routeAction(code) {
  return { updateData: { name: 'Set Navigator route', statements: [{ string: { variable: ROUTE_VARIABLE, value: { lit: code } } }] } };
}

// Transfer to ACD as voice bot-flow exports write it, then Disconnect: actions
// after a transfer run only when it fails, and they must not re-enter Navigator.
function transferTask(queueName, refId, text) {
  return {
    task: {
      name: `Transfer to ${queueName}`.slice(0, 100),
      refId,
      actions: [
        {
          transferToAcd: {
            name: 'Transfer to ACD',
            targetQueue: { lit: { name: queueName } },
            preTransferCommunication: { exp: `MakeCommunication("${text.transfer}")` },
            failureTransferCommunication: { exp: `MakeCommunication("${text.transferFailure}")` },
            priority: { lit: 0 },
            preferredAgents: { noValue: true },
            languageSkill: { noValue: true },
            failureOutputs: { errorType: { noValue: true }, errorMessage: { noValue: true } },
          },
        },
        { disconnect: { name: 'Disconnect' } },
      ],
    },
  };
}

/**
 * Branches, tasks and variables for resolved routes ([{ intentId, kind, value }]):
 * ava calls the agentic virtual agent; queue jumps to one transfer task per
 * queue; exit sets Flow.NavigatorRoute (an output) and ends the bot flow so the
 * calling flow can act on the code.
 */
function buildRoutes(rootKey, routes, messages = {}) {
  const text = {
    transfer: messageText(messages.transfer ?? DEFAULT_TRANSFER_MESSAGES.transfer, '--transfer-message'),
    transferFailure: messageText(messages.transferFailure ?? DEFAULT_TRANSFER_MESSAGES.transferFailure, '--transfer-failure-message'),
  };
  const branches = new Map();
  const tasks = [];
  const transferTasks = new Map();
  let exits = false;
  for (const route of routes) {
    if (route.kind === 'ava') {
      branches.set(route.intentId, callVirtualAgentBranch(route.value));
    } else if (route.kind === 'queue') {
      if (!transferTasks.has(route.value)) {
        const refId = `Navigator transfer ${transferTasks.size + 1}_${21 + transferTasks.size}`;
        transferTasks.set(route.value, refId);
        tasks.push(transferTask(route.value, refId, text));
      }
      branches.set(route.intentId, { actions: [{ jumpToTask: { name: `Transfer to ${route.value}`.slice(0, 100), targetTaskRef: taskRef(rootKey, transferTasks.get(route.value)) } }] });
    } else if (route.kind === 'exit') {
      exits = true;
      branches.set(route.intentId, { actions: [routeAction(route.value), { exitBotFlow: { name: `Exit with ${route.value}`.slice(0, 100) } }] });
    } else {
      throw new Error(`Unknown route kind: ${route.kind}`);
    }
  }
  const variables = exits ? [{ stringVariable: { name: ROUTE_VARIABLE, initialValue: { noValue: true }, isInput: false, isOutput: true } }] : [];
  return { branches, tasks, variables, exits };
}

function askForIntentAction(outputs) {
  return { agenticAskForIntent: { name: 'Agentic Ask for Intent', outputs } };
}

function memoryReadAction(memory, variable) {
  return {
    getConversationAttribute: {
      name: 'Read Short-Term Memory',
      output: { var: variable },
      failureOutputs: { errorType: { noValue: true }, errorMessage: { noValue: true } },
      recordId: { exp: memory.recordId },
      conversationCustomAttributeSchema: { name: memory.schema },
    },
  };
}

function memoryBinding(memory) {
  return {
    name: memory.schema,
    recordId: { exp: memory.recordId },
    divisions: memory.divisions ? { exp: memory.divisions } : { lit: [] },
  };
}

const REENTRY_LAYOUTS = ['aae', 'gate', 'none'];
const DEFAULT_REENTRY = 'aae';

// Agentic Ask for Intent always speaks its own opening question, so the greeting is a statement.
const DEFAULT_MESSAGES = {
  greeting: "Hello, I'm the virtual assistant. I can help with a few things, and if you'd like to speak to a person, I can bring one in.",
  anythingElse: 'Is there anything else I can help you with today?',
  goodbye: 'Thank you for contacting us. Goodbye.',
  fallback: "Sorry, I couldn't work out how to help with that. Let me hand you over to someone who can.",
};

const NAVIGATOR_TASK = 'Navigator_11';
const GATE_TASK = 'Anything else gate_12';
const FALLBACK_TASK = 'Navigator fallback_13';
const NEEDS_SERVED = 'Flow.NavigatorNeedsServed';
const taskRef = (rootKey, refId) => `/${rootKey}/tasks/task[${refId}]`;

function messageText(value, label) {
  const text = String(value).trim();
  if (!text || text.length > 1000 || /["\r\n\\]/.test(text)) throw new Error(`${label} must be one line of up to 1000 characters without double quotes or backslashes.`);
  return text;
}

function sayAction(name, text) {
  return { communicate: { name, communication: { exp: `MakeCommunication("${text}")` } } };
}

function goodbyeActions(text) {
  return [sayAction('Goodbye', text), { exitBotFlow: { name: 'Exit completed' } }];
}

/** The "anything else?" yes/no gate: yes re-enters the Navigator task, no or silence says goodbye. */
function anythingElseGate(rootKey, messages) {
  return {
    askForBoolean: {
      name: 'Anything else?',
      question: { exp: `MakeCommunication("${messages.anythingElse}")` },
      noInput: { noValue: true },
      noMatch: { noValue: true },
      voiceEndOfInputTimeout: { noValue: true },
      outputs: {
        yes: { actions: [{ jumpToTask: { name: 'Next need', targetTaskRef: taskRef(rootKey, NAVIGATOR_TASK) } }] },
        no: { actions: goodbyeActions(messages.goodbye) },
        maxNoInputs: { enabled: true, actions: goodbyeActions(messages.goodbye) },
        maxNoMatches: { enabled: false },
      },
    },
  };
}

// Silence after Agentic Anything Else's question reaches the fallback task too, so
// once a need was served the fallback says goodbye instead of handing over.
const countNeedAction = () => ({
  updateData: { name: 'Count the need served', statements: [{ integer: { variable: NEEDS_SERVED, value: { exp: `${NEEDS_SERVED} + 1` } } }] },
});

function goodbyeOnceServed(messages) {
  return {
    decision: {
      name: 'Was a need already served?',
      condition: { exp: `${NEEDS_SERVED} > 0` },
      outputs: { yes: { actions: [sayAction('Goodbye after silence', messages.goodbye), { exitBotFlow: { name: 'Exit after silence' } }] } },
    },
  };
}

/** Unmatched, timed-out or unrecognised turns land here, never in a silent exit. */
function fallbackTask(messages, exitRoutes = false, { countsNeeds = false } = {}) {
  return {
    task: {
      name: 'Navigator fallback',
      refId: FALLBACK_TASK,
      actions: [
        ...(countsNeeds ? [goodbyeOnceServed(messages)] : []),
        sayAction('Fallback message', messages.fallback),
        ...(exitRoutes ? [routeAction('fallback')] : []),
        { exitBotFlow: { name: 'Hand back for transfer' } },
      ],
    },
  };
}

// With limits, Ask for Intent's own no-input and no-match limits go to the fallback
// too: inside Agentic Anything Else, Exit Bot Flow in the recognition failure task
// does not end the flow when Ask for Intent raised the event, which asks again.
function withFallbackOutputs(outputs, rootKey, { limits = false } = {}) {
  const toFallback = (name) => ({ actions: [{ callTask: { name, targetTaskRef: taskRef(rootKey, FALLBACK_TASK) } }] });
  const isNone = (output) => !output || output.none === true;
  const isOff = (output) => !output || output.enabled === false;
  const routed = {
    ...outputs,
    failure: isNone(outputs.failure) ? toFallback('Fallback on failure') : outputs.failure,
    timeout: isNone(outputs.timeout) ? toFallback('Fallback on timeout') : outputs.timeout,
  };
  if (!limits) return routed;
  return {
    ...routed,
    maxNoInputs: isOff(outputs.maxNoInputs) ? { enabled: true, ...toFallback('Fallback on silence') } : outputs.maxNoInputs,
    maxNoMatches: isOff(outputs.maxNoMatches) ? { enabled: true, ...toFallback('Fallback on no match') } : outputs.maxNoMatches,
  };
}

const FLOW_KEY_ORDER = [
  'name', 'description', 'division', 'startUpRef', 'defaultLanguage', 'supportedLanguages', 'variables',
  'settingsActionDefaults', 'settingsErrorHandling', 'settingsPrompts', 'settingsBotFlow', 'settingsUserInput',
  'settingsKnowledge', 'settingsVirtualAgent', 'tasks', 'bots', 'settingsNaturalLanguageUnderstanding', 'settingsIntentClassifier',
];

function ordered(flow) {
  const output = {};
  for (const key of FLOW_KEY_ORDER) if (flow[key] !== undefined) output[key] = flow[key];
  for (const [key, value] of Object.entries(flow)) if (output[key] === undefined) output[key] = value;
  return output;
}

/**
 * Turn a parsed bot template into a Navigator flow: Navigator on, optional
 * short-term memory, the classifier, a greeting Communicate, one Agentic Ask for
 * Intent whose failure and timeout reach a fallback task, and a re-entry layout:
 * - aae (default): Agentic Anything Else around the Ask for Intent; it asks its own
 *   "anything else?" after each need (published and run 2026-11-11);
 * - gate: a Navigator task holding the Ask for Intent, then an "anything else?"
 *   yes/no gate that re-enters it (publishes; verified 2026-10-15);
 * - none: one pass, then goodbye.
 */
function navigatorFlow(doc, { type, language, classifier, outputs, memory = null, memoryRead = null, reentry = DEFAULT_REENTRY, messages = {}, routeTasks = [], routeVariables = [], exitRoutes = false }) {
  if (!REENTRY_LAYOUTS.includes(reentry)) throw new Error(`--reentry must be one of ${REENTRY_LAYOUTS.join(', ')}.`);
  const text = {
    greeting: messageText(messages.greeting ?? DEFAULT_MESSAGES.greeting, '--greeting'),
    anythingElse: messageText(messages.anythingElse ?? DEFAULT_MESSAGES.anythingElse, '--anything-else'),
    goodbye: messageText(messages.goodbye ?? DEFAULT_MESSAGES.goodbye, '--goodbye'),
    fallback: messageText(messages.fallback ?? DEFAULT_MESSAGES.fallback, '--fallback-message'),
  };
  const rootKey = Object.keys(doc)[0];
  const flow = { ...doc[rootKey] };
  flow.settingsBotFlow = { ...(flow.settingsBotFlow || {}), virtualAgentEnabled: true, navigatorVirtualAgentEnabled: true };
  if (memory) flow.settingsBotFlow.conversationAttribute = memoryBinding(memory);
  if (type === 'bot') {
    // Off by default: called AVAs and Guides then get neither the intent nor the caller's recent turns.
    flow.settingsBotFlow.enableSystemContext = { lit: true };
    // Without callGuide's processing prompt the import job warns about the Voice Processing Prompt.
    const seconds = { voiceEndOfInputTimeout: { lit: { seconds: 1 } } };
    flow.settingsActionDefaults = {
      callGuide: { voiceProcessingPrompt: { exp: 'MakeCommunication(PromptSystem.processing_keyboard)' } },
      ...(flow.settingsActionDefaults || {}),
      agenticAskForIntent: seconds,
      agenticAnythingElse: seconds,
    };
  }
  if (!flow.settingsVirtualAgent) flow.settingsVirtualAgent = { summarization: { lit: false }, assignWrapupCodes: { lit: false } };
  if (routeVariables.length) flow.variables = [...(Array.isArray(flow.variables) ? flow.variables : []), ...routeVariables];
  if (reentry === 'aae') {
    flow.variables = [...(Array.isArray(flow.variables) ? flow.variables : []), {
      integerVariable: { name: NEEDS_SERVED, initialValue: { lit: 0 }, isInput: false, isOutput: false },
    }];
  }
  if (memoryRead) {
    flow.variables = [...(Array.isArray(flow.variables) ? flow.variables : []), {
      customJsonVariable: {
        name: memoryRead,
        initialValue: { noValue: true },
        isInput: false,
        isOutput: false,
        type: { conversationAttribute: { name: memory.schema, record: true } },
      },
    }];
  }
  const first = Array.isArray(flow.bots) && flow.bots[0]?.bot ? flow.bots[0].bot : { name: 'Default Bot', refId: 'Default Bot_10' };
  const intentStep = [askForIntentAction(withFallbackOutputs(outputs, rootKey, { limits: reentry === 'aae' }))];
  if (memoryRead) intentStep.push(memoryReadAction(memory, memoryRead));
  const greeting = sayAction('Greeting', text.greeting);
  const tasks = [];
  let actions;
  if (reentry === 'gate') {
    tasks.push(
      { task: { name: 'Navigator', refId: NAVIGATOR_TASK, actions: [...intentStep, { jumpToTask: { name: 'Offer another need', targetTaskRef: taskRef(rootKey, GATE_TASK) } }] } },
      { task: { name: 'Anything else gate', refId: GATE_TASK, actions: [anythingElseGate(rootKey, text)] } },
    );
    actions = [greeting, { jumpToTask: { name: 'Start Navigator', targetTaskRef: taskRef(rootKey, NAVIGATOR_TASK) } }];
  } else if (reentry === 'aae') {
    // Agentic Anything Else speaks its own question after the loop body, so the loop ends without a Communicate.
    const loop = [...intentStep, countNeedAction()];
    actions = [greeting, { agenticAnythingElse: { name: 'Agentic Anything Else', outputs: { loop: { actions: loop } } } }, ...goodbyeActions(text.goodbye)];
  } else {
    actions = [greeting, ...intentStep, ...goodbyeActions(text.goodbye)];
  }
  tasks.push(...routeTasks, fallbackTask(text, exitRoutes, { countsNeeds: reentry === 'aae' }));
  flow.tasks = tasks;
  flow.bots = [{ bot: { name: first.name, refId: first.refId, actions } }];
  // The handover message is only writable while recognition failures exit; the fallback task speaks instead.
  if (flow.settingsErrorHandling) {
    flow.settingsErrorHandling = { ...flow.settingsErrorHandling, recognitionFailureEventHandling: { task: { targetTaskRef: taskRef(rootKey, FALLBACK_TASK) } } };
    delete flow.settingsErrorHandling.recognitionFailureEventHandover;
  }
  flow.settingsNaturalLanguageUnderstanding = {
    nluDomainVersion: { intents: [], entities: [], entityTypes: [], language, languageVersions: {} },
  };
  flow.settingsIntentClassifier = { ...classifier, version: classifier.version || CLASSIFIER_VERSION };
  return { [rootKey]: ordered(flow) };
}

const isMapping = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);

// Only entries of an actions list are actions; settingsActionDefaults also has an agenticAskForIntent key.
function walkAskForIntent(value, visit, inActions = false) {
  if (Array.isArray(value)) {
    for (const item of value) {
      if (inActions && isMapping(item) && isMapping(item.agenticAskForIntent)) visit(item.agenticAskForIntent);
      walkAskForIntent(item, visit);
    }
    return;
  }
  if (!isMapping(value)) return;
  for (const [key, child] of Object.entries(value)) walkAskForIntent(child, visit, key === 'actions');
}

/** Keep the flow's existing order for entries it already has; new ones follow by name. */
function orderLikeFlow(selection, flow) {
  const position = new Map();
  classifierCategories(flow).forEach((category, index) => {
    if (linkedSourceId(category)) position.set(linkedSourceId(category), index);
    (Array.isArray(category.intents) ? category.intents : []).forEach((intent, intentIndex) => {
      if (linkedSourceId(intent)) position.set(linkedSourceId(intent), intentIndex);
    });
  });
  const compare = (left, right) => (position.get(left.id) ?? Infinity) - (position.get(right.id) ?? Infinity) || byName(left, right);
  return [...selection]
    .sort((left, right) => compare(left.category, right.category))
    .map((item) => ({ category: item.category, intents: [...item.intents].sort(compare) }));
}

function taxonomyChanges(flow, classifier) {
  const before = new Map();
  for (const category of classifierCategories(flow)) {
    const categoryId = linkedSourceId(category);
    if (categoryId) before.set(categoryId, { kind: 'category', name: category.name });
    for (const intent of Array.isArray(category.intents) ? category.intents : []) {
      const intentId = linkedSourceId(intent);
      if (intentId) before.set(intentId, { kind: 'intent', name: `${category.name} / ${intent.name}` });
    }
  }
  const after = new Map();
  for (const category of classifier.categories) {
    after.set(category.source.id, { kind: 'category', name: category.name });
    for (const intent of category.intents) after.set(intent.source.id, { kind: 'intent', name: `${category.name} / ${intent.name}` });
  }
  const changes = { added: [], removed: [], renamed: [] };
  for (const [id, item] of after) {
    const old = before.get(id);
    if (!old) changes.added.push(`${item.kind}: ${item.name}`);
    else if (old.name !== item.name) changes.renamed.push(`${item.kind}: ${old.name} -> ${item.name}`);
  }
  for (const [id, item] of before) if (!after.has(id)) changes.removed.push(`${item.kind}: ${item.name}`);
  return changes;
}

/**
 * Rewrite an existing flow's classifier and every Agentic Ask for Intent in it
 * for a new selection, keeping local ids and branch actions by org id.
 */
function syncFlow(doc, selection, { randomId = crypto.randomUUID, resetDescriptions = false } = {}) {
  const rootKey = Object.keys(doc)[0];
  const flow = doc[rootKey];
  const descriptions = { keptOverrides: [], updatedFromOrg: [] };
  const classifier = buildClassifier(orderLikeFlow(selection, flow), {
    previousIds: localIdsOf(flow), previousEntries: entriesOf(flow), randomId, resetDescriptions, report: descriptions,
  });
  const changes = taxonomyChanges(flow, classifier);
  const dropped = [];
  let actions = 0;
  const previousFlow = { settingsIntentClassifier: flow.settingsIntentClassifier };
  walkAskForIntent(flow, (action) => {
    actions += 1;
    const old = action.outputs && typeof action.outputs === 'object' ? action.outputs : {};
    const fixed = Object.fromEntries(ASK_FOR_INTENT_OUTPUTS.filter((name) => old[name] !== undefined).map((name) => [name, old[name]]));
    const built = buildAskOutputs(classifier, { previous: branchesBySource(previousFlow, old), previousFixed: fixed });
    action.outputs = built.outputs;
    dropped.push(...built.dropped);
  });
  const previous = isMapping(flow.settingsIntentClassifier) ? flow.settingsIntentClassifier : {};
  flow.settingsIntentClassifier = { ...previous, categories: classifier.categories };
  return { doc: { [rootKey]: ordered(flow) }, classifier, changes, descriptions, askForIntentActions: actions, droppedBranches: [...new Set(dropped)] };
}

/** Org ids of the categories and intents a flow's classifier already links. */
function linkedIds(doc) {
  const rootKey = Object.keys(doc || {})[0];
  const categories = classifierCategories(rootKey ? doc[rootKey] : null);
  return {
    categories: categories.map(linkedSourceId).filter(Boolean),
    intents: categories.flatMap((category) => (Array.isArray(category.intents) ? category.intents : []).map(linkedSourceId)).filter(Boolean),
  };
}

module.exports = {
  CLASSIFIER_VERSION,
  DEFAULT_MESSAGES,
  DEFAULT_REENTRY,
  DEFAULT_TRANSFER_MESSAGES,
  NEEDS_SERVED,
  REENTRY_LAYOUTS,
  ROUTE_VARIABLE,
  SELECTION_HELP,
  asList,
  buildAskOutputs,
  buildClassifier,
  buildRoutes,
  callVirtualAgentBranch,
  entriesOf,
  linkedIds,
  localIdsOf,
  matchOne,
  memoryOverwriteRisks,
  navigatorFlow,
  parseRoute,
  selectTaxonomy,
  syncFlow,
  taxonomyChanges,
  walkAskForIntent,
};
