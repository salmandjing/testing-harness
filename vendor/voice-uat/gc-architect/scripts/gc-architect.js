#!/usr/bin/env node
'use strict';

const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const { listHarnessEntries } = require('./lib/mcp-credentials');
const { ApiError, sanitizedText, sanitizedValue } = require('./lib/genesys-client');
const { buildOperationIndex, loadSubset, queryParameterNames, validateAndBuild } = require('./lib/openapi-operations');
const {
  LANGUAGE_CODE,
  LOOKUPS,
  RESOURCES,
  findResource,
  lookupOperationIds,
  requireOperation,
  resourceOperationIds,
} = require('./lib/resources');
const { assertNoInlineSecrets, injectSecrets, scrubText } = require('./lib/secrets');
const {
  FLOW_TYPES,
  MAX_YAML_BYTES,
  NAVIGATOR_VERIFIED_ON,
  applySubstitutions,
  diffDocuments,
  flowTypeForKey,
  flowTypeInfo,
  lintFlowYaml,
  parseYaml,
  setFlowProperties,
  substitutionTokens,
} = require('./lib/archy');
const { bundleFlowFile } = require('./lib/archy-bundle');
const { lintEntries } = require('./lib/descriptions');
const navigator = require('./lib/navigator');
const navigatorEval = require('./lib/navigator-eval');
const { voiceChecklist } = require('./lib/navigator-voice');
const speech = require('./lib/speech-defaults');
const workflowIo = require('./lib/workflow');
const { stringifyYaml } = require('./lib/yaml-lite');
const { exportFlow, importFlow, jobMessages, planImport, readJob, validateFlow } = require('./lib/flow-jobs');
const engine = require('./lib/engine');

const {
  commandCreate,
  commandDelete,
  commandGet,
  commandList,
  commandUpdate,
  createContext,
  describeOperation,
  describeResource,
  executeRequest,
  fetchAllPages,
  flagsFrom,
  getActiveContext,
  getPath,
  isPlainObject,
  listEntities,
  parseArgs,
  parseEnum,
  parseInteger,
  parseList,
  parsePairs,
  planOnly,
  pollUntil,
  readBinaryFile,
  readJson,
  readObjectBody,
  readOperation,
  readTextFile,
  requireId,
  requireOption,
  resolveIdentity,
  safeFileName,
  secretsOf,
  sendPlanned,
  sha256,
  summarize,
  tryRead,
  writeOutputFile,
} = engine;

const TEMPLATES_DIR = path.resolve(__dirname, '..', 'templates', 'flows');
const MAX_CSV_BYTES = 50 * 1024 * 1024;
const MAX_NOOP_TURNS = 120;
const NOOP_FAST_TURNS = 3;
const NOOP_POLL_MS = 1000;
const NOOP_SETTLE_MS = 120000;
const MAX_AUDIO_BYTES = 50 * 1024 * 1024;
const MAX_GRAMMAR_BYTES = 10 * 1024 * 1024;
const FLOW_ACTIONS = Object.freeze({
  checkout: 'postFlowsActionsCheckout',
  checkin: 'postFlowsActionsCheckin',
  unlock: 'postFlowsActionsUnlock',
  revert: 'postFlowsActionsRevert',
  publish: 'postFlowsActionsPublish',
  deactivate: 'postFlowsActionsDeactivate',
});
const FLOW_SUMMARY = findResource('flow').summaryFields;
const HISTORY_FIELDS = ['action', 'timestamp', 'resource', 'version', 'secure', 'user.id', 'user.name', 'client.id', 'client.name'];
const DEPENDENCY_FIELDS = ['id', 'name', 'type', 'version', 'deleted', 'updated', 'stateUnknown'];

// Reference checks used by flow-refs: how to find each kind of object a flow
// can name. Kinds without an entry are reported as unchecked.
const REF_CHECKS = Object.freeze({
  queue: { list: 'getRoutingQueues', get: 'getRoutingQueue', idParam: 'queueId' },
  user: { get: 'getUser', idParam: 'userId', search: 'postUsersSearch' },
  group: { list: 'getGroups', get: 'getGroup', idParam: 'groupId' },
  skill: { list: 'getRoutingSkills', get: 'getRoutingSkill', idParam: 'skillId' },
  language: { list: 'getRoutingLanguages' },
  'wrapup-code': { list: 'getRoutingWrapupcodes', get: 'getRoutingWrapupcode', idParam: 'codeId' },
  'schedule-group': { list: 'getArchitectSchedulegroups', get: 'getArchitectSchedulegroup', idParam: 'scheduleGroupId' },
  schedule: { list: 'getArchitectSchedules', get: 'getArchitectSchedule', idParam: 'scheduleId' },
  'emergency-group': { list: 'getArchitectEmergencygroups', get: 'getArchitectEmergencygroup', idParam: 'emergencyGroupId' },
  prompt: { list: 'getArchitectPrompts', get: 'getArchitectPrompt', idParam: 'promptId' },
  'system-prompt': { list: 'getArchitectSystemprompts', get: 'getArchitectSystemprompt', idParam: 'promptId' },
  datatable: { list: 'getFlowsDatatables', get: 'getFlowsDatatable', idParam: 'datatableId' },
  'data-action': { list: 'getIntegrationsActions' },
  flow: { list: 'getFlows' },
  'contact-list': { list: 'getOutboundContactlists', get: 'getOutboundContactlist', idParam: 'contactListId' },
  'knowledge-base': { list: 'getKnowledgeKnowledgebases', get: 'getKnowledgeKnowledgebase', idParam: 'knowledgeBaseId' },
  script: { list: 'getScripts', get: 'getScript', idParam: 'scriptId', published: 'getScriptsPublishedScriptId', variables: 'getScriptsPublishedScriptIdVariables' },
  'utilization-label': { list: 'getRoutingUtilizationLabels' },
  milestone: { list: 'getFlowsMilestones', get: 'getFlowsMilestone', idParam: 'milestoneId' },
  outcome: { list: 'getFlowsOutcomes', get: 'getFlowsOutcome', idParam: 'flowOutcomeId' },
  'conversation-schema': { list: 'getConversationsCustomattributesSchemas' },
  'intent-category': { list: 'getIntentsCategories' },
  'customer-intent': { list: 'getIntentsCustomerintents' },
  'virtual-agent': { list: 'getAgenticVirtualagents' },
  guide: { list: 'getGuides', get: 'getGuide', idParam: 'guideId' },
  'tts-engine': { list: 'getIntegrationsSpeechTtsEngines' },
  'tts-voice': { list: 'getIntegrationsSpeechTtsEngineVoices' },
  'stt-engine': { list: 'getIntegrationsSpeechSttEngines' },
});
const SPEECH_OPERATIONS = ['getIntegrationsSpeechTtsEngines', 'getIntegrationsSpeechTtsEngineVoices', 'getIntegrationsSpeechSttEngines'];

const ANALYTICS_KINDS = Object.freeze({
  'flow-aggregates': { query: 'postAnalyticsFlowsAggregatesQuery', job: 'postAnalyticsFlowsAggregatesJobs', metrics: ['nFlow', 'nFlowOutcome', 'nFlowOutcomeFailed', 'tFlow'] },
  'execution-aggregates': { query: 'postAnalyticsFlowexecutionsAggregatesQuery', job: 'postAnalyticsFlowexecutionsAggregatesJobs', metrics: ['nFlowExecutions'] },
  observations: { query: 'postAnalyticsFlowsObservationsQuery', metrics: ['oFlow'] },
  activity: { query: 'postAnalyticsFlowsActivityQuery' },
  paths: { query: 'postJourneyFlowsPathsQuery' },
});
const ANALYTICS_JOBS = Object.freeze({
  flows: { get: 'getAnalyticsFlowsAggregatesJob', results: 'getAnalyticsFlowsAggregatesJobResults', cancel: 'deleteAnalyticsFlowsAggregatesJob' },
  flowexecutions: { get: 'getAnalyticsFlowexecutionsAggregatesJob', results: 'getAnalyticsFlowexecutionsAggregatesJobResults', cancel: 'deleteAnalyticsFlowexecutionsAggregatesJob' },
});

const unique = (items) => [...new Set(items)];
const DEPENDENCY_READ_COMMANDS = Object.freeze({
  'dependency-search': 'getArchitectDependencytracking',
  'dependency-object': 'getArchitectDependencytrackingObject',
  'dependency-consumed': 'getArchitectDependencytrackingConsumedresources',
  'dependency-consumers': 'getArchitectDependencytrackingConsumingresources',
  'dependency-deleted': 'getArchitectDependencytrackingDeletedresourceconsumers',
  'dependency-updated': 'getArchitectDependencytrackingUpdatedresourceconsumers',
});

// Read-only trigger listings: which event and scheduled triggers launch a workflow.
const TRIGGER_READS = ['getProcessautomationTriggers', 'getProcessautomationScheduledtriggers'];

// navigator-preflight: one small read per object kind a Navigator build touches.
const NAVIGATOR_PREFLIGHT_PROBES = Object.freeze([
  { name: 'intent categories', operationId: 'getIntentsCategories', countsTaxonomy: 'categories' },
  { name: 'customer intents', operationId: 'getIntentsCustomerintents', countsTaxonomy: 'intents' },
  { name: 'conversation schemas', operationId: 'getConversationsCustomattributesSchemas' },
  { name: 'agentic virtual agents', operationId: 'getAgenticVirtualagents' },
  { name: 'bot flows', operationId: 'getFlows', query: { type: ['bot'] } },
  { name: 'queues', operationId: 'getRoutingQueues' },
  { name: 'agent scripts', operationId: 'getScripts' },
  { name: 'guides', operationId: 'getGuides' },
  { name: 'STT engines', operationId: 'getIntegrationsSpeechSttEngines' },
]);

// Commands that are not generic resource verbs, with the operations each one
// can reach. The endpoint inventory and the coverage test are built from it.
const COMMAND_OPERATIONS = Object.freeze({
  whoami: ['getOrganizationsMe'],
  inventory: ['getFlows', 'getFlowsDatatables', 'getArchitectPrompts', 'getArchitectSchedules', 'getArchitectSchedulegroups', 'getArchitectIvrs',
    'getArchitectEmergencygroups', 'getArchitectGrammars', 'getFlowsMilestones', 'getFlowsOutcomes', 'getArchitectDependencytrackingBuild'],
  'flow-types': ['getFlows'],
  lookup: unique(Object.values(LOOKUPS).flatMap(lookupOperationIds)),
  'flow-lookup': ['getFlowsLookup'],
  'flow-status': ['getFlow', 'getFlows', 'getFlowVersions'],
  'flow-configuration': ['getFlow', 'getFlows', 'getFlowLatestconfiguration', 'getFlowVersionConfiguration'],
  'flow-health': ['getFlowVersionHealth', 'getFlowVersionIntentHealth', 'getFlowVersionIntentUtteranceHealth'],
  'flow-action': ['getFlow', 'getFlows', ...Object.values(FLOW_ACTIONS), ...TRIGGER_READS],
  'flow-history': ['getFlow', 'getFlows', 'postFlowHistory', 'getFlowHistoryHistoryId'],
  'flow-export': ['getFlow', 'getFlows', 'postFlowsExportJobs', 'getFlowsExportJob'],
  'flow-backup': ['getFlows', 'postFlowsExportJobs', 'getFlowsExportJob'],
  'flow-clone': ['getFlow', 'getFlows', 'postFlowsExportJobs', 'getFlowsExportJob'],
  'flow-diff': ['getFlow', 'getFlows', 'postFlowsExportJobs', 'getFlowsExportJob'],
  'flow-import': ['getFlows', 'getFlow', 'postFlowsExportJobs', 'getFlowsExportJob', 'postFlowsJobs', 'getFlowsJob', ...TRIGGER_READS],
  'flow-job': ['getFlowsJob', 'getFlowsExportJob', 'getFlowsValidateJob'],
  'flow-validate': ['getFlow', 'getFlows', 'postFlowsValidateJobs', 'getFlowsValidateJob'],
  'architect-capabilities': ['getArchitectCapabilities'],
  'flow-refs': unique(['postUsersSearch', ...Object.values(REF_CHECKS).flatMap((check) => [check.list, check.get, check.published, check.variables].filter(Boolean))]),
  'navigator-intents': ['getIntentsCategories', 'getIntentsCustomerintents'],
  'navigator-scaffold': ['getIntentsCategories', 'getIntentsCustomerintents', 'getConversationsCustomattributesSchemas', 'getAgenticVirtualagents', 'getIntegrationsSpeechSttEngines',
    'getRoutingQueues', 'getScripts', 'getScriptsPublishedScriptId', 'getScriptsPublishedScriptIdVariables'],
  'flow-scaffold': [...SPEECH_OPERATIONS, 'getScripts', 'getScriptsPublishedScriptId', 'getScriptsPublishedScriptIdVariables'],
  'flow-dependencies': ['getFlow', 'getFlows', 'getArchitectDependencytrackingConsumedresources', 'getArchitectDependencytrackingConsumingresources', ...TRIGGER_READS],
  ...Object.fromEntries(Object.entries(DEPENDENCY_READ_COMMANDS).map(([command, operationId]) => [command, [operationId]])),
  'dependency-types': ['getArchitectDependencytrackingTypes', 'getArchitectDependencytrackingType'],
  'dependency-build': ['getArchitectDependencytrackingBuild', 'postArchitectDependencytrackingBuild'],
  'flow-launch': ['getFlow', 'getFlows', 'getFlowVersion', 'postFlowsExecutions', 'getFlowsExecution'],
  'flow-io': ['getFlow', 'getFlows', 'getFlowVersion', ...TRIGGER_READS],
  'flow-execution': ['getFlowsExecution'],
  'flow-instances': ['postFlowsInstancesQuery', 'getFlowsInstancesQuerycapabilities'],
  'flow-instance': ['getFlowsInstance'],
  'flow-instances-job': ['postFlowsInstancesJobs', 'getFlowsInstancesJob'],
  loglevels: ['getFlowsInstancesSettingsLoglevels', 'getFlowsInstancesSettingsLoglevelsCharacteristics'],
  'datatable-import': ['getFlowsDatatable', 'postFlowsDatatableImportCsvJobs', 'getFlowsDatatableImportJob'],
  'datatable-export': ['getFlowsDatatable', 'postFlowsDatatableExportJobs', 'getFlowsDatatableExportJob'],
  'prompt-history': ['postArchitectPromptHistory', 'getArchitectPromptHistoryHistoryId', 'postArchitectSystempromptHistory', 'getArchitectSystempromptHistoryHistoryId'],
  'prompt-audio-upload': ['getArchitectPromptResource', 'postArchitectPromptResources', 'getArchitectSystempromptResource', 'postArchitectSystempromptResources'],
  'prompt-audio-delete': ['getArchitectPromptResource', 'deleteArchitectPromptResourceAudio'],
  'grammar-file-upload': ['getArchitectGrammarLanguage', 'postArchitectGrammarLanguageFilesDtmf', 'postArchitectGrammarLanguageFilesVoice', 'patchArchitectGrammarLanguage'],
  'grammar-file-delete': ['getArchitectGrammarLanguage', 'deleteArchitectGrammarLanguageFilesDtmf', 'deleteArchitectGrammarLanguageFilesVoice'],
  'botflow-session': ['getFlow', 'getFlows', 'postTextbotsBotflowsSessions', 'postTextbotsBotflowsSessionTurns'],
  'navigator-eval': ['getFlow', 'getFlows', 'postTextbotsBotflowsSessions', 'postTextbotsBotflowsSessionTurns'],
  'navigator-preflight': unique(['getAuthorizationSubjectsMe', 'getConversationsCustomattributesSchemas', ...NAVIGATOR_PREFLIGHT_PROBES.map((probe) => probe.operationId)]),
  'bot-test': ['postTextbotsBotsExecute'],
  'textbot-search': ['getTextbotsBotsSearch'],
  'flow-analytics': unique(Object.values(ANALYTICS_KINDS).flatMap((kind) => [kind.query, kind.job].filter(Boolean))),
  'analytics-job': Object.values(ANALYTICS_JOBS).flatMap((kind) => [kind.get, kind.results, kind.cancel]),
  'botflow-reporting': ['getFlow', 'getAnalyticsBotflowSessions', 'getAnalyticsBotflowDivisionsReportingturns'],
});

// Extra operations the generic resource verbs call for particular resources.
const GUARD_OPERATIONS = Object.freeze({
  'delete --resource flow': ['getFlowsLookup', 'getArchitectDependencytrackingConsumingresources', 'postFlowsExportJobs', 'getFlowsExportJob', ...TRIGGER_READS],
});

// Reachable only through invoke, each for a stated reason.
const INVOKE_ONLY = Object.freeze({});

const RESOURCE_COMMANDS = ['list', 'get', 'create', 'update', 'delete', 'divisionviews'];
const META_COMMANDS = ['help', 'resources', 'describe', 'spec-info', 'harness-entries'];
const OFFLINE_COMMANDS = ['flow-lint', 'flow-resolve', 'flow-scaffold', 'navigator-eval-flow', 'navigator-testset', 'navigator-eval-report', 'navigator-tune', 'navigator-voice-checklist'];
const KNOWN_COMMANDS = new Set([...META_COMMANDS, ...OFFLINE_COMMANDS, ...RESOURCE_COMMANDS, ...Object.keys(COMMAND_OPERATIONS), 'invoke']);
const ORG_CONFIRMATION_REQUIRED = 'Confirm the org first: run whoami (add --mcp-server "<entry name>" when there are '
  + 'several AVA harness entries), show the org to the user and get their go-ahead, then pass '
  + '--expect-org <orgId> on this and every later command.';

const HELP = `Genesys Cloud Architect (gc-architect)

Manages everything Architect in a Genesys Cloud org through the Platform API:
flows of every type (metadata, versions, lifecycle, Archy YAML export/import,
backups, cloning, diffs, health, history, execution data, log levels), Navigator
bot flows (customer intents, Agentic Ask for Intent, short-term memory), data
tables and rows, user and system prompts with audio, schedules, schedule
groups, emergency groups, call routing (IVR), grammars, milestones, outcomes,
dependency tracking, workflow inputs and launches (plus a read-only view of the
triggers that launch each workflow; gc-triggers manages triggers), bot flow test
sessions, workitem flow rules, and flow analytics.

Usage: node gc-architect.js <command> [options]

Global options
  --credentials mcp|env     Credential source (default mcp: the AVA harness entry in ~/.cursor/mcp.json)
  --mcp-config <path>       Alternative mcp.json (mcp source only)
  --mcp-server <name>       The AVA harness entry to use when mcp.json has several (one per org)
  --region <region>         Must match the habitat of the credentials
  --expect-org <orgId>      Required by every command that calls Genesys Cloud, except whoami
  --confirm-apply           Execute a write (otherwise every write is a dry-run plan)
  --confirm-delete          Also required for destructive operations
  --confirm-high-impact     Also required for high-impact operations (publish, import, routing, org-wide settings)

Start here
  harness-entries                          AVA harness entry names and regions (no credentials, no API call)
  whoami [--mcp-server <name>]             Org name, ID and region; confirm it with the user first
  inventory                                Counts of flows per type and every Architect object kind

Discover (offline unless noted)
  help | resources | spec-info | describe --resource <key> | describe --operation-id <id>
  flow-types [--probe]                     Every flow type, its Archy root key and template (--probe asks the org)
  lookup --kind <kind|resource> [--id id] [--name text] [--exact] [--all] [--category c] [--include-usage]
         [--email e] [--phone-number n] [--type t] [--query k=v] [--<parent>-id id]

Configuration resources (run "resources" for keys, aliases and verbs)
  list   --resource <key> [--all] [--name t] [--type t] [--division-id a,b] [--page-size n] [--page-number n]
         [--sort-by f] [--sort-order asc|desc] [--exact-name t] [--query k=v] [--<parent>-id id]
  get    --resource <key> [--id id] [--expand x] [--query k=v] [--<parent>-id id]
  create --resource <key> [--body file.json] [--set path=value] [--set path:=json] [--<parent>-id id]
  update --resource <key> [--id id] [--body file.json] [--set ...] [--unset path] [--expect-version v]
  delete --resource <key> (--id id | --ids a,b for flow/prompt) [--allow-consumers] [--no-backup] [--backup-dir d]
  divisionviews --resource <key> [--id id] [--division-id a,b] [--name t] [--all]

Flow authoring (Archy YAML)
  flow-scaffold --list | --type <t> --name "<name>" --out f.yaml [--division d] [--sub k=v] [--sub-file f.json] [--force]
         [--language l[,l2...]] [--tts-engine e --tts-voice v] [--tts "<lang>=<engine>|<voice>"]... [--tts-default]
         [--stt-engine e] [--stt "<lang>=<engine>"]...   (bot flows)
                                           Defaults: en-us; inbound call flows speak through Elevenlabs v4 turbo,
                                           voice "B - Receptionist & Customer Service"; bot flows keep the default STT.
                                           With --expect-org, engines and voices are checked: missing defaults fall
                                           back to the platform default TTS, missing user choices are refused.
         Workflows: [--input-contract c.json] [--input-var name:type]... [--output-var name:type]...
                    [--json-field <path>=Flow.<var>[:type]]...
                                           Declares inputs/outputs and reads fields out of Flow.jsonData
                                           (types: string integer decimal boolean datetime duration json, [] = collection)
  flow-lint --file f.yaml [--type t] [--name-prefix p] [--sub k=v] [--sub-file f] [--strict] [--include-root dir]
            [--input-contract c.json] [--require-input name:type]...   (workflows: the inputs a caller needs)
  flow-resolve --file main.yaml --out bundled.yaml [--sub k=v] [--include-root dir] [--force]
                                           Inline Archy ref/refArray includes into one importable file
  flow-refs --file f.yaml [--sub ...]      Checks every queue, prompt, flow, data action, customer intent, conversation schema, ... the YAML names
  flow-diff --file f.yaml (--against g.yaml | --flow-id id | --name n --type t)
  flow-export (--flow-id id | --name n --type t) (--out f | --out-dir d) [--version v] [--export-type yaml|architect|flowinfospec] [--force]
  flow-validate (--flow-id id | --name n --type t) [--version v] [--timeout-seconds n]
  flow-backup (--type a,b | --all-types) --out-dir d [--name-prefix p] [--include-system] [--max n]
  flow-clone (--flow-id id | --name n --type t) --new-name "<name>" --out f.yaml [--division d] [--description t]
  flow-import --file f.yaml [--sub ...] [--type t] [--name-prefix p] [--create-stubs] [--check-refs]
              [--no-backup] [--backup-dir d] [--skip-lint] [--timeout-seconds n]   (publishes; needs apply + high-impact)
              [--allow-consumers]          Workflows: refused when triggers launch it and inputs are removed or retyped
  flow-job --job-id id [--kind import|export|validate]

Navigator (beta: agentic front door of bot flows; reads the org, writes local files only)
  navigator-preflight [--memory-schema <title>]
                                           Read-only: what this client can read, the permissions each Navigator step needs, the taxonomy size
  navigator-scaffold [--type bot] --name "<name>" --out f.yaml   (Archy refuses Navigator in digital bot flows)
         (--intent-category <name|id>... | --intent <name|id>... | --all-categories)
         [--memory-schema <title|id> [--record-id <expression>] [--memory-divisions <expression>] [--memory-read Flow.<var>]]
         [--route "<intent>=<target>"]...  target: <agentic virtual agent> | ava:<name> | queue:<queue> | exit:<code>
         [--transfer-message t] [--transfer-failure-message t] [--screen-pop-script s [--screen-pop-input v=expr]...]
         [--division d] [--description t] [--language l[,l2...]]
         [--stt-engine e] [--stt "<lang>=<engine>"]... [--name-prefix p] [--force]
         [--reentry aae|gate|none] [--greeting t] [--anything-else t (gate only)] [--goodbye t] [--fallback-message t]
                                           A Navigator flow: greeting, one Agentic Ask for Intent over org customer intents,
                                           a fallback task, re-entry (default aae: Agentic Anything Else; gate: "anything else?" yes/no), optional short-term memory;
                                           queue routes transfer then disconnect, exit routes set Flow.NavigatorRoute and exit
  navigator-intents --out f.yaml (--intent-category ... | --intent ... | --all-categories)
                                           The settingsIntentClassifier block and agenticAskForIntent outputs as a snippet
  navigator-intents --file flow.yaml --out new.yaml [selection] [--allow-drop] [--reset-descriptions] [--force]
                                           Re-sync an existing flow with the org taxonomy (no selection: refresh the intents it links);
                                           runtime descriptions tuned in the flow are kept unless --reset-descriptions
  navigator-voice-checklist --file flow.yaml --out calls.md [--test-set set.json] [--force]   (offline)
                                           A test-call script: one call per route, disambiguation, silence, re-entry, transfers, languages

Navigator evaluation (classification accuracy, disambiguation, consistency, re-entry, latency)
  navigator-eval-flow --file navigator.yaml --out eval.yaml [--new-name n] [--name-prefix p] [--multi-turn] [--force]   (offline)
                                           A copy whose intent branches record the outcome and exit (no agents or data actions run);
                                           --multi-turn records each step and yes/no answer instead, so sessions re-enter Navigator
  navigator-testset --file flow.yaml --out set.json [--multi-turn] [--force]   (offline) A starter test set from the classifier
  navigator-testset --file flow.yaml --test-set set.json               (offline) Check a test set against the classifier
  navigator-eval (--flow-id id | --name n --type bot) --test-set set.json [--flow-file eval.yaml] [--repeats n]
         [--concurrency 1-5] [--pace-ms 6000] [--retry-fast-failures 2] [--retry-delay-ms 5000]
         [--language l] [--input k=v] [--out results.json] [--report report.md] [--min-accuracy 0.9]
         [--allow-any-flow] [--force]      Run every case as a bot session and score it (needs --confirm-apply --confirm-high-impact)
  navigator-eval-report --results-file results.json [--test-set set.json] [--baseline old.json] [--report report.md] [--force]   (offline)
                                           Re-score saved runs, optionally with corrected expectations or against a baseline run
  navigator-tune --results-file results.json [--file flow.yaml] [--taxonomy export.json [--desired-out subset.json]]
         [--test-set set.json] [--out tune.md] [--force]   (offline)
                                           Where to tune: confused intents with their descriptions, missed intents, routed out-of-scope
                                           requests; --desired-out cuts those intents from a gc-customer-intents export to edit and plan

Architect platform
  architect-capabilities [--expand a,b] [--language en-us]
                                           Read-only catalog; --expand takes actions, datatypes, dependencytypes, features,
                                           flowtypes, functions, languages, operators, organization

Flow lifecycle and diagnostics
  flow-lookup --ids a,b                    Several flows by id in one call (reports ids that do not exist)
  flow-status (--flow-id id | --name n --type t)
  flow-action --action checkout|checkin|unlock|revert|publish|deactivate (--flow-id id | --name n --type t) [--version v]
              [--allow-consumers]          Deactivating a workflow is refused while triggers launch it
  flow-configuration (--flow-id id | ...) --out f.json [--version-id v] [--force]
  flow-health --flow-id id --version-id v [--language l] [--intent-id i [--utterance-id u]]
  flow-history (--flow-id id | ...) [--history-id h] [--action A] [--sort-by f] [--sort-order o]
  flow-dependencies (--flow-id id | ...) [--version v] [--direction consumed|consumers|both]
                                           Workflows also list the event and scheduled triggers that launch them
  flow-io (--flow-id id | --name n --type t) [--version-id v] [--input-contract c.json] [--require-input name:type]...
                                           Published inputs and outputs, a contract check, and the triggers that launch it
  flow-launch (--flow-id id | ...) [--version v] [--input k=v] [--input-file f.json] [--execution-name n] [--wait-seconds n]
              [--skip-input-check]         Input names are checked against the published input schema
  flow-execution --execution-id id
  flow-instances --capabilities [--expand flow|action] | --body q.json | [--flow-id id] [--conversation-id id]
                 [--flow-type t] [--since iso] [--until iso] [--errors-only] [--page-size n] [--index-only true]
  flow-instance --instance-id id [--expand x]
  flow-instances-job --ids a,b [--expand bots,dataActions] [--out-dir d] | --job-id id [--out-dir d]
  loglevels [--characteristics] [--all]

Data tables, prompts, grammars
  datatable-import --datatable-id id --file rows.csv --mode append|replace-all [--timeout-seconds n]
  datatable-export --datatable-id id --out rows.csv [--force]
  prompt-history --prompt-id id [--system] [--history-id h]
  prompt-audio-upload --prompt-id id --language en-us --file audio.wav [--system]
  prompt-audio-delete --prompt-id id --language en-us
  grammar-file-upload --grammar-id id --language en-us --mode dtmf|voice --file g.grxml|g.gram
  grammar-file-delete --grammar-id id --language en-us --mode dtmf|voice

Dependency tracking
  dependency-search --name t [--object-type T,..] [--consumed-resources true] [--consuming-resources true] [--all]
  dependency-object --id id --object-type T [--version v] [--consumed-resources true] [--consuming-resources true]
  dependency-consumed --id id --object-type T --version v [--resource-type T,..] [--all]
  dependency-consumers --id id --object-type T [--resource-type T,..] [--version v] [--flow-filter checkedIn|published] [--all]
  dependency-deleted | dependency-updated [--name t] [--object-type T] [--consumed-resource-type T] [--all]
  dependency-types [--type-id T] | dependency-build [--rebuild]

Bots and analytics
  botflow-session (--flow-id id | ...) [--say "text"]... [--language l] [--channel Messaging|Chat|Call] [--input k=v]
                                           --say "[NoInput]" or "[NoMatch]" sends that event (silence, noise)
  bot-test --body post-text.json           Third-party bot round trip (Lex, Dialogflow, Nuance, bot connector)
  textbot-search [--bot-type t] [--bot-name n] [--bot-id id] [--virtual-agent-enabled true]
  flow-analytics --kind flow-aggregates|execution-aggregates|observations|activity|paths
                 (--body q.json | --interval start/end [--flow-id a,b] [--metrics a,b] [--group-by a,b] [--granularity PT1H]
                  [--category Abandoned|...]) [--async]
  analytics-job --kind flows|flowexecutions --job-id id [--results [--cursor c]] [--cancel]
  botflow-reporting --flow-id id --kind sessions|turns [--interval start/end] [--after c] [--page-size n] [--query k=v]

Escape hatch
  invoke --operation-id <id> [--path name=value] [--query name=value] [--body file.json] [--set ...]

Values: --set path=value sends a string; --set path:=json sends parsed JSON.
Flow YAML substitution tokens look like {{name}}; supply them with --sub name=value or --sub-file.
Credentials never go into flows, bodies, or arguments; secret-named fields are refused.
`;

