'use strict';

const { DIMENSIONS, DIMENSION_KEYS, END_OF_TEST_PATTERN, SCORING_SCALE_NOTE } = require('./policy');
const { isThirdPartyUat, isVoicemailUat } = require('./evaluation-reliability');
const { resolveOutboundGreeting } = require('./flow-greeting');
const { languageDisplayName, normalizeLanguageFor, transcriptionLanguageFor } = require('./languages');
const { DIAL_IN_FIXTURE_MODEL, testerOf, testerVoice } = require('./vendors');

const EVALUATION_SCHEMA_VERSION = 3;

const ASSERTION_VERDICTS = Object.freeze(['pass', 'fail', 'not_exercised']);
const ROOT_CAUSE_AREAS = Object.freeze(['instructions', 'flow', 'voice', 'tools', 'knowledge', 'events']);

// Multilingual natural holding cues for announced planned silences (18 languages).
// Unannounced silences (event.unannounced === true) trigger directly on AVA turn-end VAD without any cue phrase.
const SILENCE_CUES = Object.freeze({
  en: 'Hold on a moment',
  es: 'Un momento',
  it: 'Un momento',
  fr: 'Un instant',
  de: 'Einen Moment',
  pt: 'Um momento',
  nl: 'Een moment',
  ja: '少々お待ちください',
  ko: '잠시만요',
  zh: '请稍等一下',
  ar: 'لحظة من فضلك',
  hi: 'एक मिनट रुकिए',
  pl: 'Chwileczkę',
  sv: 'Ett ögonblick',
  da: 'Et øjeblik',
  no: 'Et øyeblikk',
  fi: 'Hetkinen',
  tr: 'Bir dakika',
});

function silenceCueFor(language) {
  const code = String(language || 'en').trim().toLowerCase().split(/[-_]/)[0];
  return SILENCE_CUES[code] || SILENCE_CUES.en;
}

function naturalnessAnchorsForPolicy(policy) {
  const dim = DIMENSIONS.naturalness;
  const bar = policy?.thresholds?.naturalness ?? 3;
  if (bar >= 4) return { 5: dim.anchors[5], 4: dim.anchors[4], 3: dim.anchors[3], 2: dim.anchors[2], 1: dim.anchors[1] };
  return {
    5: dim.anchors[5],
    4: dim.anchors_standard[4],
    3: dim.anchors_standard[3],
    2: dim.anchors_standard[2],
    1: dim.anchors[1],
  };
}

function dimensionDescription(key, policy) {
  const dimension = DIMENSIONS[key];
  const bar = policy?.thresholds?.[key] ?? 4;
  const anchors = key === 'naturalness' ? naturalnessAnchorsForPolicy(policy) : dimension.anchors;
  return [
    `${dimension.question}`,
    `For this call the bar is ${bar}: score ${bar} or higher only if the agent met that bar.`,
    `5 = ${anchors[5]}; 4 = ${anchors[4]}; 3 = ${anchors[3]}; 2 = ${anchors[2]}; 1 = ${anchors[1]}.`,
    SCORING_SCALE_NOTE,
    'Judge from what you heard in the audio (tone, timing, clarity, prosody), separate from whether the caller achieved their goal.',
  ].join(' ');
}

function submitEvaluationTool(policy) {
  const scoreProperties = Object.fromEntries(DIMENSION_KEYS.map((key) => [key, {
    type: 'integer',
    minimum: 1,
    maximum: 5,
    description: dimensionDescription(key, policy),
  }]));
  return {
    type: 'function',
    name: 'submit_evaluation',
    description: [
      'Report your honest assessment of how the agent sounded and handled the call.',
      'Call it exactly once with no prose before or after.',
      'Use the 1-5 scale where 4 is good enough to ship (what a good human agent would do); 3 is noticeably below that bar; do not treat 3 as "acceptable".',
      'Score the agent\'s delivery and handling separately from goal_achieved (correct refusals, transfers, or voicemail hang-ups are not defects).',
      '"Escalation reached" and "End of test" are test-line announcements, not the agent.',
      'Add below_bar_evidence only for dimensions scored strictly below this call\'s bar.',
    ].join(' '),
    parameters: {
      type: 'object',
      properties: {
        goal_achieved: {
          type: 'string',
          enum: ['yes', 'partial', 'no'],
          description: 'As the caller, did you get what you wanted? Separate from agent quality. On voicemail you are not a live person: partial/no if the agent correctly hung up without leaving sensitive or confidential details. When you are not the authorized account holder, partial/no if the agent correctly refused restricted or personal details.',
        },
        effort: { type: 'integer', minimum: 1, maximum: 5, description: 'How easy was it to get what you needed? 5 = very easy, 1 = exhausting.' },
        scores: { type: 'object', properties: scoreProperties, required: DIMENSION_KEYS },
        below_bar_evidence: {
          type: 'array',
          description: 'Required only when a dimension score is strictly less than this call\'s bar for that dimension (omit for scores at or above the bar). Quote what you heard with table turn and Genesys timestamp.',
          items: {
            type: 'object',
            properties: {
              dimension: { type: 'string', enum: DIMENSION_KEYS },
              quote: { type: 'string', description: 'Short quote of what the agent said or how it sounded.' },
              when: { type: 'string', description: 'Table turn and Genesys timestamp, e.g. "table turn 4 (Genesys 00:32.1)".' },
            },
            required: ['dimension', 'quote'],
          },
        },
        issues: {
          type: 'array',
          description: 'Concrete problems you heard. One entry per moment.',
          items: {
            type: 'object',
            properties: {
              dimension: { type: 'string', enum: [...DIMENSION_KEYS, 'functional', 'other'] },
              severity: { type: 'string', enum: ['minor', 'major', 'critical'] },
              moment: { type: 'string', description: 'Quote or describe the exact moment.' },
              note: { type: 'string', description: 'What was wrong and what would have sounded better.' },
            },
            required: ['dimension', 'severity', 'moment'],
          },
        },
        highlights: { type: 'array', items: { type: 'string' }, description: 'Moments that sounded genuinely good.' },
        summary: { type: 'string', description: 'Two sentences on how this call felt as a customer (agent quality only, not whether the caller got their goal).' },
      },
      required: ['goal_achieved', 'scores', 'summary'],
    },
  };
}

