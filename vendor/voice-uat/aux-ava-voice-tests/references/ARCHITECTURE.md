# Architecture (Arch D2 — OpenAI-only Direct SIP + Unified Audio Judge)

This skill uses a clean, single-vendor **OpenAI-only** architecture:

- **Stage 1 (Caller):** OpenAI `gpt-live-1.1` places direct outbound SIP calls (TLS 1.2 + SRTP)
  into your Genesys Cloud BYOC Cloud inbound trunk. No Genesys outbound campaign, no contact list,
  no call analysis response set, no outbound flow, no calls webhook, and no notification relay.
- **Layer 0 (Deterministic Enrichment, `$0`):** Runs inside `round-close` before judging —
  conversation correlation, parallel dual-leg trunk recording download, canonical stereo channel
  ordering (`ch0=caller`, `ch1=AVA`), announcement clipping, silence compression with exact
  `[SILENCE GAP]` annotations, and deterministic tool-trajectory validation on
  `reportingturns[].toolCalls` (composing with `ava-evaluate`).
- **Stage 2 (Unified Multimodal Audio+Telemetry Judge — Arch D2):** Collapses the legacy Tier-2
  listener + Tier-3 9× audio-blind subagents into ONE post-call audio+telemetry judge in
  `round-close`: 100% Pass 1 on `gpt-realtime-2.1-mini` (~$0.018/call), escalating automatically
  (~20%) to `gpt-realtime-2.1` (`reasoning.effort: "medium"`, 256K ctx, ~$0.038/call blended),
  followed by **1 lightweight host round-triage & SDD fix-routing pass** over finished
  `judge/*.json` verdicts.

```text
STAGE 1 — LIVE CALL (run-round, 4 parallel lanes, outbound HTTPS/WSS only)
  run-round ──POST /v1/live/sessions──► OpenAI gpt-live-1.1 ──SIP/TLS + SRTP──► BYOC Cloud inbound trunk (IP ACL)
     │        (store: true, idle_timeout_s)   (5 OpenAI /28s,                          │ DID +44 20 7946 0120
     │◄══ sideband WS /attach: RMS VAD,        per-lane caller ID)                     ▼
     │    barge-in clips / native, DTMF,                                     call route ─► uat-inbound.yaml
     │    unannounced/cue silences ══════►                                                    └─► uat-bot.yaml
     │                                                                                            └─► AVA (test copy)
     └── POST /v1/live/sessions/{id}/hangup (fast RTP-cessation hangup + "End of test." failsafe)
         └── optional GET /v1/live/sessions/{id}/content ─► recordings/<slot>.live-stereo.wav

LAYER 0 — DETERMINISTIC ENRICHMENT ($0, inside round-close)
  gc-evidence (DNIS + ANI, deduped UUIDs) ─► parallel gc-latency-enrich (pool=6, HTTPS-only, no off-host Bearer)
     ├─► canonical stereo WAV (ch0=caller, ch1=AVA) + calibrated trunk VAD gaps/overlaps/barge-ins
     ├─► audio-prep: hard-clip at last_ava_reportingturn_end_ms + 300ms, compress silence >1.5s -> 0.5s stubs,
     │               stamp [SILENCE GAP] timeline markers, encode 8 kHz G.711 u-law (audio/pcmu)
     └─► trajectory-validator: deterministic validateTrajectory on reportingturns[].toolCalls

STAGE 2 — UNIFIED POST-CALL AUDIO+TELEMETRY JUDGE (Arch D2, inside round-close)
  Pass 1 (100%): gpt-realtime-2.1-mini (WS, output_modalities: ["text"], turn_detection: null, audio/pcmu)
     └─► local schema check + shouldEscalate()
         └─► Pass 2 (~20%, fails/borderline/high-load/unreliable/>100K ctx): gpt-realtime-2.1 (reasoning: medium)
     (Optional Arch D3 REST fallback: judge.engine = "audio-rest" -> gpt-audio-1.5 via /v1/chat/completions)
     └─► judge/<slot>.json (8 voice scores + pass|fail|not_exercised assertions + 6-area root causes)
         └─► judge-lint ─► scorecard ─► 1 lightweight host round-triage pass ─► round-persist ─► report
```

## Why this shape