// ---- helpers ------------------------------------------------------------------

function stamp() {
  return new Date().toISOString().replace(/[:.]/g, '-');
}

function backupDir(options) {
  return path.resolve(String(options['backup-dir'] || path.join(process.cwd(), 'gc-architect-backups')));
}

function timeoutFrom(options, fallbackSeconds) {
  return parseInteger(options['timeout-seconds'] ?? fallbackSeconds, '--timeout-seconds', { min: 5, max: 3600 }) * 1000;
}

function kebab(name) {
  return name.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`).replace(/\./g, '-');
}

/** Map --kebab-case options onto an operation's query parameters. */
function autoQuery(spec, operationId, options, fixed = {}) {
  const query = { ...parsePairs(options.query, '--query') };
  for (const name of queryParameterNames(spec, operationId)) {
    const option = kebab(name);
    if (options[option] !== undefined && typeof options[option] !== 'boolean' && name !== 'pageNumber') query[name] = options[option];
  }
  if (options['page-number'] && queryParameterNames(spec, operationId).includes('pageNumber')) {
    query.pageNumber = parseInteger(options['page-number'], '--page-number', { min: 1 });
  }
  return { ...query, ...fixed };
}

async function readMaybeAll(spec, context, operationId, inputs, options, fields) {
  const { entities, meta } = await listEntities(spec, context, operationId, inputs, options);
  return { ...meta, count: entities.length, entities: sanitizedValue(entities.map((item) => summarize(item, fields)), secretsOf(context)) };
}

function parseFlowType(value, name = '--type') {
  return parseEnum(value, name, FLOW_TYPES.map((item) => item.type));
}

async function findFlowsByName(spec, context, name, type) {
  const query = { name: String(name), pageSize: 100 };
  if (type) query.type = [type];
  const body = await readOperation(spec, context, 'getFlows', { query });
  const needle = String(name).toLowerCase();
  return (body?.entities || []).filter((flow) => String(flow.name || '').toLowerCase() === needle
    && (!type || String(flow.type || '').toLowerCase() === type));
}

async function resolveFlow(spec, context, options, { required = true } = {}) {
  if (options['flow-id']) {
    return readOperation(spec, context, 'getFlow', { pathParams: { flowId: requireId(options['flow-id'], '--flow-id') } });
  }
  if (options.name && options.type) {
    const type = parseFlowType(options.type);
    const matches = await findFlowsByName(spec, context, options.name, type);
    if (matches.length === 1) return matches[0];
    if (!matches.length) throw new Error(`No ${type} flow is named "${options.name}".`);
    throw new Error(`${matches.length} ${type} flows are named "${options.name}"; pass --flow-id.`);
  }
  if (required) throw new Error('Identify the flow with --flow-id <id> or --name "<exact name>" --type <flowType>.');
  return null;
}

function flowSummary(flow) {
  return summarize(flow, FLOW_SUMMARY);
}

function substitutionsFrom(options) {
  const values = {};
  if (options['sub-file']) {
    const data = readObjectBody(options['sub-file'], 'Substitution file');
    for (const [name, value] of Object.entries(data)) {
      if (value === null || typeof value === 'object') throw new Error(`Substitution ${name} must be a string, number or boolean.`);
      values[name] = String(value);
    }
  }
  for (const [name, value] of Object.entries(parsePairs(options.sub, '--sub'))) values[name] = Array.isArray(value) ? value[value.length - 1] : value;
  return values;
}

function listOption(value) {
  return Array.isArray(value) ? value : value === undefined ? [] : [value];
}

// --input-contract <file> plus --require-input name:type (repeatable).
function inputContractFrom(options) {
  const contract = options['input-contract'] ? workflowIo.readContract(readObjectBody(options['input-contract'], 'Input contract'), '--input-contract') : null;
  const required = listOption(options['require-input']).map((item) => workflowIo.parseDeclaration(item, '--require-input', workflowIo.contractTypeOf(contract)));
  return workflowIo.mergeContract(contract, required);
}

function lintOptions(options) {
  return {
    expectType: options.type ? parseFlowType(options.type) : undefined,
    namePrefix: options['name-prefix'],
    expectName: options['expect-name'],
    requireScreenPop: Boolean(options['require-screen-pop']),
    screenPopScript: options['screen-pop-script'] ? String(options['screen-pop-script']) : undefined,
    inputContract: inputContractFrom(options),
  };
}

const INCLUDE_HINT = /\bref(?:Array)?\s*:\s*["']?[^\s"']*#/;

function loadFlowYaml(options) {
  const file = readTextFile(requireOption(options, 'file'), 'Flow YAML', MAX_YAML_BYTES);
  const substitutions = substitutionsFrom(options);
  if (INCLUDE_HINT.test(file.text)) {
    const bundle = bundleFlowFile(file.resolved, {
      substitutions,
      includeRoot: options['include-root'],
      readText: (target) => readTextFile(target, 'Included YAML', MAX_YAML_BYTES).text,
    });
    if (bundle.bundled) {
      const lint = lintFlowYaml(bundle.text, lintOptions(options));
      return {
        file,
        text: bundle.text,
        bundle: { files: bundle.files, includeRoot: bundle.includeRoot },
        substitutions: { applied: bundle.applied, unused: bundle.unused },
        lint,
      };
    }
  }
  const substituted = applySubstitutions(file.text, substitutions);
  const lint = lintFlowYaml(substituted.text, lintOptions(options));
  return { file, text: substituted.text, bundle: null, substitutions: { applied: substituted.applied, unused: substituted.unused }, lint };
}

function lintReport(lint, { references = false } = {}) {
  const report = {
    ok: lint.ok,
    parsed: lint.parsed,
    rootKey: lint.rootKey,
    flowType: lint.flowType,
    keyEvidence: lint.keyEvidence,
    name: lint.name,
    division: lint.division,
    errors: lint.errors,
    warnings: lint.warnings,
    stats: lint.stats,
  };
  if (lint.navigator) report.navigator = lint.navigator;
  if (lint.screenPop) report.screenPop = lint.screenPop;
  if (lint.workflow) report.workflow = lint.workflow;
  if (references) {
    report.references = lint.references || [];
    report.uncheckedFunctions = lint.uncheckedFunctions || [];
  }
  return report;
}

function lintFailure(lint) {
  const error = new Error(`The flow YAML has ${lint.errors.length} lint error(s); fix them (or pass --skip-lint to let the Archy job decide).`);
  error.problems = { errors: lint.errors, warnings: lint.warnings };
  return error;
}

function exportFileName(flow, format, exportType) {
  const extension = format === 'zip' ? 'zip'
    : exportType === 'Architect' ? 'i3flow'
    : exportType === 'FlowInfoSpec' ? 'flowinfospec.json'
    : 'yaml';
  return `${safeFileName(flow.name)}.${String(flow.type || 'flow').toLowerCase()}.${extension}`;
}

function exportedYamlFacts(buffer, format) {
  if (format !== 'yaml') return null;
  const lint = lintFlowYaml(buffer.toString('utf8'));
  return { rootKey: lint.rootKey, flowType: lint.flowType, parsed: lint.parsed, stats: lint.stats, lintErrors: lint.errors.length, lintWarnings: lint.warnings.length };
}

async function exportOrFail(spec, context, flow, options, extra = {}) {
  const exportType = options['export-type'] ? parseEnum(options['export-type'], '--export-type', ['Yaml', 'Architect', 'FlowInfoSpec']) : 'Yaml';
  const exported = await exportFlow(spec, context, {
    flow: { id: flow.id },
    version: extra.version ?? options.version,
    exportType,
    timeoutMs: timeoutFrom(options, 120),
  });
  return { exported, exportType };
}

async function writeBackup(spec, context, flow, options, label = 'backup') {
  const { exported } = await exportOrFail(spec, context, flow, { ...options, 'export-type': 'Yaml', version: undefined });
  if (!exported.ok) return { ok: false, job: { jobId: exported.jobId, status: exported.status, timedOut: exported.timedOut, messages: exported.messages } };
  const target = path.join(backupDir(options), `${safeFileName(flow.name)}.${String(flow.type).toLowerCase()}.${label}.${stamp()}.${exported.format === 'zip' ? 'zip' : 'yaml'}`);
  return { ok: true, file: writeOutputFile(target, exported.buffer), buffer: exported.buffer, format: exported.format };
}

function parseTextLines(text) {
  return String(text).replace(/^\uFEFF/, '').split(/\r?\n/);
}

// Minimal RFC 4180 header parsing: the header row may quote names.
function csvHeader(line) {
  const names = [];
  let current = '';
  let quoted = false;
  for (let index = 0; index < line.length; index += 1) {
    const char = line[index];
    if (quoted) {
      if (char === '"' && line[index + 1] === '"') {
        current += '"';
        index += 1;
      } else if (char === '"') quoted = false;
      else current += char;
    } else if (char === '"') quoted = true;
    else if (char === ',') {
      names.push(current.trim());
      current = '';
    } else current += char;
  }
  names.push(current.trim());
  return names;
}

function multipartBody(fieldName, fileName, contentType, buffer) {
  const boundary = `----gcarchitect${crypto.randomBytes(12).toString('hex')}`;
  const safeName = safeFileName(fileName, 'upload.wav').replace(/"/g, '');
  const head = Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="${fieldName}"; filename="${safeName}"\r\nContent-Type: ${contentType}\r\n\r\n`, 'utf8');
  const tail = Buffer.from(`\r\n--${boundary}--\r\n`, 'utf8');
  return { body: Buffer.concat([head, buffer, tail]), contentType: `multipart/form-data; boundary=${boundary}` };
}

function confirmationsFor({ write = true, destructive = false, highImpact = false }) {
  return [write && '--confirm-apply', destructive && '--confirm-delete', highImpact && '--confirm-high-impact'].filter(Boolean);
}

function missingFrom(required, flags) {
  return required.filter((flag) => (flag === '--confirm-apply' && !flags.confirmApply)
    || (flag === '--confirm-delete' && !flags.confirmDelete)
    || (flag === '--confirm-high-impact' && !flags.confirmHighImpact));
}

// ---- reference checks ---------------------------------------------------------------

// Some name filters match exactly unless the value carries * wildcards (queues,
// utilization labels, data tables); lookup is a substring search unless --exact.
function nameFilterValue(spec, operationId, param, name, exact) {
  const text = String(name);
  if (exact || text.includes('*')) return text;
  const parameter = (buildOperationIndex(spec).get(operationId)?.operation.parameters || []).find((item) => item.name === param);
  return /asterisk|wildcard/i.test(parameter?.description || '') ? `*${text.trim()}*` : text;
}

async function findByName(spec, context, operationId, name, extraQuery = {}) {
  const names = queryParameterNames(spec, operationId);
  const needle = String(name).toLowerCase();
  if (names.includes('name')) {
    const body = await readOperation(spec, context, operationId, { query: { ...extraQuery, name: String(name), pageSize: 100 } });
    const list = Array.isArray(body) ? body : body?.entities || [];
    return list.filter((item) => String(item.name || '').toLowerCase() === needle);
  }
  const all = await fetchAllPages(spec, context, operationId, { query: extraQuery });
  return all.entities.filter((item) => String(item.name || '').toLowerCase() === needle);
}

// Whole-org listings shared by every reference of one kind in a flow-refs run.
async function cachedListing(spec, context, cache, operationId) {
  if (!cache.has(operationId)) cache.set(operationId, (await fetchAllPages(spec, context, operationId, {})).entities);
  return cache.get(operationId);
}

async function checkNavigatorReference(spec, context, reference, base, check, cache) {
  const entities = await cachedListing(spec, context, cache, check.list);
  if (reference.kind === 'conversation-schema') {
    const title = (item) => String(item?.jsonSchema?.title || '');
    const match = entities.find((item) => title(item) === reference.value)
      || entities.find((item) => title(item).toLowerCase() === reference.value.toLowerCase());
    if (!match) return { ...base, status: 'missing', note: 'No conversation schema has this title; create it with gc-conversation-schemas first.' };
    const exact = title(match) === reference.value;
    if (match.enabled === false) return { ...base, status: 'found-disabled', id: match.id, version: match.version, note: 'The schema is disabled; enable it with gc-conversation-schemas before the flow runs.' };
    const required = Array.isArray(match.jsonSchema?.required) ? match.jsonSchema.required.map(String) : [];
    const notes = [];
    if (!exact) notes.push(`The title differs in case ("${title(match)}"); use the exact title.`);
    if (required.length) notes.push(`${required.length} attribute(s) are Required; make every short-term memory attribute Optional with gc-conversation-schemas, because Navigator and the agents fill the record a little at a time.`);
    const shortTerm = (reference.contexts || []).includes('shortTermMemory');
    if (shortTerm) notes.push(`Navigator locks schema version ${match.version} when the flow is published; republish the flow after any schema change.`);
    const risks = shortTerm ? navigator.memoryOverwriteRisks(match.jsonSchema) : [];
    if (risks.length) notes.push(`${risks.length} attribute(s) look like facts a flow would trust or secrets, yet Navigator fills short-term memory from what the customer says: never skip a check, grant access or raise priority on them, and keep secrets out (gc-conversation-schemas validate --navigator explains each).`);
    return {
      ...base,
      status: 'found',
      id: match.id,
      version: match.version,
      requiredAttributes: required.length ? required.slice(0, 50) : undefined,
      ...(risks.length ? { overwriteRisks: risks.slice(0, 50) } : {}),
      note: notes.length ? notes.join(' ') : undefined,
    };
  }
  const match = entities.find((item) => item.id === reference.value);
  if (!match) return { ...base, status: 'missing', note: `No ${reference.kind === 'intent-category' ? 'customer intent category' : 'customer intent'} has this id in the org; regenerate the classifier with navigator-intents.` };
  const result = { ...base, status: 'found', id: match.id, orgName: match.name, nameMatches: reference.yamlName === undefined ? null : match.name === reference.yamlName };
  if (reference.kind === 'customer-intent' && reference.category) {
    result.orgCategoryId = match.category?.id || null;
    result.categoryMatches = result.orgCategoryId === reference.category;
  }
  if (typeof reference.yamlSourceDescription === 'string') result.descriptionMatches = reference.yamlSourceDescription === String(match.description ?? '');
  const notes = [];
  if (result.nameMatches === false || result.categoryMatches === false) {
    notes.push('The org taxonomy changed since the classifier was written; regenerate it with navigator-intents (agenticAskForIntent outputs are keyed by name).');
  }
  if (result.descriptionMatches === false) {
    notes.push('The org description changed since the classifier was written; navigator-intents --file refreshes source.description and the runtime description, and keeps runtime descriptions tuned in the flow.');
  }
  if (notes.length) result.note = notes.join(' ');
  return result;
}

async function speechListing(spec, context, cache, operationId, pathParams = null) {
  const key = `speech:${operationId}:${pathParams ? JSON.stringify(pathParams) : ''}`;
  if (!cache.has(key)) cache.set(key, (await fetchAllPages(spec, context, operationId, pathParams ? { pathParams } : {})).entities);
  return cache.get(key);
}

function speechReaders(spec, context, cache = new Map()) {
  return {
    ttsEngines: () => speechListing(spec, context, cache, 'getIntegrationsSpeechTtsEngines'),
    ttsVoices: (engineId) => speechListing(spec, context, cache, 'getIntegrationsSpeechTtsEngineVoices', { engineId }),
    sttEngines: () => speechListing(spec, context, cache, 'getIntegrationsSpeechSttEngines'),
  };
}

const PLATFORM_DEFAULT_TTS = 'defaultEngine';

// TTS engines, TTS voices (looked up under their engine) and STT engines, by name, case-insensitively.
async function checkSpeechReference(spec, context, reference, base, cache) {
  const same = (left, right) => String(left ?? '').trim().toLowerCase() === String(right ?? '').trim().toLowerCase();
  const languages = (reference.contexts || []).map((item) => /^language:(.+)$/.exec(item)?.[1]).filter(Boolean).map((item) => item.toLowerCase());
  const readers = speechReaders(spec, context, cache);
  if (reference.kind === 'stt-engine') {
    const match = (await readers.sttEngines()).find((item) => same(item.name, reference.value));
    return match
      ? { ...base, status: 'found', id: match.id }
      : { ...base, status: 'missing', note: 'No STT engine has this name: pick one with lookup --kind stt-engine, or drop speechToText to use the platform default.' };
  }
  const engineName = reference.kind === 'tts-engine' ? reference.value : reference.engine;
  if (reference.kind === 'tts-voice') base.engine = engineName;
  if (engineName === PLATFORM_DEFAULT_TTS) {
    return reference.kind === 'tts-engine'
      ? { ...base, status: 'found', note: 'Archy exports the platform default TTS engine as defaultEngine.' }
      : { ...base, status: 'unchecked', note: 'Voices of the platform default TTS engine are not listed by the speech API.' };
  }
  const engine = (await readers.ttsEngines()).find((item) => same(item.name, engineName));
  if (!engine) {
    return { ...base, status: 'missing', note: reference.kind === 'tts-engine'
      ? 'No TTS engine has this name: pick one with lookup --kind tts-engine, or drop textToSpeech to use the platform default TTS.'
      : `Its engine "${engineName}" is missing.` };
  }
  // Architect publishes a language the engine or voice does not list, with a warning, so these are notes.
  if (reference.kind === 'tts-engine') {
    const offered = Array.isArray(engine.languages) ? engine.languages.map((item) => String(item).toLowerCase()) : [];
    const unlisted = offered.length ? languages.filter((language) => !offered.includes(language)) : [];
    return { ...base, status: 'found', id: engine.id, note: unlisted.length ? `The engine does not list ${unlisted.join(', ')}; Architect warns that the voice may not match the language.` : undefined };
  }
  const voice = (await readers.ttsVoices(engine.id)).find((item) => same(item.name, reference.value));
  if (!voice) return { ...base, status: 'missing', note: `Engine "${engine.name}" has no voice with this name: list them with lookup --kind tts-voice --engine-id ${engine.id}.` };
  const mismatch = voice.language && languages.some((language) => language !== String(voice.language).toLowerCase());
  return { ...base, status: 'found', id: voice.id, note: mismatch ? `The voice's language is ${voice.language}; Architect warns that it does not directly match the flow language.` : undefined };
}