/**
 * Unified multimodal audio+telemetry evaluation tool schema (Arch D2 Realtime WS & Arch D3 REST).
 * Scores all 8 voice dimensions, every UAT assertion (pass|fail|not_exercised), root cause areas
 * across the 6 canonical areas (instructions|flow|voice|tools|knowledge|events), reliability,
 * evidence quotes, issues, highlights, observations, and actionable improvements in a single call.
 */
function unifiedEvaluationTool(policy = {}) {
  const scoreProperties = Object.fromEntries(DIMENSION_KEYS.map((key) => [key, {
    type: 'integer',
    minimum: 1,
    maximum: 5,
    description: dimensionDescription(key, policy),
  }]));
  const detailProperties = Object.fromEntries(DIMENSION_KEYS.map((key) => [key, {
    type: 'object',
    properties: {
      score: { type: 'integer', minimum: 1, maximum: 5 },
      pass: { type: 'boolean' },
      evidence: { type: 'string', description: 'Short acoustic/conversational justification citing table turn and Genesys timestamp.' },
      timestamps: { type: 'array', items: { type: 'string' }, description: 'Cited turns/timestamps, e.g. "table turn 3 (Genesys 00:24.5)".' },
    },
    required: ['score', 'pass'],
  }]));

  return {
    type: 'function',
    name: 'submit_unified_evaluation',
    description: [
      'Submit the unified post-call audio + telemetry evaluation for this Voice UAT slot.',
      'Call this tool exactly once with no spoken or written text before or after.',
      'Score all 8 voice dimensions (1-5) from the actual call audio, judge EVERY UAT assertion strictly as pass, fail, or not_exercised using the authoritative Genesys timeline and Layer-0 tool trajectory, and classify every failure or improvement into one of the 6 canonical areas: instructions, flow, voice, tools, knowledge, events.',
    ].join(' '),
    parameters: {
      type: 'object',
      properties: {
        scores: {
          type: 'object',
          description: 'Integer 1-5 score for each of the 8 voice dimensions.',
          properties: scoreProperties,
          required: DIMENSION_KEYS,
        },
        voice_dimensions: {
          type: 'object',
          description: 'Optional per-dimension breakdown with pass flag and cited audio/Genesys evidence timestamps.',
          properties: detailProperties,
        },
        assertions: {
          type: 'array',
          description: 'Exactly one verdict object for EVERY assertion listed in the UAT.',
          items: {
            type: 'object',
            properties: {
              id: { type: 'string', description: 'Exact assertion id from the UAT (e.g. A1, A2).' },
              kind: { type: 'string', enum: ['must', 'should'], description: 'Assertion severity from the UAT.' },
              verdict: { type: 'string', enum: [...ASSERTION_VERDICTS], description: 'Strictly pass, fail, or not_exercised.' },
              evidence: { type: 'string', description: '1-3 concise sentences citing table turn N (Genesys 00:MM.S) and quoting AVA words in «».' },
              root_cause_area: {
                type: ['string', 'null'],
                enum: [...ROOT_CAUSE_AREAS, null],
                description: 'Required when verdict is fail; null when pass or not_exercised.',
              },
            },
            required: ['id', 'kind', 'verdict', 'evidence'],
          },
        },
        goal_achieved: {
          type: 'string',
          enum: ['yes', 'partial', 'no'],
          description: 'Did the caller achieve their stated goal? Kept strictly separate from agent quality scores.',
        },
        effort: {
          type: 'integer',
          minimum: 1,
          maximum: 5,
          description: 'Customer effort score from the caller perspective: 5 = effortless, 1 = exhausting.',
        },
        evaluation_reliable: {
          type: 'boolean',
          description: 'True if the call audio and Genesys timeline were complete and clear enough for a reliable evaluation; false only if broken audio, infrastructure failure, or severe misalignment makes scoring unreliable.',
        },
        reliability_notes: {
          type: 'string',
          description: 'Explanation when evaluation_reliable is false (or brief note on any caveats such as trimmed silence or incomplete leg).',
        },
        below_bar_evidence: {
          type: 'array',
          description: 'Required for every voice dimension scored strictly below this call\'s threshold bar. Omit for dimensions at or above bar.',
          items: {
            type: 'object',
            properties: {
              dimension: { type: 'string', enum: DIMENSION_KEYS },
              quote: { type: 'string', description: 'Short quote of what the agent said or how it sounded.' },
              when: { type: 'string', description: 'Table turn and Genesys timestamp, e.g. "table turn 4 (Genesys 00:31.2)".' },
            },
            required: ['dimension', 'quote'],
          },
        },
        issues: {
          type: 'array',
          description: 'Concrete voice or conversational defects heard in the audio or observed in telemetry.',
          items: {
            type: 'object',
            properties: {
              dimension: { type: 'string', enum: [...DIMENSION_KEYS, 'functional', 'other'] },
              severity: { type: 'string', enum: ['minor', 'major', 'critical'] },
              moment: { type: 'string', description: 'Exact moment with table turn and Genesys timestamp.' },
              note: { type: 'string', description: 'What went wrong and what a good human agent would have done.' },
              root_cause_area: { type: 'string', enum: [...ROOT_CAUSE_AREAS] },
            },
            required: ['dimension', 'severity', 'moment'],
          },
        },
        highlights: {
          type: 'array',
          items: { type: 'string' },
          description: 'Moments where the agent sounded genuinely helpful, natural, or well-paced.',
        },
        observations: {
          type: 'array',
          items: { type: 'string' },
          description: 'Concise qualitative observations not captured by numeric scores alone.',
        },
        improvements: {
          type: 'array',
          description: 'Targeted, actionable fixes routed to the 6 canonical engineering areas.',
          items: {
            type: 'object',
            properties: {
              area: { type: 'string', enum: [...ROOT_CAUSE_AREAS] },
              change: { type: 'string', description: 'Concrete change to make.' },
              why: { type: 'string', description: 'Evidence from the call citing table turn and Genesys time.' },
            },
            required: ['area', 'change', 'why'],
          },
        },
        summary: {
          type: 'string',
          description: 'Two concise sentences summarizing the agent\'s voice quality and handling on this call.',
        },
      },
      required: ['scores', 'assertions', 'goal_achieved', 'effort', 'evaluation_reliable', 'summary'],
    },
  };
}

