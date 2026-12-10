'use strict';

// Architect configuration resources. Each entry maps the generic CLI verbs
// (list, get, create, update, delete) onto allowlisted operationIds.
//
// updateMode decides how `update` builds its body:
//   patch - the request schema is partial; only the requested changes are
//           sent, plus any `patchCarry` fields the schema marks required.
//   put   - the request is a full replacement; the current record is read,
//           projected onto the request schema, merged, and sent back whole.
//
// `parent` names a path parameter every operation needs besides the id.
// `singleton` resources have no id of their own (settings objects).
// `idPattern` overrides the default id validator (language codes, row keys).
// `divisionViews` / `divisionView` are the division-scoped read variants.
// `removeMany` is a batch delete taking repeated `id` query values.

const LANGUAGE_CODE = /^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,3}$/;
// Data table row ids are the key-column value: any text without control
// characters or a slash, which would change the request path.
const ROW_KEY = /^[^/\\\u0000-\u001f\u007f]{1,256}$/;

const DIVISION_SUMMARY = ['division.id', 'division.name'];
const AUDIT_SUMMARY = ['state', 'version', 'dateModified'];

function worktypeRule(kind, Infix, label, notes) {
  return {
    key: `worktype-rule-${kind}`,
    aliases: [`workitem-rule-${kind}`, `${kind}-rule`],
    label: `Worktype ${label} flow rule`,
    group: 'workitem-flow-rules',
    parent: { option: 'worktype-id', param: 'worktypeId' },
    idParam: 'ruleId',
    list: `getTaskmanagementWorktypeFlows${Infix}Rules`,
    get: `getTaskmanagementWorktypeFlows${Infix}Rule`,
    create: `postTaskmanagementWorktypeFlows${Infix}Rules`,
    update: `patchTaskmanagementWorktypeFlows${Infix}Rule`,
    updateMode: 'patch',
    remove: `deleteTaskmanagementWorktypeFlows${Infix}Rule`,
    summaryFields: ['id', 'name', 'type', 'action.type', 'action.flow.id', 'condition', 'worktype.id'],
    secretFields: [],
    notes,
  };
}

