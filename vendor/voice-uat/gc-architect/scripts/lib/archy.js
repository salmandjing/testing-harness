'use strict';

// Archy YAML authoring support: the flow-type registry, local lint, reference
// extraction, template substitution, and structural diff. Nothing here talks
// to Genesys Cloud; the server-side Archy job is the final validator.

const { YamlError, YamlUnsupportedError, parseYaml } = require('./yaml-lite');
const { lintWorkflow } = require('./workflow');
const { lintEntries } = require('./descriptions');

const MAX_YAML_BYTES = 5 * 1024 * 1024;

// Evidence for archyKey: "export" means a real flow of that type was exported
// from Genesys Cloud and its root key observed; "published" means the key and
// layout appear in a Genesys-published or publicly exported example; "convention"
// means the key follows Archy's naming and has not been observed yet. apiStatus
// records how /api/v2/flows answered a listing by that type. In-queue email and
// message flows start from an inline startUpState with a periodicState, unlike
// in-queue call and common module flows, which use startUpTaskActions.
// languages: 'none' flows take no language keys at all; 'noSkill' flows list
// languages as "none: true" and refuse defaultLanguageSkill.
const VERIFIED_ON = '2026-10-08';
const FLOW_TYPES = Object.freeze([
  { type: 'inboundcall', label: 'Inbound call', archyKey: 'inboundCall', keyEvidence: 'export', startUp: 'startUpRef', containers: ['tasks', 'menus'], dependencyType: 'INBOUNDCALLFLOW', channel: 'voice', apiStatus: 'managed', template: 'inboundcall.yaml' },
  { type: 'inboundemail', label: 'Inbound email', archyKey: 'inboundEmail', keyEvidence: 'published', startUp: 'startUpRef', containers: ['states', 'tasks'], dependencyType: 'INBOUNDEMAILFLOW', channel: 'email', apiStatus: 'managed', template: 'inboundemail.yaml' },
  { type: 'inboundshortmessage', label: 'Inbound message', archyKey: 'inboundShortMessage', keyEvidence: 'export', startUp: 'startUpRef', containers: ['states', 'tasks'], dependencyType: 'INBOUNDSHORTMESSAGEFLOW', channel: 'message', apiStatus: 'managed', template: 'inboundshortmessage.yaml', terminalActions: ['transferToAcd'] },
  { type: 'inboundchat', label: 'Inbound chat (legacy)', archyKey: 'inboundChat', keyEvidence: 'convention', startUp: 'startUpRef', containers: ['states', 'tasks'], dependencyType: 'INBOUNDCHATFLOW', channel: 'chat', apiStatus: 'managed', template: null, terminalActions: ['transferToAcd'], notes: 'Legacy web chat. New work should use web messaging (inbound message flows).' },
  { type: 'inqueuecall', label: 'In-queue call', archyKey: 'inqueueCall', keyEvidence: 'export', startUp: 'startUpTaskActions', containers: ['tasks', 'menus'], dependencyType: 'INQUEUECALLFLOW', channel: 'voice', apiStatus: 'managed', template: 'inqueuecall.yaml' },
  { type: 'inqueueemail', label: 'In-queue email', archyKey: 'inqueueEmail', keyEvidence: 'export', startUp: 'startUpState', containers: ['tasks'], dependencyType: 'INQUEUEEMAILFLOW', channel: 'email', apiStatus: 'managed', template: 'inqueueemail.yaml' },
  { type: 'inqueueshortmessage', label: 'In-queue message', archyKey: 'inqueueShortMessage', keyEvidence: 'published', startUp: 'startUpState', containers: ['tasks'], dependencyType: 'INQUEUESHORTMESSAGEFLOW', channel: 'message', apiStatus: 'managed', template: 'inqueueshortmessage.yaml' },
  { type: 'outboundcall', label: 'Outbound call', archyKey: 'outboundCall', keyEvidence: 'export', startUp: 'startUpRef', containers: ['tasks', 'menus'], dependencyType: 'OUTBOUNDCALLFLOW', channel: 'voice', apiStatus: 'managed', template: 'outboundcall.yaml' },
  { type: 'securecall', label: 'Secure call', archyKey: 'secureCall', keyEvidence: 'export', startUp: 'startUpRef', containers: ['tasks', 'menus'], dependencyType: 'SECURECALLFLOW', channel: 'voice', apiStatus: 'managed', template: 'securecall.yaml' },
  { type: 'voicemail', label: 'Voicemail', archyKey: 'voicemail', keyEvidence: 'export', startUp: 'startUpRef', containers: ['tasks', 'menus'], dependencyType: 'VOICEMAILFLOW', channel: 'voice', apiStatus: 'managed', template: 'voicemail.yaml' },
  { type: 'voicesurvey', label: 'Voice survey', archyKey: 'voiceSurvey', keyEvidence: 'convention', startUp: 'startUpRef', containers: ['tasks', 'menus'], dependencyType: 'VOICESURVEYFLOW', channel: 'voice', apiStatus: 'managed', template: null, notes: 'Architect generates voice survey flows from a survey form, and they cannot be imported from another org (the form ids differ). Create it in Architect, then manage it with flow-export / flow-import.' },
  { type: 'surveyinvite', label: 'Survey invite', archyKey: 'surveyInvite', keyEvidence: 'export', startUp: 'startUpRef', containers: ['states', 'tasks'], dependencyType: 'SURVEYINVITEFLOW', channel: 'survey', apiStatus: 'managed', template: 'surveyinvite.yaml', languages: 'none', terminalActions: ['completeSurveyInvite', 'abortSurveyInvite'], statesMustTerminate: true },
  { type: 'bot', label: 'Bot (voice/chat bot flow)', archyKey: 'botFlow', keyEvidence: 'export', startUp: 'startUpRef', containers: ['bots', 'tasks'], dependencyType: 'BOTFLOW', channel: 'bot', apiStatus: 'managed', template: 'bot.yaml', tasksMustTerminate: true },
  { type: 'digitalbot', label: 'Digital bot', archyKey: 'digitalBot', keyEvidence: 'export', startUp: 'startUpRef', containers: ['bots', 'tasks'], dependencyType: 'DIGITALBOTFLOW', channel: 'bot', apiStatus: 'managed', template: 'digitalbot.yaml', notes: 'Archy refuses Navigator mode and the short-term memory binding in digital bot flows (bot flows only); a digital bot can read a memory record with getConversationAttribute.' },
  { type: 'commonmodule', label: 'Common module', archyKey: 'commonModule', keyEvidence: 'export', startUp: 'startUpTaskActions', containers: ['tasks'], dependencyType: 'COMMONMODULEFLOW', channel: 'any', apiStatus: 'managed', template: 'commonmodule.yaml', languages: 'noSkill', requiresOneOf: ['settingsCommonModule'], notes: 'Needs settingsCommonModule.compatibleFlowTypes (a list of flowType entries); the actions available are the ones every listed flow type shares. Variables must use the Common. scope.' },
  { type: 'workflow', label: 'Workflow', archyKey: 'workflow', keyEvidence: 'export', startUp: 'startUpRef', containers: ['states', 'tasks'], dependencyType: 'WORKFLOW', channel: 'none', apiStatus: 'managed', template: 'workflow.yaml', languages: 'noSkill', statesMustTerminate: true, notes: 'Launched by triggers, by other flows, or with flow-launch (POST /api/v2/flows/executions).' },
  { type: 'workitem', label: 'Workitem', archyKey: 'workitem', keyEvidence: 'convention', startUp: 'startUpRef', containers: ['states', 'tasks'], dependencyType: 'WORKITEMFLOW', channel: 'workitem', apiStatus: 'managed', template: 'workitem.yaml', requiresOneOf: ['worktypeName', 'worktypeId'], terminalActions: ['exitWorkitemFlow'], notes: 'Bound to a worktype; started by worktype flow rules (worktype-rule-oncreate / -onattributechange / -datebased).' },
  { type: 'speech', label: 'Speech (system)', archyKey: null, keyEvidence: 'none', startUp: null, containers: [], dependencyType: null, channel: 'voice', apiStatus: 'managed', template: null, notes: 'Listed by the API; no public Archy authoring format is known. Manage metadata and lifecycle only.' },
  { type: 'emailsend', label: 'Email send', archyKey: null, keyEvidence: 'none', startUp: null, containers: [], dependencyType: 'EMAILSENDFLOW', channel: 'email', apiStatus: 'not-listable', template: null, notes: `GET /api/v2/flows?type=emailsend answered 405 ("Cannot perform requested operation on an email send flow") on ${VERIFIED_ON}.` },
  { type: 'voice', label: 'Voice (agentic voice)', archyKey: null, keyEvidence: 'none', startUp: null, containers: [], dependencyType: 'VOICEFLOW', channel: 'voice', apiStatus: 'not-listable', template: null, notes: `GET /api/v2/flows?type=voice answered 405 ("Cannot perform requested operation on a voice flow") on ${VERIFIED_ON}.` },
  { type: 'businessprocess', label: 'Business process', archyKey: null, keyEvidence: 'none', startUp: null, containers: [], dependencyType: 'BUSINESSPROCESSFLOW', channel: 'none', apiStatus: 'rejected', template: null, notes: `GET /api/v2/flows?type=businessprocess answered 400 ("Invalid flow type specified.") on ${VERIFIED_ON}.` },
]);

const BY_TYPE = new Map(FLOW_TYPES.map((item) => [item.type, item]));
const BY_KEY = new Map(FLOW_TYPES.filter((item) => item.archyKey).map((item) => [item.archyKey, item]));

function flowTypeInfo(type) {
  return BY_TYPE.get(String(type || '').toLowerCase()) || null;
}

function flowTypeForKey(key) {
  return BY_KEY.get(key) || null;
}

// Actions after which nothing in the same action list can run.
const ALWAYS_TERMINAL = new Set([
  'disconnect', 'exitBotFlow', 'jumpToTask', 'jumpToMenu', 'jumpToReusableTask', 'changeState',
  'endTask', 'endState', 'endWorkflow', 'exitFlow', 'endFlow', 'loopExit', 'loopNext', 'previousMenu',
]);