1. **Direct outbound SIP from OpenAI (`gpt-live-1.1`).** Genesys BYOC Cloud trunks offer only
   TLS 1.2 RSA cipher suites on outbound connections, whereas OpenAI's SIP ingress requires ECDSA
   or TLS 1.3. In the inbound direction (OpenAI → Genesys), both sides negotiate TLS 1.2 RSA +
   SRTP cleanly. Placing calls with `POST /v1/live/sessions` removes the entire campaign, contact
   list, call analysis, outbound flow, and webhook relay layer while keeping everything outbound
   HTTPS/WSS from the laptop (zero tunnels, zero self-hosted SBCs).
2. **Real phone path + flagship S2S voice realism.** The caller (`gpt-live-1.1`) and the AVA talk
   over real G.711 / SRTP telephony with the production calling flow's TTS voice and the cloned
   bot flow's production STT/barge-in settings. Keeping `gpt-live-1.1` as a full-duplex S2S caller
   preserves human turn-taking rhythm, natural speech delivery, and authentic interruptions.
3. **Why post-call unified judging beats inline judging + audio-blind subagents.**
   - During the live call, GPT-Live transcripts lag AVA speech by ~1.5–2.0 s and Genesys
     `reportingturns` + dual-channel trunk WAV are not available yet.
   - Moving judging to `round-close` lets **one multimodal model** hear the clean,
     announcement-clipped, silence-compressed audio alongside the authoritative Genesys timeline,
     `[SILENCE GAP]` annotations, deterministic tool trajectory, and scoped `ava-spec.md`.
   - It eliminates 9× parallel audio-blind host subagents (replaced by 1 lightweight round-triage
     pass) and cuts judge + host spend by ~80% while increasing both voice and spec accuracy.
4. **Why Genesys STA is not required (`$0`).** Genesys bot-flow `reportingturns` (`userInput`,
   `botPrompts`, `NoInputCollection`, `toolCalls`) plus BYOC Cloud dual-channel trunk WAV already
   provide authoritative transcripts, turn timestamps, tool telemetry, and separated audio legs at
   **$0** (no Speech and Text Analytics overage).

## Stage 1: Live call mechanics (`LiveCallSession` & `round-runner`)

- **Parallel lanes:** `run-round` runs up to `runner.lanes` calls in parallel (default 4, with
  `runner.dial_gap_seconds` default 2 s between dials). Each active lane uses a distinct caller ID
  from `config.openai.numbers` (+44 20 7946 0110–0119 by default). Transient HTTP 429/502 create
  errors retry with bounded backoff; a call that never answers redials once (`CALL_REDIAL`).
  Fatal 400/401/403/404/422 errors halt the round immediately (`DIAL_REFUSED`).
- **Real-time RMS energy VAD (fixing clock drift):** `LiveCallSession` computes RMS speech energy
  directly on incoming 200 ms `session.input_audio.append` PCM frames to detect active AVA speech
  and turn boundaries in real time — eliminating the 1.5–2.0 s lag of `input_transcript.delta`
  that previously caused false `agent_already_stopped` barge-in skips.
- **Barge-ins (two modes):**
  - `barge_in.mode: "fixture"` (default): deterministic word-exact timing. Before the first call,
    `round-runner` synthesizes each distinct barge-in line via single-turn `gpt-realtime-2.1-mini`
    using the **exact same persona voice** (built-in or custom `{ id }`), emotional state, speech
    pace, and locale/accent, cached on disk at `<suiteDir>/.cache/barge-in-fixtures/<sha256>.pcm`.
    Fired via `session.output_audio.fixture.play` while RMS VAD confirms the AVA is speaking,
    followed by `session.instructions.append` so the caller continues smoothly.
  - `barge_in.mode: "native"`: lets `gpt-live-1.1` interrupt organically mid-sentence in full
    duplex with 100% identical voice when millisecond wording precision is not required.
- **Silences:** Triggered via `session.thinking.append` (hold) and `session.commentary.append`
  (resume). Supports both **unannounced realistic pauses** (`unannounced: true`, triggered
  immediately on AVA turn-end RMS VAD with no artificial cue phrase) and **cue-phrase silences**
  across 18 languages (`en, es, it, fr, de, pt, nl, ja, ko, zh, ar, hi, pl, sv, da, no, fi, tr`).
- **Keypad (DTMF):** Planned `dtmf` events send `transport.dtmf.send` over the attach sideband WS
  (`enable_dtmf: true`, default) and wait for `transport.dtmf.sent` / `error`.
