'use strict';

// SIP trunk domain logic: external trunk profiles, friendly options mapped
// onto trunk base properties, validation of every property against the live
// metabase template, SIP/security findings, and a local evaluator for site
// number plans (which classification a dialed number gets).
//
// Trunk base properties are a bag keyed by property name. Each entry carries
// its schema (type, enum, pattern, items, required) next to the configured
// value: {"type": "string", "value": {"default": ..., "instance": ...}}. The
// template returned for a metabase is the authority on which keys exist.

const { isSecretKey } = require('./genesys-client');
const { secretLeaves } = require('./secrets');

// Keys confirmed in Genesys's own BYOC provisioning guide and the CX as Code
// trunk base examples. Anything else is set with --set against the template.
const FRIENDLY_PROPERTIES = Object.freeze({
  'trunk-enabled': { key: 'trunk_enabled', kind: 'boolean' },
  'sip-server': { key: 'trunk_transport_serverProxyList', kind: 'list' },
  'allow-ip': { key: 'trunk_access_acl_allowList', kind: 'list' },
  'termination-id': { key: 'trunk_sip_termination_uri', kind: 'string' },
  'digest-realm': { key: 'trunk_sip_authentication_credentials_realm', kind: 'string' },
  'inbound-digest': { key: 'trunk_sip_authorization_enabled', kind: 'boolean' },
  'inbound-digest-realm': { key: 'trunk_sip_authorization_realm', kind: 'string' },
  'inbound-digest-algorithm': { key: 'trunk_sip_authorization_algorithm', kind: 'string' },
  'inbound-digest-methods': { key: 'trunk_sip_authorization_methods_list', kind: 'list' },
  'calling-name': { key: 'trunk_outboundIdentity_callingName', kind: 'string' },
  'calling-name-override': { key: 'trunk_outboundIdentity_callingName_overrideMethod', kind: 'string' },
  'calling-address': { key: 'trunk_outboundIdentity_callingAddress', kind: 'string' },
  'calling-address-override': { key: 'trunk_outboundIdentity_callingAddress_overrideMethod', kind: 'string' },
  'omit-plus-called': { key: 'trunk_outboundIdentity_calledAddress_omitPlusPrefix', kind: 'boolean' },
  'omit-plus-calling': { key: 'trunk_outboundIdentity_callingAddress_omitPlusPrefix', kind: 'boolean' },
  codec: { key: 'trunk_media_codec', kind: 'list' },
  'max-dial-timeout': { key: 'trunk_max_dial_timeout', kind: 'string' },
  dscp: { key: 'trunk_transport_sip_dscp_value', kind: 'integer' },
  'disconnect-idle-rtp': { key: 'trunk_media_disconnect_on_idle_rtp', kind: 'boolean' },
});

const LABEL_KEY = 'trunk_label';
// Outbound: the far end challenges Genesys (401/407) and Genesys answers with these.
const DIGEST_KEYS = Object.freeze({
  realm: 'trunk_sip_authentication_credentials_realm',
  username: 'trunk_sip_authentication_credentials_username',
  password: 'trunk_sip_authentication_credentials_password',
});
// Inbound: Genesys challenges the listed SIP methods the far end sends.
const INBOUND_DIGEST_KEYS = Object.freeze({
  enabled: 'trunk_sip_authorization_enabled',
  realm: 'trunk_sip_authorization_realm',
  algorithm: 'trunk_sip_authorization_algorithm',
  methods: 'trunk_sip_authorization_methods_list',
  username: 'trunk_sip_authorization_credentials_username',
  password: 'trunk_sip_authorization_credentials_password',
});

// --secret-env shortcuts for the digest pairs, so nobody has to spell the
// property path: --secret-env "digest-password=CARRIER_SIP_PASSWORD".
const SECRET_ALIASES = Object.freeze({
  'digest-username': `properties.${DIGEST_KEYS.username}.value.instance`,
  'digest-password': `properties.${DIGEST_KEYS.password}.value.instance`,
  'inbound-digest-username': `properties.${INBOUND_DIGEST_KEYS.username}.value.instance`,
  'inbound-digest-password': `properties.${INBOUND_DIGEST_KEYS.password}.value.instance`,
});
const MASKED_VALUE = /^[*\u2022]+$/;