// Archy object references: absolute (/inboundCall/tasks/task[id]), root-relative
// (/./tasks/task[id]), relative to the object holding the property
// (./choices/menuJumpToTask[id]) and parent-relative (../../actions/x[id]).
const REF_TARGET = /\/([A-Za-z]+)\[([^\]]+)\]$/;
const ABSOLUTE_REF = /^\/[A-Za-z]+\/[A-Za-z]+\/[A-Za-z]+\[[^\]]+\]$/;
const INCLUDE_KEYS = new Set(['ref', 'refArray']);
const TOKEN = /\{\{\s*([A-Za-z0-9_.-]{1,64})\s*\}\}/g;
const YAML11_BOOLEAN_KEY = /^\s*(?:- )?(yes|no|on|off|y|n|Yes|No|On|Off|YES|NO|ON|OFF|Y|N)\s*:(?:\s|$)/;
const SECRET_PATTERNS = [
  /\bBearer\s+[A-Za-z0-9._~+/=-]{20,}/,
  /\bBasic\s+[A-Za-z0-9+/=]{20,}/,
  /\bAKIA[0-9A-Z]{16}\b/,
  /-----BEGIN [A-Z ]*PRIVATE KEY-----/,
  /\bsk-[A-Za-z0-9_-]{20,}/,
  /\bxox[baprs]-[A-Za-z0-9-]{10,}/,
  /\bgh[pousr]_[A-Za-z0-9]{30,}/,
  /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/,
];
// Narrower than the API-level secret keys: flows legitimately carry literal
// url/headers values (for example a link in a message), so only credential
// names count here.
const FLOW_SECRET_KEY = /(password|passwd|passphrase|secret|apikey|api_key|accesstoken|access_token|refreshtoken|bearertoken|privatekey|private_key|authorization)/i;
const PLACEHOLDER_VALUE = /^(?:<[^>]+>|TODO\b|TBD\b|CHANGEME\b|REPLACE[_ ]?ME\b|XXX+\b)/i;

function isPlainObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function walk(value, visit, trail = []) {
  if (Array.isArray(value)) {
    value.forEach((item, index) => walk(item, visit, [...trail, index]));
    return;
  }
  if (!isPlainObject(value)) return;
  for (const [key, child] of Object.entries(value)) {
    visit(key, child, trail, value);
    walk(child, visit, [...trail, key]);
  }
}

function pathText(trail) {
  return trail.map((part) => (typeof part === 'number' ? `[${part}]` : `.${part}`)).join('').replace(/^\./, '');
}

function parseFlowRef(value) {
  if (typeof value !== 'string') return null;
  const target = REF_TARGET.exec(value);
  if (!target) return null;
  const head = value.slice(0, value.length - target[0].length);
  let form;
  let root = null;
  let rest;
  if (value.startsWith('/./')) [form, rest] = ['root', head.slice(3)];
  else if (value.startsWith('./')) [form, rest] = ['local', head.slice(2)];
  else if (value.startsWith('../')) [form, rest] = ['relative', ''];
  else if (value.startsWith('/')) {
    const parts = head.slice(1).split('/');
    root = parts.shift() || null;
    [form, rest] = ['absolute', parts.join('/')];
  } else return null;
  const segments = rest.split('/').filter(Boolean);
  return { form, root, container: form === 'relative' ? null : segments[segments.length - 1] || null, type: target[1], id: target[2] };
}

function isIncludeDirective(key, value) {
  return INCLUDE_KEYS.has(key) && typeof value === 'string' && value.includes('#');
}

// Lines of the raw text matching a pattern; numbers only, never the text.
function matchingLines(text, pattern) {
  const output = [];
  text.split(/\r?\n/).forEach((line, index) => {
    if (pattern.test(line)) output.push(index + 1);
  });
  return output;
}

function substitutionTokens(text) {
  return [...new Set([...String(text).matchAll(TOKEN)].map((match) => match[1]))].sort();
}

// ---- references ----------------------------------------------------------------

const LITERAL_KINDS = Object.freeze({
  targetQueue: 'queue',
  queue: 'queue',
  transferQueue: 'queue',
  preferredQueue: 'queue',
  scheduleGroup: 'schedule-group',
  inServiceSchedules: 'schedule-group',
  schedule: 'schedule',
  emergencyGroup: 'emergency-group',
  wrapupCode: 'wrapup-code',
  contactList: 'contact-list',
  skill: 'skill',
  skills: 'skill',
  languageSkill: 'language',
  targetGroup: 'group',
  group: 'group',
  knowledgeBase: 'knowledge-base',
  script: 'script',
  dataTable: 'datatable',
  utilizationLabel: 'utilization-label',
  milestone: 'milestone',
  outcome: 'outcome',
  flowOutcome: 'outcome',
  flowMilestone: 'milestone',
});

const VERSIONED_FLOW_KINDS = Object.freeze({
  digitalBotFlow: 'digitalbot',
  botFlow: 'bot',
  commonModule: 'commonmodule',
  workflow: 'workflow',
  surveyInviteFlow: 'surveyinvite',
  inQueueFlow: 'inqueuecall',
  inqueueFlow: 'inqueuecall',
  secureFlow: 'securecall',
  targetSecureFlow: 'securecall',
  targetFlow: null,
  flow: null,
});

const EXPRESSION_KINDS = Object.freeze({
  FindQueue: { kind: 'queue', by: 'name' },
  FindQueueById: { kind: 'queue', by: 'id' },
  FindUser: { kind: 'user', by: 'email' },
  FindUserById: { kind: 'user', by: 'id' },
  FindGroup: { kind: 'group', by: 'name' },
  FindGroupById: { kind: 'group', by: 'id' },
  FindSkill: { kind: 'skill', by: 'name' },
  FindSkillById: { kind: 'skill', by: 'id' },
  FindLanguageSkill: { kind: 'language', by: 'name' },
  FindLanguageSkillById: { kind: 'language', by: 'id' },
  FindScheduleGroup: { kind: 'schedule-group', by: 'name' },
  FindScheduleGroupById: { kind: 'schedule-group', by: 'id' },
  FindSchedule: { kind: 'schedule', by: 'name' },
  FindScheduleById: { kind: 'schedule', by: 'id' },
  FindEmergencyGroup: { kind: 'emergency-group', by: 'name' },
  FindEmergencyGroupById: { kind: 'emergency-group', by: 'id' },
  FindUserPrompt: { kind: 'prompt', by: 'name' },
  FindUserPromptById: { kind: 'prompt', by: 'id' },
  FindSystemPrompt: { kind: 'system-prompt', by: 'name' },
  FindUtilizationLabel: { kind: 'utilization-label', by: 'name' },
  FindUtilizationLabelById: { kind: 'utilization-label', by: 'id' },
  FindWrapupCode: { kind: 'wrapup-code', by: 'name' },
  FindWrapupCodeById: { kind: 'wrapup-code', by: 'id' },
});

function addReference(map, kind, by, value, context, details = null) {
  if (typeof value !== 'string' || !value.trim()) return;
  const key = `${kind}\u0000${by}\u0000${value}${details?.engine ? `\u0000${details.engine}` : ''}`;
  const entry = map.get(key) || { kind, by, value, count: 0, contexts: new Set(), details };
  entry.count += 1;
  if (context) entry.contexts.add(context);
  map.set(key, entry);
}

// Navigator (beta) links classifier categories and intents to the org's
// customer intent taxonomy through source { name: customerIntents, id }.
const INTENT_SOURCE = 'customerIntents';

function linkedSourceId(item) {
  return isPlainObject(item) && isPlainObject(item.source) && item.source.name === INTENT_SOURCE && typeof item.source.id === 'string'
    ? item.source.id
    : null;
}

function classifierCategories(flow) {
  const classifier = isPlainObject(flow) ? flow.settingsIntentClassifier : null;
  return isPlainObject(classifier) && Array.isArray(classifier.categories) ? classifier.categories.filter(isPlainObject) : [];
}

// Script variables are string, number or boolean; Architect passes Integer and
// Decimal values to number inputs (verified on a published flow, 2026-10-15).
const SCRIPT_VALUE_TYPES = Object.freeze({
  stringVariable: 'string',
  booleanVariable: 'boolean',
  integerVariable: 'number',
  decimalVariable: 'number',
});
const CONVERSION_TYPES = Object.freeze({ ToString: 'string', ToInt: 'number', ToDecimal: 'number', ToBool: 'boolean' });