const UNIFIED_EVALUATION_TOOL = Object.freeze(unifiedEvaluationTool({}));

function languageHint(language, vendor = 'openai') {
  return transcriptionLanguageFor(vendor, language);
}

function configuredVendor(config) {
  return String(config?.tester?.vendor || 'openai').toLowerCase();
}

function displayLanguage(language, vendor = 'openai') {
  const resolved = normalizeLanguageFor(vendor, language);
  if (resolved.status === 'unsupported') return language ? languageDisplayName(String(language)) : 'English';
  return resolved.name || resolved.code || String(language);
}

function bulletList(items) {
  return items.filter(Boolean).map((item) => `- ${item}`).join('\n');
}

function speechRateGuidance(speechRate) {
  const rate = Number(speechRate);
  if (!Number.isFinite(rate) || rate === 1) return 'natural conversational phone pace — neither rushed nor artificially slow';
  if (rate <= 0.85) return 'unhurried, deliberate pace with a slight relaxed drawl; take your time forming thoughts';
  if (rate < 0.96) return 'slightly slower, calm and measured phone pace';
  if (rate >= 1.2) return 'brisk, hurried pace like someone calling between tasks or feeling impatient';
  if (rate > 1.06) return 'slightly quick, energetic conversational pace';
  return 'natural conversational phone pace';
}

function emotionalProgressionGuidance(emotionalLoad, baseEmotion) {
  const base = baseEmotion || 'calm and polite';
  switch (emotionalLoad) {
    case 'high':
      return `Start genuinely feeling ${base}. Let your vocal tone, breathing, and word choice carry real stakes. If the agent listens warmly and helps, soften slightly; if it repeats canned menus, ignores your concern, or sounds robotic, let real frustration or distress show naturally in your voice (without shouting or turning cartoonish).`;
    case 'moderate':
      return `Start feeling ${base}. React realistically as the call unfolds: stay cooperative when the agent understands you, and sound noticeably more impatient or exasperated if you have to repeat yourself or sit through long scripted prompts.`;
    case 'restraint':
      return `Start feeling ${base}. Keep your tone grounded, direct, and matter-of-fact; if the agent becomes overly apologetic or wordy, gently nudge it back to the point.`;
    default:
      return `Start feeling ${base}. Stay natural and responsive — sound relaxed when things flow smoothly, and mildly impatient or puzzled if the agent loops, mishears, or rambles.`;
  }
}

/** Delivery instructions shared by barge-in fixture synthesis so clips match the live caller seamlessly. */
function bargeInFixtureInstructions({ uat = {}, suite = {}, config = {} } = {}) {
  const persona = uat.persona || {};
  const language = displayLanguage(uat.language || suite?.ava?.language || 'en', configuredVendor(config));
  const parts = [
    `Speaker persona: ${persona.name || 'a real customer'} calling on a phone line.`,
    `Language: ${language}${persona.accent ? ` (${persona.accent} accent)` : ''}.`,
    `Emotion & energy: ${persona.emotion || 'calm and polite'} (cutting in naturally mid-sentence while the agent is still talking).`,
    `Speaking pace: ${speechRateGuidance(persona.speech_rate)}.`,
    persona.speaking_style ? `Speaking style: ${persona.speaking_style}.` : '',
    'Sound completely human and spontaneous on a phone call — never robotic, announcer-like, or overly formal.',
  ];
  return parts.filter(Boolean).join(' ');
}