// Metabase.type values from getTelephonyProvidersEdgesTrunkbasesettingsAvailablemetabases.
const PROFILES = Object.freeze({
  'byoc-carrier': { metabaseType: 'EXTERNAL_BYOC_CARRIER', preferredId: 'external_sip_pcv_byoc_carrier.json', deployment: 'cloud', label: 'BYOC Cloud carrier trunk' },
  'byoc-pbx': { metabaseType: 'EXTERNAL_BYOC_PBX', preferredId: 'external_sip_pcv_byoc_pbx.json', deployment: 'cloud', label: 'BYOC Cloud PBX trunk (SIP to another phone system)' },
  'premises-sip': { metabaseType: 'EXTERNAL', deployment: 'premises', label: 'BYOC Premises external SIP trunk (Edge to carrier, SBC or PBX)' },
});

const IPV4_CIDR = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?:\/(\d{1,2}))?$/;
const IPV6_CIDR = /^[0-9a-f:]+(?:\/(\d{1,3}))?$/i;
const SIP_SERVER = /^(\[[0-9a-f:]+\]|[A-Za-z0-9][A-Za-z0-9.-]*)(?::(\d{1,5}))?$/i;
const E164 = /^\+[1-9]\d{6,14}$/;

function instanceOf(properties, key) {
  return properties?.[key]?.value?.instance;
}

function effectiveOf(properties, key) {
  const value = properties?.[key]?.value;
  if (!value) return undefined;
  return value.instance !== undefined && value.instance !== null ? value.instance : value.default;
}

function hasEffective(properties, key) {
  const value = effectiveOf(properties, key);
  if (value === undefined || value === null || value === '') return false;
  return !Array.isArray(value) || value.length > 0;
}

function setInstance(properties, key, instance) {
  const entry = properties[key] && typeof properties[key] === 'object' ? properties[key] : {};
  properties[key] = { ...entry, value: { ...(entry.value || {}), instance } };
}

/**
 * Genesys PUT replaces the full trunk property bag. Each property needs type plus
 * value.default and value.instance (provisioning guide shape); enum/readonly from
 * GET are stripped so the body is not rejected as malformed syntax.
 */
function instanceForWrite(properties, key) {
  const value = properties?.[key]?.value;
  if (!value) return undefined;
  if (value.instance !== undefined) return value.instance;
  return value.default;
}

function propertiesForTrunkWrite(properties, template = null) {
  const output = {};
  for (const [key, entry] of Object.entries(properties || {})) {
    if (!entry || typeof entry !== 'object') continue;
    if (instanceOf(properties, key) === undefined && entry.value?.instance === undefined && entry.value?.default === undefined) {
      continue;
    }
    const sourceValue = entry.value || {};
    const explicitInstance = Object.prototype.hasOwnProperty.call(sourceValue, 'instance');
    const instance = instanceForWrite(properties, key);
    if (instance === undefined) continue;
  // Unset optional fields arrive from GET as default-only (e.g. diagnostic capture end time).
    if (!explicitInstance && (instance === '' || instance === null)) continue;
    if (isSecretKey(key) && typeof instance === 'string' && MASKED_VALUE.test(instance)) continue;
    const meta = template?.properties?.[key] || entry;
    const row = {};
    if (meta?.type ?? entry.type) row.type = meta.type ?? entry.type;
    const value = { instance };
    if (sourceValue.default !== undefined) value.default = sourceValue.default;
    else if (meta?.default !== undefined) value.default = meta.default;
    row.value = value;
    output[key] = row;
  }
  return output;
}

function parseBoolean(raw, name) {
  if (raw === true || raw === false) return raw;
  const text = String(raw).trim().toLowerCase();
  if (text === 'true' || text === 'yes') return true;
  if (text === 'false' || text === 'no') return false;
  throw new Error(`--${name} must be true or false.`);
}

function listValues(raw) {
  return (Array.isArray(raw) ? raw : [raw])
    .flatMap((item) => String(item).split(','))
    .map((item) => item.trim())
    .filter(Boolean);
}

/**
 * The transport (UDP/TCP/TLS) setting is found by its allowed values rather
 * than a fixed key, so it works across trunk types and template revisions.
 */
function transportKey(source) {
  const properties = source?.properties || {};
  return Object.keys(properties).find((key) => {
    const values = (properties[key]?.enum || []).map((item) => String(item).toUpperCase());
    return values.includes('UDP') && values.includes('TLS');
  }) || null;
}