// A popped script must be published, have its Inbound property on, and declare
// every input the flow passes, with a matching type. Script inputs the flow
// leaves unset keep their script default, so they are notes, not problems.
async function checkScreenPopScript(spec, context, reference, base, check) {
  const matches = await findByName(spec, context, check.list, reference.value);
  if (!matches.length) return { ...base, status: 'missing', note: 'No script has this name; build and publish it with gc-scripts first.' };
  const id = matches[0].id;
  const published = await tryRead(spec, context, check.published, { pathParams: { scriptId: id } });
  if (!published.ok) {
    return { ...base, status: 'found-unpublished', id, httpStatus: published.status, note: 'Set Screen Pop needs a published script: run gc-scripts publish --script-id first.' };
  }
  const inbound = published.body?.features?.screenPop?.properties?.enabled?.value === true;
  const variables = await tryRead(spec, context, check.variables, { pathParams: { scriptId: id }, query: { input: 'true' } });
  const declared = variables.ok && isPlainObject(variables.body?.properties) ? variables.body.properties : null;
  const scriptInputs = declared
    ? Object.entries(declared).filter(([, variable]) => variable?.input === true).map(([name, variable]) => ({ name, type: variable.type || null }))
    : null;
  const problems = [];
  if (!inbound) problems.push('The Inbound property (features.screenPop) is off, so call flows cannot pop the script: enable it with gc-scripts edit --enable-feature screenPop, then redeploy and publish.');
  const passed = Array.isArray(reference.screenPopInputs) ? reference.screenPopInputs : [];
  const typeMismatches = [];
  const unknownInputs = [];
  if (scriptInputs) {
    const byName = new Map(scriptInputs.map((item) => [item.name, item]));
    for (const input of passed) {
      const target = byName.get(input.name);
      if (!target) unknownInputs.push(input.name);
      else if (input.valueType && target.type && input.valueType !== target.type) {
        typeMismatches.push({ input: input.name, scriptType: target.type, flowType: input.valueType, source: input.source });
      }
    }
    if (unknownInputs.length) problems.push(`The script has no input variable named ${unknownInputs.join(', ')}; names must match exactly.`);
    if (typeMismatches.length) problems.push('Some inputs pass a different type than the script variable expects; convert with ToString, ToInt or ToBool, or change the script variable type.');
  }
  const unset = scriptInputs ? scriptInputs.map((item) => item.name).filter((name) => !passed.some((input) => input.name === name && input.binding !== 'noValue')) : [];
  return {
    ...base,
    status: problems.length ? 'found-misconfigured' : 'found',
    id,
    published: true,
    inbound,
    scriptInputs: scriptInputs ? scriptInputs.length : null,
    inputsPassed: passed.filter((input) => input.binding !== 'noValue').length,
    unknownInputs: unknownInputs.length ? unknownInputs : undefined,
    typeMismatches: typeMismatches.length ? typeMismatches : undefined,
    unsetInputs: unset.length ? unset : undefined,
    variablesHttpStatus: variables.ok ? undefined : variables.status,
    note: problems.length ? problems.join(' ') : unset.length ? `${unset.length} script input(s) are not set by this pop and keep their script default.` : undefined,
  };
}

async function checkReference(spec, context, reference, cache = new Map()) {
  const check = REF_CHECKS[reference.kind];
  const base = { kind: reference.kind, by: reference.by, value: reference.value, count: reference.count, contexts: reference.contexts };
  if (reference.yamlName !== undefined) base.yamlName = reference.yamlName;
  if (!check) return { ...base, status: 'unchecked', note: 'No lookup is defined for this kind.' };
  try {
    if (['conversation-schema', 'intent-category', 'customer-intent'].includes(reference.kind)) {
      return await checkNavigatorReference(spec, context, reference, base, check, cache);
    }
    if (['tts-engine', 'tts-voice', 'stt-engine'].includes(reference.kind)) {
      return await checkSpeechReference(spec, context, reference, base, cache);
    }
    if (reference.kind === 'script' && reference.by === 'name' && (reference.contexts || []).includes('screenPopScript')) {
      return await checkScreenPopScript(spec, context, reference, base, check);
    }
    if (reference.by === 'id') {
      if (!check.get) return { ...base, status: 'unchecked' };
      const read = await tryRead(spec, context, check.get, { pathParams: { [check.idParam]: reference.value } });
      return { ...base, status: read.ok ? 'found' : 'missing', id: read.ok ? read.body?.id : undefined, httpStatus: read.ok ? undefined : read.status };
    }
    if (reference.kind === 'user') {
      const body = await readOperation(spec, context, 'postUsersSearch', { body: { query: [{ type: 'EXACT', fields: ['email'], value: reference.value }], pageSize: 1 } });
      const hit = (body?.results || [])[0];
      return { ...base, status: hit ? 'found' : 'missing', id: hit?.id };
    }
    if (reference.kind === 'system-prompt') {
      const read = await tryRead(spec, context, check.get, { pathParams: { promptId: reference.value.toLowerCase() } });
      if (read.ok) return { ...base, status: 'found', id: read.body?.id };
    }
    if (reference.kind === 'flow') {
      const type = reference.by === 'any' ? null : reference.by;
      const matches = await findFlowsByName(spec, context, reference.value, type);
      if (!matches.length) return { ...base, status: 'missing', note: 'Missing flows can be created as stubs with flow-import --create-stubs.' };
      const published = matches.find((flow) => flow.publishedVersion);
      return { ...base, status: published ? 'found' : 'found-unpublished', id: (published || matches[0]).id, note: published ? undefined : 'ver_latestPublished needs a published version.' };
    }
    if (reference.kind === 'virtual-agent') {
      const matches = await findByName(spec, context, check.list, reference.value);
      if (!matches.length) return { ...base, status: 'missing' };
      const published = matches.find((item) => item.status === 'Published');
      return { ...base, status: published ? 'found' : 'found-unpublished', id: (published || matches[0]).id, note: published ? undefined : 'ver_latestPublished needs a published version of the agent.' };
    }
    if (reference.kind === 'guide') {
      const matches = await findByName(spec, context, check.list, reference.value);
      if (!matches.length) return { ...base, status: 'missing', note: 'No guide has this name.' };
      const published = matches.find((item) => item.status === 'Published');
      return { ...base, status: published ? 'found' : 'found-unpublished', id: (published || matches[0]).id, note: published ? undefined : 'Only published guides can be used in Call Guide (Archy 2.44.0); publish the guide first.' };
    }
    if (reference.kind === 'data-action') {
      const category = reference.contexts?.[0];
      const matches = (await findByName(spec, context, check.list, reference.value))
        .filter((item) => !category || String(item.category || '').toLowerCase() === String(category).toLowerCase());
      return { ...base, status: matches.length ? 'found' : 'missing', id: matches[0]?.id, category: category || null };
    }
    const matches = await findByName(spec, context, check.list, reference.value);
    return { ...base, status: matches.length ? 'found' : 'missing', id: matches[0]?.id };
  } catch (error) {
    if (error instanceof ApiError) return { ...base, status: 'error', httpStatus: error.status, message: error.message };
    throw error;
  }
}

async function checkReferences(spec, context, references) {
  const checked = [];
  const cache = new Map();
  for (const reference of references) checked.push(await checkReference(spec, context, reference, cache));
  return {
    checked,
    missing: checked.filter((item) => ['missing', 'found-unpublished', 'found-disabled', 'found-misconfigured'].includes(item.status)),
    drift: checked.filter((item) => item.nameMatches === false || item.categoryMatches === false),
    descriptionDrift: checked.filter((item) => item.descriptionMatches === false),
    memoryRisks: checked.filter((item) => Array.isArray(item.overwriteRisks)),
    errors: checked.filter((item) => item.status === 'error'),
    unchecked: checked.filter((item) => item.status === 'unchecked'),
  };
}

// ---- history ----------------------------------------------------------------------

async function runHistory(spec, context, { start, read, idParam, id }, options) {
  const query = autoQuery(spec, read, options);
  delete query.historyId;
  let historyId = options['history-id'] ? requireId(options['history-id'], '--history-id') : null;
  let body;
  let timedOut = false;
  if (historyId) {
    body = await readOperation(spec, context, read, { pathParams: { [idParam]: id, historyId }, query });
  } else {
    const operation = await readOperation(spec, context, start, { pathParams: { [idParam]: id } });
    historyId = operation?.id;
    if (!historyId) throw new Error('The history request returned no id.');
    const polled = await pollUntil(
      context,
      () => readOperation(spec, context, read, { pathParams: { [idParam]: id, historyId }, query }),
      (value) => value?.complete === true,
      { timeoutMs: timeoutFrom(options, 60) },
    );
    body = polled.value;
    timedOut = polled.timedOut;
  }
  return {
    ok: !timedOut,
    dryRun: false,
    historyId,
    complete: body?.complete ?? null,
    timedOut,
    total: body?.total ?? null,
    pageNumber: body?.pageNumber ?? null,
    pageCount: body?.pageCount ?? null,
    entities: sanitizedValue((body?.entities || []).map((item) => summarize(item, HISTORY_FIELDS)), secretsOf(context)),
    next: timedOut ? `History is still being assembled; rerun with --history-id ${historyId}.` : undefined,
  };
}

// ---- flow import ------------------------------------------------------------------

function yamlFlowVariables(text) {
  try {
    const doc = parseYaml(text);
    const rootKey = isPlainObject(doc) ? Object.keys(doc)[0] : null;
    return rootKey ? workflowIo.declaredFlowVariables(doc[rootKey]) : null;
  } catch {
    return null;
  }
}

// Overwriting a workflow that triggers launch must not drop or retype the inputs they set.
async function workflowImportCheck(spec, context, existing, current, loaded, lint, options) {
  const before = current ? yamlFlowVariables(current.buffer.toString('utf8')) : null;
  const after = lint.parsed ? yamlFlowVariables(loaded.text) : null;
  const changes = before && after ? workflowIo.inputChanges(before, after) : null;
  const triggers = await triggerTargetsOf(spec, context, existing.id);
  const report = {
    changes: changes || 'unknown (the live flow could not be exported and parsed)',
    triggers: triggers.complete ? triggers.entities : { found: triggers.entities, incomplete: true, errors: triggers.errors },
  };
  const risky = !changes || changes.breaking;
  if (risky && (triggers.total || !triggers.complete) && !options['allow-consumers']) {
    const error = new Error(triggers.total
      ? `${triggers.total} trigger(s) launch "${existing.name}", and this import ${changes ? 'removes or retypes inputs they may set' : 'cannot be compared with the live inputs'}. Update the triggers with gc-triggers first, or pass --allow-consumers after the user has seen problems.workflowInputs.`
      : `This import ${changes ? 'removes or retypes inputs' : 'cannot be compared with the live inputs'}, and the triggers that may launch "${existing.name}" could not be listed. Check with gc-triggers, then pass --allow-consumers.`);
    error.problems = { workflowInputs: report };
    throw error;
  }
  return report;
}

async function flowImport({ spec, context, options, flags }) {
  const loaded = loadFlowYaml(options);
  const { lint } = loaded;
  if (!lint.ok && !options['skip-lint']) throw lintFailure(lint);
  const info = flowTypeForKey(lint.rootKey) || (options.type ? flowTypeInfo(options.type) : null);
  const type = info?.type || null;
  const name = lint.name || options['expect-name'] || null;
  if (!type || !name) {
    throw new Error('Could not determine the flow name and type from the YAML; pass --type and --expect-name.');
  }
  const matches = await findFlowsByName(spec, context, name, type);
  if (matches.length > 1) throw new Error(`${matches.length} ${type} flows are named "${name}"; resolve the duplicate first.`);
  const existing = matches[0] || null;
  const warnings = [];
  if (existing?.system) throw new Error(`"${name}" is a system flow; edit it in Architect rather than overwriting it from YAML.`);
  if (existing && (existing.lockedUser || existing.lockedClient)) {
    warnings.push('The flow is checked out (locked). The import fails unless the lock belongs to this OAuth client; unlock it with flow-action --action unlock first if appropriate.');
  }
  let current = null;
  let diff = null;
  if (existing && (existing.publishedVersion || existing.checkedInVersion || existing.savedVersion)) {
    const exported = await exportFlow(spec, context, { flow: { id: existing.id }, timeoutMs: timeoutFrom(options, 120) });
    if (exported.ok && exported.format === 'yaml') {
      current = exported;
      try {
        diff = diffDocuments(parseYaml(exported.buffer.toString('utf8')), parseYaml(loaded.text));
      } catch {
        diff = { error: 'The current or new YAML could not be parsed locally for a diff.' };
      }
    } else {
      warnings.push(`Could not export the current flow for a diff and backup (export job ${exported.status || 'unknown'}).`);
    }
  }
  const workflowInputs = existing && type === 'workflow' ? await workflowImportCheck(spec, context, existing, current, loaded, lint, options) : undefined;
  const references = options['check-refs'] ? await checkReferences(spec, context, lint.references || []) : null;
  const planned = planImport(spec, context, {
    createStubs: Boolean(options['create-stubs']),
    flags,
    extra: {
      flow: { action: existing ? 'update and publish' : 'create and publish', id: existing?.id || null, name, type, division: lint.division },
      file: { path: loaded.file.resolved, bytes: Buffer.byteLength(loaded.text, 'utf8'), sha256: sha256(Buffer.from(loaded.text, 'utf8')) },
      bundle: loaded.bundle ? { includedFiles: loaded.bundle.files, includeRoot: loaded.bundle.includeRoot } : 'single file (no ref/refArray includes)',
      substitutions: loaded.substitutions,
      lint: lintReport(lint),
      diff,
      workflowInputs,
      references: references ? { missing: references.missing, drift: references.drift, errors: references.errors, uncheckedCount: references.unchecked.length, checkedCount: references.checked.length } : 'not checked (add --check-refs)',
      backup: !existing ? 'none (new flow)' : options['no-backup'] ? 'skipped (--no-backup)' : current ? `written to ${backupDir(options)} before the import` : 'unavailable',
      warnings,
      note: 'An Archy import job always publishes the flow when it succeeds; live traffic uses the new version immediately.',
    },
  });
  if (planned.missing.length) return { ok: true, dryRun: true, plan: planned.plan, missingConfirmations: planned.missing };
  if (existing && !options['no-backup'] && !current) {
    throw new Error('Refusing to overwrite the flow without a backup (the export failed). Retry, or pass --no-backup to proceed without one.');
  }
  let backup = null;
  if (existing && current && !options['no-backup']) {
    backup = writeOutputFile(path.join(backupDir(options), `${safeFileName(name)}.${type}.pre-import.${stamp()}.yaml`), current.buffer);
  }
  const job = await importFlow(spec, context, planned.request, loaded.text, { timeoutMs: timeoutFrom(options, 300) });
  const after = job.flow?.id
    ? await tryRead(spec, context, 'getFlow', { pathParams: { flowId: job.flow.id } })
    : { ok: false };
  const afterFlow = after.ok ? after.body : (await findFlowsByName(spec, context, name, type))[0] || null;
  return {
    ok: job.ok,
    dryRun: false,
    plan: planned.plan,
    job,
    backup,
    flow: afterFlow ? flowSummary(afterFlow) : null,
    verification: afterFlow ? {
      exists: true,
      published: Boolean(afterFlow.publishedVersion),
      publishedVersion: afterFlow.publishedVersion?.id || null,
      previousPublishedVersion: existing?.publishedVersion?.id || null,
    } : { exists: false },
    next: job.ok ? undefined : 'Read job.messages: Archy reports the failing path and reason. Fix the YAML and rerun; the previous published version is still live.',
  };
}

// ---- flow delete guard ----------------------------------------------------------------

async function consumersOf(spec, context, id, objectType) {
  const read = await tryRead(spec, context, 'getArchitectDependencytrackingConsumingresources', { query: { id, objectType, pageSize: 100 } });
  if (!read.ok) return { error: `HTTP ${read.status}`, entities: null };
  return { entities: (read.body?.entities || []).map((item) => summarize(item, DEPENDENCY_FIELDS)), total: read.body?.total ?? null };
}

async function flowDeleteGuard({ spec, context, current, options, flags }) {
  if (!current) return {};
  if (current.system) throw new Error(`Refusing to delete the system flow "${current.name}".`);
  const info = flowTypeInfo(current.type);
  const consumers = info?.dependencyType ? await consumersOf(spec, context, current.id, info.dependencyType) : { entities: null, error: 'no dependency type' };
  if (consumers.entities?.length && !options['allow-consumers']) {
    const error = new Error(`"${current.name}" is used by ${consumers.entities.length} other object(s) (call routes, other flows, ...). Re-point them first, or pass --allow-consumers.`);
    error.problems = { consumers: consumers.entities };
    throw error;
  }
  const triggers = await workflowTriggerGuard(spec, context, current, options, 'deleting it');
  const ready = !missingFrom(confirmationsFor({ destructive: true, highImpact: true }), flags).length;
  let afterApply = null;
  const hasVersion = Boolean(current.publishedVersion || current.checkedInVersion || current.savedVersion);
  if (ready && !options['no-backup'] && hasVersion) {
    const backup = await writeBackup(spec, context, current, options, 'pre-delete');
    if (!backup.ok) throw new Error('Could not export a backup before deleting; retry, or pass --no-backup to delete without one.');
    afterApply = backup.file;
  }
  return {
    plan: {
      consumers: consumers.entities ?? consumers.error,
      triggers: triggers ? triggers.entities : undefined,
      backup: options['no-backup'] ? 'skipped (--no-backup)' : hasVersion ? (afterApply ? afterApply.path : `exported to ${backupDir(options)} on apply`) : 'none (flow has no version)',
    },
    afterApply,
  };
}

async function batchDelete({ spec, context, resource, options, flags }) {
  const operationId = requireOperation(resource, 'removeMany');
  const ids = parseList(options.ids, '--ids').map((id) => requireId(id, '--ids'));
  if (ids.length > 100) throw new Error('--ids takes at most 100 ids per call.');
  const items = [];
  if (resource.key === 'flow') {
    const found = await readOperation(spec, context, 'getFlowsLookup', { query: { id: ids, pageSize: 100 } });
    const known = new Set((found?.entities || []).map((flow) => flow.id));
    const unknown = ids.filter((id) => !known.has(id));
    if (unknown.length) throw new Error(`No flow exists with id(s): ${unknown.join(', ')}.`);
  }
  for (const id of ids) {
    const current = await readOperation(spec, context, resource.get, { pathParams: { [resource.idParam]: id } });
    const guarded = resource.key === 'flow' ? await flowDeleteGuard({ spec, context, current, options, flags }) : {};
    items.push({ id, name: current?.name ?? null, ...(guarded.plan || {}) });
  }
  const result = await executeRequest(spec, context, operationId, { query: { id: ids } }, flags, { resource: resource.key, items });
  if (!result.dryRun) result.note = 'Batch deletes run asynchronously; the response is an Operation. Re-list to confirm.';
  return result;
}

// ---- trigger targets -----------------------------------------------------------------
// Event and scheduled triggers start workflows but are invisible to dependency
// tracking. They are read here only; gc-triggers creates, changes and deletes them.

const TRIGGER_LISTINGS = Object.freeze([
  { kind: 'event', operationId: 'getProcessautomationTriggers', fields: ['id', 'name', 'topicName', 'enabled', 'target.workflowTargetSettings.dataFormat', 'delayBySeconds', 'eventTTLSeconds'] },
  { kind: 'scheduled', operationId: 'getProcessautomationScheduledtriggers', fields: ['id', 'name', 'enabled', 'schedule.timezone'] },
]);
const MAX_TRIGGER_PAGES = 40;
const TRIGGER_INDEXES = new WeakMap();

async function triggerIndex(spec, context) {
  if (TRIGGER_INDEXES.has(context)) return TRIGGER_INDEXES.get(context);
  const index = { triggers: [], errors: [], truncated: false };
  for (const listing of TRIGGER_LISTINGS) {
    try {
      const pages = await fetchAllPages(spec, context, listing.operationId, {}, MAX_TRIGGER_PAGES);
      if (pages.truncated) index.truncated = true;
      for (const trigger of pages.entities) {
        if (trigger?.target?.id) index.triggers.push({ kind: listing.kind, targetId: trigger.target.id, summary: { kind: listing.kind, ...summarize(trigger, listing.fields) } });
      }
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      index.errors.push({ kind: listing.kind, operationId: listing.operationId, status: error.status ?? null });
    }
  }
  TRIGGER_INDEXES.set(context, index);
  return index;
}

/** The event and scheduled triggers that launch one workflow; complete is false when a listing failed or was capped. */
async function triggerTargetsOf(spec, context, flowId) {
  const index = await triggerIndex(spec, context);
  const triggers = index.triggers.filter((item) => item.targetId === flowId).map((item) => item.summary);
  return {
    total: triggers.length,
    enabled: triggers.filter((item) => item.enabled === true).length,
    complete: !index.errors.length && !index.truncated,
    entities: triggers,
    errors: index.errors.length ? index.errors : undefined,
    truncated: index.truncated || undefined,
  };
}

function isWorkflow(flow) {
  return flowTypeInfo(flow?.type)?.type === 'workflow';
}

// Refuses a change that would break the triggers launching a workflow, or that cannot be checked.
async function workflowTriggerGuard(spec, context, flow, options, change) {
  if (!isWorkflow(flow)) return undefined;
  const triggers = await triggerTargetsOf(spec, context, flow.id);
  if (options['allow-consumers']) return triggers;
  if (triggers.total) {
    const error = new Error(`"${flow.name}" is the target of ${triggers.total} trigger(s) (${triggers.enabled} enabled); ${change} breaks them. Re-point, disable or delete those triggers with gc-triggers first, or pass --allow-consumers after the user has seen problems.triggers.`);
    error.problems = { triggers: triggers.entities };
    throw error;
  }
  if (!triggers.complete) {
    const why = triggers.errors ? triggers.errors.map((item) => `${item.operationId} HTTP ${item.status ?? '?'}`).join(', ') : `the listing stopped after ${MAX_TRIGGER_PAGES} pages`;
    const error = new Error(`Could not confirm that no trigger launches "${flow.name}" (${why}; listing triggers needs processautomation:trigger:view). Check with gc-triggers, then pass --allow-consumers.`);
    error.problems = { triggers: triggers.errors || 'truncated' };
    throw error;
  }
  return triggers;
}

// ---- workflow inputs and outputs ------------------------------------------------------

/** inputSchema/outputSchema of the published version, or of --version-id. */
async function flowSchemas(spec, context, flow, versionId) {
  if (versionId) {
    const read = await tryRead(spec, context, 'getFlowVersion', { pathParams: { flowId: flow.id, versionId: String(versionId) } });
    if (!read.ok) return { source: `version ${versionId}`, error: `HTTP ${read.status}` };
    return { source: `version ${versionId}`, inputSchema: read.body?.inputSchema || null, outputSchema: read.body?.outputSchema || null };
  }
  if (!flow.publishedVersion) return { source: 'published', error: 'The flow has no published version.' };
  const type = flowTypeInfo(flow.type)?.type;
  const read = await tryRead(spec, context, 'getFlows', { query: { name: String(flow.name), ...(type ? { type: [type] } : {}), includeSchemas: true, pageSize: 100 } });
  if (!read.ok) return { source: 'published', error: `HTTP ${read.status}` };
  const found = (read.body?.entities || []).find((item) => item.id === flow.id);
  if (!found) return { source: 'published', error: 'The flow was not returned by the schema listing.' };
  return { source: `published version ${flow.publishedVersion.id ?? ''}`.trim(), inputSchema: found.inputSchema || null, outputSchema: found.outputSchema || null };
}

function ioReport(inputs, outputs) {
  const labelled = (items) => items.map((item) => (item.type
    ? { name: item.name, type: workflowIo.typeLabel(item) }
    : { name: item.name, type: 'unknown', schemaType: item.schemaType }));
  const jsonData = inputs.find((input) => input.name === workflowIo.JSON_DATA);
  return {
    inputs: labelled(inputs),
    outputs: labelled(outputs),
    jsonDataInput: jsonData ? (jsonData.type === 'json' && !jsonData.collection ? 'json input' : `declared as ${workflowIo.typeLabel(jsonData)}`) : 'not declared',
  };
}

// ---- offline handlers ----------------------------------------------------------------

function templateCatalog() {
  if (!fs.existsSync(TEMPLATES_DIR)) return [];
  return fs.readdirSync(TEMPLATES_DIR).filter((file) => file.endsWith('.yaml')).sort().map((file) => {
    const text = fs.readFileSync(path.join(TEMPLATES_DIR, file), 'utf8');
    const header = {};
    for (const line of text.split(/\r?\n/)) {
      const match = /^#\s*([a-z-]+):\s*(.*)$/.exec(line);
      if (match) header[match[1]] = match[2].trim();
      else if (line.trim() && !line.startsWith('#')) break;
    }
    return { file, type: header.type || null, evidence: header.evidence || null, description: header.description || null, tokens: substitutionTokens(text) };
  });
}

function flowTypesOffline() {
  return {
    ok: true,
    dryRun: false,
    flowTypes: FLOW_TYPES.map((item) => ({
      type: item.type,
      label: item.label,
      archyKey: item.archyKey,
      keyEvidence: item.keyEvidence,
      startUp: item.startUp,
      dependencyType: item.dependencyType,
      apiStatus: item.apiStatus,
      template: item.template,
      notes: item.notes || null,
    })),
    next: 'Run flow-types --probe --expect-org <orgId> to ask the org which types it accepts, or flow-scaffold --list for templates.',
  };
}

