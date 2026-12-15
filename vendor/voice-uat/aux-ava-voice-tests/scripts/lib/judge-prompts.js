'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { SafeError } = require('./scrub');
const { loadConfig, loadSuite, readJsonIfExists } = require('./suite');
const { DIAL_IN_CALLER, DIAL_IN_LABEL, VENDORS } = require('./vendors');
const { ROOT_CAUSE_AREAS } = require('./briefs');
const { DIMENSION_KEYS } = require('./policy');

const TEMPLATE_PATH = path.join(__dirname, '..', '..', 'templates', 'judge-prompt.md');
const PROMPTS_DIR = 'judge-prompts';
const TRIAGE_FILENAME = 'round-triage.md';
const DEFAULT_PER_JUDGE = 4;
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

function languageName(code) {
  const base = String(code || '').split(/[-_]/)[0];
  if (!base) return 'the';
  try {
    return new Intl.DisplayNames(['en'], { type: 'language' }).of(base) || base;
  } catch {
    return base;
  }
}

/** "Friday 27 November 2026 (tomorrow is Saturday 28 November; next Monday is 30 November)" in the AVA's time zone. */
function roundDateText(iso, timeZone) {
  const zone = timeZone || 'UTC';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) throw new SafeError('The round has no usable date (plan.created_at or a call started_at).', 'PLAN_INVALID');
  const format = (value, fields) => new Intl.DateTimeFormat('en-GB', { timeZone: zone, ...fields }).format(value).replace(',', '');
  const weekday = WEEKDAYS.indexOf(new Intl.DateTimeFormat('en-US', { timeZone: zone, weekday: 'short' }).format(date));
  const dayMs = 24 * 3600 * 1000;
  const toMonday = ((8 - weekday) % 7) || 7;
  return `${format(date, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })} (tomorrow is ${format(new Date(date.getTime() + dayMs), { weekday: 'long', day: 'numeric', month: 'long' })}; next Monday is ${format(new Date(date.getTime() + toMonday * dayMs), { day: 'numeric', month: 'long' })})`;
}

function firstCallStart(roundDir, slots) {
  const starts = slots
    .map((slot) => readJsonIfExists(path.join(roundDir, 'calls', `${slot.slot_id}.json`))?.started_at)
    .filter((value) => value && !Number.isNaN(Date.parse(value)))
    .sort();
  return starts[0] || null;
}

/** Slots that need a judge (used by --legacy-subagents opt-in and triage completeness checks). */
function slotsToJudge({ roundDir, plan, only = [], rejudge = false }) {
  const wanted = only.length ? new Set(only) : null;
  const picked = [];
  const skipped = { no_call: [], no_evidence_pack: [], already_judged: [] };
  for (const slot of plan.slots || []) {
    if (wanted && !wanted.has(slot.slot_id)) continue;
    const evidence = path.join(roundDir, 'evidence', `${slot.slot_id}.md`);
    const judge = path.join(roundDir, 'judge', `${slot.slot_id}.json`);
    if (!fs.existsSync(path.join(roundDir, 'calls', `${slot.slot_id}.json`))) skipped.no_call.push(slot.slot_id);
    else if (!fs.existsSync(evidence)) skipped.no_evidence_pack.push(slot.slot_id);
    else if (!rejudge && !wanted && fs.existsSync(judge) && fs.statSync(judge).mtimeMs >= fs.statSync(evidence).mtimeMs - 1000) skipped.already_judged.push(slot.slot_id);
    else picked.push(slot);
  }
  if (wanted) for (const id of wanted) if (!(plan.slots || []).some((slot) => slot.slot_id === id)) throw new SafeError(`Slot ${id} is not in round ${plan.round_id}.`, 'ARG_INVALID');
  return { picked, skipped };
}

function fillTemplate(template, values) {
  let text = template.replace(/^\uFEFF/, '');
  for (const [key, value] of Object.entries(values)) text = text.split(`{${key}}`).join(value);
  const unfilled = text.match(/\{[A-Z][A-Z0-9_]*\}/g);
  if (unfilled) throw new SafeError(`Judge prompt template has unfilled fields: ${[...new Set(unfilled)].join(', ')}.`, 'TEMPLATE_INVALID');
  return text;
}

/**
 * Default mode: emits ONE lightweight round-triage & SDD fix-routing summary prompt
 * over the completed unified-audio-judge judge/*.json verdicts (replacing 9x parallel
 * slot-judging subagents).
 */
