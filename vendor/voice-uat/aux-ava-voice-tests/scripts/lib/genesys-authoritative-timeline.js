'use strict';

const { detectSpeechRegions, lastRegionEndBefore, firstRegionStartAfter } = require('./vad-energy');

function clock(ms) {
  if (!Number.isFinite(ms)) return '--:--.-';
  const t = Math.max(0, ms);
  const m = Math.floor(t / 60000);
  const s = ((t % 60000) / 1000).toFixed(1).padStart(4, '0');
  return `${String(m).padStart(2, '0')}:${s}`;
}

function botPromptText(turn) {
  if (typeof turn.bot_prompts === 'string' && turn.bot_prompts.trim()) return turn.bot_prompts.trim();
  const raw = turn.botPrompts ?? turn.bot_prompts;
  if (Array.isArray(raw)) return raw.map((row) => String(row ?? '').trim()).filter(Boolean).join(' ');
  if (typeof raw === 'string') return raw.trim();
  const snippet = turn.prompt_snippet;
  return snippet && snippet.trim() ? snippet.trim() : '';
}

// Judges decide assertions from this text: never cut it silently, or the cut reads
// as the AVA never having said the rest.
const TURN_TEXT_MAX_CHARS = 2000;

function capTurnText(text) {
  const value = String(text || '');
  return value.length > TURN_TEXT_MAX_CHARS ? `${value.slice(0, TURN_TEXT_MAX_CHARS)} … [truncated]` : value;
}

function userInputText(turn) {
  const raw = turn.user_input ?? turn.userInput;
  return typeof raw === 'string' && raw.trim() ? raw.replace(/\s+/g, ' ').trim() : null;
}

function vadWindowForMs(regions, targetMs, { kind = 'start' } = {}) {
  if (!Number.isFinite(targetMs) || !regions?.length) return null;
  const region = kind === 'end'
    ? lastRegionEndBefore(regions, targetMs + 200)
    : firstRegionStartAfter(regions, Math.max(0, targetMs - 500));
  if (!region) return null;
  return {
    start_ms: region.start_ms,
    end_ms: region.end_ms,
    source: 'recording_vad',
  };
}

const VAD_BOUNDARY_TOLERANCE_MS = 300;
const UTTERANCE_PAUSE_MS = 1000;

/**
 * VAD splits one long utterance into several regions at sentence pauses longer than its hangover,
 * so the first region alone truncates long AVA turns. Extend it over every later region that starts
 * before the next turn's AVA processing start (the next AVA audio cannot start earlier); the last
 * turn has no such anchor, so it only joins pauses up to UTTERANCE_PAUSE_MS. A first region that
 * starts after the anchor belongs to a later utterance, so no window beats a wrong one.
 */
function vadUtteranceWindow(regions, targetMs, boundaryMs) {
  const first = vadWindowForMs(regions, targetMs, { kind: 'start' });
  if (!first) return null;
  const bounded = Number.isFinite(boundaryMs);
  if (bounded && first.start_ms >= boundaryMs + VAD_BOUNDARY_TOLERANCE_MS) return null;
  let endMs = first.end_ms;
  for (const region of regions) {
    if (region.start_ms <= first.start_ms) continue;
    if (bounded ? region.start_ms >= boundaryMs : region.start_ms - endMs > UTTERANCE_PAUSE_MS) break;
    endMs = Math.max(endMs, region.end_ms);
  }
  return { ...first, end_ms: endMs, merged: endMs !== first.end_ms };
}

/**
 * Genesys input_started_ms is not the caller's speech onset (it can land mid-utterance or at its
 * end), but AVA processing starts right after STT endpoints the caller. So the caller utterance is
 * the cluster of caller regions that ends just before this turn's AVA processing start and begins
 * after the previous turn's, joined across pauses up to UTTERANCE_PAUSE_MS.
 */
