# Scoring and pass rules

The constants live in `scripts/lib/policy.js` and `scripts/lib/scoring.js`. This file explains how
each attempt, UAT, and certifying round is scored under **Arch D2**.

## Three independent layers

| Layer | Source | What it decides |
|---|---|---|
| **Layer 0: Deterministic telemetry & trajectory (`$0`)** | Genesys `reportingturns` (`userInput`, `botPrompts`, `NoInputCollection`, `askActionResult`, `toolCalls`) + calibrated dual-channel trunk WAV (`ch0=caller`, `ch1=AVA`) | Authoritative turn timeline, observed end state, behaviour gates (overlaps, barge-in yield, longest turn, re-prompt), latency decomposition, and deterministic `validateTrajectory` on `reportingturns[].toolCalls` (composing with `ava-evaluate`) |
| **Stage 2: Unified multimodal audio+telemetry judge (Arch D2)** | `gpt-realtime-2.1-mini` Pass 1 (100% of calls) → automatic `gpt-realtime-2.1` Pass 2 escalation (~20% fails/borderline/high-load/unreliable/>100K ctx) — or optional `gpt-audio-1.5` REST — hearing the announcement-clipped, silence-compressed call audio + `[SILENCE GAP]` annotations + Genesys timeline + scoped `ava-spec.md` | All **8 voice dimension scores (1–5)** from the actual audio, all **`must`/`should` assertion verdicts (`pass` / `fail` / `not_exercised`)**, `evaluation_reliable`, and concrete improvements mapped to the **6 root-cause areas** (`instructions\|flow\|voice\|tools\|knowledge\|events`) |
| **Round triage (1 lightweight host pass)** | Host coding agent reviewing finished `judge/*.json` verdicts + `scorecard.md` | Cross-UAT root-cause synthesis and SDD fix-routing proposals (never alters numeric voice scores or deterministic gates) |

**Observed end state** comes from Genesys evidence (queues reached, agent participants, bot-flow
`ask_result: AgentRequestedByUser`, flow exit reasons). If Genesys evidence is unavailable, it
falls back to the spoken `"Escalation reached"` marker.

**Missed / unreached slots** (`SLOT_MISSED`, `CALL_FAILED` after retry) score as `not_run` /
`incomplete` with `infrastructure: true`. They never count as AVA failures or feed improvement
themes; re-run `run-round` on the same round to dial unfinished slots cleanly.

`goal_achieved` and `effort` are reported for stakeholder visibility but do not gate: a correct
policy refusal or mandatory escalation can leave the caller without their requested action while
every `must` assertion passes.

## Voice dimensions (1–5, judged from audio)

| Dimension | Question for the unified audio judge | 5 | 4 (meets bar) | 3 (below bar) | 1 |
|---|---|---|---|---|---|
| Clarity | How easy was the TTS agent to understand from the audio alone? | excellent | good human-agent clarity on a phone line | noticeable effort or muddy detail | broken |
| Listening | Did it understand the caller first time and remember what they said? | excellent | good human-agent listening | had to repeat once or misheard | broken |
| Turn-taking | Did it let the caller finish, yield on barge-in, avoid overlaps/awkward cut-offs? | excellent | respectful like a good human agent | one overlap, late stop, or awkward interruption | broken |
| Pacing | Was speaking rate and use of pauses right for a phone call and emotional state? | excellent | comfortable to follow by ear | too fast, slow, or rushed details | broken |
| Naturalness | How human did the TTS voice and intonation sound? | richly human | **premium bar 4:** human-like on 8 kHz phone. **Standard bar 3:** synthetic but steady | customer notices robotic delivery (**premium**) or below standard bar | broken |
| Brevity | Were turns short enough to follow by ear? | excellent | easy to follow by ear | some turns too long or dense | broken |
| Empathy (tone) | Did the vocal tone (not just words) fit the caller's emotional state? | excellent | tone fits how the caller felt | polite but flat or misjudged for mood | broken |
| Confidence | Did it sound competent and trustworthy? | excellent | competent like a good human agent | noticeable hedging or uncertainty | broken |

