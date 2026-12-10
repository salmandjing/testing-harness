'use strict';

// The telephony resource catalog behind the generic list / get / create /
// update / patch / delete verbs. Each entry names its allowlisted operations,
// the path parameters it needs, its writable definition and how it is
// summarized. Anything a verb cannot express has a dedicated CLI command.
//
//   parents   options every operation needs (an outbound route lives under a site)
//   variants  an option that switches to another operation set (user or group greetings)
//   listAll   listing used when the parent option is omitted
//   listBy    listing used when the named option is given
//   filters   friendly list option -> query parameter
//   strategy  'collection': the API only replaces the whole list (number plans)
//   rawMerge  round-trip the live record without stripping read-only fields
//   toWritable  map the read shape to the write shape when they differ

const BASE_SUMMARY = ['id', 'name', 'state', 'version', 'dateModified'];

const RESOURCES = Object.freeze([
  {
    key: 'site',
    label: 'Site',
    aliases: ['sites'],
    definition: 'Site',
    idParam: 'siteId',
    ops: {
      list: 'getTelephonyProvidersEdgesSites',
      get: 'getTelephonyProvidersEdgesSite',
      create: 'postTelephonyProvidersEdgesSites',
      update: 'putTelephonyProvidersEdgesSite',
      remove: 'deleteTelephonyProvidersEdgesSite',
    },
    versioned: true,
    immutable: ['mediaModel', 'managed', 'coreSite'],
    managedGuard: true,
    filters: { 'location-id': 'location.id', managed: 'managed' },
    summaryFields: ['id', 'name', 'state', 'mediaModel', 'managed', 'coreSite', 'location.id', 'location.name', 'callerId', 'callerName', 'mediaRegions', 'version'],
    dependencyScan: 'site',
    notes: 'A site change reaches every Edge, phone and trunk at the site: media model, primary and secondary sites, Edge auto-update window, NTP and the E911 location.',
  },
  {
    key: 'number-plan',
    label: 'Number plan',
    aliases: ['numberplan', 'number-plans', 'dial-plan'],
    definition: 'NumberPlan',
    parents: [{ option: 'site-id', param: 'siteId' }],
    idParam: 'numberPlanId',
    strategy: 'collection',
    ops: {
      list: 'getTelephonyProvidersEdgesSiteNumberplans',
      get: 'getTelephonyProvidersEdgesSiteNumberplan',
      replaceAll: 'putTelephonyProvidersEdgesSiteNumberplans',
    },
    versioned: true,
    summaryFields: ['id', 'name', 'classification', 'matchType', 'match', 'normalizedFormat', 'priority', 'numbers', 'digitLength', 'state'],
    notes: 'Number plans are saved as one list per site (at most 200). Create, update and delete rewrite the whole list; the plan shows every plan that is kept.',
  },
  {
    key: 'outbound-route',
    label: 'Outbound route',
    aliases: ['outboundroute', 'outbound-routes', 'route'],
    definition: 'OutboundRouteBase',
    parents: [{ option: 'site-id', param: 'siteId' }],
    idParam: 'outboundRouteId',
    ops: {
      listAll: 'getTelephonyProvidersEdgesOutboundroutes',
      list: 'getTelephonyProvidersEdgesSiteOutboundroutes',
      get: 'getTelephonyProvidersEdgesSiteOutboundroute',
      create: 'postTelephonyProvidersEdgesSiteOutboundroutes',
      update: 'putTelephonyProvidersEdgesSiteOutboundroute',
      remove: 'deleteTelephonyProvidersEdgesSiteOutboundroute',
    },
    versioned: true,
    filters: { 'trunk-base-id': 'externalTrunkBases.ids' },
    summaryFields: ['id', 'name', 'enabled', 'distribution', 'classificationTypes', 'externalTrunkBases', 'state', 'version'],
    checks: 'outboundRoute',
    notes: 'Outbound routes decide which external trunks carry each number-plan classification at the site. A disabled or deleted route stops those calls immediately.',
  },
  {
    key: 'site-connections',
    label: 'Site connections',
    aliases: ['siteconnections', 'site-connection'],
    definition: 'SiteConnections',
    parents: [{ option: 'site-id', param: 'siteId' }],
    singleton: true,
    rawMerge: true,
    ops: {
      get: 'getTelephonyProvidersEdgesSiteSiteconnections',
      update: 'putTelephonyProvidersEdgesSiteSiteconnections',
      patch: 'patchTelephonyProvidersEdgesSiteSiteconnections',
    },
    summaryFields: ['id', 'name', 'siteConnections'],
    notes: 'Site connections carry media between sites. patch only accepts {"enabled": false} to disable them all.',
  },
  {
    key: 'edge',
    label: 'Edge',
    aliases: ['edges'],
    definition: 'Edge',
    idParam: 'edgeId',
    ops: {
      list: 'getTelephonyProvidersEdges',
      get: 'getTelephonyProvidersEdge',
      create: 'postTelephonyProvidersEdges',
      update: 'putTelephonyProvidersEdge',
      remove: 'deleteTelephonyProvidersEdge',
    },
    versioned: true,
    immutable: ['managed', 'physicalEdge', 'edgeDeploymentType', 'serialNumber'],
    filters: { 'site-id': 'site.id', 'edge-group-id': 'edgeGroup.id', managed: 'managed', 'show-cloud-media': 'showCloudMedia' },
    summaryFields: ['id', 'name', 'state', 'make', 'model', 'edgeDeploymentType', 'onlineStatus', 'statusCode', 'softwareVersion', 'site.name', 'edgeGroup.name', 'managed', 'physicalEdge', 'conversationCount', 'callDrainingState', 'version'],
    dependencyScan: 'edge',
    managedGuard: true,
    notes: 'Genesys-managed (Cloud media) Edges are read-only. Take an Edge out of service before deleting it.',
  },
  {
    key: 'logical-interface',
    label: 'Edge logical interface',
    aliases: ['logicalinterface', 'logical-interfaces', 'interface'],
    definition: 'DomainLogicalInterface',
    parents: [{ option: 'edge-id', param: 'edgeId' }],
    idParam: 'interfaceId',
    ops: {
      list: 'getTelephonyProvidersEdgeLogicalinterfaces',
      get: 'getTelephonyProvidersEdgeLogicalinterface',
      create: 'postTelephonyProvidersEdgeLogicalinterfaces',
      update: 'putTelephonyProvidersEdgeLogicalinterface',
      remove: 'deleteTelephonyProvidersEdgeLogicalinterface',
    },
    versioned: true,
    immutable: ['hardwareAddress', 'physicalAdapterId'],
    summaryFields: ['id', 'name', 'friendlyName', 'vlanTagId', 'hardwareAddress', 'physicalAdapterId', 'ifStatus', 'currentState', 'addresses', 'useForWanInterface', 'externalTrunkBaseAssignments', 'phoneTrunkBaseAssignments', 'version'],
    notes: 'A logical interface carries the Edge network addresses and the external/phone trunk assignments. A wrong change can take the Edge off the network.',
  },
  {
    key: 'physical-interface',
    label: 'Edge physical interface',
    aliases: ['physicalinterface', 'physical-interfaces'],
    parents: [{ option: 'edge-id', param: 'edgeId' }],
    idParam: 'interfaceId',
    ops: {
      list: 'getTelephonyProvidersEdgePhysicalinterfaces',
      get: 'getTelephonyProvidersEdgePhysicalinterface',
    },
    summaryFields: ['id', 'name', 'friendlyName', 'hardwareAddress', 'portLabel', 'edgeUri'],
  },
  {
    key: 'edge-group',
    label: 'Edge group',
    aliases: ['edgegroup', 'edge-groups'],
    definition: 'EdgeGroup',
    idParam: 'edgeGroupId',
    ops: {
      list: 'getTelephonyProvidersEdgesEdgegroups',
      get: 'getTelephonyProvidersEdgesEdgegroup',
      create: 'postTelephonyProvidersEdgesEdgegroups',
      update: 'putTelephonyProvidersEdgesEdgegroup',
      remove: 'deleteTelephonyProvidersEdgesEdgegroup',
    },
    versioned: true,
    immutable: ['managed', 'hybrid'],
    filters: { managed: 'managed' },
    summaryFields: ['id', 'name', 'state', 'managed', 'hybrid', 'edgeTrunkBaseAssignment.trunkBase.id', 'edgeTrunkBaseAssignment.trunkBase.name', 'phoneTrunkBases', 'version'],
    dependencyScan: 'edgeGroup',
    managedGuard: true,
    notes: 'Every Edge in the group inherits its phone trunk bases and Edge-to-Edge trunk.',
  },
  {
    key: 'edge-trunk-base',
    label: 'Edge group trunk base',
    aliases: ['edgetrunkbase'],
    definition: 'EdgeTrunkBase',
    parents: [{ option: 'edge-group-id', param: 'edgegroupId' }],
    idParam: 'edgetrunkbaseId',
    ops: {
      get: 'getTelephonyProvidersEdgesEdgegroupEdgetrunkbase',
      update: 'putTelephonyProvidersEdgesEdgegroupEdgetrunkbase',
    },
    versioned: true,
    immutable: ['trunkType', 'trunkMetabase'],
    summaryFields: ['id', 'name', 'trunkType', 'trunkMetabase.id', 'site.id', 'version'],
  },
  {
    key: 'trunk-base',
    label: 'Trunk base settings',
    aliases: ['trunkbase', 'trunk-bases', 'trunkbasesettings', 'external-trunk', 'byoc-trunk'],
    definition: 'TrunkBase',
    idParam: 'trunkBaseSettingsId',
    ops: {
      list: 'getTelephonyProvidersEdgesTrunkbasesettings',
      get: 'getTelephonyProvidersEdgesTrunkbasesetting',
      create: 'postTelephonyProvidersEdgesTrunkbasesettings',
      update: 'putTelephonyProvidersEdgesTrunkbasesetting',
      remove: 'deleteTelephonyProvidersEdgesTrunkbasesetting',
    },
    listBy: { 'site-id': { op: 'getTelephonyProvidersEdgesTrunkbasesettingsSiteSiteId', param: 'siteId' } },
    versioned: true,
    immutable: ['trunkType', 'trunkMetabase', 'managed'],
    filters: { 'recording-enabled': 'recordingEnabled', 'ignore-hidden': 'ignoreHidden', managed: 'managed' },
    summaryFields: ['id', 'name', 'state', 'trunkType', 'trunkMetabase.id', 'managed', 'site.id', 'site.name', 'inboundSite.id', 'inboundSite.name', 'version'],
    dependencyScan: 'trunkBase',
    managedGuard: true,
    notes: 'Trunk base properties use the {"value": {"instance": ...}} shape from the template. SIP digest credentials can only be set with --secret-env. '
      + 'Managed properties are hidden without internal:trunk:edit and are preserved by the server on update.',
  },
  {
    key: 'trunk',
    label: 'Trunk',
    aliases: ['trunks'],
    idParam: 'trunkId',
    ops: {
      list: 'getTelephonyProvidersEdgesTrunks',
      get: 'getTelephonyProvidersEdgesTrunk',
    },
    filters: { 'edge-id': 'edge.id', 'trunk-base-id': 'trunkBase.id', 'trunk-type': 'trunkType' },
    summaryFields: ['id', 'name', 'trunkType', 'enabled', 'inService', 'connectedStatus.connected', 'optionsEnabledStatus', 'registersEnabledStatus', 'trunkBase.id', 'trunkBase.name', 'edge.id', 'edge.name', 'edgeGroup.name', 'logicalInterface.name'],
    notes: 'Trunks are created by assigning a trunk base to an Edge (logical interface) or Edge group; edit the trunk base or the assignment instead.',
  },
  {
    key: 'phone-base',
    label: 'Phone base settings',
    aliases: ['phonebase', 'phone-bases', 'phonebasesettings'],
    definition: 'PhoneBase',
    idParam: 'phoneBaseId',
    ops: {
      list: 'getTelephonyProvidersEdgesPhonebasesettings',
      get: 'getTelephonyProvidersEdgesPhonebasesetting',
      create: 'postTelephonyProvidersEdgesPhonebasesettings',
      update: 'putTelephonyProvidersEdgesPhonebasesetting',
      remove: 'deleteTelephonyProvidersEdgesPhonebasesetting',
    },
    versioned: true,
    immutable: ['phoneMetaBase'],
    summaryFields: ['id', 'name', 'state', 'phoneMetaBase.id', 'phoneMetaBase.name', 'version'],
    dependencyScan: 'phoneBase',
    notes: 'Every phone built from this base picks up the change and may reprovision.',
  },
  {
    key: 'phone',
    label: 'Phone',
    aliases: ['phones', 'webrtc-phone'],
    definition: 'Phone',
    idParam: 'phoneId',
    ops: {
      list: 'getTelephonyProvidersEdgesPhones',
      get: 'getTelephonyProvidersEdgesPhone',
      create: 'postTelephonyProvidersEdgesPhones',
      update: 'putTelephonyProvidersEdgesPhone',
      remove: 'deleteTelephonyProvidersEdgesPhone',
    },
    versioned: true,
    immutable: ['phoneMetaBase'],
    filters: {
      'site-id': 'site.id',
      'webrtc-user-id': 'webRtcUser.id',
      'phone-base-id': 'phoneBaseSettings.id',
      'logged-in-user-id': 'lines.loggedInUser.id',
      'default-user-id': 'lines.defaultForUser.id',
      'hardware-id': 'phone_hardwareId',
      status: 'status.operationalStatus',
      fields: 'fields',
    },
    summaryFields: ['id', 'name', 'state', 'site.id', 'site.name', 'phoneBaseSettings.id', 'phoneBaseSettings.name', 'webRtcUser.id', 'webRtcUser.name', 'status.operationalStatus', 'status.edgesStatus', 'secondaryStatus.operationalStatus', 'lines[0].id', 'lines[0].name', 'version'],
    dependencyScan: 'phone',
    notes: 'A phone update can reprovision the device and drop its active call.',
  },
  {
    key: 'line-base',
    label: 'Line base settings',
    aliases: ['linebase', 'line-bases'],
    idParam: 'lineBaseId',
    ops: {
      list: 'getTelephonyProvidersEdgesLinebasesettings',
      get: 'getTelephonyProvidersEdgesLinebasesetting',
    },
    summaryFields: ['id', 'name', 'state', 'lineMetaBase.id', 'version'],
  },
  {
    key: 'line',
    label: 'Line',
    aliases: ['lines'],
    idParam: 'lineId',
    ops: {
      list: 'getTelephonyProvidersEdgesLines',
      get: 'getTelephonyProvidersEdgesLine',
    },
    summaryFields: ['id', 'name', 'state', 'site.name', 'edgeGroup.name', 'loggedInUser.id', 'loggedInUser.name', 'defaultForUser.id', 'defaultForUser.name', 'lineBaseSettings.id'],
    notes: 'Lines belong to phones; edit the phone.',
  },
  {
    key: 'did-pool',
    label: 'DID pool',
    aliases: ['didpool', 'did-pools', 'number-range'],
    definition: 'DIDPool',
    idParam: 'didPoolId',
    ops: {
      list: 'getTelephonyProvidersEdgesDidpools',
      get: 'getTelephonyProvidersEdgesDidpool',
      create: 'postTelephonyProvidersEdgesDidpools',
      update: 'putTelephonyProvidersEdgesDidpool',
      remove: 'deleteTelephonyProvidersEdgesDidpool',
    },
    versioned: true,
    immutable: ['provider'],
    filters: { ids: 'id' },
    summaryFields: ['id', 'name', 'state', 'startPhoneNumber', 'endPhoneNumber', 'provider', 'comments', 'version'],
    checks: 'didPool',
    dependencyScan: 'didPool',
    notes: 'Genesys Cloud Voice pools (provider PURE_CLOUD_VOICE) are provisioned by Genesys; change them through the number ordering process. Assign numbers to call flows with gc-call-routing.',
  },
  {
    key: 'did',
    label: 'DID',
    aliases: ['dids', 'number', 'phone-number'],
    idParam: 'didId',
    ops: {
      list: 'getTelephonyProvidersEdgesDids',
      get: 'getTelephonyProvidersEdgesDid',
    },
    filters: { number: 'phoneNumber', 'owner-id': 'owner.id', 'did-pool-id': 'didPool.id', ids: 'id' },
    summaryFields: ['id', 'phoneNumber', 'ownerType', 'owner.id', 'owner.name', 'didPool.id', 'didPool.name'],
    notes: 'DIDs are owned by a user, phone, group or call route (IVR). Change the owner on that object: users with gc-user-management, call routes with gc-call-routing.',
  },
  {
    key: 'did-pool-number',
    label: 'DID pool number',
    aliases: ['did-numbers', 'pool-numbers'],
    ops: { list: 'getTelephonyProvidersEdgesDidpoolsDids' },
    defaultQuery: { type: 'ASSIGNED_AND_UNASSIGNED' },
    filters: { type: 'type', 'did-pool-id': 'id', 'number-match': 'numberMatch' },
    summaryFields: ['number', 'assigned', 'ownerType', 'owner.id', 'owner.name', 'didPool.id'],
  },
  {
    key: 'extension-pool',
    label: 'Extension pool',
    aliases: ['extensionpool', 'extension-pools'],
    definition: 'ExtensionPool',
    idParam: 'extensionPoolId',
    ops: {
      list: 'getTelephonyProvidersEdgesExtensionpools',
      get: 'getTelephonyProvidersEdgesExtensionpool',
      create: 'postTelephonyProvidersEdgesExtensionpools',
      update: 'putTelephonyProvidersEdgesExtensionpool',
      remove: 'deleteTelephonyProvidersEdgesExtensionpool',
    },
    versioned: true,
    filters: { number: 'number', 'division-id': 'divisionId' },
    summaryFields: ['id', 'name', 'state', 'startNumber', 'endNumber', 'division.id', 'division.name', 'version'],
    checks: 'extensionPool',
    dependencyScan: 'extensionPool',
  },
  {
    key: 'extension',
    label: 'Extension',
    aliases: ['extensions'],
    idParam: 'extensionId',
    ops: {
      list: 'getTelephonyProvidersEdgesExtensions',
      get: 'getTelephonyProvidersEdgesExtension',
    },
    filters: { number: 'number' },
    summaryFields: ['id', 'number', 'ownerType', 'owner.id', 'owner.name', 'extensionPool.id'],
    notes: 'Extensions are assigned on the user (gc-user-management update-user) or on the phone line.',
  },
  {
    key: 'certificate-authority',
    label: 'Certificate authority',
    aliases: ['certificateauthority', 'ca', 'certificate'],
    definition: 'DomainCertificateAuthority',
    idParam: 'certificateId',
    ops: {
      list: 'getTelephonyProvidersEdgesCertificateauthorities',
      get: 'getTelephonyProvidersEdgesCertificateauthority',
      create: 'postTelephonyProvidersEdgesCertificateauthorities',
      update: 'putTelephonyProvidersEdgesCertificateauthority',
      remove: 'deleteTelephonyProvidersEdgesCertificateauthority',
    },
    versioned: true,
    summaryFields: ['id', 'name', 'state', 'type', 'services', 'certificateDetails', 'version'],
    checks: 'certificate',
    notes: 'Only public CA certificates belong here. Load the PEM with --certificate-file; a private key is refused.',
  },
  {
    key: 'station',
    label: 'Station',
    aliases: ['stations'],
    idParam: 'stationId',
    ops: {
      list: 'getStations',
      get: 'getStation',
    },
    filters: { 'user-selectable': 'userSelectable', 'webrtc-user-id': 'webRtcUserId', 'line-appearance-id': 'lineAppearanceId', ids: 'id' },
    summaryFields: ['id', 'name', 'type', 'status', 'userId', 'webRtcUserId', 'lineAppearanceId', 'primaryEdge.name', 'webRtcPersistentEnabled'],
  },
  {
    key: 'user-station',
    label: 'User station',
    aliases: ['userstation'],
    parents: [{ option: 'user-id', param: 'userId' }],
    singleton: true,
    ops: { get: 'getUserStation' },
    summaryFields: ['associatedStation', 'effectiveStation', 'defaultStation', 'lastAssociatedStation'],
  },
  {
    key: 'call-forwarding',
    label: 'Call forwarding',
    aliases: ['callforwarding', 'forwarding'],
    definition: 'CallForwarding',
    parents: [{ option: 'user-id', param: 'userId' }],
    singleton: true,
    ops: {
      get: 'getUserCallforwarding',
      update: 'putUserCallforwarding',
      patch: 'patchUserCallforwarding',
    },
    summaryFields: ['enabled', 'phoneNumber', 'calls', 'voicemail', 'modifiedDate'],
    checks: 'callForwarding',
  },
  {
    key: 'voicemail-org-policy',
    label: 'Voicemail organization policy',
    aliases: ['voicemail-policy'],
    definition: 'VoicemailOrganizationPolicy',
    singleton: true,
    ops: { get: 'getVoicemailPolicy', update: 'putVoicemailPolicy' },
    summaryFields: ['enabled', 'alertTimeoutSeconds', 'pinConfiguration', 'voicemailExtension', 'pinRequired', 'interactiveResponseRequired', 'sendEmailNotifications', 'includeEmailTranscriptions', 'disableEmailPii', 'maximumRecordingTimeSeconds'],
  },
  {
    key: 'voicemail-user-policy',
    label: 'Voicemail user policy',
    aliases: ['voicemail-userpolicy'],
    definition: 'VoicemailUserPolicy',
    parents: [{ option: 'user-id', param: 'userId' }],
    singleton: true,
    ops: { get: 'getVoicemailUserpolicy', update: 'putVoicemailUserpolicy', patch: 'patchVoicemailUserpolicy' },
    summaryFields: ['enabled', 'alertTimeoutSeconds', 'sendEmailNotifications', 'modifiedDate'],
    blockedSecretPaths: [/^pin$/i],
    notes: 'The voicemail PIN is the user\'s credential and is never written by this skill; the user resets it from their own voicemail settings.',
  },
  {
    key: 'voicemail-group-policy',
    label: 'Voicemail group policy',
    definition: 'VoicemailGroupPolicy',
    parents: [{ option: 'group-id', param: 'groupId' }],
    singleton: true,
    ops: { get: 'getVoicemailGroupPolicy', patch: 'patchVoicemailGroupPolicy' },
    summaryFields: ['name', 'enabled', 'groupAlertType', 'rotateCallsSecs', 'stopRingingAfterRotations', 'overflowGroupId', 'sendEmailNotifications', 'includeEmailTranscriptions', 'disableEmailPii', 'languagePreference'],
  },
  {
    key: 'voicemail-user-mailbox',
    label: 'User voicemail mailbox counters',
    parents: [{ option: 'user-id', param: 'userId' }],
    singleton: true,
    ops: { get: 'getVoicemailUserMailbox' },
    summaryFields: ['usageSizeBytes', 'totalCount', 'unreadCount', 'deletedCount', 'createdDate', 'modifiedDate'],
  },
  {
    key: 'voicemail-group-mailbox',
    label: 'Group voicemail mailbox counters',
    parents: [{ option: 'group-id', param: 'groupId' }],
    singleton: true,
    ops: { get: 'getVoicemailGroupMailbox' },
    summaryFields: ['usageSizeBytes', 'totalCount', 'unreadCount', 'deletedCount', 'createdDate', 'modifiedDate'],
  },
  {
    key: 'greeting',
    label: 'Greeting',
    aliases: ['greetings'],
    definition: 'Greeting',
    idParam: 'greetingId',
    ops: {
      list: 'getGreetings',
      get: 'getGreeting',
      create: 'postGreetings',
      update: 'putGreeting',
      remove: 'deleteGreeting',
    },
    variants: {
      'user-id': { param: 'userId', ops: { list: 'getUserGreetings', create: 'postUserGreetings' } },
      'group-id': { param: 'groupId', ops: { list: 'getGroupGreetings', create: 'postGroupGreetings' } },
    },
    summaryFields: ['id', 'name', 'type', 'ownerType', 'owner.id', 'owner.name', 'audioTTS', 'audioFile.durationMilliseconds', 'modifiedDate'],
    notes: 'Text-to-speech greetings are created with audioTTS. Recorded audio is uploaded in the UI; its media URLs are not exposed here.',
  },
  {
    key: 'greeting-defaults',
    label: 'Default greetings',
    aliases: ['default-greetings'],
    definition: 'DefaultGreetingList',
    singleton: true,
    rawMerge: true,
    ops: { get: 'getGreetingsDefaults', update: 'putGreetingsDefaults' },
    variants: {
      'user-id': { param: 'userId', ops: { get: 'getUserGreetingsDefaults', update: 'putUserGreetingsDefaults' } },
      'group-id': { param: 'groupId', ops: { get: 'getGroupGreetingsDefaults', update: 'putGroupGreetingsDefaults' } },
    },
    summaryFields: ['id', 'ownerType', 'owner.id', 'owner.name', 'greetings', 'modifiedDate'],
  },
  {
    key: 'agent-greeting',
    label: 'Agent greeting',
    aliases: ['agent-greetings'],
    definition: 'AgentGreeting',
    parents: [{ option: 'user-id', param: 'agentId' }],
    singleton: true,
    ops: { get: 'getTelephonyAgentGreetings', update: 'putTelephonyAgentGreetings' },
    summaryFields: ['inboundPrompt.id', 'inboundPrompt.name', 'outboundPrompt.id', 'outboundPrompt.name', 'inboundPromptDefaultLanguage', 'outboundPromptDefaultLanguage'],
  },
  {
    key: 'telephony-settings',
    label: 'Telephony settings',
    aliases: ['settings'],
    definition: 'TelephonySettings',
    singleton: true,
    ops: { get: 'getTelephonySettings', update: 'putTelephonySettings' },
    summaryFields: ['persistentConnectionRequired', 'blockCallerIdAccessCode'],
    notes: 'Org-wide: persistent connection requirement for WebRTC and the caller ID block access code.',
  },
  {
    key: 'alertable-presences',
    label: 'Alertable presences',
    aliases: ['alertablepresences'],
    definition: 'AlertablePresences',
    singleton: true,
    ops: {
      get: 'getTelephonyProvidersEdgesAlertablepresences',
      update: 'putTelephonyProvidersEdgesAlertablepresences',
      remove: 'deleteTelephonyProvidersEdgesAlertablepresences',
    },
    filters: { type: 'type' },
    summaryFields: ['alertablePresences'],
    notes: 'Org-wide list of presences in which users are alerted for calls. delete removes the overrides and restores the defaults.',
  },
  {
    key: 'fraud-prefix',
    label: 'Fraud prefix',
    aliases: ['prefix', 'prefixes'],
    ops: { list: 'getTelephonyPrefixes' },
    filters: { type: 'type', prefix: 'prefix' },
    summaryFields: ['countryCode', 'number', 'type', 'action'],
    notes: 'Writes go through prefixes-bulk; test a number with prefix-simulate.',
  },
  {
    key: 'location',
    label: 'Location',
    aliases: ['locations', 'e911-location'],
    definition: 'LocationUpdateDefinition',
    createDefinition: 'LocationCreateDefinition',
    idParam: 'locationId',
    ops: {
      list: 'getLocations',
      get: 'getLocation',
      create: 'postLocations',
      update: 'patchLocation',
      remove: 'deleteLocation',
    },
    versioned: true,
    toWritable: 'location',
    filters: { ids: 'id' },
    summaryFields: ['id', 'name', 'state', 'address', 'emergencyNumber', 'addressVerified', 'path', 'version'],
    checks: 'location',
    dependencyScan: 'location',
    notes: 'Sites point at a location for E911. A location with sites attached cannot be deleted.',
  },
  {
    key: 'sublocation',
    label: 'Sublocation',
    parents: [{ option: 'location-id', param: 'locationId' }],
    ops: { list: 'getLocationSublocations' },
    summaryFields: ['id', 'name', 'state', 'address'],
  },
  {
    key: 'number-routing',
    label: 'Disaster recovery number routing',
    aliases: ['numberrouting', 'dr-routing'],
    ops: { list: 'getTelephonyNumbersRouting' },
    filters: { 'number-id': 'numberId', 'active-org-id': 'activeRoutingOrganizationId', 'owner-org-id': 'ownerOrganizationId', status: 'status' },
    summaryFields: ['numberId', 'ownerOrganizationId', 'activeOrganizationId', 'pendingOrganizationId', 'region', 'status', 'carrierCode', 'linkedOrganizationIds'],
    notes: 'Writes go through dr-route, dr-route-all and dr-reset.',
  },
  {
    key: 'organization-link',
    label: 'Disaster recovery organization link',
    aliases: ['org-link', 'organization-links'],
    ops: { list: 'getTelephonyOrganizationLink' },
    summaryFields: ['sourceOrganizationId', 'targetOrganizationId', 'sourceRegion', 'targetRegion', 'targetName', 'status'],
    notes: 'Writes go through org-link-create, org-link-approve and org-link-delete.',
  },
  {
    key: 'organization-link-region',
    label: 'Replica region',
    ops: { list: 'getTelephonyOrganizationLinkRegions' },
    summaryFields: ['regionName'],
  },
  {
    key: 'media-regions',
    label: 'Media regions',
    singleton: true,
    ops: { get: 'getTelephonyMediaregions' },
    summaryFields: ['awsHomeRegion', 'awsCoreRegions', 'awsSatelliteRegions'],
  },
  {
    key: 'timezone',
    label: 'Edge time zone',
    aliases: ['timezones'],
    ops: { list: 'getTelephonyProvidersEdgesTimezones' },
    summaryFields: ['id', 'name', 'offset'],
  },
  {
    key: 'trunk-metabase',
    label: 'Trunk make and model',
    aliases: ['trunk-metabases'],
    ops: { list: 'getTelephonyProvidersEdgesTrunkbasesettingsAvailablemetabases' },
    filters: { type: 'type' },
    summaryFields: ['id', 'name', 'type'],
  },
  {
    key: 'phone-metabase',
    label: 'Phone make and model',
    aliases: ['phone-metabases'],
    ops: { list: 'getTelephonyProvidersEdgesPhonebasesettingsAvailablemetabases' },
    summaryFields: ['id', 'name', 'type'],
  },
  {
    key: 'edge-software-version',
    label: 'Edge software version',
    aliases: ['software-versions'],
    parents: [{ option: 'edge-id', param: 'edgeId' }],
    ops: { list: 'getTelephonyProvidersEdgeSoftwareversions' },
    summaryFields: ['id', 'name', 'edgeVersion', 'publishDate', 'latestRelease', 'current'],
  },
  {
    key: 'edge-software-update',
    label: 'Edge software update status',
    parents: [{ option: 'edge-id', param: 'edgeId' }],
    singleton: true,
    ops: { get: 'getTelephonyProvidersEdgeSoftwareupdate' },
    summaryFields: ['version', 'status', 'downloadStartTime', 'executeStartTime', 'executeStopTime', 'executeOnIdle', 'current'],
  },
]);

