'use strict';

const fs = require('node:fs');
const path = require('node:path');

function packTurnIndex(sequence, tableTurn) {
  const n = Number(tableTurn);
  return (sequence || []).find((row) => row.turn === n) || null;
}

function sequenceOrder(sequence, turnA, turnB) {
  const a = packTurnIndex(sequence, turnA);
  const b = packTurnIndex(sequence, turnB);
  if (!a || !b) return null;
  const ia = sequence.indexOf(a);
  const ib = sequence.indexOf(b);
  return ia < ib;
}

function extractTurnReferences(text) {
  const out = new Set();
  const re = /\b(?:table\s+)?turn\s+(\d+)\b/gi;
  let m;
  while ((m = re.exec(String(text || ''))) !== null) out.add(Number(m[1]));
  return [...out];
}

function lintJudgeEvidence({ evidence, timeline, authoritative }) {
  const errors = [];
  if (!authoritative || !timeline?.sequence?.length) return errors;
  const text = String(evidence || '');
  if (/\b00:\d{2}[.,]\d/.test(text) && !/\bGenesys\b/i.test(text) && !/\btable turn\b/i.test(text)) {
    errors.push('xai_timestamp_without_genesys_or_table_turn');
  }
  const beforeMatch = text.match(/\bturn\s+(\d+)\b[\s\S]{0,120}\bbefore\b[\s\S]{0,40}\bturn\s+(\d+)\b/i)
    || text.match(/\bbefore\b[\s\S]{0,80}\bturn\s+(\d+)\b[\s\S]{0,120}\bturn\s+(\d+)\b/i);
  if (beforeMatch) {
    const left = Number(beforeMatch[1]);
    const right = Number(beforeMatch[2]);
    const ok = sequenceOrder(timeline.sequence, left, right);
    if (ok === false) errors.push(`turn_order_contradiction: claims turn ${left} before turn ${right}`);
  }
  if (/\breporting turn\s+(\d+)\b/i.test(text)) {
    const rt = Number(text.match(/\breporting turn\s+(\d+)\b/i)[1]);
    const citedPackTurns = extractTurnReferences(text);
    const maxPack = timeline.sequence.filter((row) => row.reporting_turn_index === rt).map((r) => r.turn);
    if (citedPackTurns.length && maxPack.length && !citedPackTurns.some((t) => maxPack.includes(t))) {
      errors.push(`reporting_turn_pack_mismatch: reporting turn ${rt} vs cited table turns ${citedPackTurns.join(',')}`);
    }
  }
  return errors;
}

const TRUSTED_UNIFIED_JUDGE_PATTERN = /^(?:unified-audio-judge(?:[:/@_-].*)?|gpt-realtime-2\.1(?:-mini)?(?:[:/@_-].*)?|gpt-audio-1\.5(?:[:/@_-].*)?)$/i;

function isValidJudgeProvenance(judgedBy) {
  const raw = String(judgedBy || '').trim();
  if (!raw) return false;
  if (TRUSTED_UNIFIED_JUDGE_PATTERN.test(raw)) return true;
  if (raw === 'script' || /write-.*judge/i.test(raw)) return false;
  return true;
}

function lintJudgeFile({ judge, roundDir, slotId, timeline }) {
  const authoritative = Boolean(timeline?.authoritative && timeline?.sequence?.length);
  const errors = [];
  if (roundDir && slotId) {
    const evidencePath = path.join(roundDir, 'evidence', `${slotId}.md`);
    const judgePath = path.join(roundDir, 'judge', `${slotId}.json`);
    if (fs.existsSync(evidencePath) && fs.existsSync(judgePath)) {
      const eStat = fs.statSync(evidencePath);
      const jStat = fs.statSync(judgePath);
      if (jStat.mtimeMs < eStat.mtimeMs - 1000) errors.push('stale_judge_older_than_evidence_pack');
    }
  }
  if (!isValidJudgeProvenance(judge?.judged_by)) {
    errors.push('judge_provenance_invalid');
  }
  if (authoritative) {
    for (const row of judge?.assertions || []) {
      const rowErrors = lintJudgeEvidence({ evidence: row.evidence, timeline, authoritative });
      for (const code of rowErrors) errors.push(`${row.id}: ${code}`);
    }
  }
  return { ok: errors.length === 0, errors, ...(authoritative ? {} : { timeline_skipped: true }) };
}

/**
 * Assertions bound to a metric gate (`metric_gate` in the UAT) must agree with it: the judge may
 * not pass or fail an assertion whose gate was not exercised, nor pass one whose gate failed.
 * Failing an assertion whose gate passed is allowed (the assertion can cover more than the gate)
 * but is reported as a warning so a reviewer checks the reason.
 */
function lintJudgeAgainstGates({ judge, uat, gates }) {
  const errors = [];
  const warnings = [];
  const judged = new Map((judge?.assertions || []).map((item) => [item.id, item.verdict]));
  for (const assertion of uat?.assertions || []) {
    const key = assertion.metric_gate;
    if (!key || !judged.has(assertion.id)) continue;
    const gatePass = gates?.[key]?.pass;
    const verdict = judged.get(assertion.id);
    if (gatePass === undefined) continue;
    if (gatePass === null && (verdict === 'pass' || verdict === 'fail')) {
      errors.push(`${assertion.id}: judge_contradicts_metric_gate (${key} not exercised, judge ${verdict}; use not_exercised)`);
    } else if (gatePass === false && verdict === 'pass') {
      errors.push(`${assertion.id}: judge_contradicts_metric_gate (${key} failed, judge pass)`);
    } else if (gatePass === true && verdict === 'fail') {
      warnings.push(`${assertion.id}: judge_fails_passing_metric_gate (${key} passed; check the evidence names another reason)`);
    }
  }
  return { errors, warnings };
}

function lintRoundJudges(roundDir, planSlots, { gatesForSlot } = {}) {
  const { readJsonIfExists } = require('./suite');
  const rows = [];
  for (const slot of planSlots) {
    if (!fs.existsSync(path.join(roundDir, 'calls', `${slot.slot_id}.json`))) {
      rows.push({ slot_id: slot.slot_id, ok: true, skipped: 'no_call', errors: [] });
      continue;
    }
    const judge = readJsonIfExists(path.join(roundDir, 'judge', `${slot.slot_id}.json`));
    const timeline = readJsonIfExists(path.join(roundDir, 'genesys', `${slot.slot_id}.recording-timeline.json`));
    const result = judge ? lintJudgeFile({ judge, roundDir, slotId: slot.slot_id, timeline }) : { ok: false, errors: ['missing_judge'] };
    if (judge && typeof gatesForSlot === 'function') {
      const context = gatesForSlot(slot);
      if (context) {
        const gateLint = lintJudgeAgainstGates({ judge, uat: context.uat, gates: context.gates });
        result.errors = [...(result.errors || []), ...gateLint.errors];
        if (gateLint.warnings.length) result.warnings = [...(result.warnings || []), ...gateLint.warnings];
        result.ok = result.errors.length === 0;
      }
    }
    rows.push({ slot_id: slot.slot_id, ...result });
  }
  return rows;
}

module.exports = {
  TRUSTED_UNIFIED_JUDGE_PATTERN,
  extractTurnReferences,
  isValidJudgeProvenance,
  lintJudgeAgainstGates,
  lintJudgeEvidence,
  lintJudgeFile,
  lintRoundJudges,
  sequenceOrder,
};