function vadCallerWindow(regions, lowerMs, upperMs) {
  if (!regions?.length || !Number.isFinite(upperMs)) return null;
  const limit = upperMs + VAD_BOUNDARY_TOLERANCE_MS;
  const candidates = regions.filter((region) => region.end_ms <= limit && (!Number.isFinite(lowerMs) || region.start_ms >= lowerMs));
  if (!candidates.length) return null;
  let firstIndex = candidates.length - 1;
  while (firstIndex > 0 && candidates[firstIndex].start_ms - candidates[firstIndex - 1].end_ms <= UTTERANCE_PAUSE_MS) firstIndex -= 1;
  return {
    start_ms: candidates[firstIndex].start_ms,
    end_ms: candidates[candidates.length - 1].end_ms,
    source: 'recording_vad',
  };
}

function nextProcessingStartAfter(reportingTurns, index) {
  for (let next = index + 1; next < reportingTurns.length; next += 1) {
    if (Number.isFinite(reportingTurns[next].ava_processing_start_ms)) return reportingTurns[next].ava_processing_start_ms;
  }
  return null;
}

function previousProcessingStartBefore(reportingTurns, index) {
  for (let previous = index - 1; previous >= 0; previous -= 1) {
    if (Number.isFinite(reportingTurns[previous].ava_processing_start_ms)) return reportingTurns[previous].ava_processing_start_ms;
  }
  return null;
}

function runConsistencyChecks({ sequence, reportingTurns, xaiTranscript, botflowEndMs, avaHeardFromMs = null }) {
  const failures = [];
  const advisories = [];
  const advisoryCodes = [];
  for (let i = 0; i < reportingTurns.length; i += 1) {
    const t = reportingTurns[i];
    const user = userInputText(t);
    const avaStart = t.ava_processing_start_ms;
    const inputStart = t.input_started_ms;
    if (user && Number.isFinite(inputStart) && Number.isFinite(avaStart) && inputStart > avaStart) {
      failures.push(`turn${t.turn_index}: userInput starts after AVA processing (${inputStart}>${avaStart})`);
    }
    if (i > 0) {
      const prev = reportingTurns[i - 1];
      const prevEnd = prev.turn_complete_ms;
      if (Number.isFinite(inputStart) && Number.isFinite(prevEnd) && inputStart < prevEnd - 500) {
        advisoryCodes.push('barge_in_overlap_detected');
        advisories.push(`barge_in_overlap_detected: turn${t.turn_index} caller input overlaps prior AVA turn (${inputStart}<${prevEnd}; expected during barge-in)`);
      }
    }
    if (t.ask_result === 'AgentRequestedByUser' && i === 0) {
      failures.push('escalation on first reporting turn');
    }
  }
  const escIdx = reportingTurns.findIndex((t) => t.ask_result === 'AgentRequestedByUser' || (t.tools || []).some((tool) => /escalat|transfer/i.test(tool.name || '')));
  if (escIdx > 0) {
    for (let j = escIdx + 1; j < reportingTurns.length; j += 1) {
      const user = userInputText(reportingTurns[j]);
      if (user) failures.push(`caller userInput after escalation turn (${reportingTurns[j].turn_index})`);
    }
    for (let j = 0; j < escIdx; j += 1) {
      const user = userInputText(reportingTurns[j]);
      if (user && /pásame|persona|asesor|ahora mismo|transfer/i.test(user) && !/no puedo igualar/i.test(botPromptText(reportingTurns[j]))) {
        /* ok — request before escalate */
      }
    }
  }
  if (Array.isArray(xaiTranscript)) {
    // Testing harness: caller speech before the AVA's first turn (over the line's greeting) is
    // speech the bot flow was not yet listening to, so Genesys has no userInput row for it.
    const xaiCaller = xaiTranscript.filter((row) => row.speaker === 'tester' && row.text
      && !(Number.isFinite(avaHeardFromMs) && Number.isFinite(row.start) && row.start < avaHeardFromMs));
    const genesysUsers = reportingTurns.map((t) => userInputText(t)).filter(Boolean);
    if (xaiCaller.length > genesysUsers.length + 2) {
      failures.push('The AI caller transcript has more caller utterances than Genesys userInput rows (misordering risk)');
    }
  }
  if (failures.some((f) => f.includes('after escalation'))) failures.push('escalation_position');
  return {
    ok: failures.length === 0,
    failures,
    advisories,
    advisory_codes: [...new Set(advisoryCodes)],
  };
}