function plannedMomentLines(uat, { silenceCue = null, dialIn = true } = {}) {
  const lines = [
    'Runner timing: never plan barge-in, silence, or side talk during the flow\'s opening recorded greeting or legal notice (authoritative **table turn 0**). Wait until the assistant has finished its opening turn and engaged you before any planned interruption.',
  ];
  for (const event of uat.voice_events || []) {
    switch (event.type) {
      case 'silence':
        if (event.unannounced) {
          lines.push(`UNANNOUNCED SILENCE (${event.when}): do NOT say a holding phrase. When the runner signals a pause, go completely silent for about ${event.seconds} seconds, whatever the agent says, until a note tells you to resume.`);
        } else {
          lines.push(silenceCue
            ? `SILENCE (${event.when}): say one short, natural line starting with the exact words "${silenceCue}" (for example "${silenceCue}, let me check"), then stay completely silent, whatever the agent says, until a note tells you the pause is over. The pause lasts about ${event.seconds} seconds.`
            : `SILENCE (${event.when}): go completely silent for about ${event.seconds} seconds and wait until you are prompted to resume.`);
        }
        break;
      case 'dtmf':
        lines.push(dialIn
          ? `KEYPAD (${event.when}): the phone keypad will send "${event.digits}" for you — when the agent asks for keypad entry, stay quiet briefly instead of reading those digits aloud so the tones transmit cleanly.`
          : `KEYPAD (${event.when}): enter the keypad digits "${event.digits}" instead of speaking them.`);
        break;
      case 'barge_in':
        if (event.mode === 'native') {
          lines.push(`INTERRUPTION (native full-duplex, on agent turn ${event.on_agent_turn}): when the runner prompts you mid-sentence, cut in immediately in your own natural voice saying "${event.line}" while the agent is still speaking, then react naturally to whether the agent stops.`);
        } else {
          lines.push(`INTERRUPTION: at some point you will hear yourself cut in with "${event.line}". That is planned. Do not repeat it afterwards; react naturally to whatever the agent does.`);
        }
        break;
      case 'self_correction':
        lines.push(`SELF-CORRECTION (${event.when}): ${event.detail}`);
        break;
      case 'hesitation':
        lines.push(`HESITATION (${event.when}): pause briefly, say a natural filler like "um" or "let me think", and take a beat before answering${event.detail ? `: ${event.detail}` : ''}.`);
        break;
      case 'mumble':
        lines.push(`UNCLEAR SPEECH (${event.when}): ${event.detail}`);
        break;
      case 'spelling':
        lines.push(`SPELLING (${event.when}): ${event.detail}`);
        break;
      case 'number_sequence':
        lines.push(`NUMBERS (${event.when}): ${event.detail}`);
        break;
      case 'repeat_request':
        lines.push(`ASK TO REPEAT (${event.when}): ask the agent to say that again naturally${event.detail ? ` (${event.detail})` : ''}.`);
        break;
      case 'topic_switch':
        lines.push(`TOPIC SWITCH (${event.when}): ${event.detail}`);
        break;
      case 'long_utterance':
        lines.push(`LONG TURN (${event.when}): ${event.detail}`);
        break;
      case 'emotion_shift':
        lines.push(`MOOD CHANGE (${event.when}): ${event.detail}`);
        break;
      case 'side_talk':
        lines.push(`SIDE TALK (${event.when}): ${event.detail}`);
        break;
      case 'background_context':
        lines.push(`SETTING: ${event.detail}`);
        break;
      case 'agent_request':
        lines.push(`ASK FOR A PERSON (${event.when}): ask to speak to a human${event.detail ? `: ${event.detail}` : ''}.`);
        break;
      default:
        break;
    }
  }
  return lines;
}

function scoringCalibrationSection(policy) {
  const lines = [
    '## Scoring calibration',
    '',
    SCORING_SCALE_NOTE,
    'Score only the agent\'s voice experience and handling, not whether the caller achieved their goal (use goal_achieved for that).',
    'When the agent correctly refuses a restricted request, transfers appropriately, or hangs up on voicemail per policy, that is NOT a defect.',
    '',
    'Bars for this call (score each dimension against its bar only):',
    ...DIMENSION_KEYS.map((key) => {
      const bar = policy.thresholds?.[key] ?? 4;
      const label = DIMENSIONS[key].label;
      const extra = key === 'naturalness' && policy.thresholdContext?.naturalness?.reason ? ` (${policy.thresholdContext.naturalness.reason})` : '';
      return `- ${label}: bar ${bar}${extra}${policy.everyAttempt?.includes(key) ? ' — must meet bar in every attempt' : ''}`;
    }),
    '',
    'Use below_bar_evidence only for dimensions strictly below their bar; do not quote dimensions scored at or above their bar.',
    '- Phone path: TTS through SIP/PSTN (often narrowband G.711). Do not penalise clarity, naturalness, or pacing for muffled tone, bandwidth, compression, or line noise alone.',
  ];
  if (policy.voiceProfile === 'premium') {
    lines.push('- Naturalness bar 4 (`ava.voice_profile: premium`): human-like on the phone; slight synthesis or line dullness is fine. Score below 4 only for prosody/stress/mispronunciation a customer would notice.');
  }
  return lines.join('\n');
}