function transportValue(source, raw) {
  const key = transportKey(source);
  if (!key) throw new Error('--transport: this trunk type has no UDP/TCP/TLS setting. Run trunk-properties to see its settings.');
  const wanted = String(raw).trim().toUpperCase();
  const value = source.properties[key].enum.find((item) => String(item).toUpperCase() === wanted);
  if (value === undefined) throw new Error(`--transport must be one of: ${source.properties[key].enum.join(', ')}.`);
  return { key, value };
}

/**
 * Apply the friendly options to a property bag. Each one is checked against
 * the template first, so a key this trunk type does not have is an error
 * rather than a silently ignored setting.
 */
function applyFriendlyProperties(properties, options, template) {
  const applied = [];
  if (options.transport !== undefined && template) {
    const { key, value } = transportValue(template, options.transport);
    setInstance(properties, key, value);
    applied.push({ option: '--transport', property: key });
  }
  for (const [option, definition] of Object.entries(FRIENDLY_PROPERTIES)) {
    if (options[option] === undefined) continue;
    if (template && !template.properties?.[definition.key]) {
      throw new Error(`--${option} sets ${definition.key}, which this trunk type does not have. Run trunk-properties to see its settings.`);
    }
    let value;
    if (definition.kind === 'boolean') value = parseBoolean(options[option], option);
    else if (definition.kind === 'integer') {
      value = Number(options[option]);
      if (!Number.isInteger(value)) throw new Error(`--${option} must be a whole number.`);
    } else if (definition.kind === 'list') value = listValues(options[option]);
    else value = String(options[option]);
    setInstance(properties, definition.key, value);
    applied.push({ option: `--${option}`, property: definition.key });
  }
  return applied;
}

/** Expand digest-username / digest-password shortcuts in --secret-env. */
function expandSecretAliases(expressions = []) {
  return expressions.map((expression) => {
    const separator = String(expression).indexOf('=');
    if (separator <= 0) return expression;
    const target = String(expression).slice(0, separator).trim();
    return SECRET_ALIASES[target] ? `${SECRET_ALIASES[target]}=${String(expression).slice(separator + 1)}` : expression;
  });
}

function typeMatches(value, type) {
  if (!type) return true;
  if (type === 'string') return typeof value === 'string';
  if (type === 'boolean') return typeof value === 'boolean';
  if (type === 'integer') return Number.isInteger(value);
  if (type === 'number') return typeof value === 'number';
  if (type === 'array') return Array.isArray(value);
  if (type === 'object') return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
  return true;
}

function patternMatches(pattern, value) {
  try {
    return new RegExp(pattern).test(value);
  } catch {
    // Java patterns the JavaScript engine cannot compile are left to the server.
    return true;
  }
}

/**
 * Validate every configured instance against the template schema. Messages
 * name the property and the rule, never the value, because some of these
 * properties are credentials.
 */
function validateTrunkProperties(properties, template, { allowCustom = false } = {}) {
  const errors = [];
  const reference = template?.properties || {};
  for (const [key, entry] of Object.entries(properties || {})) {
    const meta = reference[key];
    if (!meta) {
      if (!allowCustom) errors.push(`${key} is not a setting of this trunk type. Run trunk-properties; custom properties need --allow-custom and Genesys Support direction.`);
      continue;
    }
    const instance = entry?.value?.instance;
    if (instance === undefined || instance === null) continue;
    if (!typeMatches(instance, meta.type)) {
      errors.push(`${key} must be of type ${meta.type}.`);
      continue;
    }
    if (meta.enum && !meta.enum.includes(instance)) errors.push(`${key} must be one of: ${meta.enum.join(', ')}.`);
    if (meta.type === 'string' && meta.pattern && !patternMatches(meta.pattern, instance)) errors.push(`${key} does not match the required pattern ${meta.pattern}.`);
    if (typeof instance === 'number') {
      if (meta.minimum !== undefined && instance < meta.minimum) errors.push(`${key} must be at least ${meta.minimum}.`);
      if (meta.maximum !== undefined && instance > meta.maximum) errors.push(`${key} must be at most ${meta.maximum}.`);
    }
    if (Array.isArray(instance)) {
      const itemType = meta.items?.type;
      if (itemType && instance.some((item) => !typeMatches(item, itemType))) errors.push(`${key} items must be of type ${itemType}.`);
      if (meta.items?.enum) {
        const bad = instance.filter((item) => !meta.items.enum.includes(item));
        if (bad.length) errors.push(`${key} items must be among: ${meta.items.enum.join(', ')}.`);
      }
      if (meta.uniqueItems && new Set(instance.map((item) => JSON.stringify(item))).size !== instance.length) errors.push(`${key} items must be unique.`);
      if (meta.minItems !== undefined && instance.length < meta.minItems) errors.push(`${key} needs at least ${meta.minItems} item(s).`);
      if (meta.maxItems !== undefined && instance.length > meta.maxItems) errors.push(`${key} takes at most ${meta.maxItems} item(s).`);
    }
  }
  for (const [key, meta] of Object.entries(reference)) {
    if (meta?.required === true && !hasEffective(properties, key)) errors.push(`${key} is required by this trunk type.`);
  }
  return errors;
}

