---
name: aux-ava-voice-tests
compatibility: macOS, Linux, or Windows; Node.js 22+ (built-in fetch and WebSocket); an OpenAI API project with GPT-Live SIP and Realtime access; a Genesys Cloud org with BYOC Cloud; an AVA harness entry in MCP; and the gc-*, ava-*, aux-ava-*, and genesys-branding skills declared in dependencies.json, installed next to this skill (checked by deps; the skill stops while a required one is missing). Zero external binaries, tunnels, or self-hosted SBCs; the laptop only makes outbound HTTPS and WSS connections.
description: Tests a Genesys Cloud voice Agentic Virtual Agent (AVA) over real TLS+SRTP phone calls using OpenAI GPT-Live (gpt-live-1.1) as a native full-duplex speech-to-speech human customer caller, then evaluates every call in round-close via Layer-0 deterministic telemetry/tool-trajectory checks and an Arch D2 unified multimodal audio+telemetry judge (gpt-realtime-2.1-mini Pass 1 with automatic gpt-realtime-2.1 Pass 2 escalation, or optional gpt-audio-1.5 REST). Designs or enhances voice UATs (composable with ava-test, ava-evaluate, aux-ava-empathy-battery, and aux-ava-benchmark-model), provisions Genesys Cloud through org-pinned gc-* skills (dialin-setup), persists calibrated evaluations on Genesys conversations, drives the SDD improvement loop with ava-* skills across 6 root-cause areas until one AVA version certifies, and renders a Genesys-branded HTML report. Use when the user asks for voice UATs, OpenAI GPT-Live callers, speech-to-speech voice CX or empathy testing over the phone, or end-to-end call testing of an AVA.
---

# Voice UATs for Genesys AVAs (OpenAI GPT-Live + Arch D2 Unified Audio Judge)

A flagship native speech-to-speech model (**OpenAI `gpt-live-1.1`**) phones your Genesys Cloud
AVA over real SIP/TLS + SRTP like a human customer — using natural contractions, hesitations,
self-corrections, realistic emotional arcs, mid-sentence barge-ins, unannounced or cue-phrase
silences, and DTMF keypad tones. After each round completes, **`round-close`** runs **$0 Layer-0
deterministic enrichment** (parallel dual-channel trunk recording download, canonical
`ch0=caller` / `ch1=AVA` stereo ordering, post-AVA announcement clipping, silence compression with
`[SILENCE GAP]` annotations, and deterministic `validateTrajectory` on `reportingturns[].toolCalls`)
followed by the **Arch D2 unified post-call multimodal audio+telemetry judge**
(`gpt-realtime-2.1-mini` Pass 1 → automatic `gpt-realtime-2.1` Pass 2 escalation on fails,
borderline scores, high emotional load, or >100K context; optional `gpt-audio-1.5` REST fallback).
The host coding agent then performs **one lightweight round-triage & SDD fix-routing pass** over
the finished `judge/*.json` verdicts and `scorecard.md`.

Resolve `<SkillDir>` as this skill's directory. All CLI commands print JSON:

```bash
node "<SkillDir>/scripts/voice-uat.js" <command> [options]
```

## At a glance

The agent automates provisioning, calling, enrichment, judging, scoring, persistence, and
reporting; the user approves only key decisions (typically five questions from start to first full
round):

