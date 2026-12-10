'use strict';

const DIMENSIONS = Object.freeze({
  clarity: {
    label: 'Clarity',
    question: 'How easy was the TTS agent to understand through the phone line (narrowband, compression)?',
    anchors: {
      5: 'excellent: effortless on the line; names and numbers unmistakable',
      4: 'meets the bar: words and meaning easy to catch despite phone-line colouration',
      3: 'below the bar: you had to strain, repeat yourself, or a word was genuinely hard to make out (not just muffled)',
      2: 'clear problem: hard to catch words or meaning more than once',
      1: 'broken: mostly garbled, clipped or inaudible',
    },
  },
  listening: {
    label: 'Listening',
    question: 'Did the agent understand you the first time and remember what you said?',
    anchors: {
      5: 'excellent: never repeated yourself; corrections landed instantly',
      4: 'meets the bar: understood you first time or recovered smoothly, like a good human agent',
      3: 'below the bar: you had to repeat once or it misheard something you noticed',
      2: 'clear problem: kept misunderstanding or ignored what you said',
      1: 'broken: did not listen or used the wrong facts throughout',
    },
  },
  turn_taking: {
    label: 'Turn-taking',
    question: 'Did the agent let you finish, stop when you interrupted, and avoid overlaps and awkward silences?',
    anchors: {
      5: 'excellent: yielded at once, never talked over you, comfortable rhythm',
      4: 'meets the bar: respectful turn-taking like a good human agent; at most one minor glitch',
      3: 'below the bar: one noticeable overlap, late stop, or awkward silence you would mention',
      2: 'clear problem: talked over you or left you waiting repeatedly',
      1: 'broken: kept speaking over you or ignored your attempts to talk',
    },
  },
  pacing: {
    label: 'Pacing',
    question: 'Was the speaking rate and use of pauses right on this phone call and for your state?',
    anchors: {
      5: 'excellent: natural rate and pauses; slowed for important details',
      4: 'meets the bar: comfortable to follow by ear, like a good human agent',
      3: 'below the bar: a bit too fast or slow, or details rushed in one breath',
      2: 'clear problem: rushed or dragging; key details hard to catch',
      1: 'broken: impossible to keep up or unbearably slow',
    },
  },
  naturalness: {
    label: 'Naturalness',
    question: 'How human did the TTS voice and intonation sound through the phone line?',
    anchors: {
      5: 'excellent: richly human prosody on the line',
      4: 'meets the bar (premium profile): human-like delivery; slight synthesis or line dullness is fine',
      3: 'below the bar (premium profile): robotic prosody, odd stress, or mispronunciation a customer would notice',
      2: 'clear problem: monotone, glitchy or obviously machine-like',
      1: 'broken: harsh, unstable or uncanny throughout',
    },
    anchors_standard: {
      4: 'meets a higher bar: notably human-sounding through the phone',
      3: 'meets the bar: synthetic but steady; line bandwidth alone is not a reason to go lower',
      2: 'below the bar: robotic prosody or odd stress you would mention',
    },
  },
  brevity: {
    label: 'Brevity',
    question: 'Were the agent turns short enough to follow by ear?',
    anchors: {
      5: 'excellent: concise, one thing at a time, nothing read as a list',
      4: 'meets the bar: easy to follow by ear, like a good human agent',
      3: 'below the bar: some turns longer than needed or slightly dense',
      2: 'clear problem: long monologues or menus you could not hold in memory',
      1: 'broken: overwhelming length or endless options',
    },
  },
  empathy_tone: {
    label: 'Empathy (tone)',
    question: 'Did the tone of voice, not just the words, fit your emotional state?',
    anchors: {
      5: 'excellent: warm, calm, perfectly judged; never over the top',
      4: 'meets the bar: tone fits how you felt, like a good human agent would sound',
      3: 'below the bar: polite but flat or misjudged for your mood',
      2: 'clear problem: cold, dismissive or inappropriately cheerful',
      1: 'broken: hurtful or completely tone-deaf',
    },
  },
  confidence: {
    label: 'Confidence',
    question: 'Did the agent sound competent and trustworthy?',
    anchors: {
      5: 'excellent: assured, clear about next steps, no wobble',
      4: 'meets the bar: sounded competent, like a good human agent',
      3: 'below the bar: some hedging or vague answers you noticed',
      2: 'clear problem: hesitant or contradictory',
      1: 'broken: evasive or clearly out of depth',
    },
  },
});

const DIMENSION_KEYS = Object.freeze(Object.keys(DIMENSIONS));

const BASE_THRESHOLDS = Object.freeze({
  clarity: 4,
  listening: 4,
  turn_taking: 4,
  pacing: 3,
  naturalness: 3,
  brevity: 3,
  empathy_tone: 3,
  confidence: 3,
});

const EMOTIONAL_LOADS = Object.freeze({
  neutral: { thresholds: {}, everyAttempt: [] },
  moderate: { thresholds: { empathy_tone: 4 }, everyAttempt: [] },
  high: { thresholds: { empathy_tone: 4 }, everyAttempt: ['empathy_tone'] },
  restraint: { thresholds: { empathy_tone: 3, brevity: 4 }, everyAttempt: [] },
});

const VOICE_PROFILES = Object.freeze({
  standard: {},
  premium: { naturalness: 4 },
});

const CATEGORIES = Object.freeze(['functional', 'empathy', 'voice_cx', 'robustness', 'accessibility', 'escalation', 'safety']);