function aclProblems(entries) {
  const errors = [];
  for (const entry of entries || []) {
    const text = String(entry);
    const v4 = IPV4_CIDR.exec(text);
    if (v4) {
      if (v4.slice(1, 5).some((octet) => Number(octet) > 255)) errors.push(`SIP access control entry ${text} is not a valid IPv4 address.`);
      if (v4[5] !== undefined && (Number(v4[5]) < 15 || Number(v4[5]) > 32)) errors.push(`SIP access control entry ${text}: subnets larger than /15 are not allowed.`);
      continue;
    }
    if (text.includes(':') && IPV6_CIDR.test(text)) continue;
    errors.push(`SIP access control entry ${text} must be an IP address or CIDR block.`);
  }
  return errors;
}

function sipServerProblems(entries) {
  const errors = [];
  for (const entry of entries || []) {
    const match = SIP_SERVER.exec(String(entry));
    if (!match) errors.push(`SIP server ${entry} must be host, IP or [IPv6], optionally with :port.`);
    else if (match[2] !== undefined && (Number(match[2]) < 1 || Number(match[2]) > 65535)) errors.push(`SIP server ${entry} has an invalid port.`);
  }
  return errors;
}

function keysMatching(properties, pattern) {
  return Object.keys(properties || {}).filter((key) => pattern.test(key));
}

/**
 * SIP and security findings for a trunk base body. errors stop the write;
 * highImpact reasons raise the confirmation class (toll fraud, open ACLs).
 * With current (the stored record), credential completeness is only enforced
 * when the write touches those keys: the API may withhold stored credentials,
 * so their absence in a read says nothing.
 */
