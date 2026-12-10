'use strict';

// SIP trunk workflows: discovering trunk types and their settings, creating
// and updating external trunks (BYOC Cloud carrier or PBX, BYOC Premises
// external SIP), assigning premises trunks to Edge interfaces, routing
// numbers to the far end, tracing a dialed number, and an end-to-end trunk
// health check.

const {
  ApiError,
  applyMutations,
  clone,
  definitionSchema,
  diffObjects,
  entityArray,
  executeRequest,
  fetchAll,
  isPlainObject,
  pick,
  planRequest,
  readBody,
  readOperation,
  requireId,
  requireOption,
  stripReadOnly,
  tryRead,
} = require('./engine');
const { missingConfirmations } = require('./openapi-operations');
const { commandUpdate, deepMerge, planSummary, reviewTrunkBase, writableNumberPlans } = require('./generic');
const {
  DIGEST_KEYS,
  FRIENDLY_PROPERTIES,
  INBOUND_DIGEST_KEYS,
  LABEL_KEY,
  PROFILES,
  SECRET_ALIASES,
  applyFriendlyProperties,
  classify,
  countryDigits,
  effectiveOf,
  hasEffective,
  nonDefaultProperties,
  numberPlanFromOptions,
  propertyCatalog,
  setInstance,
  transportKey,
  transportValue,
  trunkFindings,
  validateTrunkProperties,
} = require('./trunks');

const FAMILIES = { 2: 'IPv4', 23: 'IPv6' };
const METRICS_BATCH = 50;
const CLOUD_INSTANCE_NOTE = 'No trunk instances are listed: BYOC Cloud trunks run on Genesys-managed media and the API does not list their instances in every org, so instance, OPTIONS and QoS status is unavailable. Confirm live signaling with sip-search or a test call.';

// external_sip_pcv_* trunk types (BYOC Cloud carrier and PBX, Genesys Cloud
// Voice) run on Genesys-managed media rather than on the org's Edges.
function isCloudMedia(trunkBase) {
  return /^external_sip_pcv_/i.test(String(trunkBase?.trunkMetabase?.id || ''));
}

function profileForType(type) {
  return Object.entries(PROFILES).find(([, profile]) => profile.metabaseType === type)?.[0] || null;
}

function ref(record) {
  return record ? { id: record.id, name: record.name ?? null } : null;
}

async function trunkMetabases(spec, context, type = 'EXTERNAL') {
  return (await fetchAll(spec, context, 'getTelephonyProvidersEdgesTrunkbasesettingsAvailablemetabases', { query: { type } })).entities;
}

/** Pick the metabase for a profile, or confirm an explicit --metabase-id. */
async function resolveMetabase(spec, context, options) {
  const metabases = await trunkMetabases(spec, context, 'EXTERNAL');
  if (options['metabase-id'] !== undefined) {
    const id = String(options['metabase-id']);
    const found = metabases.find((item) => item.id === id);
    if (!found) throw new Error(`Metabase ${id} is not an external trunk type in this org. Run trunk-types.`);
    return { metabase: found, profile: profileForType(found.type) };
  }
  const profile = String(requireOption(options, 'profile'));
  const definition = PROFILES[profile];
  if (!definition) throw new Error(`--profile must be one of: ${Object.keys(PROFILES).join(', ')} (or pass --metabase-id).`);
  const candidates = metabases.filter((item) => item.type === definition.metabaseType);
  const chosen = candidates.find((item) => item.id === definition.preferredId)
    || (candidates.length === 1 ? candidates[0] : null)
    || candidates.find((item) => /generic/i.test(item.name || ''));
  if (!chosen) {
    const error = new Error(`No single trunk type matches profile ${profile}; pass --metabase-id.`);
    error.problems = candidates.length ? candidates.map((item) => ({ id: item.id, name: item.name, type: item.type })) : [{ reason: `The org offers no ${definition.metabaseType} trunk type (is BYOC Cloud or BYOC Premises enabled?).` }];
    throw error;
  }
  return { metabase: chosen, profile };
}

function regionDomain(context) {
  try {
    return new URL(context.region.apiBase).hostname.replace(/^api\./, '');
  } catch {
    return null;
  }
}

function nextStepsFor(profile, trunkBase, context) {
  const id = trunkBase?.id || '<trunkBaseId>';
  const steps = [];
  if (PROFILES[profile]?.deployment === 'premises') {
    steps.push(`Assign it to an Edge: trunk-assign --trunk-base-id ${id} --edge-id <edgeId> --interface-id <logicalInterfaceId>`);
    steps.push('Check the Edge reaches the SIP server: edge-diagnostic --edge-id <edgeId> --kind ping --host <sip server>');
  } else {
    const termination = effectiveOf(trunkBase?.properties, 'trunk_sip_termination_uri');
    const domain = regionDomain(context);
    if (termination && domain) {
      steps.push(`Inbound: the far end sends INVITEs to sip:<number>@${termination}.byoc.${domain} (FQDN method; confirm the exact host in the trunk's Inbound Request-URI Reference panel).`);
    }
    steps.push('Inbound: allow the Genesys Cloud BYOC Cloud signaling and media IP ranges for your region on the far-end firewall or SBC.');
  }
  steps.push(`Outbound: route numbers to it: sip-route --site-id <siteId> --trunk-base-id ${id} --classification "<name>" (--regex | --number-range | --e164-range | --digit-length)`);
  steps.push('Inbound numbers: create a DID pool (create --resource did-pool, provider PURE_CLOUD) and map DIDs to flows with gc-call-routing.');
  steps.push(`Verify end to end: trunk-doctor --trunk-base-id ${id}`);
  return steps;
}