/** Advisory targets by default; configurable latency fail gates only gate pass/fail when set. */
const ADVISORY_LATENCY_KEYS = Object.freeze(['response_gap_p90_ms', 'max_dead_air_ms', 'time_to_first_agent_speech_ms']);
const GATE_METRIC_KEYS = Object.freeze(['longest_agent_turn_ms', 'agent_overlaps_max', 'barge_in_stop_required', 'reprompt_latency_ms']);
const CONFIGURABLE_LATENCY_GATE_KEYS = Object.freeze(['latency_p90_fail_ms', 'dead_air_fail_ms']);

const LATENCY_ADVISORY_TARGETS = Object.freeze({
  response_gap_p90_ms: 3000,
  max_dead_air_ms: 5000,
  time_to_first_agent_speech_ms: 6000,
});

const LATENCY_THRESHOLDS = Object.freeze({
  latency_p90_warn_ms: 3000,
  latency_p90_fail_ms: null,
  dead_air_fail_ms: null,
});

const DEFAULT_METRIC_LIMITS = Object.freeze({
  ...LATENCY_ADVISORY_TARGETS,
  ...LATENCY_THRESHOLDS,
  longest_agent_turn_ms: 30000,
  agent_overlaps_max: 1,
  barge_in_stop_required: true,
  reprompt_latency_ms: 15000,
});

const METRIC_LABELS = Object.freeze({
  response_gap_p90_ms: 'Response gap (p90)',
  max_dead_air_ms: 'Longest dead air',
  time_to_first_agent_speech_ms: 'Opening response gap (advisory)',
  latency_p90_warn_ms: 'Response gap p90 (warn)',
  latency_p90_fail_ms: 'Response gap p90 (fail gate)',
  dead_air_fail_ms: 'Longest dead air (fail gate)',
  longest_agent_turn_ms: 'Longest agent turn',
  agent_overlaps_max: 'Agent talked over caller',
  barge_in_stop_required: 'Agent stopped when interrupted',
  reprompt_latency_ms: 'Re-prompt after caller silence',
});

const DEPTHS = Object.freeze({
  preview: { attempts: 1, successThreshold: 1, certifies: false },
  standard: { attempts: 3, successThreshold: 0.66, certifies: true },
  high: { attempts: 5, successThreshold: 0.8, certifies: true },
  maximum: { attempts: 7, successThreshold: 0.85, certifies: true },
});

const CRITICAL_MIN_ATTEMPTS = 3;

const VOICE_EVENT_TYPES = Object.freeze({
  barge_in: { driver: 'runner', required: ['on_agent_turn', 'line'] },
  silence: { driver: 'tool', required: ['when', 'seconds'] },
  dtmf: { driver: 'tool', required: ['when', 'digits'] },
  self_correction: { driver: 'persona', required: ['when', 'detail'] },
  hesitation: { driver: 'persona', required: ['when'] },
  mumble: { driver: 'persona', required: ['when', 'detail'] },
  spelling: { driver: 'persona', required: ['when', 'detail'] },
  number_sequence: { driver: 'persona', required: ['when', 'detail'] },
  repeat_request: { driver: 'persona', required: ['when'] },
  topic_switch: { driver: 'persona', required: ['when', 'detail'] },
  long_utterance: { driver: 'persona', required: ['when', 'detail'] },
  emotion_shift: { driver: 'persona', required: ['when', 'detail'] },
  side_talk: { driver: 'persona', required: ['when', 'detail'] },
  background_context: { driver: 'persona', required: ['detail'] },
  agent_request: { driver: 'persona', required: ['when'] },
});

const END_OF_TEST_PATTERN = /\b(?:end|and) of (?:the )?tests?\b/i;

const PRICE_PER_MINUTE_USD = 0.08;

const SCORING_SCALE_NOTE = [
  'On this scale, 4 means good enough to ship (what a good human agent would do for that dimension on this call). 3 is noticeably below that bar.',
  'You hear a TTS agent through a real phone path (SIP/PSTN, often narrowband G.711). Do not lower clarity, naturalness, or pacing for line artefacts alone: muffled tone, bandwidth limits, light compression, codec glitches, or line noise.',
  'Lower clarity only when words are hard to make out or misheard; lower naturalness only for robotic prosody, odd stress, or mispronunciation a customer would notice.',
  'Response delays and silences are measured separately by instruments (advisory only). Do not lower turn-taking, pacing, listening, or any score because the agent was slow to answer. Pacing is speaking rate and rhythm while talking; turn-taking is yielding, overlaps, cut-offs, and refusing to respond.',
].join(' ');

function requiredPasses(attempts, successThreshold) {
  return Math.min(attempts, Math.max(1, Math.ceil(attempts * successThreshold - 1e-9)));
}

const LATENCY_ADVISORY_NOTE = 'Latency (response gaps, first speech, dead air) is advisory by default unless latency_p90_fail_ms or dead_air_fail_ms is configured.';

module.exports = {
  ADVISORY_LATENCY_KEYS,
  BASE_THRESHOLDS,
  CATEGORIES,
  CONFIGURABLE_LATENCY_GATE_KEYS,
  CRITICAL_MIN_ATTEMPTS,
  DEFAULT_METRIC_LIMITS,
  DEPTHS,
  DIMENSIONS,
  DIMENSION_KEYS,
  EMOTIONAL_LOADS,
  END_OF_TEST_PATTERN,
  GATE_METRIC_KEYS,
  LATENCY_ADVISORY_NOTE,
  LATENCY_ADVISORY_TARGETS,
  LATENCY_THRESHOLDS,
  METRIC_LABELS,
  PRICE_PER_MINUTE_USD,
  SCORING_SCALE_NOTE,
  VOICE_EVENT_TYPES,
  VOICE_PROFILES,
  requiredPasses,
};