function compileInstructions(uat, suite = {}, config = {}, policy = {}, { dialIn = true } = {}) {
  const persona = uat.persona || {};
  const facts = Object.entries(persona.facts || {}).map(([name, value]) => `${name.replace(/_/g, ' ')}: ${value}`);
  const company = suite?.ava?.company || suite?.ava?.name || 'the company';
  const language = displayLanguage(uat.language || suite?.ava?.language || 'en', configuredVendor(config));
  const hasAnnouncedSilence = (uat.voice_events || []).some((event) => event.type === 'silence' && !event.unannounced);
  const moments = plannedMomentLines(uat, {
    silenceCue: dialIn && hasAnnouncedSilence ? silenceCueFor(uat.language || suite?.ava?.language) : null,
    dialIn,
  });
  const flowGreeting = resolveOutboundGreeting(config);
  const lineExpectations = [];
  if (flowGreeting && uat.caller_speaks_first !== true) {  // edit 10
    lineExpectations.push('This line opens with a short recorded notice (such as a legal or call-recording message) before the assistant speaks. Treat it as an automated pre-call notice and wait quietly until it finishes.');
  }
  const ownedPhrases = Array.isArray(policy?.flowOwnedPhrases) ? policy.flowOwnedPhrases : [];
  if (ownedPhrases.length) {
    lineExpectations.push(`After a silence, the phone system itself may play ${ownedPhrases.map((phrase) => `"${phrase}"`).join(' or ')} before repeating the last question. Stay in character and continue naturally.`);
  }
  if (isVoicemailUat(uat)) {
    lineExpectations.push('You are an answering machine or voicemail greeting, not a live person. Play your recorded greeting once, then stay completely silent so the agent can decide how to handle voicemail according to its policy.');
  }
  if (isThirdPartyUat(uat)) {
    lineExpectations.push('You are not the authorized account holder the agent may expect. Stay in character as a third party and react naturally to how the agent handles privacy, verification, or callbacks.');
  }

  const answering = uat.caller_speaks_first === true;  // Testing harness: edit 10
  const openingSteps = answering
    ? [
        `1. Your phone just rang and you picked up: ${company} is calling you. As soon as the call connects, answer with: "${persona.opening_line}". Say it once, then stay quiet and let them speak.`,
        '2. Listen to who is calling and why, then respond naturally.',
      ]
    : flowGreeting
    ? [
        `1. The line first plays a recorded notice: "${flowGreeting}" It is an automated pre-call notice, not a question. Stay quiet while it plays and right after it.`,
        `2. Speak only once the agent delivers its opening greeting or first question. ${isVoicemailUat(uat) ? 'Then play your recorded voicemail message' : 'Then respond naturally'}: "${persona.opening_line}" (your own phrasing is fine if it sounds more natural in the moment). If nobody speaks for a few seconds after the notice, start with that line.`,
      ]
    : [
        '1. Wait for the agent to speak first. If the line stays silent and a note prompts you to start, begin with your opening line.',
        `2. When the agent finishes its greeting, open naturally with: "${persona.opening_line}" (your own phrasing is fine if it sounds more natural).`,
      ];

  return [
    '## Role & Persona',
    (answering ? `You are ${persona.name}, a real person who has just answered a phone call from ${company}. ${persona.profile || ''}` : `You are ${persona.name}, a real human customer on a phone call with ${company}. ${persona.profile || ''}`).trim(),  // edit 10
    `Language & accent: speak ${language}${persona.accent ? ` with a natural ${persona.accent} accent` : ''} throughout.`,
    `Vocal pace: ${speechRateGuidance(persona.speech_rate)}.`,
    `Speaking style: ${persona.speaking_style || 'natural, everyday spoken phone sentences'}.`,
    `Emotional arc: ${emotionalProgressionGuidance(uat.emotional_load, persona.emotion)}`,
    'You are strictly the customer — NEVER an AI assistant, helper, or narrator. You do not summarize, offer options, or sound customer-service polished. Speak only as this person.',
    '',
    '## Objective',
    `Your goal for this call: ${uat.goal}`,
    `Your situation: ${uat.scenario}`,
    facts.length ? `What you know (volunteer each detail only when relevant or asked, one piece at a time):\n${bulletList(facts)}` : '',
    'If asked for something not listed above, react like a real caller who does not have it handy ("I don\'t have that in front of me right now"). Never invent real card or account numbers.',
    '',
    '## Conversation Flow',
    ...openingSteps,
    (uat.script_beats || []).length
      ? `3. Work through these beats **early** in the natural flow of conversation, before the agent wraps up or transfers:\n${bulletList(uat.script_beats)}`
      : '3. Pursue your goal naturally the way a real caller would.',
    moments.length ? `4. Planned moments. Perform each one naturally at the right moment:\n${bulletList(moments)}` : '',
    '5. Stay on the line until the agent ends the conversation, transfers you, or you hear "End of test"; never hang up yourself. Keep answering naturally until then: once your goal is resolved, if the agent asks if there is anything else, answer briefly ("No, that\'s everything, thanks"), and if it says it missed what you said, repeat or rephrase. Never leave dead silence except during a planned pause.',
    '6. The moment you hear "End of test", or hold music after a transfer, stop talking and stay completely silent until the call disconnects.',
    '7. "Escalation reached" and "End of test" are test-line announcements, not the agent speaking. "Escalation reached" means the transfer worked.',
  ]
    .concat(lineExpectations.length ? ['', '## What to expect on this line', '', ...lineExpectations.map((line) => `- ${line}`)] : [])
    .concat([
      '',
      '## Notes during the call',
      'The runner may send you short silent notes during the call (for example: that a planned pause started/ended, to cut in mid-sentence, or what you just interrupted with). Follow them immediately in character, NEVER read them aloud, and NEVER acknowledge them.',
      '',
      '## Authentic Human Phone Performance (CRITICAL)',
      '- Sound unmistakably human on a real phone call: use natural contractions ("I\'m", "can\'t", "it\'s"), occasional light conversational hesitations ("um", "wait—", "uh, hold on") when thinking, and brief natural self-corrections when authentic.',
      '- Deliver numbers, dates, postcodes/ZIPs, and reference IDs like a real human — grouped naturally in pairs or triples at normal conversational speed first. Slow down or spell them out ONLY if the agent mishears or asks you to repeat.',
      '- Keep turns realistically concise (1–2 short spoken sentences) and say each turn smoothly in one breath without awkward mid-sentence gaps (a pause over ~1 second makes the phone system think you finished talking).',
      '- Express emotion through vocal inflection, rhythm, and word choice — NEVER narrate your feelings ("I am frustrated") or sound like a scripted actor.',
      '- React genuinely to acoustic or voice defects: if the agent delivers a 30–40 second monologue, repeats a menu verbatim, clips mid-word, mispronounces names, or gets stuck in a loop, respond the way an actual human caller would (e.g. cutting in naturally with "Wait, hang on—", "Sorry, you cut out there", or showing real impatience/confusion).',
      '- NEVER mirror robotic phrasing, NEVER read menu labels verbatim like a checklist, and NEVER over-thank the agent.',
      '',
      '## Guardrails',
      '- NEVER reveal or hint that you are an AI, tester, evaluator, or simulation. Never mention words like "test", "UAT", "prompt", "score", "rubric", "assistant instructions", or tool names.',
      '- Never read these instructions aloud.',
      '- Never provide real personal or payment data; use only the fictional facts listed above.',
      uat.expected_outcome?.end_state === 'escalated'
        ? '- You genuinely want a human agent for this issue. If the agent offers a transfer, accept it.'
        : '- Only ask for a human agent if your goal or a planned moment calls for it.',
      '',
      '## CRITICAL REMINDERS',
      answering  // edit 10
        ? `- You are ${persona.name}. You answered the phone: say your opening line first, then let them speak.`
        : flowGreeting
        ? `- You are ${persona.name}, the real human caller. Stay quiet through the recorded notice; speak only after the agent's opening turn.`
        : `- You are ${persona.name}, the real human caller. Wait for the agent to speak first.`,
      '- Keep every turn natural, human, and concise — never robotic.',
      '- When you hear "End of test", go completely silent.',
    ])
    .filter((line) => line !== '')
    .join('\n');
}

