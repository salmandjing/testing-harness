'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { SafeError } = require('./scrub');
const { compileBrief } = require('./briefs');
const { DEPTHS } = require('./policy');
const { collectLanguageIssues } = require('./languages');
const { testerOf } = require('./vendors');
const { DIAL_IN_LANES } = require('./tester-config');
const {
  ROUND_ID_PATTERN,
  depthOf,
  effectivePolicy,
  loadConfig,
  loadSuite,
  nextRoundId,
  numberBlock,
  numberSettings,
  parseOnlyList,
  testerCapabilityErrors,
  validateSuiteFiles,
  writeJson,
} = require('./suite');

const CONTACT_COLUMNS = Object.freeze(['contact_key', 'round_id', 'slot_id', 'uat_id', 'attempt', 'test_number', 'title']);
const TYPICAL_CALL_MINUTES = 3;
// A round larger than the number block runs in waves that reuse the block; the runner tells
// slots sharing a number apart by the wave round-contacts loaded last.
const MAX_WAVES = 12;
const WAVE_OVERHEAD_MINUTES = 3;
const ACTIVE_WAVE_FILE = 'active-wave.json';

/** The UAT a smoke round runs when none is named: a barge-in and a silence prove the most of the call path in one call. */
function pickSmokeUat(uats, tester) {
  const coverage = (uat) => {
    const events = Array.isArray(uat.voice_events) ? uat.voice_events : [];
    return (events.some((event) => event.type === 'barge_in') ? 2 : 0) + (events.some((event) => event.type === 'silence') ? 1 : 0);
  };
  const candidates = uats.filter((uat) => !testerCapabilityErrors([uat], tester).length);
  const best = candidates.reduce((top, uat) => (!top || coverage(uat) > coverage(top) ? uat : top), null);
  if (!best) return null;
  const has = { 3: 'a barge-in and a silence', 2: 'a barge-in', 1: 'a silence', 0: 'no voice events' }[coverage(best)];
  return { uat: best, reason: `the first UAT with ${has}` };
}