// ---- discovery ----------------------------------------------------------------

async function commandTrunkTypes(spec, context, options) {
  const type = String(options.type || 'EXTERNAL').toUpperCase();
  const metabases = await trunkMetabases(spec, context, type);
  return {
    ok: true,
    dryRun: false,
    type,
    profiles: Object.fromEntries(Object.entries(PROFILES).map(([key, profile]) => [key, profile.label])),
    trunkTypes: metabases.map((item) => ({ id: item.id, name: item.name, type: item.type, profile: profileForType(item.type) })),
    note: 'BYOC Carrier and BYOC PBX run in Genesys Cloud media (BYOC Cloud); Premises External SIP runs on your own Edges. TIE and station types are managed through Edge groups and phones.',
  };
}

async function commandTrunkProperties(spec, context, options) {
  let current = null;
  let metabaseId = options['metabase-id'] !== undefined ? String(options['metabase-id']) : null;
  if (options['trunk-base-id'] !== undefined) {
    current = await readOperation(spec, context, 'getTelephonyProvidersEdgesTrunkbasesetting', { pathParams: { trunkBaseSettingsId: requireId(options['trunk-base-id'], '--trunk-base-id') } });
    metabaseId = current?.trunkMetabase?.id;
  } else if (!metabaseId) {
    metabaseId = (await resolveMetabase(spec, context, options)).metabase.id;
  }
  const template = await readOperation(spec, context, 'getTelephonyProvidersEdgesTrunkbasesettingsTemplate', { query: { trunkMetabaseId: metabaseId } });
  const rows = propertyCatalog(template, current, options.search);
  return {
    ok: true,
    dryRun: false,
    metabaseId,
    trunkBase: current ? ref(current) : undefined,
    count: rows.length,
    friendlyOptions: {
      ...Object.fromEntries(Object.entries(FRIENDLY_PROPERTIES).map(([option, item]) => [`--${option}`, item.key])),
      '--transport': transportKey(template) || '(not offered by this trunk type)',
    },
    envOnlyShortcuts: Object.fromEntries(Object.keys(SECRET_ALIASES).map((alias) => [alias, `--secret-env "${alias}=<ENV_VAR>"`])),
    properties: rows,
  };
}

// ---- create / update ----------------------------------------------------------

async function verifySite(spec, context, id, option) {
  const site = await tryRead(spec, context, 'getTelephonyProvidersEdgesSite', { pathParams: { siteId: requireId(id, option) } });
  if (!site.ok) throw new Error(`${option} ${id} could not be read (HTTP ${site.status}).`);
  return site.body;
}

async function terminationClash(spec, context, body, currentId) {
  const termination = effectiveOf(body.properties, 'trunk_sip_termination_uri');
  const listing = await fetchAll(spec, context, 'getTelephonyProvidersEdgesTrunkbasesettings', { query: { expand: ['properties'] } });
  const problems = [];
  for (const other of listing.entities) {
    if (other.id === currentId || other.state === 'deleted') continue;
    if (String(other.name || '').toLowerCase() === String(body.name || '').toLowerCase()) problems.push(`A trunk base named "${other.name}" already exists (${other.id}).`);
    if (termination && effectiveOf(other.properties, 'trunk_sip_termination_uri') === termination) problems.push(`Trunk base "${other.name}" already uses inbound termination identifier ${termination}; it must be unique in the region.`);
  }
  return problems;
}

async function commandSipTrunkCreate(spec, context, options, flags) {
  const { metabase, profile } = await resolveMetabase(spec, context, options);
  const template = await readOperation(spec, context, 'getTelephonyProvidersEdgesTrunkbasesettingsTemplate', { query: { trunkMetabaseId: metabase.id } });
  const name = String(requireOption(options, 'name'));
  let body = stripReadOnly(spec, template, definitionSchema(spec, 'TrunkBase'));
  body.name = name;
  if (options.description !== undefined) body.description = String(options.description);
  body.trunkMetabase = { id: metabase.id };
  body.trunkType = 'EXTERNAL';
  body.properties = isPlainObject(body.properties) ? body.properties : {};
  if (body.properties[LABEL_KEY]) setInstance(body.properties, LABEL_KEY, name);
  body = deepMerge(body, readBody(options));
  const applied = applyFriendlyProperties(body.properties, options, template);
  if (options['inbound-site-id'] !== undefined) body.inboundSite = ref(await verifySite(spec, context, options['inbound-site-id'], '--inbound-site-id'));
  if (options['site-id'] !== undefined) body.site = ref(await verifySite(spec, context, options['site-id'], '--site-id'));
  applyMutations(body, options);
  delete body.id;
  delete body.version;

  const errors = validateTrunkProperties(body.properties, template, { allowCustom: Boolean(options['allow-custom']) });
  const findings = trunkFindings(body, { profile, template });
  errors.push(...findings.errors, ...(await terminationClash(spec, context, body, null)));
  if (errors.length) {
    const error = new Error(`The trunk was not created: ${errors.join(' ')}`);
    error.problems = errors;
    throw error;
  }
  const result = await executeRequest(spec, context, 'postTelephonyProvidersEdgesTrunkbasesettings', { body }, flags, {
    profile,
    trunkType: { id: metabase.id, name: metabase.name, type: metabase.type },
    friendlyOptionsApplied: applied,
    configured: nonDefaultProperties(body.properties),
    warnings: findings.warnings,
    safetyExtra: findings.highImpact.length ? { highImpact: true, reasons: findings.highImpact } : undefined,
  }, { allowUnknown: true });
  if (!result.dryRun) {
    const created = await readOperation(spec, context, 'getTelephonyProvidersEdgesTrunkbasesetting', { pathParams: { trunkBaseSettingsId: result.response.id } });
    result.trunkBase = pick(created, ['id', 'name', 'state', 'trunkType', 'trunkMetabase.id', 'inboundSite.name', 'site.name', 'version']);
    result.nextSteps = nextStepsFor(profile, created, context);
  } else {
    result.nextSteps = nextStepsFor(profile, body, context);
  }
  delete result.response;
  return result;
}