const CALLER_REGION_JOIN_MS = 500;

/**
 * Caller speech that starts inside an AVA prompt (cut-ins, backchannels, talk-over). A flow
 * without barge-in never logs it, so only the recording shows it.
 */
function callerSpeechOverPrompts(sequence, vadCallerRegions, offset) {
  const prompts = sequence.filter((row) => row.who === 'ava' && Number.isFinite(row.audio_start_ms) && Number.isFinite(row.audio_end_ms));
  const joined = [];
  for (const region of [...vadCallerRegions].sort((a, b) => a.start_ms - b.start_ms)) {
    const last = joined[joined.length - 1];
    if (last && region.start_ms - last.end_ms < CALLER_REGION_JOIN_MS) last.end_ms = Math.max(last.end_ms, region.end_ms);
    else joined.push({ start_ms: region.start_ms, end_ms: region.end_ms });
  }
  return joined.flatMap((region) => {
    const start = offset + region.start_ms;
    const prompt = prompts.find((row) => start > row.audio_start_ms && start < row.audio_end_ms);
    return prompt ? [{ start_ms: start, end_ms: offset + region.end_ms, ava_turn: prompt.turn }] : [];
  });
}

// Testing harness: the line's own speech before the AVA. Genesys logs only what the AVA's bot flow
// says and hears, so a greeting or recorded notice the calling flow plays first has no reporting
// turn; the caller hears it all the same. Its words are the greeting the line was given when there
// is one (it plays exactly that), otherwise what the AI caller heard of the agent side before the
// AVA's first prompt; its time is the AVA leg's recorded speech before the AVA's first turn.
const HEARD_AS_AVA = 0.5; // share of a heard line's words found in one AVA prompt

function spokenWords(text) {
  return normalizedSpeech(String(text || '').replace(/\[[^\]]*\]/g, ' ')).split(' ').filter(Boolean);
}

function heardAsAva(text, prompts) {
  const heard = spokenWords(text);
  if (!heard.length) return true;
  return prompts.some((prompt) => {
    const said = new Set(spokenWords(prompt));
    return heard.filter((word) => said.has(word)).length / heard.length >= HEARD_AS_AVA;
  });
}

/** What the caller heard before the AVA spoke, and when the AVA's own speech began (caller clock). */
function heardBeforeAva(xaiTranscript, reportingTurns) {
  const prompts = reportingTurns.map(botPromptText).filter(Boolean);
  const agent = (Array.isArray(xaiTranscript) ? xaiTranscript : [])
    .filter((row) => row.speaker === 'agent' && row.text && Number.isFinite(row.start))
    .sort((a, b) => a.start - b.start);
  const first = agent.findIndex((row) => heardAsAva(row.text, prompts));
  const before = first < 0 ? [] : agent.slice(0, first);
  return {
    text: before.map((row) => String(row.text).trim()).join(' ').replace(/\s+/g, ' ').trim(),
    avaFromMs: first < 0 ? null : agent[first].start,
  };
}