function planRound({ voiceDir, roundId, only, attempts, avaVersion, purpose = 'iteration', estimateOnly = false }) {
  const config = loadConfig(voiceDir);
  const { suite, uats } = loadSuite(voiceDir);
  const id = roundId || nextRoundId(voiceDir);
  if (!ROUND_ID_PATTERN.test(id)) throw new SafeError('Round ids look like R01.', 'ROUND_ID');
  const roundDir = path.join(voiceDir, 'rounds', id);
  if (fs.existsSync(path.join(roundDir, 'plan.json'))) throw new SafeError(`Round ${id} already has a plan. Use a new round id.`, 'ROUND_EXISTS');

  const tester = testerOf(config);
  let selected = parseOnlyList(only);
  const smokePick = !selected && purpose === 'smoke' ? pickSmokeUat([...uats.values()], tester) : null;
  if (smokePick) selected = [smokePick.uat.id];
  for (const uatId of selected || []) if (!uats.has(uatId)) throw new SafeError(`${uatId} is not in suite.json.`, 'UAT_UNKNOWN');
  const chosen = [...uats.values()].filter((uat) => !selected || selected.includes(uat.id));
  const languageIssues = collectLanguageIssues({ suite, uats: chosen, uatFilter: chosen.map((uat) => uat.id), vendor: tester.vendor });
  const unsupported = languageIssues.filter((issue) => issue.level === 'error');
  if (unsupported.length) {
    throw new SafeError(`Cannot plan a voice round: ${unsupported.length} UAT language(s) are not supported by the ${tester.vendor_label} tester. Run suite-validate for the full list.`, 'UNSUPPORTED_LANGUAGE', {
      issues: unsupported.map((issue) => ({ where: issue.where, input: issue.input, message: issue.message })),
    });
  }
  const capabilityErrors = testerCapabilityErrors(chosen, tester);
  if (capabilityErrors.length) {
    throw new SafeError(`Cannot plan a voice round: ${capabilityErrors.length} UAT(s) need something the ${tester.vendor_label} tester cannot do.`, 'TESTER_CAPABILITY', { errors: capabilityErrors.slice(0, 20) });
  }
  const validation = validateSuiteFiles(voiceDir);
  if (!validation.ok) throw new SafeError(`The suite has ${validation.errors.length} validation error(s); run suite-validate first.`, 'SUITE_INVALID', { errors: validation.errors.slice(0, 20) });
  const attemptsOverride = attempts ? Number(attempts) : smokePick ? 1 : null;
  if (attemptsOverride !== null && !(Number.isInteger(attemptsOverride) && attemptsOverride >= 1 && attemptsOverride <= 7)) {
    throw new SafeError('--attempts must be an integer 1-7.', 'ARG_INVALID');
  }

  const numbers = numberBlock(config);
  // Dial-in calls are placed by the runner and told apart by caller id plus start time, so the caller ids simply repeat.
  const dialIn = tester.dial_in ? require('./dial-in').dialInSettings(config) : null;
  const slots = [];
  let attemptsTrimmed = false;
  for (const uat of chosen) {
    const policy = effectivePolicy(uat, suite, config);
    const runAttempts = attemptsOverride ? Math.min(attemptsOverride, policy.attempts) : policy.attempts;
    if (runAttempts < policy.attempts) attemptsTrimmed = true;
    for (let attempt = 1; attempt <= runAttempts; attempt += 1) {
      const wave = dialIn ? 1 : Math.floor(slots.length / numbers.length) + 1;
      if (wave > MAX_WAVES) throw new SafeError(`The round needs more than ${MAX_WAVES} waves of ${numbers.length} calls; enlarge ${numberSettings(config).key}.count (and the Genesys number plan) or split the round.`, 'NUMBER_BLOCK_FULL');
      slots.push({ slotId: `${uat.id}-A${attempt}`, uatId: uat.id, attempt, testNumber: numbers[slots.length % numbers.length], wave, policy, uat });
    }
  }
  if (!slots.length) throw new SafeError('No UAT matched the selection.', 'ROUND_EMPTY');

  const fullRound = !selected && !attemptsTrimmed;
  const certifies = fullRound && DEPTHS[depthOf(suite)].certifies;
  const contactListId = config?.genesys?.contact_list?.id || '<CONTACT_LIST_ID>';
  const waves = slots[slots.length - 1].wave;
  const contacts = slots.map((slot) => ({
    contactListId,
    wave: slot.wave,
    data: {
      contact_key: `${id}-${slot.slotId}`,
      round_id: id,
      slot_id: slot.slotId,
      uat_id: slot.uatId,
      attempt: String(slot.attempt),
      test_number: slot.testNumber,
      title: String(slot.uat.title).slice(0, 120),
    },
    callable: true,
  }));

  if (!estimateOnly) fs.mkdirSync(path.join(roundDir, 'briefs'), { recursive: true });
  for (const slot of slots) {
    const brief = compileBrief({ uat: slot.uat, policy: slot.policy, suite, config, slot: { roundId: id, slotId: slot.slotId, attempt: slot.attempt, testNumber: slot.testNumber } });
    if (!estimateOnly) writeJson(path.join(roundDir, 'briefs', `${slot.slotId}.json`), brief);
  }
  if (!estimateOnly) writeJson(path.join(roundDir, 'contacts.json'), contacts);

  const capMinutes = slots.reduce((sum, slot) => sum + slot.policy.maxCallSeconds / 60, 0);
  const lanes = Math.max(1, Number(config?.runner?.lanes || 1));
  const wallClockMinutes = (laneCount) => Math.round((slots.length * TYPICAL_CALL_MINUTES) / laneCount) + 2 + (waves - 1) * WAVE_OVERHEAD_MINUTES;
  const moreLanesHelp = dialIn && lanes < DIAL_IN_LANES && slots.length > lanes && numbers.length >= DIAL_IN_LANES;
  const plan = {
    round_id: id,
    created_at: new Date().toISOString(),
    purpose,
    ava_version: avaVersion ?? null,
    ava_agent_id: config?.ava?.test_copy?.agent_id || config?.ava?.agent_id || null,
    depth: depthOf(suite),
    full_round: fullRound,
    certifies,
    tester: { vendor: tester.vendor, model: tester.model, label: `${tester.vendor_label} ${tester.model_label}`, ...(dialIn ? { call_direction: 'dial_in', listener_model: tester.listener_model } : {}) },
    ...(dialIn ? { dial_in: { number: dialIn.number } } : {}),
    lanes,
    waves,
    wave_size: numbers.length,
    slots: slots.map((slot) => ({
      slot_id: slot.slotId,
      uat_id: slot.uatId,
      attempt: slot.attempt,
      test_number: slot.testNumber,
      wave: slot.wave,
      max_call_seconds: slot.policy.maxCallSeconds,
    })),
    estimate: {
      calls: slots.length,
      typical_minutes: Math.round(slots.length * TYPICAL_CALL_MINUTES),
      cap_minutes: Math.round(capMinutes),
      wall_clock_minutes: wallClockMinutes(lanes),
      typical_cost_usd: Number((slots.length * TYPICAL_CALL_MINUTES * tester.usd_per_minute).toFixed(2)),
      cap_cost_usd: Number((capMinutes * tester.usd_per_minute).toFixed(2)),
      usd_per_minute: tester.usd_per_minute,
      price_basis: `${tester.vendor_label} ${tester.model_label}: ${tester.price_basis}`,
    },
    contact_columns: CONTACT_COLUMNS,
    contact_list_id: contactListId,
    ...(smokePick ? { smoke_uat: { id: smokePick.uat.id, title: smokePick.uat.title, reason: smokePick.reason } } : {}),
    warnings: [
      ...(smokePick ? [`Smoke round: ${smokePick.uat.id} (${smokePick.reason}), one attempt; pass --only to pick another.`] : []),
      ...(!dialIn && contactListId.startsWith('<') ? ['config.genesys.contact_list.id is not set: contacts.json carries a placeholder'] : []),
      ...(!certifies ? ['This round cannot certify the suite (subset, reduced attempts or preview depth).'] : []),
      ...(waves > 1 ? [`${slots.length} calls share ${numbers.length} numbers, so the round runs in ${waves} waves: for each wave, campaign off, round-contacts --wave <n>, campaign on, wait until the wave's calls end.`] : []),
      ...(dialIn ? [`Dial-in mode: run-round places the calls itself to ${dialIn.number} (${lanes} at a time); no campaign, contacts or calls relay are involved.`] : []),
      ...(moreLanesHelp ? [`config.runner.lanes is ${lanes}: dial-in calls can run ${DIAL_IN_LANES} at a time (each on its own caller id), about ${wallClockMinutes(DIAL_IN_LANES)} minutes instead of ${wallClockMinutes(lanes)}. Set runner.lanes to ${DIAL_IN_LANES} in config.json and plan again.`] : []),
      ...(tester.blocked ? [`${tester.model}: ${tester.blocked}`] : []),
    ],
  };
  if (estimateOnly) return { roundDir: null, plan };
  writeJson(path.join(roundDir, 'plan.json'), plan);
  writeJson(path.join(roundDir, 'status.json'), { round_id: id, state: 'planned', updated_at: plan.created_at });
  return { roundDir, plan };
}

module.exports = { ACTIVE_WAVE_FILE, CONTACT_COLUMNS, MAX_WAVES, planRound };