/** Friendly options become --set expressions and go through the generic update. */
async function commandSipTrunkUpdate(spec, context, options, flags) {
  const id = requireId(requireOption(options, 'id'), '--id');
  const sets = [...(options.set || [])];
  for (const [option, definition] of Object.entries(FRIENDLY_PROPERTIES)) {
    if (options[option] === undefined) continue;
    const scratch = {};
    applyFriendlyProperties(scratch, { [option]: options[option] }, null);
    sets.push(`properties.${definition.key}.value.instance=${JSON.stringify(scratch[definition.key].value.instance)}`);
  }
  if (options.transport !== undefined) {
    const current = await readOperation(spec, context, 'getTelephonyProvidersEdgesTrunkbasesetting', { pathParams: { trunkBaseSettingsId: id } });
    const { key, value } = transportValue(current, options.transport);
    sets.push(`properties.${key}.value.instance=${JSON.stringify(value)}`);
  }
  if (options['inbound-site-id'] !== undefined) {
    const site = await verifySite(spec, context, options['inbound-site-id'], '--inbound-site-id');
    sets.push(`inboundSite=${JSON.stringify(ref(site))}`);
  }
  return commandUpdate(spec, context, { ...options, resource: 'trunk-base', id, set: sets }, flags);
}

// ---- premises assignment ------------------------------------------------------

async function trunkBaseRef(spec, context, trunkBaseOrId) {
  const record = typeof trunkBaseOrId === 'string'
    ? await readOperation(spec, context, 'getTelephonyProvidersEdgesTrunkbasesetting', { pathParams: { trunkBaseSettingsId: trunkBaseOrId } })
    : trunkBaseOrId;
  return { id: record.id, name: record.name, trunkMetabase: record.trunkMetabase?.id ? { id: record.trunkMetabase.id } : undefined, trunkType: record.trunkType };
}

async function assignmentPlan(spec, context, options) {
  const trunkBaseId = requireId(requireOption(options, 'trunk-base-id'), '--trunk-base-id');
  const edgeId = requireId(requireOption(options, 'edge-id'), '--edge-id');
  const interfaceId = requireId(requireOption(options, 'interface-id'), '--interface-id');
  const family = options.family === undefined ? 2 : Number(options.family);
  if (!FAMILIES[family]) throw new Error('--family must be 2 (IPv4) or 23 (IPv6).');
  const trunkBase = await readOperation(spec, context, 'getTelephonyProvidersEdgesTrunkbasesetting', { pathParams: { trunkBaseSettingsId: trunkBaseId } });
  if (!['EXTERNAL', 'PHONE'].includes(trunkBase.trunkType)) throw new Error(`Trunk base ${trunkBase.name} is ${trunkBase.trunkType}; only EXTERNAL and PHONE trunk bases are assigned to logical interfaces.`);
  const edge = await readOperation(spec, context, 'getTelephonyProvidersEdge', { pathParams: { edgeId } });
  if (edge.managed) throw new Error(`Edge ${edge.name} is a Genesys-managed cloud Edge; BYOC Cloud trunks need no assignment.`);
  const pathParams = { edgeId, interfaceId };
  const current = await readOperation(spec, context, 'getTelephonyProvidersEdgeLogicalinterface', { pathParams, query: { expand: ['externalTrunkBaseAssignments', 'phoneTrunkBaseAssignments'] } });
  const listKey = trunkBase.trunkType === 'PHONE' ? 'phoneTrunkBaseAssignments' : 'externalTrunkBaseAssignments';
  const base = stripReadOnly(spec, current, definitionSchema(spec, 'DomainLogicalInterface'));
  const existing = [];
  for (const assignment of current[listKey] || []) {
    const tb = assignment?.trunkBase;
    if (!tb?.id) continue;
    existing.push({ family: assignment.family, trunkBase: tb.name && tb.trunkType ? await trunkBaseRef(spec, context, tb) : await trunkBaseRef(spec, context, tb.id) });
  }
  return { trunkBase, edge, current, base, listKey, existing, family, pathParams };
}

async function sendAssignment(spec, context, flags, plan, assignments, extra) {
  const body = { ...plan.base, [plan.listKey]: assignments, version: plan.current.version };
  const result = await executeRequest(spec, context, 'putTelephonyProvidersEdgeLogicalinterface', { pathParams: plan.pathParams, body }, flags, {
    edge: ref(plan.edge),
    logicalInterface: { id: plan.current.id, name: plan.current.name, friendlyName: plan.current.friendlyName ?? null },
    changes: diffObjects({ [plan.listKey]: plan.existing }, { [plan.listKey]: assignments }),
    warnings: ['Changing a logical interface reconfigures the Edge network stack for that interface; calls on its trunks can drop.'],
    ...extra,
  }, { allowUnknown: true });
  if (!result.dryRun) {
    const after = await readOperation(spec, context, 'getTelephonyProvidersEdgeLogicalinterface', { pathParams: plan.pathParams, query: { expand: [plan.listKey] } });
    result.verification = {
      assignments: (after[plan.listKey] || []).map((item) => ({ family: FAMILIES[item.family] || item.family, trunkBase: ref(item.trunkBase) })),
      currentState: after.currentState ?? null,
    };
    const trunks = await fetchAll(spec, context, 'getTelephonyProvidersEdgeTrunks', { pathParams: { edgeId: plan.edge.id }, query: { 'trunkBase.id': plan.trunkBase.id } });
    result.verification.trunkInstances = trunks.entities.map((item) => pick(item, ['id', 'name', 'inService', 'enabled', 'connectedStatus.connected']));
  }
  delete result.response;
  return result;
}