const BY_KEY = new Map();
for (const resource of RESOURCES) {
  BY_KEY.set(resource.key, resource);
  for (const alias of resource.aliases || []) BY_KEY.set(alias, resource);
}

function resourceKeys() {
  return RESOURCES.map((resource) => resource.key);
}

function findResource(name) {
  const resource = BY_KEY.get(String(name || '').trim().toLowerCase());
  if (!resource) throw new Error(`Unknown resource "${String(name).slice(0, 40)}". Run "resources" to list them.`);
  return resource;
}

/**
 * The operation set for this call: a variant option (--user-id on greetings)
 * swaps in its operations and adds its path parameter.
 */
function resolveOps(resource, options = {}) {
  const ops = { ...resource.ops };
  const variantParams = {};
  let variant = null;
  for (const [option, definition] of Object.entries(resource.variants || {})) {
    if (options[option] === undefined) continue;
    if (variant) throw new Error(`${resource.label}: --${variant} and --${option} cannot be combined.`);
    variant = option;
    Object.assign(ops, definition.ops);
    variantParams[definition.param] = String(options[option]);
  }
  return { ops, variantParams, variant };
}

function requireOperation(resource, ops, verb) {
  const operationId = ops[verb];
  if (!operationId) {
    const available = Object.keys(ops).filter((key) => ops[key]).join(', ');
    throw new Error(`${resource.label} does not support "${verb}". Available: ${available}.`);
  }
  return operationId;
}

module.exports = {
  BASE_SUMMARY,
  RESOURCES,
  findResource,
  requireOperation,
  resolveOps,
  resourceKeys,
};