- **Fast hang-up:** Because Genesys's SIP `BYE` cannot reach OpenAI, `uat-inbound.yaml` plays a
  short `"End of test."` failsafe, flushes 2 s of blank audio, and disconnects immediately so RTP
  stops. `LiveCallSession` detects sustained RTP cessation (`fast_hangup_rtp_silence_ms`, default
  2500 ms) — or `"End of test."`, `idle_wrapup_seconds` (14 s), or `max_call_seconds` — and calls
  `POST /v1/live/sessions/{id}/hangup`.
- **Stored stereo backup:** With `store: true`, `LiveCallSession` can fetch
  `GET /v1/live/sessions/{id}/content` (Left = AVA, Right = caller) to
  `recordings/<slot>.live-stereo.wav` as a fallback if Genesys trunk recordings are delayed.

## Layer 0: Deterministic enrichment (`$0`)

Runs in `round-close` before any judge token is spent:

1. **Conversation matching (`gc-evidence`):** Queries Genesys conversations on the dial-in DID in
   the round window and matches each slot by caller ID within 2 minutes of call start, excluding
   conversation UUIDs already assigned to earlier slots so back-to-back calls sharing a caller ID
   never collide.
2. **Parallel recording download & dual-vantage latency (`gc-latency-enrich`):** Polls
   `recordingmetadata` and downloads dual-leg trunk WAVs concurrently (worker pool default 6 with
   429 backoff). `genesys-client.js` strictly enforces `https:` and **strips `Authorization: Bearer`**
   on off-host pre-signed recording URLs. `wav-pcm.js` decodes PCM16, G.711 A-law, and G.711 μ-law
   natively in Node.js (zero external binaries).
3. **Canonical stereo ordering (`recording-dual-legs` + `latency-edge-vantage`):** Runs
   `assignLegRoles()` and reorders legs so `*.stereo.wav` ALWAYS puts **`ch0 = caller`** and
   **`ch1 = AVA`**, stamping `channel_roles: { ch0: "caller", ch1: "ava", swapped_from_raw, method }`.
4. **Authoritative timeline & calibrated metrics:** Genesys bot-flow `reportingturns` define
   authoritative turn order, `NoInputCollection` re-prompts, and `toolCalls`. Expected caller/AVA
   overlap during a real barge-in is recorded as an advisory (`barge_in_overlap_detected`) instead
   of invalidating the recording timeline, so calibrated trunk metrics (`response_gap_p90_ms`,
   `max_dead_air_ms`, `longest_agent_turn_ms`, `agent_overlaps`, `barge_ins`) always apply cleanly.
   `ava-close.js` honours `platform_end_phrases` and matches both `'tester'` and `'caller'` turns.
5. **Audio preparation (`audio-prep.js`):**
   - Downmixes canonical stereo WAV (falling back to `live-stereo.wav` if trunk WAV is absent).
   - **Hard-clips post-AVA announcements** at `last_ava_reportingturn_end_ms + 300ms` so
     `"Escalation reached."` and `"End of test."` never enter the audio heard by the judge.
   - **Compresses continuous silence `> 1.5 s` down to `0.5 s` stubs** (cutting audio input tokens
     ~35%) while emitting exact timeline markers (`[SILENCE GAP: 8.4s trimmed at 00:42.1-00:50.5]`)
     so the judge still sees every latency or dead-air event verbatim.
   - Encodes to **8 kHz G.711 μ-law (`audio/pcmu`)** for Arch D2 WebSocket judging (6× smaller than
     24 kHz PCM16) or mono PCM16 WAV for Arch D3 REST judging.
6. **Deterministic tool trajectory validation (`trajectory-validator.js`):** Inspects
   `reportingturns[].toolCalls` against `uat.expected_tools` / `uat.x_eval?.expected_tools`
   (supporting sequence and contains modes plus argument subset checks) at `$0`, composing with
   `ava-evaluate`'s trajectory semantics.

## Stage 2: Unified post-call judge & lightweight triage

- **`unified-audio-judge.js` (`round-judge`, invoked by `round-close`):** Runs slots concurrently
  (default `concurrency: 4`), streaming prepared `audio/pcmu` + companion text (authoritative
  Genesys timeline, `[SILENCE GAP]` annotations, Layer-0 trajectory validation, UAT assertions,
  scoped `ava-spec.md`) to `gpt-realtime-2.1-mini` (`output_modalities: ["text"]`,
  `turn_detection: null`, forced `submit_unified_evaluation` tool).