async function commandTrunkAssign(spec, context, options, flags) {
  const plan = await assignmentPlan(spec, context, options);
  if (plan.existing.some((item) => item.trunkBase.id === plan.trunkBase.id && item.family === plan.family)) {
    return { ok: true, dryRun: false, noop: true, note: `${plan.trunkBase.name} is already assigned to ${plan.current.name} for ${FAMILIES[plan.family]}.` };
  }
  const assignments = [...plan.existing, { family: plan.family, trunkBase: await trunkBaseRef(spec, context, plan.trunkBase) }];
  return sendAssignment(spec, context, flags, plan, assignments, {});
}

async function commandTrunkUnassign(spec, context, options, flags) {
  const plan = await assignmentPlan(spec, context, options);
  const assignments = plan.existing.filter((item) => !(item.trunkBase.id === plan.trunkBase.id && item.family === plan.family));
  if (assignments.length === plan.existing.length) return { ok: true, dryRun: false, noop: true, note: `${plan.trunkBase.name} is not assigned to ${plan.current.name} for ${FAMILIES[plan.family]}.` };
  return sendAssignment(spec, context, flags, plan, assignments, {
    safetyExtra: { destructive: true, reasons: [`The ${plan.trunkBase.name} trunk instance on ${plan.edge.name} is torn down; its calls drop.`] },
  });
}

// ---- routing numbers to the far end ----------------------------------------------

async function routeView(spec, context, route) {
  const trunkBases = [];
  for (const reference of route.externalTrunkBases || []) {
    const read = await tryRead(spec, context, 'getTelephonyProvidersEdgesTrunkbasesetting', { pathParams: { trunkBaseSettingsId: reference.id } });
    const trunks = read.ok ? await fetchAll(spec, context, 'getTelephonyProvidersEdgesTrunks', { query: { 'trunkBase.id': reference.id } }) : { entities: [] };
    const enabled = read.ok ? effectiveOf(read.body?.properties, 'trunk_enabled') !== false : null;
    const cloudMedia = isCloudMedia(read.body);
    const inService = trunks.entities.filter((item) => item.inService).length;
    const connected = trunks.entities.filter((item) => item.connectedStatus?.connected).length;
    let usable = false;
    if (read.ok && read.body?.state === 'active' && enabled) usable = trunks.entities.length ? inService > 0 || connected > 0 : cloudMedia;
    trunkBases.push({
      id: reference.id,
      name: read.body?.name ?? reference.name ?? null,
      readable: read.ok,
      trunkType: read.body?.trunkType ?? null,
      state: read.body?.state ?? null,
      enabled,
      cloudMedia,
      instances: trunks.entities.length,
      inService,
      connected,
      usable,
      note: cloudMedia && !trunks.entities.length ? CLOUD_INSTANCE_NOTE : undefined,
    });
  }
  return { id: route.id, name: route.name, enabled: route.enabled !== false, distribution: route.distribution ?? null, classificationTypes: route.classificationTypes || [], trunkBases };
}

async function siteCountry(spec, context, site) {
  if (!site?.location?.id) return null;
  const read = await tryRead(spec, context, 'getLocation', { pathParams: { locationId: site.location.id } });
  return read.ok ? { location: read.body?.name ?? null, country: read.body?.address?.country ?? null } : null;
}

async function commandDialTrace(spec, context, options) {
  const siteId = requireId(requireOption(options, 'site-id'), '--site-id');
  const dialed = String(requireOption(options, 'number')).trim();
  const countryCode = countryDigits(options['country-code']);
  const site = await readOperation(spec, context, 'getTelephonyProvidersEdgesSite', { pathParams: { siteId } });
  const plans = entityArray(await readOperation(spec, context, 'getTelephonyProvidersEdgesSiteNumberplans', { pathParams: { siteId } }));
  const trace = classify(plans, dialed, { countryCode });
  const routes = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesSiteOutboundroutes', { pathParams: { siteId } })).entities;
  const matching = trace.classification ? routes.filter((route) => (route.classificationTypes || []).includes(trace.classification)) : [];
  const views = [];
  for (const route of matching) views.push(await routeView(spec, context, route));
  let fraud;
  if (options['fraud-check']) {
    const read = await tryRead(spec, context, 'getTelephonyPrefixesSimulateCall', { query: { number: trace.normalized || dialed } });
    fraud = read.ok ? read.body : { unavailable: `HTTP ${read.status}` };
  }
  const usable = views.filter((view) => view.enabled && view.trunkBases.some((tb) => tb.usable));
  let verdict;
  if (!trace.classification) verdict = trace.certain ? 'No number plan at this site claims the number: the call is rejected as unroutable.' : `No locally evaluable plan claims the number; ${trace.skippedBeforeMatch.length} plan(s) could not be evaluated (see trace.skippedBeforeMatch).`;
  else if (!matching.length) verdict = `The number is classified "${trace.classification}" but no outbound route at this site carries that classification: the call fails.`;
  else if (!usable.length) verdict = `Classified "${trace.classification}"; route(s) exist but none is enabled with an active, enabled trunk.`;
  else {
    verdict = `Classified "${trace.classification}" by plan "${trace.plan.name}", sent as ${trace.normalized} over route "${usable[0].name}" (${usable[0].distribution || 'SEQUENTIAL'}) to ${usable[0].trunkBases.filter((tb) => tb.usable).map((tb) => tb.name).join(', ')}.`;
    if (!trace.certain) verdict += ' Higher-priority plans could not be evaluated and might claim the number first.';
  }
  const needsCountry = !countryCode && trace.skippedBeforeMatch.some((item) => /CountryCode$/.test(item.matchType || ''));
  const location = needsCountry ? await siteCountry(spec, context, site) : null;
  return {
    ok: true,
    dryRun: false,
    site: ref(site),
    siteLocation: location || undefined,
    trace,
    routes: views,
    fraudCheck: fraud,
    verdict,
    next: needsCountry ? `Rerun with --country-code <calling code of the site country${location?.country ? ` (${location.country})` : ''}>, for example +31 or +1, to evaluate the country code plans.` : undefined,
    caveats: [
      'Evaluated locally: plans are walked in ascending priority, regex plans use JavaScript syntax (Genesys uses Java; exotic constructs may differ).',
      countryCode
        ? `Inter/intra country code plans were evaluated by comparing the E.164 country code with +${countryCode}.`
        : 'Inter/intra country code plans depend on the site country; without --country-code they are listed under skippedBeforeMatch instead of being guessed.',
      views.some((view) => view.trunkBases.some((tb) => tb.note)) ? CLOUD_INSTANCE_NOTE : null,
    ].filter(Boolean),
  };
}