function bindingValueType(binding, variableTypes) {
  if (!isPlainObject(binding)) return { binding: 'other', valueType: null };
  if (binding.noValue === true) return { binding: 'noValue', valueType: null };
  if (binding.lit !== undefined) {
    const literal = binding.lit;
    const valueType = typeof literal === 'boolean' ? 'boolean' : typeof literal === 'number' ? 'number' : typeof literal === 'string' ? 'string' : null;
    return { binding: 'lit', valueType };
  }
  if (typeof binding.exp === 'string') {
    const expression = binding.exp.trim();
    if (/^Flow\.[A-Za-z_][A-Za-z0-9_]*$/.test(expression)) {
      const declared = variableTypes.get(expression);
      return { binding: 'exp', source: expression, valueType: declared ? SCRIPT_VALUE_TYPES[declared.type] || null : null, declared: Boolean(declared) };
    }
    const conversion = /^(ToString|ToInt|ToDecimal|ToBool)\(/.exec(expression);
    return { binding: 'exp', valueType: conversion ? CONVERSION_TYPES[conversion[1]] : null };
  }
  return { binding: 'other', valueType: null };
}

function screenPopInputs(body, variableTypes) {
  const inputs = isPlainObject(body) && isPlainObject(body.inputs) ? body.inputs : {};
  return Object.entries(inputs).map(([name, binding]) => ({ name, ...bindingValueType(binding, variableTypes) }));
}

function extractReferences(doc) {
  const refs = new Map();
  const unchecked = new Map();
  const root = isPlainObject(doc) ? Object.keys(doc)[0] : null;
  const flow = root ? doc[root] : null;
  if (!isPlainObject(flow)) return { references: [], uncheckedFunctions: [] };
  const variableTypes = declaredVariables(flow);
  walk(flow, (key, child, trail, parent) => {
    // { lit: { name: X } } under a meaningful key.
    // Prompt.X / PromptSystem.X names are picked up by the string scan below.
    if (isPlainObject(child) && isPlainObject(child.lit) && typeof child.lit.name === 'string') {
      const name = child.lit.name;
      if (!/^Prompt(System)?\./.test(name) && LITERAL_KINDS[key]) addReference(refs, LITERAL_KINDS[key], 'name', name, key);
    }
    // Versioned flow references: <flowKey>: { <flow name>: { ver_latestPublished: ... } }
    if (Object.prototype.hasOwnProperty.call(VERSIONED_FLOW_KINDS, key) && isPlainObject(child)) {
      for (const [name, version] of Object.entries(child)) {
        if (isPlainObject(version) && Object.keys(version).some((item) => item.startsWith('ver_'))) {
          addReference(refs, 'flow', VERSIONED_FLOW_KINDS[key] || 'any', name, key);
        }
      }
    }
    // Call Data Action: category: { <integration>: { dataAction: { <action>: {...} } } }
    if (key === 'dataAction' && isPlainObject(child)) {
      const category = trail.length >= 1 ? trail[trail.length - 1] : null;
      for (const action of Object.keys(child)) addReference(refs, 'data-action', 'name', action, typeof category === 'string' ? category : null);
    }
    if (key === 'dataTable' && isPlainObject(child) && !child.lit && !child.exp) {
      for (const name of Object.keys(child)) addReference(refs, 'datatable', 'name', name, 'dataTable');
    }
    // Short-term memory, typed memory variables and Get Conversation Attribute name a conversation schema by title.
    if (key === 'conversationAttribute' && isPlainObject(child) && typeof child.name === 'string') {
      addReference(refs, 'conversation-schema', 'name', child.name, trail[trail.length - 1] === 'settingsBotFlow' ? 'shortTermMemory' : 'variable');
    }
    if (key === 'conversationCustomAttributeSchema' && isPlainObject(child) && typeof child.name === 'string') {
      addReference(refs, 'conversation-schema', 'name', child.name, 'getConversationAttribute');
    }
    // Set Screen Pop: screenPopScript: { <script name>: { inputs: { <script variable>: binding } } }
    if (key === 'screenPopScript' && isPlainObject(child) && child.lit === undefined && child.exp === undefined) {
      for (const [name, body] of Object.entries(child)) {
        addReference(refs, 'script', 'name', name, 'screenPopScript', { screenPopInputs: screenPopInputs(body, variableTypes) });
      }
    }
    // Call Agentic Virtual Agent: agenticVirtualAgent: { <name>: { ver_latestPublished: ... } }
    if (key === 'agenticVirtualAgent' && isPlainObject(child)) {
      for (const [name, version] of Object.entries(child)) {
        if (isPlainObject(version) && Object.keys(version).some((item) => item.startsWith('ver_'))) addReference(refs, 'virtual-agent', 'name', name, 'callAgenticVirtualAgent');
      }
    }
    // Call Guide (Archy 2.44.0, no export seen yet): accept a guide-named key holding
    // { <name>: { ver_* } } like Call Agentic Virtual Agent, or { lit: { name } }.
    if (key === 'callGuide' && isPlainObject(child) && trail[trail.length - 2] === 'actions') {
      for (const [property, value] of Object.entries(child)) {
        if (!/guide/i.test(property) || !isPlainObject(value)) continue;
        if (isPlainObject(value.lit) && typeof value.lit.name === 'string') addReference(refs, 'guide', 'name', value.lit.name, 'callGuide');
        else if (typeof value.lit === 'string') addReference(refs, 'guide', 'name', value.lit, 'callGuide');
        for (const [name, version] of Object.entries(value)) {
          if (isPlainObject(version) && Object.keys(version).some((item) => item.startsWith('ver_'))) addReference(refs, 'guide', 'name', name, 'callGuide');
        }
      }
    }
    if (typeof child === 'string') {
      const context = key === 'name' && trail[trail.length - 1] === 'lit' && typeof trail[trail.length - 2] === 'string' ? trail[trail.length - 2] : key;
      for (const match of child.matchAll(/\bPrompt\.([A-Za-z0-9_]+)/g)) addReference(refs, 'prompt', 'name', match[1], context);
      for (const match of child.matchAll(/\bPromptSystem\.([A-Za-z0-9_]+)/g)) addReference(refs, 'system-prompt', 'name', match[1], context);
      for (const match of child.matchAll(/\b(Find[A-Za-z]+)\(\s*"((?:[^"\\]|\\.)*)"/g)) {
        const spec = EXPRESSION_KINDS[match[1]];
        if (spec) addReference(refs, spec.kind, spec.by, match[2].replace(/\\(.)/g, '$1'), match[1]);
        else unchecked.set(match[1], (unchecked.get(match[1]) || 0) + 1);
      }
    }
  });
  const descriptionsOf = (entry) => ({
    yamlDescription: typeof entry.description === 'string' ? entry.description : null,
    yamlSourceDescription: isPlainObject(entry.source) && typeof entry.source.description === 'string' ? entry.source.description : null,
  });
  for (const category of classifierCategories(flow)) {
    const categoryId = linkedSourceId(category);
    addReference(refs, 'intent-category', 'id', categoryId, 'settingsIntentClassifier', { yamlName: category.name, ...descriptionsOf(category) });
    for (const intent of Array.isArray(category.intents) ? category.intents.filter(isPlainObject) : []) {
      addReference(refs, 'customer-intent', 'id', linkedSourceId(intent), `category:${category.name}`, { yamlName: intent.name, category: categoryId, ...descriptionsOf(intent) });
    }
  }
  // Per language: textToSpeech: { <engine>: { voice } } and speechToText: { engine: { name } }.
  for (const [language, settings] of Object.entries(isPlainObject(flow.supportedLanguages) ? flow.supportedLanguages : {})) {
    if (!isPlainObject(settings)) continue;
    for (const [engine, voiceSettings] of Object.entries(isPlainObject(settings.textToSpeech) ? settings.textToSpeech : {})) {
      addReference(refs, 'tts-engine', 'name', engine, `language:${language}`);
      if (isPlainObject(voiceSettings)) addReference(refs, 'tts-voice', 'name', voiceSettings.voice, `language:${language}`, { engine });
    }
    const stt = isPlainObject(settings.speechToText) ? settings.speechToText.engine : null;
    if (isPlainObject(stt)) addReference(refs, 'stt-engine', 'name', stt.name, `language:${language}`);
  }
  const references = [...refs.values()]
    .map((entry) => ({ kind: entry.kind, by: entry.by, value: entry.value, count: entry.count, contexts: [...entry.contexts].sort(), ...(entry.details || {}) }))
    .sort((left, right) => `${left.kind}${left.value}`.localeCompare(`${right.kind}${right.value}`));
  return {
    references,
    uncheckedFunctions: [...unchecked.entries()].map(([name, count]) => ({ name, count })).sort((left, right) => left.name.localeCompare(right.name)),
  };
}

// ---- lint ------------------------------------------------------------------------

function actionKey(item) {
  return isPlainObject(item) ? Object.keys(item)[0] : null;
}

// ---- Navigator ---------------------------------------------------------------------

// Layouts observed in exports of Navigator bot flows, and import results, on
// this date: bot flows take Navigator, short-term memory and Agentic Ask for
// Intent; digital bot flows refuse Navigator mode and the memory binding but
// accept getConversationAttribute with a typed variable.
const NAVIGATOR_VERIFIED_ON = '2026-10-14';
const ASK_FOR_INTENT_OUTPUTS = Object.freeze(['failure', 'timeout', 'maxNoInputs', 'maxNoMatches']);
const UUID_TEXT = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const VARIABLE_REFERENCE = /^(?:Flow|Task|State)\.[A-Za-z_][A-Za-z0-9_]*$/;

function hasBinding(value) {
  if (!isPlainObject(value)) return false;
  if (typeof value.exp === 'string') return value.exp.trim() !== '';
  return value.lit !== undefined && value.lit !== null && value.lit !== '';
}

function isOutputBranch(value) {
  return isPlainObject(value) && (value.none === true || Array.isArray(value.actions));
}

function declaredVariables(flow) {
  const variables = new Map();
  for (const item of Array.isArray(flow.variables) ? flow.variables : []) {
    const type = actionKey(item);
    const body = type ? item[type] : null;
    if (!isPlainObject(body) || typeof body.name !== 'string') continue;
    const schema = isPlainObject(body.type) && isPlainObject(body.type.conversationAttribute) ? body.type.conversationAttribute : null;
    variables.set(body.name, { type, isInput: body.isInput === true, schema });
  }
  return variables;
}

// A variable counts as set when some action names it as a plain value (an
// updateData statement, an output mapping); expressions only read it.
function isVariableSet(flow, name) {
  let found = false;
  walk(flow, (key, child, trail) => {
    if (found || trail[0] === 'variables') return;
    if (child === name && key !== 'exp') found = true;
  });
  return found;
}

const NAVIGATOR_LAYOUT_VERIFIED_ON = '2026-10-15';
const ANYTHING_ELSE_VERIFIED_ON = '2026-11-11';
const HANDS_OFF = new Set(['agenticAskForIntent', 'agenticAnythingElse', 'jumpToTask', 'callTask', 'callAgenticVirtualAgent', 'exitBotFlow']);
// Navigator rules found in the Archy 2.44.0 binary (2026-10-29), not yet seen at import.
const ARCHY_NAVIGATOR_RULES = 'Archy 2.44.0';
const NAVIGATOR_VERIFIED_LANGUAGES = Object.freeze(['en-us']);
const AFTER_TRANSFER_SAFE = new Set(['disconnect', 'exitBotFlow', 'transferToAcd']);
const LOOPING_ACTIONS = new Set(['agenticAnythingElse', 'loop']);

/**
 * The action that runs after the list item at trail (ending 'actions', index),
 * skipping Communicate and stepping out of the branch it sits in. A branch of
 * a looping action leads back to that action. null when the path just ends.
 */
function actionAfter(flow, trail) {
  let at = trail;
  for (;;) {
    const list = getAt(flow, at.slice(0, -1));
    if (Array.isArray(list)) {
      for (let next = at[at.length - 1] + 1; next < list.length; next += 1) {
        const key = actionKey(list[next]);
        if (key !== 'communicate') return { key, where: pathText([...at.slice(0, -1), next, key]) };
      }
    }
    let parent = -1;
    for (let position = at.length - 3; position >= 1; position -= 1) {
      if (at[position - 1] === 'actions' && typeof at[position] === 'number') {
        parent = position;
        break;
      }
    }
    if (parent < 0) return null;
    at = at.slice(0, parent + 1);
    const enclosing = actionKey(getAt(flow, at));
    if (LOOPING_ACTIONS.has(enclosing)) return { key: enclosing, where: pathText([...at, enclosing]), loops: true };
  }
}

