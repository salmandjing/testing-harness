'use strict';

/**
 * Pure helpers for call routing (no network, no secrets).
 */

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

function digitsOnly(value) {
  return String(value ?? '').replace(/\D/g, '');
}

/**
 * Normalize a phone number toward E.164 for comparison.
 * Returns { e164, valid, input } — valid when a leading + and 8–15 digits remain.
 */
function normalizeE164(input) {
  const raw = String(input ?? '').trim();
  if (!raw) return { input: raw, e164: null, valid: false, reason: 'empty' };
  let digits = digitsOnly(raw);
  if (raw.startsWith('+')) {
    // already international
  } else if (digits.startsWith('00')) {
    digits = digits.slice(2);
  } else if (digits.length === 10) {
    digits = `1${digits}`;
  } else if (digits.startsWith('0') && digits.length >= 10) {
    digits = digits.replace(/^0+/, '');
  }
  const e164 = digits ? `+${digits}` : null;
  const valid = Boolean(e164 && /^\+[1-9]\d{7,14}$/.test(e164));
  return {
    input: raw,
    e164: valid ? e164 : null,
    valid,
    reason: valid ? null : 'expected E.164 (+ and 8–15 digits)',
  };
}

function normalizeForMatch(a, b) {
  const left = normalizeE164(a);
  const right = normalizeE164(b);
  if (left.valid && right.valid) return left.e164 === right.e164;
  return digitsOnly(a) === digitsOnly(b) && digitsOnly(a).length > 0;
}

function dnisEntries(ivr) {
  const list = ivr?.dnis || [];
  return list.map((entry) => (typeof entry === 'string'
    ? { id: null, number: entry, type: null }
    : {
      id: entry?.id || null,
      number: entry?.number ?? entry?.name ?? null,
      type: entry?.type ?? null,
    })).filter((item) => item.number);
}

/** Map each normalized number to the IVR ids that reference it. */
function indexIvrNumbers(ivrs) {
  const index = new Map();
  const duplicates = [];
  for (const ivr of ivrs || []) {
    for (const entry of dnisEntries(ivr)) {
      const norm = normalizeE164(entry.number);
      const key = norm.valid ? norm.e164 : digitsOnly(entry.number);
      if (!key) continue;
      const bucket = index.get(key) || [];
      bucket.push({ ivrId: ivr.id, ivrName: ivr.name, dnisId: entry.id, raw: entry.number });
      index.set(key, bucket);
    }
  }
  for (const [number, owners] of index) {
    const ivrIds = [...new Set(owners.map((o) => o.ivrId))];
    if (ivrIds.length > 1) duplicates.push({ number, owners });
  }
  return { index, duplicates };
}

function findIvrByNumber(ivrs, number) {
  const { index } = indexIvrNumbers(ivrs);
  const norm = normalizeE164(number);
  const key = norm.valid ? norm.e164 : digitsOnly(number);
  return index.get(key) || [];
}

function routesWithoutNumbers(ivrs) {
  return (ivrs || []).filter((ivr) => dnisEntries(ivr).length === 0).map((ivr) => ({
    id: ivr.id,
    name: ivr.name,
  }));
}

function flowRefId(ref) {
  if (!ref) return null;
  if (typeof ref === 'string') return ref;
  return ref.id || null;
}

/**
 * Evaluate whether a schedule group's "open" schedules cover now in its time zone.
 * Uses a lightweight RRULE subset: FREQ=WEEKLY with BYDAY, or one-off DTSTART windows.
 * Holiday and closed lists override open when matched.
 */
function evaluateScheduleGroupOpenNow(group, schedulesById, now = new Date()) {
  if (!group) return { state: 'unknown', reason: 'no schedule group' };
  const tz = group.timeZone || 'UTC';
  let localNow;
  try {
    localNow = new Date(now.toLocaleString('en-US', { timeZone: tz }));
  } catch {
    return { state: 'unknown', reason: `invalid time zone ${tz}` };
  }
  const dayNames = ['SU', 'MO', 'TU', 'WE', 'TH', 'FR', 'SA'];
  const day = dayNames[localNow.getDay()];
  const minutes = localNow.getHours() * 60 + localNow.getMinutes();

  function scheduleMatches(scheduleId) {
    const schedule = schedulesById[scheduleId];
    if (!schedule) return false;
    const start = schedule.start ? new Date(schedule.start) : null;
    const end = schedule.end ? new Date(schedule.end) : null;
    if (start && now < start) return false;
    if (end && now > end) return false;
    const rrule = String(schedule.rrule || '').toUpperCase();
    if (!rrule) return true;
    if (rrule.includes('FREQ=WEEKLY')) {
      const byday = rrule.match(/BYDAY=([A-Z,]+)/);
      if (byday && !byday[1].split(',').includes(day)) return false;
    }
    const byhour = rrule.match(/BYHOUR=([0-9,]+)/);
    const byminute = rrule.match(/BYMINUTE=([0-9,]+)/);
    if (byhour) {
      const hours = byhour[1].split(',').map(Number);
      if (!hours.includes(localNow.getHours())) return false;
    }
    if (byminute) {
      const mins = byminute[1].split(',').map(Number);
      if (!mins.includes(localNow.getMinutes())) return false;
    }
    // Simple daily window encoded as BYHOUR range in rrule text (common Architect export)
    const window = rrule.match(/BYHOUR=(\d+).*BYHOUR=(\d+)/);
    if (window) {
      const from = Number(window[1]) * 60;
      const to = Number(window[2]) * 60 + 59;
      if (minutes < from || minutes > to) return false;
    }
    return true;
  }

  const holidayHit = (group.holidaySchedules || []).some((ref) => scheduleMatches(flowRefId(ref)));
  if (holidayHit) return { state: 'holiday', timeZone: tz, evaluatedAt: now.toISOString() };

  const closedHit = (group.closedSchedules || []).some((ref) => scheduleMatches(flowRefId(ref)));
  if (closedHit) return { state: 'closed', timeZone: tz, evaluatedAt: now.toISOString() };

  const openAlways = !(group.openSchedules || []).length && !(group.closedSchedules || []).length;
  if (openAlways) return { state: 'open', timeZone: tz, evaluatedAt: now.toISOString(), mode: 'always' };

  const openHit = (group.openSchedules || []).some((ref) => scheduleMatches(flowRefId(ref)));
  if (openHit) return { state: 'open', timeZone: tz, evaluatedAt: now.toISOString() };

  return { state: 'closed', timeZone: tz, evaluatedAt: now.toISOString(), mode: 'outside-open-hours' };
}

function isPublishedInboundFlow(flow) {
  if (!flow) return false;
  if (String(flow.type || '').toLowerCase() !== 'inboundcall') return false;
  const published = flow.publishedVersion ?? flow.publishedVersionId ?? flow.publishedVersion?.id;
  if (published) return true;
  return String(flow.state || '').toLowerCase() === 'published';
}

module.exports = {
  UUID,
  dnisEntries,
  evaluateScheduleGroupOpenNow,
  findIvrByNumber,
  flowRefId,
  indexIvrNumbers,
  isPublishedInboundFlow,
  normalizeE164,
  normalizeForMatch,
  routesWithoutNumbers,
};