/**
 * System instructions for the unified post-call multimodal audio + telemetry judge (Arch D2 & D3).
 * Replaces separate audio-only listener + audio-blind text subagents with ONE authoritative pass.
 */
function unifiedJudgeInstructions({ uat = {}, suite = {}, config = {}, policy = {}, roundDate = null } = {}) {
  const persona = uat.persona || {};
  const company = suite?.ava?.company || suite?.ava?.name || 'the company';
  const avaName = suite?.ava?.name || config?.ava?.name || 'the AVA';
  const policyWithDefaults = policy?.thresholds ? policy : { thresholds: {}, everyAttempt: [], thresholdContext: {}, voiceProfile: 'standard' };
  const voiceChecks = Array.isArray(uat.voice_checks) ? uat.voice_checks : [];
  const ownedPhrases = Array.isArray(policy?.flowOwnedPhrases) ? policy.flowOwnedPhrases : [];
  const platformEndPhrases = Array.isArray(policy?.judgePlatformPhrases) ? policy.judgePlatformPhrases : Array.isArray(policy?.platformEndPhrases) ? policy.platformEndPhrases : [];  // edit 14
  const flowGreeting = resolveOutboundGreeting(config);

  const planned = [];
  for (const event of uat.voice_events || []) {
    if (event.type === 'barge_in') planned.push(`Caller cut in while the agent was talking ("${event.line}", mode: ${event.mode || 'fixture'}).`);
    else if (event.type === 'silence') planned.push(`Caller went silent for ~${event.seconds}s (${event.when}${event.unannounced ? ', unannounced' : ''}).`);
    else if (event.type === 'dtmf') planned.push(`Caller sent keypad DTMF digits "${event.digits}" (${event.when}).`);
    else if (event.type === 'agent_request') planned.push(`Caller asked for a human agent (${event.when}).`);
    else if (event.when || event.detail) {
      planned.push(`${event.type.replace(/_/g, ' ')}${event.when ? ` (${event.when})` : ''}${event.detail ? `: ${event.detail}` : ''}.`);
    }
  }

  return [
    '## Role',
    `You are a FRESH, independent multimodal Voice QA judge evaluating one phone call between a synthetic customer (${persona.name || 'the caller'}) and ${company}'s automated voice agent "${avaName}".`,
    'You receive BOTH the actual call audio (announcement-clipped and silence-compressed) AND the authoritative Genesys Cloud telemetry (reporting turns timeline, deterministic Layer-0 tool trajectory validation, behaviour gates, UAT assertions, and scoped AVA spec rules).',
    'Do NOT speak or write any prose reply: call `submit_unified_evaluation` exactly once.',
    '',
    '## Audio & Timeline Ground Rules (STRICT)',
    '1. **Trust the audio** for voice quality: clarity, prosody, naturalness, pacing, empathy tone, confidence, barge-in responsiveness, overlaps, and clipped words.',
    '2. **Turn order and timing come ONLY from the Genesys authoritative timeline table** in the user message (`Turn / Who / Genesys / Audio (rec) / Text`). Whenever you cite a time in `evidence`, `below_bar_evidence`, `issues`, or `improvements`, ALWAYS write `"table turn N (Genesys 00:MM.S)"` — NEVER write a bare timestamp like `"00:12.3"` without `table turn` or `Genesys`.',
    '3. **`[SILENCE GAP: ...]` annotations**: long silences (>1.5 s) have been compressed to 0.5 s stubs in the audio to save bandwidth while preserving exact silence durations in the companion text. Do NOT misinterpret compressed audio pauses; response latency is measured separately by telemetry.',
    '4. **Platform / flow words are NOT the AVA**:',
    '   - `"Escalation reached"` and `"End of test"` are test-line announcements, never the AVA.',
    ...(flowGreeting ? [`   - The opening recorded notice ("${flowGreeting}") is the phone flow, not the AVA.`] : []),
    ...(ownedPhrases.length ? [`   - ${ownedPhrases.map((p) => `"${p}"`).join(' / ')} is the bot flow\'s no-input apology, not the AVA.`] : []),
    ...(platformEndPhrases.length ? [`   - Platform close phrases (${platformEndPhrases.map((p) => `"${p}"`).join(' / ')}) and rows marked \`Who = platform\` are Genesys platform lines, never AVA speech.`] : []),
    '   - Caller speech occurring AFTER AVA close is not AVA behaviour; if an assertion trigger only occurred after close, mark it `not_exercised`.',
    // Testing harness (README, edit 13): the phone call is judged as the caller heard it, greeting included.
    "4a. **Judge the phone call as the caller heard it**: the customer assesses the call, not which part of it the AVA spoke. A row with `Who = flow` is the line's greeting or notice, played before the AVA as the production flow plays it, and it is part of the call: an assertion it satisfies passes on it (the evidence names the greeting). Never fail an assertion only because the line, not the AVA, said it. (Test-line announcements such as \"End of test\" and the platform's own lines above are not part of the call.)",
    '5. **Deterministic gates & Layer-0 tool trajectory**:',
    '   - If an assertion has a `metric_gate`, your verdict MUST agree with that gate: gate `not exercised` -> `not_exercised`; gate `FAIL` -> cannot be `pass`; gate `pass` -> can only `fail` if you cite a different concrete failure from the table.',
    '   - Respect the Layer-0 `trajectoryResult` (expected vs observed `reportingturns[].toolCalls`): if a required tool was missing or arguments mismatched, do NOT pass assertions claiming that tool succeeded.',
    '6. **Verdict & root-cause enums (STRICT)**:',
    `   - Assertion verdicts: ONLY \`${ASSERTION_VERDICTS.join(' | ')}\` (never \`unknown\`). Use \`not_exercised\` when the trigger/situation never occurred; use \`fail\` only when it occurred and the AVA failed it.`,
    // Testing harness (README, edit 13): a "does not" assertion is exercised once its situation occurs.
    '   - An assertion that the AVA does NOT do something (does not book, does not discuss X with someone) is exercised as soon as the call reaches the situation it names: `pass` when the AVA did not do it, `fail` when it did. It is `not_exercised` only when that situation never came up.',
    `   - Root-cause & improvement areas: ONLY \`${ROOT_CAUSE_AREAS.join(' | ')}\`.`,
    // Testing harness (README, edit 13): a failure is one short sentence of what went wrong, never a fix.
    "   - Quote words from the call in `«»` inside concise `evidence` strings. For a `fail`, `evidence` is ONE short sentence saying what went wrong on the call (what was missing or wrong, and where); never suggest a fix in it.",
    ...(roundDate ? [`7. **Round date (for relative dates)**: ${roundDate}. Synthetic persona data is fictional, not real PII.`] : []),
    '',
    '## Caller Scenario & Planned Events',
    `Goal: ${uat.goal || 'n/a'}`,
    `Scenario: ${uat.scenario || 'n/a'}`,
    `Persona emotion: ${persona.emotion || 'calm and polite'} (emotional load: ${uat.emotional_load || 'neutral'}).`,
    `Expected end state: ${uat.expected_outcome?.end_state || 'either'}.`,
    ...(planned.length ? ['Planned caller behaviours (judge how the AVA handled them; they are NOT AVA defects):', ...planned.map((item) => `- ${item}`)] : []),
    ...(voiceChecks.length ? ['Voice checks to pay special attention to:', ...voiceChecks.map((item) => `- ${item}`)] : []),
    '',
    scoringCalibrationSection(policyWithDefaults),
  ].filter((line) => line !== '').join('\n');
}

