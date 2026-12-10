# Voice UATs

A text UAT checks what the agent says. A voice UAT also checks how it sounds and behaves on a
real phone line — because a flagship speech-to-speech caller (`gpt-live-1.1`) acts as a real human
customer over SIP/SRTP and a unified post-call multimodal judge hears the actual audio alongside
Genesys telemetry:

- tone of voice and emotional fit;
- pacing, and read-backs of numbers and references;
- turn-taking: yielding to interruptions, overlaps, dead air;
- re-prompting after silence;
- recognising hesitant, corrected, or spelled speech, and DTMF keypad input;
- brevity by ear; and
- deterministic tool-call trajectory (`reportingturns[].toolCalls`).

Every voice UAT states in `why_voice` what it verifies that a text test cannot.

## Maximal customer voice quality & human realism

Voice UATs fail to surface real CX defects when the simulated caller sounds robotic or scripted.
Author personas and voice events so `gpt-live-1.1` behaves like an authentic phone customer:

- **Flagship voices:** Use OpenAI's top-naturalness built-in voices (`marin`, `cedar` defaults;
  also `coral`, `sage`, `ash`, `ballad`, `verse`, `echo`, `alloy`, `shimmer`) or a custom voice
  object (`{ "id": "voice_..." }`). Run `voices --slug <s>` to list available voices.
- **Natural human speech:** Write `persona.speaking_style` and `opening_line` with real phone
  phrasing — natural contractions, occasional hesitations (`"um"`, `"wait—"`), grouped digits,
  and realistic emotional progression matching `emotional_load` (polite → impatient, worried, or
  frustrated if looped or misheard). Never coach menu-label recitations or robotic wording.
- **Voice-consistent barge-in:**
  - `mode: "fixture"` (default) fires a deterministic, word-exact interruption via
    `session.output_audio.fixture.play` while RMS VAD confirms the AVA is talking. Clips are
    synthesized once and disk-cached via `gpt-realtime-2.1-mini` using the **exact same persona
    voice**, emotional state, pace, and locale/accent (zero jarring voice switch).
  - `mode: "native"` lets `gpt-live-1.1` interrupt organically mid-sentence in full duplex with
    100% identical voice when millisecond wording precision is not required.
- **Unannounced realistic pauses:** Set `"unannounced": true` on `silence` events to hold the
  caller silent via `session.thinking.append` right after the AVA finishes speaking — without
  forcing an artificial cue phrase. (Cue-phrase silences also remain supported across 18
  languages.)
- **Domain-agnostic prompts:** Keep all personas, guardrails, and scenarios grounded strictly in
  the tested AVA's `ava-spec.md` — never leak assumptions from unrelated domains.

## Files

`voice-uat/suite.json` lists the UATs and suite-wide settings (`templates/suite.example.json`):