function prepareScaffold(options) {
  const catalog = templateCatalog();
  const type = parseFlowType(requireOption(options, 'type'));
  const info = flowTypeInfo(type);
  const entry = catalog.find((item) => item.type === type);
  if (!entry) throw new Error(`No template for ${type}${info?.notes ? `: ${info.notes}` : '.'} Templates exist for: ${catalog.map((item) => item.type).join(', ')}.`);
  const name = String(requireOption(options, 'name'));
  if (options['name-prefix'] && !name.startsWith(options['name-prefix'])) throw new Error(`--name must start with "${options['name-prefix']}".`);
  const substitutions = substitutionsFrom(options);
  const plan = speech.speechPlan(type, { ...options, language: options.language ?? substitutions.language });
  return { type, info, entry, name, substitutions, plan };
}

// Replace the template's defaultLanguage line and supportedLanguages block, keeping the rest verbatim.
function withSpeechSettings(text, plan) {
  const doc = parseYaml(text);
  const rootKey = Object.keys(doc)[0];
  const flow = doc[rootKey];
  if (!isPlainObject(flow?.supportedLanguages)) return text;
  const [base] = Object.values(flow.supportedLanguages);
  const eol = text.includes('\r\n') ? '\r\n' : '\n';
  const indent = (block) => block.trimEnd().split('\n').map((line) => `  ${line}`).join(eol);
  const lines = text.split(/\r?\n/);
  const start = lines.findIndex((line) => line === '  supportedLanguages:');
  if (start < 0) return text;
  let end = start + 1;
  while (end < lines.length && (/^ {4}/.test(lines[end]) || lines[end].trim() === '')) end += 1;
  while (end > start + 1 && lines[end - 1].trim() === '') end -= 1;
  const block = indent(stringifyYaml({ supportedLanguages: speech.supportedLanguagesFor(plan, base) }));
  const output = [...lines.slice(0, start), block, ...lines.slice(end)];
  const languageLine = output.findIndex((line) => /^ {2}defaultLanguage:/.test(line));
  if (languageLine >= 0) output[languageLine] = indent(stringifyYaml({ defaultLanguage: plan.defaultLanguage }));
  return output.join(eol);
}

// --screen-pop-input <script variable>=<Archy expression>, repeatable.
function screenPopInputMap(options) {
  const raw = options['screen-pop-input'];
  const items = Array.isArray(raw) ? raw : raw === undefined ? [] : [raw];
  const inputs = new Map();
  for (const item of items) {
    const match = /^([A-Za-z_][A-Za-z0-9_]*)=(.+)$/.exec(String(item));
    if (!match) throw new Error(`--screen-pop-input must be <script variable>=<expression>, for example WB_customer_name=Flow.customer_name; got "${item}".`);
    inputs.set(match[1], match[2].trim());
  }
  return inputs;
}

// The org's published input variables for the script named by --screen-pop-script.
async function resolveScreenPopScript(spec, context, options) {
  const scriptName = String(options['screen-pop-script']);
  const check = REF_CHECKS.script;
  const result = await checkScreenPopScript(spec, context, { kind: 'script', by: 'name', value: scriptName, screenPopInputs: [] }, { kind: 'script', value: scriptName }, check);
  if (result.status !== 'found' && result.status !== 'found-misconfigured') {
    const error = new Error(`--screen-pop-script "${scriptName}": ${result.note || result.status}`);
    error.problems = { screenPop: result };
    throw error;
  }
  if (!result.inbound) {
    const error = new Error(`--screen-pop-script "${scriptName}": ${result.note}`);
    error.problems = { screenPop: result };
    throw error;
  }
  const variables = await tryRead(spec, context, check.variables, { pathParams: { scriptId: result.id }, query: { input: 'true' } });
  const properties = variables.ok && isPlainObject(variables.body?.properties) ? variables.body.properties : {};
  const inputs = Object.entries(properties).filter(([, variable]) => variable?.input === true).map(([inputName, variable]) => ({ name: inputName, type: variable.type || null }));
  return { name: scriptName, id: result.id, inputs };
}

function screenPopBlock(indent, scriptName, inputs) {
  const pad = ' '.repeat(indent);
  const lines = [
    `${pad}- setScreenPop:`,
    `${pad}    name: Set agent script`,
    `${pad}    screenPopScript:`,
    `${pad}      ${JSON.stringify(scriptName)}:`,
  ];
  if (!inputs.length) {
    lines.push(`${pad}        inputs: {}`);
    return lines;
  }
  lines.push(`${pad}        inputs:`);
  for (const input of inputs) {
    lines.push(`${pad}          ${input.name}:`);
    if (input.exp) lines.push(`${pad}            exp: ${JSON.stringify(input.exp)}`);
    else lines.push(`${pad}            noValue: true`);
  }
  return lines;
}

// Inserts setScreenPop immediately before every transferToAcd list item.
function withScreenPop(text, scriptName, inputs) {
  const eol = text.includes('\r\n') ? '\r\n' : '\n';
  const lines = text.split(/\r?\n/);
  const output = [];
  let inserted = 0;
  for (const line of lines) {
    const match = /^( *)- transferToAcd:\s*$/.exec(line);
    if (match) {
      output.push(...screenPopBlock(match[1].length, scriptName, inputs));
      inserted += 1;
    }
    output.push(line);
  }
  if (!inserted) throw new Error('--screen-pop-script needs a template with a transferToAcd action; add Set Screen Pop by hand before the transfer in this flow type.');
  return { text: output.join(eol), inserted };
}

function screenPopPlan(options, resolved) {
  if (!options['screen-pop-script']) return null;
  const mapped = screenPopInputMap(options);
  const scriptName = String(options['screen-pop-script']);
  if (!resolved) {
    return { script: scriptName, verified: false, inputs: [...mapped].map(([inputName, exp]) => ({ name: inputName, exp })) };
  }
  const known = new Set(resolved.inputs.map((input) => input.name));
  const unknown = [...mapped.keys()].filter((inputName) => !known.has(inputName));
  if (unknown.length) {
    const error = new Error(`"${scriptName}" has no input variable named ${unknown.join(', ')}; its inputs are ${resolved.inputs.map((input) => input.name).join(', ') || '(none)'}.`);
    error.problems = { screenPop: { unknownInputs: unknown } };
    throw error;
  }
  return {
    script: scriptName,
    scriptId: resolved.id,
    verified: true,
    inputs: resolved.inputs.map((input) => ({ name: input.name, type: input.type, exp: mapped.get(input.name) })),
  };
}

// --input-var / --output-var / --json-field / --input-contract replace the workflow template's variables and logic.
function workflowDeclarations(options, type) {
  const asked = ['input-var', 'output-var', 'json-field', 'input-contract', 'require-input'].filter((option) => options[option] !== undefined);
  if (!asked.length) return null;
  if (type !== 'workflow') throw new Error(`--${asked[0]} declares workflow inputs and outputs; it does not apply to ${type} flows.`);
  const contract = inputContractFrom(options);
  const typeOf = workflowIo.contractTypeOf(contract);
  return {
    contract,
    inputs: [...(contract?.required || []), ...listOption(options['input-var']).map((item) => workflowIo.parseDeclaration(item, '--input-var', typeOf))],
    outputs: listOption(options['output-var']).map((item) => workflowIo.parseDeclaration(item, '--output-var')),
    jsonFields: listOption(options['json-field']).map((item) => workflowIo.parseJsonField(item, '--json-field')),
    reserved: contract?.reserved || [],
  };
}

function writeScaffold(options, { type, info, entry, name, substitutions, plan }, verification, screenPop = null) {
  const declarations = workflowDeclarations(options, type);
  const template = fs.readFileSync(path.join(TEMPLATES_DIR, entry.file), 'utf8');
  const values = { flowName: name, division: options.division || 'Home', description: options.description || '', language: plan.defaultLanguage, ...substitutions };
  const substituted = applySubstitutions(template, values);
  const remaining = substitutionTokens(substituted.text);
  if (remaining.length) {
    const error = new Error(`Template ${entry.file} still needs: ${remaining.join(', ')}. Pass --sub <name>=<value> for each.`);
    error.problems = { required: remaining };
    throw error;
  }
  let text = info.languages === 'none' ? substituted.text : withSpeechSettings(substituted.text, plan);
  let popped = null;
  if (screenPop) {
    popped = withScreenPop(text, screenPop.script, screenPop.inputs);
    text = popped.text;
  }
  if (declarations) {
    const doc = parseYaml(text);
    doc[info.archyKey] = workflowIo.workflowFromDeclarations(doc[info.archyKey], declarations);
    text = `${generatedHeader('flow-scaffold', `workflow variables follow exports verified on ${workflowIo.WORKFLOW_IO_VERIFIED_ON}`)}${stringifyYaml(doc)}`;
  }
  const lint = lintFlowYaml(text, { expectType: type, namePrefix: options['name-prefix'], screenPopScript: screenPop?.script, inputContract: declarations?.contract || null });
  if (!lint.ok) throw lintFailure(lint);
  const written = writeOutputFile(requireOption(options, 'out'), text, { force: Boolean(options.force) });
  const unverified = !verification && speech.needsVerification(plan);
  const unmapped = screenPop ? screenPop.inputs.filter((input) => !input.exp).map((input) => input.name) : [];
  return {
    ok: true,
    dryRun: false,
    template: entry.file,
    keyEvidence: info.keyEvidence,
    file: written,
    screenPop: screenPop ? {
      script: screenPop.script,
      scriptId: screenPop.scriptId,
      verified: screenPop.verified,
      setScreenPopActions: popped.inserted,
      inputsMapped: screenPop.inputs.length - unmapped.length,
      inputsUnmapped: unmapped.length ? unmapped : undefined,
      note: screenPop.verified
        ? (unmapped.length ? 'Unmapped inputs are written as noValue and keep their script default; map them with --screen-pop-input <name>=<expression>.' : undefined)
        : 'The script was not checked against an org: scaffold again with --mcp-server/--expect-org to add every published input, or run flow-refs before flow-import.',
    } : undefined,
    speech: info.languages === 'none' ? undefined : {
      ...speech.speechSummary(plan),
      verified: verification ? true : !unverified,
      fallbacks: verification?.fallbacks?.length ? verification.fallbacks : undefined,
      warnings: verification?.warnings?.length ? verification.warnings : undefined,
    },
    lint: lintReport(lint),
    next: unverified
      ? `The TTS/STT engines and voices were not checked against an org. Scaffold again with --mcp-server/--expect-org (a missing default falls back to the platform default TTS), or run flow-refs on ${written.path} before flow-import.`
      : `Review and edit ${written.path}, then run flow-lint, flow-refs, and flow-import (dry-run first).`,
  };
}

// Engines and voices the user chose must exist; skill defaults the org lacks fall back to the platform default.
async function verifyScaffoldSpeech(spec, context, plan) {
  if (!speech.needsVerification(plan)) return { errors: [], fallbacks: [], warnings: [] };
  const result = await speech.verifySpeechPlan(plan, speechReaders(spec, context));
  if (result.errors.length) {
    const error = new Error(`The org does not have ${result.errors.map((item) => `${item.language}: ${item.reason}`).join(' ')} Ask the user to choose from problems.speech[].available, or drop the setting to use the platform default.`);
    error.problems = { speech: result.errors };
    throw error;
  }
  return result;
}

const OFFLINE_HANDLERS = {
  'flow-lint'(options) {
    const loaded = loadFlowYaml(options);
    const report = lintReport(loaded.lint, { references: true });
    return {
      ...report,
      ok: report.ok && !(options.strict && report.warnings.length),
      dryRun: false,
      file: loaded.file.resolved,
      bundle: loaded.bundle,
      substitutions: loaded.substitutions,
    };
  },

  'flow-resolve'(options) {
    const loaded = loadFlowYaml(options);
    const written = writeOutputFile(requireOption(options, 'out'), loaded.text, { force: Boolean(options.force) });
    return {
      ok: loaded.lint.ok,
      dryRun: false,
      file: written,
      bundled: Boolean(loaded.bundle),
      includedFiles: loaded.bundle ? loaded.bundle.files : [],
      includeRoot: loaded.bundle ? loaded.bundle.includeRoot : null,
      substitutions: loaded.substitutions,
      lint: lintReport(loaded.lint),
      next: loaded.bundle
        ? `Import ${written.path} with flow-import (dry-run first); it is the single file the import job needs.`
        : 'The flow has no ref/refArray includes; the output is the substituted flow unchanged.',
    };
  },

  'flow-scaffold'(options) {
    if (options.list) return { ok: true, dryRun: false, templatesDir: TEMPLATES_DIR, templates: templateCatalog() };
    const scaffold = prepareScaffold(options);
    return writeScaffold(options, scaffold, null, screenPopPlan(options, null));
  },

  'navigator-eval-flow'(options) {
    const loaded = loadFlowYaml(options);
    if (!loaded.lint.parsed) throw new Error('The flow YAML could not be parsed locally.');
    if (loaded.lint.flowType === 'digitalbot') throw new Error(DIGITAL_NAVIGATOR_REFUSED);
    if (loaded.lint.flowType !== 'bot') throw new Error(`Navigator belongs to bot flows; this file is ${loaded.lint.flowType ? `a ${loaded.lint.flowType}` : 'not a known'} flow.`);
    const doc = parseYaml(loaded.text);
    if (navigatorEval.isEvalFlow(doc)) throw new Error(`The file is already an evaluation copy (it declares ${navigatorEval.EVAL_VARIABLE}).`);
    const name = options['new-name'] ? String(options['new-name']) : undefined;
    const multiTurn = Boolean(options['multi-turn']);
    const copy = navigatorEval.evalFlow(doc, { name, multiTurn });
    if (options['name-prefix'] && !copy.name.startsWith(options['name-prefix'])) throw new Error(`The copy's name must start with "${options['name-prefix']}".`);
    if (loaded.lint.name && copy.name === loaded.lint.name) throw new Error('The evaluation copy needs a name of its own (--new-name), or importing it would overwrite the real flow.');
    const what = multiTurn
      ? `every Agentic Ask for Intent branch and anything-else answer appends its step to ${navigatorEval.EVAL_VARIABLE} ("${navigatorEval.SEQUENCE_SEPARATOR}" between steps); failure and timeout exit.`
      : `every Agentic Ask for Intent branch records its outcome in ${navigatorEval.EVAL_VARIABLE} and exits.`;
    const anythingElse = copy.anythingElse;
    const evalWarnings = multiTurn ? [
      !copy.gates && !anythingElse.loops ? 'The flow has no yes/no gate and no Agentic Anything Else, so only classifications are recorded.' : null,
      anythingElse.loops && !anythingElse.silence ? 'recognitionFailureEventHandling is not a task, so silence at the anything-else question is not recorded; the silence starter cannot pass.' : null,
    ].filter(Boolean) : [];
    const text = `${generatedHeader('navigator-eval-flow')}# Evaluation copy: ${what}\n${stringifyYaml(copy.doc)}`;
    const lint = lintFlowYaml(text, { expectType: 'bot', namePrefix: options['name-prefix'] });
    if (!lint.ok) throw lintFailure(lint);
    const written = writeOutputFile(requireOption(options, 'out'), text, { force: Boolean(options.force) });
    return {
      ok: true,
      dryRun: false,
      file: written,
      name: copy.name,
      multiTurn,
      askForIntentActions: copy.askForIntentActions,
      branchesInstrumented: copy.branches,
      gatesInstrumented: multiTurn ? copy.gates : undefined,
      anythingElseInstrumented: multiTurn && anythingElse.loops ? { loops: anythingElse.loops, silenceRecorded: anythingElse.silence } : undefined,
      replacedActions: copy.replacedActions,
      lint: lintReport(lint),
      warnings: evalWarnings.length ? evalWarnings : undefined,
      next: `flow-import --file ${written.path} (dry-run first) creates "${copy.name}" as its own flow; then navigator-eval --name "${copy.name}" --type bot --flow-file ${written.path} --test-set <set.json>${multiTurn ? ' (navigator-testset --multi-turn writes starter re-entry cases)' : ''}.`,
    };
  },

  'navigator-testset'(options) {
    const flowFile = readEvalFlowFile(requireOption(options, 'file'));
    const index = navigatorEval.classifierIndex(flowFile.doc);
    if (!index.intents.length) throw new Error('The flow has no classifier intents (settingsIntentClassifier) to test.');
    const classifier = { categories: index.categories.length, intents: index.intents.length };
    if (options['test-set']) {
      const validation = navigatorEval.validateTestSet(readObjectBody(options['test-set'], 'Test set'), index);
      return { ok: !validation.problems.length, dryRun: false, cases: validation.cases, classifier, problems: validation.problems, warnings: validation.warnings };
    }
    const flowName = String(flowFile.name || '').replace(/ \(eval\)$/, '');
    const skeleton = navigatorEval.testSetSkeleton(index, flowName, { multiTurn: Boolean(options['multi-turn']), reentry: navigatorEval.reentrySettings(flowFile.doc) });
    const written = writeOutputFile(requireOption(options, 'out'), `${JSON.stringify(skeleton, null, 2)}\n`, { force: Boolean(options.force) });
    return {
      ok: true,
      dryRun: false,
      file: written,
      classifier,
      cases: skeleton.cases.length,
      next: `Replace every <...> in ${written.path} with synthetic utterances and add paraphrases, then check it: navigator-testset --file <flow.yaml> --test-set ${written.path}.`,
    };
  },

  'navigator-eval-report'(options) {
    const { results, resolved } = readEvalResults(requireOption(options, 'results-file'));
    const index = results.index || null;
    const testSet = options['test-set'] ? readValidTestSet(options['test-set'], index) : null;
    const runs = testSet ? rejudgeRuns(results.runs, testSet, index) : results.runs;
    const score = navigatorEval.scoreRuns(runs);
    let comparison = null;
    let comparisonText = '';
    if (options.baseline) {
      const baseline = readEvalResults(options.baseline, 'Baseline results');
      const baselineRuns = testSet ? rejudgeRuns(baseline.results.runs, testSet, baseline.results.index || index) : baseline.results.runs;
      const warnings = comparisonWarnings(results, baseline.results);
      comparison = { baseline: baseline.resolved, warnings, ...navigatorEval.compareScores(score, navigatorEval.scoreRuns(baselineRuns), { runs, baselineRuns }) };
      comparisonText = `\n${navigatorEval.renderComparison(comparison, { baselineFile: baseline.resolved, baselineStartedAt: baseline.results.startedAt, warnings })}`;
    }
    const report = options.report
      ? writeOutputFile(options.report, `${navigatorEval.renderReport(score, reportMeta(results))}${comparisonText}`, { force: Boolean(options.force) })
      : null;
    return {
      ok: true,
      dryRun: false,
      results: resolved,
      target: results.target || null,
      language: results.language ?? null,
      rejudged: Boolean(testSet),
      report,
      ...compactScore(score),
      ...(comparison ? { comparison } : {}),
    };
  },

  'navigator-tune'(options) {
    const { results, resolved } = readEvalResults(requireOption(options, 'results-file'));
    const index = results.index || null;
    const runs = options['test-set'] ? rejudgeRuns(results.runs, readValidTestSet(options['test-set'], index), index) : results.runs;
    const score = navigatorEval.scoreRuns(runs);
    const runtime = options.file ? navigatorEval.classifierIndex(readEvalFlowFile(options.file).doc) : index;
    if (!runtime?.intents?.length) throw new Error('No classifier to read descriptions from: the results were run without --flow-file, so pass the flow with --file <flow.yaml>.');
    const descriptions = new Map();
    const remember = (category, intent, key, value) => {
      const label = `${category} / ${intent}`;
      descriptions.set(label, { ...(descriptions.get(label) || {}), [key]: value ?? null });
    };
    for (const item of runtime.intents) remember(item.category, item.intent, 'runtime', item.description);
    if (options['desired-out'] && !options.taxonomy) throw new Error('--desired-out needs --taxonomy <a gc-customer-intents export>.');
    const taxonomy = options.taxonomy ? readObjectBody(options.taxonomy, 'Taxonomy') : null;
    for (const category of Array.isArray(taxonomy?.categories) ? taxonomy.categories : []) {
      for (const intent of Array.isArray(category?.intents) ? category.intents : []) remember(category.name, intent?.name, 'org', intent?.description);
    }
    const plan = navigatorEval.tuningPlan(runs, score, { descriptions });
    plan.descriptionWarnings = lintEntries(runtime.intents.map((item) => ({
      kind: 'intent', label: `${item.category} / ${item.intent}`, name: item.intent, description: item.description, group: item.category,
    })), { navigator: true });
    let desired;
    if (options['desired-out']) {
      const subset = navigatorEval.tuningSubset(taxonomy, plan);
      desired = subset.intents
        ? { file: writeOutputFile(options['desired-out'], `${JSON.stringify(subset.desired, null, 2)}\n`, { force: Boolean(options.force) }), intents: subset.intents, unmatched: subset.unmatched, next: DESIRED_NEXT }
        : { file: null, intents: 0, unmatched: subset.unmatched, note: 'None of the intents to tune is in the taxonomy file, so no subset was written.' };
    }
    const report = options.out
      ? writeOutputFile(options.out, navigatorEval.renderTuning(plan, { ...reportMeta(results), resultsFile: resolved }), { force: Boolean(options.force) })
      : null;
    return {
      ok: true,
      dryRun: false,
      results: resolved,
      report,
      totals: { accuracy: score.totals.accuracy, classificationAccuracy: score.totals.classificationAccuracy, scored: score.totals.scored },
      summary: {
        confusions: plan.confusions.length,
        missed: plan.missed.length,
        falsePositives: plan.falsePositives.length,
        sessionProblems: plan.sessionProblems.length,
        reentryDivergences: plan.reentry?.failingRuns || 0,
        weakIntents: plan.weakIntents.length,
        descriptionWarnings: plan.descriptionWarnings.length,
      },
      ...plan,
      desired,
      next: TUNE_NEXT,
    };
  },

  'navigator-voice-checklist'(options) {
    const loaded = loadFlowYaml(options);
    if (!loaded.lint.parsed) throw new Error('The flow YAML could not be parsed locally.');
    if (loaded.lint.flowType !== 'bot') throw new Error(`Voice test calls are for Navigator bot flows; this file is ${loaded.lint.flowType ? `a ${loaded.lint.flowType}` : 'not a known'} flow.`);
    const doc = parseYaml(loaded.text);
    if (navigatorEval.isEvalFlow(doc)) throw new Error('This is an evaluation copy; write the checklist from the real flow.');
    if (!loaded.lint.navigator?.askForIntentActions) throw new Error('The flow has no Agentic Ask for Intent action, so there is no Navigator to call.');
    const testSet = options['test-set'] ? readObjectBody(options['test-set'], 'Test set') : null;
    const checklist = voiceChecklist(doc, { source: loaded.file.resolved, testSet });
    const written = writeOutputFile(requireOption(options, 'out'), `${checklist.markdown}\n`, { force: Boolean(options.force) });
    return {
      ok: true,
      dryRun: false,
      file: written,
      ...checklist.summary,
      next: `Make the calls in ${written.path} and fill in the Result column; route mistakes go into the test set for navigator-eval.`,
    };
  },

};

function readEvalResults(file, label = 'Evaluation results') {
  const loaded = readTextFile(file, label, 50 * 1024 * 1024);
  let results;
  try {
    results = JSON.parse(loaded.text);
  } catch {
    throw new Error(`${label} are not valid JSON: ${loaded.resolved}`);
  }
  if (results?.kind !== navigatorEval.RESULTS_KIND || !Array.isArray(results.runs)) {
    throw new Error(label === 'Evaluation results' ? 'The file is not a navigator-eval results file.' : `${loaded.resolved} is not a navigator-eval results file.`);
  }
  return { results, resolved: loaded.resolved };
}

function readValidTestSet(file, index) {
  const testSet = readObjectBody(file, 'Test set');
  const validation = navigatorEval.validateTestSet(testSet, index);
  if (validation.problems.length) {
    const error = new Error(`The test set has ${validation.problems.length} problem(s).`);
    error.problems = { testSet: validation.problems };
    throw error;
  }
  return testSet;
}

function rejudgeRuns(runs, testSet, index) {
  const byId = new Map(testSet.cases.map((testCase) => [testCase.id, testCase]));
  return runs.filter((run) => byId.has(run.caseId)).map((run) => ({ ...navigatorEval.buildRun(byId.get(run.caseId), run.repeat, run.observed, index), transcript: run.transcript }));
}

function reportMeta(results) {
  return { flowName: results.flow?.name, testSetName: results.testSet?.name, repeats: results.repeats, startedAt: results.startedAt, target: results.target, language: results.language };
}

function comparisonWarnings(current, baseline) {
  const warnings = [];
  if (current.target?.org?.id && baseline.target?.org?.id && current.target.org.id !== baseline.target.org.id) warnings.push('The two runs come from different orgs.');
  if ((current.testSet?.name ?? null) !== (baseline.testSet?.name ?? null)) warnings.push('The two runs used differently named test sets; compare runs of the same set.');
  if ((current.language ?? null) !== (baseline.language ?? null)) warnings.push('The two runs used different languages.');
  if ((current.flow?.name ?? null) !== (baseline.flow?.name ?? null)) warnings.push('The two runs evaluated differently named flows.');
  return warnings;
}