function lineSpeechRow({ flowGreeting, flowGreetingNote, heard, vadAvaRegions, offset, firstAvaAudioMs }) {
  const text = (typeof flowGreeting === 'string' && flowGreeting.trim()) ? flowGreeting.trim() : heard.text;
  if (!text) {
    return flowGreetingNote
      ? { turn: 0, who: 'flow', genesys_ms: null, audio_start_ms: null, audio_end_ms: null, text: flowGreetingNote, source: 'note' }
      : null;
  }
  const limit = Number.isFinite(firstAvaAudioMs) ? firstAvaAudioMs - offset - VAD_BOUNDARY_TOLERANCE_MS : -Infinity;
  const regions = (vadAvaRegions || []).filter((region) => region.end_ms <= limit);
  return {
    turn: 0,
    who: 'flow',
    genesys_ms: null,
    audio_start_ms: regions.length ? offset + Math.min(...regions.map((r) => r.start_ms)) : null,
    audio_end_ms: regions.length ? offset + Math.max(...regions.map((r) => r.end_ms)) : null,
    text: capTurnText(text),
    source: text === heard.text ? 'caller_heard' : 'line_greeting',
  };
}

/**
 * Authoritative sequence: Genesys reporting-turn order; VAD refines audio endpoints only.
 */
function buildAuthoritativeTimeline({
  reportingTurns = [],
  recordingStartIso,
  conversationStartIso,
  vadCallerRegions = [],
  vadAvaRegions = [],
  recordingOffsetMs = null,
  xaiTranscript = [],
  flowGreetingNote = null,
  flowGreeting = null,
}) {
  const recStart = Date.parse(recordingStartIso);
  const convStart = Date.parse(conversationStartIso);
  const offset = Number.isFinite(recordingOffsetMs)
    ? recordingOffsetMs
    : (Number.isFinite(recStart) && Number.isFinite(convStart) ? recStart - convStart : 0);
  const sequence = [];
  let turnNo = 0;
  reportingTurns.forEach((t, index) => {
    const user = userInputText(t);
    const prompt = botPromptText(t);
    if (user) {
      const previousStart = previousProcessingStartBefore(reportingTurns, index);
      let audio = null;
      if (Number.isFinite(t.ava_processing_start_ms)) {
        audio = vadCallerWindow(vadCallerRegions, Number.isFinite(previousStart) ? previousStart - offset : null, t.ava_processing_start_ms - offset);
      } else if (Number.isFinite(t.input_started_ms)) {
        audio = vadWindowForMs(vadCallerRegions, t.input_started_ms - offset, { kind: 'start' });
      }
      sequence.push({
        turn: ++turnNo,
        who: 'caller',
        genesys_ms: t.input_started_ms,
        audio_start_ms: audio ? offset + audio.start_ms : null,
        audio_end_ms: audio ? offset + audio.end_ms : null,
        text: capTurnText(user),
        source: 'genesys_userInput',
        reporting_turn_index: t.turn_index,
        ask_result: t.ask_result,
      });
    }
    if (prompt || t.ask_result === 'AgentRequestedByUser') {
      const anchor = Number.isFinite(t.ava_processing_start_ms) ? t.ava_processing_start_ms : t.turn_complete_ms;
      const nextAnchor = nextProcessingStartAfter(reportingTurns, index);
      const audio = Number.isFinite(anchor)
        ? vadUtteranceWindow(vadAvaRegions, anchor - offset, Number.isFinite(nextAnchor) ? nextAnchor - offset : Infinity)
        : null;
      const text = prompt || `(platform ${t.ask_result || 'close'})`;
      sequence.push({
        turn: ++turnNo,
        who: 'ava',
        genesys_ms: t.turn_complete_ms ?? t.ava_processing_start_ms,
        audio_start_ms: audio ? offset + audio.start_ms : null,
        audio_end_ms: audio ? offset + audio.end_ms : (Number.isFinite(t.turn_complete_ms) ? t.turn_complete_ms : null),
        text: capTurnText(text),
        source: 'genesys_botPrompts',
        reporting_turn_index: t.turn_index,
        ask_result: t.ask_result,
        tools: (t.tools || []).map((tool) => tool.name).filter(Boolean),
      });
    }
  });
  const heard = heardBeforeAva(xaiTranscript, reportingTurns);
  const firstAva = sequence.find((row) => row.who === 'ava' && Number.isFinite(row.audio_start_ms));
  const line = lineSpeechRow({ flowGreeting, flowGreetingNote, heard, vadAvaRegions, offset, firstAvaAudioMs: firstAva?.audio_start_ms });
  if (line) sequence.unshift(line);
  const checks = runConsistencyChecks({ sequence, reportingTurns, xaiTranscript, avaHeardFromMs: heard.avaFromMs });
  return {
    authoritative: true,
    methodology: 'Order from Genesys bot-flow reporting turns (userInput + botPrompts on conversation clock). Recording VAD refines audio endpoints only. The AI caller transcript text is secondary (its timing is unreliable).',
    synthetic_persona_note: 'userInput/botPrompts are synthetic UAT persona speech heard by AVA STT — not customer PII.',
    recording_offset_ms: offset,
    sequence,
    caller_over_ava: callerSpeechOverPrompts(sequence, vadCallerRegions, offset),
    consistency: checks,
    timeline_unreliable: !checks.ok,
    xai_secondary: {
      utterance_count: (xaiTranscript || []).filter((r) => r.text).length,
      note: 'Do not use the AI caller timestamps for turn order.',
    },
  };
}