// Genesys ranks plans by their position in the PUT list and rewrites priority to
// match, so the target goes before every plan with the same or a higher priority.
function placeByPriority(plans, target) {
  const others = plans.filter((plan) => plan !== target).sort((left, right) => (Number(left.priority) || 0) - (Number(right.priority) || 0));
  const position = others.findIndex((plan) => (Number(plan.priority) || 0) >= Number(target.priority));
  others.splice(position === -1 ? others.length : position, 0, target);
  return others;
}

async function commandSipRoute(spec, context, options, flags) {
  const siteId = requireId(requireOption(options, 'site-id'), '--site-id');
  const trunkBaseId = requireId(requireOption(options, 'trunk-base-id'), '--trunk-base-id');
  const classification = String(requireOption(options, 'classification')).trim();
  const planName = String(options['plan-name'] || classification);
  const site = await readOperation(spec, context, 'getTelephonyProvidersEdgesSite', { pathParams: { siteId } });
  const trunkBase = await readOperation(spec, context, 'getTelephonyProvidersEdgesTrunkbasesetting', { pathParams: { trunkBaseSettingsId: trunkBaseId } });
  if (trunkBase.trunkType !== 'EXTERNAL') throw new Error(`Trunk base ${trunkBase.name} is ${trunkBase.trunkType}; outbound routes only take EXTERNAL trunk bases.`);

  // 1. Number plan that produces the classification.
  const { writable } = await writableNumberPlans(spec, context, siteId);
  const wanted = numberPlanFromOptions(options, planName, classification);
  const index = writable.findIndex((plan) => String(plan.name).toLowerCase() === planName.toLowerCase());
  let nextPlans = clone(writable);
  let planChange;
  if (index >= 0) {
    const merged = { ...writable[index], ...wanted };
    for (const key of ['match', 'normalizedFormat', 'numbers', 'digitLength']) if (!(key in wanted)) delete merged[key];
    const changes = diffObjects(writable[index], merged).filter((change) => change.path !== 'version');
    if (changes.length) {
      nextPlans[index] = merged;
      if (wanted.priority !== undefined) nextPlans = placeByPriority(nextPlans, merged);
      planChange = { action: 'update', plan: planSummary(merged), changes };
    }
  } else {
    if (wanted.priority === undefined) wanted.priority = Math.max(-1, ...writable.map((plan) => Number(plan.priority) || 0)) + 1;
    nextPlans = placeByPriority([...nextPlans, wanted], wanted);
    planChange = { action: 'create', plan: planSummary(wanted) };
  }

  // Prove locally that the test numbers land on the classification.
  const countryCode = countryDigits(options['country-code']);
  const traces = (options['test-number'] || []).map((number) => classify(nextPlans, number, { countryCode }));
  const misses = traces.filter((trace) => trace.classification !== classification);
  if (misses.length && !options.force) {
    const error = new Error(`Test number(s) would not be classified "${classification}": ${misses.map((trace) => `${trace.dialed} -> ${trace.classification || 'no match'}${trace.plan ? ` (plan "${trace.plan.name}", priority ${trace.plan.priority})` : ''}`).join('; ')}. Give the new plan a lower --priority than the plan that wins, fix the match, or pass --force.`);
    error.problems = misses;
    throw error;
  }

  // 2. Outbound route that carries the classification to the trunk.
  const routes = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesSiteOutboundroutes', { pathParams: { siteId } })).entities;
  const owner = routes.find((route) => (route.classificationTypes || []).includes(classification));
  const routeName = String(options['route-name'] || `${classification} via ${trunkBase.name}`);
  const routeSchema = definitionSchema(spec, 'OutboundRouteBase');
  const trunkRef = { id: trunkBase.id, name: trunkBase.name };
  let routeStep = null;
  if (owner) {
    if ((owner.externalTrunkBases || []).some((item) => item.id === trunkBase.id)) {
      routeStep = { action: 'none', route: { id: owner.id, name: owner.name }, note: 'The route for this classification already uses the trunk.' };
    } else if (!options['add-to-route']) {
      throw new Error(`Classification "${classification}" is already routed by "${owner.name}" (${(owner.externalTrunkBases || []).map((item) => item.name || item.id).join(', ') || 'no trunks'}). Pass --add-to-route to add ${trunkBase.name} to it, or move the classification with "update --resource outbound-route".`);
    } else {
      const body = stripReadOnly(spec, owner, routeSchema);
      body.externalTrunkBases = [...(owner.externalTrunkBases || []).map((item) => ({ id: item.id, name: item.name })), trunkRef];
      body.version = owner.version;
      routeStep = { action: 'update', operationId: 'putTelephonyProvidersEdgesSiteOutboundroute', pathParams: { siteId, outboundRouteId: owner.id }, body, before: owner };
    }
  } else {
    const named = routes.find((route) => String(route.name).toLowerCase() === routeName.toLowerCase());
    if (named) {
      const body = stripReadOnly(spec, named, routeSchema);
      body.classificationTypes = [...new Set([...(named.classificationTypes || []), classification])];
      if (!(named.externalTrunkBases || []).some((item) => item.id === trunkBase.id)) body.externalTrunkBases = [...(named.externalTrunkBases || []).map((item) => ({ id: item.id, name: item.name })), trunkRef];
      body.version = named.version;
      routeStep = { action: 'update', operationId: 'putTelephonyProvidersEdgesSiteOutboundroute', pathParams: { siteId, outboundRouteId: named.id }, body, before: named };
    } else {
      const body = {
        name: routeName,
        classificationTypes: [classification],
        externalTrunkBases: [trunkRef],
        distribution: String(options.distribution || 'SEQUENTIAL').toUpperCase(),
        enabled: !options['route-disabled'],
      };
      routeStep = { action: 'create', operationId: 'postTelephonyProvidersEdgesSiteOutboundroutes', pathParams: { siteId }, body };
    }
  }

  const steps = [];
  if (planChange) {
    steps.push({ name: 'number-plans', operationId: 'putTelephonyProvidersEdgesSiteNumberplans', inputs: { pathParams: { siteId }, body: nextPlans }, extra: { change: planChange, plansAfter: nextPlans.length } });
  }
  if (routeStep && routeStep.action !== 'none') {
    steps.push({
      name: 'outbound-route',
      operationId: routeStep.operationId,
      inputs: { pathParams: routeStep.pathParams, body: routeStep.body },
      extra: { action: routeStep.action, changes: routeStep.before ? diffObjects(stripReadOnly(spec, routeStep.before, routeSchema), routeStep.body).filter((change) => change.path !== 'version') : undefined },
    });
  }
  const summary = {
    site: ref(site),
    trunkBase: ref(trunkBase),
    classification,
    numberPlan: planChange || { action: 'none', note: 'The number plan already matches.' },
    outboundRoute: routeStep ? { action: routeStep.action, name: routeStep.body?.name || routeStep.route?.name } : null,
    testNumbers: traces,
  };
  const unproven = traces.filter((trace) => trace.classification === classification && !trace.certain);
  if (unproven.length) {
    const blockers = [...new Set(unproven.flatMap((trace) => trace.skippedBeforeMatch.map((item) => `${item.name} (priority ${item.priority})`)))];
    summary.warnings = [`${unproven.map((trace) => trace.dialed).join(', ')} reach "${classification}" only if these earlier plans, which could not be evaluated, do not claim them first: ${blockers.join(', ')}. Pass --country-code for E.164 numbers, or give the new plan a lower --priority than those plans.`];
  }
  if (!steps.length) return { ok: true, dryRun: false, noop: true, ...summary };

  // Dry run: show every step's plan before anything is sent.
  const plans = steps.map((step) => planRequest(spec, context, step.operationId, step.inputs, { step: step.name, ...step.extra }, { allowUnknown: true }));
  const missing = [...new Set(plans.flatMap((planned) => missingConfirmations(planned.plan.safety, flags)))];
  if (missing.length) return { ok: true, dryRun: true, ...summary, steps: plans.map((planned) => planned.plan), missingConfirmations: missing };

  const applied = [];
  for (const step of steps) {
    try {
      const result = await executeRequest(spec, context, step.operationId, step.inputs, flags, { step: step.name, ...step.extra }, { allowUnknown: true });
      applied.push({ step: step.name, status: result.status, contextId: result.contextId });
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      return {
        ok: false,
        dryRun: false,
        ...summary,
        applied,
        failed: { step: step.name, error: error.toJSON() },
        note: applied.length ? `Partially applied: ${applied.map((item) => item.step).join(', ')} succeeded. Fix the cause and rerun; completed steps are detected as already done.` : 'Nothing was changed.',
      };
    }
  }
  const after = await commandDialTraceQuiet(spec, context, siteId, options['test-number'] || [], countryCode);
  return { ok: true, dryRun: false, ...summary, applied, verification: after };
}