| Phase | What the agent runs | What the user is asked |
|---|---|---|
| [0. Model & judge](#0-confirm-caller-and-judge-configuration) | `vendors` | confirm OpenAI `gpt-live-1.1` caller and Arch D2 judge (`realtime-mini-tiered` default or `audio-rest`) |
| [1. Check & credentials](#1-prerequisites-and-openai-setup) | `deps`, `doctor`, `node scripts/credentials-setup.js` when key missing/refused, `whoami` | install any missing required skill; first time only, store OpenAI key via cross-platform helper; confirm Genesys org |
| [2-3. Design](#3-voice-uats) | `ava-spec.md` from published AVA, voice UATs (or `ava-test` `x_eval` enhancement), alignment review, `suite-validate` | approve the UAT table and test copy vs direct mode |
| [4. Provision](#4-genesys-provisioning-dialin-setup) | `dialin-setup` (plans, dry-runs, applies via org-pinned `gc-*` skills, ends with `gc-check`) | one approval for the whole dial-in provisioning plan |
| [5. Pre-flight & smoke](#5-smoke-check-and-smoke-round) | `smoke-check --dry-run` → `--live` (optional probes), `round-plan --purpose smoke` + `--estimate-only` | one approval covering smoke + full round if smoke is clean |
| [6. Each round](#6-round-procedure-every-round) | `round-plan`, `run-round` (4 parallel lanes), `round-close` (Layer-0 + Arch D2 judge + lint + scorecard + persist), 1 lightweight host triage pass, `round-finish` | approve round calls/cost; review grouped themes |
| [7. Improve (SDD loop)](#7-improve-and-iterate-sdd-loop) | root-cause themes across 6 areas, `ava-*` / `gc-*` fixes on test copy, `loop-note` | approve each change |
| [8-9. Report & cleanup](#8-certification-and-report) | `report --all`, optional `teardown` | keep assets for regression or remove them |

## How a call and round flow (Arch D2)

```text
STAGE 1 — LIVE CALL (run-round, 4 parallel lanes, outbound HTTPS/WSS only)
  run-round ──POST /v1/live/sessions──► gpt-live-1.1 ──SIP/TLS + SRTP──► BYOC Cloud inbound trunk (IP ACL)
     │       (store: true, idle_timeout_s)                                       │ DID +44 20 7946 0120
     │◄══ sideband WS /attach: RMS VAD, barge-in fixtures / native,              ▼
     │    unannounced/cue silences, transport.dtmf.send ═══════════════► call route ─► uat-inbound.yaml
     │                                                                                    └─► uat-bot.yaml
     └── fast RTP-cessation hangup (+ "End of test." failsafe) ─► POST .../hangup            └─► AVA (test copy)

LAYER 0 ($0, inside round-close)
  gc-evidence (DNIS + ANI, deduped UUIDs) ─► parallel gc-latency-enrich (pool=6, canonical ch0=caller / ch1=AVA)
     ├─► audio-prep: clip post-AVA announcements (last_ava_turn_end + 300ms), compress silence >1.5s -> 0.5s
     │               with verbatim [SILENCE GAP] timeline markers, encode 8 kHz audio/pcmu
     └─► validateTrajectory: deterministic check of reportingturns[].toolCalls (composing with ava-evaluate)

STAGE 2 (Arch D2 Unified Judge, inside round-close)
  Pass 1 (100%): gpt-realtime-2.1-mini (single-pass WS, output_modalities: ["text"], ~$0.018/call)
     └─► auto-escalate (~20% fails/borderline/high-load/unreliable/>100K ctx) ─► Pass 2: gpt-realtime-2.1 (~$0.038 blended)
  ─► judge-lint ─► score ─► 1 lightweight host round-triage pass ─► round-persist (instant verify) ─► report
```

Nothing listens on the laptop and zero external binaries are required. Genesys Speech and Text
Analytics (STA) is **not** required: `reportingturns` plus BYOC Cloud dual-channel trunk WAV
provide authoritative transcripts, timestamps, tool calls, and separated audio at **$0**. See
[ARCHITECTURE.md](references/ARCHITECTURE.md) and [VENDORS.md](references/VENDORS.md).

## Maximal customer voice quality & human realism

- **Keep flagship `gpt-live-1.1` S2S as the caller.** Never downgrade the caller to a mini model
  or a chained STT → LLM → TTS pipeline.
- **Top-tier voices & 100% voice consistency.** Default to OpenAI's highest-naturalness voices
  (`marin`, `cedar`, or custom `{ id: "voice_..." }`). Barge-in clips synthesized via
  `gpt-realtime-2.1-mini` (cached on disk under `.cache/barge-in-fixtures/`) match the **exact
  same persona voice, emotional state, speech pace, and locale/accent**; optional
  `barge_in.mode: "native"` lets `gpt-live-1.1` interrupt organically mid-sentence.
- **Authentic human phone speech.** Briefs coach natural contractions, organic hesitations,
  grouped digits, genuine emotional progression when looped or misheard, and unannounced realistic
  pauses (`unannounced: true`) while strictly forbidding robotic assistant phrasing or breaking
  character.

## Supported languages (OpenAI voice models)

Voice UATs through this skill support OpenAI's **57 spoken audio languages** (regional BCP-47
tags such as `es-ES`, `es-MX`, `en-GB`, `en-US`, `fr-CA`, `pt-BR`, `ar-SA` are preserved so
`gpt-live-1.1` steers authentic local accents, with dedicated regional voice expansions for
English, Spanish, French, German, Hindi, Japanese, and Korean):

> Afrikaans (`af`), Arabic (`ar`), Armenian (`hy`), Azerbaijani (`az`), Belarusian (`be`), Bosnian (`bs`), Bulgarian (`bg`), Catalan (`ca`), Chinese (`zh`), Croatian (`hr`), Czech (`cs`), Danish (`da`), Dutch (`nl`), English (`en`), Estonian (`et`), Finnish (`fi`), French (`fr`), Galician (`gl`), German (`de`), Greek (`el`), Hebrew (`he`), Hindi (`hi`), Hungarian (`hu`), Icelandic (`is`), Indonesian (`id`), Italian (`it`), Japanese (`ja`), Kannada (`kn`), Kazakh (`kk`), Korean (`ko`), Latvian (`lv`), Lithuanian (`lt`), Macedonian (`mk`), Malay (`ms`), Marathi (`mr`), Maori (`mi`), Nepali (`ne`), Norwegian (`no`, `nb`, `nn`), Persian (`fa`), Polish (`pl`), Portuguese (`pt`), Romanian (`ro`), Russian (`ru`), Serbian (`sr`), Slovak (`sk`), Slovenian (`sl`), Spanish (`es`), Swahili (`sw`), Swedish (`sv`), Tagalog (`tl`, `fil`), Tamil (`ta`), Thai (`th`), Turkish (`tr`), Ukrainian (`uk`), Urdu (`ur`), Vietnamese (`vi`), Welsh (`cy`).

**Unsupported language policy (strict):** Before designing a suite or placing any calls, check the
AVA's language against the 57 supported languages above (enforced automatically by `suite-validate`,
`round-plan`, and `scripts/lib/languages.js`). If the user asks to run Voice UATs in a language
outside this list (for example Basque, Irish, Georgian, or Zulu), **stop kindly and clearly**:
tell the user politely that the requested language is not currently supported by the OpenAI voice
models used by this skill, and that Voice UATs cannot be run in that language through
`aux-ava-voice-tests`. Do not improvise calls in an unsupported language.

## Skills this skill depends on (check first)

All sibling skills declared in [dependencies.json](dependencies.json) must sit next to this
skill's folder (`<SkillDir>/../<skill>/...`). **Run `deps` before anything else** (`doctor`
repeats it). If `deps` reports `stop: true`:

1. Tell the user which required skills are missing or outdated, what each does, and where to
   install them.
2. **Stop.** Do not provision, plan, or run rounds, and never work around a missing skill with
   ad-hoc direct API calls.
3. Resume only once `deps` reports `ok: true`.

The CLI enforces this stop with `SKILL_MISSING` on workflow commands while keeping stop/cleanup
commands (`round-stop`, `teardown` needing only `gc-telephony`, `gc-call-routing`, `gc-architect`,
and `gc-conversation-schemas`) runnable.

| Skill | Need | Used for |
|---|---|---|
| [gc-telephony](../gc-telephony/SKILL.md) | required | BYOC Cloud TLS inbound trunk for OpenAI dial-in, DID pool, SIP troubleshooting (`sip-search`, `trunk-doctor`), and trunk teardown |
| [gc-call-routing](../gc-call-routing/SKILL.md) | required | dial-in call routes mapping the DID to `uat-inbound.yaml` (`create-route`, `route-number`, `who-routes`) and safe route teardown (`unroute-number`, `delete-route`) |
| [gc-conversation-schemas](../gc-conversation-schemas/SKILL.md) | required | `"Voice UAT Evaluation"` conversation schema, reading/writing/searching records (`record-put`, `record-get`, `record-search`), and schema teardown |
| [gc-architect](../gc-architect/SKILL.md) | required | UAT bot and inbound flows (`flow-clone`, `flow-export`, `flow-import`, `flow-lint`, `flow-refs`, `flow-status`), production TTS reads, and flow teardown |
| [gc-user-management](../gc-user-management/SKILL.md) | required | checking and proposing missing OAuth client role permissions (`get-my-grants`) |
| [ava-critique](../ava-critique/SKILL.md), [ava-design](../ava-design/SKILL.md), [ava-build](../ava-build/SKILL.md) | required | SDD improvement loop: diagnose, update, and publish the AVA test copy between rounds |
| [ava-analysis](../ava-analysis/SKILL.md), [ava-knowledge](../ava-knowledge/SKILL.md) | required | quality analysis and knowledge-base fixes during the SDD loop |
| [genesys-branding](../genesys-branding/SKILL.md) | required | Genesys logos, palette, and typography for the HTML dashboard |
| [gc-journey-management](../gc-journey-management/SKILL.md) | when used | deep AVA turn inspection (tool calls, failures, escalations) on failing attempts |
| [gc-quality](../gc-quality/SKILL.md) | when used | diagnosing delayed/missing trunk recordings (`conversation-check`) or optional retention policies (`quality-policy`) |
| [gc-ava-ui-save-errors](../gc-ava-ui-save-errors/SKILL.md) | when used | resolving AVA save or publish failures |
| [gc-elevenlabs-gateway](../gc-elevenlabs-gateway/SKILL.md), [aux-ava-eleven-empathy](../aux-ava-eleven-empathy/SKILL.md) | when used | expressive TTS voice and empathy delivery fixes when tone, pacing, or naturalness fail |
| [gc-sdd-setup](../gc-sdd-setup/SKILL.md) | when used | per-org repo-local `mcp.json` passed via `--mcp-config` |
| [ava-test](../ava-test/SKILL.md) | when used | authoring or reusing cross-channel UAT specs via the `x_eval` + `voice` block schema extension |
| [ava-evaluate](../ava-evaluate/SKILL.md) | when used | composing deterministic Layer-0 tool-trajectory validation (`validateTrajectory` on `reportingturns[].toolCalls`) with unified voice evaluation |
| [aux-ava-empathy-battery](../aux-ava-empathy-battery/SKILL.md) | when used | designing high-emotional-load voice UATs with the empathy probe taxonomy (also triggers Pass-2 judge escalation) |
| [aux-ava-benchmark-model](../aux-ava-benchmark-model/SKILL.md) | when used | benchmarking and diffing voice UAT scorecards across AVA models, prompt revisions, or voice engines |

### Ecosystem composability

Voice UATs are the **test of record** for voice CX, audio empathy, and phone-line behaviour, while
composing cleanly with sibling AVA skills:

- Import or share scenarios with **`ava-test`** using `x_eval` + `voice` blocks.
- Reuse **`ava-evaluate`**'s deterministic trajectory validation semantics inside Layer-0
  (`expected_tools` checked against `reportingturns[].toolCalls` at `$0`).
- Pull distress/restraint probes from **`aux-ava-empathy-battery`** for `empathy` UATs.
- Compare AVA versions or models across rounds with **`aux-ava-benchmark-model`**.

## Safety rules

1. **`~/.cursor/openai-realtime.json` is a secret file.** Never open, print, copy, or commit it,
   and never ask the user to paste an API key into chat. Store keys exclusively via the
   cross-platform helper `node "<SkillDir>/scripts/credentials-setup.js"` (hidden TTY prompt;
   `0600` on macOS/Linux, restricted user ACL on Windows) or pass `--openai-credentials env` with
   `OPENAI_API_KEY` injected by a secret manager. Keep `openai-realtime.json` and
   `openai-realtime.json.*` in `.gitignore` and `.cursorignore`.
2. **No off-host credential leaks.** Recording downloads strictly enforce `https:` and strip
   `Authorization: Bearer` whenever the download hostname differs from the Genesys API host.
3. **Cite Genesys Cloud conversation UUIDs in chat.** Always give the **Genesys Cloud conversation
   UUID** (`genesys/<slot>.json` or scorecard) as the primary call ID. If not linked yet, say
   **Genesys id pending** — treat `openai_session_id` as secondary metadata only.
4. **Confirm the org before any Genesys call.** Run `harness-entries` → `whoami --mcp-server
   "<entry>"` → AskQuestion. Save `config.genesys.mcp_server` and `org_id`, and pin every sibling
   `gc-*` command with `--mcp-server "<entry>" --expect-org <orgId>`.
5. **Fictional numbers only.** GPT-Live dials only `config.openai.dial_in.number` (default
   `+44 20 7946 0120`–`0129`) with caller IDs from `config.openai.numbers` (default
   `+44 20 7946 0110`–`0119`, Ofcom London drama range). The CLI refuses overlap between blocks
   and rejects real 13–19 digit card/account numbers in UAT facts.
6. **Test a copy by default.** Test `"<name> - Voice UAT"` (`testOnly: false`, because bot flows
   run `ProductionReady` versions). Never edit production flows or production AVAs unless the user
   explicitly asks.
7. **Ask before acting.** Require explicit user approval before provisioning writes, live
   `smoke-check --live` probes, every round (calls, minutes, estimated USD), AVA/flow edits,
   `teardown --confirm-delete`, and promotion to production.
8. **Transparent Arch D2 cost.** `gpt-live-1.1` bills `$0.05/active min`; Arch D2 unified judging
   costs `~$0.018/call` Pass 1 (`gpt-realtime-2.1-mini`) and `~$0.038/call` blended (~20% Pass 2
   `gpt-realtime-2.1`); optional `audio-rest` (`gpt-audio-1.5`) costs `~$0.065–$0.071/call`. Show
   `round-plan`'s estimate before every round. Keep `.ava-lifecycle/` out of git.

## Workspace

```text
.ava-lifecycle/<slug>/voice-uat/
  config.json             ids, dial-in & Arch D2 judge settings (no secrets)
  suite.json              UAT list, depth, thresholds, latency rules, optional x_eval
  ava-spec.md             numbered rules R1..Rn derived from published AVA
  uats/UAT-01.json ...    one voice UAT per file
  genesys/                rendered uat-inbound.yaml, uat-bot.yaml, evaluation-schema.json
  .cache/barge-in-fixtures/<sha256>.pcm   disk-cached gpt-realtime-2.1-mini barge-in clips
  rounds/R01/             plan.json, briefs/, status.json, runner-log.jsonl,
                          calls/, recordings/, genesys/, audio/, evidence/,
                          judge/, judge-prompts/, scorecard.json, scorecard.md
  loop-log.json           changes recorded after each round
  report/voice-uat-report.html
.ava-lifecycle/voice-uat-portfolio.html   all AVAs on one page (report --all)
```

## Workflow

### 0. Confirm caller and judge configuration

1. Run `vendors` (add `--slug <s>` when a suite exists) to print available OpenAI caller models
   (`gpt-live-1.1` recommended, `gpt-live-1`), Arch D2 judge engines (`realtime-mini-tiered`
   default vs `audio-rest`), verified Dec 2026 prices, and credential readiness (metadata only).
2. Ask the user in **one consolidated start-up form** (AskQuestion): caller model (`gpt-live-1.1`
   default), judge engine (`realtime-mini-tiered` Arch D2 default or `audio-rest`), test copy vs
   direct, UAT source (provided, authored from AVA, or both), escalation queue (or none), and
   evaluation storage (`api` recommended or `off`).
3. Apply the choice via `init --slug <s> --ava-name "<name>" --vendor openai --model gpt-live-1.1`
   (or `tester-set` on an existing suite).

### 1. Prerequisites and OpenAI setup

1. Run `deps`. Stop if `stop: true`.
2. Run `doctor --slug <s>` (or `doctor --vendor openai` before `init`). It checks skills, Node
   22+, credentials metadata, key validity, and project access to `gpt-live-1.1`,
   `gpt-realtime-2.1-mini`, and `gpt-realtime-2.1` (plus `gpt-audio-1.5` when using `audio-rest`).
3. If the key is missing or refused, walk the user through [OPENAI_SETUP.md](references/OPENAI_SETUP.md)
   and have them store the key securely via the cross-platform Node helper (never in chat):

   ```bash
   node "<SkillDir>/scripts/credentials-setup.js"
   ```

   Or pass `--openai-credentials env` when injecting `OPENAI_API_KEY` from a secret manager. Re-run
   `doctor` until clean.
4. Confirm the Genesys org (`harness-entries` → `whoami` → AskQuestion; safety rule 4).

### 2. The AVA under test

1. Identify the AVA via `.ava-lifecycle/index.json` or harness MCP (`list_resources`,
   `get_latest_published_version`).
2. In test-copy mode (default): `create_ava` (`"<name> - Voice UAT"`), `create_version` with the
   production definition, and `publish_version` (`testOnly: false`).
3. Run `init --slug <slug> --ava-name "<name>" --vendor openai --model gpt-live-1.1`.
4. Read the production inbound flow with `gc-architect flow-export` and copy its TTS engine/voice
   (and STT engine / greeting if any) into `config.genesys.tts`, `stt`, and `greeting`.
5. Set three config fields that prevent false failures:
   - `genesys.outbound_greeting`: any start-of-call recorded notice played before the AVA speaks.
   - `genesys.platform_end_phrases`: the AVA definition's `UserExit` goodbye message (so platform
     words are never attributed to the AVA).
   - `ava.timezone`: local time zone (for example `Europe/Madrid`) so relative dates align.

### 3. Voice UATs

1. Derive `voice-uat/ava-spec.md` (numbered rules `R1..Rn`, tools, guardrails, conversation order)
   from the published AVA definition (read-only MCP). Never invent business rules.
2. Author or enhance UATs following [VOICE_UATS.md](references/VOICE_UATS.md) (flagship voices,
   natural human phone phrasing, relative dates, `expected_tools` / `x_eval` where applicable,
   `barge_in`, `silence` ≥ 18 s with optional `unannounced: true`, and `dtmf` when the AVA accepts
   keypad digits).
3. Run an **independent alignment review** (fresh agent with `ava-spec.md` + raw AVA + UATs only)
   before the first live round, then run `suite-validate` until error-free.
4. Present a compact UAT table and ask for user approval.

### 4. Genesys provisioning (`dialin-setup`)

With the AVA test copy published and `config.genesys.tts` filled, run one command:

```bash
node "<SkillDir>/scripts/voice-uat.js" dialin-setup --slug <s>                  # dry run
node "<SkillDir>/scripts/voice-uat.js" dialin-setup --slug <s> --confirm-apply  # after approval
```

`dialin-setup` plans, dry-runs, and builds/repairs all 7 steps via org-pinned sibling skills
(`gc-telephony` trunk + DID pool, `inbound_host` derivation, `gc-conversation-schemas` evaluation
schema, `gc-architect` cloned/template bot flow with `created_by_skill: true` + `uat-inbound.yaml`,
and `gc-call-routing` dial-in call route), saves every ID immediately, and finishes with
`gc-check`. Show the full plan in one AskQuestion before passing `--confirm-apply`. See
[GENESYS_SETUP.md](references/GENESYS_SETUP.md) for permissions, manual recipes, and why DID pools
are intentionally kept on teardown.

### 5. Smoke check and smoke round

1. **Optional surgical probes (`smoke-check`):**

   ```bash
   node "<SkillDir>/scripts/voice-uat.js" smoke-check --slug <s> --dry-run
   # After approval:
   node "<SkillDir>/scripts/voice-uat.js" smoke-check --slug <s> --live --probes stereo-content,dtmf,judge-calibration
   ```

   Validates `store: true` stereo WAV retrieval, outbound SIP DTMF detection in Genesys, and Arch
   D2 judge calibration in 1-call checks before full rounds.
2. **One approval for smoke + full round:** Run `round-plan --purpose smoke` (auto-picks a UAT
   with barge-in + silence) and `round-plan --estimate-only` (full round calls and OpenAI cost).
   Ask once to run the 1-call smoke round and proceed directly to the full round if the smoke chain
   is clean (`CALL_START`, clean RTP-cessation / `"End of test."` hang-up, `gc-evidence` UUID
   match, calibrated trunk WAV, clean Arch D2 judge verdict, `round-persist --verify` ok).

### 6. Round procedure (every round)

1. `round-plan --slug <s> [--only ...] [--attempts N] --ava-version <v> --purpose iteration|regression`.
   Show calls, minutes, and estimated OpenAI cost (`gpt-live-1.1` + Arch D2 judge); get approval.
2. Start `run-round --slug <s> --round <R>` **in the background**. It prepares disk-cached
   `gpt-realtime-2.1-mini` barge-in fixtures matching each persona's exact voice, prints
   `READY ... mode=dial-in pending_slots=N lanes=4`, places calls across parallel lanes (2 s dial
   gap, auto-retry on 429/502, one auto-redial on unanswered calls, immediate halt on `DIAL_REFUSED`),
   and finishes with `DONE`. Re-running `run-round` on the same round dials only unfinished slots.
3. Run **`round-close --slug <s> --round <R> --confirm-apply`**. In one pipeline it executes:
   - `gc-evidence` (DNIS + ANI correlation with deduplicated conversation UUIDs),
   - parallel `gc-latency-enrich --download-recordings` (pool=6, canonical `ch0=caller` / `ch1=AVA`
     stereo WAV, calibrated trunk VAD metrics, Layer-0 `audio-prep` announcement clipping +
     silence compression + `[SILENCE GAP]` markers, and Layer-0 `validateTrajectory`),
   - `round-judge` (**Arch D2 unified audio+telemetry judge**, concurrent slots: 100% Pass 1 on
     `gpt-realtime-2.1-mini` → automatic Pass 2 escalation to `gpt-realtime-2.1` on ~20%
     fails/borderline/high-load/unreliable/>100K ctx; writes `judge/<slot>.json`),
   - `judge-lint` (strict `pass|fail|not_exercised`, 6 root-cause areas, behaviour-gate agreement,
     freshness & provenance checks),
   - `score` (`scorecard.json` & `scorecard.md`) + single lightweight round-triage prompt, and
   - `round-persist --confirm-apply` (writes calibrated metrics + judge metadata to Genesys).
4. **1 lightweight host round-triage pass:** Read the generated triage summary prompt,
   `scorecard.md`, and failing `judge/*.json` files (do NOT launch 9× parallel slot-judging
   subagents; `--legacy-subagents` exists only as an explicit fallback). Group failures into SDD
   themes and cite the **Genesys conversation UUID** for every failing call.
5. Run **`round-finish --slug <s> --round <R> --confirm-apply`** to verify persisted records
   (instant in `api` mode — no 60 s sleep) and render the refreshed HTML report.

All individual steps (`gc-evidence`, `gc-latency-enrich`, `evidence-pack`, `round-judge`,
`judge-prompts`, `judge-lint`, `score`, `round-persist`, `report`) remain callable individually.

### 7. Improve and iterate (SDD loop)

Read [LOOP_AND_REPORT.md](references/LOOP_AND_REPORT.md). Route themes across the 6 root-cause
areas (`instructions|flow|voice|tools|knowledge|events`):

| Failing signal | Area | Owning skills |
|---|---|---|
| Must assertions, brevity, empathy (words), confidence | `instructions` / `knowledge` | `ava-critique`, `ava-design`, `ava-knowledge`, `ava-analysis` |
| Empathy (tone), pacing, naturalness, clarity | `voice` | `gc-architect` (calling flow TTS), `gc-elevenlabs-gateway`, `aux-ava-eleven-empathy`, `aux-ava-empathy-battery` |
| Turn-taking, barge-in ignored, overlaps, re-prompt | `flow` | `gc-architect` (`enableBargeIn`, timeouts, `noInputApology`), `ava-design` |
| Tool trajectory mismatch (`validateTrajectory`), tool errors | `tools` | `ava-design`, `ava-evaluate`, `gc-journey-management`, `gc-architect` |
| Wrong end state, escalation/exit rules | `events` / `flow` | `ava-design`, `gc-architect` |
| Response gaps, dead air (advisory by default; gated if configured) | `tools` / `flow` | `ava-design`, `gc-journey-management`, `gc-architect` |

1. Propose changes and ask before applying. Apply AVA edits via `ava-design` / `ava-build` **on the
   test copy** (`testOnly: false`).
2. Record every iteration with `loop-note --slug <s> --round <R> --ava-version <new> --change
   "<what>" --skill <name>`.
3. Iterate fast on failing UATs (`--only`), then run a full certifying round before release. Stop
   after 6 rounds without progress or on non-AVA infrastructure issues.

### 8. Certification and report

1. Certifying round: every suite UAT at `standard`+ depth, no `--only`, no reduced attempts,
   `suite_pass: true` on one AVA version.
2. `report --slug <s>[,<s2>]` (or `--all`) generates self-contained Genesys-branded HTML
   dashboards (`voice-uat/report/voice-uat-report.html` and `.ava-lifecycle/voice-uat-portfolio.html`)
   with honest certification badges, copyable Genesys conversation UUIDs, dynamic OpenAI cost
   accounting, voice radar/heatmap, behaviour gates, tool trajectory results, and latency
   decomposition. Pair with `aux-ava-benchmark-model` to diff scorecards across AVA models or
   versions.

### 9. Promotion and cleanup

1. Ask whether to promote the passing definition to the production AVA (`ava-build` with its own
   production confirmations) and carry approved flow/voice edits to production (`gc-architect`).
2. Ask whether to keep the UAT assets for future regressions (recommended) or remove them.
3. `teardown --slug <s>[,<s2>]` (or `--all`) dry-runs live object inspection in dependency order,
   then with `--confirm-delete` delegates deletes to org-pinned `gc-call-routing`, `gc-architect`,
   `gc-telephony`, and `gc-conversation-schemas` (deleting only `"Voice UAT"` objects created by
   this skill, including cloned UAT bot flows with `created_by_skill: true`). It never touches
   AVAs, production flows, sites, queues, reused assets, or **DID pools** (`did_pool_id` stays
   under `keepAlways` — delete manually via `gc-telephony delete --resource did-pool` once unused).
   Pass `--remove-openai-config` to delete `~/.cursor/openai-realtime.json` without reading it.
   Verify with `teardown --verify`.

## Pass policy (summary)

- Depth `standard`: 3 attempts per UAT, 2 must pass. Critical UATs: ≥ 3 attempts, all must pass.
- An attempt passes when all 8 audio voice thresholds hold, all exercised behaviour gates hold
  (longest turn ≤ 30 s, overlaps ≤ 1, barge-in stop ≤ 0.7 s, re-prompt ≤ 15 s), any enabled
  latency fail caps (`latency_p90_fail_ms`, `dead_air_fail_ms`) hold, every `must` assertion is
  `pass` (strict enum: `pass|fail|not_exercised`), and observed end state matches.
- `incomplete` attempts are excluded before evaluating every-attempt gates so unreliable runs never
  permanently fail a UAT.
- Latency targets (`latency_p90_warn_ms`: 3000 ms, `max_dead_air_ms`: 5000 ms, opening speech:
  6000 ms or derived) default to **advisory** and become gating only when fail caps are configured.

| Dimension (1-5, from audio) | Base | Moderate load | High load | Restraint |
|---|---|---|---|---|
| Clarity, Listening, Turn-taking | 4 | 4 | 4 | 4 |
| Pacing, Naturalness, Confidence | 3 | 3 | 3 | 3 |
| Brevity | 3 | 3 | 3 | 4 |
| Empathy (tone) | 3 | 4 | **4 in every attempt** | 3 |

Premium voice profiles raise `naturalness` to `4`. See [SCORING.md](references/SCORING.md).

## Commands

| Command | Purpose |
|---|---|
| `deps` | verify sibling skills from `dependencies.json`; `stop: true` blocks workflow commands |
| `vendors [--slug <s>]` | list OpenAI caller models, Arch D2 judge options, Dec 2026 prices, and credential readiness (metadata only) |
| `tester-set --vendor openai --model <m> [--confirm-apply]` | configure/switch OpenAI GPT-Live model and dial-in defaults |
| `doctor [--vendor openai]`, `voices` | check skills, Node 22+, OpenAI key, `gpt-live-1.1` / `gpt-realtime-2.1-mini` / `gpt-realtime-2.1` / `gpt-audio-1.5` access, and `dial_in` config; list voices |
| `node "<SkillDir>/scripts/credentials-setup.js"` | cross-platform Node helper (macOS/Linux `0600`, Windows user-only ACL) to store `~/.cursor/openai-realtime.json` securely with hidden input |
| `smoke-check --slug <s> [--probes stereo-content,dtmf,judge-calibration] [--dry-run\|--live]` | 3 surgical 1-call pre-flight probes (dry-run by default; `--live` only after approval) |
| `harness-entries`, `whoami --mcp-server <e>` | Genesys org selection and pinning |
| `init`, `suite-validate`, `gc-render [--what bot-flow,inbound-flow,evaluation-schema]` | create workspace, validate UATs & `x_eval`/`expected_tools`, render Genesys templates |
| `dialin-setup [--number +E164] [--termination-id <id>] [--inbound-host <fqdn>] [--skip-validate] [--confirm-apply]` | plan, dry-run, and provision the entire Genesys dial-in path through org-pinned `gc-*` skills; ends with `gc-check` |
| `gc-check` | validate dial-in trunk, ACL, dual-channel recording, flows, call route, queue, and schema |
| `round-plan [--purpose smoke] [--estimate-only]`, `run-round`, `round-status`, `round-stop` | plan and run dial-in calls in parallel lanes with disk-cached `gpt-realtime-2.1-mini` fixtures |
| `round-close [--confirm-apply]` | `gc-evidence` → parallel `gc-latency-enrich` + Layer-0 `audio-prep` & `validateTrajectory` → Arch D2 `round-judge` → `judge-lint` → `score` & triage prompt → `round-persist` |
| `round-judge [--only <slots>] [--rejudge] [--engine realtime-mini-tiered\|audio-rest] [--concurrency N]` | run or re-run the Arch D2 / Arch D3 unified post-call multimodal audio+telemetry judge standalone |
| `round-finish [--confirm-apply] [--skip-verify]` | lint, score (if needed), verify persisted Genesys records (instant in `api` mode), render HTML report |
| `gc-evidence`, `gc-latency-enrich [--download-recordings]`, `call-diagnose`, `round-persist` | conversation correlation, parallel trunk WAV + VAD enrichment, SIP/quality diagnostics (`gc-telephony` + `gc-quality`), custom-attributes persistence |
| `evidence-pack`, `judge-prompts [--legacy-subagents] [--slots <ids>]`, `judge-lint`, `score`, `human-review`, `loop-note` | evidence packs, lightweight round-triage prompt, strict linting, scoring, human agreement calibration, loop log |
| `report --slug <s>[,<s2>]\|--all [--skip-rescore]` | self-contained Genesys-branded HTML dashboard(s) and portfolio view |
| `teardown --slug <s>[,<s2>]\|--all [--confirm-delete] [--remove-openai-config] [--verify]` | safe org-pinned sibling deletion of `"Voice UAT"` objects created by this skill (keeps AVAs & DID pools) |

Pass `--slug <s>` (and `--workspace <dir>` if outside workspace root); pass `--mcp-config <path>`
for repo-local `mcp.json`; pass `--openai-credentials env` to read `OPENAI_API_KEY` from a secret
manager.

## Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| `SKILL_MISSING` | required sibling skill missing or outdated | check `deps`; install next to this skill and stop until `ok: true` |
| `DIAL_REFUSED` (`401`/`403`) | OpenAI key revoked or missing GPT-Live/SIP project access | run `doctor --slug <s>`, re-run `node scripts/credentials-setup.js`, verify project Limits tab, re-run `run-round` |
| `DIAL_REFUSED` (`400`/`404`/`422`) | GPT-Live SIP not enabled, invalid voice, or invalid session field | check `doctor --slug <s>` and Limits tab; never send `/v1/realtime`-only fields (`turn_detection`, `speed`, `noise_reduction`) or `transport.audio_codec_preferences` |
| `CALL_FAILED ... create_failed:502` or `:429` | OpenAI SIP edge transient failure or project rate limit | re-run `run-round` on the same round (only unfinished slots dial); lower `runner.lanes` if rate-limited |
| `CALL_FAILED ... transport_failed` | Genesys refused/missed call (ACL range missing, termination ID mismatch, inbound digest on, DID unrouted) | `gc-check --slug <s>`; `gc-call-routing who-routes --number <DID>`; `call-diagnose` (`gc-telephony sip-search` & `trunk-doctor`) |
| `dialin-setup` blocked on site or DID | org has multiple sites, or `--number` is routed by another route | set `config.genesys.site` or choose another fictional `+44 20 7946 012x` number |
| `FIXTURE_SYNTHESIS_FAILED` | project cannot access `gpt-realtime-2.1-mini` | allow `gpt-realtime-2.1-mini` in project Limits (or set `barge_in_mode: "native"`), re-run `run-round` |
| Re-prompt gate `not_exercised` | UAT silence shorter than 15 s re-prompt gate | raise `silence.seconds` to ≥ 18 s (`suite-validate` warns) or set `expect_reprompt: false` |
| `dtmf` not detected in Genesys | trunk/flow DTMF handling or RFC 2833 issue | run `smoke-check --slug <s> --live --probes dtmf` and check `gc-telephony trunk-doctor` |
| Recording `count: 0` right after calls | Genesys trunk capture lag (1–4 min) or `trunk_recording_*` off | check `gc-quality conversation-check --conversation-id <uuid>`; confirm `trunk_recording_enabled` + `trunk_recording_dualChannel` |
| `judge-lint` fails `stale_judge_older_than_evidence_pack` or `judge_contradicts_metric_gate` | evidence pack rebuilt after judging, or judge contradicted a deterministic gate | re-run `round-judge --slug <s> --round <R> --only <slots> --rejudge` |
| Platform goodbye or start notice scored as AVA | `platform_end_phrases` or `outbound_greeting` unset | set them in `config.json`, rebuild `evidence-pack`, and re-judge |
| `WRONG_ORG` | MCP harness points to a different org | stop and redo org confirmation (`harness-entries` → `whoami`) |

## References

- [ARCHITECTURE.md](references/ARCHITECTURE.md): Arch D2 call path, Layer-0 enrichment, unified audio judge, timing, limits
- [VENDORS.md](references/VENDORS.md): OpenAI-only model roles, why OpenAI dials in, why GPT-6.x / Responses API cannot judge raw audio
- [OPENAI_SETUP.md](references/OPENAI_SETUP.md): OpenAI project setup, cross-platform `credentials-setup.js`, `doctor`, `smoke-check`, rotation
- [OPENAI_API.md](references/OPENAI_API.md): verified Dec 2026 `/v1/live/sessions`, sideband WS, DTMF, `store: true` stereo WAV, Arch D2/D3 judge APIs, pricing, Jan 2027 deprecations
- [GENESYS_SETUP.md](references/GENESYS_SETUP.md): `dialin-setup`, org-pinned `gc-*` delegation, `$0` STA-free telemetry, DID pool teardown policy, permissions
- [VOICE_UATS.md](references/VOICE_UATS.md): UAT schema, human-realism authoring, `barge_in` / `silence` / `dtmf`, `expected_tools` / `x_eval` composability, design rules
- [SCORING.md](references/SCORING.md): 8 voice dimensions, behaviour gates, configurable latency thresholds, `pass|fail|not_exercised`, 6 root-cause areas
- [LOOP_AND_REPORT.md](references/LOOP_AND_REPORT.md): SDD iteration loop, Arch D2 unified judging + lightweight round triage, Genesys records, HTML dashboard

## Tests

```bash
node "<SkillDir>/tests/run-tests.js"
```

Pass a substring to filter tests (for example `run-tests.js "dial-in"`). Offline tests mock
OpenAI Live/Realtime/Audio APIs, Genesys APIs, and sibling skills from `dependencies.json`,
including secret-leak checks and dependency-declaration checks across all docs, templates, and
scripts.