function normalizedSpeech(text) {
  return String(text || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
}

function isPlatformLine(row, platformPhrases) {
  if (row.who !== 'ava' || !platformPhrases.length) return false;
  const spoken = normalizedSpeech(row.text);
  return Boolean(spoken) && platformPhrases.some((phrase) => normalizedSpeech(phrase) === spoken);
}

function timelineMarkdown(timeline, { platformPhrases = [] } = {}) {
  if (!timeline?.sequence?.length) return ['No authoritative timeline (missing reporting turns).'];
  const lines = [
    timeline.timeline_unreliable ? '**Timeline unreliable** — consistency checks failed; judge with caution.' : '**Timeline authoritative** (Genesys reporting turns + VAD audio endpoints).',
    timeline.synthetic_persona_note,
    ...(timeline.sequence.some((row) => row.who === 'flow' && row.source !== 'note')
      ? ["Who = `flow` is the phone line's own speech before the AVA (its greeting or recorded notice), which the caller hears; Genesys logs it as no AVA turn."]
      : []),
    '',
    '| Turn | Who | Genesys | Audio (rec) | Text |',
    '| --- | --- | --- | --- | --- |',
    ...timeline.sequence.map((row) => {
      const g = Number.isFinite(row.genesys_ms) ? clock(row.genesys_ms) : '—';
      const a = Number.isFinite(row.audio_start_ms)
        ? `${clock(row.audio_start_ms)}${Number.isFinite(row.audio_end_ms) ? `–${clock(row.audio_end_ms)}` : ''}`
        : '—';
      const text = (row.text || '').replace(/\|/g, '/').replace(/\s*[\r\n]+\s*/g, ' ');
      if (isPlatformLine(row, platformPhrases)) return `| ${row.turn} | platform | ${g} | ${a} | ${text} (platform's own goodbye when the AVA ends the conversation; not the AVA's words) |`;
      return `| ${row.turn} | ${row.who} | ${g} | ${a} | ${text} |`;
    }),
  ];
  if (timeline.consistency?.failures?.length) {
    lines.push('', 'Consistency failures:', ...timeline.consistency.failures.map((f) => `- ${f}`));
  }
  if (timeline.consistency?.advisories?.length) {
    lines.push('', 'Consistency advisories (informational; timeline remains authoritative):', ...timeline.consistency.advisories.map((a) => `- ${a}`));
  }
  return lines;
}

module.exports = {
  buildAuthoritativeTimeline,
  heardBeforeAva,
  botPromptText,
  clock,
  runConsistencyChecks,
  timelineMarkdown,
  userInputText,
};