const NAVIGATOR_FLAG_NOTE = 'Whether Navigator is enabled for the org is not visible through the public API; a flow-import with navigatorVirtualAgentEnabled tells (Archy 2.44.0 reports "Navigator Flows are not enabled in your Org" when it is not).';
const NAVIGATOR_PREFLIGHT_STEPS = Object.freeze([
  { step: 'Read the taxonomy (navigator-intents, navigator-scaffold)', operations: ['getIntentsCategories', 'getIntentsCustomerintents'] },
  { step: 'Bind short-term memory (navigator-scaffold --memory-schema)', operations: ['getConversationsCustomattributesSchemas'] },
  { step: 'Route to agentic virtual agents (--route <intent>=<agent>)', operations: ['getAgenticVirtualagents'] },
  { step: 'Route to queues with a screen pop (--route <intent>=queue:<name>, --screen-pop-script)', operations: ['getRoutingQueues', 'getScripts', 'getScriptsPublishedScriptId', 'getScriptsPublishedScriptIdVariables'] },
  { step: 'Check Call Guide targets (flow-refs)', operations: ['getGuides'] },
  { step: 'Import and publish (flow-import)', operations: COMMAND_OPERATIONS['flow-import'] },
  { step: 'Evaluate (navigator-eval, botflow-session)', operations: COMMAND_OPERATIONS['navigator-eval'] },
]);
const TUNE_NEXT = 'For quick iterations, tune the runtime descriptions in the flow YAML (navigator-intents keeps them on re-sync); for lasting changes, edit the org descriptions with gc-customer-intents (--desired-out writes the subset to edit) and re-sync with navigator-intents --file (add --reset-descriptions when the flow had tuned ones). Then make a new evaluation copy, import it, rerun navigator-eval with the same test set, and compare: navigator-eval-report --results-file <new.json> --baseline <old.json>.';
const DESIRED_NEXT = 'Edit only the descriptions in this file, then with gc-customer-intents: validate --file <file> --strict, plan --file <file>, and apply --file <file> --confirm-apply once the plan shows description patches only. Never pass --prune: the file holds only the intents to tune, so pruning would delete the rest of the taxonomy.';

function flowDiffOffline(options) {
  const loaded = loadFlowYaml(options);
  const other = readTextFile(options.against, 'Comparison YAML', MAX_YAML_BYTES);
  const diff = diffDocuments(parseYaml(other.text), parseYaml(loaded.text));
  return { ok: true, dryRun: false, from: other.resolved, to: loaded.file.resolved, ...diff };
}

// ---- Navigator ----------------------------------------------------------------------

const FLOW_VARIABLE = /^Flow\.[A-Za-z_][A-Za-z0-9_]{0,99}$/;
const DIGITAL_NAVIGATOR_REFUSED = `Archy refuses Navigator mode and the short-term memory binding in digital bot flows (verified ${NAVIGATOR_VERIFIED_ON}: "Navigator is only supported in bot flows"). Build the front door as a bot flow; a digital bot can read the memory record with getConversationAttribute (see references/FLOW_AUTHORING.md).`;

async function readTaxonomy(spec, context) {
  const categories = (await fetchAllPages(spec, context, 'getIntentsCategories', {})).entities;
  const intents = (await fetchAllPages(spec, context, 'getIntentsCustomerintents', {})).entities;
  return { categories, intents };
}

function selectionFrom(options, taxonomy, existingDoc = null) {
  const categoryRefs = navigator.asList(options['intent-category']);
  const intentRefs = navigator.asList(options.intent);
  const all = Boolean(options['all-categories']);
  if (!categoryRefs.length && !intentRefs.length && !all && existingDoc) {
    // Refresh: the same org intents the flow already links, with current names and descriptions.
    const known = new Set(taxonomy.intents.map((intent) => intent.id));
    const linked = navigator.linkedIds(existingDoc).intents.filter((id) => known.has(id));
    if (!linked.length) throw new Error(`The flow links no customer intent that still exists in the org. ${navigator.SELECTION_HELP}`);
    return { selection: navigator.selectTaxonomy(taxonomy.categories, taxonomy.intents, { intentRefs: linked }), mode: 'refresh' };
  }
  return { selection: navigator.selectTaxonomy(taxonomy.categories, taxonomy.intents, { categoryRefs, intentRefs, all }), mode: 'select' };
}

function selectionSummary(selection) {
  return selection.map(({ category, intents }) => ({ category: category.name, id: category.id, intents: intents.length }));
}

const PARTIAL_CATEGORY_NOTE = 'Navigator words its disambiguation question and its silence and no-match reprompts from the category description, so callers can be offered needs this flow does not handle (verified 2026-11-11: a reprompt offered pension help from a category where only two intents were selected). Rewrite each listed category\'s description in the flow YAML (the category entry in settingsIntentClassifier, not source.description) so it covers only the selected intents; navigator-intents keeps descriptions tuned in the flow.';

function partialCategories(selection, taxonomy) {
  const partial = selection
    .map(({ category, intents }) => ({ category: category.name, selected: intents.length, inOrg: taxonomy.intents.filter((intent) => intent.category?.id === category.id).length }))
    .filter((item) => item.selected < item.inOrg);
  return partial.length ? { categories: partial, note: PARTIAL_CATEGORY_NOTE } : undefined;
}

async function resolveMemorySchema(spec, context, options) {
  const ref = String(options['memory-schema']).trim();
  const schemas = (await fetchAllPages(spec, context, 'getConversationsCustomattributesSchemas', {})).entities;
  const title = (item) => String(item?.jsonSchema?.title || '');
  const match = schemas.find((item) => item.id === ref) || schemas.find((item) => title(item) === ref)
    || schemas.find((item) => title(item).toLowerCase() === ref.toLowerCase());
  if (!match) throw new Error(`No conversation schema is titled "${ref.slice(0, 100)}"; create it with gc-conversation-schemas first (short-term memory consumes an existing schema).`);
  if (match.enabled === false) throw new Error(`Conversation schema "${title(match)}" is disabled; enable it with gc-conversation-schemas first.`);
  const recordId = String(options['record-id'] || 'Session.ConversationId').trim();
  if (!recordId || recordId.length > 500 || /[\r\n]/.test(recordId)) throw new Error('--record-id must be a one-line Architect expression (for example Session.ConversationId).');
  const divisions = options['memory-divisions'] ? String(options['memory-divisions']).trim() : null;
  return { schema: title(match), id: match.id, version: match.version, recordId, divisions };
}

// --route "<intent>=<target>": an agentic virtual agent (bare name or ava:), a
// queue (queue:, transfer task) or an exit code (exit:, Flow.NavigatorRoute).
async function resolveRoutes(spec, context, options, selection) {
  const routes = [];
  const report = [];
  const routed = new Set();
  const intents = selection.flatMap((item) => item.intents);
  for (const pair of navigator.asList(options.route)) {
    const route = navigator.parseRoute(pair);
    const intent = navigator.matchOne(intents, route.intentRef, 'selected customer intent');
    if (routed.has(intent.id)) throw new Error(`--route gives "${intent.name}" more than one target.`);
    routed.add(intent.id);
    if (route.kind === 'ava') {
      const agents = await findByName(spec, context, 'getAgenticVirtualagents', route.value);
      if (agents.length !== 1) throw new Error(agents.length ? `${agents.length} agentic virtual agents are named "${route.value}".` : `No agentic virtual agent is named "${route.value}".`);
      if (agents[0].status !== 'Published') throw new Error(`Agentic virtual agent "${agents[0].name}" is ${agents[0].status || 'not published'}; Call Agentic Virtual Agent uses its latest published version, so publish it first.`);
      routes.push({ intentId: intent.id, kind: 'ava', value: agents[0].name });
      report.push({ intent: intent.name, virtualAgent: agents[0].name, virtualAgentId: agents[0].id });
    } else if (route.kind === 'queue') {
      const queues = await findByName(spec, context, 'getRoutingQueues', route.value);
      if (queues.length !== 1) throw new Error(queues.length ? `${queues.length} queues are named "${route.value}".` : `No queue is named "${route.value}".`);
      routes.push({ intentId: intent.id, kind: 'queue', value: queues[0].name });
      report.push({ intent: intent.name, queue: queues[0].name, queueId: queues[0].id });
    } else {
      routes.push({ intentId: intent.id, kind: 'exit', value: route.value });
      report.push({ intent: intent.name, exit: route.value, variable: navigator.ROUTE_VARIABLE });
    }
  }
  return { routes, report };
}

/**
 * Drive one bot session. Steps are customer texts or { event: NoInput|NoMatch }.
 * A NoOp next action means the bot is still working (Navigator, virtual agents),
 * so NoOp turns are sent until it waits or ends. closeWith ({ text, input, after })
 * answers once more when the bot still waits after the last step and, when after
 * lists questions, has just asked one of them. With
 * disconnectWhenWaiting, a session still waiting after that is ended with
 * UserDisconnect.
 */
async function runBotConversation(spec, context, sessionId, steps, { disconnectWhenWaiting = false, closeWith = null } = {}) {
  const transcript = [];
  let previous = null;
  const textOf = (turn) => (turn?.prompts?.textPrompts?.segments || []).map((segment) => segment.text).filter(Boolean);
  const sendTurn = async (turnBody) => {
    const request = validateAndBuild(spec, 'postTextbotsBotflowsSessionTurns', { pathParams: { sessionId }, body: { ...(previous ? { previousTurn: previous } : {}), ...turnBody } });
    const started = Date.now();
    const turn = await sendPlanned(context, request);
    return { turn, ms: Date.now() - started };
  };
  const record = (input, { turn, ms }) => {
    transcript.push({
      input,
      prompts: textOf(turn),
      nextActionType: turn?.nextActionType || null,
      exit: turn?.nextActionExit ? summarize(turn.nextActionExit, ['reason', 'reasonExtendedInfo', 'activeIntent', 'flowOutcomes', 'outputData']) : undefined,
      disconnect: turn?.nextActionDisconnect ? summarize(turn.nextActionDisconnect, ['reason', 'reasonExtendedInfo', 'flowOutcomes']) : undefined,
      ms,
    });
    previous = turn?.id ? { id: turn.id } : previous;
  };
  const ended = () => ['Disconnect', 'Exit'].includes(transcript[transcript.length - 1]?.nextActionType);
  const working = () => transcript[transcript.length - 1]?.nextActionType === 'NoOp';
  // Agent chains (virtual agent -> flow -> virtual agent) can stay NoOp for many seconds, so polling is time-bound, not count-bound.
  const settle = async () => {
    const started = Date.now();
    for (let count = 0; count < MAX_NOOP_TURNS && working() && Date.now() - started < NOOP_SETTLE_MS; count += 1) {
      if (count >= NOOP_FAST_TURNS) await new Promise((resolve) => setTimeout(resolve, NOOP_POLL_MS));
      record(null, await sendTurn({ inputEventType: 'NoOp' }));
    }
  };
  record(null, await sendTurn({ inputEventType: 'NoOp' }));
  await settle();
  let stillWorking = false;
  for (const step of steps) {
    if (ended()) break;
    if (working()) {
      stillWorking = true;
      break;
    }
    if (typeof step === 'string') {
      record(step, await sendTurn({ inputEventType: 'UserInput', inputEventUserInput: { mode: 'Text', alternatives: [{ transcript: { text: step } }] } }));
    } else {
      record(`[${step.event}]`, await sendTurn({ inputEventType: step.event }));
    }
    await settle();
  }
  const promptsSinceInput = () => {
    const texts = [];
    for (let position = transcript.length - 1; position >= 0; position -= 1) {
      texts.push(...transcript[position].prompts);
      if (transcript[position].input !== null) break;
    }
    return texts;
  };
  const asked = (questions) => !questions?.length || promptsSinceInput().some((text) => questions.some((question) => text.includes(question)));
  if (closeWith && !stillWorking && !ended() && !working() && asked(closeWith.after)) {
    record(closeWith.input, await sendTurn({ inputEventType: 'UserInput', inputEventUserInput: { mode: 'Text', alternatives: [{ transcript: { text: closeWith.text } }] } }));
    await settle();
  }
  if (disconnectWhenWaiting && !ended()) {
    try {
      await sendTurn({ inputEventType: 'UserDisconnect' });
    } catch {
      // The session expires on its own; a failed hang-up does not change the observation.
    }
  }
  return { transcript, stillWorking };
}

const SESSION_EVENT_STEPS = Object.freeze({ '[NoInput]': 'NoInput', '[NoMatch]': 'NoMatch' });

/** A --say value: customer text, or [NoInput] / [NoMatch] to send that event (silence, noise). */
function sessionStep(text) {
  return SESSION_EVENT_STEPS[text.trim()] ? { event: SESSION_EVENT_STEPS[text.trim()] } : text;
}

function readEvalFlowFile(file) {
  const loaded = readTextFile(file, 'Flow YAML', MAX_YAML_BYTES);
  const doc = parseYaml(loaded.text);
  const rootKey = Object.keys(doc || {})[0];
  return { doc, name: doc?.[rootKey]?.name || null, instrumented: navigatorEval.isEvalFlow(doc) };
}

function parseFraction(value, name) {
  const number = Number(String(value).trim().replace(/%$/, '')) / (String(value).trim().endsWith('%') ? 100 : 1);
  if (!Number.isFinite(number) || number < 0 || number > 1) throw new Error(`${name} must be a fraction from 0 to 1 (or a percentage such as 90%).`);
  return number;
}

function compactScore(score) {
  return {
    throttling: score.throttling,
    totals: score.totals,
    perIntent: score.perIntent,
    clarification: score.clarification,
    ...(score.reentry ? { reentry: score.reentry } : {}),
    outcomes: score.outcomes,
    latencyMs: score.latencyMs,
    classificationSource: score.classificationSource,
    failures: score.failures.slice(0, 10),
    moreFailures: Math.max(0, score.failures.length - 10),
  };
}

const REENTRY_SUMMARY = {
  aae: 'Greeting > Agentic Anything Else loop (Agentic Ask for Intent, need counter) > goodbye; silence after a served need says goodbye from the fallback task',
  gate: 'Greeting > Navigator task (Agentic Ask for Intent) > "Anything else?" yes/no: yes re-enters Navigator, no or silence says goodbye',
  none: 'Greeting > Agentic Ask for Intent > goodbye',
};
const AAE_NOTE = 'Agentic Anything Else speaks its own "Is there anything else I can help you with today?" after each need, so --anything-else is not used. "Yes, <request>" routes straight away; a request the caller made inside an agent is not carried over. Write each agent to end its outcome with a statement and to end silently on thanks (see "Agentic Anything Else" in references/FLOW_AUTHORING.md). It published on 2026-11-11; on 2026-10-15 it failed to publish in one org, so if publish fails, check that the org has it and fall back to --reentry gate.';
const ROUTE_EXIT_NOTE = `Exit routes end the bot flow with the output ${navigator.ROUTE_VARIABLE} set to their code ("fallback" when Navigator could not route; unset after goodbye). In the calling inbound call flow, bind that output in Call Bot Flow and branch on it (Switch or Decision), for example to transfer or to call another flow.`;

function generatedHeader(command, evidence = `Navigator layouts follow exports verified on ${NAVIGATOR_VERIFIED_ON}`) {
  return `# Generated by gc-architect ${command} on ${new Date().toISOString().slice(0, 10)}; ${evidence}.\n`;
}

// ---- networked handlers --------------------------------------------------------------