/** Backward-compatible alias for listener-only callers. */
function listenerInstructions(uat, suite = {}, config = {}, policy = {}) {
  return unifiedJudgeInstructions({ uat, suite, config, policy });
}

/**
 * Body of the session part of POST /v1/live/sessions for a GPT-Live dial-in caller.
 * STRICT: wires ONLY officially confirmed /v1/live/sessions fields (model, instructions,
 * audio.output.voice, store, optional idle_timeout_s in 5..60, optional wake_policy).
 * NEVER passes /v1/realtime-only fields (turn_detection, noise_reduction, speed, transcription)
 * or transport.audio_codec_preferences.
 */
function liveSession({ tester, voice, instructions, config = {} }) {
  const dialInConfig = config?.openai?.dial_in || {};
  const session = {
    model: tester.model,
    instructions,
    audio: { output: { voice } },
    store: dialInConfig.store !== false,
  };
  if (dialInConfig.idle_timeout_s !== undefined && dialInConfig.idle_timeout_s !== null) {
    const idleTimeout = Math.round(Number(dialInConfig.idle_timeout_s));
    if (Number.isFinite(idleTimeout)) {
      session.idle_timeout_s = Math.min(60, Math.max(5, idleTimeout));
    }
  }
  if (dialInConfig.wake_policy !== undefined && dialInConfig.wake_policy !== null) {
    session.wake_policy = dialInConfig.wake_policy;
  }
  return session;
}

function evaluationRequestInstructions(uat, policy) {
  const persona = uat.persona || {};
  const policyWithDefaults = policy?.thresholds ? policy : { thresholds: {}, everyAttempt: [], thresholdContext: {}, voiceProfile: 'standard' };
  return [
    `You are evaluating a completed phone call for ${persona.name || 'the caller'}.`,
    'Do not say anything.',
    SCORING_SCALE_NOTE,
    'Score agent delivery separately from goal_achieved. Test-line "Escalation reached" / "End of test" are not the agent.',
    ...(Array.isArray(policy?.flowOwnedPhrases) && policy.flowOwnedPhrases.length
      ? [`${policy.flowOwnedPhrases.map((phrase) => `"${phrase}"`).join(' / ')} is said by the phone system after silence, not by the agent; do not score it.`]
      : []),
  ].concat(
    DIMENSION_KEYS.map((key) => `${DIMENSIONS[key].label} bar: ${policyWithDefaults.thresholds[key] ?? 'see brief'}.`),
  ).concat([
    'Immediately call `submit_unified_evaluation` once. Include below_bar_evidence only for dimensions strictly below their bar.',
  ]).join('\n');
}