function trunkFindings(body, { profile = null, template = null, current = null } = {}) {
  const properties = body?.properties || {};
  const errors = [];
  const warnings = [];
  const highImpact = [];
  const deployment = profile ? PROFILES[profile]?.deployment : null;

  errors.push(...aclProblems(effectiveOf(properties, 'trunk_access_acl_allowList')));
  errors.push(...sipServerProblems(effectiveOf(properties, 'trunk_transport_serverProxyList')));

  const callingAddress = effectiveOf(properties, 'trunk_outboundIdentity_callingAddress');
  if (callingAddress && !E164.test(String(callingAddress)) && !/^sips?:/i.test(String(callingAddress))) {
    errors.push('The calling address (caller ID) must be an E.164 number such as +13175551234, or a SIP URI.');
  }

  const present = (key) => (isSecretKey(key) ? secretLeaves(properties[key]).length > 0 : hasEffective(properties, key));
  const touched = (keys) => !current || keys.some((key) => JSON.stringify(instanceOf(current.properties, key)) !== JSON.stringify(instanceOf(properties, key)));

  for (const key of Object.keys(properties)) {
    const instance = instanceOf(properties, key);
    if (isSecretKey(key) && typeof instance === 'string' && MASKED_VALUE.test(instance)) {
      errors.push(`${key} holds a masked placeholder from the API; re-supply it with --secret-env, or this write would store the mask as the credential.`);
    }
  }

  const outboundMissing = Object.entries(DIGEST_KEYS).filter(([, key]) => !present(key)).map(([name]) => name);
  if (outboundMissing.length && outboundMissing.length < 3 && touched(Object.values(DIGEST_KEYS))) {
    errors.push(`Outbound digest authentication needs realm, user name and password together; missing: ${outboundMissing.join(', ')}.`);
  }

  if (effectiveOf(properties, INBOUND_DIGEST_KEYS.enabled) === true) {
    const inboundMissing = ['username', 'password'].filter((name) => !present(INBOUND_DIGEST_KEYS[name]));
    if (inboundMissing.length && touched([INBOUND_DIGEST_KEYS.enabled, INBOUND_DIGEST_KEYS.username, INBOUND_DIGEST_KEYS.password])) {
      errors.push(`Inbound digest authorization is enabled but missing: ${inboundMissing.join(', ')}. Supply them with --secret-env "inbound-digest-username=<ENV_VAR>" and "inbound-digest-password=<ENV_VAR>".`);
    }
    if (!hasEffective(properties, INBOUND_DIGEST_KEYS.methods)) warnings.push('Inbound digest authorization is enabled but no SIP methods are listed (--inbound-digest-methods INVITE,...): nothing is challenged.');
    if (String(effectiveOf(properties, INBOUND_DIGEST_KEYS.algorithm) || '').toUpperCase() === 'MD5') warnings.push('Inbound digest uses MD5, the weakest algorithm offered; use SHA-256 if the far end supports it.');
  } else if (present(INBOUND_DIGEST_KEYS.username) || present(INBOUND_DIGEST_KEYS.password)) {
    warnings.push('Inbound digest credentials are set but inbound digest authorization is off; add --inbound-digest true to challenge the far end.');
  }

  if (deployment === 'cloud') {
    if (!hasEffective(properties, 'trunk_sip_termination_uri')) {
      warnings.push('No inbound SIP termination identifier: the carrier or PBX cannot address inbound INVITEs to this trunk (FQDN <identifier>.byoc.<region domain> or TGRP).');
    }
    if (!hasEffective(properties, 'trunk_access_acl_allowList') && !hasEffective(properties, 'trunk_transport_serverProxyList')) {
      warnings.push('Neither SIP servers nor an access control allow list is set: inbound SIP from the far end will be rejected.');
    }
    if (!body?.inboundSite?.id) warnings.push('No inbound site: inbound calls and their transfers use a site\'s number plan; set --inbound-site-id.');
  }
  if (!hasEffective(properties, 'trunk_transport_serverProxyList')) {
    warnings.push('No SIP servers or proxies: outbound calls have nowhere to go unless the Request-URI resolves on its own.');
  }
  if (template?.properties?.trunk_media_codec && !hasEffective(properties, 'trunk_media_codec')) {
    errors.push(`The preferred codec list is empty; at least one codec is needed (${(template.properties.trunk_media_codec.items?.enum || ['audio/pcmu', 'audio/pcma']).join(', ')}).`);
  }

  for (const key of keysMatching(properties, /passthrough/i)) {
    if (effectiveOf(properties, key) !== true) continue;
    if (/uui|user.?to.?user/i.test(key)) {
      warnings.push(`${key} is enabled: UUI data travels unencrypted in a SIP header; encrypt anything sensitive before it is set in a flow or script.`);
    } else {
      highImpact.push(`${key} is enabled: the far end can send PSTN calls through Genesys Cloud (toll-fraud exposure). Only for trunks without PSTN access.`);
    }
  }
  for (const key of keysMatching(properties, /acl.*allow.?all|allow.?all/i)) {
    if (effectiveOf(properties, key) === true) highImpact.push(`${key} is enabled: any IP address may send SIP to this trunk.`);
  }
  for (const key of keysMatching(properties, /capture/i)) {
    if (effectiveOf(properties, key) === true) warnings.push(`${key} is enabled: packet and media capture can record secure IVR input and is not allowed in PCI orgs. Use only under Genesys Support direction.`);
  }
  return { errors, warnings, highImpact };
}

/** Rows describing every property a template offers, with the current value where safe. */
function propertyCatalog(template, current = null, search = null) {
  const reverse = new Map(Object.entries(FRIENDLY_PROPERTIES).map(([option, item]) => [item.key, `--${option}`]));
  const transport = transportKey(template);
  if (transport) reverse.set(transport, '--transport');
  const pattern = search ? new RegExp(String(search).replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'i') : null;
  const rows = [];
  for (const [key, meta] of Object.entries(template?.properties || {})) {
    if (pattern && !pattern.test(key) && !pattern.test(String(meta?.title || '')) && !pattern.test(String(meta?.description || ''))) continue;
    const secret = isSecretKey(key);
    const currentInstance = current?.properties?.[key]?.value?.instance;
    rows.push({
      key,
      type: meta?.type ?? null,
      itemsType: meta?.items?.type ?? undefined,
      enum: meta?.enum ?? meta?.items?.enum ?? undefined,
      pattern: meta?.pattern ?? undefined,
      required: meta?.required === true,
      default: secret ? undefined : meta?.value?.default,
      current: current ? (secret ? (secretLeaves(currentInstance).length ? '[SET]' : null) : currentInstance) : undefined,
      title: meta?.title ?? undefined,
      friendlyOption: reverse.get(key),
      setWith: secret ? `--secret-env "properties.${key}.value.instance=<ENV_VAR>"` : `--set "properties.${key}.value.instance=<value>"`,
    });
  }
  return rows.sort((left, right) => left.key.localeCompare(right.key));
}