const RESOURCES = [
  // ---- flows ---------------------------------------------------------------------
  {
    key: 'flow',
    aliases: ['flows', 'architect-flow'],
    label: 'Architect flow (metadata)',
    group: 'flows',
    idParam: 'flowId',
    list: 'getFlows',
    get: 'getFlow',
    create: 'postFlows',
    update: 'putFlow',
    updateMode: 'put',
    remove: 'deleteFlow',
    removeMany: 'deleteFlows',
    divisionViews: 'getFlowsDivisionviews',
    summaryFields: ['id', 'name', 'type', 'active', 'system', 'deleted', ...DIVISION_SUMMARY, 'publishedVersion.id', 'checkedInVersion.id', 'savedVersion.id', 'lockedUser.id', 'lockedClient.id', 'virtualAgentEnabled', 'worktypeId'],
    secretFields: [],
    notes: 'Metadata only (name, description, division, type). Flow logic is authored as Archy YAML: use flow-scaffold, flow-lint, flow-import, and flow-export. create makes an empty, unpublished flow; delete refuses system flows and flows that other objects consume (see flow-delete in SAFETY.md).',
  },
  {
    key: 'flow-version',
    aliases: ['flow-versions', 'version'],
    label: 'Flow version',
    group: 'flows',
    parent: { option: 'flow-id', param: 'flowId' },
    idParam: 'versionId',
    list: 'getFlowVersions',
    get: 'getFlowVersion',
    create: 'postFlowVersions',
    summaryFields: ['id', 'name', 'type', 'commitVersion', 'configurationVersion', 'secure', 'debug', 'dateCreated', 'dateCheckedIn', 'dateSaved', 'datePublished', 'createdBy.id', 'createdByClient.id'],
    secretFields: [],
    notes: 'create saves a new version from a raw Architect configuration document (the JSON returned by flow-configuration), which the flow must be checked out for. Prefer flow-import with Archy YAML; this path exists for configuration-level round trips. publishResultUri is never printed.',
  },
  {
    key: 'milestone',
    aliases: ['flow-milestone', 'milestones'],
    label: 'Flow milestone',
    group: 'flows',
    idParam: 'milestoneId',
    list: 'getFlowsMilestones',
    get: 'getFlowsMilestone',
    create: 'postFlowsMilestones',
    update: 'putFlowsMilestone',
    updateMode: 'put',
    remove: 'deleteFlowsMilestone',
    divisionViews: 'getFlowsMilestonesDivisionviews',
    summaryFields: ['id', 'name', 'description', ...DIVISION_SUMMARY],
    secretFields: [],
    notes: 'Reporting markers set by flows (Add Flow Milestone action). Deleting one that published flows reference breaks their reporting; check flow-dependencies first.',
  },
  {
    key: 'outcome',
    aliases: ['flow-outcome', 'outcomes'],
    label: 'Flow outcome',
    group: 'flows',
    idParam: 'flowOutcomeId',
    list: 'getFlowsOutcomes',
    get: 'getFlowsOutcome',
    create: 'postFlowsOutcomes',
    update: 'putFlowsOutcome',
    updateMode: 'put',
    divisionViews: 'getFlowsOutcomesDivisionviews',
    summaryFields: ['id', 'name', 'description', ...DIVISION_SUMMARY],
    secretFields: [],
    notes: 'Reporting outcomes set by flows (Initialize/Set Flow Outcome actions). The API has no delete for outcomes.',
  },
  {
    key: 'flow-loglevel',
    aliases: ['flow-log-level', 'loglevel'],
    label: 'Per-flow execution log level',
    group: 'execution',
    parent: { option: 'flow-id', param: 'flowId' },
    singleton: true,
    get: 'getFlowInstancesSettingsLoglevels',
    create: 'postFlowInstancesSettingsLoglevels',
    update: 'putFlowInstancesSettingsLoglevels',
    updateMode: 'put',
    remove: 'deleteFlowInstancesSettingsLoglevels',
    summaryFields: ['id', 'name', 'type', 'logLevelCharacteristics.level', 'logLevelCharacteristics.characteristics', 'dateModified', 'modifiedBy.id'],
    secretFields: [],
    notes: 'Overrides the org default log level for one flow. Higher levels (Notes, VerboseNotes, All) capture variable values in execution data; keep them temporary. delete returns the flow to the org default.',
  },
  {
    key: 'loglevel-default',
    aliases: ['default-loglevel', 'org-loglevel'],
    label: 'Org default flow log level',
    group: 'execution',
    singleton: true,
    get: 'getFlowsInstancesSettingsLoglevelsDefault',
    update: 'putFlowsInstancesSettingsLoglevelsDefault',
    updateMode: 'put',
    remove: 'deleteFlowsInstancesSettingsLoglevelsDefault',
    summaryFields: ['id', 'name', 'logLevelCharacteristics.level', 'logLevelCharacteristics.characteristics', 'dateModified', 'modifiedBy.id'],
    secretFields: [],
    notes: 'Applies to every flow without its own log level. Org-wide; high impact.',
  },
  {
    key: 'execution-data-setting',
    aliases: ['executiondata', 'execution-data'],
    label: 'Flow execution data collection setting',
    group: 'execution',
    singleton: true,
    get: 'getFlowsInstancesSettingsExecutiondata',
    update: 'patchFlowsInstancesSettingsExecutiondata',
    updateMode: 'patch',
    patchCarry: ['enabled'],
    summaryFields: ['id', 'name', 'enabled', 'dateModified', 'modifiedBy.id'],
    secretFields: [],
    notes: 'Turns flow execution history (flow-instances) on or off for the whole org. Org-wide; high impact.',
  },

  // ---- data tables ------------------------------------------------------------------
  {
    key: 'datatable',
    aliases: ['data-table', 'datatables'],
    label: 'Data table',
    group: 'datatables',
    idParam: 'datatableId',
    list: 'getFlowsDatatables',
    get: 'getFlowsDatatable',
    getQuery: { expand: 'schema' },
    create: 'postFlowsDatatables',
    update: 'putFlowsDatatable',
    updateMode: 'put',
    remove: 'deleteFlowsDatatable',
    divisionViews: 'getFlowsDatatablesDivisionviews',
    divisionView: 'getFlowsDatatablesDivisionview',
    summaryFields: ['id', 'name', 'description', ...DIVISION_SUMMARY, 'schema.required', 'schema.properties'],
    secretFields: [],
    notes: 'Schema changes go through update (full replacement). The key column is always "key" and cannot be renamed. Rows: datatable-row; bulk: datatable-import (CSV) and datatable-export.',
  },
  {
    key: 'datatable-row',
    aliases: ['data-table-row', 'row'],
    label: 'Data table row',
    group: 'datatables',
    parent: { option: 'datatable-id', param: 'datatableId' },
    idParam: 'rowId',
    idPattern: ROW_KEY,
    list: 'getFlowsDatatableRows',
    listQuery: { showbrief: false },
    get: 'getFlowsDatatableRow',
    getQuery: { showbrief: false },
    create: 'postFlowsDatatableRows',
    update: 'putFlowsDatatableRow',
    updateMode: 'put',
    remove: 'deleteFlowsDatatableRow',
    summaryFields: null,
    secretFields: [],
    notes: 'Rows are free-form objects shaped by the table schema; the id is the "key" column value. update sends the whole row (current values merged with your changes).',
  },
  {
    key: 'datatable-import-job',
    aliases: ['datatable-import-jobs'],
    label: 'Data table CSV import job',
    group: 'datatables',
    parent: { option: 'datatable-id', param: 'datatableId' },
    idParam: 'importJobId',
    list: 'getFlowsDatatableImportJobs',
    get: 'getFlowsDatatableImportJob',
    summaryFields: ['id', 'status', 'importMode', 'dateCreated', 'dateCompleted', 'countRecordsUpdated', 'countRecordsDeleted', 'countRecordsFailed', 'errorInformation.message'],
    secretFields: ['uploadURI', 'uploadHeaders'],
    notes: 'Created by the datatable-import command, which uploads the CSV for you.',
  },
  {
    key: 'datatable-export-job',
    aliases: ['datatable-export-jobs'],
    label: 'Data table export job',
    group: 'datatables',
    parent: { option: 'datatable-id', param: 'datatableId' },
    idParam: 'exportJobId',
    get: 'getFlowsDatatableExportJob',
    summaryFields: ['id', 'status', 'dateCreated', 'dateCompleted', 'countRecordsProcessed', 'errorInformation.message'],
    secretFields: ['downloadURI'],
    notes: 'Created by the datatable-export command, which downloads the CSV to a local file.',
  },

  // ---- prompts ----------------------------------------------------------------------
  {
    key: 'prompt',
    aliases: ['user-prompt', 'prompts'],
    label: 'User prompt',
    group: 'prompts',
    idParam: 'promptId',
    list: 'getArchitectPrompts',
    get: 'getArchitectPrompt',
    getQuery: { includeResources: true },
    create: 'postArchitectPrompts',
    update: 'putArchitectPrompt',
    updateMode: 'put',
    remove: 'deleteArchitectPrompt',
    removeQuery: { allResources: true },
    removeMany: 'deleteArchitectPrompts',
    summaryFields: ['id', 'name', 'description', ...DIVISION_SUMMARY, 'resources'],
    secretFields: [],
    notes: 'Prompt names are referenced from flows as Prompt.<name>; renaming breaks those flows. Per-language audio/TTS lives in prompt-resource; upload audio with prompt-audio-upload. mediaUri and uploadUri are never printed.',
  },
  {
    key: 'prompt-resource',
    aliases: ['prompt-language', 'prompt-asset'],
    label: 'User prompt language resource',
    group: 'prompts',
    parent: { option: 'prompt-id', param: 'promptId' },
    idParam: 'languageCode',
    idPattern: LANGUAGE_CODE,
    list: 'getArchitectPromptResources',
    get: 'getArchitectPromptResource',
    create: 'postArchitectPromptResources',
    update: 'putArchitectPromptResource',
    updateMode: 'put',
    remove: 'deleteArchitectPromptResource',
    summaryFields: ['id', 'language', 'name', 'ttsString', 'text', 'uploadStatus', 'durationSeconds', 'languageDefault', 'tags'],
    secretFields: [],
    notes: 'One per language (id = language code such as en-us). create needs "language"; ttsString is spoken when no audio is uploaded. Audio: prompt-audio-upload / prompt-audio-delete.',
  },
  {
    key: 'system-prompt',
    aliases: ['systemprompt', 'system-prompts'],
    label: 'System prompt',
    group: 'prompts',
    idParam: 'promptId',
    list: 'getArchitectSystemprompts',
    get: 'getArchitectSystemprompt',
    getQuery: { includeResources: true },
    summaryFields: ['id', 'name', 'description', 'resources'],
    secretFields: [],
    notes: 'Built-in prompts referenced as PromptSystem.<id>. Read-only except for their per-language resources (system-prompt-resource), which override the default audio.',
  },
  {
    key: 'system-prompt-resource',
    aliases: ['systemprompt-resource', 'system-prompt-language'],
    label: 'System prompt language resource (override)',
    group: 'prompts',
    parent: { option: 'prompt-id', param: 'promptId' },
    idParam: 'languageCode',
    idPattern: LANGUAGE_CODE,
    list: 'getArchitectSystempromptResources',
    get: 'getArchitectSystempromptResource',
    create: 'postArchitectSystempromptResources',
    update: 'putArchitectSystempromptResource',
    updateMode: 'put',
    remove: 'deleteArchitectSystempromptResource',
    summaryFields: ['id', 'language', 'name', 'ttsString', 'text', 'uploadStatus', 'durationSeconds', 'hasDefault', 'languageDefault', 'tags'],
    secretFields: [],
    notes: 'Overrides the built-in audio of a system prompt for one language; deleting the override restores the default. Affects every flow that plays the prompt; high impact.',
  },

  // ---- routing configuration ---------------------------------------------------------------
  {
    key: 'schedule',
    aliases: ['schedules'],
    label: 'Schedule',
    group: 'routing',
    idParam: 'scheduleId',
    list: 'getArchitectSchedules',
    get: 'getArchitectSchedule',
    create: 'postArchitectSchedules',
    update: 'putArchitectSchedule',
    updateMode: 'put',
    versioned: true,
    remove: 'deleteArchitectSchedule',
    divisionViews: 'getArchitectSchedulesDivisionviews',
    summaryFields: ['id', 'name', 'description', ...DIVISION_SUMMARY, 'start', 'end', 'rrule', ...AUDIT_SUMMARY],
    secretFields: [],
    notes: 'start/end are local date-times (yyyy-MM-ddTHH:mm:ss.SSS) interpreted in the schedule group time zone; rrule is an RFC 5545 recurrence such as FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR.',
  },
  {
    key: 'schedule-group',
    aliases: ['schedulegroup', 'schedule-groups'],
    label: 'Schedule group',
    group: 'routing',
    idParam: 'scheduleGroupId',
    list: 'getArchitectSchedulegroups',
    get: 'getArchitectSchedulegroup',
    create: 'postArchitectSchedulegroups',
    update: 'putArchitectSchedulegroup',
    updateMode: 'put',
    versioned: true,
    remove: 'deleteArchitectSchedulegroup',
    divisionViews: 'getArchitectSchedulegroupsDivisionviews',
    summaryFields: ['id', 'name', 'description', ...DIVISION_SUMMARY, 'timeZone', 'openSchedules', 'closedSchedules', 'holidaySchedules', ...AUDIT_SUMMARY],
    secretFields: [],
    notes: 'Open/closed/holiday schedules evaluated by IVR routing and by Evaluate Schedule Group actions. timeZone is an IANA name such as Europe/Istanbul.',
  },
  {
    key: 'emergency-group',
    aliases: ['emergencygroup', 'emergency-groups'],
    label: 'Emergency group',
    group: 'routing',
    idParam: 'emergencyGroupId',
    list: 'getArchitectEmergencygroups',
    get: 'getArchitectEmergencygroup',
    create: 'postArchitectEmergencygroups',
    update: 'putArchitectEmergencygroup',
    updateMode: 'put',
    versioned: true,
    remove: 'deleteArchitectEmergencygroup',
    divisionViews: 'getArchitectEmergencygroupsDivisionviews',
    summaryFields: ['id', 'name', 'description', ...DIVISION_SUMMARY, 'enabled', 'emergencyCallFlows', ...AUDIT_SUMMARY],
    secretFields: [],
    notes: 'When enabled, calls to the listed IVRs go to the emergency flow instead of the normal schedule. Toggling enabled redirects live traffic; high impact.',
  },
  {
    key: 'ivr',
    aliases: ['call-routing', 'ivrs', 'ivr-config'],
    label: 'Call routing (IVR configuration)',
    group: 'routing',
    idParam: 'ivrId',
    list: 'getArchitectIvrs',
    get: 'getArchitectIvr',
    create: 'postArchitectIvrs',
    update: 'putArchitectIvr',
    updateMode: 'put',
    versioned: true,
    remove: 'deleteArchitectIvr',
    divisionViews: 'getArchitectIvrsDivisionviews',
    summaryFields: ['id', 'name', 'description', ...DIVISION_SUMMARY, 'dnis', 'openHoursFlow.id', 'openHoursFlow.name', 'closedHoursFlow.id', 'holidayHoursFlow.id', 'scheduleGroup.id', ...AUDIT_SUMMARY],
    secretFields: [],
    notes: 'Binds DIDs (dnis, E.164) to inbound call flows per schedule. Changing it reroutes live calls; high impact. Find DIDs with lookup --kind did.',
  },
  {
    key: 'ivr-identity',
    aliases: ['ivr-identity-resolution'],
    label: 'Call routing identity resolution',
    group: 'routing',
    idParam: 'ivrId',
    get: 'getArchitectIvrIdentityresolution',
    update: 'putArchitectIvrIdentityresolution',
    updateMode: 'put',
    summaryFields: ['resolveIdentities', 'division.id', 'division.name'],
    secretFields: [],
    notes: 'Whether callers on this call route are matched to external contacts. Full replacement; high impact.',
  },

  // ---- grammars ---------------------------------------------------------------------
  {
    key: 'grammar',
    aliases: ['grammars'],
    label: 'Grammar',
    group: 'grammars',
    idParam: 'grammarId',
    list: 'getArchitectGrammars',
    get: 'getArchitectGrammar',
    create: 'postArchitectGrammars',
    update: 'patchArchitectGrammar',
    updateMode: 'patch',
    remove: 'deleteArchitectGrammar',
    summaryFields: ['id', 'name', 'description', 'languages'],
    secretFields: [],
    notes: 'Custom speech/DTMF grammars used by Ask for Input actions. Per-language files: grammar-language plus grammar-file-upload.',
  },
  {
    key: 'grammar-language',
    aliases: ['grammar-languages'],
    label: 'Grammar language',
    group: 'grammars',
    parent: { option: 'grammar-id', param: 'grammarId' },
    idParam: 'languageCode',
    idPattern: LANGUAGE_CODE,
    get: 'getArchitectGrammarLanguage',
    create: 'postArchitectGrammarLanguages',
    update: 'patchArchitectGrammarLanguage',
    updateMode: 'patch',
    remove: 'deleteArchitectGrammarLanguage',
    summaryFields: ['id', 'grammarId', 'language', 'voiceFileMetadata', 'dtmfFileMetadata'],
    secretFields: [],
    notes: 'There is no list operation; the grammar record lists its languages. voiceFileUrl and dtmfFileUrl are signed URLs and are never printed.',
  },

  // ---- workitem flow rules ------------------------------------------------------------
  worktypeRule('oncreate', 'Oncreate', 'on-create', 'Starts a workitem flow when a workitem of the worktype is created.'),
  worktypeRule('onattributechange', 'Onattributechange', 'on-attribute-change', 'Starts a workitem flow when a workitem attribute changes (for example statusId). Use condition or the newer match group; wrap-up is no longer a supported attribute.'),
  worktypeRule('datebased', 'Datebased', 'date-based', 'Starts a workitem flow relative to a workitem date (for example dateDue minus 2 hours).'),
];