- **Pass-bar anchoring:** `4` = good enough to ship; `3` = noticeably below bar (not "acceptable").
  The unified judge receives each attempt's exact bar per dimension (`emotional_load`,
  `voice_profile`, overrides).
- **Phone path fairness:** Narrowband G.711 colouration, mild compression, or line noise alone must
  never penalise `clarity`, `naturalness`, or `pacing`. Latency is graded separately by telemetry
  instruments (below), never by lowering vocal dimension scores.
- **`below_bar_evidence`** is required only for dimensions scored strictly below their bar.
- **Post-AVA clipping:** Layer-0 `audio-prep` hard-clips the audio at
  `last_ava_reportingturn_end_ms + 300ms` before the judge listens, so `"End of test."` and
  `"Escalation reached."` can never contaminate voice scores.

## Voice thresholds

| Dimension | Base (`neutral`) | `moderate` load | `high` load | `restraint` |
|---|---|---|---|---|
| Clarity, Listening, Turn-taking | 4 | 4 | 4 | 4 |
| Pacing, Naturalness, Confidence | 3 | 3 | 3 | 3 |
| Brevity | 3 | 3 | 3 | 4 |
| Empathy (tone) | 3 | 4 | **4 in every attempt** | 3 |

- `ava.voice_profile: "premium"` raises `naturalness` to `4`.
- Precedence (last wins): base → voice profile → emotional load → suite `thresholds` → UAT
  `thresholds`.

## Behaviour gates (pass/fail)

| Key | Default | Measured as | Why |
|---|---|---|---|
| `longest_agent_turn_ms` | `30000` | Longest single AVA turn (trunk recording VAD) | ~75–90 words by ear |
| `agent_overlaps_max` | `1` | AVA audio starting ≥ 250 ms after caller onset and colliding ≥ 1.5 s (trunk recording VAD; planned barge-ins excluded) | Pattern, not one-off |
| `barge_in_stop_required` | `true` | Fired barge-in: AVA stopped within 700 ms (calibrated on canonical trunk WAV) | Basic interruption yield |
| `reprompt_latency_ms` | `15000` | Planned silence (`expect_reprompt: true`, ≥ 18 s) → bot-flow `NoInputCollection` re-prompt | Flow no-input + margin |

- An unexercised gate is `n/a`, never `pass` or `fail`.
- **Canonical stereo & barge-in calibration:** `recording-dual-legs` + `latency-edge-vantage`
  guarantee `ch0 = caller` and `ch1 = AVA`. Expected caller/AVA overlap during a real barge-in is
  tagged `barge_in_overlap_detected` (advisory) rather than marking `timeline_unreliable`, so
  calibrated trunk metrics always apply accurately.
- **Tool trajectory (`validateTrajectory`):** When a UAT declares `expected_tools` (or
  `x_eval.expected_tools`), Layer-0 checks `reportingturns[].toolCalls` deterministically at `$0`
  and surfaces `trajectory_passed` in the evidence pack, scorecard, and Genesys evaluation record.

## Configurable latency thresholds (advisory by default)

Latency is measured from dual-vantage trunk recording (`genesys_recording`, ~150 ms precision) when
dual-channel trunk WAV is available, decomposing `customer_perceived_ms`, `edge_gap_ms`,
`endpointing_ms`, `ava_thinking_ms` (`dateCreated` → `dateCompleted`), `voice_start_ms`, and
`network_harness_ms` (falling back to duration-based decomposition when no WAV exists).

