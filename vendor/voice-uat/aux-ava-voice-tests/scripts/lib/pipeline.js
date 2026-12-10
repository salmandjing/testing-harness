'use strict';

const { spawnSync } = require('node:child_process');

const FORWARDED_OPTIONS = Object.freeze([
  'slug',
  'round',
  'workspace',
  'voice-dir',
  'mcp-server',
  'expect-org',
  'mcp-config',
  'openai-config',
  'openai-credentials',
]);
const defaultSleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function parseCliJson(text) {
  const body = String(text || '').trim();
  if (!body) return null;
  try {
    return JSON.parse(body);
  } catch {
    const start = body.lastIndexOf('\n{');
    try {
      return JSON.parse(start >= 0 ? body.slice(start + 1) : body.slice(body.indexOf('{')));
    } catch {
      return null;
    }
  }
}

/** Runs one voice-uat command in a child process with the same slug, round, org pin and OpenAI credential flags. */
function cliStepRunner(cliPath, options) {
  const pinned = FORWARDED_OPTIONS.flatMap((key) => (options[key] !== undefined && options[key] !== true ? [`--${key}`, String(options[key])] : []));
  return async (command, extra = []) => {
    const run = spawnSync(process.execPath, [cliPath, command, ...pinned, ...extra], { encoding: 'utf8', env: process.env, maxBuffer: 64 * 1024 * 1024, windowsHide: true });
    return { command, code: run.status ?? 1, json: parseCliJson(run.stdout) };
  };
}

const errorText = (result) => result.json?.error?.message || result.json?.error?.code || `exit code ${result.code}`;
const succeeded = (result) => result.code === 0 && result.json && result.json.ok !== false;

async function runSteps(steps) {
  const done = [];
  for (const step of steps) {
    const outcome = await step();
    done.push(outcome.row);
    if (outcome.stop) return { ok: false, steps: done, stopped_at: outcome.row.step, next: outcome.next };
  }
  return { ok: true, steps: done };
}

/**
 * After run-round finishes:
 *   gc-evidence -> parallel gc-latency-enrich (+ canonical stereo WAV & Layer-0 prep)
 *   -> evidence-pack (Layer-0 validateTrajectory + [SILENCE GAP] timeline)
 *   -> round-judge (Arch D2 unified multimodal audio+telemetry judge)
 *   -> judge-lint -> score (scorecard) -> judge-prompts (single lightweight round-triage prompt)
 *   -> round-persist (immediate --verify in api mode; no 60 s sleep).
 */
