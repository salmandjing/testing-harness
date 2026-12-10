'use strict';

// Dial-in mode settings: GPT-Live calls config.openai.dial_in.number at the Genesys trunk's inbound
// SIP host over TLS, from one caller id per slot (config.openai.numbers).

const { SafeError } = require('./scrub');
const { testerOf } = require('./vendors');

const HOST_PATTERN = /^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/i;
const E164_PATTERN = /^\+[1-9]\d{6,14}$/;
// Published OpenAI SIP signalling ranges; the trunk's inbound allow list admits GPT-Live by these.
const OPENAI_SIP_SOURCE_RANGES = Object.freeze(['13.79.45.80/28', '20.204.17.112/28', '23.98.140.64/28', '40.67.149.176/28', '40.83.204.240/28']);

function isDialIn(config) {
  return Boolean(testerOf(config).dial_in);
}

/** Validated dial-in target; throws naming the config key that is missing or malformed. */
function dialInSettings(config) {
  const block = config?.openai?.dial_in || {};
  const number = String(block.number || '').trim();
  const host = String(block.inbound_host || '').trim().toLowerCase();
  const port = Number(block.port || 5061);
  if (!E164_PATTERN.test(number)) throw new SafeError('config.openai.dial_in.number must be the E.164 test number routed to the inbound UAT flow (for example +442079460120).', 'DIAL_IN_CONFIG');
  if (!HOST_PATTERN.test(host)) throw new SafeError('config.openai.dial_in.inbound_host must be the OpenAI trunk\'s inbound SIP host (<inbound SIP termination identifier>.byoc.<region>.genesys.cloud), without scheme, user or port.', 'DIAL_IN_CONFIG');
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new SafeError('config.openai.dial_in.port must be a TCP port (5061 for TLS).', 'DIAL_IN_CONFIG');
  const callerFirst = String(config?.openai?.numbers?.first || '');
  const callerCount = Number(config?.openai?.numbers?.count || 0);
  if (E164_PATTERN.test(callerFirst) && callerCount > 0) {
    const offset = BigInt(number.slice(1)) - BigInt(callerFirst.slice(1));
    if (offset >= 0n && offset < BigInt(callerCount)) throw new SafeError('config.openai.dial_in.number lies inside config.openai.numbers, the caller ids that tell dial-in calls apart. Pick a number outside that block.', 'DIAL_IN_CONFIG');
  }
  return { number, host, port, providerUrl: `sips:${host}:${port}`, listenerModel: block.listener_model || testerOf(config).listener_model };
}

module.exports = { OPENAI_SIP_SOURCE_RANGES, dialInSettings, isDialIn };