async function commandDialTraceQuiet(spec, context, siteId, numbers, countryCode = null) {
  if (!numbers.length) return undefined;
  const plans = entityArray(await readOperation(spec, context, 'getTelephonyProvidersEdgesSiteNumberplans', { pathParams: { siteId } }));
  return numbers.map((number) => classify(plans, number, { countryCode }));
}

// ---- health -------------------------------------------------------------------

const RANK = { ok: 0, info: 0, warn: 1, fail: 2 };

async function commandTrunkDoctor(spec, context, options) {
  const id = requireId(requireOption(options, 'trunk-base-id'), '--trunk-base-id');
  const checks = [];
  const add = (check, status, detail, fix) => checks.push({ check, status, detail, fix });
  const trunkBase = await readOperation(spec, context, 'getTelephonyProvidersEdgesTrunkbasesetting', { pathParams: { trunkBaseSettingsId: id } });
  const metabaseId = trunkBase.trunkMetabase?.id;
  const metabases = await trunkMetabases(spec, context, trunkBase.trunkType || 'EXTERNAL');
  const metabase = metabases.find((item) => item.id === metabaseId);
  const profile = profileForType(metabase?.type);
  const deployment = PROFILES[profile]?.deployment || null;
  const properties = trunkBase.properties || {};

  add('state', trunkBase.state === 'active' ? 'ok' : 'fail', `Trunk base state is ${trunkBase.state}.`);
  add('enabled', effectiveOf(properties, 'trunk_enabled') === false ? 'fail' : 'ok', effectiveOf(properties, 'trunk_enabled') === false ? 'The trunk is disabled (out of service).' : 'The trunk is enabled.', effectiveOf(properties, 'trunk_enabled') === false ? `sip-trunk-update --id ${id} --trunk-enabled true` : undefined);
  add('type', metabase ? 'info' : 'warn', metabase ? `${metabase.name} (${metabase.type}${profile ? `, profile ${profile}` : ''}).` : `Trunk type ${metabaseId} is not listed for this org.`);

  if (metabaseId) {
    const template = await readOperation(spec, context, 'getTelephonyProvidersEdgesTrunkbasesettingsTemplate', { query: { trunkMetabaseId: metabaseId } });
    for (const problem of validateTrunkProperties(properties, template, { allowCustom: true })) add('settings', 'fail', problem);
    const findings = trunkFindings(trunkBase, { profile, template, current: trunkBase });
    for (const problem of findings.errors) add('settings', 'fail', problem);
    for (const warning of findings.warnings) add('settings', 'warn', warning);
    for (const reason of findings.highImpact) add('security', 'warn', reason);
  }
  const passwordReturned = (key) => typeof properties[key]?.value?.instance === 'string' && properties[key].value.instance !== '';
  if (passwordReturned(DIGEST_KEYS.password)) add('outbound digest', 'info', 'Outbound digest credentials are configured (values not shown).');
  else if (hasEffective(properties, DIGEST_KEYS.realm)) add('outbound digest', 'info', `A digest realm (${effectiveOf(properties, DIGEST_KEYS.realm)}) is set but the API returned no password; it may be stored and withheld. If outbound calls get 401/407, re-supply it with --secret-env.`);
  else add('outbound digest', 'info', 'No outbound digest credentials: if the far end challenges outbound calls with 401/407, they fail.');
  if (effectiveOf(properties, INBOUND_DIGEST_KEYS.enabled) === true) {
    const methods = effectiveOf(properties, INBOUND_DIGEST_KEYS.methods) || [];
    add('inbound digest', 'info', `Genesys challenges ${methods.length ? methods.join(', ') : 'no methods'} from the far end (${effectiveOf(properties, INBOUND_DIGEST_KEYS.algorithm) || 'default algorithm'}${hasEffective(properties, INBOUND_DIGEST_KEYS.realm) ? `, realm ${effectiveOf(properties, INBOUND_DIGEST_KEYS.realm)}` : ''}).`);
  } else {
    add('inbound digest', 'info', 'Inbound digest authorization is off: inbound SIP is accepted by source address (access control list and SIP servers).');
  }

  if (deployment === 'cloud') {
    if (trunkBase.inboundSite?.id) {
      const site = await tryRead(spec, context, 'getTelephonyProvidersEdgesSite', { pathParams: { siteId: trunkBase.inboundSite.id } });
      add('inbound site', site.ok ? 'ok' : 'fail', site.ok ? `Inbound calls use site ${site.body.name}.` : `Inbound site ${trunkBase.inboundSite.id} is unreadable (HTTP ${site.status}).`);
    } else {
      add('inbound site', 'warn', 'No inbound site is set.', `sip-trunk-update --id ${id} --inbound-site-id <siteId>`);
    }
  }

  const trunks = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesTrunks', { query: { 'trunkBase.id': id } })).entities;
  if (!trunks.length) {
    if (isCloudMedia(trunkBase)) add('trunk instances', 'info', CLOUD_INSTANCE_NOTE, 'sip-search --date-start <iso> --date-end <iso> --to-user <number>');
    else add('trunk instances', 'fail', 'No trunk instance: the trunk base is not assigned to any Edge logical interface.', `trunk-assign --trunk-base-id ${id} --edge-id <edgeId> --interface-id <logicalInterfaceId>`);
  }
  for (const trunk of trunks) {
    const label = `trunk ${trunk.name}${trunk.edge?.name ? ` on ${trunk.edge.name}` : ''}`;
    if (!trunk.inService) add(label, 'fail', 'Out of service.', 'Check the Edge is in service and the trunk is enabled.');
    else if (trunk.connectedStatus && trunk.connectedStatus.connected === false) add(label, 'fail', `Not connected since ${trunk.connectedStatus.connectedStateTime || 'unknown'}.`);
    else add(label, 'ok', 'In service and connected.');
    for (const option of trunk.optionsStatus || []) {
      add(`${label} OPTIONS ${option.proxyAddress || ''}`.trim(), option.optionState ? 'ok' : 'fail', option.optionState ? 'The far end answers SIP OPTIONS.' : `No answer to SIP OPTIONS${option.errorInfo?.message ? `: ${option.errorInfo.message}` : ''}.`, option.optionState ? undefined : 'Check the far-end firewall/SBC allows Genesys signaling IPs, and the SIP server address, port and transport.');
    }
    for (const register of trunk.registersStatus || []) {
      add(`${label} REGISTER ${register.proxyAddress || ''}`.trim(), register.registerState ? 'ok' : 'fail', register.registerState ? 'Registered.' : `Not registered${register.errorInfo?.message ? `: ${register.errorInfo.message}` : ''}.`);
    }
  }

  let metrics = [];
  if (trunks.length) {
    for (let start = 0; start < trunks.length; start += METRICS_BATCH) {
      const ids = trunks.slice(start, start + METRICS_BATCH).map((item) => item.id).join(',');
      const read = await tryRead(spec, context, 'getTelephonyProvidersEdgesTrunksMetrics', { query: { trunkIds: ids } });
      if (read.ok) metrics = metrics.concat(entityArray(read.body).map((item) => ({ trunk: item.trunk?.name ?? item.trunk?.id, eventTime: item.eventTime, calls: item.calls, qos: item.qos })));
    }
    const mismatches = metrics.reduce((sum, item) => sum + Number(item.qos?.mismatchCount || 0), 0);
    if (mismatches) add('media', 'warn', `${mismatches} QoS mismatch(es) reported: codec or DSCP negotiation differs from the far end.`, 'Align trunk_media_codec with the far end; capture a PCAP with sip-download.');
  }

  const routes = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesOutboundroutes', { query: { 'externalTrunkBases.ids': id } })).entities
    .filter((route) => (route.externalTrunkBases || []).some((item) => item.id === id));
  if (trunkBase.trunkType === 'EXTERNAL') {
    if (!routes.length) add('outbound routes', 'warn', 'No outbound route sends calls over this trunk.', `sip-route --site-id <siteId> --trunk-base-id ${id} --classification "<name>" ...`);
    for (const route of routes) {
      const siteId = route.site?.id;
      let missing = [];
      if (siteId) {
        const known = await tryRead(spec, context, 'getTelephonyProvidersEdgesSiteNumberplansClassifications', { pathParams: { siteId } });
        const names = new Set((known.ok && Array.isArray(known.body) ? known.body : []).map(String));
        missing = names.size ? (route.classificationTypes || []).filter((item) => !names.has(String(item))) : [];
      }
      const status = route.enabled === false ? 'warn' : missing.length ? 'warn' : 'ok';
      add(`route ${route.name}${route.site?.name ? ` (${route.site.name})` : ''}`, status,
        `${route.enabled === false ? 'Disabled. ' : ''}Classifications: ${(route.classificationTypes || []).join(', ') || 'none'}.${missing.length ? ` Not produced by the site's number plans: ${missing.join(', ')}.` : ''}`,
        missing.length ? `Add a number plan with sip-route or "create --resource number-plan --site-id ${siteId}".` : undefined);
    }
  }

  const transport = transportKey(trunkBase);
  const tls = (transport && String(effectiveOf(properties, transport)).toUpperCase() === 'TLS')
    || Object.keys(properties).some((key) => /transport|protocol/i.test(key) && String(effectiveOf(properties, key)).toUpperCase() === 'TLS');
  if (tls) {
    const authorities = entityArray(await readOperation(spec, context, 'getTelephonyProvidersEdgesCertificateauthorities'));
    add('TLS', authorities.length ? 'info' : 'warn', authorities.length ? `TLS transport; ${authorities.length} certificate authority(ies) are trusted.` : 'TLS transport but no certificate authority is configured; the far end certificate may not be trusted.', authorities.length ? undefined : 'create --resource certificate-authority --certificate-file ca.pem');
  }

  const worst = checks.reduce((current, item) => (RANK[item.status] > RANK[current] ? item.status : current), 'ok');
  return {
    ok: true,
    dryRun: false,
    trunkBase: pick(trunkBase, ['id', 'name', 'state', 'trunkType', 'trunkMetabase.id', 'inboundSite.name', 'version']),
    profile,
    status: worst,
    checks,
    metrics,
    troubleshooting: [
      `Recent SIP for a call: sip-search --date-start <ISO> --date-end <ISO> --conversation-id <id>`,
      'Packet capture: sip-download --conversation-id <id> --date-start <ISO> --date-end <ISO> --out call.pcap',
      deployment === 'premises' ? 'Network path from the Edge: edge-diagnostic --edge-id <id> --kind tracepath --host <sip server>' : null,
    ].filter(Boolean),
  };
}