const HANDLERS = {
  async 'navigator-intents'({ spec, context, options }) {
    const out = requireOption(options, 'out');
    const taxonomy = await readTaxonomy(spec, context);
    if (options.file) {
      const loaded = loadFlowYaml(options);
      if (!loaded.lint.parsed) throw new Error('The flow YAML could not be parsed locally.');
      const doc = parseYaml(loaded.text);
      const type = loaded.lint.flowType;
      if (type === 'digitalbot') throw new Error(DIGITAL_NAVIGATOR_REFUSED);
      if (type !== 'bot') throw new Error(`Navigator belongs to bot flows; this file is ${type ? `a ${type}` : 'not a known'} flow.`);
      const { selection, mode } = selectionFrom(options, taxonomy, doc);
      const synced = navigator.syncFlow(doc, selection, { resetDescriptions: Boolean(options['reset-descriptions']) });
      if (synced.droppedBranches.length && !options['allow-drop']) {
        const error = new Error(`${synced.droppedBranches.length} Agentic Ask for Intent branch(es) with actions would be dropped because their intents left the selection; keep them in the selection or pass --allow-drop.`);
        error.problems = { droppedBranches: synced.droppedBranches.slice(0, 50) };
        throw error;
      }
      const text = `${generatedHeader('navigator-intents')}${stringifyYaml(synced.doc)}`;
      const lint = lintFlowYaml(text, lintOptions(options));
      const written = writeOutputFile(out, text, { force: Boolean(options.force) });
      return {
        ok: lint.ok,
        dryRun: false,
        mode,
        source: loaded.file.resolved,
        file: written,
        selection: selectionSummary(selection),
        partialCategories: partialCategories(selection, taxonomy),
        changes: synced.changes,
        descriptions: {
          keptOverrides: synced.descriptions.keptOverrides,
          updatedFromOrg: synced.descriptions.updatedFromOrg,
          note: options['reset-descriptions']
            ? 'Every runtime description was reset to its org customer intent description.'
            : 'Runtime descriptions tuned in the flow (different from source.description) were kept; --reset-descriptions replaces them with the org descriptions.',
        },
        askForIntentActions: synced.askForIntentActions,
        droppedBranches: synced.droppedBranches,
        lint: lintReport(lint),
        next: synced.askForIntentActions
          ? `Review ${written.path} (flow-diff --file ${written.path} --against ${loaded.file.resolved}), then flow-refs and flow-import (dry-run first).`
          : `The classifier is in place but the flow has no agenticAskForIntent action yet; add one (navigator-intents without --file writes a snippet), then flow-lint.`,
      };
    }
    const { selection } = selectionFrom(options, taxonomy);
    const classifier = navigator.buildClassifier(selection);
    const { outputs } = navigator.buildAskOutputs(classifier);
    const snippet = { settingsIntentClassifier: { ...classifier, version: navigator.CLASSIFIER_VERSION }, agenticAskForIntent: { name: 'Agentic Ask for Intent', outputs } };
    const text = `${generatedHeader('navigator-intents')}# Paste settingsIntentClassifier at flow level (next to settingsBotFlow) and the agenticAskForIntent\n# action into a bot's actions list; set settingsBotFlow.navigatorVirtualAgentEnabled: true.\n${stringifyYaml(snippet)}`;
    const written = writeOutputFile(out, text, { force: Boolean(options.force) });
    return {
      ok: true,
      dryRun: false,
      mode: 'snippet',
      file: written,
      selection: selectionSummary(selection),
      intents: selection.reduce((total, item) => total + item.intents.length, 0),
      next: 'To update an existing flow in one step instead, pass --file <flow.yaml>; for a new flow use navigator-scaffold.',
    };
  },

  async 'flow-scaffold'({ spec, context, options }) {
    const scaffold = prepareScaffold(options);
    const verification = await verifyScaffoldSpeech(spec, context, scaffold.plan);
    const resolved = options['screen-pop-script'] ? await resolveScreenPopScript(spec, context, options) : null;
    return writeScaffold(options, scaffold, verification, screenPopPlan(options, resolved));
  },

  async 'navigator-scaffold'({ spec, context, options }) {
    const type = parseEnum(options.type || 'bot', '--type', ['bot', 'digitalbot']);
    if (type === 'digitalbot') throw new Error(DIGITAL_NAVIGATOR_REFUSED);
    const plan = speech.speechPlan(type, options);
    const name = String(requireOption(options, 'name'));
    const out = requireOption(options, 'out');
    if (options['name-prefix'] && !name.startsWith(options['name-prefix'])) throw new Error(`--name must start with "${options['name-prefix']}".`);
    const memoryRead = options['memory-read'] ? String(options['memory-read']) : null;
    if (memoryRead && !options['memory-schema']) throw new Error('--memory-read needs --memory-schema (the variable is typed for that schema).');
    if (memoryRead && !FLOW_VARIABLE.test(memoryRead)) throw new Error('--memory-read must be a Flow.<name> variable.');
    const entry = templateCatalog().find((item) => item.type === type);
    if (!entry) throw new Error(`No ${type} template to build on.`);
    const taxonomy = await readTaxonomy(spec, context);
    const { selection } = selectionFrom(options, taxonomy);
    const memory = options['memory-schema'] ? await resolveMemorySchema(spec, context, options) : null;
    const { routes, report } = await resolveRoutes(spec, context, options, selection);
    if (options['screen-pop-script'] && !routes.some((route) => route.kind === 'queue')) {
      throw new Error('--screen-pop-script needs at least one queue: route; Set Screen Pop goes before each Transfer to ACD.');
    }
    const screenPop = options['screen-pop-script'] ? screenPopPlan(options, await resolveScreenPopScript(spec, context, options)) : null;
    const classifier = navigator.buildClassifier(selection);
    const verification = await verifyScaffoldSpeech(spec, context, plan);
    const language = plan.defaultLanguage;
    const template = fs.readFileSync(path.join(TEMPLATES_DIR, entry.file), 'utf8');
    const values = {
      flowName: name,
      division: options.division || 'Home',
      description: options.description || 'Navigator front door: Agentic Ask for Intent over the org customer intents.',
      language,
      queueName: 'Navigator scaffold placeholder',
    };
    const base = speech.applySpeechPlan(parseYaml(applySubstitutions(template, values).text), plan);
    const reentry = parseEnum(options.reentry || navigator.DEFAULT_REENTRY, '--reentry', navigator.REENTRY_LAYOUTS);
    const messages = {
      greeting: options.greeting,
      anythingElse: options['anything-else'],
      goodbye: options.goodbye,
      fallback: options['fallback-message'],
    };
    const built = navigator.buildRoutes(Object.keys(base)[0], routes, { transfer: options['transfer-message'], transferFailure: options['transfer-failure-message'] });
    const { outputs } = navigator.buildAskOutputs(classifier, { routes: built.branches });
    const doc = navigator.navigatorFlow(base, {
      type, language, classifier, outputs, memory, memoryRead, reentry, messages,
      routeTasks: built.tasks, routeVariables: built.variables, exitRoutes: built.exits,
    });
    let text = `${generatedHeader('navigator-scaffold')}${stringifyYaml(doc)}`;
    const popped = screenPop ? withScreenPop(text, screenPop.script, screenPop.inputs) : null;
    if (popped) text = popped.text;
    const lint = lintFlowYaml(text, { expectType: type, namePrefix: options['name-prefix'], screenPopScript: screenPop?.script });
    if (!lint.ok) throw lintFailure(lint);
    const written = writeOutputFile(out, text, { force: Boolean(options.force) });
    return {
      ok: true,
      dryRun: false,
      type,
      file: written,
      selection: selectionSummary(selection),
      partialCategories: partialCategories(selection, taxonomy),
      memory: memory ? { schema: memory.schema, schemaId: memory.id, schemaVersion: memory.version, recordId: memory.recordId, divisions: memory.divisions || 'lit []', readInto: memoryRead } : null,
      routes: report,
      exitRoutes: built.exits ? ROUTE_EXIT_NOTE : undefined,
      screenPop: screenPop ? { script: screenPop.script, scriptId: screenPop.scriptId, setScreenPopActions: popped.inserted, inputs: screenPop.inputs.map((input) => input.name) } : undefined,
      layout: {
        reentry,
        steps: REENTRY_SUMMARY[reentry],
        note: reentry === 'aae' ? AAE_NOTE : undefined,
      },
      speech: { ...speech.speechSummary(plan), verified: true, fallbacks: verification.fallbacks.length ? verification.fallbacks : undefined },
      lint: lintReport(lint),
      next: `Review ${written.path}, then flow-refs --file ${written.path} and flow-import (dry-run first). Test direct routing, disambiguation, fallback and re-entry (yes, no, silence, yes plus a new request) with navigator-eval (add --multi-turn to navigator-eval-flow for re-entry), then a real call: navigator-voice-checklist --file ${written.path} writes the script.`,
    };
  },

  async whoami({ context, options }) {
    const { org, region, credentialSource } = context.identity;
    const via = credentialSource === '<environment>' ? 'credentials from the environment' : `the AVA harness entry "${credentialSource}"`;
    const flags = [options['mcp-server'] ? `--mcp-server "${options['mcp-server']}"` : null, `--expect-org ${org.id}`].filter(Boolean).join(' ');
    return {
      ok: true,
      dryRun: false,
      ...context.identity,
      confirmation: `You are connected to the Genesys Cloud org "${org.name}" (org ID ${org.id}, region ${region}) through ${via}. Do you want to proceed with this org?`,
      next: `Ask the user this confirmation question before doing anything else. Once they confirm, add ${flags} to every later command.`,
    };
  },

  async inventory({ spec, context }) {
    const total = async (operationId, query = {}) => {
      const read = await tryRead(spec, context, operationId, { query: { ...query, pageSize: 1 } });
      return read.ok ? read.body?.total ?? (read.body?.entities || []).length : { error: `HTTP ${read.status}` };
    };
    const flows = {};
    for (const item of FLOW_TYPES) {
      flows[item.type] = item.apiStatus === 'managed' ? await total('getFlows', { type: [item.type] }) : { notListable: item.notes };
    }
    const build = await tryRead(spec, context, 'getArchitectDependencytrackingBuild');
    return {
      ok: true,
      dryRun: false,
      org: context.identity.org,
      flows,
      datatables: await total('getFlowsDatatables'),
      prompts: await total('getArchitectPrompts'),
      schedules: await total('getArchitectSchedules'),
      scheduleGroups: await total('getArchitectSchedulegroups'),
      callRoutes: await total('getArchitectIvrs'),
      emergencyGroups: await total('getArchitectEmergencygroups'),
      grammars: await total('getArchitectGrammars'),
      milestones: await total('getFlowsMilestones'),
      outcomes: await total('getFlowsOutcomes'),
      dependencyTracking: build.ok ? summarize(build.body, ['status', 'dateStarted', 'dateCompleted']) : { error: `HTTP ${build.status}` },
    };
  },

  async 'flow-types'({ spec, context }) {
    const probe = [];
    for (const item of FLOW_TYPES) {
      const read = await tryRead(spec, context, 'getFlows', { query: { type: [item.type], pageSize: 1 } });
      probe.push({
        type: item.type,
        archyKey: item.archyKey,
        keyEvidence: item.keyEvidence,
        accepted: read.ok,
        total: read.ok ? read.body?.total ?? null : null,
        httpStatus: read.ok ? 200 : read.status,
        message: read.ok ? undefined : read.message,
      });
    }
    return { ok: true, dryRun: false, org: context.identity.org, probe };
  },

  async lookup({ spec, context, options }) {
    const kind = String(requireOption(options, 'kind')).toLowerCase();
    let lookup = LOOKUPS[kind] ? { key: kind, ...LOOKUPS[kind] } : null;
    if (!lookup) {
      const resource = findResource(kind);
      lookup = {
        key: resource.key,
        list: resource.list,
        get: resource.get,
        idParam: resource.idParam,
        idPattern: resource.idPattern,
        nameParam: resource.list && queryParameterNames(spec, resource.list).includes('name') ? 'name' : null,
        parent: resource.parent,
        singleton: resource.singleton,
        summaryFields: resource.summaryFields,
        listQuery: resource.listQuery,
      };
    }
    const pathParams = {};
    if (lookup.parent) pathParams[lookup.parent.param] = requireId(requireOption(options, lookup.parent.option), `--${lookup.parent.option}`);
    const done = (payload) => ({ ok: true, dryRun: false, kind: lookup.key, ...payload });
    if (lookup.singleton) {
      const body = await readOperation(spec, context, lookup.get, { pathParams });
      return done({ entity: sanitizedValue(summarize(body, lookup.summaryFields), secretsOf(context)) });
    }
    const usageQuery = options['include-usage'] && ['intent-category', 'customer-intent'].includes(lookup.key) ? { includeUsage: true } : {};
    if (options.id) {
      if (!lookup.get) throw new Error(`lookup --kind ${lookup.key} does not support --id; list and filter instead.`);
      const body = await readOperation(spec, context, lookup.get, { pathParams: { ...pathParams, [lookup.idParam]: requireId(options.id, '--id', lookup.idPattern) }, query: usageQuery });
      return done({ entity: sanitizedValue(summarize(body, lookup.summaryFields), secretsOf(context)) });
    }
    if (options.email) {
      if (!lookup.search) throw new Error(`lookup --kind ${lookup.key} does not support --email.`);
      const body = await readOperation(spec, context, lookup.search, { body: { query: [{ type: 'EXACT', fields: ['email'], value: String(options.email) }], pageSize: 25 } });
      return done({ count: (body?.results || []).length, entities: sanitizedValue((body?.results || []).map((item) => summarize(item, lookup.summaryFields)), secretsOf(context)) });
    }
    if (lookup.query) {
      if (!options.name) throw new Error(`lookup --kind ${lookup.key} needs --name <text> (or --id).`);
      const filters = [{ name: 'name', type: 'String', operator: options.exact ? 'EQ' : 'CONTAINS', values: [String(options.name)] }];
      const body = await readOperation(spec, context, lookup.query, { body: { filters, pageSize: 100 } });
      return done({ count: (body?.entities || []).length, entities: sanitizedValue((body?.entities || []).map((item) => summarize(item, lookup.summaryFields)), secretsOf(context)) });
    }
    if (!lookup.list) throw new Error(`lookup --kind ${lookup.key} needs --id.`);
    const query = { ...engine.defaultsFor(spec, lookup.list, lookup.listQuery), ...parsePairs(options.query, '--query') };
    const names = new Set(queryParameterNames(spec, lookup.list));
    for (const required of lookup.listRequires || []) query[required.param] = requireId(requireOption(options, required.option), `--${required.option}`);
    if (options.name && lookup.nameParam) query[lookup.nameParam] = nameFilterValue(spec, lookup.list, lookup.nameParam, options.name, options.exact);
    if (options.category && lookup.categoryParam) query[lookup.categoryParam] = lookup.categoryIsId ? requireId(options.category, '--category') : String(options.category);
    if (options['phone-number'] && lookup.filterParam) query[lookup.filterParam] = String(options['phone-number']);
    if (options.type && names.has('type')) query.type = parseList(options.type, '--type').map((item) => item.toLowerCase());
    const { entities, meta } = await listEntities(spec, context, lookup.list, { pathParams, query }, options);
    let filtered = entities;
    const nameOf = (item) => String((lookup.nameField ? getPath(item, lookup.nameField) : item.name) || '').toLowerCase();
    if (options.name && !lookup.nameParam) {
      const needle = String(options.name).toLowerCase();
      filtered = filtered.filter((item) => nameOf(item).includes(needle));
    }
    if (options.exact && options.name) filtered = filtered.filter((item) => nameOf(item) === String(options.name).toLowerCase());
    return done({ ...meta, count: filtered.length, entities: sanitizedValue(filtered.map((item) => summarize(item, lookup.summaryFields)), secretsOf(context)) });
  },

  async divisionviews({ spec, context, options, resource }) {
    if (options.id) {
      const operationId = requireOperation(resource, 'divisionView');
      const record = await readOperation(spec, context, operationId, { pathParams: { [resource.idParam]: requireId(options.id, '--id') }, query: engine.commonQuery(spec, operationId, options) });
      return { ok: true, dryRun: false, resource: resource.key, operationId, summary: sanitizedValue(summarize(record, resource.summaryFields), secretsOf(context)) };
    }
    return commandList(spec, context, resource, options, requireOperation(resource, 'divisionViews'));
  },

  async 'flow-lookup'({ spec, context, options }) {
    const ids = parseList(requireOption(options, 'ids'), '--ids').map((id) => requireId(id, '--ids'));
    if (ids.length > 100) throw new Error('--ids takes at most 100 ids per call.');
    const body = await readOperation(spec, context, 'getFlowsLookup', { query: { id: ids, pageSize: 100 } });
    const found = body?.entities || [];
    const foundIds = new Set(found.map((flow) => flow.id));
    // Deleting a flow is a soft delete: lookups keep returning it with deleted: true.
    const deleted = found.filter((flow) => flow.deleted).map((flow) => flow.id);
    return { ok: true, dryRun: false, count: found.length - deleted.length, notFound: ids.filter((id) => !foundIds.has(id)), deleted, entities: found.map(flowSummary) };
  },

  async 'flow-status'({ spec, context, options }) {
    const flow = await resolveFlow(spec, context, options);
    const versions = await tryRead(spec, context, 'getFlowVersions', { pathParams: { flowId: flow.id }, query: { pageSize: 10 } });
    return {
      ok: true,
      dryRun: false,
      flow: flowSummary(flow),
      locked: Boolean(flow.lockedUser || flow.lockedClient),
      lockedBy: flow.lockedUser || flow.lockedClient ? { userId: flow.lockedUser?.id || null, userName: flow.lockedUser?.name || null, clientId: flow.lockedClient?.id || null } : null,
      currentOperation: flow.currentOperation ? summarize(flow.currentOperation, ['id', 'actionName', 'actionStatus', 'complete', 'errorMessage', 'errorCode']) : null,
      versions: versions.ok
        ? { total: versions.body?.total ?? null, entities: (versions.body?.entities || []).map((item) => summarize(item, ['id', 'type', 'commitVersion', 'configurationVersion', 'secure', 'debug', 'dateCreated', 'dateCheckedIn', 'createdBy.id'])) }
        : { error: `HTTP ${versions.status}` },
      typeInfo: (() => {
        const info = flowTypeInfo(flow.type);
        return info ? { archyKey: info.archyKey, keyEvidence: info.keyEvidence, dependencyType: info.dependencyType } : null;
      })(),
    };
  },

  async 'flow-configuration'({ spec, context, options }) {
    const flow = await resolveFlow(spec, context, options);
    const query = options['include-deleted'] ? { deleted: true } : {};
    const raw = options['version-id']
      ? await readOperation(spec, context, 'getFlowVersionConfiguration', { pathParams: { flowId: flow.id, versionId: requireId(options['version-id'], '--version-id') }, query }, { raw: true })
      : await readOperation(spec, context, 'getFlowLatestconfiguration', { pathParams: { flowId: flow.id }, query }, { raw: true });
    const text = typeof raw === 'string' ? raw : JSON.stringify(raw);
    const written = writeOutputFile(requireOption(options, 'out'), text, { force: Boolean(options.force) });
    return {
      ok: true,
      dryRun: false,
      flow: flowSummary(flow),
      versionId: options['version-id'] || 'latest',
      file: written,
      note: 'Architect configuration JSON is the internal flow document; edit flows as Archy YAML (flow-export) instead. It can be saved back as a version with create --resource flow-version.',
    };
  },

  async 'flow-health'({ spec, context, options }) {
    const flowId = requireId(requireOption(options, 'flow-id'), '--flow-id');
    const versionId = requireId(requireOption(options, 'version-id'), '--version-id');
    const query = options.language ? { language: String(options.language) } : {};
    let operationId = 'getFlowVersionHealth';
    const pathParams = { flowId, versionId };
    if (options['intent-id']) {
      pathParams.intentId = requireId(options['intent-id'], '--intent-id');
      operationId = 'getFlowVersionIntentHealth';
      if (!query.language) throw new Error('--language is required with --intent-id.');
      if (options['utterance-id']) {
        pathParams.utteranceId = requireId(options['utterance-id'], '--utterance-id');
        operationId = 'getFlowVersionIntentUtteranceHealth';
      }
    }
    const body = await readOperation(spec, context, operationId, { pathParams, query });
    return { ok: true, dryRun: false, operationId, health: sanitizedValue(body, secretsOf(context)) };
  },

  async 'flow-action'({ spec, context, options, flags }) {
    const action = parseEnum(requireOption(options, 'action'), '--action', Object.keys(FLOW_ACTIONS));
    const flow = await resolveFlow(spec, context, options);
    const query = { flow: flow.id };
    if (action === 'publish' && options.version) query.version = String(options.version);
    if (action !== 'publish' && options.version) throw new Error('--version applies only to --action publish.');
    const extra = { action, flow: flowSummary(flow) };
    if (action === 'deactivate') extra.triggers = (await workflowTriggerGuard(spec, context, flow, options, 'deactivating it'))?.entities;
    if (action === 'publish' && isWorkflow(flow)) {
      const triggers = await triggerTargetsOf(spec, context, flow.id);
      extra.triggers = triggers.complete ? triggers.entities : { found: triggers.entities, incomplete: true };
      if (triggers.total) extra.note = `${triggers.total} trigger(s) launch this workflow with the new version at once; check its inputs first (flow-io, or flow-lint --input-contract on the YAML).`;
    }
    const result = await executeRequest(spec, context, FLOW_ACTIONS[action], { query }, flags, extra);
    if (result.dryRun) return result;
    const polled = await pollUntil(
      context,
      () => readOperation(spec, context, 'getFlow', { pathParams: { flowId: flow.id } }),
      (value) => !value?.currentOperation || value.currentOperation.complete !== false,
      { timeoutMs: timeoutFrom(options, 120) },
    );
    const after = polled.value;
    const operation = after?.currentOperation;
    result.after = {
      flow: flowSummary(after),
      locked: Boolean(after?.lockedUser || after?.lockedClient),
      operation: operation ? summarize(operation, ['actionName', 'actionStatus', 'complete', 'errorMessage', 'errorCode']) : null,
      timedOut: polled.timedOut,
    };
    if (operation?.actionStatus === 'FAILURE') result.ok = false;
    return result;
  },

  async 'flow-history'({ spec, context, options }) {
    const flow = await resolveFlow(spec, context, options);
    const result = await runHistory(spec, context, { start: 'postFlowHistory', read: 'getFlowHistoryHistoryId', idParam: 'flowId', id: flow.id }, options);
    return { flow: flowSummary(flow), ...result };
  },

  async 'flow-export'({ spec, context, options }) {
    const flow = await resolveFlow(spec, context, options);
    if (!options.out && !options['out-dir']) throw new Error('Pass --out <file> or --out-dir <dir>.');
    const { exported, exportType } = await exportOrFail(spec, context, flow, options);
    if (!exported.ok) {
      return { ok: false, dryRun: false, flow: flowSummary(flow), job: { jobId: exported.jobId, status: exported.status, timedOut: exported.timedOut, messages: exported.messages }, next: 'A flow that was never saved has nothing to export; check flow-status.' };
    }
    const target = options.out ? String(options.out) : path.join(String(options['out-dir']), exportFileName(flow, exported.format, exportType));
    const written = writeOutputFile(target, exported.buffer, { force: Boolean(options.force) });
    return {
      ok: true,
      dryRun: false,
      flow: flowSummary(flow),
      version: options.version || 'latest',
      exportType,
      format: exported.format,
      job: { jobId: exported.jobId, status: exported.status, messages: exported.messages },
      file: written,
      yaml: exportedYamlFacts(exported.buffer, exported.format),
    };
  },

  async 'flow-backup'({ spec, context, options }) {
    const outDir = path.resolve(String(requireOption(options, 'out-dir')));
    const types = options['all-types']
      ? FLOW_TYPES.filter((item) => item.apiStatus === 'managed').map((item) => item.type)
      : parseList(requireOption(options, 'type'), '--type').map((item) => parseFlowType(item));
    const max = parseInteger(options.max ?? 200, '--max', { min: 1, max: 2000 });
    const manifest = { createdAt: new Date().toISOString(), org: context.identity.org, region: context.identity.region, types, flows: [] };
    let skipped = 0;
    let truncated = false;
    for (const type of types) {
      const listing = await fetchAllPages(spec, context, 'getFlows', { query: { type: [type] } }, 50);
      if (listing.truncated) truncated = true;
      for (const flow of listing.entities) {
        if (manifest.flows.length >= max) {
          truncated = true;
          break;
        }
        if ((flow.system && !options['include-system']) || (options['name-prefix'] && !String(flow.name).startsWith(options['name-prefix']))) {
          skipped += 1;
          continue;
        }
        if (!flow.publishedVersion && !flow.checkedInVersion && !flow.savedVersion) {
          manifest.flows.push({ id: flow.id, name: flow.name, type, status: 'skipped', reason: 'no version to export' });
          continue;
        }
        const exported = await exportFlow(spec, context, { flow: { id: flow.id }, timeoutMs: timeoutFrom(options, 120) });
        if (!exported.ok) {
          manifest.flows.push({ id: flow.id, name: flow.name, type, status: 'failed', job: exported.jobId, jobStatus: exported.status, messages: exported.messages.slice(0, 3) });
          continue;
        }
        const relative = path.join(type, `${safeFileName(flow.name)}.${flow.id.slice(0, 8)}.${exported.format === 'zip' ? 'zip' : 'yaml'}`);
        const written = writeOutputFile(path.join(outDir, relative), exported.buffer, { force: Boolean(options.force) });
        manifest.flows.push({ id: flow.id, name: flow.name, type, status: 'exported', file: relative, bytes: written.bytes, sha256: written.sha256, publishedVersion: flow.publishedVersion?.id || null });
      }
    }
    const manifestFile = writeOutputFile(path.join(outDir, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, { force: true });
    const counts = manifest.flows.reduce((acc, item) => ({ ...acc, [item.status]: (acc[item.status] || 0) + 1 }), {});
    return { ok: !counts.failed, dryRun: false, outDir, manifest: manifestFile, counts, skippedByFilter: skipped, truncated, failed: manifest.flows.filter((item) => item.status === 'failed') };
  },

  async 'flow-clone'({ spec, context, options }) {
    const flow = await resolveFlow(spec, context, options);
    const newName = String(requireOption(options, 'new-name'));
    if (options['name-prefix'] && !newName.startsWith(options['name-prefix'])) throw new Error(`--new-name must start with "${options['name-prefix']}".`);
    const type = String(flow.type).toLowerCase();
    const { exported } = await exportOrFail(spec, context, flow, { ...options, 'export-type': 'Yaml' });
    if (!exported.ok || exported.format !== 'yaml') {
      return { ok: false, dryRun: false, flow: flowSummary(flow), job: { jobId: exported.jobId, status: exported.status, messages: exported.messages } };
    }
    const text = setFlowProperties(exported.buffer.toString('utf8'), { name: newName, division: options.division, description: options.description });
    const lint = lintFlowYaml(text, { expectType: type });
    const written = writeOutputFile(requireOption(options, 'out'), text, { force: Boolean(options.force) });
    const clash = await findFlowsByName(spec, context, newName, type);
    return {
      ok: lint.ok,
      dryRun: false,
      source: flowSummary(flow),
      file: written,
      lint: lintReport(lint),
      targetExists: clash.length ? flowSummary(clash[0]) : null,
      next: clash.length
        ? `A ${type} flow named "${newName}" already exists; importing ${written.path} would overwrite it.`
        : `Review ${written.path}, then run flow-import --file "${written.path}" (dry-run first) to create the copy.`,
    };
  },

  async 'flow-diff'({ spec, context, options }) {
    const loaded = loadFlowYaml(options);
    const target = options['flow-id'] || (options.name && options.type)
      ? await resolveFlow(spec, context, options)
      : loaded.lint.name && loaded.lint.flowType
        ? (await findFlowsByName(spec, context, loaded.lint.name, loaded.lint.flowType))[0]
        : null;
    if (!target) return { ok: true, dryRun: false, flowExists: false, note: 'No flow with this name and type exists; importing would create it.' };
    const exported = await exportFlow(spec, context, { flow: { id: target.id }, version: options.version, timeoutMs: timeoutFrom(options, 120) });
    if (!exported.ok || exported.format !== 'yaml') return { ok: false, dryRun: false, flow: flowSummary(target), job: { jobId: exported.jobId, status: exported.status, messages: exported.messages } };
    const diff = diffDocuments(parseYaml(exported.buffer.toString('utf8')), parseYaml(loaded.text));
    return { ok: true, dryRun: false, flow: flowSummary(target), from: 'org (latest version)', to: loaded.file.resolved, ...diff };
  },

  'flow-import': flowImport,

  async 'flow-job'({ spec, context, options }) {
    const kind = options.kind ? parseEnum(options.kind, '--kind', ['import', 'export', 'validate']) : 'import';
    return { ok: true, dryRun: false, job: await readJob(spec, context, kind, requireId(requireOption(options, 'job-id'), '--job-id')) };
  },

  async 'flow-validate'({ spec, context, options }) {
    const flow = await resolveFlow(spec, context, options);
    const outcome = await validateFlow(spec, context, { flow: { id: flow.id }, version: options.version, timeoutMs: timeoutFrom(options, 120) });
    return {
      ok: outcome.ok,
      dryRun: false,
      flow: flowSummary(flow),
      version: options.version || 'latest',
      job: { jobId: outcome.jobId, status: outcome.status, command: outcome.command, timedOut: outcome.timedOut, messageCounts: outcome.messageCounts, messages: outcome.messages },
      next: outcome.ok ? 'The flow passed server-side validation.' : 'Fix the validation messages, or use flow-lint locally before import.',
    };
  },

  async 'architect-capabilities'({ spec, context, options }) {
    const query = {};
    if (options.expand) query.expand = String(options.expand);
    if (options.language) query.language = String(options.language);
    const body = await readOperation(spec, context, 'getArchitectCapabilities', { query });
    return { ok: true, dryRun: false, capabilities: sanitizedValue(body, secretsOf(context)) };
  },

  async 'flow-refs'({ spec, context, options }) {
    const loaded = loadFlowYaml(options);
    if (!loaded.lint.parsed) throw new Error('The YAML could not be parsed locally, so its references cannot be listed.');
    const result = await checkReferences(spec, context, loaded.lint.references || []);
    return {
      ok: !result.missing.length && !result.errors.length,
      dryRun: false,
      file: loaded.file.resolved,
      bundle: loaded.bundle,
      flow: { name: loaded.lint.name, type: loaded.lint.flowType },
      lint: { ok: loaded.lint.ok, errors: loaded.lint.errors.length, warnings: loaded.lint.warnings.length },
      counts: { checked: result.checked.length, missing: result.missing.length, drift: result.drift.length, errors: result.errors.length, unchecked: result.unchecked.length },
      navigator: loaded.lint.navigator || undefined,
      missing: result.missing,
      drift: result.drift.length ? result.drift : undefined,
      descriptionDrift: result.descriptionDrift.length
        ? result.descriptionDrift.map((item) => ({ kind: item.kind, value: item.value, yamlName: item.yamlName, orgName: item.orgName }))
        : undefined,
      memoryRisks: result.memoryRisks.length
        ? result.memoryRisks.map((item) => ({ schema: item.value, attributes: item.overwriteRisks }))
        : undefined,
      errors: result.errors,
      checked: result.checked,
      uncheckedFunctions: loaded.lint.uncheckedFunctions || [],
    };
  },

  async 'flow-dependencies'({ spec, context, options }) {
    const flow = await resolveFlow(spec, context, options);
    const info = flowTypeInfo(flow.type);
    if (!info?.dependencyType) throw new Error(`Dependency tracking has no object type for ${flow.type} flows.`);
    const direction = options.direction ? parseEnum(options.direction, '--direction', ['consumed', 'consumers', 'both']) : 'both';
    const version = options.version || flow.publishedVersion?.id || flow.checkedInVersion?.id || null;
    const output = { ok: true, dryRun: false, flow: flowSummary(flow), objectType: info.dependencyType, version };
    if (direction !== 'consumers') {
      if (!version) output.consumed = { note: 'The flow has no published or checked-in version; pass --version.' };
      else {
        const consumed = await fetchAllPages(spec, context, 'getArchitectDependencytrackingConsumedresources', { query: { id: flow.id, version: String(version), objectType: info.dependencyType } });
        const byType = {};
        for (const item of consumed.entities) byType[item.type] = (byType[item.type] || 0) + 1;
        output.consumed = { total: consumed.entities.length, truncated: consumed.truncated, byType, entities: consumed.entities.map((item) => summarize(item, DEPENDENCY_FIELDS)) };
      }
    }
    if (direction !== 'consumed') {
      const consumers = await fetchAllPages(spec, context, 'getArchitectDependencytrackingConsumingresources', { query: { id: flow.id, objectType: info.dependencyType } });
      output.consumers = { total: consumers.entities.length, truncated: consumers.truncated, entities: consumers.entities.map((item) => summarize(item, DEPENDENCY_FIELDS)) };
      if (isWorkflow(flow)) {
        output.triggers = await triggerTargetsOf(spec, context, flow.id);
        output.triggers.note = 'Dependency tracking does not record triggers; these come from the Process Automation trigger listings (managed with gc-triggers).';
      }
    }
    return output;
  },

  async 'dependency-types'({ spec, context, options }) {
    if (options['type-id']) {
      const body = await readOperation(spec, context, 'getArchitectDependencytrackingType', { pathParams: { typeId: requireId(options['type-id'], '--type-id') } });
      return { ok: true, dryRun: false, type: sanitizedValue(body, secretsOf(context)) };
    }
    const all = await fetchAllPages(spec, context, 'getArchitectDependencytrackingTypes', {});
    return { ok: true, dryRun: false, count: all.entities.length, truncated: all.truncated, types: all.entities.map((item) => summarize(item, ['id', 'name', 'versioned'])) };
  },

  async 'dependency-build'({ spec, context, options, flags }) {
    if (!options.rebuild) {
      const body = await readOperation(spec, context, 'getArchitectDependencytrackingBuild');
      return { ok: true, dryRun: false, build: summarize(body, ['status', 'buildId', 'dateStarted', 'dateCompleted', 'user.id', 'client.id', 'failedObjects']) };
    }
    return executeRequest(spec, context, 'postArchitectDependencytrackingBuild', {}, flags, { note: 'Rebuilds the whole org dependency index; consumer lists are incomplete until it reaches OPERATIONAL.' });
  },

  async 'flow-launch'({ spec, context, options, flags }) {
    const flow = await resolveFlow(spec, context, options);
    if (String(flow.type).toLowerCase() !== 'workflow' && !options['any-type']) {
      throw new Error(`Flow executions launch workflows; "${flow.name}" is a ${flow.type} flow. Pass --any-type if the API supports this type.`);
    }
    const inputData = options['input-file'] ? readObjectBody(options['input-file'], 'Input data') : {};
    Object.assign(inputData, parsePairs(options.input, '--input'));
    const body = { flowId: flow.id };
    if (options.version) body.flowVersion = String(options.version);
    if (Object.keys(inputData).length) body.inputData = inputData;
    if (options['execution-name']) body.name = String(options['execution-name']);
    let inputCheck;
    if (options['skip-input-check']) inputCheck = 'skipped (--skip-input-check)';
    else {
      const schemas = await flowSchemas(spec, context, flow, options.version);
      if (schemas.error || !schemas.inputSchema) inputCheck = `not checked: ${schemas.error || 'no input schema was returned'}`;
      else {
        const check = workflowIo.checkLaunchInputs(inputData, workflowIo.schemaVariables(schemas.inputSchema));
        if (check.unknown.length) {
          const error = new Error(`"${flow.name}" (${schemas.source}) has no input named ${check.unknown.map((item) => (item.didYouMean ? `${item.name} (did you mean ${item.didYouMean}?)` : item.name)).join(', ')}; input names are case-sensitive Flow.<name> variables. Pass --skip-input-check to send them anyway.`);
          error.problems = { inputs: check };
          throw error;
        }
        inputCheck = { source: schemas.source, declared: check.declared, notes: check.notes.length ? check.notes : undefined };
      }
    }
    const result = await executeRequest(spec, context, 'postFlowsExecutions', { body }, flags, { flow: flowSummary(flow), inputCheck });
    if (result.dryRun) return result;
    const executionId = result.rawResponse?.id;
    const wait = parseInteger(options['wait-seconds'] ?? 0, '--wait-seconds', { min: 0, max: 600 });
    if (executionId && wait > 0) {
      const polled = await pollUntil(
        context,
        () => readOperation(spec, context, 'getFlowsExecution', { pathParams: { flowExecutionId: executionId } }),
        (value) => value?.status && value.status !== 'RUNNING',
        { timeoutMs: wait * 1000 },
      );
      result.execution = sanitizedValue(summarize(polled.value, ['id', 'status', 'dateLaunched', 'dateCompleted', 'completionReason', 'flowErrorInfo.message', 'outputData', 'conversation.id']), secretsOf(context));
      result.execution.timedOut = polled.timedOut;
      if (polled.value?.status && ['ERROR', 'FAILED'].includes(polled.value.status)) result.ok = false;
    }
    return result;
  },

  async 'flow-io'({ spec, context, options }) {
    const flow = await resolveFlow(spec, context, options);
    const versionId = options['version-id'] ? String(options['version-id']) : null;
    const schemas = await flowSchemas(spec, context, flow, versionId);
    const output = { ok: true, dryRun: false, flow: flowSummary(flow), source: schemas.source };
    if (schemas.error) return { ...output, ok: false, error: schemas.error };
    const inputs = workflowIo.schemaVariables(schemas.inputSchema);
    const outputs = workflowIo.schemaVariables(schemas.outputSchema);
    Object.assign(output, ioReport(inputs, outputs));
    const contract = inputContractFrom(options);
    if (contract) {
      const check = workflowIo.checkContract(inputs, contract, { fromSchema: true });
      output.contract = {
        caller: contract.caller,
        ok: !check.problems.length,
        problems: check.problems,
        warnings: check.warnings,
        note: contract.reserved.length ? 'Reserved names are checked on YAML only (the published schema lists inputs, not other variables): run flow-lint --input-contract on the exported flow.' : undefined,
      };
      output.ok = output.contract.ok;
    }
    if (isWorkflow(flow)) output.triggers = await triggerTargetsOf(spec, context, flow.id);
    return output;
  },

  async 'flow-execution'({ spec, context, options }) {
    const body = await readOperation(spec, context, 'getFlowsExecution', { pathParams: { flowExecutionId: requireId(requireOption(options, 'execution-id'), '--execution-id') } });
    return { ok: true, dryRun: false, execution: sanitizedValue(body, secretsOf(context)) };
  },

  async 'flow-instances'({ spec, context, options }) {
    if (options.capabilities) {
      const query = options.expand ? { expand: String(options.expand) } : {};
      return { ok: true, dryRun: false, capabilities: sanitizedValue(await readOperation(spec, context, 'getFlowsInstancesQuerycapabilities', { query }), secretsOf(context)) };
    }
    let body;
    if (options.body) body = readObjectBody(options.body, 'Query body');
    else {
      const and = [];
      if (options['flow-id']) and.push({ key: 'FlowId', operator: 'eq', value: requireId(options['flow-id'], '--flow-id') });
      if (options['conversation-id']) and.push({ key: 'ConversationId', operator: 'eq', value: requireId(options['conversation-id'], '--conversation-id') });
      if (options['flow-type']) and.push({ key: 'FlowType', operator: 'eq', value: parseFlowType(options['flow-type'], '--flow-type') });
      if (options.since) and.push({ key: 'FlowStartDateTime', operator: 'gte', value: String(options.since) });
      if (options.until) and.push({ key: 'FlowStartDateTime', operator: 'lte', value: String(options.until) });
      if (options['errors-only']) and.push({ key: 'FlowErrorReason', operator: 'not_null' });
      if (!and.length) throw new Error('Give at least one filter (--flow-id, --conversation-id, --flow-type, --since, --until), or --body.');
      body = { query: [{ and }] };
    }
    const query = {};
    if (options['page-size']) query.pageSize = parseInteger(options['page-size'], '--page-size', { min: 1, max: 200 });
    if (options['index-only'] !== undefined) query.indexOnly = String(options['index-only']);
    const result = await readOperation(spec, context, 'postFlowsInstancesQuery', { body, query });
    const fields = ['id', 'flowId', 'flowName', 'flowType', 'flowVersion', 'startDateTime', 'endDateTime', 'conversationId', 'workitemId', 'flowErrorReason', 'flowWarningReason'];
    return { ok: true, dryRun: false, total: result?.total ?? null, count: (result?.entities || []).length, entities: sanitizedValue((result?.entities || []).map((item) => summarize(item, fields)), secretsOf(context)), query: body };
  },

  async 'flow-instance'({ spec, context, options }) {
    const query = options.expand ? { expand: String(options.expand) } : {};
    const body = await readOperation(spec, context, 'getFlowsInstance', { pathParams: { instanceId: requireId(requireOption(options, 'instance-id'), '--instance-id') }, query });
    return { ok: true, dryRun: false, instance: sanitizedValue(body, secretsOf(context)) };
  },

  async 'flow-instances-job'({ spec, context, options }) {
    let job;
    if (options['job-id']) {
      job = await readOperation(spec, context, 'getFlowsInstancesJob', { pathParams: { jobId: requireId(options['job-id'], '--job-id') } });
    } else {
      const ids = parseList(requireOption(options, 'ids'), '--ids').map((id) => requireId(id, '--ids'));
      const query = options.expand ? { expand: parseList(options.expand, '--expand') } : {};
      const started = await readOperation(spec, context, 'postFlowsInstancesJobs', { body: { ids }, query });
      const polled = await pollUntil(
        context,
        () => readOperation(spec, context, 'getFlowsInstancesJob', { pathParams: { jobId: started.id } }),
        (value) => ['Success', 'Failed'].includes(value?.jobState),
        { timeoutMs: timeoutFrom(options, 120) },
      );
      job = polled.value;
    }
    const entities = job?.entities || [];
    const files = [];
    if (options['out-dir'] && job?.jobState === 'Success') {
      for (const entity of entities) {
        if (!entity.downloadUri || entity.failed) continue;
        const downloaded = await context.client.transfer('GET', entity.downloadUri, { maxBytes: 50 * 1024 * 1024 });
        files.push(writeOutputFile(path.join(String(options['out-dir']), `${safeFileName(entity.id, 'instance')}.json`), downloaded.buffer, { force: Boolean(options.force) }));
      }
    }
    return {
      ok: job?.jobState !== 'Failed',
      dryRun: false,
      jobId: job?.id || options['job-id'] || null,
      jobState: job?.jobState || null,
      entities: entities.map((item) => ({ id: item.id, failed: Boolean(item.failed), statusCode: item.statusCode ?? null, downloadReady: Boolean(item.downloadUri) })),
      files,
      next: !options['out-dir'] && job?.jobState === 'Success' ? 'Rerun with --job-id and --out-dir <dir> to download the execution data files.' : undefined,
    };
  },

  async loglevels({ spec, context, options }) {
    if (options.characteristics) {
      return { ok: true, dryRun: false, characteristics: sanitizedValue(await readOperation(spec, context, 'getFlowsInstancesSettingsLoglevelsCharacteristics'), secretsOf(context)) };
    }
    const query = options.expand ? { expand: String(options.expand) } : {};
    return readMaybeAll(spec, context, 'getFlowsInstancesSettingsLoglevels', { query }, options, ['id', 'name', 'type', 'logLevelCharacteristics.level', 'dateModified', 'modifiedBy.id']).then((result) => ({ ok: true, dryRun: false, ...result }));
  },

  async 'datatable-import'({ spec, context, options, flags }) {
    const datatableId = requireId(requireOption(options, 'datatable-id'), '--datatable-id');
    const mode = parseEnum(requireOption(options, 'mode'), '--mode', ['append', 'replace-all']);
    const importMode = mode === 'append' ? 'Append' : 'ReplaceAll';
    const file = readBinaryFile(requireOption(options, 'file'), 'CSV file', MAX_CSV_BYTES);
    const table = await readOperation(spec, context, 'getFlowsDatatable', { pathParams: { datatableId }, query: { expand: 'schema' } });
    const columns = Object.keys(table?.schema?.properties || {});
    const lines = parseTextLines(file.buffer.toString('utf8')).filter((line) => line.trim());
    if (!lines.length) throw new Error('The CSV file is empty.');
    const header = csvHeader(lines[0]);
    const unknown = header.filter((name) => !columns.includes(name));
    if (!header.includes('key')) throw new Error('The CSV header must include the key column "key".');
    if (unknown.length) throw new Error(`CSV columns not in the table schema: ${unknown.join(', ')}. Schema columns: ${columns.join(', ')}.`);
    const planned = planOnly(spec, context, 'postFlowsDatatableImportCsvJobs', { pathParams: { datatableId }, body: { status: 'WaitingForUpload', importMode } }, flags, {
      datatable: { id: table.id, name: table.name },
      file: { path: file.resolved, bytes: file.size, sha256: sha256(file.buffer), rows: lines.length - 1, columns: header },
      note: importMode === 'ReplaceAll' ? 'ReplaceAll deletes every row that is not in the file. Consider datatable-export first.' : 'Append adds new keys and overwrites rows whose key already exists.',
    });
    if (planned.missing.length) return { ok: true, dryRun: true, plan: planned.plan, missingConfirmations: planned.missing };
    const job = await sendPlanned(context, planned.request);
    if (!job?.id || !job?.uploadURI) throw new Error('The import job returned no id or upload URL.');
    const headers = { ...(job.uploadHeaders || {}) };
    if (!Object.keys(headers).some((name) => name.toLowerCase() === 'content-type')) headers['Content-Type'] = 'text/csv';
    await context.client.transfer('PUT', job.uploadURI, { headers, body: file.buffer });
    const polled = await pollUntil(
      context,
      () => readOperation(spec, context, 'getFlowsDatatableImportJob', { pathParams: { datatableId, importJobId: job.id } }),
      (value) => ['Succeeded', 'Failed'].includes(value?.status),
      { timeoutMs: timeoutFrom(options, 300), intervalMs: 3000 },
    );
    const final = polled.value || {};
    return {
      ok: final.status === 'Succeeded',
      dryRun: false,
      plan: planned.plan,
      job: sanitizedValue(summarize(final, findResource('datatable-import-job').summaryFields), secretsOf(context)),
      timedOut: polled.timedOut,
    };
  },

  async 'datatable-export'({ spec, context, options }) {
    const datatableId = requireId(requireOption(options, 'datatable-id'), '--datatable-id');
    const target = requireOption(options, 'out');
    if (fs.existsSync(path.resolve(String(target))) && !options.force) throw new Error(`Refusing to overwrite ${path.resolve(String(target))}; pass --force.`);
    const table = await readOperation(spec, context, 'getFlowsDatatable', { pathParams: { datatableId } });
    const started = await readOperation(spec, context, 'postFlowsDatatableExportJobs', { pathParams: { datatableId } });
    const polled = await pollUntil(
      context,
      () => readOperation(spec, context, 'getFlowsDatatableExportJob', { pathParams: { datatableId, exportJobId: started.id } }),
      (value) => ['Succeeded', 'Failed'].includes(value?.status),
      { timeoutMs: timeoutFrom(options, 300), intervalMs: 3000 },
    );
    const job = polled.value || {};
    if (job.status !== 'Succeeded' || !job.downloadURI) {
      return { ok: false, dryRun: false, datatable: { id: table.id, name: table.name }, job: sanitizedValue(summarize(job, findResource('datatable-export-job').summaryFields), secretsOf(context)), timedOut: polled.timedOut };
    }
    const downloaded = await context.client.transfer('GET', job.downloadURI, { maxBytes: MAX_CSV_BYTES });
    const written = writeOutputFile(target, downloaded.buffer, { force: Boolean(options.force) });
    return { ok: true, dryRun: false, datatable: { id: table.id, name: table.name }, rows: job.countRecordsProcessed ?? null, file: written };
  },

  async 'prompt-history'({ spec, context, options }) {
    const promptId = requireId(requireOption(options, 'prompt-id'), '--prompt-id');
    const ops = options.system
      ? { start: 'postArchitectSystempromptHistory', read: 'getArchitectSystempromptHistoryHistoryId' }
      : { start: 'postArchitectPromptHistory', read: 'getArchitectPromptHistoryHistoryId' };
    return { prompt: { id: promptId, system: Boolean(options.system) }, ...(await runHistory(spec, context, { ...ops, idParam: 'promptId', id: promptId }, options)) };
  },

  async 'prompt-audio-upload'({ spec, context, options, flags }) {
    const promptId = requireId(requireOption(options, 'prompt-id'), '--prompt-id');
    const languageCode = requireId(requireOption(options, 'language'), '--language', LANGUAGE_CODE).toLowerCase();
    const file = readBinaryFile(requireOption(options, 'file'), 'Audio file', MAX_AUDIO_BYTES);
    if (file.buffer.subarray(0, 4).toString('latin1') !== 'RIFF' || file.buffer.subarray(8, 12).toString('latin1') !== 'WAVE') {
      throw new Error('The audio file must be a WAV file (RIFF/WAVE).');
    }
    const system = Boolean(options.system);
    const getOperation = system ? 'getArchitectSystempromptResource' : 'getArchitectPromptResource';
    const createOperation = system ? 'postArchitectSystempromptResources' : 'postArchitectPromptResources';
    const pathParams = { promptId, languageCode };
    const existing = await tryRead(spec, context, getOperation, { pathParams });
    if (!existing.ok && existing.status !== 404) throw new ApiError(existing.message, { status: existing.status });
    const replacing = existing.ok && ['uploaded', 'transcoded'].includes(existing.body?.uploadStatus);
    const required = confirmationsFor({ highImpact: replacing || system });
    const missing = missingFrom(required, flags);
    const plan = {
      org: context.identity.org,
      prompt: { id: promptId, languageCode, system },
      steps: [
        ...(existing.ok ? [] : [{ operationId: createOperation, method: 'POST', body: { language: languageCode } }]),
        { step: 'upload audio', method: 'POST', target: 'the resource uploadUri (signed; never printed)', contentType: 'multipart/form-data (audio/wav)', bytes: file.size, sha256: sha256(file.buffer) },
        { step: 'poll', operationId: getOperation, until: 'uploadStatus is transcoded or transcodeFailed' },
      ],
      replacing,
      requiredConfirmations: required,
      note: 'PromptAsset.uploadUri is marked deprecated in the API spec, and the spec has no replacement endpoint, so this command still uses it. Every flow playing the prompt uses the new audio as soon as it is transcoded.',
    };
    if (missing.length) return { ok: true, dryRun: true, plan, missingConfirmations: missing };
    if (!existing.ok) {
      const created = await executeRequest(spec, context, createOperation, { pathParams: { promptId }, body: { language: languageCode } }, flags);
      if (created.dryRun) return { ok: true, dryRun: true, plan, missingConfirmations: created.missingConfirmations };
    }
    const resource = await readOperation(spec, context, getOperation, { pathParams });
    if (!resource?.uploadUri) throw new Error('The prompt resource has no upload URL; this prompt type may not accept uploads.');
    const multipart = multipartBody('file', path.basename(file.resolved), 'audio/wav', file.buffer);
    await context.client.transfer('POST', resource.uploadUri, { headers: { 'Content-Type': multipart.contentType }, body: multipart.body, auth: true });
    const polled = await pollUntil(
      context,
      () => readOperation(spec, context, getOperation, { pathParams }),
      (value) => ['transcoded', 'transcodeFailed'].includes(value?.uploadStatus),
      { timeoutMs: timeoutFrom(options, 120) },
    );
    const final = polled.value || {};
    return {
      ok: final.uploadStatus === 'transcoded',
      dryRun: false,
      plan,
      resource: summarize(final, ['id', 'language', 'uploadStatus', 'durationSeconds', 'ttsString', 'languageDefault']),
      timedOut: polled.timedOut,
    };
  },

  async 'prompt-audio-delete'({ spec, context, options, flags }) {
    const pathParams = {
      promptId: requireId(requireOption(options, 'prompt-id'), '--prompt-id'),
      languageCode: requireId(requireOption(options, 'language'), '--language', LANGUAGE_CODE).toLowerCase(),
    };
    const current = await readOperation(spec, context, 'getArchitectPromptResource', { pathParams });
    return executeRequest(spec, context, 'deleteArchitectPromptResourceAudio', { pathParams }, flags, {
      before: summarize(current, ['id', 'language', 'uploadStatus', 'durationSeconds', 'ttsString']),
      note: 'Removes the uploaded audio only; the resource (and its TTS string) remains, and flows fall back to TTS.',
    });
  },

  async 'grammar-file-upload'({ spec, context, options, flags }) {
    const pathParams = {
      grammarId: requireId(requireOption(options, 'grammar-id'), '--grammar-id'),
      languageCode: requireId(requireOption(options, 'language'), '--language', LANGUAGE_CODE).toLowerCase(),
    };
    const mode = parseEnum(requireOption(options, 'mode'), '--mode', ['dtmf', 'voice']);
    const file = readBinaryFile(requireOption(options, 'file'), 'Grammar file', MAX_GRAMMAR_BYTES);
    const extension = path.extname(file.resolved).toLowerCase();
    const fileType = { '.grxml': 'grxml', '.gram': 'gram' }[extension];
    if (!fileType) throw new Error('Grammar files must be .grxml (SRGS XML) or .gram (SRGS ABNF).');
    const current = await readOperation(spec, context, 'getArchitectGrammarLanguage', { pathParams });
    const uploadOperation = mode === 'dtmf' ? 'postArchitectGrammarLanguageFilesDtmf' : 'postArchitectGrammarLanguageFilesVoice';
    const metadataKey = `${mode}FileMetadata`;
    const metadata = { fileName: path.basename(file.resolved), fileSizeBytes: file.size, dateUploaded: new Date().toISOString(), fileType: fileType === 'grxml' ? 'Grxml' : 'Gram' };
    const upload = planOnly(spec, context, uploadOperation, { pathParams, body: { fileType } }, flags);
    const patch = planOnly(spec, context, 'patchArchitectGrammarLanguage', { pathParams, body: { [metadataKey]: metadata } }, flags);
    const missing = unique([...upload.missing, ...patch.missing]);
    const plan = {
      org: context.identity.org,
      grammar: { id: pathParams.grammarId, languageCode: pathParams.languageCode, mode, replacing: Boolean(current?.[metadataKey]) },
      steps: [upload.plan, { step: 'PUT file to the signed URL with the returned headers', bytes: file.size, sha256: sha256(file.buffer) }, patch.plan],
    };
    if (missing.length) return { ok: true, dryRun: true, plan, missingConfirmations: missing };
    const signed = await sendPlanned(context, upload.request);
    if (!signed?.url) throw new Error('The grammar upload request returned no URL.');
    await context.client.transfer('PUT', signed.url, { headers: { ...(signed.headers || {}) }, body: file.buffer });
    await sendPlanned(context, patch.request);
    const after = await readOperation(spec, context, 'getArchitectGrammarLanguage', { pathParams });
    return { ok: Boolean(after?.[metadataKey]), dryRun: false, plan, language: summarize(after, ['id', 'language', 'voiceFileMetadata', 'dtmfFileMetadata']) };
  },

  async 'grammar-file-delete'({ spec, context, options, flags }) {
    const pathParams = {
      grammarId: requireId(requireOption(options, 'grammar-id'), '--grammar-id'),
      languageCode: requireId(requireOption(options, 'language'), '--language', LANGUAGE_CODE).toLowerCase(),
    };
    const mode = parseEnum(requireOption(options, 'mode'), '--mode', ['dtmf', 'voice']);
    const current = await readOperation(spec, context, 'getArchitectGrammarLanguage', { pathParams });
    return executeRequest(spec, context, mode === 'dtmf' ? 'deleteArchitectGrammarLanguageFilesDtmf' : 'deleteArchitectGrammarLanguageFilesVoice', { pathParams }, flags, {
      before: summarize(current, ['id', 'language', 'voiceFileMetadata', 'dtmfFileMetadata']),
    });
  },

  async 'botflow-session'({ spec, context, options, flags }) {
    const flow = await resolveFlow(spec, context, options);
    if (!['bot', 'digitalbot'].includes(String(flow.type).toLowerCase())) throw new Error(`Bot sessions run bot or digitalbot flows; "${flow.name}" is a ${flow.type} flow.`);
    const channelName = options.channel ? parseEnum(options.channel, '--channel', ['Messaging', 'Chat', 'Call']) : 'Messaging';
    const body = {
      flow: { id: flow.id },
      externalSessionId: crypto.randomUUID(),
      channel: { name: channelName, inputModes: ['Text'], outputModes: ['Text'], userAgent: { name: options['user-agent'] || 'Open' } },
    };
    if (options.language) body.language = String(options.language);
    // The session API answers 400 "inputData: must not be null" when it is omitted.
    body.inputData = { variables: parsePairs(options.input, '--input') };
    const says = (options.say || []).map(String).map(sessionStep);
    const launch = await executeRequest(spec, context, 'postTextbotsBotflowsSessions', { body }, flags, {
      flow: flowSummary(flow),
      turns: says.length,
      note: 'Runs the published bot flow for real: data actions, knowledge searches, and flow outcomes execute.',
    });
    if (launch.dryRun) return launch;
    const sessionId = launch.rawResponse?.id;
    if (!sessionId) throw new Error('The bot session launch returned no session id.');
    const { transcript, stillWorking } = await runBotConversation(spec, context, sessionId, says);
    const result = { ok: true, dryRun: false, plan: launch.plan, sessionId, transcript: sanitizedValue(transcript.map(({ ms, ...turn }) => turn), secretsOf(context)) };
    if (stillWorking) result.warning = `The bot was still working (NoOp) after ${NOOP_SETTLE_MS / 1000}s, so the remaining --say steps were not sent.`;
    return result;
  },

  async 'navigator-eval'({ spec, context, options, flags }) {
    const testSet = readObjectBody(requireOption(options, 'test-set'), 'Test set');
    const flowFile = options['flow-file'] ? readEvalFlowFile(options['flow-file']) : null;
    const index = flowFile ? navigatorEval.classifierIndex(flowFile.doc) : null;
    const validation = navigatorEval.validateTestSet(testSet, index);
    if (validation.problems.length) {
      const error = new Error(`The test set has ${validation.problems.length} problem(s); fix them (navigator-testset --file <flow> --test-set <set> checks offline).`);
      error.problems = { testSet: validation.problems };
      throw error;
    }
    const sequenceCases = testSet.cases.filter((testCase) => Array.isArray(testCase?.expect?.sequence)).length;
    const multiTurnCopy = Boolean(flowFile && navigatorEval.isMultiTurnEvalFlow(flowFile.doc));
    // A closing "no" sent to one of Navigator's own questions becomes a new request, so it waits for the anything-else question.
    const gateTexts = multiTurnCopy ? navigatorEval.gateQuestions(flowFile.doc) : [];
    if (sequenceCases && !multiTurnCopy) {
      throw new Error(`${sequenceCases} case(s) expect a multi-turn sequence: evaluate a copy made with navigator-eval-flow --multi-turn and pass it as --flow-file${flowFile ? ' (this flow file is a single-turn copy)' : ''}.`);
    }
    const flow = await resolveFlow(spec, context, options);
    if (String(flow.type).toLowerCase() !== 'bot') throw new Error(`Navigator runs in bot flows; "${flow.name}" is a ${flow.type} flow.`);
    if (!flow.publishedVersion) throw new Error(`"${flow.name}" has no published version; bot sessions run the published flow.`);
    const instrumented = Boolean(flowFile?.instrumented && flowFile.name === flow.name);
    if (!instrumented && !String(flow.name).endsWith(navigatorEval.EVAL_SUFFIX) && !options['allow-any-flow']) {
      throw new Error(`Refusing to evaluate "${flow.name}": its intent branches run for real in every session (agents, data actions, transfers). Make an evaluation copy with navigator-eval-flow, import it, and evaluate that (pass it as --flow-file), or pass --allow-any-flow.`);
    }
    const repeats = parseInteger(options.repeats ?? testSet.repeats ?? 1, '--repeats', { min: 1, max: navigatorEval.LIMITS.repeats });
    const concurrency = parseInteger(options.concurrency ?? 2, '--concurrency', { min: 1, max: 5 });
    const paceMs = parseInteger(options['pace-ms'] ?? 6000, '--pace-ms', { min: 0, max: 60000 });
    const retries = parseInteger(options['retry-fast-failures'] ?? 2, '--retry-fast-failures', { min: 0, max: 5 });
    const retryDelayMs = parseInteger(options['retry-delay-ms'] ?? 5000, '--retry-delay-ms', { min: 0, max: 120000 });
    const minAccuracy = options['min-accuracy'] !== undefined ? parseFraction(options['min-accuracy'], '--min-accuracy') : null;
    const cases = testSet.cases;
    const sessions = cases.length * repeats;
    const language = options.language || testSet.language;
    const launchBody = () => ({
      flow: { id: flow.id },
      externalSessionId: crypto.randomUUID(),
      channel: { name: 'Messaging', inputModes: ['Text'], outputModes: ['Text'], userAgent: { name: 'Open' } },
      ...(language ? { language: String(language) } : {}),
      inputData: { variables: parsePairs(options.input, '--input') },
    });
    const out = path.resolve(String(options.out || `navigator-eval-${safeFileName(flow.name)}-${stamp()}.json`));
    const planned = planOnly(spec, context, 'postTextbotsBotflowsSessions', { body: launchBody() }, flags, {
      flow: flowSummary(flow),
      evaluationCopy: instrumented ? 'yes (instrumented by navigator-eval-flow)' : String(flow.name).endsWith(navigatorEval.EVAL_SUFFIX) ? 'assumed from the name' : 'no (--allow-any-flow)',
      sessions,
      cases: cases.length,
      repeats,
      concurrency,
      paceMs,
      retryFastFailures: retries,
      ...(multiTurnCopy ? { multiTurn: `${sequenceCases} re-entry case(s); single-turn cases answer "${navigatorEval.CLOSING_STEP.text}" to the anything-else question so their session ends` } : {}),
      results: out,
      warnings: validation.warnings,
      note: 'Every session runs the published bot flow for real and uses Navigator\'s model. Use synthetic utterances only.',
    });
    if (planned.missing.length) return { ok: true, dryRun: true, plan: planned.plan, missingConfirmations: planned.missing };
    if (fs.existsSync(out) && !options.force) throw new Error(`Refusing to overwrite ${out}; pass --force or choose another --out.`);
    const startedAt = new Date().toISOString();
    const jobs = cases.flatMap((testCase) => Array.from({ length: repeats }, (_, repeat) => ({ testCase, repeat: repeat + 1 })));
    const runs = new Array(jobs.length);
    let next = 0;
    let errors = 0;
    let aborted = false;
    let nextStart = 0;
    const pause = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });
    // One shared clock spaces session starts across workers; Navigator throttles bursts.
    const waitForSlot = async () => {
      const now = Date.now();
      const at = Math.max(now, nextStart);
      nextStart = at + paceMs;
      if (at > now) await pause(at - now);
    };
    const runSession = async (steps, closeWith) => {
      await waitForSlot();
      const launched = await sendPlanned(context, validateAndBuild(spec, 'postTextbotsBotflowsSessions', { body: launchBody() }));
      if (!launched?.id) throw new Error('no session id');
      return (await runBotConversation(spec, context, launched.id, steps, { disconnectWhenWaiting: true, closeWith })).transcript;
    };
    const worker = async () => {
      while (!aborted && next < jobs.length) {
        const position = next;
        next += 1;
        const { testCase, repeat } = jobs[position];
        const steps = testCase.say.map((step) => (typeof step === 'string' ? step : { event: step.event }));
        const closeWith = multiTurnCopy && !Array.isArray(testCase.expect.sequence) ? { ...navigatorEval.CLOSING_STEP, after: gateTexts } : null;
        let observed;
        let transcript = [];
        let attempts = 0;
        try {
          for (;;) {
            attempts += 1;
            transcript = await runSession(steps, closeWith);
            observed = navigatorEval.observeSession(transcript, { index, stepsGiven: steps.length });
            if (!navigatorEval.isRetryable(observed) || attempts > retries) break;
            await pause(retryDelayMs * attempts);
          }
        } catch (error) {
          errors += 1;
          let label = 'session failed';
          if (error instanceof ApiError) label = error.status ? `HTTP ${error.status}${error.code ? ` ${error.code}` : ''}` : `no response (${typeof error.details === 'string' ? error.details : 'network error'})`;
          observed = navigatorEval.observeSession([], { error: label });
        }
        runs[position] = { ...navigatorEval.buildRun(testCase, repeat, observed, index), attempts, transcript: transcript.map(({ input, prompts, nextActionType, ms }) => ({ input, prompts, nextActionType, ms })) };
        // The same error everywhere (permissions, a missing flow) is not worth hundreds of sessions.
        if (errors >= 5 && runs.filter(Boolean).every((run) => run.observed.kind === 'error')) aborted = true;
      }
    };
    await Promise.all(Array.from({ length: Math.min(concurrency, jobs.length) }, worker));
    const done = runs.filter(Boolean);
    const results = {
      kind: navigatorEval.RESULTS_KIND,
      version: 1,
      target: { org: { id: context.identity.org?.id ?? null, name: context.identity.org?.name ?? null }, region: context.identity.region ?? null },
      language: language ? String(language) : null,
      testSet: { name: testSet.name || null, file: path.resolve(String(options['test-set'])), cases: cases.length },
      flow: flowSummary(flow),
      classifierFromFlowFile: Boolean(index),
      index,
      repeats,
      startedAt,
      finishedAt: new Date().toISOString(),
      aborted,
      runs: sanitizedValue(done, secretsOf(context)),
    };
    const written = writeOutputFile(out, `${JSON.stringify(results, null, 2)}\n`, { force: Boolean(options.force) });
    const score = navigatorEval.scoreRuns(done);
    const report = options.report
      ? writeOutputFile(options.report, navigatorEval.renderReport(score, reportMeta(results)), { force: Boolean(options.force) })
      : null;
    const belowGate = minAccuracy !== null && (score.totals.accuracy ?? 0) < minAccuracy;
    return {
      ok: !aborted && !belowGate,
      dryRun: false,
      flow: flowSummary(flow),
      sessions: { planned: sessions, run: done.length, errors, aborted },
      results: written,
      report,
      ...compactScore(score),
      ...(minAccuracy !== null ? { gate: { minAccuracy, passed: !belowGate } } : {}),
      next: aborted
        ? 'Every session failed; read failures[].observed (HTTP status) and fix the cause before rerunning.'
        : `Open the report; navigator-tune --results-file ${written.path} shows where to tune. Fix the descriptions or the test set, rerun with the same test set, and compare with navigator-eval-report --baseline ${written.path}.`,
    };
  },

  async 'navigator-preflight'({ spec, context, options }) {
    const index = buildOperationIndex(spec);
    const probes = [];
    const taxonomy = {};
    for (const probe of NAVIGATOR_PREFLIGHT_PROBES) {
      const query = { ...(probe.query || {}), ...(queryParameterNames(spec, probe.operationId).includes('pageSize') ? { pageSize: 1 } : {}) };
      const read = await tryRead(spec, context, probe.operationId, { query });
      const total = read.ok ? (read.body?.total ?? (Array.isArray(read.body?.entities) ? read.body.entities.length : null)) : null;
      if (probe.countsTaxonomy) taxonomy[probe.countsTaxonomy] = total;
      probes.push({ name: probe.name, operationId: probe.operationId, readable: read.ok, total: read.ok ? total : undefined, httpStatus: read.ok ? undefined : read.status });
    }
    const subject = await tryRead(spec, context, 'getAuthorizationSubjectsMe');
    let permissions;
    if (subject.ok) {
      const granted = [];
      for (const grant of Array.isArray(subject.body?.grants) ? subject.body.grants : []) {
        for (const policy of Array.isArray(grant?.role?.policies) ? grant.role.policies : []) {
          for (const action of Array.isArray(policy.actions) ? policy.actions : []) granted.push([policy.domain, policy.entityName, action]);
        }
      }
      const holds = (permission) => {
        const [domain, entity, action] = String(permission).split(':');
        return granted.some(([grantDomain, grantEntity, grantAction]) => [grantDomain === '*' || grantDomain === domain, grantEntity === '*' || grantEntity === entity, grantAction === '*' || grantAction === action].every(Boolean));
      };
      const steps = NAVIGATOR_PREFLIGHT_STEPS.map((step) => {
        const missing = [];
        for (const operationId of step.operations) {
          const requirement = index.get(operationId)?.operation?.['x-inin-requires-permissions'];
          const needed = Array.isArray(requirement?.permissions) ? requirement.permissions : [];
          if (!needed.length) continue;
          const satisfied = requirement.type === 'ALL' ? needed.every(holds) : needed.some(holds);
          if (!satisfied) missing.push({ operationId, needs: `${requirement.type === 'ALL' ? 'all of' : 'one of'} ${needed.join(', ')}` });
        }
        return { step: step.step, ok: !missing.length, missing: missing.length ? missing : undefined };
      });
      const grants = Array.isArray(subject.body?.grants) ? subject.body.grants : [];
      permissions = { checked: true, roles: new Set(grants.map((grant) => grant?.role?.id || grant?.role?.name)).size, steps, note: 'Grants are compared without divisions: a permission granted in another division than the objects you touch still fails at run time.' };
    } else {
      permissions = { checked: false, httpStatus: subject.status, note: 'This client\'s grants could not be read; the probes show what is readable, and writes are checked when they run.' };
    }
    const memory = options['memory-schema']
      ? await checkNavigatorReference(spec, context, { kind: 'conversation-schema', by: 'name', value: String(options['memory-schema']), contexts: ['shortTermMemory'] }, { kind: 'conversation-schema', value: String(options['memory-schema']) }, REF_CHECKS['conversation-schema'], new Map())
      : undefined;
    const notes = [NAVIGATOR_FLAG_NOTE];
    if (taxonomy.intents === 0) notes.push('The org has no customer intents yet: create the taxonomy with gc-customer-intents before navigator-scaffold.');
    const unreadable = probes.filter((probe) => !probe.readable).map((probe) => probe.name);
    const ready = !unreadable.length && (!permissions.checked || permissions.steps.every((step) => step.ok)) && (!memory || memory.status === 'found');
    return {
      ok: ready,
      dryRun: false,
      org: context.identity.org,
      region: context.identity.region,
      taxonomy,
      probes,
      unreadable: unreadable.length ? unreadable : undefined,
      permissions,
      memory,
      notes,
      next: ready
        ? 'Everything checked is readable and granted: build with navigator-scaffold, or re-sync a flow with navigator-intents. The first flow-import shows whether Navigator is enabled for the org.'
        : 'Fix what is unreadable or missing (roles in Genesys Cloud Admin), then navigator-scaffold or navigator-intents.',
    };
  },

  async 'bot-test'({ spec, context, options, flags }) {
    const body = readObjectBody(requireOption(options, 'body'), 'Request body');
    return executeRequest(spec, context, 'postTextbotsBotsExecute', { body }, flags, { note: 'Sends one utterance to a third-party bot through its Genesys integration.' });
  },

  async 'textbot-search'({ spec, context, options }) {
    const body = await readOperation(spec, context, 'getTextbotsBotsSearch', { query: autoQuery(spec, 'getTextbotsBotsSearch', options) });
    return { ok: true, dryRun: false, count: (body?.entities || []).length, entities: sanitizedValue(body?.entities || [], secretsOf(context)) };
  },

  async 'flow-analytics'({ spec, context, options, flags }) {
    const kindName = parseEnum(requireOption(options, 'kind'), '--kind', Object.keys(ANALYTICS_KINDS));
    const kind = ANALYTICS_KINDS[kindName];
    let body;
    if (options.body) body = readObjectBody(options.body, 'Query body');
    else if (kindName === 'paths') {
      body = { category: options.category ? String(options.category) : 'All', flows: parseList(requireOption(options, 'flow-id'), '--flow-id').map((id) => ({ id: requireId(id, '--flow-id') })) };
    } else if (kindName === 'activity') {
      throw new Error('--kind activity needs --body (FlowActivityQuery: metrics, groupBy, filter).');
    } else {
      const flowIds = options['flow-id'] ? parseList(options['flow-id'], '--flow-id').map((id) => requireId(id, '--flow-id')) : [];
      const predicates = flowIds.map((id) => ({ type: 'dimension', dimension: 'flowId', operator: 'matches', value: id }));
      const metrics = options.metrics ? parseList(options.metrics, '--metrics') : kind.metrics;
      if (kindName === 'observations') {
        if (!predicates.length) throw new Error('--kind observations needs --flow-id.');
        body = { filter: { type: 'or', predicates }, metrics };
      } else {
        body = { interval: String(requireOption(options, 'interval')), metrics };
        if (options['group-by']) body.groupBy = parseList(options['group-by'], '--group-by');
        if (options.granularity) body.granularity = String(options.granularity);
        if (options['time-zone']) body.timeZone = String(options['time-zone']);
        if (predicates.length) body.filter = { type: 'or', predicates };
      }
    }
    const operationId = options.async ? kind.job : kind.query;
    if (!operationId) throw new Error(`--kind ${kindName} has no asynchronous job form.`);
    const query = kindName === 'activity' ? autoQuery(spec, operationId, options) : {};
    const response = await readOperation(spec, context, operationId, { body, query });
    return {
      ok: true,
      dryRun: false,
      kind: kindName,
      operationId,
      query: body,
      response: sanitizedValue(response, secretsOf(context)),
      next: options.async && response?.jobId ? `Poll with analytics-job --kind ${kindName === 'execution-aggregates' ? 'flowexecutions' : 'flows'} --job-id ${response.jobId}.` : undefined,
    };
  },

  async 'analytics-job'({ spec, context, options, flags }) {
    const kind = ANALYTICS_JOBS[parseEnum(requireOption(options, 'kind'), '--kind', Object.keys(ANALYTICS_JOBS))];
    const jobId = requireId(requireOption(options, 'job-id'), '--job-id');
    if (options.cancel) return executeRequest(spec, context, kind.cancel, { pathParams: { jobId } }, flags, { note: 'Cancels the analytics job and discards its results.' });
    if (options.results) {
      const query = options.cursor ? { cursor: String(options.cursor) } : {};
      const body = await readOperation(spec, context, kind.results, { pathParams: { jobId }, query });
      return { ok: true, dryRun: false, jobId, cursor: body?.cursor || null, results: sanitizedValue(body?.results || [], secretsOf(context)) };
    }
    const body = await readOperation(spec, context, kind.get, { pathParams: { jobId } });
    return { ok: true, dryRun: false, jobId, status: summarize(body, ['state', 'errorMessage', 'submissionDate', 'completionDate', 'expirationDate']) };
  },

  async 'botflow-reporting'({ spec, context, options }) {
    const flowId = requireId(requireOption(options, 'flow-id'), '--flow-id');
    const kind = parseEnum(requireOption(options, 'kind'), '--kind', ['sessions', 'turns']);
    const operationId = kind === 'sessions' ? 'getAnalyticsBotflowSessions' : 'getAnalyticsBotflowDivisionsReportingturns';
    const query = autoQuery(spec, operationId, options);
    delete query.botFlowId;
    if (options['page-size']) query.pageSize = String(parseInteger(options['page-size'], '--page-size', { min: 1, max: 100 }));
    const body = await readOperation(spec, context, operationId, { pathParams: { botFlowId: flowId }, query });
    return { ok: true, dryRun: false, kind, count: (body?.entities || []).length, nextCursor: engine.cursorFrom(body?.nextUri), entities: sanitizedValue(body?.entities || [], secretsOf(context)) };
  },

  async invoke({ spec, context, options, flags }) {
    const operationId = requireOption(options, 'operation-id');
    const pathParams = parsePairs(options.path, '--path');
    for (const [name, value] of Object.entries(pathParams)) pathParams[name] = requireId(value, `--path ${name}`, name === 'rowId' ? /^[^/\\\u0000-\u001f]{1,256}$/ : name === 'languageCode' ? LANGUAGE_CODE : engine.SAFE_ID);
    const query = parsePairs(options.query, '--query');
    let body;
    let injected = [];
    if (options.body || options.set || options['secret-env']) {
      body = options.body ? readJson(options.body, 'Request body') : {};
      if (options.body) assertNoInlineSecrets(body, `--body ${path.basename(String(options.body))}`);
      if (isPlainObject(body)) {
        engine.applySets(body, options.set);
        injected = injectSecrets(body, options['secret-env'], context.env, (value) => context.client.addSecret(value));
      } else if (options.set || options['secret-env']) {
        throw new Error('--set and --secret-env need an object body.');
      }
    }
    if (operationId === 'postFlowsJobs') throw new Error('Use flow-import for Archy jobs: it lints, backs up, uploads the YAML, and polls the job.');
    return executeRequest(spec, context, operationId, { pathParams, query, body }, flags, {
      secretFieldsFromEnv: injected,
      ...(INVOKE_ONLY[operationId] ? { note: INVOKE_ONLY[operationId] } : {}),
    });
  },
};