function lintTransfers(flow, transfers, warn) {
  for (const transfer of transfers) {
    const after = actionAfter(flow, transfer.trail);
    if (!after || AFTER_TRANSFER_SAFE.has(after.key)) continue;
    warn('navigator.after-transfer', `${transfer.where}: when the transfer fails the flow carries on with ${after.key} (${after.where})${after.loops ? ', which re-engages the customer' : ''}. End the failure path with Disconnect or Exit Bot Flow, after an apology if you like, so a failed transfer never re-enters Navigator.`);
  }
}

function lintNavigatorLanguages(flow, warn) {
  const declared = [flow.defaultLanguage, ...(isPlainObject(flow.supportedLanguages) ? Object.keys(flow.supportedLanguages) : [])];
  const languages = [...new Set(declared.filter((item) => typeof item === 'string').map((item) => item.toLowerCase()))];
  const unverified = languages.filter((language) => !NAVIGATOR_VERIFIED_LANGUAGES.includes(language));
  if (!unverified.length) return;
  warn('navigator.language', `Navigator has been verified here in ${NAVIGATOR_VERIFIED_LANGUAGES.join(', ')} only, not in ${unverified.join(', ')}. ${ARCHY_NAVIGATOR_RULES} checks each language against a list it gets from the org's region at import ("'<language>' is not supported when Navigator mode is enabled"), and classification quality differs by language, so evaluate each language with its own test set.`);
}

// Descriptions are what Navigator classifies with: a description that differs
// from its source.description was tuned in the flow.
function classifierDescriptions(categories) {
  const entries = [];
  let overrides = 0;
  const tuned = (entry) => typeof entry.description === 'string' && isPlainObject(entry.source)
    && typeof entry.source.description === 'string' && entry.description !== entry.source.description;
  for (const category of categories) {
    if (tuned(category)) overrides += 1;
    entries.push({ kind: 'category', label: category.name, name: category.name, description: category.description, group: null });
    for (const intent of (Array.isArray(category.intents) ? category.intents : []).filter(isPlainObject)) {
      if (tuned(intent)) overrides += 1;
      entries.push({ kind: 'intent', label: `${category.name} / ${intent.name}`, name: intent.name, description: intent.description, group: category.name });
    }
  }
  const warnings = lintEntries(entries, { navigator: true }).map((item) => ({ ...item, rule: item.rule.replace(/^description\./, 'navigator.description-') }));
  return { overrides, warnings };
}

/**
 * Navigator best practices that Archy does not enforce, plus the rules Archy
 * and the publish step enforced on the verification date: one Agentic Ask for
 * Intent per flow, a greeting before it, handled failure and timeout outputs,
 * re-entry through a re-engagement step rather than a direct loop.
 */
function lintNavigatorLayout(flow, asks, anythingElse, error, warn) {
  if (asks.length > 1) {
    error('navigator.ask-for-intent-multiple', `The flow has ${asks.length} Agentic Ask for Intent actions; Archy accepts one per flow (verified ${NAVIGATOR_LAYOUT_VERIFIED_ON}). Put it in a task and re-enter that task from Agentic Anything Else or an "anything else?" question.`, { paths: asks.map((ask) => ask.where).slice(0, 10) });
  }
  const startActions = Array.isArray(flow.bots) && isPlainObject(flow.bots[0]?.bot) && Array.isArray(flow.bots[0].bot.actions) ? flow.bots[0].bot.actions : [];
  const firstHandOff = startActions.findIndex((item) => HANDS_OFF.has(actionKey(item)));
  const greets = startActions.slice(0, firstHandOff < 0 ? startActions.length : firstHandOff).some((item) => actionKey(item) === 'communicate');
  if (!greets) warn('navigator.greeting', 'The starting bot reaches Navigator without a Communicate first. Agentic Ask for Intent only asks a generic question, so greet the caller and say what Navigator can help with (a statement, not a question).');

  for (const ask of asks) {
    const outputs = isPlainObject(ask.body.outputs) ? ask.body.outputs : {};
    const unhandled = ['failure', 'timeout'].filter((name) => isPlainObject(outputs[name]) && outputs[name].none === true);
    if (unhandled.length) warn('navigator.ask-for-intent-unhandled', `${ask.where}.outputs ${unhandled.join(' and ')} ${unhandled.length > 1 ? 'are' : 'is'} "none: true", so an unrecognised or silent turn carries on as if it had been routed. Send ${unhandled.length > 1 ? 'them' : 'it'} to a fallback that offers help or escalates.`);
    if (ask.trail[0] !== 'tasks' || typeof ask.trail[1] !== 'number') continue;
    const task = flow.tasks[ask.trail[1]]?.task;
    if (!isPlainObject(task) || typeof task.refId !== 'string') continue;
    const loops = [];
    walk(task, (key, child, trail) => {
      if (key === 'jumpToTask' && isPlainObject(child) && parseFlowRef(child.targetTaskRef)?.id === task.refId) loops.push(pathText(['tasks', ask.trail[1], 'task', ...trail, key]));
    });
    if (loops.length) warn('navigator.direct-loop', `Task "${task.name}" jumps straight back to its own Agentic Ask for Intent. Re-enter Navigator through Agentic Anything Else, or an "anything else?" question in another task, so the customer is re-engaged and can say no.`, { paths: loops.slice(0, 10) });
  }

  for (const item of anythingElse) {
    const loop = isPlainObject(item.body.outputs) && isPlainObject(item.body.outputs.loop) && Array.isArray(item.body.outputs.loop.actions) ? item.body.outputs.loop.actions : null;
    if (!loop) {
      error('navigator.anything-else-loop', `${item.where} needs outputs.loop.actions (the steps that run for each need).`);
      continue;
    }
    const innerAsks = asks.filter((ask) => ask.where.startsWith(`${item.where}.`));
    if (!innerAsks.length) warn('navigator.anything-else-loop', `${item.where}: put the Agentic Ask for Intent inside the loop so each new request is classified again.`);
    const terminalAt = loop.findIndex((entry) => ALWAYS_TERMINAL.has(actionKey(entry)));
    if (terminalAt >= 0) warn('navigator.anything-else-loop', `${item.where}: the loop body runs first and ${actionKey(loop[terminalAt])} ends it, so the anything-else question is never reached. Hand back with endTask or a callTask instead.`);
    const last = loop[loop.length - 1];
    if (actionKey(last) === 'communicate' && /\?|anything else/i.test(String(last.communicate?.communication?.exp ?? ''))) {
      warn('navigator.anything-else-question', `${item.where}: Agentic Anything Else asks "Is there anything else I can help you with today?" by itself right after the loop body (verified ${ANYTHING_ELSE_VERIFIED_ON}), so a Communicate that asks at the end of the loop makes the caller hear two questions in a row. Remove it.`);
    }
    for (const ask of innerAsks) {
      const outputs = isPlainObject(ask.body.outputs) ? ask.body.outputs : {};
      const off = ['maxNoInputs', 'maxNoMatches'].filter((name) => !isPlainObject(outputs[name]) || outputs[name].enabled === false);
      if (off.length) warn('navigator.anything-else-limits', `${ask.where}: ${off.join(' and ')} ${off.length > 1 ? 'are' : 'is'} disabled. Inside Agentic Anything Else, the recognition failure task's Exit Bot Flow does not end the flow when Ask for Intent raised the event; Ask for Intent asks again (verified ${ANYTHING_ELSE_VERIFIED_ON}). Enable ${off.length > 1 ? 'them' : 'it'} and send ${off.length > 1 ? 'them' : 'it'} to the fallback task.`);
    }
  }
}

function getAt(value, trail) {
  return trail.reduce((node, step) => (node === null || node === undefined ? node : node[step]), value);
}