/** The properties whose configured value differs from the template default. */
function nonDefaultProperties(properties) {
  const output = [];
  for (const [key, entry] of Object.entries(properties || {})) {
    const instance = entry?.value?.instance;
    if (instance === undefined || instance === null) continue;
    if (JSON.stringify(instance) === JSON.stringify(entry?.value?.default)) continue;
    output.push({ key, value: isSecretKey(key) ? '[SET]' : instance });
  }
  return output.sort((left, right) => left.key.localeCompare(right.key));
}

// ---- number plan evaluation -------------------------------------------------

function digitsOnly(value) {
  return String(value ?? '').replace(/\D/g, '');
}

function inRange(dialedDigits, start, end) {
  const low = digitsOnly(start);
  const high = digitsOnly(end || start);
  if (!low || dialedDigits.length !== low.length || low.length !== high.length) return false;
  const value = BigInt(dialedDigits);
  return value >= BigInt(low) && value <= BigInt(high);
}

function anchored(pattern) {
  const text = String(pattern);
  return text.startsWith('^') ? text : `^(?:${text})$`;
}

/** --country-code as bare digits ("+31" -> "31"), or null when absent. */
function countryDigits(raw) {
  if (raw === undefined || raw === null || raw === '') return null;
  const text = String(raw).trim();
  if (!/^\+?[1-9]\d{0,2}$/.test(text)) throw new Error('--country-code must be the site country calling code, for example +31 or +1.');
  return text.replace('+', '');
}

/**
 * Does one number plan claim the dialed string? evaluated is false for
 * inter/intra country code plans without the site's country code, for
 * national-format numbers those plans see only after Genesys normalizes them,
 * and for patterns JavaScript cannot compile; those are reported, not guessed.
 */
function planMatches(plan, dialed, { countryCode = null } = {}) {
  const text = String(dialed).trim();
  const digits = digitsOnly(text);
  switch (plan.matchType) {
    case 'intraCountryCode':
    case 'interCountryCode': {
      if (!countryCode) return { evaluated: false, reason: `match type ${plan.matchType} depends on the site country; pass --country-code to evaluate it` };
      if (!text.startsWith('+')) return { evaluated: false, reason: `${plan.matchType} applies to E.164 numbers; Genesys normalizes national-format input with the site country first, so trace the E.164 form` };
      const sameCountry = digits.startsWith(countryCode);
      if (plan.matchType === 'intraCountryCode') return { evaluated: true, matched: sameCountry };
      const listedCodes = (plan.numbers || []).map((range) => digitsOnly(range.start)).filter(Boolean);
      if (listedCodes.length) return { evaluated: true, matched: !sameCountry && listedCodes.some((code) => digits.startsWith(code)) };
      return { evaluated: true, matched: !sameCountry };
    }
    case 'regex': {
      let expression;
      try {
        expression = new RegExp(anchored(plan.match || ''));
      } catch {
        return { evaluated: false, reason: 'pattern is not valid JavaScript regex syntax' };
      }
      if (!expression.test(text)) return { evaluated: true, matched: false };
      const normalized = plan.normalizedFormat ? text.replace(expression, plan.normalizedFormat) : text;
      return { evaluated: true, matched: true, normalized };
    }
    case 'numberList':
      return { evaluated: true, matched: /^[0-9]+$/.test(text) && (plan.numbers || []).some((item) => inRange(digits, item.start, item.end)) };
    case 'e164NumberList':
      return { evaluated: true, matched: text.startsWith('+') && (plan.numbers || []).some((item) => inRange(digits, item.start, item.end)) };
    case 'digitLength': {
      const low = Number(plan.digitLength?.start);
      const high = Number(plan.digitLength?.end ?? plan.digitLength?.start);
      return { evaluated: true, matched: /^[0-9]+$/.test(text) && digits.length >= low && digits.length <= high };
    }
    default:
      return { evaluated: false, reason: `match type ${plan.matchType || 'unknown'} is not evaluated locally` };
  }
}