// Read-only lookups of objects flows reference. nameParam is the server-side
// name filter when the list operation has one; otherwise names are matched
// client-side over the listed pages.
const LOOKUPS = {
  division: { list: 'getAuthorizationDivisions', get: 'getAuthorizationDivision', idParam: 'divisionId', nameParam: 'name', summaryFields: ['id', 'name', 'homeDivision', 'description'] },
  'home-division': { get: 'getAuthorizationDivisionsHome', singleton: true, summaryFields: ['id', 'name', 'homeDivision'] },
  queue: { list: 'getRoutingQueues', get: 'getRoutingQueue', idParam: 'queueId', nameParam: 'name', summaryFields: ['id', 'name', 'division.id', 'division.name', 'mediaSettings'] },
  user: { list: 'getUsers', get: 'getUser', idParam: 'userId', nameParam: null, search: 'postUsersSearch', summaryFields: ['id', 'name', 'state', 'division.id'] },
  group: { list: 'getGroups', get: 'getGroup', idParam: 'groupId', nameParam: null, summaryFields: ['id', 'name', 'type', 'state', 'memberCount'] },
  skill: { list: 'getRoutingSkills', get: 'getRoutingSkill', idParam: 'skillId', nameParam: 'name', summaryFields: ['id', 'name', 'state'] },
  language: { list: 'getRoutingLanguages', idParam: null, nameParam: 'name', summaryFields: ['id', 'name', 'state'] },
  'wrapup-code': { list: 'getRoutingWrapupcodes', get: 'getRoutingWrapupcode', idParam: 'codeId', nameParam: 'name', summaryFields: ['id', 'name', 'division.id'] },
  'skill-group': { list: 'getRoutingSkillgroups', idParam: null, nameParam: 'name', paging: 'after', summaryFields: ['id', 'name', 'division.id', 'memberCount'] },
  'skill-expression': { list: 'getRoutingSkillexpressions', idParam: null, nameParam: null, summaryFields: ['id', 'name', 'expression', 'state'] },
  'utilization-label': { list: 'getRoutingUtilizationLabels', idParam: null, nameParam: 'name', summaryFields: ['id', 'name'] },
  integration: { list: 'getIntegrations', get: 'getIntegration', idParam: 'integrationId', nameParam: null, summaryFields: ['id', 'name', 'integrationType.id', 'intendedState', 'reportedState.code'] },
  'data-action': { list: 'getIntegrationsActions', get: 'getIntegrationsAction', idParam: 'actionId', nameParam: 'name', categoryParam: 'category', summaryFields: ['id', 'name', 'category', 'integrationId', 'secure', 'version'] },
  'data-action-draft': { list: 'getIntegrationsActionsDrafts', idParam: null, nameParam: 'name', categoryParam: 'category', summaryFields: ['id', 'name', 'category', 'integrationId', 'secure', 'version'] },
  'data-action-category': { list: 'getIntegrationsActionsCategories', idParam: null, nameParam: null, summaryFields: ['id', 'name', 'description'] },
  script: { list: 'getScripts', get: 'getScript', idParam: 'scriptId', nameParam: 'name', summaryFields: ['id', 'name', 'versionId', 'publishedDate', 'divisionId'] },
  'script-published': { list: 'getScriptsPublished', idParam: null, nameParam: 'name', summaryFields: ['id', 'name', 'versionId', 'publishedDate', 'divisionId'] },
  did: { list: 'getTelephonyProvidersEdgesDids', idParam: null, nameParam: null, filterParam: 'phoneNumber', summaryFields: ['id', 'name', 'phoneNumber', 'owner.id', 'owner.name', 'ownerType', 'didPool.id'] },
  'did-pool': { list: 'getTelephonyProvidersEdgesDidpools', get: 'getTelephonyProvidersEdgesDidpool', idParam: 'didPoolId', nameParam: null, summaryFields: ['id', 'name', 'startPhoneNumber', 'endPhoneNumber', 'provider', 'state'] },
  'extension-pool': { list: 'getTelephonyProvidersEdgesExtensionpools', idParam: null, nameParam: null, summaryFields: ['id', 'name', 'startNumber', 'endNumber', 'state'] },
  'email-domain': { list: 'getRoutingEmailDomains', idParam: null, nameParam: null, summaryFields: ['id', 'name', 'subDomain', 'mxRecordStatus', 'mailFromSettings.mailFromDomain'] },
  'email-route': { list: 'getRoutingEmailDomainRoutes', idParam: null, nameParam: null, parent: { option: 'domain-name', param: 'domainName' }, summaryFields: ['id', 'name', 'pattern', 'fromName', 'fromEmail', 'flow.id', 'flow.name', 'queue.id'] },
  'email-outbound-domain': { list: 'getRoutingEmailOutboundDomains', idParam: null, nameParam: null, summaryFields: ['id', 'name', 'senderType', 'cnameVerificationResult', 'dkimVerificationResult'] },
  'email-setup': { get: 'getRoutingEmailSetup', singleton: true, summaryFields: ['rootDomain'] },
  'message-recipient': { list: 'getRoutingMessageRecipients', idParam: null, nameParam: 'name', summaryFields: ['id', 'name', 'messengerType', 'flow.id', 'flow.name'] },
  'sms-number': { list: 'getRoutingSmsPhonenumbers', idParam: null, nameParam: null, filterParam: 'phoneNumber', summaryFields: ['id', 'name', 'phoneNumber', 'phoneNumberType', 'phoneNumberStatus', 'integration.id'] },
  'messaging-integration': { list: 'getConversationsMessagingIntegrations', idParam: null, nameParam: null, summaryFields: ['id', 'name', 'messengerType', 'status', 'recipient.id'] },
  'nlu-domain': { list: 'getLanguageunderstandingDomains', get: 'getLanguageunderstandingDomain', idParam: 'domainId', nameParam: null, summaryFields: ['id', 'name', 'language', 'draftVersion.id'] },
  'knowledge-base': { list: 'getKnowledgeKnowledgebases', get: 'getKnowledgeKnowledgebase', idParam: 'knowledgeBaseId', nameParam: 'name', paging: 'after', summaryFields: ['id', 'name', 'coreLanguage', 'articleCount', 'published'] },
  'survey-form': { list: 'getQualityPublishedformsSurveys', idParam: null, nameParam: 'name', summaryFields: ['id', 'name', 'contextId', 'published', 'language'] },
  greeting: { list: 'getGreetings', idParam: null, nameParam: null, summaryFields: ['id', 'name', 'type', 'ownerType', 'owner.id'] },
  worktype: { get: 'getTaskmanagementWorktype', idParam: 'worktypeId', query: 'postTaskmanagementWorktypesQuery', summaryFields: ['id', 'name', 'division.id', 'defaultWorkbin.id', 'defaultQueue.id', 'statuses'] },
  workbin: { get: 'getTaskmanagementWorkbin', idParam: 'workbinId', query: 'postTaskmanagementWorkbinsQuery', summaryFields: ['id', 'name', 'division.id'] },
  'dialogflow-agent': { list: 'getIntegrationsSpeechDialogflowAgents', get: 'getIntegrationsSpeechDialogflowAgent', idParam: 'agentId', nameParam: 'name', summaryFields: ['id', 'name', 'project.id', 'languages', 'integration.id'] },
  'dialogflowcx-agent': { list: 'getIntegrationsSpeechDialogflowcxAgents', get: 'getIntegrationsSpeechDialogflowcxAgent', idParam: 'agentId', nameParam: 'name', summaryFields: ['id', 'name', 'project.id', 'languages', 'integration.id'] },
  'lex-bot': { list: 'getIntegrationsSpeechLexBots', idParam: null, nameParam: 'name', summaryFields: ['id', 'name', 'description'] },
  'lex-bot-alias': { list: 'getIntegrationsSpeechLexBotBotIdAliases', get: 'getIntegrationsSpeechLexBotAlias', idParam: 'aliasId', nameParam: 'name', parent: { option: 'bot-id', param: 'botId' }, summaryFields: ['id', 'name', 'botVersion', 'status', 'language'] },
  'lexv2-bot': { list: 'getIntegrationsSpeechLexv2Bots', idParam: null, nameParam: 'name', summaryFields: ['id', 'name', 'description'] },
  'lexv2-bot-alias': { list: 'getIntegrationsSpeechLexv2BotBotIdAliases', get: 'getIntegrationsSpeechLexv2BotAlias', idParam: 'aliasId', nameParam: 'name', parent: { option: 'bot-id', param: 'botId' }, summaryFields: ['id', 'name', 'botVersion', 'status', 'languages'] },
  'nuance-bot': { list: 'getIntegrationsSpeechNuanceNuanceIntegrationIdBots', get: 'getIntegrationsSpeechNuanceNuanceIntegrationIdBot', idParam: 'botId', nameParam: null, parent: { option: 'nuance-integration-id', param: 'nuanceIntegrationId' }, summaryFields: ['id', 'name', 'channels', 'locales'] },
  'tts-engine': { list: 'getIntegrationsSpeechTtsEngines', idParam: null, nameParam: 'name', summaryFields: ['id', 'name', 'languages', 'outputFormats', 'isDefault'] },
  'tts-voice': { list: 'getIntegrationsSpeechTtsEngineVoices', idParam: null, nameParam: null, parent: { option: 'engine-id', param: 'engineId' }, summaryFields: ['id', 'name', 'gender', 'language'] },
  'stt-engine': { list: 'getIntegrationsSpeechSttEngines', idParam: null, nameParam: 'name', summaryFields: ['id', 'name', 'languages', 'integration.id'] },
  'virtual-agent': { list: 'getAgenticVirtualagents', get: 'getAgenticVirtualagent', idParam: 'virtualAgentId', nameParam: 'name', summaryFields: ['id', 'name', 'status', 'latestProductionReadyVersion.id', 'latestSavedVersion.id'] },
  // Navigator: the org's customer intent taxonomy and the conversation schemas short-term memory binds.
  'intent-category': { list: 'getIntentsCategories', get: 'getIntentsCategory', idParam: 'categoryId', nameParam: null, summaryFields: ['id', 'name', 'description', 'usage'] },
  'customer-intent': { list: 'getIntentsCustomerintents', get: 'getIntentsCustomerintent', idParam: 'customerIntentId', nameParam: null, categoryParam: 'categoryId', categoryIsId: true, summaryFields: ['id', 'name', 'description', 'category.id', 'usage'] },
  'conversation-schema': { list: 'getConversationsCustomattributesSchemas', get: 'getConversationsCustomattributesSchema', idParam: 'schemaId', nameParam: null, nameField: 'jsonSchema.title', summaryFields: ['id', 'jsonSchema.title', 'version', 'enabled'] },
  guide: { list: 'getGuides', get: 'getGuide', idParam: 'guideId', nameParam: 'name', summaryFields: ['id', 'name', 'status', 'latestSavedVersion.id', 'latestProductionReadyVersion.id'] },
  'contact-list': { list: 'getOutboundContactlists', get: 'getOutboundContactlist', idParam: 'contactListId', nameParam: 'name', summaryFields: ['id', 'name', 'division.id', 'columnNames', 'phoneColumns'] },
  campaign: { list: 'getOutboundCampaigns', idParam: null, nameParam: 'name', summaryFields: ['id', 'name', 'campaignStatus', 'dialingMode', 'contactList.id', 'queue.id', 'script.id'] },
  response: { list: 'getResponsemanagementResponses', idParam: null, nameParam: null, listRequires: [{ option: 'library-id', param: 'libraryId' }], summaryFields: ['id', 'name', 'responseType', 'libraries'] },
};