async function roundClose({
  runStep,
  confirm = false,
  legRetryMs = null,
  rejudge = false,
  engine = null,
  concurrency = null,
  legacySubagents = false,
  perJudge = null,
  skipPersist = false,
  skipVerify = false,
}) {
  let persistMode = 'api';
  const steps = [
    async () => {
      const evidence = await runStep('gc-evidence');
      const json = evidence.json || {};
      const row = { step: 'Genesys evidence', conversations: json.conversations_found ?? null, slots_matched: json.slots_matched ?? null, slots_unmatched: json.slots_unmatched || [] };
      if (!succeeded(evidence)) return { row: { ...row, error: errorText(evidence) }, stop: true, next: 'Fix the evidence error, then run round-close again.' };
      return { row };
    },
    async () => {
      const latencyArgs = [
        '--download-recordings',
        ...(legRetryMs !== null ? ['--leg-retry-ms', String(legRetryMs)] : []),
        ...(concurrency !== null ? ['--concurrency', String(concurrency)] : []),
      ];
      const latency = await runStep('gc-latency-enrich', latencyArgs);
      const json = latency.json || {};
      const row = { step: 'latency and recordings', slots: json.slots ?? null, dual_leg_pending: json.dual_leg_pending || [] };
      if (!succeeded(latency)) return { row: { ...row, error: errorText(latency) }, stop: true, next: 'Fix the latency error, then run round-close again.' };
      return { row };
    },
    async () => {
      const packs = await runStep('evidence-pack');
      const json = packs.json || {};
      const row = { step: 'evidence packs', slots: Array.isArray(json.slots) ? json.slots.length : json.slots ?? null };
      if (!succeeded(packs)) return { row: { ...row, error: errorText(packs) }, stop: true, next: 'Fix the evidence-pack error, then run round-close again.' };
      return { row };
    },
  ];

  if (legacySubagents) {
    steps.push(async () => {
      const promptArgs = ['--legacy-subagents', ...(perJudge ? ['--per-judge', String(perJudge)] : []), ...(rejudge ? ['--rejudge'] : [])];
      const prompts = await runStep('judge-prompts', promptArgs);
      const json = prompts.json || {};
      const row = { step: 'judge prompts (legacy subagents)', judges: (json.judges || []).map((judge) => ({ file: judge.file, slots: judge.slots })), skipped: json.skipped || null };
      if (!succeeded(prompts)) return { row: { ...row, error: errorText(prompts) }, stop: true, next: 'Fix the judge-prompts error, then run judge-prompts again.' };
      return { row };
    });
  } else {
    steps.push(
      async () => {
        const judgeArgs = [
          ...(rejudge ? ['--rejudge'] : []),
          ...(engine ? ['--engine', String(engine)] : []),
          ...(concurrency !== null ? ['--concurrency', String(concurrency)] : []),
        ];
        const judged = await runStep('round-judge', judgeArgs);
        const json = judged.json || {};
        const row = {
          step: 'unified audio judge',
          engine: json.engine ?? null,
          judged: json.judged ?? null,
          skipped: json.skipped ?? null,
          failed: json.failed ?? null,
          escalated: json.escalated ?? null,
          cost_usd: json.cost_usd ?? null,
        };
        if (!succeeded(judged)) return { row: { ...row, error: errorText(judged) }, stop: true, next: 'Fix the unified audio judge error (or re-run round-judge --slots <ids>), then run round-close again.' };
        return { row };
      },
      async () => {
        const lint = await runStep('judge-lint');
        const json = lint.json || {};
        const failing = (json.results || []).filter((row) => !row.ok).map((row) => ({ slot: row.slot_id || row.slot, errors: (row.errors || []).slice(0, 3) }));
        const row = { step: 'judge lint', slots: json.slots ?? null, failed: json.failed ?? failing.length };
        if (!Array.isArray(json.results)) return { row: { ...row, error: errorText(lint) }, stop: true, next: 'Fix the judge-lint error, then run round-close again.' };
        if (lint.code !== 0 || failing.length) return { row: { ...row, failing }, stop: true, next: 'Re-judge failing slots with round-judge --slots <ids> --rejudge, then run round-finish.' };
        return { row };
      },
      async () => {
        const score = await runStep('score');
        const json = score.json || {};
        const row = { step: 'scorecard', suite_pass: json.suite_pass ?? null, certifies: json.certifies ?? null, totals: json.totals || null };
        if (!succeeded(score)) return { row: { ...row, error: errorText(score) }, stop: true, next: 'Fix the scoring error, then run round-finish.' };
        return { row };
      },
      async () => {
        const prompts = await runStep('judge-prompts');
        const json = prompts.json || {};
        const triageFile = json.triage_file || json.file || json.judges?.[0]?.file || null;
        const row = { step: 'round triage prompt', mode: json.mode || 'round-triage', file: triageFile };
        if (!succeeded(prompts)) return { row: { ...row, error: errorText(prompts) }, stop: true, next: 'Fix the judge-prompts error, then run judge-prompts again.' };
        return { row };
      },
    );
    if (!skipPersist) {
      steps.push(async () => {
        const persist = await runStep('round-persist', confirm ? ['--confirm-apply'] : []);
        const json = persist.json || {};
        persistMode = json.mode || 'api';
        const row = { step: confirm ? 'evaluation records' : 'evaluation records (dry run)', totals: json.totals || null, mode: persistMode };
        if (!succeeded(persist)) return { row: { ...row, error: errorText(persist) }, stop: true, next: 'Fix the persist error (round-persist shows each record), then run round-finish.' };
        return { row };
      });
      if (confirm && !skipVerify) {
        steps.push(async () => {
          if (persistMode === 'off') return { row: { step: 'records verified', skipped: true, reason: 'evaluation_store.mode is off' } };
          // Direct api mode writes synchronously via gc-conversation-schemas / REST: verify immediately with no sleep.
          const check = await runStep('round-persist', ['--verify']);
          const json = check.json || {};
          const row = { step: 'records verified', all_found: json.all_found ?? null, totals: json.totals || null };
          return succeeded(check) ? { row } : { row: { ...row, ...(json.totals ? {} : { error: errorText(check) }) }, stop: false };
        });
      }
    }
  }

  const result = await runSteps(steps);
  if (result.ok) {
    const pending = result.steps.find((row) => row.step === 'latency and recordings')?.dual_leg_pending || [];
    if (legacySubagents) {
      const judges = (result.steps.at(-1)?.judges || []).length;
      result.next = judges
        ? `Launch ${judges} legacy judge subagent${judges === 1 ? '' : 's'} in parallel, then run round-finish --confirm-apply.`
        : 'Nothing to judge. Run round-finish --confirm-apply.';
    } else {
      const triage = result.steps.find((row) => row.step === 'round triage prompt')?.file;
      result.next = confirm
        ? `Run the single lightweight round-triage pass${triage ? ` (${triage})` : ''} to route SDD fixes, then run report (or round-finish --confirm-apply to regenerate the HTML dashboard).`
        : `Dry run for evaluation persistence: re-run round-persist --confirm-apply (or round-finish --confirm-apply) to save records in Genesys and render the HTML report, and review ${triage || 'the round-triage prompt'}.`;
    }
    if (pending.length) {
      result.warning = `Dual-leg recordings were not ready for ${pending.join(', ')}: their latency is duration-based (advisory only). Re-run gc-latency-enrich --download-recordings and round-judge --slots ${pending.join(',')} --rejudge once ready.`;
    }
  }
  return result;
}

