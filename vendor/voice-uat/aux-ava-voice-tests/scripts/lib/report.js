'use strict';

const fs = require('node:fs');
const path = require('node:path');
const {
  BASE_THRESHOLDS, CRITICAL_MIN_ATTEMPTS, DEFAULT_METRIC_LIMITS, DEPTHS, DIMENSIONS, DIMENSION_KEYS, EMOTIONAL_LOADS,
  GATE_METRIC_KEYS, LATENCY_ADVISORY_NOTE, LATENCY_ADVISORY_TARGETS, METRIC_LABELS, PRICE_PER_MINUTE_USD, VOICE_PROFILES,
} = require('./policy');
const { SafeError } = require('./scrub');
const { listRoundIds, loadConfig, loadSuite, readJsonIfExists } = require('./suite');
const { skillDir } = require('./dependencies');
const { DIAL_IN_CALLER, DIAL_IN_LABEL, DIAL_IN_LISTENER_MODEL, VENDORS, isDialInModel, testerOf, testerPrice } = require('./vendors');

const DIAL_IN_KIND = 'openai_dial_in';

const BRAND = Object.freeze({
  orange: '#FF451A',
  navy: '#152550',
  azure: '#2243A2',
  arctic: '#B1CADA',
  nimbus: '#F9F8F5',
  nimbusShade: '#F1EFEA',
  patina: '#18CAA8',
  amber: '#F7AD00',
});

const LOGO_FILES = Object.freeze({
  color: 'Genesys Logo_Digital Vector-Full Color.svg',
  white: 'Genesys Logo_Digital Vector-Full Color White.svg',
});

const VERDICTS = Object.freeze({
  pass: { word: 'Pass', icon: '✓', cls: 'pass' },
  fail: { word: 'Fail', icon: '✕', cls: 'fail' },
  incomplete: { word: 'Incomplete', icon: '!', cls: 'inc' },
  awaiting_judgement: { word: 'Awaiting judgement', icon: '…', cls: 'inc' },
  not_run: { word: 'Not run', icon: '–', cls: 'none' },
});