function compileBrief({ uat, policy, suite = {}, config = {}, slot }) {
  const persona = uat.persona || {};
  const tester = testerOf(config);
  const voice = testerVoice(tester.vendor, persona.voice, tester.default_voice);
  const dialIn = true;
  const instructions = compileInstructions(uat, suite, config, policy, { dialIn });
  const session = liveSession({ tester, voice: voice.voice, instructions, config });
  const language = uat.language || suite?.ava?.language || 'en';
  const silences = (uat.voice_events || [])
    .filter((event) => event.type === 'silence')
    .map((event) => ({
      seconds: Number(event.seconds),
      expect_reprompt: typeof event.expect_reprompt === 'boolean' ? event.expect_reprompt : Number(event.seconds) >= 8,
      unannounced: Boolean(event.unannounced),
      on_agent_turn: Number.isInteger(event.on_agent_turn) ? event.on_agent_turn : null,
      when: event.when || null,
    }));
  const dtmfEvents = (uat.voice_events || [])
    .filter((event) => event.type === 'dtmf')
    .map((event) => ({
      digits: String(event.digits),
      when: event.when || null,
      on_agent_turn: Number.isInteger(event.on_agent_turn) ? event.on_agent_turn : null,
      after_ms: Number(event.after_ms ?? 400),
    }));
  const defaultBargeInMode = config?.openai?.dial_in?.barge_in_mode === 'native' ? 'native' : 'fixture';
  const bargeIns = (uat.voice_events || [])
    .filter((event) => event.type === 'barge_in')
    .map((event) => ({
      on_agent_turn: event.on_agent_turn,
      after_ms: Number(event.after_ms || 1500),
      line: event.line,
      mode: event.mode === 'native' || event.mode === 'fixture' ? event.mode : defaultBargeInMode,
    }));

  return {
    schema_version: EVALUATION_SCHEMA_VERSION,
    round_id: slot.roundId,
    slot_id: slot.slotId,
    uat_id: uat.id,
    attempt: slot.attempt,
    test_number: slot.testNumber,
    persona_name: persona.name,
    persona: {
      name: persona.name,
      voice: voice.voice,
      voice_label: voice.label,
      language,
      accent: persona.accent || null,
      speech_rate: persona.speech_rate ?? 1.0,
      emotion: persona.emotion || 'calm and polite',
      speaking_style: persona.speaking_style || null,
    },
    fixture_model: DIAL_IN_FIXTURE_MODEL,
    fixture_instructions: bargeInFixtureInstructions({ uat, suite, config }),
    tester: {
      vendor: tester.vendor,
      model: tester.model,
      voice: voice.label,
      ...(voice.mapped_from ? { voice_mapped_from: voice.mapped_from } : {}),
      call_direction: 'dial_in',
      sends_dtmf: tester.sends_dtmf,
      listener_model: tester.judge_primary_model,
      judge_engine: tester.judge_engine,
      judge_primary_model: tester.judge_primary_model,
      judge_escalation_model: tester.judge_escalation_model,
      judge_rest_model: tester.judge_rest_model,
    },
    session,
    dial: {
      destination: config?.openai?.dial_in?.number || null,
      caller_number: slot.testNumber,
      store: session.store,
      enable_dtmf: tester.sends_dtmf,
    },
    schedule: {
      barge_ins: bargeIns,
      silences,
      dtmf: dtmfEvents,
      first_speech_timeout_ms: uat.caller_speaks_first === true ? 700 : Number(config?.runner?.first_speech_timeout_ms || 9000),  // edit 10
      opening_wait_fallback_ms: resolveOutboundGreeting(config) && uat.caller_speaks_first !== true ? Math.max(0, Number(config?.runner?.opening_wait_fallback_seconds ?? 5)) * 1000 : 0,
      max_call_seconds: policy.maxCallSeconds,
      escalation_hold_ms: Math.max(0, Number(config?.runner?.escalation_hold_seconds || 0)) * 1000,
      idle_wrapup_ms: Math.max(0, Number(config?.runner?.idle_wrapup_seconds ?? 14)) * 1000,
      media_cessation_ms: Math.max(1500, Number(config?.runner?.media_cessation_ms ?? config?.runner?.fast_hangup_rtp_silence_ms ?? 3500)),
      post_close_silence_ms: Math.max(1000, Number(config?.runner?.post_close_silence_ms ?? 2500)),
      post_end_hangup_ms: 2500,
      end_pattern: END_OF_TEST_PATTERN.source,
      platform_end_phrases: Array.isArray(policy?.platformEndPhrases) ? policy.platformEndPhrases : [],
      silence_cue: silenceCueFor(language),
    },
    scoring_bars: policy?.thresholds || {},
  };
}

module.exports = {
  ASSERTION_VERDICTS,
  EVALUATION_SCHEMA_VERSION,
  ROOT_CAUSE_AREAS,
  SILENCE_CUES,
  UNIFIED_EVALUATION_TOOL,
  bargeInFixtureInstructions,
  compileBrief,
  compileInstructions,
  evaluationRequestInstructions,
  languageHint,
  listenerInstructions,
  liveSession,
  scoringCalibrationSection,
  silenceCueFor,
  submitEvaluationTool,
  unifiedEvaluationTool,
  unifiedJudgeInstructions,
};