function lintNavigator(flow, info, rootKey, error, warn) {
  const settings = isPlainObject(flow.settingsBotFlow) ? flow.settingsBotFlow : {};
  const enabled = settings.navigatorVirtualAgentEnabled === true;
  const memory = settings.conversationAttribute;
  const classifierPresent = flow.settingsIntentClassifier !== undefined;
  const categories = classifierCategories(flow);
  const variables = declaredVariables(flow);
  const memoryVariables = [...variables.entries()].filter(([, variable]) => variable.schema);
  const asks = [];
  const reads = [];
  const anythingElse = [];
  const classicAsks = [];
  const transfers = [];
  const agentCalls = [];
  walk(flow, (key, child, trail) => {
    if (typeof trail[trail.length - 1] !== 'number' || trail[trail.length - 2] !== 'actions' || !isPlainObject(child)) return;
    if (key === 'callAgenticVirtualAgent' || key === 'callGuide') agentCalls.push(pathText([...trail, key]));
    if (key === 'agenticAskForIntent') asks.push({ body: child, where: pathText([...trail, key]), trail });
    if (key === 'getConversationAttribute') reads.push({ body: child, where: pathText([...trail, key]) });
    if (key === 'agenticAnythingElse') anythingElse.push({ body: child, where: pathText([...trail, key]), trail });
    if (key === 'askForIntent') classicAsks.push(pathText([...trail, key]));
    if (key === 'transferToAcd') transfers.push({ where: pathText([...trail, key]), trail });
  });
  if (!enabled && memory === undefined && !classifierPresent && !asks.length && !anythingElse.length && !reads.length && !memoryVariables.length) return null;

  if (info?.type === 'digitalbot') {
    if (enabled) error('navigator.digital-unsupported', `Archy refuses Navigator in digital bot flows ("Navigator is only supported in bot flows", verified ${NAVIGATOR_VERIFIED_ON}); build the Navigator front door as a bot flow.`);
    if (memory !== undefined) {
      error('navigator.memory-digital-unsupported', `Archy refuses settingsBotFlow.conversationAttribute in digital bot flows ("only supported on bot flows", verified ${NAVIGATOR_VERIFIED_ON}). A digital bot can still read a memory record with getConversationAttribute into a customJsonVariable typed conversationAttribute.`);
    }
    if (asks.length) error('navigator.digital-unsupported', 'Agentic Ask for Intent is a Navigator action, and Archy refuses Navigator mode in digital bot flows.');
    else if (classifierPresent) warn('navigator.digital-classifier', 'settingsIntentClassifier only serves Agentic Ask for Intent, which digital bot flows cannot use.');
  } else if (info && info.type !== 'bot') {
    warn('navigator.flow-type', `Navigator settings appear in a ${info.type} flow; Navigator, short-term memory and Agentic Ask for Intent belong to bot flows (digital bot flows can only read memory records).`);
  }
  if (enabled && settings.virtualAgentEnabled !== true) {
    warn('navigator.virtual-agent', 'navigatorVirtualAgentEnabled is true but virtualAgentEnabled is not; every Navigator export sets both.');
  }
  if (info?.type !== 'digitalbot') {
    if (enabled && classicAsks.length) {
      error('navigator.classic-ask-for-intent', `${ARCHY_NAVIGATOR_RULES} does not allow Ask for Intent when Navigator mode is on; use Agentic Ask for Intent, which classifies with settingsIntentClassifier.`, { paths: classicAsks.slice(0, 10) });
    }
    if (anythingElse.length > 1) {
      error('navigator.anything-else-multiple', `The flow has ${anythingElse.length} Agentic Anything Else actions; ${ARCHY_NAVIGATOR_RULES} accepts one per flow.`, { paths: anythingElse.map((item) => item.where).slice(0, 10) });
    }
    if (!enabled) {
      for (const item of anythingElse) error('navigator.not-enabled', `${item.where}: ${ARCHY_NAVIGATOR_RULES} refuses Agentic Anything Else unless settingsBotFlow.navigatorVirtualAgentEnabled is true.`);
    }
    if (enabled) lintNavigatorLanguages(flow, warn);
    if (enabled && agentCalls.length && settings.enableSystemContext?.lit !== true) {
      warn('navigator.system-context-off', `The flow calls ${agentCalls.length} agentic virtual agent(s) or Guide(s) but settingsBotFlow.enableSystemContext is not { lit: true } (the default is false, and exports omit it while off), so they get neither the classified intent nor the caller's last turns, and a detail Navigator missed in short-term memory reaches them as nothing. Add enableSystemContext: { lit: true } under settingsBotFlow.`, { paths: agentCalls.slice(0, 10) });
    }
  }

  const checkRecordId = (binding, where) => {
    const expression = typeof binding.exp === 'string' ? binding.exp.trim() : null;
    if (!expression || !VARIABLE_REFERENCE.test(expression)) return;
    if (!variables.get(expression)?.isInput && !isVariableSet(flow, expression)) {
      warn('navigator.record-id-unset', `${where} is ${expression}, which is not a flow input and is never set, so it is NOT_SET at runtime. Use Session.ConversationId, make the variable an input, or set it before it is used.`);
    }
  };

  let memorySummary = null;
  if (memory !== undefined) {
    if (!isPlainObject(memory)) error('navigator.memory', 'settingsBotFlow.conversationAttribute (short-term memory) must be a mapping with name, recordId and divisions.');
    else {
      if (typeof memory.name !== 'string' || !memory.name.trim()) {
        error('navigator.memory-schema', 'Short-term memory needs the conversation schema title in settingsBotFlow.conversationAttribute.name.');
      }
      if (!hasBinding(memory.recordId)) {
        error('navigator.memory-record-id', 'Short-term memory needs settingsBotFlow.conversationAttribute.recordId (for example exp: Session.ConversationId); it keys the memory record.');
      } else checkRecordId(memory.recordId, 'settingsBotFlow.conversationAttribute.recordId');
      if (memory.divisions === undefined) {
        warn('navigator.memory-divisions', 'settingsBotFlow.conversationAttribute has no divisions; Architect always writes them (lit: [] or an expression such as FindDivisions(MakeList("Home"))).');
      }
      memorySummary = {
        schema: typeof memory.name === 'string' ? memory.name : null,
        recordId: isPlainObject(memory.recordId) ? (typeof memory.recordId.exp === 'string' ? memory.recordId.exp : memory.recordId.lit !== undefined ? 'literal' : null) : null,
      };
    }
  }

  let classifierSummary = null;
  if (classifierPresent) {
    const classifier = flow.settingsIntentClassifier;
    if (!isPlainObject(classifier) || !Array.isArray(classifier.categories)) {
      error('navigator.classifier', 'settingsIntentClassifier must be a mapping with a categories list.');
    } else {
      const localIds = new Map();
      const sourceIds = new Map();
      const counts = { categories: 0, intents: 0, linkedCategories: 0, linkedIntents: 0, unlinked: 0, noLocalId: 0, noDescription: 0 };
      const checkEntry = (entry, at, linkedKey) => {
        if (typeof entry.name !== 'string' || !entry.name.trim()) error('navigator.classifier-name', `${at} needs a name.`);
        if (entry.id === undefined) counts.noLocalId += 1;
        else if (typeof entry.id !== 'string' || !UUID_TEXT.test(entry.id)) error('navigator.classifier-id', `${at}.id must be a UUID (a flow-local id, not the org id).`);
        else localIds.set(entry.id, (localIds.get(entry.id) || 0) + 1);
        if (entry.description === undefined || entry.description === '') counts.noDescription += 1;
        const sourceId = linkedSourceId(entry);
        if (sourceId) {
          counts[linkedKey] += 1;
          if (!UUID_TEXT.test(sourceId)) error('navigator.classifier-source', `${at}.source.id must be the org's UUID.`);
          else sourceIds.set(sourceId, (sourceIds.get(sourceId) || 0) + 1);
        } else if (entry.source === undefined) counts.unlinked += 1;
        else error('navigator.classifier-source', `${at}.source must be { name: ${INTENT_SOURCE}, id: <org id> }.`);
      };
      const categoryNames = new Set();
      classifier.categories.forEach((category, index) => {
        const at = `settingsIntentClassifier.categories[${index}]`;
        if (!isPlainObject(category)) {
          error('navigator.classifier', `${at} must be a mapping.`);
          return;
        }
        counts.categories += 1;
        checkEntry(category, at, 'linkedCategories');
        if (typeof category.name === 'string') {
          if (categoryNames.has(category.name)) error('navigator.classifier-duplicate', `Category "${category.name}" appears more than once; Agentic Ask for Intent outputs are keyed by category name.`);
          categoryNames.add(category.name);
        }
        const intents = Array.isArray(category.intents) ? category.intents : [];
        if (!intents.length) warn('navigator.classifier-empty-category', `${at} ("${category.name}") has no intents, so Navigator can never route to it.`);
        const intentNames = new Set();
        intents.forEach((intent, intentIndex) => {
          const intentAt = `${at}.intents[${intentIndex}]`;
          if (!isPlainObject(intent)) {
            error('navigator.classifier', `${intentAt} must be a mapping.`);
            return;
          }
          counts.intents += 1;
          checkEntry(intent, intentAt, 'linkedIntents');
          if (typeof intent.name === 'string') {
            if (intentNames.has(intent.name)) error('navigator.classifier-duplicate', `Intent "${intent.name}" appears more than once in category "${category.name}".`);
            intentNames.add(intent.name);
          }
        });
      });
      const duplicateLocal = [...localIds.entries()].filter(([, count]) => count > 1).map(([id]) => id);
      if (duplicateLocal.length) error('navigator.classifier-id-duplicate', 'Classifier ids must be unique across categories and intents.', { ids: duplicateLocal.slice(0, 20) });
      const duplicateSource = [...sourceIds.entries()].filter(([, count]) => count > 1).map(([id]) => id);
      if (duplicateSource.length) warn('navigator.classifier-source-duplicate', 'The same org category or intent is linked more than once.', { ids: duplicateSource.slice(0, 20) });
      if (counts.noLocalId) warn('navigator.classifier-local-id', `${counts.noLocalId} classifier entr${counts.noLocalId === 1 ? 'y has' : 'ies have'} no flow-local id; Architect writes one for every category and intent (navigator-intents generates them).`);
      if (counts.unlinked) warn('navigator.classifier-unlinked', `${counts.unlinked} classifier entr${counts.unlinked === 1 ? 'y is' : 'ies are'} not linked to an org customer intent (source: { name: ${INTENT_SOURCE}, id }); every observed Navigator export links them.`);
      if (classifier.version === undefined) warn('navigator.classifier-version', 'settingsIntentClassifier has no version; every export carries one (for example version: "1.0").');
      if (counts.noDescription) warn('navigator.classifier-description', `${counts.noDescription} classifier entr${counts.noDescription === 1 ? 'y has' : 'ies have'} no description; Navigator classifies with the names and descriptions.`);
      classifierSummary = {
        categories: counts.categories,
        intents: counts.intents,
        linkedCategories: counts.linkedCategories,
        linkedIntents: counts.linkedIntents,
        unlinked: counts.unlinked,
      };
    }
  }

  const intentsByCategory = new Map(categories.map((category) => [
    category.name,
    new Set((Array.isArray(category.intents) ? category.intents : []).filter(isPlainObject).map((intent) => intent.name)),
  ]));
  for (const ask of asks) {
    if (!categories.length) error('navigator.ask-for-intent-classifier', `${ask.where}: Agentic Ask for Intent needs settingsIntentClassifier categories; link the org's customer intents with navigator-intents.`);
    if (!enabled && info?.type !== 'digitalbot') error('navigator.not-enabled', `${ask.where}: ${ARCHY_NAVIGATOR_RULES} refuses Agentic Ask for Intent unless settingsBotFlow.navigatorVirtualAgentEnabled is true.`);
    const outputs = ask.body.outputs;
    if (!isPlainObject(outputs)) {
      error('navigator.ask-for-intent-outputs', `${ask.where}.outputs must map each classifier category to its intents, plus failure, timeout, maxNoInputs and maxNoMatches.`);
      continue;
    }
    const unknown = [];
    const missing = [];
    const malformed = [];
    for (const [name, branches] of Object.entries(outputs)) {
      if (ASK_FOR_INTENT_OUTPUTS.includes(name)) continue;
      const intents = intentsByCategory.get(name);
      if (!intents) {
        unknown.push(name);
        continue;
      }
      if (!isPlainObject(branches)) {
        malformed.push(name);
        continue;
      }
      for (const [intentName, branch] of Object.entries(branches)) {
        if (!intents.has(intentName)) unknown.push(`${name} / ${intentName}`);
        else if (!isOutputBranch(branch)) malformed.push(`${name} / ${intentName}`);
      }
      for (const intentName of intents) if (!Object.prototype.hasOwnProperty.call(branches, intentName)) missing.push(`${name} / ${intentName}`);
    }
    for (const [name, intents] of intentsByCategory) {
      if (!Object.prototype.hasOwnProperty.call(outputs, name)) for (const intentName of intents) missing.push(`${name} / ${intentName}`);
    }
    if (unknown.length) error('navigator.ask-for-intent-unknown', `${ask.where}.outputs has ${unknown.length} branch(es) the classifier does not define; branches are keyed by the classifier's category and intent names.`, { names: unknown.slice(0, 20) });
    if (malformed.length) error('navigator.ask-for-intent-branch', `${ask.where}.outputs has ${malformed.length} branch(es) that are neither "none: true" nor an actions list.`, { names: malformed.slice(0, 20) });
    if (missing.length) warn('navigator.ask-for-intent-missing', `${ask.where}.outputs has no branch for ${missing.length} classifier intent(s); Architect writes one per intent ("none: true" continues after the action).`, { names: missing.slice(0, 20) });
    for (const name of ['failure', 'timeout']) {
      if (outputs[name] === undefined) warn('navigator.ask-for-intent-output', `${ask.where}.outputs.${name} is missing; Architect always writes it ("none: true" continues after the action).`);
      else if (!isOutputBranch(outputs[name])) error('navigator.ask-for-intent-output', `${ask.where}.outputs.${name} must be "none: true" or an actions list.`);
    }
    for (const name of ['maxNoInputs', 'maxNoMatches']) {
      const value = outputs[name];
      if (value === undefined) warn('navigator.ask-for-intent-output', `${ask.where}.outputs.${name} is missing; Architect always writes it (enabled: false, or enabled: true with actions).`);
      else if (!isPlainObject(value) || typeof value.enabled !== 'boolean') error('navigator.ask-for-intent-output', `${ask.where}.outputs.${name} needs enabled: true or false.`);
      else if (value.enabled && !Array.isArray(value.actions)) warn('navigator.ask-for-intent-output', `${ask.where}.outputs.${name} is enabled without actions.`);
    }
  }

  if (info?.type !== 'digitalbot' && asks.length) lintNavigatorLayout(flow, asks, anythingElse, error, warn);
  if (info?.type !== 'digitalbot' && (enabled || asks.length)) lintTransfers(flow, transfers, warn);

  for (const [name, variable] of memoryVariables) {
    if (typeof variable.schema.name !== 'string' || !variable.schema.name.trim()) {
      error('navigator.memory-variable', `Variable ${name} has type conversationAttribute without the conversation schema title (type.conversationAttribute.name).`);
    }
  }
  for (const read of reads) {
    const { body, where } = read;
    const schemaName = isPlainObject(body.conversationCustomAttributeSchema) ? body.conversationCustomAttributeSchema.name : undefined;
    const hasSchema = typeof schemaName === 'string' && schemaName.trim() !== '';
    if (!hasSchema) error('navigator.memory-read-schema', `${where} needs conversationCustomAttributeSchema.name (the conversation schema title).`);
    if (!hasBinding(body.recordId)) error('navigator.memory-read-record-id', `${where} needs recordId (for example exp: Session.ConversationId).`);
    else checkRecordId(body.recordId, `${where}.recordId`);
    const target = isPlainObject(body.output) ? body.output.var : undefined;
    if (typeof target !== 'string' || !target.trim()) {
      warn('navigator.memory-read-output', `${where} has no output.var, so the record it reads is discarded.`);
    } else {
      const declared = variables.get(target);
      if (!declared) warn('navigator.memory-read-variable', `${where} writes ${target}, which ${rootKey}.variables does not declare; declare it as a customJsonVariable with type conversationAttribute { name: <schema title>, record: true }.`);
      else if (declared.type !== 'customJsonVariable') error('navigator.memory-read-variable', `${where} writes ${target}, a ${declared.type}; memory records need a customJsonVariable with type conversationAttribute.`);
      else if (!declared.schema) warn('navigator.memory-read-variable', `${where} writes ${target}, a customJsonVariable without type conversationAttribute { name: <schema title>, record: true }.`);
      else if (hasSchema && declared.schema.name !== schemaName) error('navigator.memory-read-variable', `${where} reads schema "${schemaName}" into ${target}, which is typed for schema "${declared.schema.name}".`);
    }
    if (hasSchema && isPlainObject(memory) && typeof memory.name === 'string' && memory.name !== schemaName) {
      warn('navigator.memory-read-other-schema', `${where} reads schema "${schemaName}" while short-term memory is bound to "${memory.name}".`);
    }
  }

  return {
    enabled,
    virtualAgentEnabled: settings.virtualAgentEnabled === true,
    memory: memorySummary,
    classifier: classifierSummary,
    descriptions: classifierSummary ? classifierDescriptions(categories) : null,
    askForIntentActions: asks.length,
    memoryReads: reads.length,
    memoryVariables: memoryVariables.map(([name, variable]) => ({ name, schema: typeof variable.schema.name === 'string' ? variable.schema.name : null })),
    verifiedOn: NAVIGATOR_VERIFIED_ON,
  };
}

