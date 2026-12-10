'use strict';

// Pre-flight checks on write bodies. They catch what the API reports late or
// vaguely (overlapping number ranges, a private key pasted as a CA, a
// forwarding target that is neither a number nor a station) and name the
// conflicting record. Errors stop the write; warnings ride along in the plan.

const E164 = /^\+[1-9]\d{6,14}$/;
const EXTENSION_DIGITS = /^\d{1,15}$/;
const DIALABLE = /^\+?[0-9*#]{3,20}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const LARGE_DID_POOL = 10000n;

function digitsOf(number) {
  return BigInt(String(number).replace(/^\+/, ''));
}

function rangeProblems(start, end, label, pattern, patternText) {
  const errors = [];
  if (!pattern.test(String(start ?? ''))) errors.push(`${label} start "${start ?? ''}" is not ${patternText}.`);
  if (!pattern.test(String(end ?? ''))) errors.push(`${label} end "${end ?? ''}" is not ${patternText}.`);
  if (errors.length) return { errors };
  if (String(start).length !== String(end).length) errors.push(`${label} start and end must have the same number of digits.`);
  if (digitsOf(start) > digitsOf(end)) errors.push(`${label} start is greater than its end.`);
  return { errors, size: errors.length ? null : digitsOf(end) - digitsOf(start) + 1n };
}

function overlapping(start, end, pools, startKey, endKey, currentId) {
  const low = digitsOf(start);
  const high = digitsOf(end);
  return pools
    .filter((pool) => pool.id !== currentId && pool[startKey] && pool[endKey])
    .filter((pool) => String(pool[startKey]).length === String(start).length)
    .filter((pool) => digitsOf(pool[startKey]) <= high && low <= digitsOf(pool[endKey]))
    .map((pool) => ({ id: pool.id, name: pool.name, start: pool[startKey], end: pool[endKey] }));
}

async function checkDidPool(body, helpers) {
  const errors = [];
  const warnings = [];
  const range = rangeProblems(body.startPhoneNumber, body.endPhoneNumber, 'DID pool', E164, 'an E.164 number (+ and 7 to 15 digits)');
  errors.push(...range.errors);
  if (!range.errors.length) {
    if (range.size > LARGE_DID_POOL) warnings.push(`The pool spans ${range.size} numbers; check the range is not a typo.`);
    const pools = await helpers.listAll('getTelephonyProvidersEdgesDidpools');
    const clashes = overlapping(body.startPhoneNumber, body.endPhoneNumber, pools, 'startPhoneNumber', 'endPhoneNumber', helpers.currentId);
    if (clashes.length) errors.push(`The range overlaps existing DID pool(s): ${clashes.map((item) => `${item.name} (${item.start}..${item.end})`).join(', ')}.`);
  }
  if (helpers.mode === 'create' && body.provider === 'PURE_CLOUD_VOICE') {
    warnings.push('Genesys Cloud Voice pools are provisioned by Genesys when numbers are ordered; create BYOC pools (provider PURE_CLOUD) here.');
  }
  if (helpers.current?.provider === 'PURE_CLOUD_VOICE') {
    warnings.push('This is a Genesys Cloud Voice pool; the change is usually rejected because Genesys owns these numbers.');
  }
  return { errors, warnings };
}

async function checkExtensionPool(body, helpers) {
  const errors = [];
  const warnings = [];
  const range = rangeProblems(body.startNumber, body.endNumber, 'Extension pool', EXTENSION_DIGITS, 'digits only');
  errors.push(...range.errors);
  if (!range.errors.length) {
    const pools = await helpers.listAll('getTelephonyProvidersEdgesExtensionpools');
    const clashes = overlapping(body.startNumber, body.endNumber, pools, 'startNumber', 'endNumber', helpers.currentId);
    if (clashes.length) errors.push(`The range overlaps existing extension pool(s): ${clashes.map((item) => `${item.name} (${item.start}..${item.end})`).join(', ')}.`);
  }
  return { errors, warnings };
}

function checkCertificate(body, helpers) {
  const errors = [];
  if (/PRIVATE KEY/.test(JSON.stringify(body))) {
    errors.push('The body contains a private key. Certificate authorities take the public CA certificate only; keep the key out of this tool.');
  }
  if (helpers.mode === 'create' && !/-----BEGIN CERTIFICATE-----/.test(String(body.certificate || ''))) {
    errors.push('certificate must be a PEM block starting with -----BEGIN CERTIFICATE-----; load it with --certificate-file.');
  }
  return { errors, warnings: [] };
}

function checkCallForwarding(body) {
  const errors = [];
  const warnings = [];
  let targets = 0;
  (body.calls || []).forEach((route, routeIndex) => {
    (route?.targets || []).forEach((target, targetIndex) => {
      targets += 1;
      const where = `calls[${routeIndex}].targets[${targetIndex}]`;
      if (target?.type === 'PHONENUMBER' && !DIALABLE.test(String(target.value || ''))) errors.push(`${where}.value is not a dialable number.`);
      if (target?.type === 'STATION' && !UUID.test(String(target.value || ''))) errors.push(`${where}.value must be a station id.`);
      if (target?.type === 'PHONENUMBER') warnings.push(`${where} forwards calls to an external number; those calls leave Genesys Cloud and are billed as outbound.`);
    });
  });
  if (body.phoneNumber && !DIALABLE.test(String(body.phoneNumber))) errors.push('phoneNumber is not a dialable number.');
  if (body.enabled === true && !targets && !body.phoneNumber) errors.push('Forwarding is enabled but has no target; add calls[].targets or phoneNumber.');
  return { errors, warnings };
}

async function checkOutboundRoute(body, helpers) {
  const errors = [];
  const warnings = [];
  const classifications = Array.isArray(body.classificationTypes) ? body.classificationTypes : [];
  if (!classifications.length) errors.push('classificationTypes needs at least one number-plan classification.');
  if (classifications.length && helpers.siteId) {
    const known = await helpers.read('getTelephonyProvidersEdgesSiteNumberplansClassifications', { pathParams: { siteId: helpers.siteId } });
    const names = new Set((Array.isArray(known) ? known : []).map(String));
    const unknown = classifications.filter((item) => !names.has(String(item)));
    if (names.size && unknown.length) warnings.push(`Classification(s) not produced by this site's number plans: ${unknown.join(', ')}. Calls with them will not match.`);
  }
  const trunkBases = Array.isArray(body.externalTrunkBases) ? body.externalTrunkBases : [];
  if (body.enabled !== false && !trunkBases.length) errors.push('An enabled outbound route needs at least one externalTrunkBases entry.');
  for (const reference of trunkBases) {
    if (!reference?.id) {
      errors.push('Every externalTrunkBases entry needs an id.');
      continue;
    }
    const found = await helpers.tryRead('getTelephonyProvidersEdgesTrunkbasesetting', { pathParams: { trunkBaseSettingsId: reference.id } });
    if (!found.ok) errors.push(`Trunk base ${reference.id} could not be read (HTTP ${found.status}).`);
    else if (found.body?.trunkType !== 'EXTERNAL') errors.push(`Trunk base ${found.body?.name || reference.id} is ${found.body?.trunkType}; outbound routes only take EXTERNAL trunk bases.`);
  }
  return { errors, warnings };
}

function checkLocation(body) {
  const errors = [];
  const warnings = [];
  const e164 = body.emergencyNumber?.e164 ?? body.emergencyNumber?.number;
  if (e164 && !E164.test(String(e164))) errors.push('emergencyNumber must be an E.164 number (the ELIN or callback number sent with 911/112 calls).');
  if (body.address?.country && !/^[A-Za-z]{2}$/.test(String(body.address.country))) warnings.push('address.country is normally an ISO 3166 alpha-2 code (for example US, GB, DE).');
  return { errors, warnings };
}

const CHECKS = {
  didPool: checkDidPool,
  extensionPool: checkExtensionPool,
  certificate: checkCertificate,
  callForwarding: checkCallForwarding,
  outboundRoute: checkOutboundRoute,
  location: checkLocation,
};

/** Run the resource's check; throws with every error at once, returns warnings. */
async function runChecks(name, body, helpers) {
  if (!name) return [];
  const check = CHECKS[name];
  if (!check) throw new Error(`Unknown body check ${name}.`);
  const { errors, warnings } = await check(body, helpers);
  if (errors.length) {
    const error = new Error(`The request was not sent: ${errors.join(' ')}`);
    error.problems = errors;
    throw error;
  }
  return warnings;
}

module.exports = {
  CHECKS,
  DIALABLE,
  E164,
  overlapping,
  rangeProblems,
  runChecks,
};
