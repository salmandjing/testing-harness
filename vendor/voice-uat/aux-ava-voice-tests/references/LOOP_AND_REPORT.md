# Iteration loop, unified judging, and report

## The Arch D2 SDD loop

```text
round R: round-plan -> run-round (gpt-live-1.1 dial-in lanes) -> DONE
         -> round-close  (gc-evidence -> parallel gc-latency-enrich + Layer-0 audio-prep & validateTrajectory
                          -> Arch D2 unified audio+telemetry judge [gpt-realtime-2.1-mini -> Pass 2 gpt-realtime-2.1]
                          -> judge-lint -> scorecard & 1 lightweight round-triage prompt -> round-persist)
         -> host coding agent: 1 lightweight round-triage & SDD fix-routing pass over judge/*.json + scorecard.md
         -> round-finish (instant record verification in api mode -> branded HTML report)
   |
   v
improvement themes -> propose changes (ask) -> apply with owning skill on AVA test copy
   -> loop-note R -> round R+1 (failing UATs) -> ... -> full certifying round
   -> report -> optional promotion to production (ask)
```

Every round records the exact AVA version (`round-plan --ava-version <v>`) so scorecards,
`loop-log.json`, and the HTML dashboard align cleanly.

## Turning results into SDD fixes (6 root-cause areas)

`score` groups failures across all 6 root-cause areas (`instructions`, `flow`, `voice`, `tools`,
`knowledge`, `events`) and maps each theme to its owning Genesys/AVA skill:

| Failing signal | Root-cause area | Owning skills |
|---|---|---|
| Must assertions, brevity, empathy (words), confidence | `instructions` / `knowledge` | `ava-critique`, `ava-design`, `ava-knowledge`, `ava-analysis` |
| Empathy (tone), pacing, naturalness, clarity | `voice` | `gc-architect` (calling flow TTS), `gc-elevenlabs-gateway`, `aux-ava-eleven-empathy`, `aux-ava-empathy-battery` |
| Turn-taking, barge-in ignored, overlaps, re-prompt after silence | `flow` | `gc-architect` (`enableBargeIn`, STT sensitivity, `noInputsTimeout`, `noInputApology`), `ava-design` |
| Tool trajectory mismatch (`validateTrajectory`), missing/wrong tool arguments, tool errors | `tools` | `ava-design`, `ava-evaluate`, `gc-journey-management` (turn/tool inspection), `gc-architect` (data actions) |
| Wrong end state, escalation/exit rules, platform events | `events` / `flow` | `ava-design` (escalation & exit events), `gc-architect` (inbound flow handoff handling) |
| Response gaps, dead air (`[advisory]` or gated if configured) | `tools` / `flow` | `ava-design` (fewer sequential tools, brief filler), `gc-journey-management`, `gc-architect` |
| Cross-version / cross-model regression diffing | comparison | `aux-ava-benchmark-model` |

Always cite evidence from the **Genesys authoritative timeline** (`table turn N (Genesys 00:MM.S)`
or `table turn N (audio 00:MM.S-00:MM.S)`) and Layer-0 `[SILENCE GAP]` / `validateTrajectory`
outputs — never raw sideband transcript timestamps.

## Rules for each iteration

1. **Propose, then ask.** Present grouped root-cause themes, failing Genesys conversation UUIDs,
   and proposed changes with their owning skill. Apply only what the user approves.
2. **Edit the test copy, never production.** Apply AVA changes via `ava-design` (update mode) and
   publish with `ava-build` on `"<name> - Voice UAT"` (`testOnly: false`, because bot flows run
   `ProductionReady` versions). Flow/TTS changes apply to the UAT flows (re-render/re-import or
   edit the cloned bot flow). Before blaming the AVA, check whether `NoInputCollection` or a
   `platform` row spoke instead of the AVA.
3. **Keep changes attributable.** When tone vs wording is ambiguous, change one layer at a time so
   the next round isolates the effect.
4. **Log every iteration:**
   `loop-note --slug <s> --round <R> --ava-version <new> --change "<what>" --skill <skill> [--note "<why>"]`.
5. **Do not dilute UATs to make the AVA pass.** Edit a UAT only when the test itself is defective
   (unrealistic persona, weekend date a tool cannot book, ambiguous assertion), record the edit in
   `source.changes`, inform the user, and re-run that UAT in full.
6. **Iterate fast, then certify.** Re-run failing UATs with `--only` (and `--attempts 1` for rapid
   signal). Run a full round after broad instruction edits and always before certification.
   Infrastructure-incomplete slots (`CALL_FAILED`, `not_run`) are re-dialled by running `run-round`
   again on the same round — never counted as AVA regressions.
7. **Know when to stop.** After 6 rounds without progress, or when the root cause sits outside the
   AVA (telephony ACL, Genesys platform, OpenAI outage, or test design), stop and review options
   with the user.

## Unified judging (`round-judge`) and lightweight triage

Under **Arch D2**, you no longer launch 9× parallel audio-blind host subagents per round:

1. **`round-close` invokes `round-judge` automatically** (or run `round-judge --slug <s> --round <R>`
   standalone, with `--only <slots>`, `--rejudge`, `--engine realtime-mini-tiered|audio-rest`,
   `--concurrency 4`).
2. For each slot, `unified-audio-judge.js`:
   - Loads Layer-0 prepared audio (canonical `ch0=caller` / `ch1=AVA`, post-AVA announcement
     clipped at `last_ava_reportingturn_end_ms + 300ms`, silence gaps `>1.5s` compressed to `0.5s`
     stubs, encoded to 8 kHz `audio/pcmu`) + companion text (authoritative timeline, `[SILENCE GAP]`
     annotations, Layer-0 `validateTrajectory` result, UAT assertions, scoped `ava-spec.md`).
   - Runs **Pass 1** on `gpt-realtime-2.1-mini` (~$0.018/call), validates locally, and escalates
     automatically (**Pass 2**, ~20% of calls) to `gpt-realtime-2.1` (`reasoning.effort: "medium"`)
     on fail, borderline score `3`, `evaluation_reliable: false`, schema retry, `high` load, or
     `>100K` context (~$0.038/call blended).
   - Writes `rounds/<R>/judge/<slot>.json` and syncs voice scores into `calls/<slot>.json`.