// ---- screen pop ------------------------------------------------------------------

function screenPopScriptName(body) {
  const target = isPlainObject(body) ? body.screenPopScript : null;
  if (!isPlainObject(target)) return null;
  if (isPlainObject(target.lit) && typeof target.lit.name === 'string') return target.lit.name;
  if (target.exp !== undefined) return null;
  return Object.keys(target)[0] || null;
}

/**
 * A custom agent script reaches the agent only through Set Screen Pop (or as
 * the queue's default script, which gets none of the flow's data). The pop
 * must run before Transfer to ACD on the same path. Paths are followed through
 * nested action lists; jumps between tasks are not followed, so a pop set in
 * another task is reported as a warning to check, not as an error.
 */
function lintScreenPop(flow, options, error, warn) {
  const pops = [];
  const transfers = [];
  const unguarded = [];
  const afterTransfer = [];
  const visit = (value, trail, popSeen) => {
    if (Array.isArray(value)) {
      value.forEach((item, index) => visit(item, [...trail, index], popSeen));
      return;
    }
    if (!isPlainObject(value)) return;
    for (const [key, child] of Object.entries(value)) {
      if ((key === 'actions' || key === 'startUpTaskActions') && Array.isArray(child)) {
        let seen = popSeen;
        let transferred = false;
        child.forEach((item, index) => {
          const name = actionKey(item);
          const where = pathText([...trail, key, index]);
          if (name === 'setScreenPop') {
            pops.push({ path: where, script: screenPopScriptName(item.setScreenPop) });
            if (transferred) afterTransfer.push(where);
            seen = true;
          }
          if (name === 'transferToAcd') {
            transfers.push(where);
            if (!seen) unguarded.push(where);
            transferred = true;
          }
          visit(item, [...trail, key, index], seen);
        });
      } else {
        visit(child, [...trail, key], popSeen);
      }
    }
  };
  visit(flow, [], false);
  const required = Boolean(options.requireScreenPop || options.screenPopScript);
  const report = required ? error : warn;
  const hint = 'gc-scripts screenpop-snippet --script-id <id> writes the setScreenPop block with every script input.';
  if (transfers.length && !pops.length) {
    // Most transfers need no custom script, so a flow without any pop is only flagged when one is required.
    if (required) error('screenpop.missing', `The flow transfers to ACD (${transfers.length}x) but never runs Set Screen Pop, so the agent gets only the queue's default script, if any, and none of the flow's data reaches the script inputs. When a custom agent script is needed, add setScreenPop just before each transferToAcd; ${hint}`, { transfers: transfers.slice(0, 20) });
  } else if (unguarded.length) {
    report('screenpop.not-before-transfer', `${unguarded.length} transferToAcd action(s) have no Set Screen Pop earlier on their path. If the pop runs in another task first, this is fine; otherwise add setScreenPop just before the transfer.`, { transfers: unguarded.slice(0, 20) });
  }
  if (afterTransfer.length) {
    error('screenpop.after-transfer', 'Set Screen Pop runs after Transfer to ACD on the same path; the call has already left the flow, so the agent never gets the script. Move it before the transfer.', { paths: afterTransfer.slice(0, 20) });
  }
  if (options.screenPopScript) {
    const others = pops.filter((pop) => pop.script !== options.screenPopScript);
    if (others.length) error('screenpop.script-mismatch', `Set Screen Pop must pop "${options.screenPopScript}"; ${others.length} action(s) pop another or a computed script.`, { pops: others.slice(0, 20) });
  }
  if (!transfers.length && !pops.length) return null;
  return { setScreenPop: pops.slice(0, 20), transfers: transfers.length, transfersWithoutPop: unguarded.length };
}

