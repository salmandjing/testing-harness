'use strict';

// Allowlisted summary of a raw SIP message (file contents). Never prints credential or identity headers.

const SAFE_VALUE_HEADERS = new Set([
  'via',
  'max-forwards',
  'content-type',
  'content-length',
  'user-agent',
  'server',
  'supported',
  'allow',
  'require',
  'session-expires',
  'min-se',
  'reason',
  'cseq',
  'x-inin-trunkbase',
  'x-inin-site',
]);

function summarizeSipMessage(text) {
  const raw = String(text || '');
  const [head, ...bodyParts] = raw.split(/\r?\n\r?\n/);
  const lines = head.split(/\r?\n/).filter(Boolean);
  const output = [];
  if (lines.length) {
    output.push(`start: ${lines[0].replace(/;[^ ]*(user|pass|token|auth)[^ ]*/gi, ';<param removed>')}`);
  }
  for (const line of lines.slice(1)) {
    const colon = line.indexOf(':');
    if (colon < 1) continue;
    const name = line.slice(0, colon).trim();
    const lower = name.toLowerCase();
    output.push(SAFE_VALUE_HEADERS.has(lower) ? `${name}: ${line.slice(colon + 1).trim()}` : `${name}: <not shown>`);
  }
  const body = bodyParts.join('\n');
  for (const line of body.split(/\r?\n/)) {
    if (!/^(m=|a=rtpmap|a=crypto)/.test(line)) continue;
    output.push(`sdp ${line.startsWith('a=crypto') ? 'a=crypto <not shown>' : line}`);
  }
  const joined = output.join('\n');
  const srtpOffered = /\bRTP\/SAVP\b/.test(joined);
  return { lines: output, srtpOffered };
}

module.exports = { summarizeSipMessage };