for (const [command, operationId] of Object.entries(DEPENDENCY_READ_COMMANDS)) {
  HANDLERS[command] = async ({ spec, context, options }) => {
    const query = autoQuery(spec, operationId, options);
    if (query.flowFilter) query.flowFilter = parseEnum(query.flowFilter, '--flow-filter', ['checkedIn', 'published']);
    const fields = operationId === 'getArchitectDependencytrackingObject' ? null : DEPENDENCY_FIELDS;
    if (operationId === 'getArchitectDependencytrackingObject') {
      const body = await readOperation(spec, context, operationId, { query });
      return {
        ok: true,
        dryRun: false,
        object: sanitizedValue({
          ...summarize(body, DEPENDENCY_FIELDS),
          consumedResources: (body?.consumedResources || []).map((item) => summarize(item, DEPENDENCY_FIELDS)),
          consumingResources: (body?.consumingResources || []).map((item) => summarize(item, DEPENDENCY_FIELDS)),
        }, secretsOf(context)),
      };
    }
    const result = await readMaybeAll(spec, context, operationId, { query }, options, fields);
    return { ok: true, dryRun: false, operationId, ...result };
  };
}

// ---- dispatcher ---------------------------------------------------------------------

function resourcesListing() {
  return RESOURCES.map((resource) => ({
    key: resource.key,
    aliases: resource.aliases,
    group: resource.group,
    label: resource.label,
    verbs: [['list', 'list'], ['get', 'get'], ['create', 'create'], ['update', 'update'], ['delete', 'remove'], ['delete --ids', 'removeMany'], ['divisionviews', 'divisionViews']]
      .filter(([, key]) => resource[key])
      .map(([verb]) => verb),
    parent: resource.parent ? `--${resource.parent.option}` : null,
    singleton: Boolean(resource.singleton),
    updateMode: resource.updateMode || null,
  }));
}