function lintFlowYaml(text, options = {}) {
  const result = {
    ok: true,
    parsed: false,
    rootKey: null,
    flowType: null,
    keyEvidence: null,
    name: null,
    division: null,
    errors: [],
    warnings: [],
    stats: null,
    tokens: [],
    navigator: null,
    screenPop: null,
    workflow: null,
  };
  const error = (rule, message, extra = {}) => result.errors.push({ rule, message, ...extra });
  const warn = (rule, message, extra = {}) => result.warnings.push({ rule, message, ...extra });
  const source = String(text ?? '');

  if (Buffer.byteLength(source, 'utf8') > MAX_YAML_BYTES) {
    error('file.size', `Flow YAML exceeds ${MAX_YAML_BYTES} bytes.`);
    result.ok = false;
    return result;
  }

  result.tokens = substitutionTokens(source);
  if (result.tokens.length) {
    error('substitution.unresolved', `Unresolved substitution token(s): ${result.tokens.join(', ')}. Pass --sub <name>=<value> or --sub-file.`);
  }
  const booleanKeys = matchingLines(source, YAML11_BOOLEAN_KEY);
  if (booleanKeys.length) {
    warn('yaml.boolean-key', 'Unquoted yes/no/on/off key(s); Archy reads YAML 1.1 where these are booleans. Quote them (for example "yes":).', { lines: booleanKeys.slice(0, 20) });
  }
  const secretLines = SECRET_PATTERNS.flatMap((pattern) => matchingLines(source, pattern));
  if (secretLines.length) {
    error('secret.literal', 'The YAML contains what looks like a credential (bearer/basic token, cloud key, private key, JWT). Remove it: flows must get credentials from a data action integration, never from literals. Treat the value as exposed and rotate it.', { lines: [...new Set(secretLines)].sort((a, b) => a - b).slice(0, 20) });
  }

  let doc;
  try {
    doc = parseYaml(source);
  } catch (caught) {
    if (caught instanceof YamlUnsupportedError) {
      warn('yaml.unsupported', `${caught.message}. Structural checks were skipped; the server-side Archy job will still validate the flow.`, { line: caught.line });
      result.ok = result.errors.length === 0;
      return result;
    }
    if (caught instanceof YamlError) {
      error('yaml.syntax', caught.message, { line: caught.line });
      result.ok = false;
      return result;
    }
    throw caught;
  }
  result.parsed = true;

  if (!isPlainObject(doc)) {
    error('flow.root', 'The document must be a mapping with a single flow-type key (for example inboundCall:).');
    result.ok = false;
    return result;
  }
  const rootKeys = Object.keys(doc);
  if (rootKeys.length !== 1) {
    error('flow.root', `The document must have exactly one root key; found ${rootKeys.length}.`);
    result.ok = false;
    return result;
  }
  const rootKey = rootKeys[0];
  result.rootKey = rootKey;
  const info = flowTypeForKey(rootKey);
  if (info) {
    result.flowType = info.type;
    result.keyEvidence = info.keyEvidence;
    if (info.keyEvidence === 'convention') {
      warn('flow.root-unverified', `Root key "${rootKey}" follows Archy naming but has not been observed in an export yet; if the import job rejects it, export a flow of this type created in Architect and copy its root key.`);
    }
  } else {
    const near = FLOW_TYPES.find((item) => item.archyKey && item.archyKey.toLowerCase() === rootKey.toLowerCase());
    warn('flow.root-unknown', near
      ? `Root key "${rootKey}" differs in case from the known key "${near.archyKey}".`
      : `Root key "${rootKey}" is not a known Archy flow type; the server decides whether it is valid.`);
  }
  if (options.expectType) {
    const expected = flowTypeInfo(options.expectType);
    if (!expected) error('flow.type', `--type ${options.expectType} is not a known flow type.`);
    else if (expected.archyKey !== rootKey) error('flow.type', `Expected a ${expected.type} flow (root key ${expected.archyKey}), found root key ${rootKey}.`);
  }

  const flow = doc[rootKey];
  if (!isPlainObject(flow)) {
    error('flow.body', `${rootKey} must be a mapping.`);
    result.ok = false;
    return result;
  }
  if (typeof flow.name !== 'string' || !flow.name.trim()) error('flow.name', `${rootKey}.name is required.`);
  else {
    result.name = flow.name;
    if (options.namePrefix && !flow.name.startsWith(options.namePrefix)) {
      error('flow.name-prefix', `Flow name must start with "${options.namePrefix}".`);
    }
    if (options.expectName && flow.name !== options.expectName) error('flow.name-mismatch', 'The flow name in the YAML differs from --expect-name.');
  }
  if (flow.division === undefined || flow.division === null) warn('flow.division', 'No division: the flow is created in the Home division.');
  else result.division = typeof flow.division === 'string' ? flow.division : null;

  if (info?.languages === 'none') {
    for (const key of ['defaultLanguage', 'supportedLanguages']) {
      if (flow[key] !== undefined) error('flow.language', `${info.type} flows do not support languages; remove ${rootKey}.${key}.`);
    }
  } else if (info?.languages === 'noSkill') {
    if (!isPlainObject(flow.supportedLanguages)) warn('flow.language', 'No supportedLanguages mapping.');
    else {
      if (flow.defaultLanguage !== undefined && !Object.prototype.hasOwnProperty.call(flow.supportedLanguages, flow.defaultLanguage)) {
        error('flow.language', 'defaultLanguage is not listed under supportedLanguages.');
      }
      for (const [language, settings] of Object.entries(flow.supportedLanguages)) {
        if (isPlainObject(settings) && settings.defaultLanguageSkill !== undefined) {
          error('flow.language', `${info.type} flows cannot set defaultLanguageSkill (at supportedLanguages.${language}); use "none: true".`);
        }
      }
    }
  } else if (flow.defaultLanguage === undefined) warn('flow.language', 'No defaultLanguage.');
  else if (isPlainObject(flow.supportedLanguages) && !Object.prototype.hasOwnProperty.call(flow.supportedLanguages, flow.defaultLanguage)) {
    error('flow.language', 'defaultLanguage is not listed under supportedLanguages.');
  } else if (!isPlainObject(flow.supportedLanguages)) {
    warn('flow.language', 'No supportedLanguages mapping.');
  }

  // refIds and the references that target them.
  const refIds = new Map();
  const trackingIds = new Map();
  const refUses = [];
  const actionHistogram = {};
  let actionCount = 0;
  const unreachable = [];
  const secretFields = [];
  const placeholders = [];
  const includes = [];
  const terminal = new Set([...ALWAYS_TERMINAL, ...((info && info.terminalActions) || [])]);
  walk(flow, (key, child, trail) => {
    if (isIncludeDirective(key, child)) includes.push(pathText([...trail, key]));
    if (key === 'refId' && typeof child === 'string') {
      if (refIds.has(child)) error('flow.refid-duplicate', `refId used more than once (at ${pathText(refIds.get(child))} and ${pathText(trail)}).`);
      else refIds.set(child, trail);
    }
    if (key === 'trackingId' && (typeof child === 'number' || typeof child === 'string')) {
      const id = String(child);
      trackingIds.set(id, (trackingIds.get(id) || 0) + 1);
    }
    if (typeof child === 'string' && !INCLUDE_KEYS.has(key) && (/Ref$/.test(key) || ABSOLUTE_REF.test(child))) {
      const parsed = parseFlowRef(child);
      if (parsed) refUses.push({ key, value: child, trail, parsed });
      else if (/Ref$/.test(key) && child.trim()) refUses.push({ key, value: child, trail, parsed: null });
    }
    if ((key === 'actions' || key === 'startUpTaskActions') && Array.isArray(child)) {
      child.forEach((item, index) => {
        const name = actionKey(item);
        if (!name) return;
        actionCount += 1;
        actionHistogram[name] = (actionHistogram[name] || 0) + 1;
        if (terminal.has(name) && index < child.length - 1) {
          unreachable.push({ path: pathText([...trail, 'actions', index]), action: name, following: child.length - index - 1 });
        }
      });
    }
    if (FLOW_SECRET_KEY.test(key)) {
      const literal = typeof child === 'string' ? child : isPlainObject(child) && typeof child.lit === 'string' ? child.lit : null;
      if (literal && literal.trim()) secretFields.push(pathText([...trail, key]));
    }
    const literalValue = typeof child === 'string' ? child : isPlainObject(child) && typeof child.lit === 'string' ? child.lit : null;
    if (literalValue && PLACEHOLDER_VALUE.test(literalValue.trim()) && key !== 'exp') placeholders.push(pathText([...trail, key]));
  });

  if (info?.startUp === 'startUpRef' || (!info && flow.startUpRef !== undefined)) {
    if (typeof flow.startUpRef !== 'string') error('flow.startup', `${rootKey}.startUpRef is required for ${info ? info.type : 'this'} flows.`);
  }
  if (info?.startUp === 'startUpTaskActions' && !Array.isArray(flow.startUpTaskActions)) {
    warn('flow.startup', `${info.type} flows normally start with startUpTaskActions.`);
  }
  if (info?.startUp === 'startUpState') {
    if (!isPlainObject(flow.startUpState) || !Array.isArray(flow.startUpState.actions)) {
      error('flow.startup', `${info.type} flows start from ${rootKey}.startUpState, a state with an actions list.`);
    }
    if (flow.periodicState !== undefined && !isPlainObject(flow.periodicState)) error('flow.startup', `${rootKey}.periodicState must be a state mapping.`);
    else if (flow.periodicState === undefined) warn('flow.startup', `No periodicState: ${info.type} flows normally define the recurring state that runs while the interaction waits.`);
  }
  if (info?.statesMustTerminate && Array.isArray(flow.states)) {
    for (const [index, item] of flow.states.entries()) {
      const state = isPlainObject(item) ? item.state : null;
      if (!isPlainObject(state)) continue;
      let terminated = false;
      walk(state, (key) => { if (terminal.has(key)) terminated = true; });
      if (!terminated) {
        const ending = [...new Set(['changeState', ...(info.terminalActions || []), ...(info.type === 'workflow' ? ['endWorkflow'] : [])])].join(', ');
        error('flow.state-unterminated', `State ${pathText(['states', index])} has no terminating action (${ending}); Architect refuses to publish it.`);
      }
    }
  }
  // Archy import errors observed for bot flows on 2026-10-15.
  if (info?.tasksMustTerminate && Array.isArray(flow.tasks)) {
    for (const [index, item] of flow.tasks.entries()) {
      const task = isPlainObject(item) ? item.task : null;
      if (!isPlainObject(task)) continue;
      const where = pathText(['tasks', index]);
      let terminated = false;
      const endTasks = [];
      walk(task, (key, child) => {
        if (terminal.has(key)) terminated = true;
        if (key === 'endTask' && isPlainObject(child)) endTasks.push(child);
      });
      if (!terminated) error('flow.task-unterminated', `Task ${where} ("${task.name}") has no terminating action (jumpToTask, endTask, exitBotFlow or disconnect); Archy refuses to import it.`);
      const declared = new Set((Array.isArray(task.outputPaths) ? task.outputPaths : [])
        .map((entry) => (isPlainObject(entry) && isPlainObject(entry.outputPath) ? entry.outputPath.name : null)).filter(Boolean));
      for (const end of endTasks) {
        const pathName = isPlainObject(end.outputPath) ? end.outputPath.name : undefined;
        if (typeof pathName !== 'string' || !pathName.trim()) error('flow.endtask-output-path', `endTask "${end.name}" in task ${where} needs outputPath: { name: <path> } ("There is no path reference set").`);
        else if (!declared.has(pathName)) error('flow.endtask-output-path', `endTask "${end.name}" in task ${where} ends on output path "${pathName}", which the task does not declare in outputPaths: [{ outputPath: { name: ${pathName} } }].`);
      }
    }
  }
  if (info?.type === 'bot' && isPlainObject(flow.settingsErrorHandling)) {
    const handling = flow.settingsErrorHandling;
    if (isPlainObject(handling.errorHandling) && handling.errorHandling.task !== undefined) {
      error('bot.error-handling-task', 'settingsErrorHandling.errorHandling cannot be a task in bot flows; keep exit and handle recoverable problems in the flow.');
    }
    const recognitionExits = !isPlainObject(handling.recognitionFailureEventHandling) || handling.recognitionFailureEventHandling.exit !== undefined;
    if (!recognitionExits && handling.recognitionFailureEventHandover !== undefined) {
      error('bot.recognition-handover', 'recognitionFailureEventHandover is only writable while recognitionFailureEventHandling is exit; with task handling, remove it and let the task speak.');
    }
  }
  if (info?.requiresOneOf && !info.requiresOneOf.some((key) => flow[key] !== undefined && flow[key] !== '')) {
    error('flow.required', `${info.type} flows need ${info.requiresOneOf.join(' or ')} at ${rootKey} level.`);
  }
  if (includes.length) {
    error('flow.include', 'ref/refArray file includes are resolved by the Archy preprocessor, not by the import API. Run flow-resolve (or pass the main file to flow-lint/flow-import, which bundle it) to inline them first.', { paths: includes.slice(0, 20) });
  }
  const containers = info?.containers || [];
  for (const use of refUses) {
    const where = `${pathText(use.trail)}.${use.key}`.replace(/^\./, '');
    if (!use.parsed) {
      warn('flow.ref-syntax', `${where} is not an Archy object reference (/<flow>/<container>/<type>[refId], ./<container>/<type>[refId] or ../<path>/<type>[refId]).`);
      continue;
    }
    const { form, root, container, id } = use.parsed;
    if (form === 'absolute' && root !== rootKey) error('flow.ref-root', `${where} points into /${root}, not /${rootKey}.`);
    if (!refIds.has(id)) error('flow.ref-missing', `${where} targets a refId that does not exist in this flow.`);
    const flowLevel = form !== 'local' || use.trail.length === 0;
    if (flowLevel && container && containers.length && !containers.includes(container)) {
      warn('flow.ref-container', `${where} targets /${container}, which ${info.type} flows do not normally use.`);
    }
  }
  const duplicateTracking = [...trackingIds.entries()].filter(([, count]) => count > 1).map(([id]) => id);
  if (duplicateTracking.length) warn('flow.trackingid-duplicate', `trackingId values used more than once: ${duplicateTracking.slice(0, 20).join(', ')}. Archy may renumber or reject them.`);
  if (unreachable.length) warn('flow.unreachable', `${unreachable.length} action list(s) continue after a terminal action; the following actions never run.`, { at: unreachable.slice(0, 20) });
  if (secretFields.length) error('secret.field', 'Secret-named fields hold literal values; credentials belong in a data action integration, not in a flow.', { paths: secretFields.slice(0, 20) });
  if (placeholders.length) warn('flow.placeholder', 'Placeholder-looking literal values remain.', { paths: placeholders.slice(0, 20) });
  result.navigator = lintNavigator(flow, info, rootKey, error, warn);
  result.screenPop = lintScreenPop(flow, options, error, warn);
  if (info?.type === 'workflow') result.workflow = lintWorkflow(flow, options.inputContract || null, error, warn);
  else if (options.inputContract) error('workflow.contract-type', `An input contract applies to workflows; this is ${info ? `a ${info.type}` : 'not a known'} flow.`);

  const collections = {};
  for (const name of ['states', 'tasks', 'menus', 'bots', 'variables', 'startUpTaskActions']) {
    if (Array.isArray(flow[name])) collections[name] = flow[name].length;
  }
  result.stats = { collections, actions: actionCount, actionTypes: actionHistogram, refIds: refIds.size };
  const extracted = extractReferences(doc);
  result.references = extracted.references;
  result.uncheckedFunctions = extracted.uncheckedFunctions;
  result.ok = result.errors.length === 0;
  return result;
}