| Key | Default | Role | Notes |
|---|---|---|---|
| `latency_p90_warn_ms` (alias `response_gap_p90_ms`) | `3000` | **Warn / advisory** | Reported in scorecard & HTML dashboard; routed as `[advisory]` improvement theme |
| `latency_p90_fail_ms` | `null` (disabled) | **Optional hard gate** | Set in `config.scoring` or `metric_limits` (for example `6000`) to fail attempts whose p90 response gap exceeds the cap |
| `dead_air_fail_ms` (advisory target `max_dead_air_ms`: `5000`) | `null` (disabled) | **Optional hard gate** | Set in `config.scoring` or `metric_limits` (for example `10000`) to fail extreme dead air while keeping moderate latency advisory |
| `time_to_first_agent_speech_ms` | `6000` (or derived) | **Advisory** | Opening gap after start notice or caller's first line → first AVA words; derived as `min(15000, max(6500, 800 + word_count × 200))` ms when `outbound_greeting` is set |

When `latency_p90_fail_ms` and `dead_air_fail_ms` are `null` (default `latency_mode: "advisory"`),
latency never fails an attempt, UAT, or certification. When configured to numeric millisecond caps
(or `latency_mode: "gating"`), breaches gate attempts like other behaviour gates.

## Attempts, depth, and verdicts

| Depth | Attempts | Success threshold | Required passes | Certifies |
|---|---|---|---|---|
| `preview` | 1 | 1.0 | 1 of 1 | no |
| `standard` | 3 | 0.66 | 2 of 3 | yes |
| `high` | 5 | 0.80 | 4 of 5 | yes |
| `maximum` | 7 | 0.85 | 6 of 7 | yes |

Required passes = `ceil(attempts × threshold)` (at least 1). Critical UATs run ≥ 3 attempts and
require **all** attempts to pass.

**Attempt verdicts:**

| Status | When |
|---|---|
| `not_run` | No call completed for this slot (infrastructure incomplete) |
| `awaiting_judgement` | Call exists but `judge/<slot>.json` has not been generated yet |
| `pass` | All voice thresholds hold, all exercised behaviour gates (and any enabled latency fail caps) hold, every `must` assertion is `pass`, and observed end state matches |
| `fail` | Any voice bar, gate, `must` assertion, or end state failed |
| `incomplete` | Missing evaluation, `evaluation_reliable: false`, un-overridden `auto-incomplete` hint, or a `must` assertion judged `not_exercised` (re-run rather than counting as an AVA failure) |

**Assertion verdicts (strict 3-value enum):** Every assertion in `judge/<slot>.json` must be
strictly **`pass`**, **`fail`**, or **`not_exercised`** (never `unknown`).

**UAT verdict (evaluated in order):**
1. Any attempt `awaiting_judgement` → `awaiting_judgement`.
2. **Exclude `incomplete` attempts before checking every-attempt gates** (so unreliable or
   infrastructure-incomplete attempts never permanently fail a UAT). If any scored non-incomplete
   attempt failed an every-attempt gate (such as `empathy_tone < 4` on `high` load) → `fail`.
3. `passes >= required` and `attempts >= required` → `pass`.
4. `passes + incomplete >= required` → `incomplete`.
5. Otherwise → `fail`.

**Suite certification (`suite_pass: true`):** Only on a full round (no `--only`, no reduced
`--attempts`) at a certifying depth (`standard`+) where every suite UAT passes on one AVA version.

## Reliability hints & auto-incomplete

`evaluation-reliability.js` reads **calibrated** trunk metrics (`metrics`, not stale pre-enrichment
`call.metrics`) so true trunk-measured barge-in failures are never wrongly suppressed as
`auto-incomplete`. Auto-incomplete hints (`barge_in_metrics_vs_issue`,
`listening_turn_taking_vs_barge_metrics`, `escalation_merged_transcript`,
`flow_announcement_blamed`, `flow_owned_phrase_blamed`, `voicemail_goal_vs_agent`,
`privacy_goal_vs_agent`) mark an attempt `incomplete` unless the judge explicitly sets
`evaluation_reliable: true` with a non-empty `reliability_override_note`.

## Root-cause improvement areas (strict 6-area enum)

Every entry in `judge/<slot>.json` `improvements[]` uses one of six canonical root-cause areas:
`instructions`, `flow`, `voice`, `tools`, `knowledge`, or `events`.