function readMetadata() {
  try {
    return JSON.parse(fs.readFileSync(path.resolve(__dirname, '..', 'references', 'openapi', 'metadata.json'), 'utf8'));
  } catch {
    return null;
  }
}

function specInfo(spec, dependencies) {
  const scope = spec['x-gc-architect'];
  const metadata = dependencies.metadata === undefined ? readMetadata() : dependencies.metadata;
  return {
    ok: true,
    title: spec.info.title,
    version: spec.info.version,
    swagger: spec.swagger,
    operations: buildOperationIndex(spec).size,
    architectOperations: scope.architectOperationIds.length,
    adjacentOperations: scope.adjacentOperationIds.length,
    dependencyReads: scope.dependencyReads.length,
    dependencyQueries: scope.dependencyQueries.length,
    architectRoots: scope.architectRoots,
    excludedOperations: scope.excludedOperations,
    deprecatedInDomain: scope.drift?.deprecatedInDomain || [],
    drift: { added: scope.drift?.added || [], newlyDeprecated: scope.drift?.newlyDeprecated || [] },
    definitions: Object.keys(spec.definitions || {}).length,
    pinned: metadata ? { fetchedAt: metadata.fetchedAt, full: metadata.full, subset: metadata.subset } : null,
    license: spec.info.license || null,
  };
}

async function runCommand(command, options, dependencies = {}) {
  const spec = dependencies.spec || loadSubset(options.spec);
  if (!command || ['help', '--help', '-h'].includes(command) || options.help) return { text: HELP };
  if (command === 'resources') return { ok: true, resources: resourcesListing(), lookups: Object.keys(LOOKUPS), flowTypes: FLOW_TYPES.map((item) => item.type) };
  if (command === 'describe') {
    if (options['operation-id']) return { ok: true, operation: describeOperation(spec, options['operation-id']) };
    return { ok: true, resource: describeResource(spec, findResource(requireOption(options, 'resource'))) };
  }
  if (command === 'spec-info') return specInfo(spec, dependencies);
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
  if (command === 'flow-types' && !options.probe) return flowTypesOffline();
  // flow-scaffold checks TTS/STT against the org only when the org is named.
  const scaffoldOnline = command === 'flow-scaffold' && options['expect-org'] && !options.list;
  if (OFFLINE_HANDLERS[command] && !scaffoldOnline) return OFFLINE_HANDLERS[command](options);
  if (command === 'flow-diff' && options.against) return flowDiffOffline(options);
  if (!KNOWN_COMMANDS.has(command)) throw new Error(`Unknown command: ${String(command).slice(0, 40)}. Run "help".`);

  // Anything checkable from the spec alone fails before credentials are touched.
  let resource = null;
  if (RESOURCE_COMMANDS.includes(command)) {
    resource = findResource(requireOption(options, 'resource'));
    if (command === 'delete') requireOperation(resource, options.ids ? 'removeMany' : 'remove');
    else if (command === 'divisionviews') requireOperation(resource, options.id ? 'divisionView' : 'divisionViews');
    else requireOperation(resource, command);
  }
  if (command === 'invoke' && !buildOperationIndex(spec).has(requireOption(options, 'operation-id'))) {
    throw new Error(`Operation is not allowlisted: ${String(options['operation-id']).slice(0, 80)}`);
  }
  if (command !== 'whoami' && !options['expect-org']) throw new Error(ORG_CONFIRMATION_REQUIRED);

  const context = createContext(options, dependencies);
  const flags = flagsFrom(options);
  context.identity = await resolveIdentity(spec, context, options);

  if (command === 'list') return commandList(spec, context, resource, options);
  if (command === 'get') return commandGet(spec, context, resource, options);
  if (command === 'create') return commandCreate(spec, context, resource, options, flags);
  if (command === 'update') return commandUpdate(spec, context, resource, options, flags);
  if (command === 'delete') {
    if (options.ids) return batchDelete({ spec, context, resource, options, flags });
    return commandDelete(spec, context, resource, options, flags, resource.key === 'flow' ? flowDeleteGuard : undefined);
  }
  const handler = HANDLERS[command];
  if (!handler) throw new Error(`Command is listed but not implemented: ${command}`);
  return handler({ spec, context, options, flags, resource });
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
    if (error?.problems) output.problems = error.problems;
    const text = `${JSON.stringify({ ok: false, error: sanitizedValue(output, secretsOf(getActiveContext())) }, null, 2)}\n`;
    process.stderr.write(scrubText(text, secretsOf(getActiveContext())));
    process.exitCode = 1;
  }
}

if (require.main === module) main();

module.exports = {
  ANALYTICS_JOBS,
  ANALYTICS_KINDS,
  COMMAND_OPERATIONS,
  DEPENDENCY_READ_COMMANDS,
  FLOW_ACTIONS,
  GUARD_OPERATIONS,
  HANDLERS,
  HELP,
  INVOKE_ONLY,
  KNOWN_COMMANDS,
  OFFLINE_COMMANDS,
  REF_CHECKS,
  RESOURCE_COMMANDS,
  autoQuery,
  checkReference,
  csvHeader,
  finalText,
  flowDeleteGuard,
  multipartBody,
  resourceOperationIds,
  runCommand,
  templateCatalog,
};