function esc(value) {
  return String(value ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

const CATEGORY_LABELS = Object.freeze({
  functional: 'Functional',
  empathy: 'Empathy',
  voice_cx: 'Voice CX',
  robustness: 'Robustness',
  accessibility: 'Accessibility',
  escalation: 'Escalation',
  safety: 'Safety',
});

const secondsText = (ms, digits = 1) => (Number.isFinite(ms) ? `${(ms / 1000).toFixed(digits)}\u00a0s` : 'n/a');
const categoryLabel = (category) => CATEGORY_LABELS[category] || String(category || '').replace(/_/g, ' ');
const roundNumber = (id) => Number(String(id).replace(/\D/g, '')) || 0;
const versionLabel = (value) => (value === null || value === undefined || value === '' || value === '?' ? 'v?' : `v${value}`);
const shortLabel = (key) => (DIMENSIONS[key] ? DIMENSIONS[key].label.replace(/\s*\(.*\)$/, '') : '');
const verdictOf = (value) => VERDICTS[value] || VERDICTS.incomplete;
const plural = (count, word, many = `${word}s`) => `${count} ${count === 1 ? word : many}`;

function mean(values) {
  const list = values.filter(Number.isFinite);
  return list.length ? list.reduce((sum, value) => sum + value, 0) / list.length : null;
}

function median(values) {
  const list = values.filter(Number.isFinite).sort((left, right) => left - right);
  if (!list.length) return null;
  const middle = Math.floor(list.length / 2);
  return list.length % 2 ? list[middle] : (list[middle - 1] + list[middle]) / 2;
}

function logoDataUri(variant) {
  try {
    const file = path.join(skillDir('genesys-branding'), 'assets', 'logos', 'flagship-primary', LOGO_FILES[variant]);
    const svg = fs.readFileSync(file, 'utf8');
    if (/<script|\son[a-z]+=|javascript:/i.test(svg)) return null;
    return `data:image/svg+xml;base64,${Buffer.from(svg, 'utf8').toString('base64')}`;
  } catch {
    return null;
  }
}

function logoMarkup(variant, cls) {
  const uri = logoDataUri(variant);
  return uri ? `<img class="${cls}" src="${uri}" alt="Genesys">` : `<span class="${cls} wordmark">Genesys</span>`;
}

// ------------------------------------------------------------------------------------------ data

function readJsonDir(dir) {
  const map = new Map();
  if (!fs.existsSync(dir)) return map;
  for (const name of fs.readdirSync(dir).filter((file) => file.endsWith('.json'))) {
    const body = readJsonIfExists(path.join(dir, name));
    if (body) map.set(name.slice(0, -5), body);
  }
  return map;
}

function loadRound(voiceDir, roundId) {
  const dir = path.join(voiceDir, 'rounds', roundId);
  const card = readJsonIfExists(path.join(dir, 'scorecard.json'));
  if (!card) return null;
  return { id: roundId, dir, card, calls: readJsonDir(path.join(dir, 'calls')), genesys: readJsonDir(path.join(dir, 'genesys')) };
}

/** Rounds whose judge verdicts or human reviews changed after scoring: their scorecard is stale. */
function staleScorecardRounds(voiceDir) {
  const roundsDir = path.join(voiceDir, 'rounds');
  if (!fs.existsSync(roundsDir)) return [];
  return fs.readdirSync(roundsDir).filter((roundId) => {
    const dir = path.join(roundsDir, roundId);
    const card = path.join(dir, 'scorecard.json');
    if (!fs.existsSync(card)) return false;
    const scoredAt = fs.statSync(card).mtimeMs + 1000;
    const judgeDir = path.join(dir, 'judge');
    const inputs = [
      ...(fs.existsSync(judgeDir) ? fs.readdirSync(judgeDir).filter((name) => name.endsWith('.json')).map((name) => path.join(judgeDir, name)) : []),
      path.join(dir, 'human-review.json'),
    ];
    return inputs.some((file) => fs.existsSync(file) && fs.statSync(file).mtimeMs > scoredAt);
  });
}

function attemptVerdict(statuses) {
  if (!statuses.length || statuses.every((status) => status === 'not_run')) return 'not_run';
  if (statuses.every((status) => status === 'pass')) return 'pass';
  if (statuses.some((status) => status === 'fail')) return 'fail';
  if (statuses.some((status) => status === 'awaiting_judgement')) return 'awaiting_judgement';
  return 'incomplete';
}

/** One UAT in one round: the scorecard's verdict when the round ran its full attempt count, else the attempts' own verdict (indicative). */
function uatInRound(round, uatId) {
  const attempts = (round.card.attempts || []).filter((attempt) => attempt.uat_id === uatId);
  if (!attempts.length) return null;
  const summary = (round.card.uats || []).find((item) => item.uat_id === uatId) || null;
  const decisive = Boolean(summary) && !summary.partial_round && (summary.status === 'pass' || summary.status === 'fail');
  return { round, attempts, summary, verdict: decisive ? summary.status : attemptVerdict(attempts.map((attempt) => attempt.status)), indicative: !decisive };
}

function latencyOf(attempt) {
  const advisory = attempt.latency_advisory || {};
  const computed = attempt.metrics_computed || {};
  return {
    p90: advisory.response_gap_p90_ms ?? computed.response_gap_p90_ms ?? null,
    deadAir: advisory.max_dead_air_ms ?? computed.max_dead_air_ms ?? null,
    firstWords: advisory.first_agent_words_ms ?? computed.time_to_first_agent_speech_ms ?? null,
    over3s: advisory.gaps_over_3000_ms ?? computed.gaps_over_3000_ms ?? 0,
    thinking: advisory.decomposition?.aggregates?.ava_thinking_p90_ms ?? null,
    perceived: advisory.decomposition?.aggregates?.customer_p90_ms ?? null,
  };
}

function buildReportModel(voiceDir) {
  const config = loadConfig(voiceDir);
  const { suite, uats } = loadSuite(voiceDir);
  const roundsDir = path.join(voiceDir, 'rounds');
  const allRoundDirs = fs.existsSync(roundsDir) ? fs.readdirSync(roundsDir) : [];
  const testIds = listRoundIds(voiceDir).sort((left, right) => roundNumber(left) - roundNumber(right));
  const loaded = testIds.map((id) => loadRound(voiceDir, id));
  const rounds = loaded.filter((round) => round && round.card.purpose !== 'negative_control');
  if (!rounds.length) throw new SafeError('No scored round found. Run score first.', 'NO_SCORECARD');
  const unscored = testIds.filter((id, index) => !loaded[index]);
  const controls = [
    ...allRoundDirs.filter((id) => /^NC\d{2}$/.test(id)).sort().map((id) => loadRound(voiceDir, id)).filter(Boolean),
    ...loaded.filter((round) => round && round.card.purpose === 'negative_control'),
  ];

  const uatIds = Array.isArray(suite.uats) && suite.uats.length ? suite.uats : [...uats.keys()];
  const entries = uatIds.map((uatId) => {
    const uat = uats.get(uatId) || { id: uatId };
    const history = rounds.map((round) => ({ roundId: round.id, cell: uatInRound(round, uatId) }));
    const cells = history.map((item) => item.cell).filter(Boolean);
    const latest = cells.filter((cell) => !['not_run', 'awaiting_judgement'].includes(cell.verdict)).at(-1) || cells.at(-1) || null;
    const summary = latest?.summary || {};
    return {
      id: uatId,
      uat,
      title: uat.title || summary.title || uatId,
      category: uat.category || summary.category || 'functional',
      critical: Boolean(uat.critical ?? summary.critical),
      load: uat.emotional_load || summary.emotional_load || 'neutral',
      history,
      latest,
      verdict: latest ? latest.verdict : 'not_run',
      version: latest ? latest.round.card.ava_version ?? null : null,
    };
  });

  const latestAttempts = entries.flatMap((entry) => (entry.latest ? entry.latest.attempts.map((attempt) => ({
    entry,
    attempt,
    round: entry.latest.round,
    call: entry.latest.round.calls.get(attempt.slot_id) || null,
    genesys: entry.latest.round.genesys.get(attempt.slot_id) || null,
  })) : []));

  const counts = {
    total: entries.length,
    pass: entries.filter((entry) => entry.verdict === 'pass').length,
    fail: entries.filter((entry) => entry.verdict === 'fail').length,
    other: entries.filter((entry) => !['pass', 'fail'].includes(entry.verdict)).length,
  };

  const finalRound = rounds.at(-1);
  const finalVersion = finalRound.card.ava_version ?? null;
  const versionOrder = [...new Set(rounds.map((round) => String(round.card.ava_version ?? '?')))];
  const latestByVersion = {};
  for (const entry of entries.filter((item) => item.latest)) latestByVersion[String(entry.version ?? '?')] = (latestByVersion[String(entry.version ?? '?')] || 0) + 1;
  const mixedVersions = Object.keys(latestByVersion).length > 1;
  const certifyingRound = [...rounds].reverse().find((round) => round.card.certifies && round.card.suite_pass) || null;
  const certified = Boolean(certifyingRound) && String(certifyingRound.card.ava_version ?? '?') === String(finalVersion ?? '?');

  const totals = rounds.reduce((sum, round) => ({
    calls: sum.calls + (round.card.totals?.attempts_called || 0),
    minutes: sum.minutes + (round.card.cost?.minutes || 0),
    usd: sum.usd + (round.card.cost?.usage_usd ?? round.card.cost?.usd ?? 0),
  }), { calls: 0, minutes: 0, usd: 0 });
  const testerLabels = reportTesterLabels(config, rounds);

  const profileThresholds = { ...BASE_THRESHOLDS, ...(VOICE_PROFILES[suite.ava?.voice_profile] || {}), ...(suite.thresholds || {}) };
  const voiceLatest = Object.fromEntries(DIMENSION_KEYS.map((key) => {
    const scores = latestAttempts.map(({ attempt }) => attempt.voice?.[key]?.score).filter(Number.isFinite);
    return [key, { mean: mean(scores), min: scores.length ? Math.min(...scores) : null, threshold: profileThresholds[key], below: latestAttempts.filter(({ attempt }) => attempt.voice?.[key]?.pass === false).length }];
  }));
  const baselineVersion = versionOrder.length > 1 ? versionOrder[0] : null;
  const baselineAttempts = baselineVersion ? rounds.filter((round) => String(round.card.ava_version ?? '?') === baselineVersion).flatMap((round) => round.card.attempts || []) : [];
  const voiceBaseline = baselineAttempts.length ? Object.fromEntries(DIMENSION_KEYS.map((key) => [key, mean(baselineAttempts.map((attempt) => attempt.voice?.[key]?.score))])) : null;
  const voiceMean = mean(DIMENSION_KEYS.map((key) => voiceLatest[key].mean));

  const metricLimits = { ...DEFAULT_METRIC_LIMITS, ...(suite.metric_limits || {}) };
  const gates = GATE_METRIC_KEYS.map((key) => {
    const rows = latestAttempts.map((item) => ({ ...item, metric: item.attempt.metrics?.[key] || null }));
    const exercised = rows.filter((row) => row.metric && (row.metric.pass === true || row.metric.pass === false));
    const values = rows.map((row) => row.metric?.value).filter(Number.isFinite);
    return {
      key,
      label: METRIC_LABELS[key],
      limit: metricLimits[key],
      rows,
      exercised: exercised.length,
      held: exercised.filter((row) => row.metric.pass === true).length,
      failed: exercised.filter((row) => row.metric.pass === false),
      worst: values.length ? Math.max(...values) : null,
    };
  });

  const assertionRows = latestAttempts.flatMap((item) => (item.attempt.assertions || []).map((assertion) => ({ ...item, assertion })));
  const judged = (rows) => rows.filter((row) => row.assertion.verdict === 'pass' || row.assertion.verdict === 'fail');
  const must = judged(assertionRows.filter((row) => row.assertion.kind === 'must'));
  const should = judged(assertionRows.filter((row) => row.assertion.kind === 'should'));
  const outcomes = latestAttempts.filter(({ attempt }) => attempt.outcome && typeof attempt.outcome.pass === 'boolean');

  const latencyRows = entries.filter((entry) => entry.latest).map((entry) => {
    const values = latestAttempts.filter((item) => item.entry === entry).map(({ attempt }) => latencyOf(attempt));
    const pick = (key) => {
      const list = values.map((value) => value[key]).filter(Number.isFinite);
      return list.length ? Math.max(...list) : null;
    };
    return { entry, p90: pick('p90'), deadAir: pick('deadAir'), firstWords: pick('firstWords'), thinking: pick('thinking'), perceived: pick('perceived'), over3s: values.reduce((sum, value) => sum + (value.over3s || 0), 0) };
  });

  const quotes = [];
  for (const depth of [0, 1]) {
    for (const item of latestAttempts) {
      if (quotes.length >= 6) break;
      if (item.entry.verdict !== 'pass' || quotes.some((quote) => quote.entry === item.entry && depth === 0)) continue;
      const text = item.call?.evaluation?.highlights?.[depth];
      if (text && !quotes.some((quote) => quote.text === text)) quotes.push({ text: String(text), entry: item.entry });
    }
  }

  const loopLog = readJsonIfExists(path.join(voiceDir, 'loop-log.json')) || { entries: [] };
  const versions = versionOrder.map((version) => {
    const versionRounds = rounds.filter((round) => String(round.card.ava_version ?? '?') === version);
    return {
      version,
      rounds: versionRounds.map((round) => {
        const attempts = round.card.attempts || [];
        return { id: round.id, purpose: round.card.purpose, total: attempts.length, passed: attempts.filter((attempt) => attempt.status === 'pass').length, failed: attempts.filter((attempt) => attempt.status === 'fail').length };
      }),
      changes: (loopLog.entries || []).filter((item) => versionRounds.some((round) => round.id === item.round_id)),
    };
  });

  const depthName = DEPTHS[suite.depth]?.certifies ? suite.depth : 'standard';
  const depth = DEPTHS[depthName];
  const durations = latestAttempts.map(({ call }) => call?.duration_ms).filter(Number.isFinite);
  const minutesPerCall = durations.length ? mean(durations) / 60000 : 1.5;
  const certificationCalls = entries.reduce((sum, entry) => sum + Math.max(depth.attempts, entry.critical ? CRITICAL_MIN_ATTEMPTS : 0), 0);
  const certification = {
    depth: depthName,
    attempts: depth.attempts,
    passesNeeded: Math.ceil(depth.attempts * depth.successThreshold - 1e-9),
    calls: certificationCalls,
    minutes: certificationCalls * minutesPerCall,
    usd: certificationCalls * minutesPerCall * testerLabels.usdPerMinute,
  };

  const notCertifiedReasons = [];
  if (!certified) {
    if (!rounds.some((round) => round.card.certifies)) notCertifiedReasons.push('No certifying round has run yet: every round tested a subset of the UATs or fewer attempts than the suite depth requires.');
    else if (certifyingRound) notCertifiedReasons.push(`The last certifying pass (${certifyingRound.id}) was on ${versionLabel(certifyingRound.card.ava_version)}, not on the latest version ${versionLabel(finalVersion)}.`);
    else notCertifiedReasons.push('The certifying round did not pass every UAT.');
    const indicative = entries.filter((entry) => entry.latest?.indicative).length;
    if (indicative) notCertifiedReasons.push(`${indicative} of ${entries.length} latest results come from fewer attempts than certification needs (${depth.attempts} per UAT with ${certification.passesNeeded} passing; critical UATs must pass every attempt).`);
    if (mixedVersions) {
      const older = entries.filter((entry) => entry.latest && String(entry.version ?? '?') !== String(finalVersion ?? '?')).length;
      notCertifiedReasons.push(`The latest results span ${Object.entries(latestByVersion).map(([version, count]) => `${versionLabel(version)} (${count})`).join(' and ')}: ${plural(older, 'result')} measured on older versions ${older === 1 ? 'has' : 'have'} not been re-run on ${versionLabel(finalVersion)}.`);
    }
    if (counts.fail) notCertifiedReasons.push(`${entries.filter((entry) => entry.verdict === 'fail').map((entry) => entry.id).join(', ')} still ${counts.fail === 1 ? 'fails' : 'fail'} on the latest attempt.`);
  }

  return {
    voiceDir, config, suite, uats, rounds, unscored, controls, entries, latestAttempts, counts, finalRound, finalVersion, versionOrder,
    latestByVersion, mixedVersions, certifyingRound, certified, totals, profileThresholds, voiceLatest, voiceBaseline, baselineVersion,
    voiceMean, metricLimits, gates, must, should, outcomes, latencyRows, quotes, versions, certification, notCertifiedReasons,
    avaName: suite.ava?.name || config.ava?.name || 'AVA',
    tester: testerLabels,
  };
}

/** Who the AI caller was in these rounds; reports name it only when every round used one vendor and call direction. */
function reportTesterLabels(config, rounds) {
  let configured = null;
  try {
    configured = testerOf(config);
  } catch {
    configured = null;
  }
  const kindOf = (cost) => (cost?.vendor === 'openai' && isDialInModel(cost?.model) ? DIAL_IN_KIND : cost?.vendor || 'xai');
  const kinds = [...new Set(rounds.map((round) => kindOf(round.card.cost)))];
  const kind = kinds.length === 1 ? kinds[0] : null;
  const vendorId = kind === DIAL_IN_KIND ? 'openai' : kind;
  const vendor = vendorId ? VENDORS[vendorId] : null;
  const caller = kind === DIAL_IN_KIND ? DIAL_IN_CALLER : vendor?.caller;
  const scoredBy = kind === DIAL_IN_KIND
    ? `A listener model (${DIAL_IN_LISTENER_MODEL}), from the call recording, right after the call ends`
    : kinds.includes(DIAL_IN_KIND)
      ? 'The AI caller from the call audio as the call ends, or in dial-in rounds a listener model from the call recording'
      : `${caller || 'The AI caller'}, from the call audio, the moment the call ends`;
  return {
    vendor: vendorId,
    kind,
    kinds,
    caller: caller || 'The AI caller',
    callerPossessive: caller ? `${caller}'s` : "The AI caller's",
    vendorLabel: (kind === DIAL_IN_KIND ? DIAL_IN_LABEL : vendor?.label) || 'AI caller',
    vendorShort: vendor?.short_label || 'AI caller',
    scoredBy,
    usdPerMinute: configured?.usd_per_minute ?? (vendorId ? testerPrice({ vendor: vendorId }).usd_per_minute : PRICE_PER_MINUTE_USD),
    priceNote: configured ? `${configured.usd_per_minute.toFixed(2)} USD per minute, ${configured.vendor_label} ${configured.model_label}` : `${PRICE_PER_MINUTE_USD.toFixed(2)} USD per minute, list price`,
  };
}

function architectureSentence(tester) {
  if (tester.kind === DIAL_IN_KIND) return 'OpenAI GPT-Live calls the inbound UAT number from a registered test caller id; run-round places and steers each call over the Live sideband, hangs up after "End of test", and a listener model then scores the call recording.';
  if (tester.kinds?.includes(DIAL_IN_KIND)) return 'Two call paths appear in these rounds: in campaign rounds Genesys dials a test number on its own BYOC trunk to the AI caller and the call webhook is relayed through Genesys; in dial-in rounds OpenAI GPT-Live calls the inbound UAT number and run-round steers it over the Live sideband. Each round\'s scorecard names its caller.';
  if (tester.vendor === 'openai') return 'Genesys dials a test number on its own BYOC trunk to OpenAI, run-round accepts the call with the persona brief, and steers it over a WebSocket after the call webhook is relayed through Genesys.';
  if (tester.vendor === 'xai') return 'Genesys dials a test number on its own BYOC trunk, xAI answers with Grok, and run-round joins the call over a WebSocket after the call webhook is relayed through Genesys.';
  return 'Genesys dials a test number on its own BYOC trunk to the AI caller vendor, and run-round drives each call over a WebSocket after the call webhook is relayed through Genesys.';
}

function headline(model) {
  const { counts, certified, certifyingRound } = model;
  if (certified) return { text: `Passed all ${counts.total} voice UATs`, sub: `Certified in ${certifyingRound.id} on ${versionLabel(certifyingRound.card.ava_version)} at ${certifyingRound.card.depth} depth.` };
  if (counts.pass === counts.total) return { text: `All ${counts.total} voice UATs passed on their latest attempt`, sub: 'Indicative result, not a certification.' };
  return { text: `${counts.pass} of ${counts.total} voice UATs passed on their latest attempt`, sub: 'Indicative result, not a certification.' };
}

// ------------------------------------------------------------------------------------------ visuals

function verdictRing(entries, { idPrefix = 'r', size = 280, stroke = 20, label = 'UATs passing' } = {}) {
  const center = size / 2;
  const radius = center - stroke / 2 - 4;
  const circumference = 2 * Math.PI * radius;
  const slice = circumference / Math.max(1, entries.length);
  const gap = entries.length > 1 ? Math.min(7, slice * 0.16) : 0;
  const arcs = entries.map((entry, index) => {
    const length = Math.max(0.5, slice - gap);
    return `<circle class="ring-seg ${verdictOf(entry.verdict).cls}" cx="${center}" cy="${center}" r="${radius.toFixed(2)}" stroke-width="${stroke}" stroke-dasharray="${length.toFixed(2)} ${(circumference - length).toFixed(2)}" stroke-dashoffset="${(-index * slice).toFixed(2)}" style="--i:${index}"><title>${esc(entry.id)} · ${esc(verdictOf(entry.verdict).word)}</title></circle>`;
  }).join('');
  const passed = entries.filter((entry) => entry.verdict === 'pass').length;
  const inner = radius - stroke / 2 - 12;
  return `<svg class="ring" viewBox="0 0 ${size} ${size}" role="img" aria-label="${passed} of ${entries.length} UATs passing">
<defs><linearGradient id="${idPrefix}-grad" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${BRAND.arctic}"/><stop offset="1" stop-color="${BRAND.nimbus}"/></linearGradient></defs>
<circle cx="${center}" cy="${center}" r="${radius.toFixed(2)}" class="ring-track" stroke-width="${stroke}"/>
<g transform="rotate(-90 ${center} ${center})">${arcs}</g>
<circle cx="${center}" cy="${center}" r="${inner.toFixed(2)}" fill="url(#${idPrefix}-grad)"/>
<text x="${center}" y="${center + 8}" text-anchor="middle" class="ring-num"><tspan>${passed}</tspan><tspan class="ring-of">/${entries.length}</tspan></text>
<text x="${center}" y="${center + 38}" text-anchor="middle" class="ring-label">${esc(label)}</text>
</svg>`;
}

function radarChart(series, thresholds) {
  const size = 420;
  const center = size / 2;
  const radius = 150;
  const axes = DIMENSION_KEYS.length;
  const share = (value) => (Math.max(1, Math.min(5, value ?? 1)) - 1) / 4;
  const point = (index, value) => {
    const angle = (Math.PI * 2 * index) / axes - Math.PI / 2;
    const distance = share(value) * radius;
    return [center + distance * Math.cos(angle), center + distance * Math.sin(angle)];
  };
  const polygon = (values) => values.map((value, index) => point(index, value).map((coordinate) => coordinate.toFixed(1)).join(',')).join(' ');
  const rings = [2, 3, 4, 5].map((level) => `<polygon points="${polygon(DIMENSION_KEYS.map(() => level))}" class="radar-ring${level === 5 ? ' outer' : ''}"/>`).join('');
  const scale = [2, 3, 4, 5].map((level) => `<text x="${center + 4}" y="${(center - share(level) * radius + 4).toFixed(1)}" class="radar-scale">${level}</text>`).join('');
  const spokes = DIMENSION_KEYS.map((key, index) => {
    const [x, y] = point(index, 5);
    const angle = (Math.PI * 2 * index) / axes - Math.PI / 2;
    const lx = center + (radius + 24) * Math.cos(angle);
    const ly = center + (radius + 24) * Math.sin(angle);
    const anchor = Math.abs(lx - center) < 8 ? 'middle' : lx > center ? 'start' : 'end';
    return `<line x1="${center}" y1="${center}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" class="radar-spoke"/><text x="${lx.toFixed(1)}" y="${(ly + 4).toFixed(1)}" text-anchor="${anchor}" class="radar-label">${esc(shortLabel(key))}</text>`;
  }).join('');
  const shapes = series.filter((entry) => entry.values).map((entry) => {
    const values = DIMENSION_KEYS.map((key) => entry.values[key]);
    const dots = values.map((value, index) => {
      const [x, y] = point(index, value);
      return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.5" class="${entry.cls}-dot"/>`;
    }).join('');
    return `<polygon points="${polygon(values)}" class="${entry.cls}"/>${dots}`;
  }).join('');
  const threshold = `<polygon points="${polygon(DIMENSION_KEYS.map((key) => thresholds[key]))}" class="radar-threshold"/>`;
  return `<svg viewBox="-80 -6 ${size + 160} ${size + 12}" class="radar" role="img" aria-label="Voice quality radar">${rings}${spokes}${scale}${threshold}${shapes}</svg>`;
}

function donut(part, whole, { size = 150, stroke = 16, label = '' } = {}) {
  const center = size / 2;
  const radius = center - stroke / 2 - 2;
  const circumference = 2 * Math.PI * radius;
  const passLength = whole ? (circumference * part) / whole : 0;
  const gap = part > 0 && part < whole ? 3 : 0;
  const arc = (cls, length, offset) => (length > 0 ? `<circle cx="${center}" cy="${center}" r="${radius.toFixed(2)}" class="donut-fill ${cls}" stroke-width="${stroke}" stroke-dasharray="${Math.max(0.5, length - gap).toFixed(2)} ${circumference.toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 ${center} ${center})"/>` : '');
  return `<svg class="donut" viewBox="0 0 ${size} ${size}" role="img" aria-label="${part} of ${whole} ${esc(label)}">
<circle cx="${center}" cy="${center}" r="${radius.toFixed(2)}" class="donut-track" stroke-width="${stroke}"/>
${arc('pass', passLength, 0)}${arc('fail', circumference - passLength, passLength)}
<text x="${center}" y="${center + 4}" text-anchor="middle" class="donut-num">${part}<tspan class="donut-of">/${whole}</tspan></text>
<text x="${center}" y="${center + 24}" text-anchor="middle" class="donut-label">${esc(label)}</text>
</svg>`;
}

function verdictPill(verdict, extra = '') {
  const info = verdictOf(verdict);
  return `<span class="pill ${info.cls}${extra}"><span class="pill-icon" aria-hidden="true">${info.icon}</span>${esc(info.word)}</span>`;
}

function copyButton(id, short = true) {
  if (!id) return '<span class="muted">Genesys id pending</span>';
  return `<button class="copy" type="button" data-copy="${esc(id)}" title="Copy Genesys conversation id ${esc(id)}"><span class="copy-id">${esc(short ? `${id.slice(0, 8)}…` : id)}</span><span class="copy-icon" aria-hidden="true"></span></button>`;
}

function chips(list, cls = 'chip') {
  return list.filter(Boolean).map((item) => `<span class="${cls}">${esc(item)}</span>`).join('');
}

// ------------------------------------------------------------------------------------------ sections

function heroSection(model) {
  const { avaName, suite, config, finalVersion, counts, certified, notCertifiedReasons, totals, rounds } = model;
  const head = headline(model);
  const facts = [suite.ava?.company, suite.ava?.language, suite.ava?.voice_profile === 'premium' ? 'Premium voice' : null, `Latest ${versionLabel(finalVersion)}`];
  const legend = ['pass', 'fail', 'incomplete'].filter((verdict) => verdict === 'pass' || model.entries.some((entry) => verdictOf(entry.verdict).cls === verdictOf(verdict).cls))
    .map((verdict) => `<span class="lg ${verdictOf(verdict).cls}">${esc(verdictOf(verdict).word)}</span>`).join('');
  return `<header class="hero">
<svg class="hero-orbits" viewBox="0 0 800 800" aria-hidden="true"><circle cx="560" cy="300" r="140"/><circle cx="560" cy="300" r="230"/><circle cx="560" cy="300" r="330"/><circle cx="560" cy="300" r="440"/><circle cx="560" cy="300" r="560"/></svg>
<div class="wrap">
  <div class="topbar">${logoMarkup('white', 'logo')}<span class="eyebrow light">Voice UAT report</span></div>
  <div class="hero-grid">
    <div class="hero-copy reveal">
      <div class="eyebrow light">Agentic Virtual Agent · tested over real phone calls</div>
      <h1>${esc(avaName)}</h1>
      <div class="accent-bar"></div>
      <div class="facts">${chips(facts, 'fact')}</div>
      <p class="headline">${esc(head.text)}</p>
      <div class="status ${certified ? 'certified' : 'indicative'}"><span class="status-dot"></span>${certified ? 'Certified' : 'Not certified'} <span class="status-sub">${esc(head.sub)}</span></div>
      ${notCertifiedReasons.length ? `<ul class="hero-reasons">${notCertifiedReasons.map((reason) => `<li>${esc(reason)}</li>`).join('')}</ul>` : ''}
    </div>
    <div class="hero-ring reveal">${verdictRing(model.entries, { idPrefix: 'hero' })}<div class="ring-legend">${legend}</div>
      <div class="vstrip">${model.entries.map((entry) => `<a class="vs ${verdictOf(entry.verdict).cls}" href="#${esc(entry.id)}" title="${esc(`${entry.id} · ${entry.title} · ${verdictOf(entry.verdict).word}`)}">${esc(entry.id.replace(/^UAT-/, ''))}</a>`).join('')}</div>
      <div class="ring-caption">Latest attempt of each UAT · ${esc(plural(rounds.length, 'scored round'))} · ${esc(plural(totals.calls, 'real call'))}</div></div>
  </div>
</div>
</header>
${subnav(model)}`;
}

function subnav(model) {
  const links = [
    ['journey', 'Journey'], ['voice', 'Voice'], ['behaviour', 'Behaviour'], ['assertions', 'Rules'],
    ...(model.latencyRows.some((row) => Number.isFinite(row.p90)) ? [['latency', 'Timing']] : []),
    ['details', 'Evidence'], ['iteration', 'Iteration'], ['method', 'Method'],
  ];
  return `<nav class="subnav" aria-label="Sections"><div class="wrap subnav-in">${logoMarkup('color', 'sn-logo')}<span class="sn-name">${esc(model.avaName)}</span>
<span class="sn-status ${model.certified ? 'certified' : 'indicative'}">${model.counts.pass}/${model.counts.total} passing · ${model.certified ? 'certified' : 'not certified'}</span>
<div class="sn-links">${links.map(([id, label]) => `<a href="#${id}" data-section="${id}">${label}</a>`).join('')}</div></div></nav>`;
}

function kpiSection(model) {
  const { counts, totals, voiceMean, must, gates, rounds, versionOrder, latencyRows, tester } = model;
  const gateExercised = gates.reduce((sum, gate) => sum + gate.exercised, 0);
  const gateHeld = gates.reduce((sum, gate) => sum + gate.held, 0);
  const p90 = median(latencyRows.map((row) => row.p90));
  const mustPassed = must.filter((row) => row.assertion.verdict === 'pass').length;
  const kpi = (value, label, sub = '', cls = '') => `<div class="kpi ${cls}"><div class="kpi-value">${value}</div><div class="kpi-label">${esc(label)}</div>${sub ? `<div class="kpi-sub">${esc(sub)}</div>` : ''}</div>`;
  const count = (number, digits = 0) => `<span class="num" data-count="${number}" data-digits="${digits}">${Number(number).toFixed(digits)}</span>`;
  return `<section class="kpis wrap reveal">
${kpi(`${count(counts.pass)}<small>/${counts.total}</small>`, 'UATs passing', 'latest attempt of each UAT', 'hl')}
${kpi(count(totals.calls), 'Real phone calls', `${Math.round(totals.minutes)} minutes on the line`)}
${kpi(voiceMean === null ? 'n/a' : `${count(voiceMean, 2)}<small>/5</small>`, 'Mean voice score', `${tester.caller}, from the audio, 8 dimensions`)}
${kpi(must.length ? `${count(mustPassed)}<small>/${must.length}</small>` : 'n/a', 'Must assertions passed', 'judged on the Genesys timeline')}
${kpi(gateExercised ? `${count(gateHeld)}<small>/${gateExercised}</small>` : 'n/a', 'Behaviour gates held', 'when exercised on the call')}
${kpi(`${count(rounds.length)}<small> rounds</small>`, `${versionOrder.length} AVA ${versionOrder.length === 1 ? 'version' : 'versions'} tested`, versionOrder.map(versionLabel).join(' → '))}
${kpi(Number.isFinite(p90) ? `${count(p90 / 1000, 1)}<small> s</small>` : 'n/a', 'Response gap p90', 'median across UATs · advisory', 'advisory')}
${kpi(`<small>$</small>${count(totals.usd, 2)}`, `Estimated ${tester.vendorShort} cost`, tester.priceNote)}
</section>`;
}

function matrixSection(model) {
  const { rounds, entries } = model;
  const bands = [];
  for (const round of rounds) {
    const version = String(round.card.ava_version ?? '?');
    if (bands.length && bands.at(-1).version === version) bands.at(-1).span += 1;
    else bands.push({ version, span: 1 });
  }
  const bandRow = bands.map((band, index) => `<th colspan="${band.span}" class="band b${index % 3}"><span>${esc(versionLabel(band.version))}</span></th>`).join('');
  const roundRow = rounds.map((round) => `<th class="rid" title="${esc(round.card.purpose || '')}">${esc(round.id)}</th>`).join('');
  const rows = entries.map((entry) => {
    const cells = entry.history.map(({ roundId, cell }) => {
      if (!cell) return '<td class="cell"><span class="dot empty" aria-hidden="true"></span></td>';
      const info = verdictOf(cell.verdict);
      const passes = cell.attempts.filter((attempt) => attempt.status === 'pass').length;
      const content = cell.attempts.length > 1 ? `${passes}/${cell.attempts.length}` : info.icon;
      const isLatest = entry.latest === cell;
      return `<td class="cell"><span class="dot ${info.cls}${isLatest ? ' latest' : ''}${cell.attempts.length > 1 ? ' multi' : ''}" title="${esc(`${entry.id} · ${roundId} · ${versionLabel(cell.round.card.ava_version)} · ${info.word}${cell.attempts.length > 1 ? ` (${passes}/${cell.attempts.length} attempts)` : ''}`)}">${esc(content)}</span></td>`;
    }).join('');
    const conversation = entry.latest?.attempts[0]?.genesys_conversation_id;
    return `<tr data-status="${esc(verdictOf(entry.verdict).cls)}">
<th class="uat-cell"><a href="#${esc(entry.id)}" class="u-link"><span class="u-id">${esc(entry.id)}</span><span class="u-title">${esc(entry.title)}</span></a><span class="u-tags">${chips([categoryLabel(entry.category)], 'tag')}${entry.critical ? '<span class="tag crit">critical</span>' : ''}</span></th>
${cells}
<td class="latest-cell">${verdictPill(entry.verdict)}<span class="ver">${entry.latest ? `${esc(entry.latest.round.id)} · ${esc(versionLabel(entry.version))}` : ''}</span></td>
<td class="conv-cell">${copyButton(conversation)}</td>
</tr>`;
  }).join('');
  return `<section class="wrap reveal" id="journey">
<div class="section-head"><div class="eyebrow">Every UAT, every round</div><h2>The road to the latest result</h2>
<p class="lead">Each dot is one UAT in one round, grouped by AVA version. The ringed dot is the attempt that sets the UAT's current result. Copy a Genesys conversation id to open the call in Genesys Cloud.</p></div>
<div class="card matrix-card"><div class="matrix-scroll"><table class="matrix">
<thead><tr><th class="corner" rowspan="2">UAT</th>${bandRow}<th rowspan="2" class="latest-head">Latest</th><th rowspan="2" class="latest-head">Genesys conversation</th></tr><tr>${roundRow}</tr></thead>
<tbody>${rows}</tbody></table></div>
<div class="matrix-legend"><span class="lg pass">Pass</span><span class="lg fail">Fail</span><span class="lg inc">Incomplete or awaiting judgement</span><span class="lg empty">Not in this round</span><span class="lg ring-l">Sets the current result</span></div></div>
</section>`;
}

function voiceSection(model) {
  const { voiceLatest, voiceBaseline, baselineVersion, profileThresholds, latestAttempts, entries } = model;
  const series = [
    ...(voiceBaseline ? [{ values: voiceBaseline, cls: 'radar-base' }] : []),
    { values: Object.fromEntries(DIMENSION_KEYS.map((key) => [key, voiceLatest[key].mean])), cls: 'radar-latest' },
  ];
  const bars = DIMENSION_KEYS.map((key) => {
    const item = voiceLatest[key];
    const ok = Number.isFinite(item.mean) && item.mean >= item.threshold;
    return `<div class="dim"><div class="dim-head"><span class="dim-name">${esc(DIMENSIONS[key].label)}</span><span class="dim-val ${ok ? 'ok' : 'low'}">${Number.isFinite(item.mean) ? item.mean.toFixed(2) : 'n/a'}</span></div>
<div class="dim-track"><span class="dim-fill ${ok ? 'ok' : 'low'}" style="--w:${Number.isFinite(item.mean) ? ((item.mean / 5) * 100).toFixed(1) : 0}%"></span><span class="dim-th" style="left:${((item.threshold / 5) * 100).toFixed(1)}%" title="Pass threshold ${item.threshold}"></span>${Number.isFinite(item.min) ? `<span class="dim-min" style="left:${((item.min / 5) * 100).toFixed(1)}%" title="Lowest single score ${item.min}"></span>` : ''}</div>
<div class="dim-foot"><span>lowest ${Number.isFinite(item.min) ? item.min : 'n/a'}</span><span>bar ${item.threshold}</span>${item.below ? `<span class="below">${plural(item.below, 'call')} below its bar</span>` : ''}</div></div>`;
  }).join('');
  const header = DIMENSION_KEYS.map((key) => `<span class="hm-h">${esc(shortLabel(key))}</span>`).join('');
  const heat = entries.filter((entry) => entry.latest).map((entry) => {
    const attempts = latestAttempts.filter((item) => item.entry === entry).map((item) => item.attempt);
    const cellsHtml = DIMENSION_KEYS.map((key) => {
      const score = mean(attempts.map((attempt) => attempt.voice?.[key]?.score));
      const threshold = Math.max(...attempts.map((attempt) => attempt.voice?.[key]?.threshold).filter(Number.isFinite), profileThresholds[key]);
      if (!Number.isFinite(score)) return '<span class="hm na">–</span>';
      const margin = score - threshold;
      const cls = margin >= 1 ? 'hi' : margin >= 0 ? 'ok' : 'lo';
      return `<span class="hm ${cls}" title="${esc(`${entry.id} · ${DIMENSIONS[key].label}: ${score.toFixed(1)} (bar ${threshold})`)}">${Number.isInteger(score) ? score : score.toFixed(1)}</span>`;
    }).join('');
    return `<a class="hm-row" href="#${esc(entry.id)}"><span class="hm-id">${esc(entry.id)}</span>${cellsHtml}</a>`;
  }).join('');
  return `<section class="wrap reveal" id="voice">
<div class="section-head"><div class="eyebrow">How it sounded</div><h2>Voice quality, scored from the audio</h2>
<p class="lead">${esc(model.tester.caller)} listens to the call itself and scores eight dimensions from 1 to 5. Phone-line effects (narrowband, compression) never lower a score. Bars are the mean of each UAT's latest attempt; the tick is the pass bar.</p></div>
<div class="grid-2">
  <div class="card"><h3>Voice profile</h3>${radarChart(series, profileThresholds)}
    <div class="legend">${voiceBaseline ? `<span class="lg-line base">All ${esc(versionLabel(baselineVersion))} calls</span>` : ''}<span class="lg-line latest">Latest attempt of each UAT</span><span class="lg-line th">Pass bar</span></div></div>
  <div class="card"><h3>Dimension by dimension</h3><div class="dims">${bars}</div></div>
</div>
<div class="card heat-card"><h3>Every UAT, every dimension</h3><p class="muted small">Green: at least one point above the bar. Light: on the bar. Orange: below the bar. Bars rise with the caller's emotional load.</p>
<div class="heatmap"><div class="hm-row head"><span class="hm-id"></span>${header}</div>${heat}</div></div>
</section>`;
}

function gatesSection(model) {
  const { gates, outcomes } = model;
  const describe = (gate) => {
    if (gate.key === 'longest_agent_turn_ms') return { big: Number.isFinite(gate.worst) ? secondsText(gate.worst) : 'n/a', sub: `longest single agent turn · limit ${secondsText(gate.limit, 0)}` };
    if (gate.key === 'agent_overlaps_max') return { big: Number.isFinite(gate.worst) ? String(gate.worst) : 'n/a', sub: `most times the agent talked over the caller in one call · limit ${gate.limit}` };
    if (gate.key === 'barge_in_stop_required') return { big: gate.exercised ? `${gate.held}/${gate.exercised}` : '–', sub: gate.exercised ? 'interruptions where the agent stopped talking' : 'no interruption planned in the latest attempts' };
    return { big: gate.exercised ? `${gate.held}/${gate.exercised}` : '–', sub: gate.exercised ? `silences re-prompted within ${secondsText(gate.limit, 0)}` : 'no long silence planned in the latest attempts' };
  };
  const cards = gates.map((gate) => {
    const info = describe(gate);
    const ok = gate.failed.length === 0;
    const dots = gate.rows.map((row) => {
      const state = row.metric && row.metric.pass === true ? 'pass' : row.metric && row.metric.pass === false ? 'fail' : 'none';
      return `<span class="gdot ${state}" title="${esc(`${row.entry.id}: ${row.metric ? String(row.metric.value) : 'n/a'}`)}"></span>`;
    }).join('');
    return `<div class="gate ${ok ? 'ok' : 'bad'}"><div class="gate-top"><span class="gate-name">${esc(gate.label)}</span>${verdictPill(ok ? 'pass' : 'fail')}</div>
<div class="gate-big">${esc(info.big)}</div><div class="gate-sub">${esc(info.sub)}</div><div class="gdots">${dots}</div>
${gate.failed.length ? `<div class="gate-fail">${gate.failed.map((row) => `${esc(row.entry.id)}: ${esc(String(row.metric.value))}`).join(' · ')}</div>` : ''}</div>`;
  }).join('');
  const matched = outcomes.filter(({ attempt }) => attempt.outcome.pass).length;
  const mismatches = outcomes.filter(({ attempt }) => !attempt.outcome.pass);
  return `<section class="wrap reveal" id="behaviour">
<div class="section-head"><div class="eyebrow">How it behaved</div><h2>Behaviour gates and end state</h2>
<p class="lead">Measured on every call from the audio timeline. A gate that fails fails the attempt. Grey dots are calls where the gate was not exercised.</p></div>
<div class="gates">${cards}
<div class="gate ${mismatches.length ? 'bad' : 'ok'}"><div class="gate-top"><span class="gate-name">End state matched</span>${verdictPill(mismatches.length ? 'fail' : 'pass')}</div>
<div class="gate-big">${outcomes.length ? `${matched}/${outcomes.length}` : 'n/a'}</div><div class="gate-sub">calls that ended the way the UAT expects (contained, escalated or abandoned), from Genesys analytics</div>
${mismatches.length ? `<div class="gate-fail">${mismatches.map(({ entry, attempt }) => `${esc(entry.id)}: expected ${esc(attempt.outcome.expected)}, got ${esc(attempt.outcome.observed)}`).join(' · ')}</div>` : ''}</div>
</div></section>`;
}

function assertionsSection(model) {
  const { must, should } = model;
  const mustPassed = must.filter((row) => row.assertion.verdict === 'pass').length;
  const shouldPassed = should.filter((row) => row.assertion.verdict === 'pass').length;
  const mustFailures = must.filter((row) => row.assertion.verdict === 'fail');
  const shouldMisses = should.filter((row) => row.assertion.verdict === 'fail');
  const byCategory = {};
  for (const row of must) {
    const key = categoryLabel(row.entry.category);
    byCategory[key] = byCategory[key] || { pass: 0, total: 0 };
    byCategory[key].total += 1;
    if (row.assertion.verdict === 'pass') byCategory[key].pass += 1;
  }
  const categoryBars = Object.entries(byCategory).sort().map(([name, item]) => {
    const passShare = ((item.pass / item.total) * 100).toFixed(1);
    return `<div class="cat-row"><span class="cat-name">${esc(name)}</span><span class="cat-track"><span class="cat-fill" style="--w:${passShare}%"></span>${item.pass < item.total ? `<span class="cat-miss" style="left:${passShare}%"></span>` : ''}</span><span class="cat-val">${item.pass}/${item.total}</span></div>`;
  }).join('');
  const failureItem = (row, soft) => `<li class="af${soft ? ' soft' : ''}"><div class="af-head">${soft ? '<span class="pill inc"><span class="pill-icon" aria-hidden="true">!</span>Missed</span>' : verdictPill('fail')}<a href="#${esc(row.entry.id)}" class="af-id">${esc(row.entry.id)} · ${esc(row.assertion.id)}</a><span class="af-kind">${esc(row.assertion.kind)}</span></div>
<p class="af-text">${esc(row.assertion.text)}</p>${row.assertion.evidence ? `<p class="af-ev"><span>Judge's evidence</span>${esc(row.assertion.evidence)}</p>` : ''}</li>`;
  const mustBlock = mustFailures.length
    ? `<div class="card mt"><h3>Must assertions that failed on the latest attempt</h3><ul class="afl">${mustFailures.map((row) => failureItem(row, false)).join('')}</ul></div>`
    : `<div class="card all-clear mt"><span class="big-check" aria-hidden="true">✓</span><div><h3>Every must assertion passed on the latest attempts</h3><p class="muted">${plural(mustPassed, 'must assertion')}, each decided by a fresh judge with quoted evidence (open any UAT below).</p></div></div>`;
  const shouldBlock = shouldMisses.length
    ? `<div class="card mt"><h3>Should assertions missed <span class="muted">(reported, never gating)</span></h3><ul class="afl">${shouldMisses.map((row) => failureItem(row, true)).join('')}</ul></div>`
    : '';
  return `<section class="wrap reveal" id="assertions">
<div class="section-head"><div class="eyebrow">What it said and did</div><h2>Business rules, judged on the Genesys timeline</h2>
<p class="lead">Each UAT's must assertions trace to a numbered rule in the published AVA definition. A fresh judge, which never ran the call, decides each one from the Genesys conversation timeline and quotes its evidence.</p></div>
<div class="grid-assert">
  <div class="card center">${donut(mustPassed, must.length, { label: 'must assertions' })}
    ${should.length ? `<p class="muted small">Should assertions: ${shouldPassed}/${should.length} (reported, not gating)</p>` : ''}</div>
  <div class="card"><h3>By UAT category</h3><div class="cats">${categoryBars || '<p class="muted">No judged assertions yet.</p>'}</div></div>
</div>
${mustBlock}${shouldBlock}
</section>`;
}

function latencySection(model) {
  const { latencyRows } = model;
  const target = LATENCY_ADVISORY_TARGETS.response_gap_p90_ms;
  const rows = latencyRows.filter((row) => Number.isFinite(row.p90));
  if (!rows.length) return '';
  const scaleMax = Math.max(target * 1.6, ...rows.map((row) => row.p90)) * 1.05;
  const bars = rows.map((row) => `<div class="lat-row"><a class="lat-id" href="#${esc(row.entry.id)}">${esc(row.entry.id)}</a><span class="lat-track"><span class="lat-fill ${row.p90 > target ? 'over' : 'ok'}" style="--w:${((row.p90 / scaleMax) * 100).toFixed(1)}%"></span></span><span class="lat-val">${secondsText(row.p90)}</span></div>`).join('');
  const targetLeft = ((target / scaleMax) * 100).toFixed(1);
  const thinking = rows.filter((row) => Number.isFinite(row.thinking) && Number.isFinite(row.perceived));
  const tile = (value, label) => `<div class="tile"><div class="tile-v">${value}</div><div class="tile-l">${esc(label)}</div></div>`;
  return `<section class="wrap reveal" id="latency">
<div class="section-head"><div class="eyebrow">How fast it answered · advisory</div><h2>Response timing</h2>
<p class="lead">${esc(LATENCY_ADVISORY_NOTE)} Gaps come from the dual-leg trunk recording (voice activity on both legs), at about 0.3 s precision.</p></div>
<div class="grid-lat">
  <div class="card"><h3>Response gap p90 per UAT</h3><div class="lat-chart"><span class="lat-target" style="left:calc(var(--lab) + (100% - var(--lab) - var(--val)) * ${targetLeft} / 100)"><span>target ${secondsText(target, 0)}</span></span>${bars}</div></div>
  <div class="tiles">
    ${tile(secondsText(median(rows.map((row) => row.p90))), 'median p90 response gap')}
    ${tile(secondsText(Math.max(...rows.map((row) => row.deadAir).filter(Number.isFinite), 0)), 'longest dead air in any call')}
    ${tile(secondsText(median(rows.map((row) => row.firstWords))), 'median wait for the AVA\'s first words')}
    ${thinking.length ? tile(`${secondsText(median(thinking.map((row) => row.thinking)))}<small> of ${secondsText(median(thinking.map((row) => row.perceived)))}</small>`, 'AVA thinking within the gap the caller hears (median p90)') : ''}
  </div>
</div></section>`;
}

function quotesSection(model) {
  if (!model.quotes.length) return '';
  const cards = model.quotes.map((quote) => `<figure class="quote"><blockquote>${esc(quote.text)}</blockquote><figcaption><a href="#${esc(quote.entry.id)}">${esc(quote.entry.id)}</a> · ${esc(quote.entry.uat.persona?.name || quote.entry.title)}</figcaption></figure>`).join('');
  return `<section class="wrap reveal" id="quotes">
<div class="section-head"><div class="eyebrow">In the caller's words</div><h2>What the caller noticed</h2>
<p class="lead">Highlights ${esc(model.tester.caller)} wrote at the end of passing calls, in its own words.</p></div>
<div class="quotes">${cards}</div></section>`;
}

function attemptBlock(item, total, tester) {
  const { attempt, call, genesys } = item;
  const voice = DIMENSION_KEYS.map((key) => {
    const entry = attempt.voice?.[key];
    if (!entry || !Number.isFinite(entry.score)) return '';
    return `<div class="sbar"><span class="sbar-l">${esc(shortLabel(key))}</span><span class="sbar-t"><span class="sbar-f ${entry.pass === false ? 'low' : 'ok'}" style="--w:${((entry.score / 5) * 100).toFixed(0)}%"></span><span class="sbar-th" style="left:${((entry.threshold / 5) * 100).toFixed(0)}%"></span></span><span class="sbar-v">${entry.score}<small>/${entry.threshold}</small></span></div>`;
  }).join('');
  const gates = GATE_METRIC_KEYS.map((key) => {
    const metric = attempt.metrics?.[key];
    if (!metric) return '';
    const state = metric.pass === true ? 'pass' : metric.pass === false ? 'fail' : 'none';
    const value = typeof metric.value === 'number' && key.endsWith('_ms') ? secondsText(metric.value) : String(metric.value ?? 'n/a');
    return `<li class="g ${state}"><span class="g-i" aria-hidden="true">${state === 'pass' ? '✓' : state === 'fail' ? '✕' : '–'}</span>${esc(METRIC_LABELS[key])}<span class="g-v">${esc(value)}</span></li>`;
  }).join('');
  const assertions = (attempt.assertions || []).map((assertion) => {
    const state = assertion.verdict === 'pass' ? 'pass' : assertion.verdict === 'fail' ? 'fail' : 'none';
    return `<li class="a ${state}"><span class="a-i" aria-hidden="true">${state === 'pass' ? '✓' : state === 'fail' ? '✕' : '–'}</span><div><span class="a-kind">${esc(assertion.kind)} ${esc(assertion.id)}</span> ${esc(assertion.text)}${assertion.evidence ? `<details class="ev"><summary>Judge's evidence</summary><p>${esc(assertion.evidence)}</p></details>` : ''}</div></li>`;
  }).join('');
  const reasons = (attempt.reasons || []).map((reason) => `<li>${esc(typeof reason === 'string' ? reason : reason.reason || reason.text || JSON.stringify(reason))}</li>`).join('');
  const issues = (call?.evaluation?.issues || []).map((issue) => `<li><span class="sev ${esc(issue.severity || '')}">${esc(issue.severity || 'note')}</span> ${esc(issue.dimension ? `${shortLabel(issue.dimension) || issue.dimension}: ` : '')}${esc(issue.note || issue.moment || '')}</li>`).join('');
  const outcome = attempt.outcome;
  const conversation = genesys?.conversation || {};
  const mos = conversation.media_quality?.min_mos;
  return `<div class="attempt">
${total > 1 ? `<div class="att-head">Attempt ${attempt.attempt} of ${total} ${verdictPill(attempt.status)}</div>` : ''}
<div class="u-cols">
  <div>
    ${reasons ? `<div class="why"><h4>Why it did not pass</h4><ul>${reasons}</ul></div>` : ''}
    ${outcome ? `<h4>End state</h4><p class="outcome ${outcome.pass ? 'ok' : 'bad'}">Expected <b>${esc(outcome.expected)}</b> · observed <b>${esc(outcome.observed)}</b></p>` : ''}
    ${attempt.summary || call?.evaluation?.summary ? `<h4>${esc(tester.callerPossessive)} summary of the call</h4><blockquote class="summary">${esc(attempt.summary || call.evaluation.summary)}</blockquote>` : ''}
    ${issues ? `<h4>Issues ${esc(tester.caller)} noted</h4><ul class="issues">${issues}</ul>` : ''}
  </div>
  <div>
    ${voice ? `<h4>Voice scores <span class="muted">(score / bar)</span></h4><div class="sbars">${voice}</div>` : ''}
    ${gates ? `<h4>Behaviour gates</h4><ul class="gl">${gates}</ul>` : ''}
  </div>
</div>
${assertions ? `<h4>Assertions</h4><ul class="al">${assertions}</ul>` : ''}
<div class="u-foot"><span class="uf-l">Genesys conversation</span>${copyButton(attempt.genesys_conversation_id, false)}
${Number.isFinite(call?.duration_ms) ? `<span class="uf-i">${secondsText(call.duration_ms, 0)} call</span>` : ''}
${Number.isFinite(mos) ? `<span class="uf-i">MOS ${mos.toFixed(2)}</span>` : ''}
${conversation.customer_disconnect_type ? `<span class="uf-i">ended by ${esc(conversation.customer_disconnect_type)}</span>` : ''}
${attempt.tester_call_id || attempt.xai_call_id ? `<span class="uf-i muted">${esc(VENDORS[call?.tester?.vendor || 'xai']?.short_label || 'Tester')} call ${esc((attempt.tester_call_id || attempt.xai_call_id).slice(0, 8))}</span>` : ''}</div>
</div>`;
}

function detailsSection(model) {
  const { entries, latestAttempts } = model;
  const categories = [...new Set(entries.map((entry) => entry.category))].sort();
  const filters = [
    '<button class="flt on" data-filter="all" type="button">All</button>',
    '<button class="flt" data-filter="pass" type="button">Passed</button>',
    entries.some((entry) => entry.verdict === 'fail') ? '<button class="flt" data-filter="fail" type="button">Failed</button>' : '',
    entries.some((entry) => verdictOf(entry.verdict).cls === 'inc') ? '<button class="flt" data-filter="inc" type="button">Incomplete</button>' : '',
    entries.some((entry) => entry.critical) ? '<button class="flt" data-filter="critical" type="button">Critical</button>' : '',
    ...categories.map((category) => `<button class="flt" data-filter="cat-${esc(category)}" type="button">${esc(categoryLabel(category))}</button>`),
  ].join('');
  const cards = entries.map((entry) => {
    const items = latestAttempts.filter((item) => item.entry === entry);
    const uat = entry.uat;
    const events = (uat.voice_events || []).map((event) => event.type?.replace(/_/g, ' ')).filter(Boolean);
    return `<details class="uat ${verdictOf(entry.verdict).cls}" id="${esc(entry.id)}" data-status="${esc(verdictOf(entry.verdict).cls)}" data-category="cat-${esc(entry.category)}" data-critical="${entry.critical ? 1 : 0}">
<summary><span class="u-id">${esc(entry.id)}</span><span class="u-title">${esc(entry.title)}${entry.critical ? '<span class="tag crit">critical</span>' : ''}</span>
<span class="u-meta">${chips([categoryLabel(entry.category)], 'tag')}${entry.latest ? `<span class="tag ver">${esc(entry.latest.round.id)} · ${esc(versionLabel(entry.version))}</span>` : ''}</span>${verdictPill(entry.verdict)}<span class="chev" aria-hidden="true"></span></summary>
<div class="u-body">
  <div class="persona"><div class="avatar" aria-hidden="true">${esc((uat.persona?.name || entry.id).trim().charAt(0))}</div><div><div class="p-name">${esc(uat.persona?.name || 'Caller')}${uat.persona?.emotion ? ` <span class="muted">· ${esc(uat.persona.emotion)}</span>` : ''} <span class="muted">· ${esc(entry.load)} load</span></div>
  ${uat.goal ? `<div class="p-goal">${esc(uat.goal)}</div>` : ''}${events.length ? `<div class="p-events">${chips(events, 'ev-chip')}</div>` : ''}</div></div>
  ${uat.why_voice ? `<p class="why-voice"><span>Why this needs a phone call</span>${esc(uat.why_voice)}</p>` : ''}
  ${items.length ? items.map((item) => attemptBlock(item, items.length, model.tester)).join('') : '<p class="muted">Not run yet.</p>'}
</div></details>`;
  }).join('');
  return `<section class="wrap reveal" id="details">
<div class="section-head"><div class="eyebrow">The evidence</div><h2>UAT by UAT</h2>
<p class="lead">Open a UAT for the caller it simulates, ${esc(model.tester.callerPossessive)} scores and summary, the behaviour gates, and each assertion with the judge's quoted evidence.</p></div>
<div class="filters"><div class="flt-group">${filters}</div><button class="expand" type="button" data-expand>Expand all</button></div>
<div class="uats">${cards}</div></section>`;
}

function journeySection(model) {
  const { versions } = model;
  const steps = versions.map((item, index) => {
    const roundChips = item.rounds.map((round) => `<div class="rchip" title="${esc(round.purpose || '')}"><span class="rc-id">${esc(round.id)}</span><span class="rc-bar"><span class="rc-pass" style="--w:${round.total ? ((round.passed / round.total) * 100).toFixed(0) : 0}%"></span></span><span class="rc-n">${round.passed}/${round.total}</span></div>`).join('');
    const changes = item.changes.map((change) => `<div class="change"><div class="ch-head">After ${esc(change.round_id)}${change.ava_version ? ` → ${esc(versionLabel(change.ava_version))}` : ''}</div><ul>${(change.changes || []).map((text) => `<li>${esc(text)}</li>`).join('')}</ul>${change.skills?.length ? `<div class="ch-skills">${chips(change.skills, 'tag')}</div>` : ''}</div>`).join('');
    return `<div class="step"><div class="node${index === versions.length - 1 ? ' last' : ''}">${esc(versionLabel(item.version))}</div><div class="step-body"><div class="rchips">${roundChips}</div>${changes}</div></div>`;
  }).join('');
  return `<section class="wrap reveal" id="iteration">
<div class="section-head"><div class="eyebrow">How the AVA improved</div><h2>Versions, rounds and the changes between them</h2>
<p class="lead">Each round shows calls passed out of calls scored. Changes were made with the ava-* skills between rounds and published before the next round.</p></div>
<div class="card"><div class="timeline">${steps}</div></div></section>`;
}

function methodSection(model) {
  const { metricLimits, certification, controls, certified, unscored, tester } = model;
  const dialIn = tester.kind === DIAL_IN_KIND;
  const loads = Object.keys(EMOTIONAL_LOADS);
  const thresholdRows = DIMENSION_KEYS.map((key) => `<tr><th>${esc(DIMENSIONS[key].label)}</th>${loads.map((name) => `<td>${EMOTIONAL_LOADS[name].thresholds[key] ?? model.profileThresholds[key]}${EMOTIONAL_LOADS[name].everyAttempt.includes(key) ? '*' : ''}</td>`).join('')}</tr>`).join('');
  const limitText = (key, value) => {
    if (value === true) return 'required when the caller interrupts';
    if (key === 'reprompt_latency_ms') return `within ${secondsText(value, 0)} of caller silence`;
    if (key.endsWith('_ms')) return `at most ${secondsText(value, 0)}`;
    return `at most ${value} per call`;
  };
  const gateRows = GATE_METRIC_KEYS.map((key) => `<tr><th>${esc(METRIC_LABELS[key])}</th><td>${esc(limitText(key, metricLimits[key]))}</td></tr>`).join('');
  const latencyRows = Object.entries(LATENCY_ADVISORY_TARGETS).map(([key, value]) => `<tr><th>${esc(METRIC_LABELS[key] || key)}</th><td>${secondsText(value, 0)}</td></tr>`).join('');
  const controlText = controls.map((round) => {
    const attempts = round.card.attempts || [];
    const plan = readJsonIfExists(path.join(round.dir, 'plan.json')) || {};
    const planted = new Map((plan.slots || []).map((slot) => [slot.slot_id, slot.control]));
    const rows = attempts.map((attempt) => `<li>${esc(String(planted.get(attempt.slot_id) || attempt.slot_id).replace(/_/g, ' '))}: <b>${esc(verdictOf(attempt.status).word.toLowerCase())}</b></li>`).join('');
    const latencyPassed = attempts.some((attempt) => /latency/i.test(planted.get(attempt.slot_id) || '') && attempt.status === 'pass');
    return `<li><b>${esc(round.id)}</b>: ${plural(attempts.length, plan.synthetic ? 'synthetic call' : 'call')}${plan.synthetic ? ' (copies of real call evidence, each altered to plant one defect; judged and scored offline, no phone time)' : ''}, run through the same judges and scoring. Planted defect and verdict:<ul class="ctl">${rows}</ul>${latencyPassed ? 'The latency-only defect passing is intended: latency is advisory.' : ''}</li>`;
  }).join('');
  return `<section class="wrap reveal" id="method">
<div class="section-head"><div class="eyebrow">Method</div><h2>How the verdicts are reached</h2></div>
<div class="grid-method">
  <div class="card arch"><h3>One test call</h3>
  <svg viewBox="0 0 520 250" class="arch-svg" role="img" aria-label="Call path">
    <rect x="8" y="20" width="190" height="210" rx="16" class="a-zone"/><text x="103" y="44" text-anchor="middle" class="a-zt">Genesys Cloud</text>
    <rect x="24" y="58" width="158" height="30" rx="8" class="a-box"/><text x="103" y="78" text-anchor="middle" class="a-bt">${dialIn ? 'Call route (test DID)' : 'Agentless campaign'}</text>
    <rect x="24" y="100" width="158" height="30" rx="8" class="a-box"/><text x="103" y="120" text-anchor="middle" class="a-bt">${dialIn ? 'Inbound flow' : 'Outbound flow'}</text>
    <rect x="24" y="142" width="158" height="30" rx="8" class="a-box"/><text x="103" y="162" text-anchor="middle" class="a-bt">Bot flow</text>
    <rect x="24" y="184" width="158" height="30" rx="8" class="a-box strong"/><text x="103" y="204" text-anchor="middle" class="a-bt">The AVA under test</text>
    <rect x="322" y="20" width="190" height="96" rx="16" class="a-zone"/><text x="417" y="44" text-anchor="middle" class="a-zt">${esc(tester.vendorShort)}</text>
    <rect x="338" y="60" width="158" height="40" rx="8" class="a-box strong"/><text x="417" y="78" text-anchor="middle" class="a-bt">${esc(tester.vendor ? `${tester.caller} caller` : 'AI caller')}</text><text x="417" y="93" text-anchor="middle" class="a-bs">persona · goal · mood</text>
    <rect x="322" y="134" width="190" height="96" rx="16" class="a-zone"/><text x="417" y="158" text-anchor="middle" class="a-zt">This laptop</text>
    <rect x="338" y="172" width="158" height="40" rx="8" class="a-box"/><text x="417" y="190" text-anchor="middle" class="a-bt">run-round</text><text x="417" y="205" text-anchor="middle" class="a-bs">outbound connections only</text>
    <path d="M198 78 C 260 78, 260 80, 322 80" class="a-link"/><text x="260" y="70" text-anchor="middle" class="a-lt">${dialIn ? 'SIP · caller dials in' : 'BYOC trunk · SIP'}</text>
    <path d="M417 116 L 417 134" class="a-link"/><text x="425" y="129" class="a-lt">${dialIn ? 'Live sideband' : 'WebSocket'}</text>
    ${dialIn ? '' : '<path d="M198 160 C 260 160, 260 192, 338 192" class="a-link dash"/><text x="262" y="152" text-anchor="middle" class="a-lt">webhook relay</text>'}
  </svg>
  <p class="small muted">${esc(architectureSentence(tester))}</p>
  <h4>Who decides what</h4><ul class="who">
    <li><span class="who-k">Voice scores</span><span>${esc(tester.scoredBy)}</span></li>
    <li><span class="who-k">Gates and latency</span><span>Instruments on the audio timeline and the dual-leg trunk recording</span></li>
    <li><span class="who-k">Must assertions</span><span>A fresh judge per call, from the Genesys conversation timeline and the AVA's numbered rules</span></li>
    <li><span class="who-k">End state</span><span>Genesys analytics: contained, escalated or abandoned</span></li>
  </ul></div>
  <div class="card"><h3>An attempt passes when all four hold</h3><ol class="four">
    <li><b>Voice scores</b> meet every bar (table below)</li><li><b>Behaviour gates</b> hold whenever exercised</li>
    <li><b>Must assertions</b> pass with the judge's evidence</li><li><b>End state</b> matches the UAT's expectation</li></ol>
    <p class="small muted">Latency is measured on every call and reported here, but it never fails an attempt. A UAT passes at standard depth when ${certification.passesNeeded} of ${certification.attempts} attempts pass; critical UATs must pass every attempt.</p>
    <h4>Voice score bars (1–5)</h4><table class="data"><thead><tr><th>Dimension</th>${loads.map((name) => `<th>${esc(name)}</th>`).join('')}</tr></thead><tbody>${thresholdRows}</tbody></table>
    <p class="small muted">Columns are the caller's emotional load. * must hold in every attempt. A premium voice raises naturalness to 4.</p></div>
  <div class="card"><h3>Gates and advisory targets</h3><table class="data"><tbody>${gateRows}</tbody></table>
    <h4>Latency targets (advisory only)</h4><table class="data"><tbody>${latencyRows}</tbody></table></div>
  <div class="card honesty"><h3>What this report is, and is not</h3><ul>
    ${certified ? '<li>A <b>certification</b>: one full round on one AVA version passed every UAT at the suite depth.</li>' : `<li><b>Not a certification.</b> To certify, run one full round on the latest version at ${esc(certification.depth)} depth: about ${certification.calls} calls, ${Math.round(certification.minutes)} minutes and ${certification.usd.toFixed(2)} USD of ${esc(tester.vendorShort)} usage.</li>`}
    <li>Voice scores are model judgements from audio. Repeated attempts reduce their noise; single attempts are indicative.</li>
    <li>Assertion verdicts come from fresh judges that see the Genesys conversation timeline and the AVA's rules, not from the caller.</li>
    <li>Every call is a real Genesys conversation; its id is listed with each UAT.</li>
    ${controlText ? `<li>Negative controls:<ul>${controlText}</ul></li>` : ''}
    ${unscored.length ? `<li>Rounds without a scorecard (set-up or interrupted runs) are not shown: ${esc(unscored.join(', '))}.</li>` : ''}
  </ul></div>
</div></section>`;
}

// ------------------------------------------------------------------------------------------ page

const STYLES = `
:root{--orange:${BRAND.orange};--navy:${BRAND.navy};--azure:${BRAND.azure};--arctic:${BRAND.arctic};--nimbus:${BRAND.nimbus};--shade:${BRAND.nimbusShade};--patina:${BRAND.patina};--amber:${BRAND.amber};--ink:#152550;--muted:rgba(21,37,80,.62);--line:rgba(21,37,80,.09);--shadow:0 1px 2px rgba(21,37,80,.05),0 12px 32px rgba(21,37,80,.07)}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;font-family:Roboto,"Segoe UI",Arial,sans-serif;color:var(--ink);background:var(--nimbus);line-height:1.5;-webkit-font-smoothing:antialiased;font-variant-numeric:tabular-nums}
a{color:inherit}
.wrap{max-width:1240px;margin-left:auto;margin-right:auto;padding:0 32px}
.eyebrow{font-size:12px;font-weight:500;letter-spacing:.16em;text-transform:uppercase;color:var(--azure)}
.eyebrow.light{color:var(--arctic)}
h1,h2,h3,h4{margin:0}
.muted{color:var(--muted)}.small{font-size:13px}
.hero{position:relative;overflow:hidden;background:var(--navy);color:#fff;padding-bottom:120px}
.hero-orbits{position:absolute;right:-180px;top:-120px;width:980px;height:980px;fill:none;stroke:var(--arctic);stroke-opacity:.13;stroke-width:1.2;pointer-events:none}
.hero .wrap{position:relative}
.topbar{display:flex;justify-content:space-between;align-items:center;padding:30px 0 54px}
.logo{height:32px;width:auto;display:block}.wordmark{font-weight:700;font-size:24px}
.hero-grid{display:grid;grid-template-columns:1.25fr .75fr;gap:48px;align-items:center}
.hero h1{font-size:54px;line-height:1.05;font-weight:700;letter-spacing:-.015em;margin:14px 0 0}
.accent-bar{width:76px;height:6px;border-radius:3px;background:var(--orange);margin:24px 0 22px}
.facts{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:26px}
.fact{border:1px solid rgba(177,202,218,.45);color:var(--arctic);border-radius:20px;padding:4px 13px;font-size:13px}
.headline{font-size:26px;font-weight:300;margin:0 0 18px;max-width:640px;line-height:1.3}
.status{display:inline-flex;flex-wrap:wrap;align-items:center;gap:10px;padding:9px 18px 9px 14px;border-radius:30px;font-weight:500;font-size:14px;background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.14)}
.status-dot{width:11px;height:11px;border-radius:50%;background:var(--amber);box-shadow:0 0 0 5px rgba(247,173,0,.18)}
.status.certified .status-dot{background:var(--patina);box-shadow:0 0 0 5px rgba(24,202,168,.2)}
.status-sub{font-weight:300;color:rgba(255,255,255,.75)}
.hero-reasons{margin:18px 0 0;padding:0;list-style:none;max-width:680px}
.hero-reasons li{position:relative;padding-left:20px;margin:7px 0;font-size:14px;color:rgba(255,255,255,.78);font-weight:300}
.hero-reasons li:before{content:"";position:absolute;left:2px;top:9px;width:7px;height:7px;border-radius:50%;background:var(--arctic)}
.hero-ring{display:flex;flex-direction:column;align-items:center}
.ring{width:300px;height:300px;filter:drop-shadow(0 18px 40px rgba(0,0,0,.25))}
.ring-track{fill:none;stroke:rgba(255,255,255,.08)}
.ring-seg{fill:none;stroke-linecap:butt;animation:segIn .7s cubic-bezier(.2,.8,.2,1) both;animation-delay:calc(var(--i) * 70ms + .25s)}
.ring-seg.pass{stroke:var(--patina)}.ring-seg.fail{stroke:var(--orange)}.ring-seg.inc{stroke:var(--amber)}.ring-seg.none{stroke:rgba(255,255,255,.18)}
@keyframes segIn{from{opacity:0;stroke-width:2}to{opacity:1}}
.ring-num{font-size:64px;font-weight:700;fill:var(--navy);letter-spacing:-.02em}.ring-of{font-size:30px;font-weight:300}
.ring-label{font-size:13px;letter-spacing:.12em;text-transform:uppercase;fill:var(--azure);font-weight:500}
.ring-legend{display:flex;gap:16px;margin-top:14px;font-size:13px;color:rgba(255,255,255,.8)}
.ring-caption{margin-top:12px;font-size:12px;color:rgba(255,255,255,.55);text-align:center}
.vstrip{display:flex;flex-wrap:wrap;justify-content:center;gap:5px;margin-top:16px;max-width:420px}
.vs{width:28px;height:28px;border-radius:8px;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:700;text-decoration:none;color:var(--navy);transition:transform .15s}
.vs:hover{transform:translateY(-2px)}
.vs.pass{background:var(--patina)}.vs.fail{background:var(--orange);color:#fff}.vs.inc{background:var(--amber)}.vs.none{background:rgba(255,255,255,.14);color:#fff}
.subnav{position:fixed;top:0;left:0;right:0;z-index:50;background:rgba(255,255,255,.93);backdrop-filter:saturate(1.4) blur(10px);border-bottom:1px solid var(--line);transform:translateY(-105%);transition:transform .3s ease;box-shadow:0 6px 24px rgba(21,37,80,.06)}
.subnav.show{transform:none}
.subnav-in{display:flex;align-items:center;gap:16px;height:56px}
.sn-logo{height:20px;width:auto}
.sn-name{font-weight:700;white-space:nowrap;padding-left:16px;border-left:1px solid var(--line)}
.sn-status{font-size:12px;font-weight:500;padding:3px 10px;border-radius:12px;background:rgba(247,173,0,.18);color:#6e4d00;white-space:nowrap}
.sn-status.certified{background:rgba(24,202,168,.15);color:#0a6b58}
.sn-links{margin-left:auto;display:flex;gap:2px}
.sn-links a{text-decoration:none;font-size:13px;font-weight:500;color:var(--muted);padding:6px 11px;border-radius:16px;transition:all .15s}
.sn-links a:hover,.sn-links a.on{background:var(--shade);color:var(--navy)}
section[id]{scroll-margin-top:76px}
.lg:before{content:"";display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:7px;vertical-align:-1px;background:var(--c,#ccc)}
.lg.pass{--c:var(--patina)}.lg.fail{--c:var(--orange)}.lg.inc{--c:var(--amber)}.lg.empty{--c:transparent}.lg.empty:before{border:1.5px dashed rgba(21,37,80,.3)}
.lg.ring-l:before{background:#fff;border:2.5px solid var(--navy);width:8px;height:8px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin-top:-84px;position:relative;z-index:2}
.kpi{background:#fff;border-radius:18px;padding:22px 24px 20px;box-shadow:var(--shadow);position:relative;overflow:hidden}
.kpi:after{content:"";position:absolute;left:24px;right:24px;bottom:0;height:3px;border-radius:3px 3px 0 0;background:var(--shade)}
.kpi.hl:after{background:var(--orange)}.kpi.advisory:after{background:var(--arctic)}
.kpi-value{font-size:38px;font-weight:700;letter-spacing:-.02em;line-height:1.1}
.kpi-value small{font-size:18px;font-weight:400;color:var(--muted);margin-left:2px}
.kpi-label{font-weight:500;font-size:14px;margin-top:6px}.kpi-sub{font-size:12px;color:var(--muted);margin-top:2px}
section{margin-top:72px}
.section-head{max-width:860px;margin-bottom:22px}
.section-head h2{font-size:32px;font-weight:700;letter-spacing:-.01em;margin:8px 0 10px}
.lead{margin:0;color:var(--muted);font-size:16px}
.card{background:#fff;border-radius:20px;padding:26px 28px;box-shadow:var(--shadow)}
.card h3{font-size:17px;font-weight:700;margin-bottom:14px}
.card h3 .muted{font-weight:400;font-size:14px}
.card > h4{font-size:11.5px;letter-spacing:.1em;text-transform:uppercase;color:var(--azure);font-weight:500;margin:22px 0 8px}
.card.mt{margin-top:18px}
.grid-2{display:grid;grid-template-columns:1fr 1fr;gap:18px}.grid-2 + .card{margin-top:18px}
.matrix-card{padding:10px 0 18px}
.matrix-scroll{overflow-x:auto}
table.matrix{border-collapse:separate;border-spacing:0;width:100%;font-size:14px}
.matrix th,.matrix td{padding:9px 8px;border-bottom:1px solid var(--line);text-align:center;white-space:nowrap}
.matrix thead th{font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:var(--muted);font-weight:500;border-bottom:none}
.matrix .corner{text-align:left;padding-left:28px;vertical-align:bottom}
.matrix .band span{display:block;margin:0 3px;padding:5px 0;border-radius:20px;font-size:12px;letter-spacing:.06em;color:var(--navy);font-weight:700;background:var(--shade)}
.matrix .band.b1 span{background:rgba(177,202,218,.45)}.matrix .band.b2 span{background:rgba(34,67,162,.12)}
.matrix .rid{font-size:12px;letter-spacing:.04em;padding-top:4px}
.matrix .latest-head{vertical-align:bottom}
.matrix tbody tr:hover{background:rgba(177,202,218,.12)}
.uat-cell{text-align:left!important;padding-left:28px!important;min-width:330px;white-space:normal!important}
.u-link{text-decoration:none;display:flex;gap:10px;align-items:baseline}
.u-id{font-weight:700;color:var(--azure);font-size:13px;flex:none}
.u-title{font-weight:500;line-height:1.3}
.u-tags{display:flex;gap:6px;margin:5px 0 0 58px}
.tag{display:inline-block;background:var(--shade);border-radius:6px;padding:2px 8px;font-size:11.5px;color:var(--navy);white-space:nowrap}
.tag.crit{background:rgba(255,69,26,.1);color:#c2320f;font-weight:500;text-transform:uppercase;letter-spacing:.06em;font-size:10.5px}
.tag.ver{background:rgba(34,67,162,.08)}
.dot{display:inline-flex;align-items:center;justify-content:center;width:28px;height:28px;border-radius:50%;font-size:13px;font-weight:700;color:#fff;position:relative}
.dot.pass{background:var(--patina)}.dot.fail{background:var(--orange)}.dot.inc{background:var(--amber);color:var(--navy)}.dot.none{background:var(--shade);color:var(--muted)}
.dot.empty{width:10px;height:10px;background:transparent;border:1.5px dashed rgba(21,37,80,.18)}
.dot.multi{width:auto;min-width:28px;padding:0 7px;border-radius:14px;font-size:11px}
.dot.latest{box-shadow:0 0 0 3px #fff,0 0 0 5.5px var(--navy)}
.latest-cell .pill{margin-right:8px}
.ver{font-size:12px;color:var(--muted)}
.matrix-legend{display:flex;flex-wrap:wrap;gap:18px;padding:16px 28px 0;font-size:12.5px;color:var(--muted)}
.pill{display:inline-flex;align-items:center;gap:6px;padding:4px 12px 4px 9px;border-radius:20px;font-size:12px;font-weight:500;white-space:nowrap}
.pill-icon{font-size:11px;font-weight:700}
.pill.pass{background:rgba(24,202,168,.15);color:#0a6b58}.pill.fail{background:rgba(255,69,26,.12);color:#b8300d}.pill.inc{background:rgba(247,173,0,.2);color:#6e4d00}.pill.none{background:var(--shade);color:var(--muted)}
.copy{display:inline-flex;align-items:center;gap:7px;border:1px solid var(--line);background:#fff;border-radius:8px;padding:4px 9px;font:500 12px/1.2 "Roboto Mono",Consolas,monospace;color:var(--navy);cursor:pointer;transition:all .15s}
.copy:hover{border-color:var(--azure);color:var(--azure)}
.copy-icon{width:11px;height:11px;border:1.6px solid currentColor;border-radius:2px;position:relative;opacity:.7}
.copy-icon:after{content:"";position:absolute;left:2px;top:-4px;width:9px;height:9px;border:1.6px solid currentColor;border-radius:2px;border-bottom-color:transparent;border-left-color:transparent}
.copy.done{border-color:var(--patina);color:#0a6b58}.copy.done .copy-id:after{content:" copied"}
.radar{width:100%;max-width:520px;display:block;margin:0 auto}
.radar-ring{fill:none;stroke:var(--line)}.radar-ring.outer{stroke:rgba(21,37,80,.16)}.radar-spoke{stroke:var(--line)}
.radar-label{font-size:13px;fill:var(--navy);font-weight:500}.radar-scale{font-size:10px;fill:var(--muted)}
.radar-threshold{fill:none;stroke:var(--navy);stroke-dasharray:5 5;stroke-width:1.5}
.radar-base{fill:rgba(177,202,218,.35);stroke:var(--azure);stroke-opacity:.55;stroke-width:1.8}.radar-base-dot{fill:var(--azure);fill-opacity:.55}
.radar-latest{fill:rgba(24,202,168,.16);stroke:var(--patina);stroke-width:2.6}.radar-latest-dot{fill:var(--patina)}
.legend{display:flex;flex-wrap:wrap;justify-content:center;gap:18px;font-size:13px;color:var(--muted);margin-top:6px}
.lg-line:before{content:"";display:inline-block;width:18px;height:0;border-top:3px solid var(--c);margin-right:7px;vertical-align:middle}
.lg-line.base{--c:rgba(34,67,162,.55)}.lg-line.latest{--c:var(--patina)}.lg-line.th:before{border-top:2px dashed var(--navy)}
.dims{display:grid;gap:14px}
.dim-head{display:flex;justify-content:space-between;font-size:14px;font-weight:500}
.dim-val.ok{color:#0a6b58}.dim-val.low{color:#b8300d}
.dim-track{position:relative;height:10px;border-radius:6px;background:var(--shade);margin:6px 0 4px}
.dim-fill{position:absolute;left:0;top:0;bottom:0;width:var(--w);border-radius:6px;background:var(--patina);animation:grow 1s cubic-bezier(.2,.8,.2,1) both}
.dim-fill.low{background:var(--orange)}
.dim-th{position:absolute;top:-4px;bottom:-4px;width:2px;background:var(--navy);border-radius:1px}
.dim-min{position:absolute;top:2px;width:6px;height:6px;margin-left:-3px;border-radius:50%;background:#fff;border:1.5px solid var(--navy)}
.dim-foot{display:flex;gap:14px;font-size:11.5px;color:var(--muted)}.dim-foot .below{color:#b8300d}
@keyframes grow{from{width:0}}
.heat-card{overflow-x:auto}
.heatmap{display:grid;gap:5px;min-width:720px}
.hm-row{display:grid;grid-template-columns:84px repeat(8,1fr);gap:5px;text-decoration:none}
.hm-row.head .hm-h{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);text-align:center;padding-bottom:4px}
.hm-id{font-weight:700;color:var(--azure);font-size:13px;align-self:center}
.hm{display:flex;align-items:center;justify-content:center;height:34px;border-radius:8px;font-weight:700;font-size:14px}
.hm.hi{background:rgba(24,202,168,.55);color:#053d32}.hm.ok{background:rgba(177,202,218,.55);color:var(--navy)}.hm.lo{background:rgba(255,69,26,.85);color:#fff}.hm.na{background:var(--shade);color:var(--muted)}
a.hm-row:hover .hm{filter:brightness(.96)}
.gates{display:grid;grid-template-columns:repeat(5,1fr);gap:14px}
.gate{background:#fff;border-radius:18px;padding:20px;box-shadow:var(--shadow);display:flex;flex-direction:column}
.gate-top{display:flex;justify-content:space-between;align-items:flex-start;gap:8px}
.gate-name{font-weight:500;font-size:14px;line-height:1.3}
.gate-big{font-size:34px;font-weight:700;margin:14px 0 2px;letter-spacing:-.02em}
.gate-sub{font-size:12px;color:var(--muted);min-height:36px}
.gdots{display:flex;flex-wrap:wrap;gap:4px;margin-top:auto;padding-top:14px}
.gdot{width:10px;height:10px;border-radius:50%;background:var(--shade)}.gdot.pass{background:var(--patina)}.gdot.fail{background:var(--orange)}
.gate-fail{margin-top:10px;font-size:12px;color:#b8300d}
.grid-assert{display:grid;grid-template-columns:.8fr 1.2fr;gap:18px}
.center{display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}
.donut{width:190px;height:190px}.donut-track{fill:none;stroke:var(--shade)}
.donut-fill{fill:none;stroke-linecap:butt;animation:segIn 1s ease both}.donut-fill.pass{stroke:var(--patina)}.donut-fill.fail{stroke:var(--orange)}
.donut-num{font-size:34px;font-weight:700;fill:var(--navy)}.donut-of{font-size:18px;font-weight:300}.donut-label{font-size:11px;fill:var(--muted);letter-spacing:.1em;text-transform:uppercase}
.cats{display:grid;gap:12px}
.cat-row{display:grid;grid-template-columns:120px 1fr 56px;gap:12px;align-items:center;font-size:14px}
.cat-name{text-transform:capitalize;font-weight:500}.cat-val{text-align:right;color:var(--muted)}
.cat-track{height:12px;border-radius:7px;background:var(--shade);position:relative;overflow:hidden}
.cat-fill{position:absolute;inset:0 auto 0 0;width:var(--w);background:var(--patina);border-radius:7px;animation:grow 1s cubic-bezier(.2,.8,.2,1) both}
.cat-miss{position:absolute;top:0;bottom:0;right:0;margin-left:3px;background:var(--orange);border-radius:0 7px 7px 0}
.afl{list-style:none;margin:0;padding:0;display:grid;gap:12px}
.af{border:1px solid var(--line);border-left:4px solid var(--orange);border-radius:12px;padding:14px 16px}
.af.soft{border-left-color:var(--amber)}
.af-head{display:flex;gap:10px;align-items:center}.af-id{font-weight:700;color:var(--azure);text-decoration:none}.af-kind{font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted)}
.af-text{margin:8px 0 0;font-weight:500}.af-ev{margin:8px 0 0;font-size:13.5px;color:var(--muted)}.af-ev span{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--azure);margin-bottom:2px}
.all-clear{display:flex;gap:20px;align-items:center}.big-check{width:56px;height:56px;border-radius:50%;background:var(--patina);color:#fff;display:flex;align-items:center;justify-content:center;font-size:28px;font-weight:700;flex:none}
.all-clear h3{margin-bottom:4px}.all-clear p{margin:0}
.grid-lat{display:grid;grid-template-columns:1.3fr .7fr;gap:18px}
.lat-chart{position:relative;display:grid;gap:9px;--lab:76px;--val:62px;padding-top:24px}
.lat-row{display:grid;grid-template-columns:var(--lab) 1fr var(--val);align-items:center;gap:0;font-size:13px}
.lat-id{font-weight:700;color:var(--azure);text-decoration:none}
.lat-track{height:14px;background:var(--shade);border-radius:7px;position:relative;overflow:hidden;margin-right:10px}
.lat-fill{position:absolute;inset:0 auto 0 0;width:var(--w);border-radius:7px;background:var(--azure);animation:grow 1s cubic-bezier(.2,.8,.2,1) both}.lat-fill.over{background:var(--amber)}
.lat-val{text-align:right;color:var(--muted)}
.lat-target{position:absolute;top:0;bottom:0;border-left:2px dashed var(--navy);z-index:1}
.lat-target span{position:absolute;top:0;left:6px;font-size:11px;white-space:nowrap;color:var(--navy);font-weight:500}
.tiles{display:grid;gap:14px;align-content:start}
.tile{background:#fff;border-radius:18px;padding:18px 22px;box-shadow:var(--shadow);border-left:4px solid var(--arctic)}
.tile-v{font-size:28px;font-weight:700;letter-spacing:-.01em}.tile-v small{font-size:14px;font-weight:400;color:var(--muted)}.tile-l{font-size:12.5px;color:var(--muted)}
.quotes{columns:3 300px;column-gap:18px}
.quote{break-inside:avoid;margin:0 0 18px;background:#fff;border-radius:18px;padding:28px 24px 18px;box-shadow:var(--shadow);position:relative}
.quote:before{content:"\\201C";position:absolute;top:2px;left:18px;font-size:64px;line-height:1;color:var(--orange);font-family:Georgia,serif}
.quote blockquote{margin:14px 0 12px;font-size:16px;line-height:1.45}
.quote figcaption{font-size:12.5px;color:var(--muted)}.quote figcaption a{font-weight:700;color:var(--azure);text-decoration:none}
.filters{display:flex;justify-content:space-between;gap:12px;align-items:center;margin-bottom:14px;flex-wrap:wrap}
.flt-group{display:flex;flex-wrap:wrap;gap:8px}
.flt,.expand{border:1px solid var(--line);background:#fff;border-radius:20px;padding:6px 14px;font:500 13px Roboto,"Segoe UI",sans-serif;color:var(--navy);cursor:pointer;transition:all .15s}
.flt:hover,.expand:hover{border-color:var(--azure)}
.flt.on{background:var(--navy);color:#fff;border-color:var(--navy)}
.uats{display:grid;gap:10px}
details.uat{background:#fff;border-radius:16px;box-shadow:var(--shadow);border-left:5px solid var(--shade);scroll-margin-top:76px}
details.uat.pass{border-left-color:var(--patina)}details.uat.fail{border-left-color:var(--orange)}details.uat.inc{border-left-color:var(--amber)}
details.uat > summary{list-style:none;cursor:pointer;display:grid;grid-template-columns:72px 1fr auto auto 18px;gap:14px;align-items:center;padding:16px 20px}
details.uat > summary::-webkit-details-marker{display:none}
details.uat > summary .u-title .tag{margin-left:8px}
.u-meta{display:flex;gap:6px}
.chev{width:9px;height:9px;border-right:2px solid var(--muted);border-bottom:2px solid var(--muted);transform:rotate(45deg);transition:transform .2s;margin-top:-4px}
details.uat[open] > summary .chev{transform:rotate(225deg);margin-top:4px}
.u-body{padding:4px 24px 22px;border-top:1px solid var(--line)}
.persona{display:flex;gap:14px;align-items:flex-start;margin-top:18px}
.avatar{width:42px;height:42px;border-radius:50%;flex:none;background:var(--arctic);color:var(--navy);font-weight:700;display:flex;align-items:center;justify-content:center;font-size:18px}
.p-name{font-weight:500}.p-goal{color:var(--muted);font-size:14px;margin-top:2px}
.p-events{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.ev-chip{font-size:11.5px;padding:2px 9px;border-radius:12px;border:1px solid var(--arctic);color:var(--azure)}
.why-voice{font-size:13.5px;margin:14px 0 0;color:var(--muted)}.why-voice span{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--azure);margin-bottom:2px}
.attempt{margin-top:18px}
.att-head{font-weight:700;margin-bottom:8px;display:flex;gap:10px;align-items:center}
.u-cols{display:grid;grid-template-columns:1fr 1fr;gap:28px}
.u-body h4{font-size:11.5px;letter-spacing:.1em;text-transform:uppercase;color:var(--azure);font-weight:500;margin:16px 0 8px}
.why{background:rgba(255,69,26,.06);border-radius:12px;padding:2px 16px 10px;margin-top:12px}.why ul{margin:0;padding-left:18px;font-size:14px}
.outcome{margin:0;font-size:14px}.outcome.ok b{color:#0a6b58}.outcome.bad b{color:#b8300d}
blockquote.summary{margin:0;padding:12px 16px;border-left:3px solid var(--arctic);background:var(--nimbus);border-radius:0 12px 12px 0;font-size:14px;font-style:italic}
.issues{margin:0;padding-left:0;list-style:none;font-size:13.5px}.issues li{margin:4px 0}
.sev{font-size:10.5px;text-transform:uppercase;letter-spacing:.06em;padding:1px 7px;border-radius:8px;background:var(--shade);margin-right:4px}.sev.major{background:rgba(255,69,26,.14);color:#b8300d}
.sbars{display:grid;gap:7px}
.sbar{display:grid;grid-template-columns:92px 1fr 46px;gap:10px;align-items:center;font-size:13px}
.sbar-t{position:relative;height:8px;background:var(--shade);border-radius:5px}
.sbar-f{position:absolute;inset:0 auto 0 0;width:var(--w);border-radius:5px;background:var(--patina)}.sbar-f.low{background:var(--orange)}
.sbar-th{position:absolute;top:-3px;bottom:-3px;width:2px;background:var(--navy)}
.sbar-v{text-align:right;font-weight:700}.sbar-v small{font-weight:400;color:var(--muted)}
.gl,.al{list-style:none;margin:0;padding:0;display:grid;gap:6px;font-size:13.5px}
.g{display:flex;gap:8px;align-items:center}.g-v{margin-left:auto;color:var(--muted);font-size:12.5px}
.g-i,.a-i{width:18px;height:18px;border-radius:50%;flex:none;display:inline-flex;align-items:center;justify-content:center;font-size:10px;font-weight:700;color:#fff;background:var(--shade)}
.g.pass .g-i,.a.pass .a-i{background:var(--patina)}.g.fail .g-i,.a.fail .a-i{background:var(--orange)}.g.none .g-i,.a.none .a-i{color:var(--muted)}
.a{display:flex;gap:10px;align-items:flex-start;padding:8px 0;border-bottom:1px solid var(--line)}.a:last-child{border-bottom:none}
.a-kind{font-size:10.5px;text-transform:uppercase;letter-spacing:.08em;color:var(--azure);font-weight:700;margin-right:4px}
details.ev summary{cursor:pointer;font-size:12px;color:var(--azure);margin-top:4px}details.ev p{margin:6px 0 0;font-size:13px;color:var(--muted);background:var(--nimbus);border-radius:8px;padding:8px 12px}
.u-foot{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin-top:16px;padding-top:14px;border-top:1px solid var(--line);font-size:12.5px}
.uf-l{font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--azure);font-weight:500}.uf-i{color:var(--muted)}
.timeline{display:grid;gap:0}
.step{display:grid;grid-template-columns:74px 1fr;gap:20px;position:relative;padding-bottom:26px}
.step:not(:last-child):before{content:"";position:absolute;left:36px;top:58px;bottom:0;width:2px;background:var(--shade)}
.node{width:74px;height:58px;border-radius:29px;background:var(--shade);color:var(--navy);font-weight:700;display:flex;align-items:center;justify-content:center;font-size:17px}
.node.last{background:var(--navy);color:#fff;box-shadow:0 0 0 5px rgba(177,202,218,.45)}
.step-body{padding-top:10px}
.rchips{display:flex;flex-wrap:wrap;gap:10px}
.rchip{display:grid;grid-template-columns:auto 76px auto;gap:8px;align-items:center;background:var(--nimbus);border:1px solid var(--line);border-radius:12px;padding:7px 12px;font-size:13px}
.rc-id{font-weight:700}.rc-bar{height:7px;background:var(--shade);border-radius:4px;position:relative;overflow:hidden}.rc-pass{position:absolute;inset:0 auto 0 0;width:var(--w);background:var(--patina)}.rc-n{color:var(--muted)}
.change{margin-top:14px;background:var(--nimbus);border-radius:14px;padding:12px 18px;border-left:4px solid var(--orange)}
.ch-head{font-weight:700;font-size:13.5px;color:var(--azure)}
.change ul{margin:6px 0 0;padding-left:18px;font-size:14px}.ch-skills{margin-top:8px;display:flex;gap:6px;flex-wrap:wrap}
.grid-method{display:grid;grid-template-columns:1fr 1fr;gap:18px}.grid-method .card + .card{margin-top:0}
.arch-svg{width:100%;display:block;margin-bottom:10px}
.a-zone{fill:var(--nimbus);stroke:var(--line)}.a-zt{font-size:11px;letter-spacing:.12em;text-transform:uppercase;fill:var(--azure);font-weight:500}
.a-box{fill:#fff;stroke:var(--arctic)}.a-box.strong{stroke:var(--orange);stroke-width:1.6}
.a-bt{font-size:12.5px;font-weight:500;fill:var(--navy)}.a-bs{font-size:10px;fill:var(--muted)}
.a-link{fill:none;stroke:var(--orange);stroke-width:2}.a-link.dash{stroke-dasharray:5 4;stroke:var(--azure)}
.a-lt{font-size:10.5px;fill:var(--navy);font-weight:500}
ol.four{margin:0 0 10px;padding-left:20px}ol.four li{margin:5px 0}
ul.who{list-style:none;margin:0;padding:0;display:grid;gap:8px}
ul.who li{display:grid;grid-template-columns:150px 1fr;gap:12px;font-size:13.5px;padding:10px 14px;background:var(--nimbus);border-radius:12px}
.who-k{font-weight:700;color:var(--navy)}
table.data{width:100%;border-collapse:collapse;font-size:13.5px}
table.data th,table.data td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line)}
table.data thead th{font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);font-weight:500}
table.data td{font-weight:700}
.honesty ul{margin:0;padding-left:18px}.honesty li{margin:7px 0}.honesty ul ul{margin-top:6px}
.honesty ul.ctl{columns:2;font-size:13px;margin:6px 0 8px}.honesty ul.ctl li{margin:2px 0;text-transform:none}
footer{margin-top:80px;background:#fff;border-top:1px solid var(--line)}
footer .wrap{display:flex;justify-content:space-between;align-items:center;gap:24px;padding-top:26px;padding-bottom:30px;font-size:12px;color:var(--muted)}
footer .logo{height:24px}
html.js .reveal{opacity:0;transform:translateY(18px);transition:opacity .7s ease,transform .7s cubic-bezier(.2,.8,.2,1)}
html.js .reveal.in{opacity:1;transform:none}
@media (prefers-reduced-motion:reduce){html.js .reveal{opacity:1;transform:none;transition:none}.ring-seg,.dim-fill,.cat-fill,.lat-fill,.donut-fill{animation:none}}
@media (max-width:1000px){.hero-grid,.grid-2,.grid-assert,.grid-lat,.grid-method,.u-cols{grid-template-columns:1fr}.kpis{grid-template-columns:repeat(2,1fr)}.gates{grid-template-columns:repeat(2,1fr)}.hero h1{font-size:40px}details.uat > summary{grid-template-columns:64px 1fr auto 18px}details.uat > summary .u-meta{display:none}.sn-links{display:none}}
@media print{.subnav{display:none}html.js .reveal{opacity:1;transform:none}body{background:#fff}.hero{-webkit-print-color-adjust:exact;print-color-adjust:exact}.card,.kpi,.gate,.tile,.quote,details.uat{box-shadow:none;border:1px solid var(--line)}details.uat{break-inside:avoid}.filters{display:none}section{break-inside:avoid-page}}
`;

const SCRIPT = `
(function(){
  document.documentElement.classList.add('js');
  function ready(fn){ if (document.readyState !== 'loading') fn(); else document.addEventListener('DOMContentLoaded', fn); }
  ready(function(){
    var reveal = Array.prototype.slice.call(document.querySelectorAll('.reveal'));
    var counted = false;
    function countUp(){
      if (counted) return; counted = true;
      Array.prototype.forEach.call(document.querySelectorAll('.num[data-count]'), function(el){
        var target = parseFloat(el.getAttribute('data-count')); var digits = parseInt(el.getAttribute('data-digits') || '0', 10);
        if (!isFinite(target)) return; var start = null;
        function step(ts){ if (!start) start = ts; var p = Math.min(1, (ts - start) / 1100); var eased = 1 - Math.pow(1 - p, 3);
          el.textContent = (target * eased).toFixed(digits); if (p < 1) requestAnimationFrame(step); }
        requestAnimationFrame(step);
      });
    }
    if ('IntersectionObserver' in window) {
      var io = new IntersectionObserver(function(items){ items.forEach(function(item){ if (item.isIntersecting) { item.target.classList.add('in'); if (item.target.classList.contains('kpis')) countUp(); io.unobserve(item.target); } }); }, { threshold: 0.08 });
      reveal.forEach(function(el){ io.observe(el); });
    } else { reveal.forEach(function(el){ el.classList.add('in'); }); }
    setTimeout(function(){ reveal.forEach(function(el){ el.classList.add('in'); }); countUp(); }, 2500);
    var nav = document.querySelector('.subnav'); var hero = document.querySelector('.hero');
    if (nav && hero && 'IntersectionObserver' in window) {
      new IntersectionObserver(function(items){ nav.classList.toggle('show', !items[0].isIntersecting); }, { threshold: 0 }).observe(hero);
      var navLinks = {}; Array.prototype.forEach.call(nav.querySelectorAll('a[data-section]'), function(link){ navLinks[link.getAttribute('data-section')] = link; });
      var spy = new IntersectionObserver(function(items){ items.forEach(function(item){ var link = navLinks[item.target.id]; if (link && item.isIntersecting) { Object.keys(navLinks).forEach(function(key){ navLinks[key].classList.toggle('on', navLinks[key] === link); }); } }); }, { rootMargin: '-45% 0px -50% 0px' });
      Object.keys(navLinks).forEach(function(id){ var section = document.getElementById(id); if (section) spy.observe(section); });
    }
    Array.prototype.forEach.call(document.querySelectorAll('.copy[data-copy]'), function(btn){
      btn.addEventListener('click', function(event){ event.preventDefault(); event.stopPropagation();
        var text = btn.getAttribute('data-copy');
        function done(){ btn.classList.add('done'); setTimeout(function(){ btn.classList.remove('done'); }, 1600); }
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, function(){});
        else { var area = document.createElement('textarea'); area.value = text; document.body.appendChild(area); area.select(); try { document.execCommand('copy'); done(); } catch (e) {} document.body.removeChild(area); }
      });
    });
    var cards = Array.prototype.slice.call(document.querySelectorAll('details.uat'));
    Array.prototype.forEach.call(document.querySelectorAll('.flt'), function(btn){
      btn.addEventListener('click', function(){
        Array.prototype.forEach.call(document.querySelectorAll('.flt'), function(other){ other.classList.toggle('on', other === btn); });
        var filter = btn.getAttribute('data-filter');
        cards.forEach(function(card){
          var show = filter === 'all' || card.getAttribute('data-status') === filter || card.getAttribute('data-category') === filter || (filter === 'critical' && card.getAttribute('data-critical') === '1');
          card.style.display = show ? '' : 'none';
        });
      });
    });
    var expand = document.querySelector('[data-expand]');
    if (expand) expand.addEventListener('click', function(){
      var open = expand.getAttribute('data-open') !== '1';
      cards.forEach(function(card){ card.open = open; });
      expand.setAttribute('data-open', open ? '1' : '0'); expand.textContent = open ? 'Collapse all' : 'Expand all';
    });
    Array.prototype.forEach.call(document.querySelectorAll('a[href^="#UAT-"]'), function(link){
      link.addEventListener('click', function(){ var target = document.getElementById(link.getAttribute('href').slice(1)); if (target && target.tagName === 'DETAILS') target.open = true; });
    });
  });
})();
`;

function page({ title, body }) {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(title)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Roboto:wght@300;400;500;700&family=Roboto+Mono:wght@500&display=swap" rel="stylesheet">
<style>${STYLES}</style>
<script>${SCRIPT}</script>
</head>
<body>
${body}
</body>
</html>
`;
}

function footer(model, generatedAt) {
  return `<footer><div class="wrap"><div>${logoMarkup('color', 'logo')}</div><div>Generated by the aux-ava-voice-tests skill on ${esc(generatedAt.toISOString().replace('T', ' ').slice(0, 16))} UTC · rounds ${esc(model.rounds.map((round) => round.id).join(', '))} · evidence in .ava-lifecycle/${esc(model.suite.ava?.slug || '')}/voice-uat/rounds</div></div></footer>`;
}

function renderReport(voiceDir, options = {}) {
  const model = buildReportModel(voiceDir);
  if (options.round && !model.rounds.some((round) => round.id === options.round)) throw new SafeError(`Round ${options.round} has no scorecard.`, 'NO_SCORECARD');
  const generatedAt = options.now || new Date();
  const body = [
    heroSection(model),
    '<main>',
    kpiSection(model),
    matrixSection(model),
    voiceSection(model),
    gatesSection(model),
    assertionsSection(model),
    latencySection(model),
    quotesSection(model),
    detailsSection(model),
    journeySection(model),
    methodSection(model),
    '</main>',
    footer(model, generatedAt),
  ].join('\n');
  const html = page({ title: `Voice UAT report - ${model.avaName}`, body });
  return { html, passed: model.certified, certified: model.certified, finalRound: model.finalRound.id, model: summarizeModel(model) };
}

function summarizeModel(model) {
  return {
    ava: model.avaName,
    slug: model.suite.ava?.slug || null,
    certified: model.certified,
    uats: model.counts,
    latest_versions: model.latestByVersion,
    final_version: model.finalVersion,
    rounds: model.rounds.map((round) => round.id),
    calls: model.totals.calls,
    minutes: Number(model.totals.minutes.toFixed(1)),
    usd: Number(model.totals.usd.toFixed(2)),
    not_certified_because: model.notCertifiedReasons,
  };
}

/** One page over several AVAs, linking each full report: targets are [{ voiceDir, href }]. */
function renderPortfolio(targets, options = {}) {
  if (!targets.length) throw new SafeError('No AVA reports to combine.', 'NO_SCORECARD');
  const items = targets.map((target) => ({ model: buildReportModel(target.voiceDir), href: target.href }));
  const generatedAt = options.now || new Date();
  const total = items.reduce((sum, item) => ({
    uats: sum.uats + item.model.counts.total,
    pass: sum.pass + item.model.counts.pass,
    calls: sum.calls + item.model.totals.calls,
    minutes: sum.minutes + item.model.totals.minutes,
    usd: sum.usd + item.model.totals.usd,
  }), { uats: 0, pass: 0, calls: 0, minutes: 0, usd: 0 });
  const cards = items.map((item, index) => {
    const { model, href } = item;
    const head = headline(model);
    const failing = model.entries.filter((entry) => entry.verdict !== 'pass');
    return `<article class="pcard reveal"><div class="pc-ring">${verdictRing(model.entries, { idPrefix: `p${index}`, size: 220, stroke: 16 })}</div>
<div class="pc-body"><div class="eyebrow">${esc([model.suite.ava?.company, model.suite.ava?.language].filter(Boolean).join(' · '))}</div><h2>${esc(model.avaName)}</h2>
<p class="pc-head">${esc(head.text)}</p><div class="status-l ${model.certified ? 'certified' : 'indicative'}"><span class="status-dot"></span>${model.certified ? 'Certified' : 'Not certified'} · latest ${esc(versionLabel(model.finalVersion))}</div>
<div class="pc-stats"><span><b>${model.totals.calls}</b> calls</span><span><b>${model.rounds.length}</b> rounds</span><span><b>${model.voiceMean === null ? 'n/a' : model.voiceMean.toFixed(2)}</b> mean voice score</span><span><b>${model.must.filter((row) => row.assertion.verdict === 'pass').length}/${model.must.length}</b> must assertions</span></div>
${failing.length ? `<div class="pc-fail"><span>Still open</span>${failing.map((entry) => `<a href="${esc(href)}#${esc(entry.id)}">${esc(entry.id)} ${esc(entry.title)}</a>`).join('')}</div>` : '<div class="pc-ok">Every UAT passed its latest attempt.</div>'}
<a class="pc-link" href="${esc(href)}">Open the full report →</a></div></article>`;
  }).join('');
  const body = `<header class="hero portfolio"><svg class="hero-orbits" viewBox="0 0 800 800" aria-hidden="true"><circle cx="560" cy="300" r="140"/><circle cx="560" cy="300" r="230"/><circle cx="560" cy="300" r="330"/><circle cx="560" cy="300" r="440"/></svg>
<div class="wrap"><div class="topbar">${logoMarkup('white', 'logo')}<span class="eyebrow light">Voice UAT portfolio</span></div>
<div class="hero-grid"><div class="hero-copy reveal"><div class="eyebrow light">Agentic Virtual Agents · tested over real phone calls</div><h1>${esc(options.title || 'Voice UAT portfolio')}</h1><div class="accent-bar"></div>
<p class="headline">${total.pass} of ${total.uats} voice UATs passing on their latest attempt across ${plural(items.length, 'AVA')}, from ${total.calls} real phone calls (${Math.round(total.minutes)} minutes, ${total.usd.toFixed(2)} USD of AI caller usage).</p>
<div class="status ${items.every((item) => item.model.certified) ? 'certified' : 'indicative'}"><span class="status-dot"></span>${items.filter((item) => item.model.certified).length} of ${items.length} certified <span class="status-sub">open each report for the reasons and the evidence</span></div></div>
<div class="hero-ring reveal">${verdictRing(items.flatMap((item) => item.model.entries), { idPrefix: 'pall', label: 'UATs passing' })}<div class="ring-caption">${items.map((item) => esc(item.model.avaName)).join(' · ')}</div></div></div></div></header>
<main class="wrap pgrid">${cards}</main>${`<footer><div class="wrap"><div>${logoMarkup('color', 'logo')}</div><div>Generated by the aux-ava-voice-tests skill on ${esc(generatedAt.toISOString().replace('T', ' ').slice(0, 16))} UTC</div></div></footer>`}`;
  const extra = `.hero.portfolio{padding-bottom:110px}.pgrid{display:grid;gap:22px;margin-top:-70px;position:relative;z-index:2}
.pcard{background:#fff;border-radius:22px;box-shadow:var(--shadow);display:grid;grid-template-columns:260px 1fr;gap:26px;padding:26px 30px;align-items:center}
.pc-ring{display:flex;justify-content:center}.pc-ring .ring{width:230px;height:230px;filter:none}.pc-ring .ring-track{stroke:var(--shade)}
.pc-body h2{font-size:28px;margin:6px 0 4px}.pc-head{font-size:18px;font-weight:300;margin:0 0 10px}
.status-l{display:inline-flex;align-items:center;gap:9px;font-size:13px;font-weight:500;padding:6px 14px 6px 11px;border-radius:20px;background:var(--nimbus);border:1px solid var(--line)}
.status-l .status-dot{width:9px;height:9px;border-radius:50%;background:var(--amber)}.status-l.certified .status-dot{background:var(--patina)}
.pc-stats{display:flex;flex-wrap:wrap;gap:18px;margin:16px 0 12px;font-size:13.5px;color:var(--muted)}.pc-stats b{color:var(--navy);font-size:17px}
.pc-fail{display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:13px}.pc-fail span{font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:#b8300d;font-weight:700}
.pc-fail a{background:rgba(255,69,26,.08);border-radius:8px;padding:3px 10px;text-decoration:none;color:#8f2509}
.pc-ok{font-size:14px;color:#0a6b58;font-weight:500}
.pc-link{display:inline-block;margin-top:16px;font-weight:700;color:var(--azure);text-decoration:none}
@media (max-width:900px){.pcard{grid-template-columns:1fr}}`;
  return { html: page({ title: options.title || 'Voice UAT portfolio', body: body.replace('</main>', '</main>') }).replace('</style>', `${extra}</style>`) };
}

module.exports = { buildReportModel, esc, renderPortfolio, renderReport, staleScorecardRounds, summarizeModel };