// ---- substitution ------------------------------------------------------------------

const SAFE_PLAIN = /^[^"'\\#:\n\r{}[\],&*!|>%@`]*$/;

function insideDoubleQuotes(line, column) {
  let inside = false;
  for (let index = 0; index < column; index += 1) {
    if (line[index] === '\\' && inside) {
      index += 1;
      continue;
    }
    if (line[index] === '"') inside = !inside;
  }
  return inside;
}

function escapeDoubleQuoted(value) {
  return value.replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/\n/g, '\\n').replace(/\r/g, '\\r').replace(/\t/g, '\\t');
}

/**
 * Replace {{name}} tokens. A token inside a double-quoted scalar gets an
 * escaped value; a token in plain context only accepts values that cannot
 * change the YAML structure.
 */
function applySubstitutions(text, substitutions = {}) {
  for (const name of Object.keys(substitutions)) {
    if (!/^[A-Za-z0-9_.-]{1,64}$/.test(name)) throw new Error(`Invalid substitution name: ${name.slice(0, 64)}`);
  }
  const applied = new Set();
  const lines = String(text).split('\n').map((line) => {
    let output = '';
    let last = 0;
    for (const match of line.matchAll(TOKEN)) {
      const name = match[1];
      output += line.slice(last, match.index);
      last = match.index + match[0].length;
      if (!Object.prototype.hasOwnProperty.call(substitutions, name)) {
        output += match[0];
        continue;
      }
      const value = String(substitutions[name]);
      if (insideDoubleQuotes(line, match.index)) output += escapeDoubleQuoted(value);
      else {
        if (!SAFE_PLAIN.test(value) || value !== value.trim()) {
          throw new Error(`Substitution ${name} is used outside double quotes, and its value contains characters that would change the YAML structure. Quote the token in the YAML ("{{${name}}}").`);
        }
        output += value;
      }
      applied.add(name);
    }
    return output + line.slice(last);
  });
  const unused = Object.keys(substitutions).filter((name) => !applied.has(name));
  return { text: lines.join('\n'), applied: [...applied].sort(), unused: unused.sort() };
}

// ---- rename (clone) ----------------------------------------------------------------

/**
 * Set top-level flow properties (name, description, division) in Archy YAML
 * text without re-serializing the document, so everything else stays
 * byte-for-byte as exported. The result is re-parsed and verified.
 */
function setFlowProperties(text, values) {
  const lines = String(text).split('\n');
  const rootIndex = lines.findIndex((line) => /^[A-Za-z][A-Za-z0-9]*:\s*$/.test(line.replace(/\r$/, '')));
  if (rootIndex === -1) throw new Error('Could not find the flow root key (for example inboundCall:) in the YAML.');
  let childIndent = null;
  let end = lines.length;
  for (let index = rootIndex + 1; index < lines.length; index += 1) {
    const line = lines[index].replace(/\r$/, '');
    if (!line.trim() || line.trimStart().startsWith('#')) continue;
    const indent = line.length - line.trimStart().length;
    if (indent === 0) {
      end = index;
      break;
    }
    if (childIndent === null) childIndent = indent;
  }
  if (!childIndent) throw new Error('The flow root key has no properties.');
  const pad = ' '.repeat(childIndent);
  const eol = lines[rootIndex].endsWith('\r') ? '\r' : '';
  for (const [key, value] of Object.entries(values)) {
    if (value === undefined || value === null) continue;
    const rendered = `${pad}${key}: "${escapeDoubleQuoted(String(value))}"${eol}`;
    const pattern = new RegExp(`^${pad}${key}:(\\s|$)`);
    const at = lines.findIndex((line, index) => index > rootIndex && index < end && pattern.test(line));
    if (at !== -1) {
      const next = lines[at + 1];
      const nextIndent = next === undefined ? 0 : next.length - next.trimStart().length;
      if (/:\s*[|>]/.test(lines[at]) || (next !== undefined && next.trim() && nextIndent > childIndent)) {
        throw new Error(`${key} is a multi-line value; edit it by hand.`);
      }
      lines[at] = rendered;
    } else {
      lines.splice(rootIndex + 1, 0, rendered);
      end += 1;
    }
  }
  const output = lines.join('\n');
  const doc = parseYaml(output);
  const flow = doc[Object.keys(doc)[0]];
  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined && value !== null && flow?.[key] !== String(value)) throw new Error(`Setting ${key} did not produce the expected value.`);
  }
  return output;
}

// ---- diff --------------------------------------------------------------------------

function diffDocuments(before, after, options = {}) {
  const ignore = new Set(options.ignoreKeys || ['trackingId']);
  const changes = [];
  const limit = options.limit || 200;
  let total = 0;
  const visit = (left, right, trail) => {
    if (isPlainObject(left) && isPlainObject(right)) {
      for (const key of new Set([...Object.keys(left), ...Object.keys(right)])) {
        if (ignore.has(key)) continue;
        if (!(key in right)) record('removed', [...trail, key]);
        else if (!(key in left)) record('added', [...trail, key]);
        else visit(left[key], right[key], [...trail, key]);
      }
      return;
    }
    if (Array.isArray(left) && Array.isArray(right)) {
      const length = Math.max(left.length, right.length);
      for (let index = 0; index < length; index += 1) {
        if (index >= right.length) record('removed', [...trail, index]);
        else if (index >= left.length) record('added', [...trail, index]);
        else visit(left[index], right[index], [...trail, index]);
      }
      return;
    }
    if (JSON.stringify(left) !== JSON.stringify(right)) record('changed', trail);
  };
  const record = (change, trail) => {
    total += 1;
    if (changes.length < limit) changes.push({ change, path: pathText(trail) || '(root)' });
  };
  visit(before, after, []);
  return { total, truncated: total > changes.length, changes };
}

module.exports = {
  ALWAYS_TERMINAL,
  ASK_FOR_INTENT_OUTPUTS,
  FLOW_TYPES,
  INTENT_SOURCE,
  MAX_YAML_BYTES,
  NAVIGATOR_VERIFIED_ON,
  VERIFIED_ON,
  applySubstitutions,
  classifierCategories,
  diffDocuments,
  extractReferences,
  flowTypeForKey,
  flowTypeInfo,
  linkedSourceId,
  lintFlowYaml,
  parseYaml,
  setFlowProperties,
  substitutionTokens,
};