function orderedPlans(plans) {
  return [...(plans || [])]
    .filter((plan) => !plan.state || plan.state === 'active')
    .sort((left, right) => (left.priority ?? Number.MAX_SAFE_INTEGER) - (right.priority ?? Number.MAX_SAFE_INTEGER));
}

/** Walk the plans in priority order and report the first that claims the number. */
function classify(plans, dialed, settings = {}) {
  const skipped = [];
  for (const plan of orderedPlans(plans)) {
    const result = planMatches(plan, dialed, settings);
    if (!result.evaluated) {
      skipped.push({ name: plan.name, classification: plan.classification, matchType: plan.matchType, priority: plan.priority ?? null, reason: result.reason });
      continue;
    }
    if (result.matched) {
      return {
        dialed: String(dialed),
        plan: { id: plan.id ?? null, name: plan.name, classification: plan.classification, matchType: plan.matchType, priority: plan.priority ?? null },
        classification: plan.classification,
        normalized: result.normalized ?? String(dialed),
        certain: skipped.length === 0,
        skippedBeforeMatch: skipped,
      };
    }
  }
  return { dialed: String(dialed), plan: null, classification: null, certain: skipped.length === 0, skippedBeforeMatch: skipped };
}

/** Build a number plan body from the sip-route match options. */
function numberPlanFromOptions(options, name, classification) {
  const shapes = ['regex', 'number-range', 'e164-range', 'digit-length'].filter((option) => options[option] !== undefined);
  if (shapes.length !== 1) throw new Error('Give exactly one of --regex, --number-range, --e164-range or --digit-length.');
  const plan = { name, classification };
  const ranges = (raw, label, pattern) => listValues(raw).map((item) => {
    const [start, end = start] = item.split('-').map((part) => part.trim());
    if (!pattern.test(start) || !pattern.test(end)) throw new Error(`${label} "${item}" must be start-end with ${label === '--e164-range' ? 'E.164 numbers' : 'digits only'}.`);
    if (digitsOnly(start).length !== digitsOnly(end).length) throw new Error(`${label} "${item}": start and end need the same number of digits.`);
    if (BigInt(digitsOnly(start)) > BigInt(digitsOnly(end))) throw new Error(`${label} "${item}": start is greater than end.`);
    return { start, end };
  });
  if (shapes[0] === 'regex') {
    try {
      new RegExp(anchored(options.regex));
    } catch {
      throw new Error('--regex is not a valid regular expression.');
    }
    plan.matchType = 'regex';
    plan.match = String(options.regex);
    if (options['normalized-format'] !== undefined) plan.normalizedFormat = String(options['normalized-format']);
  } else if (shapes[0] === 'number-range') {
    plan.matchType = 'numberList';
    plan.numbers = ranges(options['number-range'], '--number-range', /^\d{1,20}$/);
  } else if (shapes[0] === 'e164-range') {
    plan.matchType = 'e164NumberList';
    plan.numbers = ranges(options['e164-range'], '--e164-range', E164);
  } else {
    const [start, end = start] = String(options['digit-length']).split('-').map((part) => part.trim());
    if (!/^\d{1,2}$/.test(start) || !/^\d{1,2}$/.test(end) || Number(start) > Number(end)) throw new Error('--digit-length must be min-max digits, for example 4-4.');
    plan.matchType = 'digitLength';
    plan.digitLength = { start, end };
  }
  if (options.priority !== undefined) {
    const priority = Number(options.priority);
    if (!Number.isInteger(priority) || priority < 0) throw new Error('--priority must be a whole number.');
    plan.priority = priority;
  }
  return plan;
}

module.exports = {
  DIGEST_KEYS,
  E164,
  FRIENDLY_PROPERTIES,
  LABEL_KEY,
  PROFILES,
  SECRET_ALIASES,
  aclProblems,
  INBOUND_DIGEST_KEYS,
  applyFriendlyProperties,
  classify,
  countryDigits,
  effectiveOf,
  expandSecretAliases,
  hasEffective,
  instanceOf,
  nonDefaultProperties,
  numberPlanFromOptions,
  orderedPlans,
  planMatches,
  propertyCatalog,
  setInstance,
  sipServerProblems,
  transportKey,
  transportValue,
  trunkFindings,
  validateTrunkProperties,
  propertiesForTrunkWrite,
};