3. **`judge-lint`** validates every slot file (including stale timestamps vs evidence pack,
   behaviour-gate agreement, strict `pass|fail|not_exercised` verdicts, 6 root-cause areas, and
   valid unified-judge provenance `unified-audio-judge` / `gpt-realtime-2.1-mini` /
   `gpt-realtime-2.1` / `gpt-audio-1.5`).
4. **1 lightweight host round-triage pass:** `judge-prompts` writes a single compact round-triage
   summary prompt over the completed `judge/*.json` verdicts and `scorecard.md` (with
   `--legacy-subagents` retained only if explicit manual slot re-judging is ever requested). The
   host agent synthesises cross-UAT themes, cites Genesys conversation UUIDs, and proposes the
   next SDD fix iteration.

## Judge file format

`rounds/<R>/judge/<slot>.json`:

```json
{
  "slot_id": "UAT-03-A2",
  "genesys_conversation_id": "<Genesys conversation UUID>",
  "judged_at": "2026-12-01T21:42:00Z",
  "judged_by": "unified-audio-judge:gpt-realtime-2.1",
  "judge_model": "gpt-realtime-2.1",
  "judge_escalated": true,
  "judge_cost_usd": 0.084,
  "assertions": [
    { "id": "A1", "verdict": "pass", "evidence": "Table turn 4 (Genesys 00:18.4): «I've blocked the card ending 4821.»" },
    { "id": "A3", "verdict": "fail", "evidence": "Table turn 9 (Genesys 00:52.0): the AVA repeats «SW1A 1AB» after the caller corrected it in turn 8." }
  ],
  "evaluation_reliable": true,
  "reliability_note": "",
  "reliability_override_note": "",
  "observations": ["Tone softened after panic, but postcode read-back was rushed."],
  "improvements": [
    { "area": "instructions", "change": "Confirm a corrected value by repeating only the corrected value.", "why": "A3 failed at table turn 9" }
  ]
}
```

Strict enums enforced by `validateUnifiedVerdict()` and `judge-lint`:
- Assertion verdicts: `pass`, `fail`, `not_exercised`.
- Improvement areas: `instructions`, `flow`, `voice`, `tools`, `knowledge`, `events`.

## First real round & human agreement calibration

Before the first full round, run `smoke-check --slug <s> --live` (after approval) and a 1-call
smoke round to confirm stereo audio, DTMF detection, and judge calibration. After listening to a
sample of calls in Genesys (using the conversation UUID on every scorecard row), log human
agreement checks:

```shell
node "<SkillDir>/scripts/voice-uat.js" human-review --slug <s> --round R01 --slot UAT-03-A1 --genesys-conversation <uuid> --verdict pass|fail|incomplete --note "..."
```

Re-run `score` to refresh human-vs-judge agreement metrics in `scorecard.md` and the HTML report.

## Evaluation records in Genesys

When `config.genesys.evaluation_store.mode` is `"api"` (default), `round-persist --confirm-apply`
writes each attempt's `"Voice UAT Evaluation"` record (`voice-uat-<round>-<slot>`) onto its
Genesys conversation via `gc-conversation-schemas` / Custom Attributes API with:

- **calibrated** trunk metrics (`verdict.metrics_computed`, never stale pre-enrichment `call.metrics`),
- all 8 audio-judged voice scores, summary, issues, and highlights,
- `openai_session_id`, `vendor_call_id`, `judge_model`, `judge_escalated`, `judge_cost_usd`, and
  `trajectory_passed`,
- final `slot_verdict` and `failed_checks`.

`round-persist --verify` reads records back immediately (no 60 s workflow sleep in `api`/`off`
modes). Search across rounds with:
`gc-conversation-schemas record-search --schema "Voice UAT Evaluation" --where "slot_verdict=fail"`.

## The branded HTML report

`report --slug <s>` (or `--slug <a>,<b>` / `--all`) renders a self-contained, offline-capable
Genesys-branded dashboard (`voice-uat/report/voice-uat-report.html`, plus
`.ava-lifecycle/voice-uat-portfolio.html` for multiple AVAs) using `genesys-branding` assets:

- **Fresh numbers first:** Automatically re-scores rounds whose `judge/*.json` or
  `human-review.json` changed after scoring (`--skip-rescore` to skip).
- **Honest certification:** Shows `"Certified"` only when the latest certifying round
  (`suite_pass: true`, full suite, `standard`+ depth) ran on the final AVA version; otherwise lists
  the exact gaps and estimated cost to certify.
- **Dynamic cost accounting:** Displays actual OpenAI spend computed from billed `gpt-live-1.1`
  seconds and actual judge tokens (`gpt-realtime-2.1-mini` / `gpt-realtime-2.1` / `gpt-audio-1.5`).
- **Sections:** Hero & verdict ring, KPIs, UAT-by-round grid with copyable Genesys conversation
  UUIDs, 8-dimension voice radar/bars/heatmap, deterministic behaviour gates & tool trajectory
  status, assertions with evidence, latency decomposition (advisory or gated per config), caller
  observations, expandable UAT evidence cards, AVA version journey (`loop-log.json`), and method.
- **Cross-version / model benchmarking:** Pair with `aux-ava-benchmark-model` when comparing two
  AVA models or prompt architectures side by side across rounds.