- **Local validation + automatic Pass 2 escalation:** `validateUnifiedVerdict()` verifies schema
  completeness, 8 voice dimensions (1–5), all UAT assertion IDs, strict `pass|fail|not_exercised`
  verdicts, and 6 root-cause areas (`instructions|flow|voice|tools|knowledge|events`).
  `shouldEscalate()` escalates automatically to `gpt-realtime-2.1` (`reasoning.effort: "medium"`,
  256K ctx) ONLY on schema failure, any `must` or voice gate failure, `evaluation_reliable: false`,
  borderline score `3` on a gated dimension, `emotional_load: "high"`, or `> 100K` context.
- **Sync & lint:** Writes `rounds/<R>/judge/<slot>.json`, syncs normalized voice scores into
  `calls/<slot>.json`, and runs `judge-lint` (always checking stale timestamps and provenance even
  when a recording timeline is absent).
- **Single host round-triage pass:** `judge-prompts` emits one lightweight round-triage prompt
  over the completed `judge/*.json` verdicts and `scorecard.md` so the host coding agent groups
  failure themes and routes SDD fixes across the 6 root-cause areas in a single pass (replacing
  9× parallel slot-judging subagents; `--legacy-subagents` remains available as an explicit opt-in).

## Evaluation storage in Genesys

`config.genesys.evaluation_store.mode` supports:

| Mode | Path | Needs |
|---|---|---|
| `api` (default) | Persists calibrated `metrics_computed`, voice scores, verdict, `openai_session_id`, `vendor_call_id`, `judge_model`, `judge_escalated`, `judge_cost_usd`, and `trajectory_passed` via `gc-conversation-schemas` (`PUT /api/v2/conversations/{id}/customattributes`), verified immediately (no 60 s sleep) | `"Voice UAT Evaluation"` schema, `conversation:customAttributes:edit` + `:view` |
| `off` | Local round files only | Nothing in Genesys |

Record ID is `voice-uat-<round>-<slot>`, so re-running `round-persist` updates in place idempotently.

## Components and ownership

| Component | Owner | Lifetime |
|---|---|---|
| BYOC Cloud inbound TLS trunk (`"Voice UAT - OpenAI dial-in"`), 5 OpenAI `/28` ACLs, dual-channel recording | `gc-telephony` (via `dialin-setup`) | Shared across GPT-Live suites in the org; deleted by `teardown` when unused |
| Dial-in DID pool (`+44 20 7946 0120`–`0129`) | `gc-telephony` (via `dialin-setup`) | Kept intentionally by `teardown` (`keepAlways`); delete manually via `gc-telephony delete --resource did-pool` when unused |
| Call route (`"Voice UAT - <AVA> dial-in"`) | `gc-call-routing` (via `dialin-setup`) | Per AVA; deleted by `teardown` via `gc-call-routing` |
| Schema `"Voice UAT Evaluation"` and records | `gc-conversation-schemas` | Shared; schema deleted by `teardown` via `gc-conversation-schemas`; conversation records stay |
| AVA test copy (`"<name> - Voice UAT"`) | Harness MCP via `ava-build` | New `ProductionReady` version per iteration; never deleted by `teardown` |
| UAT bot flow (cloned from prod or template, `created_by_skill: true`) and UAT inbound flow (`uat-inbound.yaml`) | `gc-architect` (`gc-render` + `dialin-setup`) | Per AVA; deleted by `teardown` via `gc-architect` |
| Disk-cached barge-in fixtures (`.cache/barge-in-fixtures/*.pcm`) | `round-runner` (`gpt-realtime-2.1-mini`) | Shared across rounds of the suite |
| Round files under `.ava-lifecycle/<slug>/voice-uat/rounds/RNN/` | This skill | Permanent local audit record (keep out of git) |

## Timing accuracy and limits

- **Authoritative timing (`genesys_recording`, ~150 ms):** Response gaps, p90, dead air,
  overlaps, longest agent turn, and barge-in yield are computed from the calibrated dual-channel
  Genesys trunk WAV (`ch0=caller`, `ch1=AVA`) aligned to Genesys `reportingturns`. Live sideband
  timings (`live_timeline`) remain recorded for reference only.
- **Concurrency:** Default `runner.lanes: 4` (one caller ID per lane, 2 s dial gap) and
  `judge.concurrency: 4`. Stay within your OpenAI project rate limits and trunk concurrent-call
  capacity; start with a 1-call smoke round before scaling lanes.
- **Runner stays up during calls:** If the laptop sleeps or loses network during `run-round`,
  in-flight calls end; re-run `run-round` for the same round to dial only unfinished slots.
- **One round at a time** per `voice-uat` workspace folder.