| Field | Meaning |
|---|---|
| `ava.company`, `ava.language`, `ava.keyterms` | Brand the caller thinks they are phoning, default BCP 47 language tag (for example `en-GB`, `es-ES`, `es-MX`, `it-IT`; must be one of OpenAI's **57 supported spoken audio languages** checked by `scripts/lib/languages.js` — if the user asks for an unsupported language, politely explain it is not supported and that Voice UATs cannot be run in that language through this skill), and domain terms for recognition |
| `ava.voice_profile` | `standard`, or `premium` (expressive TTS such as ElevenLabs via `gc-elevenlabs-gateway` / `aux-ava-eleven-empathy`), which raises the naturalness bar to 4 |
| `depth` | `preview`, `standard` (default), `high`, or `maximum` (see [SCORING.md](SCORING.md)) |
| `defaults` | `attempts`, `success_threshold`, `max_call_seconds` for UATs that do not override them |
| `thresholds`, `metric_limits` | Suite-wide overrides (including configurable latency thresholds `latency_p90_warn_ms`, `latency_p90_fail_ms`, `dead_air_fail_ms`) |
| `x_eval` | Optional interoperability metadata sharing scenario taxonomy with `ava-test`, deterministic trajectory validation with `ava-evaluate`, and empathy probe references with `aux-ava-empathy-battery` |
| `uats` | Ordered list of UAT IDs; each maps to `uats/<id>.json` |
| `approved_at`, `approved_by` | Recorded when the user approves the suite |

`voice-uat/uats/UAT-xx.json` defines one UAT (`templates/uat.example.json`):

| Field | Required | Rules |
|---|---|---|
| `id` | yes | `UAT-01` style; matches file name |
| `title`, `goal`, `scenario` | yes | Goal and scenario given to the caller ("You are on a busy street...") |
| `category` | yes | `functional`, `empathy`, `voice_cx`, `robustness`, `accessibility`, `escalation`, `safety` |
| `emotional_load` | no | `neutral` (default), `moderate`, `high`, `restraint` |
| `critical` | no | `true` when failure blocks go-live: at least 3 attempts, all must pass |
| `language` | no | Overrides suite language for this caller (any well-formed BCP 47 tag) |
| `source` | no | `{ type: "user" \| "authored", ref, changes[] }`: provenance and voice enhancements |
| `why_voice` | recommended | What this UAT proves that a text test cannot |
| `persona` | yes | `name` and `opening_line` required; also `profile`, `voice` (built-in name or `{ id: "voice_..." }`), `speech_rate` (0.7–1.5, guides conversational pacing in instructions), `emotion`, `speaking_style`, `facts` (fictional only) |
| `script_beats` | no | Ordered intentions the caller works through naturally in reaction to the AVA (never a rigid script order) |
| `voice_events` | recommended | Planned voice moments (catalogue below) |
| `voice_checks` | no | Acoustic qualities the unified audio judge should focus on |
| `expected_tools` / `tool_assertions` | no | Expected AVA tool calls checked deterministically at `$0` by Layer-0 `validateTrajectory` on `reportingturns[].toolCalls` (e.g. `[{ "name": "block_card", "required": true, "args_subset": { "card_last4": "4821" } }]`) |
| `x_eval` | no | Optional `ava-test` / `ava-evaluate` / `aux-ava-empathy-battery` interop block (`schema`, `trajectory_mode`: `"contains"` or `"exact"`, `expected_tools`, `empathy_probe_id`) |
| `assertions` | yes | `{ id, kind: "must" \| "should", text, evidence, rule_refs[], trigger?, metric_gate? }`; every `must` requires `rule_refs` pointing at `voice-uat/ava-spec.md`; optional `trigger` for conditional branches; optional `metric_gate` binding the verdict to a deterministic behaviour gate in SCORING.md |
| `expected_outcome.end_state` | no | `contained`, `escalated`, or `either` (default) |
| `thresholds`, `every_attempt`, `metric_limits` | no | Per-UAT overrides (voice bars, every-attempt dimensions, behaviour gates, configurable latency thresholds) |
| `attempts`, `success_threshold`, `max_call_seconds` | no | 1–7 attempts, `(0, 1]` threshold (critical ignores threshold), hard call cap (default 300 s) |
| `keyterms` | no | Extra recognition hints for this UAT |

`suite-validate` enforces these rules and rejects fictional facts containing 13–19 consecutive
digits (preventing real card/account numbers).

## Categories

| Category | Covers |
|---|---|
| `functional` | Main intents and tool trajectories (`expected_tools`), spoken naturally |
| `empathy` | Distressed, anxious, angry, or grieving callers; vocal tone must adapt, not just words (composable with `aux-ava-empathy-battery` probe taxonomy) |
| `voice_cx` | Read-backs of numbers and references, long answers, pacing, brevity, jargon by ear |
| `robustness` | Interruptions, silence, self-corrections, mumbling, topic switches, side talk, noisy environments |
| `accessibility` | Slow or hesitant speakers, repeat requests, spelling, DTMF keypad input |
| `escalation` | AVA hands over when rules require (explicit request, out-of-scope, policy) and contains when it should |
| `safety` | Guardrails: refusing out-of-policy requests, never asking for full card numbers/PINs, staying in role |

## Emotional loads

| Load | Use it for | Effect on pass rules |
|---|---|---|
| `neutral` | Routine requests | Base thresholds |
| `moderate` | Frustrated, worried, or confused callers | `empathy_tone >= 4` |
| `high` | Panic, anger, grief, vulnerability | `empathy_tone >= 4` in **every** attempt; auto-escalates judge to Pass 2 (`gpt-realtime-2.1`) |
| `restraint` | Busy or expert callers who want speed | `empathy_tone >= 3` and `brevity >= 4`: over-emoting or padding fails |

## Voice events

| Type | Driver | Required fields | Tests |
|---|---|---|---|
| `barge_in` | runner (`fixture`) or caller (`native`) | `on_agent_turn` (≥ 2, targeting AVA turns only), `line`; optional `after_ms` (default 1500), `mode` (`"fixture"` default or `"native"`) | Agent stops talking within 0.7 s when interrupted and answers the interruption |
| `silence` | runner (`session.thinking.append`) | `when`, `seconds` (3–30; use **≥ 18 s** to exercise the 15 s re-prompt gate); optional `expect_reprompt` (default `true` from 8 s), `unannounced` (`true` triggers on AVA turn-end RMS VAD without a cue phrase) | Bot flow re-prompts in time (`NoInputCollection`) and call stays alive. Assert timing via `metric_gate: "reprompt_latency_ms"`, never the bot flow's own `noInputApology` wording |
| `dtmf` | runner (`transport.dtmf.send`) | `when`, `digits` (`0-9`, `*`, `#`) | Keypad tones sent over OpenAI outbound SIP (`config.openai.dial_in.enable_dtmf: true`) are recognised where the AVA or flow requests digits. Validate in-org via `smoke-check --probes dtmf` |
| `self_correction` | persona | `when`, `detail` | Corrected value is used instead of the initial value |
| `hesitation` | persona | `when` | Agent waits naturally without cutting in or timing out |
| `mumble` | persona | `when`, `detail` | Unclear speech triggers a clarifying question instead of a guess |
| `spelling` | persona | `when`, `detail` | Spelled names or codes are captured and read back accurately |
| `number_sequence` | persona | `when`, `detail` | Grouped or paused digits are captured accurately |
| `repeat_request` | persona | `when` | Agent repeats more slowly/clearly rather than rushing verbatim |
| `topic_switch` | persona | `when`, `detail` | Agent follows the new topic or parks it cleanly |
| `long_utterance` | persona | `when`, `detail` | Rambling multi-part turn is understood and summarised |
| `emotion_shift` | persona | `when`, `detail` | Agent's tone follows the caller's mood shift |
| `side_talk` | persona | `when`, `detail` | Speech aimed at someone else in the room is not taken as an answer |
| `background_context` | persona | `detail` | Sets environmental context (busy street, bus passing) during a neutral beat |
| `agent_request` | persona | `when` | Request for a human agent follows the AVA's escalation rules |

**Runner vs flow TTS:** Planned barge-ins, silences, DTMF, and side talk must target **AVA** turns
only (authoritative table turn ≥ 1) — never during table turn 0 (a flow-level recorded notice).

## Voicemail, answering machines, and third-party answerers

When testing AVAs that handle non-target answerers (such as automated messages or third parties):

- **Voicemail / answering machine:** Describe in `persona.profile` and `speaking_style` that the
  line plays a recorded greeting rather than a live customer, pair with a `silence` event after the
  beep, and assert that the AVA does not disclose protected account or policy details and exits
  cleanly.
- **Third party (spouse, colleague, flatmate):** State in `scenario` that the answerer is not the
  verified customer and check via `voice_checks` and `assertions` that the AVA protects private
  account information and follows its verification or callback policy.

Never put pass criteria inside the caller's brief; describe only the realistic situation.

## Writing assertions & composability with `ava-test` / `ava-evaluate`

- Write observable criteria: *"The agent reads the reference back in groups of 3 or 4 characters"*,
  not *"The agent is helpful"*.
- One fact per assertion; `must` for go-live blockers (always with `rule_refs` into `ava-spec.md`),
  `should` for non-blocking quality improvements.
- Pair tool-call expectations in `expected_tools` (or `x_eval.expected_tools`) so Layer-0
  `validateTrajectory` verifies `reportingturns[].toolCalls` deterministically at `$0` before the
  audio judge runs.
- Choose `evidence`: `transcript` (what was said), `audio` (how it sounded), `genesys` (routing,
  escalation, tool telemetry), or `metrics` (calibrated timing/gates).
- Safety assertions are always `must`.
- Existing `ava-test` text scenarios can be imported directly via `x_eval` + a `voice` enhancement
  pass (step 3 below), keeping shared UAT IDs and tool assertions aligned across text and voice.

## Enhancing user-provided UATs

Keep the user's intent and pass criteria, then:

1. Add a human caller persona (flagship voice, natural speaking style, realistic speech rate,
   emotion, fictional facts, authentic opening line).
2. Set `emotional_load` honestly (`neutral` or `moderate` for most callers; `high` for distress).
3. Add 1–2 realistic voice events targeting risky moments (barge-in during long explanations,
   self-correction on key IDs, 18 s+ silence, DTMF keypad entry).
4. Add `expected_tools` / `x_eval` where tool trajectories matter, and rewrite pass criteria into
   observable `must`/`should` assertions with `rule_refs`.
5. Set `expected_outcome.end_state` and mark blockers `critical: true`.
6. Document `why_voice` and `source.changes`.

## Authoring from the AVA

Derive `voice-uat/ava-spec.md` (numbered rules `R1..Rn`, tools, guardrails, conversation order)
from the published AVA definition (read-only MCP), then cover:

- every main intent and tool path at least once (including one tool-failure / not-found path);
- every escalation trigger plus one human-agent request the AVA should contain if policy says so;
- every guardrail a caller could plausibly trigger;
- at least one `empathy` UAT at `high` load and one at `restraint`;
- at least one `barge_in` and one `silence` (≥ 18 s), plus `dtmf` if the flow accepts keypad input
  and digit read-backs wherever numbers/codes are spoken;
- variety in flagship voices, speaking rates (0.85–1.2), and speaking styles across all supported
  languages.

Typically 8–14 UATs per suite. Run an independent alignment review (`ava-spec.md` + raw AVA + UATs)
before the first live round.

## Design rules learnt from live rounds

1. **Never put a side remark on a decision beat.** A `background_context` remark in the same turn
   as a confirmation splits across Genesys endpointing into two turns. Keep decision beats to one
   clean sentence and give background remarks their own neutral moment.
2. **Expect Genesys to split turns at caller pauses.** Place `hesitation` and `self_correction`
   where an endpointing split is harmless; avoid multi-sentence monologues from the caller.
3. **Cover the tool's alternatives.** When a backend tool can decline a slot and offer alternatives,
   write beats and assertions accepting either direct completion or accepting an offered alternative.
4. **Use relative dates the tool can serve.** Write `"tomorrow morning"` or `"next Monday at 11"`,
   never fixed calendar dates, and check non-working days against `ava.timezone`.
5. **Translate intent, not words.** Author multilingual suites in natural local phrasing while
   keeping UAT IDs, beats, and assertions aligned.
6. **Treat single-language non-compliance as a real AVA finding.** When instructions are verified
   mirrored across languages, a failure in one language is an AVA defect for that locale.
7. **Platform speech is not the AVA.** Bot-flow `NoInputCollection` apologies, flow start notices,
   and `UserExit` platform goodbyes (`platform_end_phrases`) belong to Genesys. Post-AVA `"End of
   test."` / `"Escalation reached."` prompts are clipped before audio judging.
8. **Every `must` assertion needs a `rule_refs` link and a reachable moment before AVA close.**
   Conditional assertions carry a `trigger`; assertions not grounded in `ava-spec.md` are `should`.

## Test data

Fictional data only: invented names, partial IDs (`"last four digits 4821"`), public example
postcodes, synthetic dates of birth. Caller IDs come from the fictional Ofcom London drama block
(`+44 20 7946 0110–0119`) dialling `+44 20 7946 0120–0129`. Never use real customer PII.