async function commandTrunkStatus(spec, context, options) {
  const query = {};
  if (options['trunk-base-id'] !== undefined) query['trunkBase.id'] = requireId(options['trunk-base-id'], '--trunk-base-id');
  if (options['edge-id'] !== undefined) query['edge.id'] = requireId(options['edge-id'], '--edge-id');
  if (options['trunk-type'] !== undefined) query.trunkType = String(options['trunk-type']).toUpperCase();
  const trunks = (await fetchAll(spec, context, 'getTelephonyProvidersEdgesTrunks', { query })).entities;
  const rows = trunks.map((trunk) => ({
    id: trunk.id,
    name: trunk.name,
    trunkType: trunk.trunkType,
    trunkBase: trunk.trunkBase?.name ?? trunk.trunkBase?.id ?? null,
    edge: trunk.edge?.name ?? null,
    inService: trunk.inService ?? null,
    connected: trunk.connectedStatus?.connected ?? null,
    options: (trunk.optionsStatus || []).map((item) => ({ proxy: item.proxyAddress, ok: item.optionState, error: item.errorInfo?.message })),
    registers: (trunk.registersStatus || []).map((item) => ({ proxy: item.proxyAddress, ok: item.registerState, error: item.errorInfo?.message })),
  }));
  return {
    ok: true,
    dryRun: false,
    count: rows.length,
    down: rows.filter((row) => row.inService === false || row.connected === false).length,
    trunks: rows,
  };
}

module.exports = {
  commandDialTrace,
  commandSipRoute,
  commandSipTrunkCreate,
  commandSipTrunkUpdate,
  commandTrunkAssign,
  commandTrunkDoctor,
  commandTrunkProperties,
  commandTrunkStatus,
  commandTrunkTypes,
  commandTrunkUnassign,
  resolveMetabase,
};