/** Lint, score, persist evaluation records (immediate --verify in api mode; no 60 s sleep) and render the HTML report. */
async function roundFinish({ runStep, confirm = false, verify = true, verifyDelayMs = 0, sleep = defaultSleep }) {
  let persistMode = 'api';
  const steps = [
    async () => {
      const lint = await runStep('judge-lint');
      const json = lint.json || {};
      const failing = (json.results || []).filter((row) => !row.ok).map((row) => ({ slot: row.slot_id || row.slot, errors: (row.errors || []).slice(0, 3) }));
      const row = { step: 'judge lint', slots: json.slots ?? null, failed: json.failed ?? failing.length };
      if (!Array.isArray(json.results)) return { row: { ...row, error: errorText(lint) }, stop: true, next: 'Fix the judge-lint error (missing judge files are listed per slot), then run round-finish again.' };
      if (lint.code !== 0 || failing.length) return { row: { ...row, failing }, stop: true, next: 'Re-judge the failing slots with round-judge --slots <ids> --rejudge, then run round-finish again.' };
      return { row };
    },
    async () => {
      const score = await runStep('score');
      const json = score.json || {};
      const row = { step: 'score', suite_pass: json.suite_pass ?? null, certifies: json.certifies ?? null, totals: json.totals || null };
      if (!succeeded(score)) return { row: { ...row, error: errorText(score) }, stop: true, next: 'Fix the scoring error, then run round-finish again.' };
      return { row };
    },
    async () => {
      const persist = await runStep('round-persist', confirm ? ['--confirm-apply'] : []);
      const json = persist.json || {};
      persistMode = json.mode || 'api';
      const row = { step: confirm ? 'evaluation records' : 'evaluation records (dry run)', totals: json.totals || null, mode: persistMode };
      if (!succeeded(persist)) return { row: { ...row, error: errorText(persist) }, stop: true, next: 'Fix the persist error (round-persist shows each record), then run round-finish again.' };
      return { row };
    },
  ];
  if (confirm && verify) {
    steps.push(async () => {
      if (persistMode === 'off') return { row: { step: 'records verified', skipped: true, reason: 'evaluation_store.mode is off' } };
      // No hardcoded 60 s sleep in api/off persistence modes.
      if (verifyDelayMs > 0 && persistMode !== 'api' && persistMode !== 'off') await sleep(verifyDelayMs);
      const check = await runStep('round-persist', ['--verify']);
      const json = check.json || {};
      const row = { step: 'records verified', all_found: json.all_found ?? null, totals: json.totals || null };
      return succeeded(check) ? { row } : { row: { ...row, ...(json.totals ? {} : { error: errorText(check) }) }, stop: false };
    });
  }
  steps.push(async () => {
    const report = await runStep('report');
    const json = report.json || {};
    const first = (json.reports || [])[0] || {};
    const row = { step: 'report', file: json.file || first.file || null, uats_passing: first.uats_passing || null, certified: json.certified ?? null };
    if (!succeeded(report)) return { row: { ...row, error: errorText(report) }, stop: true, next: 'Fix the report error, then run report again.' };
    return { row };
  });
  const result = await runSteps(steps);
  if (result.ok) {
    const verified = result.steps.find((row) => row.step === 'records verified');
    result.next = !confirm
      ? 'Dry run: evaluation records were not sent. Re-run round-finish --confirm-apply to save them in Genesys.'
      : verified && verified.all_found === false
        ? 'Some evaluation records were not read back yet: run round-persist --verify again, then open the report.'
        : 'Open the report for the user. Propose changes from the scorecard themes, or stop if the round passed.';
  }
  return result;
}

module.exports = { FORWARDED_OPTIONS, cliStepRunner, parseCliJson, roundClose, roundFinish };
