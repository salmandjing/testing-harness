'use strict';

// What still points at a record before it is deleted. The telephony API has
// no reverse index, so each scan asks the listings that can reference the
// record. A scan reports what it covered; anything it could not read is
// listed under "unreadable" instead of being treated as "no references".

const { ApiError, fetchAll, readOperation } = require('./engine');

const SAMPLE = 10;
const SCAN_PAGES = 20;

async function countOf(spec, context, operationId, query = {}, pathParams = {}) {
  const body = await readOperation(spec, context, operationId, { query: { ...query, pageSize: 1, pageNumber: 1 }, pathParams });
  return Number(body?.total ?? (Array.isArray(body?.entities) ? body.entities.length : 0));
}

function brief(item, extra = {}) {
  return { id: item?.id ?? null, name: item?.name ?? null, ...extra };
}

async function guarded(unreadable, label, work) {
  try {
    return await work();
  } catch (error) {
    if (error instanceof ApiError) {
      unreadable.push({ check: label, status: error.status });
      return null;
    }
    throw error;
  }
}

const SCANS = {
  async site(spec, context, id) {
    const references = [];
    const unreadable = [];
    let truncated = false;
    await guarded(unreadable, 'edges', async () => {
      const edges = await fetchAll(spec, context, 'getTelephonyProvidersEdges', { query: { 'site.id': id } });
      truncated = truncated || edges.truncated;
      for (const edge of edges.entities) references.push({ type: 'edge', ...brief(edge, { onlineStatus: edge.onlineStatus ?? null }) });
    });
    await guarded(unreadable, 'phones', async () => {
      const total = await countOf(spec, context, 'getTelephonyProvidersEdgesPhones', { 'site.id': id });
      if (total) references.push({ type: 'phones', count: total });
    });
    await guarded(unreadable, 'outbound routes', async () => {
      const routes = await fetchAll(spec, context, 'getTelephonyProvidersEdgesSiteOutboundroutes', { pathParams: { siteId: id } });
      for (const route of routes.entities) references.push({ type: 'outbound-route', ...brief(route, { enabled: route.enabled ?? null }) });
    });
    await guarded(unreadable, 'sites using it as primary or secondary', async () => {
      const sites = await fetchAll(spec, context, 'getTelephonyProvidersEdgesSites');
      truncated = truncated || sites.truncated;
      for (const site of sites.entities) {
        if (site.id === id) continue;
        const asPrimary = (site.primarySites || []).some((item) => item?.id === id);
        const asSecondary = (site.secondarySites || []).some((item) => item?.id === id);
        if (asPrimary || asSecondary) references.push({ type: 'site', ...brief(site, { role: asPrimary ? 'primary' : 'secondary' }) });
      }
    });
    return { references, unreadable, truncated, note: 'Edges, phones, outbound routes and primary/secondary site lists were scanned. Users whose station or location points at the site are not covered.' };
  },

  async edge(spec, context, id, current) {
    const references = [];
    const unreadable = [];
    if (Number(current?.conversationCount) > 0) references.push({ type: 'active-conversations', count: Number(current.conversationCount) });
    await guarded(unreadable, 'trunks on this Edge', async () => {
      const total = await countOf(spec, context, 'getTelephonyProvidersEdgeTrunks', {}, { edgeId: id });
      if (total) references.push({ type: 'trunks', count: total });
    });
    return {
      references,
      unreadable,
      truncated: false,
      state: { onlineStatus: current?.onlineStatus ?? null, statusCode: current?.statusCode ?? null, callDrainingState: current?.callDrainingState ?? null },
      note: 'Take the Edge out of service (edge-service --in-service false) and let calls drain before deleting it.',
    };
  },

  async edgeGroup(spec, context, id) {
    const references = [];
    const unreadable = [];
    let truncated = false;
    await guarded(unreadable, 'edges', async () => {
      const edges = await fetchAll(spec, context, 'getTelephonyProvidersEdges', { query: { 'edgeGroup.id': id } });
      truncated = edges.truncated;
      for (const edge of edges.entities) references.push({ type: 'edge', ...brief(edge) });
    });
    return { references, unreadable, truncated };
  },

  async trunkBase(spec, context, id) {
    const references = [];
    const unreadable = [];
    let truncated = false;
    await guarded(unreadable, 'trunks', async () => {
      const trunks = await fetchAll(spec, context, 'getTelephonyProvidersEdgesTrunks', { query: { 'trunkBase.id': id } }, { maxPages: SCAN_PAGES });
      truncated = truncated || trunks.truncated;
      for (const trunk of trunks.entities.slice(0, SAMPLE)) references.push({ type: 'trunk', ...brief(trunk, { edge: trunk.edge?.name ?? null }) });
      if (trunks.entities.length > SAMPLE) references.push({ type: 'trunks (more)', count: trunks.entities.length - SAMPLE });
    });
    await guarded(unreadable, 'outbound routes', async () => {
      const routes = await fetchAll(spec, context, 'getTelephonyProvidersEdgesOutboundroutes', { query: { 'externalTrunkBases.ids': id } });
      truncated = truncated || routes.truncated;
      for (const route of routes.entities) {
        if ((route.externalTrunkBases || []).some((item) => item?.id === id)) references.push({ type: 'outbound-route', ...brief(route, { site: route.site?.name ?? null }) });
      }
    });
    await guarded(unreadable, 'edge groups', async () => {
      const groups = await fetchAll(spec, context, 'getTelephonyProvidersEdgesEdgegroups');
      truncated = truncated || groups.truncated;
      for (const group of groups.entities) {
        const asPhoneTrunk = (group.phoneTrunkBases || []).some((item) => item?.id === id);
        const asEdgeTrunk = group.edgeTrunkBaseAssignment?.trunkBase?.id === id;
        if (asPhoneTrunk || asEdgeTrunk) references.push({ type: 'edge-group', ...brief(group) });
      }
    });
    return { references, unreadable, truncated, note: 'Trunks, outbound routes and Edge groups were scanned. Logical interface assignments appear as trunks.' };
  },

  async phoneBase(spec, context, id) {
    const references = [];
    const unreadable = [];
    await guarded(unreadable, 'phones', async () => {
      const total = await countOf(spec, context, 'getTelephonyProvidersEdgesPhones', { 'phoneBaseSettings.id': id });
      if (total) references.push({ type: 'phones', count: total });
    });
    return { references, unreadable, truncated: false };
  },

  async phone(spec, context, id, current) {
    const references = [];
    if (current?.webRtcUser?.id) references.push({ type: 'webrtc-user', id: current.webRtcUser.id, name: current.webRtcUser.name ?? null });
    for (const line of current?.lines || []) {
      if (line?.loggedInUser?.id) references.push({ type: 'logged-in-user', id: line.loggedInUser.id, name: line.loggedInUser.name ?? null });
      if (line?.defaultForUser?.id) references.push({ type: 'default-for-user', id: line.defaultForUser.id, name: line.defaultForUser.name ?? null });
    }
    return { references, unreadable: [], truncated: false, note: 'Users on this phone lose their station; they must pick another phone or a WebRTC station.' };
  },

  async didPool(spec, context, id) {
    const references = [];
    const unreadable = [];
    let truncated = false;
    await guarded(unreadable, 'DIDs in the pool', async () => {
      const dids = await fetchAll(spec, context, 'getTelephonyProvidersEdgesDids', { query: { 'didPool.id': id } }, { maxPages: SCAN_PAGES });
      truncated = dids.truncated;
      const owned = dids.entities.filter((item) => item.owner?.id);
      for (const did of owned.slice(0, SAMPLE)) {
        references.push({ type: 'did', id: did.id, phoneNumber: did.phoneNumber ?? null, ownerType: did.ownerType ?? null, owner: did.owner?.name ?? did.owner?.id ?? null });
      }
      if (owned.length > SAMPLE) references.push({ type: 'dids (more)', count: owned.length - SAMPLE });
    });
    return { references, unreadable, truncated, note: 'Numbers still assigned to users, phones, groups or call routes stop working when the pool is deleted.' };
  },

  async extensionPool(spec, context, id) {
    const references = [];
    const unreadable = [];
    let truncated = false;
    await guarded(unreadable, 'extensions', async () => {
      const extensions = await fetchAll(spec, context, 'getTelephonyProvidersEdgesExtensions', {}, { maxPages: SCAN_PAGES });
      truncated = extensions.truncated;
      const inPool = extensions.entities.filter((item) => item.extensionPool?.id === id && item.owner?.id);
      for (const extension of inPool.slice(0, SAMPLE)) {
        references.push({ type: 'extension', id: extension.id, number: extension.number ?? null, ownerType: extension.ownerType ?? null, owner: extension.owner?.name ?? extension.owner?.id ?? null });
      }
      if (inPool.length > SAMPLE) references.push({ type: 'extensions (more)', count: inPool.length - SAMPLE });
    });
    return { references, unreadable, truncated };
  },

  async location(spec, context, id) {
    const references = [];
    const unreadable = [];
    let truncated = false;
    await guarded(unreadable, 'sites', async () => {
      const sites = await fetchAll(spec, context, 'getTelephonyProvidersEdgesSites', { query: { 'location.id': id } });
      truncated = sites.truncated;
      for (const site of sites.entities) references.push({ type: 'site', ...brief(site) });
    });
    return { references, unreadable, truncated, note: 'Sites were scanned. Users whose work location points here are not covered.' };
  },
};

async function dependencyScan(spec, context, resource, id, current) {
  const scan = SCANS[resource.dependencyScan];
  if (!scan) return { applicable: false };
  return { applicable: true, ...(await scan(spec, context, id, current)) };
}

module.exports = {
  SCANS,
  countOf,
  dependencyScan,
};