function findResource(name) {
  const key = String(name || '').trim().toLowerCase();
  const resource = RESOURCES.find((item) => item.key === key || item.aliases.includes(key));
  if (!resource) throw new Error(`Unknown resource: ${name}. Run "resources" to list them.`);
  return resource;
}

function findLookup(name) {
  const key = String(name || '').trim().toLowerCase();
  if (LOOKUPS[key]) return { key, ...LOOKUPS[key] };
  throw new Error(`Unknown lookup kind: ${name}. Kinds: ${Object.keys(LOOKUPS).join(', ')}, or any resource key.`);
}

function requireOperation(resource, verb) {
  const operationId = resource[verb];
  if (!operationId) throw new Error(`Resource ${resource.key} does not support ${verb}.`);
  return operationId;
}

function resourceKeys() {
  return RESOURCES.map((item) => item.key);
}

const RESOURCE_VERBS = ['list', 'get', 'create', 'update', 'remove', 'removeMany', 'divisionViews', 'divisionView'];

function resourceOperationIds(resource) {
  return RESOURCE_VERBS.map((verb) => resource[verb]).filter(Boolean);
}

function lookupOperationIds(lookup) {
  return ['list', 'get', 'search', 'query'].map((verb) => lookup[verb]).filter(Boolean);
}

module.exports = {
  LANGUAGE_CODE,
  LOOKUPS,
  RESOURCES,
  RESOURCE_VERBS,
  ROW_KEY,
  findLookup,
  findResource,
  lookupOperationIds,
  requireOperation,
  resourceKeys,
  resourceOperationIds,
};