function renderRoundTriagePrompt({ voiceDir, roundId, only = [] }) {
  const roundDir = path.join(voiceDir, 'rounds', roundId);
  const plan = readJsonIfExists(path.join(roundDir, 'plan.json'));
  if (!plan?.slots?.length) throw new SafeError(`Round ${roundId} has no plan.json slots.`, 'NO_PLAN');
  const config = loadConfig(voiceDir);
  const { suite, uats } = loadSuite(voiceDir);
  const ava = suite.ava || {};
  const slug = ava.slug || config.ava?.slug || path.basename(path.dirname(voiceDir));
  const wanted = only.length ? new Set(only) : null;
  const targetSlots = (plan.slots || []).filter((slot) => !wanted || wanted.has(slot.slot_id));

  const outDir = path.join(roundDir, PROMPTS_DIR);
  fs.mkdirSync(outDir, { recursive: true });
  for (const name of fs.readdirSync(outDir).filter((file) => /^judge-\d+\.md$/.test(file))) fs.rmSync(path.join(outDir, name));

  const judgedSlots = [];
  const unjudgedSlots = [];
  const noCallSlots = [];
  const rows = [];
  const areaBuckets = Object.fromEntries(ROOT_CAUSE_AREAS.map((area) => [area, []]));
  const attentionSlots = [];
  let totalJudgeCost = 0;
  let escalatedCount = 0;

  for (const slot of targetSlots) {
    const call = readJsonIfExists(path.join(roundDir, 'calls', `${slot.slot_id}.json`));
    if (!call) {
      noCallSlots.push(slot.slot_id);
      continue;
    }
    const judge = readJsonIfExists(path.join(roundDir, 'judge', `${slot.slot_id}.json`));
    if (!judge) {
      unjudgedSlots.push(slot.slot_id);
      continue;
    }
    judgedSlots.push(slot.slot_id);
    totalJudgeCost += Number(judge.judge_cost_usd) || 0;
    if (judge.judge_escalated) escalatedCount += 1;

    const uat = uats.get(slot.uat_id);
    const mustFails = (judge.assertions || []).filter((a) => a.kind === 'must' && a.verdict === 'fail');
    const shouldFails = (judge.assertions || []).filter((a) => a.kind === 'should' && a.verdict === 'fail');
    const voiceFails = DIMENSION_KEYS.filter((dim) => {
      const detail = judge.voice_dimensions?.[dim];
      return detail ? detail.pass === false : false;
    });

    for (const a of [...mustFails, ...shouldFails]) {
      const area = ROOT_CAUSE_AREAS.includes(a.root_cause_area) ? a.root_cause_area : 'instructions';
      areaBuckets[area].push(`${slot.slot_id} ${a.id} (${a.kind}): ${String(a.evidence || '').slice(0, 180)}`);
    }
    for (const imp of judge.improvements || []) {
      if (ROOT_CAUSE_AREAS.includes(imp?.area)) {
        areaBuckets[imp.area].push(`${slot.slot_id}: ${String(imp.change || '').slice(0, 180)}`);
      }
    }

    const needsAttention = mustFails.length > 0 || voiceFails.length > 0 || judge.evaluation_reliable === false || judge.trajectory_passed === false || judge.judge_escalated;
    if (needsAttention) {
      attentionSlots.push({
        slot_id: slot.slot_id,
        uat_title: uat?.title || slot.uat_id,
        reasons: [
          mustFails.length ? `${mustFails.length} must fail(s): ${mustFails.map((a) => a.id).join(',')}` : null,
          voiceFails.length ? `voice fail(s): ${voiceFails.join(',')}` : null,
          judge.trajectory_passed === false ? 'tool trajectory failed' : null,
          judge.evaluation_reliable === false ? `unreliable (${judge.reliability_note || 'see json'})` : null,
          judge.judge_escalated ? `escalated (${(judge.escalation_reasons || []).join(',')})` : null,
        ].filter(Boolean),
      });
    }

    const topArea = mustFails[0]?.root_cause_area || judge.improvements?.[0]?.area || '—';
    rows.push(`| ${slot.slot_id} | ${slot.uat_id} | ${judge.judge_model || judge.judged_by || 'n/a'} | ${judge.judge_escalated ? 'yes' : 'no'} | ${judge.evaluation_reliable === false ? 'NO' : 'yes'} | ${judge.trajectory_passed === null || judge.trajectory_passed === undefined ? 'n/a' : judge.trajectory_passed ? 'pass' : 'FAIL'} | ${voiceFails.length ? voiceFails.join(',') : 'pass'} | ${mustFails.length} | ${topArea} |`);
  }

  const sep = path.sep;
  const promptLines = [
    `# Round Triage & Fix-Routing Prompt — ${roundId} (${ava.name || config.ava?.name || slug})`,
    '',
    `You are performing a **single lightweight round-triage and SDD fix-routing pass** over completed unified multimodal audio+telemetry judge verdicts (\`${voiceDir}${sep}rounds${sep}${roundId}${sep}judge${sep}*.json\`).`,
    'All voice scoring and assertion verdicts have already been produced directly from the call audio + Genesys timeline + Layer-0 tool trajectory by `unified-audio-judge.js`. Do NOT re-judge passing slots from scratch.',
    '',
    '## Round Summary',
    `- Round: **${roundId}** | AVA version: **${plan.ava_version ? `v${plan.ava_version}` : 'unspecified'}** | Language: **${languageName(ava.language || config.genesys?.language)}**`,
    `- Slots judged: **${judgedSlots.length}** | Unjudged: **${unjudgedSlots.length}**${unjudgedSlots.length ? ` (${unjudgedSlots.join(', ')})` : ''} | No call: **${noCallSlots.length}**`,
    `- Escalated to Pass 2: **${escalatedCount}/${judgedSlots.length}** | Total unified judge cost: **$${totalJudgeCost.toFixed(4)} USD**`,
    '',
    '## Per-Slot Unified Judge Verdicts',
    '',
    '| Slot | UAT | Judge Model | Escalated | Reliable | Trajectory | Voice Gates | Must Fails | Top Area |',
    '| --- | --- | --- | --- | --- | --- | --- | --- | --- |',
    ...(rows.length ? rows : ['| (none judged yet) | - | - | - | - | - | - | - | - |']),
    '',
    '## Slots Needing Triage Attention',
    '',
    ...(attentionSlots.length
      ? attentionSlots.map((item) => `- **${item.slot_id}** (${item.uat_title}): ${item.reasons.join('; ')} — inspect \`judge${sep}${item.slot_id}.json\`${fs.existsSync(path.join(roundDir, 'evidence', `${item.slot_id}.md`)) ? ` and \`evidence${sep}${item.slot_id}.md\`` : ''}.`)
      : ['- None: all judged slots passed voice gates, must assertions, and reliability checks.']),
    '',
    '## Findings Grouped by Canonical Root-Cause Area (6 Areas)',
    '',
    ...ROOT_CAUSE_AREAS.flatMap((area) => {
      const items = areaBuckets[area];
      if (!items.length) return [`- **${area}**: none`];
      return [`- **${area}** (${items.length}):`, ...items.slice(0, 8).map((entry) => `  - ${entry}`)];
    }),
    '',
    '## Your Triage Task (Single Pass)',
    `1. Read \`${voiceDir}${sep}rounds${sep}${roundId}${sep}scorecard.md\` (if generated) and inspect the \`judge${sep}<slot>.json\` files for the attention slots above.`,
    '2. Verify any slot marked `evaluation_reliable: false` or flagged by `judge-lint` — recommend a targeted `--only <slot>` re-judge or call re-run only if genuinely corrupted.',
    '3. Synthesize the top 1–5 concrete root causes across the 6 canonical areas (`instructions | flow | voice | tools | knowledge | events`), mapping each to the exact sibling skill (`ava-design`, `gc-architect`, `aux-ava-eleven-empathy`, `ava-knowledge`, `gc-journey-management`, `ava-evaluate`, `ava-critique`).',
    '4. Output a concise, prioritized action plan for the next iteration (or certify the round if all gates pass).',
    '',
  ];

  const triageFile = path.join(outDir, TRIAGE_FILENAME);
  const promptText = promptLines.join('\n');
  fs.writeFileSync(triageFile, promptText, 'utf8');

  return {
    round: roundId,
    mode: 'round_triage',
    triage_file: triageFile,
    judges: [{ file: triageFile, slots: judgedSlots, judged_by: 'round-triage', chars: promptText.length }],
    judged_slots: judgedSlots,
    unjudged_slots: unjudgedSlots,
    skipped: { no_call: noCallSlots, no_evidence_pack: [], already_judged: judgedSlots },
    total_judge_cost_usd: Number(totalJudgeCost.toFixed(4)),
    escalated_count: escalatedCount,
    next: unjudgedSlots.length
      ? `${unjudgedSlots.length} called slot(s) have no judge JSON yet (${unjudgedSlots.join(', ')}): run round-judge first, then open ${triageFile} for the single round-triage pass.`
      : `Run ONE lightweight round-triage pass using ${triageFile}, then run round-finish --confirm-apply.`,
  };
}

/**
 * Generates judge prompt(s) for a round.
 * Default: ONE lightweight round-triage summary prompt over completed unified-audio-judge judge/*.json verdicts.
 * Opt-in (--legacy-subagents / legacySubagents: true): legacy N parallel slot-judging subagent prompts.
 */
function renderJudgePrompts({
  voiceDir,
  roundId,
  perJudge = DEFAULT_PER_JUDGE,
  only = [],
  rejudge = false,
  legacySubagents = false,
  templatePath = TEMPLATE_PATH,
}) {
  if (!legacySubagents) {
    return renderRoundTriagePrompt({ voiceDir, roundId, only });
  }

  const roundDir = path.join(voiceDir, 'rounds', roundId);
  const plan = readJsonIfExists(path.join(roundDir, 'plan.json'));
  if (!plan?.slots?.length) throw new SafeError(`Round ${roundId} has no plan.json slots.`, 'NO_PLAN');
  if (!fs.existsSync(path.join(voiceDir, 'ava-spec.md'))) throw new SafeError('voice-uat/ava-spec.md is missing: judges decide assertions against it (see VOICE_UATS.md).', 'SPEC_MISSING');
  const size = Number(perJudge);
  if (!Number.isInteger(size) || size < 1 || size > 8) throw new SafeError('--per-judge must be a whole number from 1 to 8.', 'ARG_INVALID');
  const config = loadConfig(voiceDir);
  const { suite } = loadSuite(voiceDir);
  const { picked, skipped } = slotsToJudge({ roundDir, plan, only, rejudge });
  const outDir = path.join(roundDir, PROMPTS_DIR);
  fs.mkdirSync(outDir, { recursive: true });
  for (const name of fs.readdirSync(outDir).filter((file) => /^judge-\d+\.md$/.test(file))) fs.rmSync(path.join(outDir, name));
  if (!picked.length) return { round: roundId, mode: 'legacy_subagents', judges: [], skipped, next: 'Nothing to judge: every called slot already has a judge file newer than its evidence pack (pass --rejudge to judge them again).' };

  const template = fs.readFileSync(templatePath, 'utf8');
  const phrases = config.genesys?.end_phrases_are_ava === true ? [] : (config.genesys?.platform_end_phrases || []).filter((phrase) => typeof phrase === 'string' && phrase.trim());  // edit 14
  const ava = suite.ava || {};
  const slug = ava.slug || config.ava?.slug || path.basename(path.dirname(voiceDir));
  const roundDate = roundDateText(firstCallStart(roundDir, picked) || plan.created_at || new Date().toISOString(), config.ava?.timezone || ava.timezone || null);
  const testerVendor = VENDORS[plan.tester?.vendor || 'openai'] || VENDORS.openai;
  const dialIn = plan.tester?.call_direction !== 'genesys_dials';
  const judges = [];
  for (let index = 0; index < picked.length; index += size) {
    const group = picked.slice(index, index + size);
    const number = String(judges.length + 1).padStart(2, '0');
    const judgedBy = `fresh-judge-${slug}-${roundId.toLowerCase()}-${number}`;
    const prompt = fillTemplate(template, {
      ROUND: roundId,
      SLOTS: group.map((slot) => slot.slot_id).join(', '),
      LANGUAGE: languageName(ava.language || config.genesys?.language),
      AVA: ava.name || config.ava?.name || slug,
      COMPANY_PART: ava.company ? ` for ${ava.company}` : '',
      CALLER: dialIn ? DIAL_IN_CALLER : testerVendor.caller,
      CALLER_LABEL: dialIn ? DIAL_IN_LABEL : testerVendor.label,
      FLOW_KIND: dialIn ? 'inbound' : 'outbound',
      V: voiceDir,
      S: path.sep,
      AVA_VERSION: plan.ava_version ? `v${plan.ava_version}` : 'the version under test',
      GOODBYE_PART: phrases.length ? ` (${phrases.map((phrase) => `«${phrase.trim()}»`).join(' or ')})` : '',
      ROUND_DATE: roundDate,
      JUDGED_BY: judgedBy,
    });
    const file = path.join(outDir, `judge-${number}.md`);
    fs.writeFileSync(file, prompt, 'utf8');
    judges.push({ file, slots: group.map((slot) => slot.slot_id), judged_by: judgedBy, chars: prompt.length });
  }
  return {
    round: roundId,
    mode: 'legacy_subagents',
    judges,
    skipped,
    next: `Launch ${judges.length} fresh legacy subagent${judges.length === 1 ? '' : 's'} in parallel, one per file; then run round-finish.`,
  };
}

module.exports = {
  DEFAULT_PER_JUDGE,
  PROMPTS_DIR,
  TEMPLATE_PATH,
  TRIAGE_FILENAME,
  fillTemplate,
  languageName,
  renderJudgePrompts,
  renderRoundTriagePrompt,
  roundDateText,
  slotsToJudge,
};
