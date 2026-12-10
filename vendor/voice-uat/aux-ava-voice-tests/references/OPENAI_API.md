# OpenAI API facts used by the skill

Verified against official OpenAI documentation (`developers.openai.com`) and live SIP calls on
**2026-12-01**: GPT-Live API (sessions, SIP transport, sideband events, stored content), Realtime
API (non-interactive text-only audio judging and barge-in fixture synthesis), Chat Completions
audio input, pricing, and deprecations. Re-check models and prices before quoting a round if this
date is stale.

---

## Stage 1: GPT-Live Direct Outbound SIP (`gpt-live-1.1`)

### Call path

- **Who dials:** `run-round` creates one Live session per UAT attempt with a SIP transport. OpenAI
  places the call from its five published SIP ranges to your Genesys BYOC Cloud inbound trunk
  (`sips:<termination-id>.byoc.<region>.genesys.cloud:5061`, `config.openai.dial_in`) dialling
  `config.openai.dial_in.number` with a per-lane caller ID from `config.openai.numbers`.
- **OpenAI SIP source ranges (BYOC Cloud inbound ACL):**
  `13.79.45.80/28`, `20.204.17.112/28`, `23.98.140.64/28`, `40.67.149.176/28`, `40.83.204.240/28`.
- **TLS + SRTP:** OpenAI connects to Genesys BYOC Cloud with TLS 1.2 RSA + SRTP. Because Genesys
  BYOC Cloud cannot open the reverse TLS connection to OpenAI (RSA-only vs ECDSA/TLS 1.3),
  Genesys's SIP `BYE` never reaches OpenAI; the runner hangs up via API on RTP cessation or the
  `"End of test."` failsafe.
- **Genesys correlation:** Each slot is known when created; `gc-evidence` links the Genesys
  conversation UUID by dial-in number (DNIS) + caller ID (ANI) within a 2-minute window, filtering
  out already-matched conversation IDs so rapid calls sharing a caller ID never collide.

### Endpoints

All calls authenticate with `Authorization: Bearer <project key>` loaded in-process from
`~/.cursor/openai-realtime.json` (or `OPENAI_API_KEY` when `--openai-credentials env`).

| Purpose | Request | Notes |
|---|---|---|
| Place outbound SIP call | `POST /v1/live/sessions` | Returns `{ session: { id } }` before answer. Retries HTTP 429/502 with bounded backoff; stops round immediately on 400/401/403/404/422 (`DIAL_REFUSED`) |
| Steer and monitor live call | `GET wss://api.openai.com/v1/live/sessions/{id}/attach` | Sideband WebSocket: line audio (`input_audio.append`), transcripts, transport & DTMF events, fixtures, silence holds |
| Hang up | `POST /v1/live/sessions/{id}/hangup` | Runner's primary hang-up on sustained RTP cessation or `"End of test."` failsafe |
| Download stereo recording | `GET /v1/live/sessions/{id}/content` | Available when `store: true`; returns binary stereo WAV (**Left = callee / Genesys AVA**, **Right = model / AI caller**) as a backup/secondary source alongside Genesys dual-channel trunk WAV |
| Synthesize barge-in fixtures | `GET wss://api.openai.com/v1/realtime?model=gpt-realtime-2.1-mini` | Single-turn `output_modalities: ["audio"]`, `turn_detection: null`, 24 kHz PCM16LE, matching exact caller voice + emotion + pace + locale; cached on disk under `.cache/barge-in-fixtures/<sha256>.pcm` |
| Unified judge (Arch D2 default) | `GET wss://api.openai.com/v1/realtime?model=gpt-realtime-2.1-mini` (Pass 1) / `gpt-realtime-2.1` (Pass 2) | Non-interactive single-pass WS (`output_modalities: ["text"]`, `turn_detection: null`, `audio/pcmu`, forced `submit_unified_evaluation` tool) |
| Unified judge (Arch D3 REST option) | `POST /v1/chat/completions` (`model: "gpt-audio-1.5"`) | `modalities: ["text"]`, base64 WAV in `input_audio`, forced `submit_unified_evaluation` tool |
| Model check | `GET /v1/models` | `doctor` verifies `gpt-live-1.1`, `gpt-realtime-2.1-mini`, `gpt-realtime-2.1` (and `gpt-audio-1.5` if configured) |

### Confirmed `/v1/live/sessions` request shape

`briefs.js` compiles the `session` object and `LiveCallSession` adds `transport`:

```json
{
  "session": {
    "model": "gpt-live-1.1",
    "instructions": "<realistic human-customer persona brief (up to 16,384 tokens)>",
    "audio": {
      "output": { "voice": "marin" }
    },
    "store": true,
    "idle_timeout_s": 30
  },
  "transport": {
    "type": "sip",
    "destination": "+442079460120",
    "trunk": {
      "provider_url": "sips:<inbound host>:5061",
      "auth": { "type": "digest", "username": "voice-uat", "password": "<random per call>" },
      "caller_number": "+442079460110"
    }
  }
}
```

**Confirmed `/v1/live/sessions` `session` fields:**

- `model` (required): `"gpt-live-1.1"` (recommended flagship S2S default) or `"gpt-live-1"`.
- `instructions`: up to **16,384 tokens**; coaches authentic human phone speech (natural
  contractions, organic hesitations, grouped digits, genuine emotional arcs, no robotic AI tone,
  no breaking character).
- `audio.output.voice`: flagship built-in voices (`marin`, `cedar` recommended; also `alloy`,
  `ash`, `ballad`, `coral`, `echo`, `sage`, `shimmer`, `verse`) or a custom voice object
  `{ "id": "voice_..." }`.
- `store`: boolean (`true` by default via `config.openai.dial_in.store`); enables
  `GET /v1/live/sessions/{id}/content` stereo WAV download after close.
- `idle_timeout_s`: integer `5–60` (default `30`); drops idle sessions into `$0.02/min` standby.
- `wake_policy` (optional): `{ "type": "speech", "vad_threshold": <0..1> }` when configured in
  `config.openai.dial_in.wake_policy`.
- `delegation` (optional): `{ "type": "client" | "responses" | "decisions" }` (defaults to `"client"`).

> **CRITICAL — Do NOT send invalid fields to `POST /v1/live/sessions`:**
> 1. **Never send `/v1/realtime`-only fields** inside `session`: `turn_detection`,
>    `noise_reduction`, `speed`, `audio.input.transcription`, or top-level `tools`. Full-duplex
>    turn-taking is native to `gpt-live-1.1` on the Live API; sending Realtime-only fields causes
>    `400`/`422` validation errors.
> 2. **Never send `transport.audio_codec_preferences`.** Any create carrying it fails with an
>    OpenAI SIP edge **HTTP 502** (verified 2026-12-01). Omit it so SDP cleanly negotiates G.711.
> 3. **Never use `POST /v1/live/sessions/{id}/fork` as a judge.** Fork inherits `gpt-live-1.1`,
>    the original caller prompt, and duration billing ($0.05/min) without structured JSON output.

### Sideband WebSocket events & live steering

| Event / Action | Direction | Used for |
|---|---|---|
| `transport.ringing`, `transport.answered`, `transport.failed` | Server → Runner | Call progress; `answered` arms first-speech nudge; `failed` ends attempt (`CALL_FAILED`) |
| `session.input_audio.append` | Server → Runner | Continuous 200 ms PCM16 24 kHz line audio from Genesys. **RMS energy VAD** on these frames drives real-time AVA turn-start/turn-end detection for barge-in timing (fixing the 1.5–2.0 s `input_transcript.delta` clock-drift bug) and **fast RTP-cessation hangup** after AVA close |
| `session.input_transcript.delta` / `session.output_transcript.delta` | Server → Runner | Secondary live transcript slices (200 ms chunks, session clock); used for silence cue matching and `"End of test."` failsafe detection (never authoritative for judging — Genesys `reportingturns` + trunk WAV are authoritative) |
| `session.output_audio.fixture.play` / `.playing` / `.played` | Bidirectional | **Deterministic barge-in (`barge_in.mode: "fixture"`):** plays pre-synthesized, voice-matched 24 kHz PCM16LE clip while RMS VAD confirms the AVA is actively speaking, followed by `session.instructions.append` telling the caller the line was already spoken |
| Native full-duplex barge-in (`barge_in.mode: "native"`) | Caller native | Optional mode letting `gpt-live-1.1` interrupt organically mid-sentence with 100% identical voice when strict millisecond wording is not required |
| `session.thinking.append` / `session.commentary.append` | Runner → Server | **Scripted silence:** holds caller silent for the planned duration and resumes afterwards. Supports both **unannounced realistic pauses** (`unannounced: true`, triggered immediately on AVA turn-end RMS VAD with no artificial cue phrase) and **cue-phrase silences** across 18 languages (`en, es, it, fr, de, pt, nl, ja, ko, zh, ar, hi, pl, sv, da, no, fi, tr`) |
| `transport.dtmf.send` / `transport.dtmf.sent` / `transport.dtmf.received` | Bidirectional | Sends keypad tones (`0-9`, `*`, `#`) on outbound SIP calls for planned `dtmf` voice events (`enable_dtmf: true`, default). Verify Genesys BYOC Cloud digit detection via `smoke-check --probes dtmf` |
| `session.usage.updated` / `session.closed` | Server → Runner | Cumulative billed `usage.seconds` and final session close reason |

---

## Stage 2: Unified Post-Call Multimodal Audio+Telemetry Judge

Judging runs in `round-close` **after** Layer-0 deterministic enrichment (`gc-evidence`, parallel
`gc-latency-enrich`, canonical `ch0=caller` / `ch1=AVA` stereo WAV, post-AVA announcement clipping
at `last_ava_reportingturn_end_ms + 300ms`, silence compression `>1.5s → 0.5s` stubs with exact
`[SILENCE GAP]` annotations, and deterministic `validateTrajectory` on `reportingturns[].toolCalls`).

### Arch D2 Default (`judge.engine: "realtime-mini-tiered"`)

1. **Pass 1 (100% of calls) — `gpt-realtime-2.1-mini`:**
   - Connects to `wss://api.openai.com/v1/realtime?model=gpt-realtime-2.1-mini` in non-interactive
     single-pass mode: `output_modalities: ["text"]`, `turn_detection: null`,
     `audio.input.format: { type: "audio/pcmu" }` (8 kHz G.711 μ-law — cuts WebSocket upload
     bandwidth 6× while matching telephony fidelity).
   - Streams the prepared audio buffer + companion text message (canonical Genesys timeline,
     `[SILENCE GAP]` annotations, Layer-0 `validateTrajectory` result, UAT assertions, scoped
     `ava-spec.md`), then requests one response with forced
     `tool_choice: { type: "function", name: "submit_unified_evaluation" }`.
   - Validates returned JSON locally (`validateUnifiedVerdict`: all 8 voice dimensions 1–5, all
     UAT assertion IDs present, strict `pass|fail|not_exercised` verdicts, 6 root-cause areas
     `instructions|flow|voice|tools|knowledge|events`).
   - **Cost:** Input audio tokenizes strictly by duration (**1 token / 100 ms ≈ 600 tok/min**,
     including silence). Silence trimming + announcement clipping cuts audio tokens ~35%, yielding
     **~$0.015–$0.019 / call** (~$0.018 typical).
2. **Pass 2 (~20% of calls) — automatic escalation to `gpt-realtime-2.1`:**
   - Triggered automatically by `shouldEscalate()` ONLY when:
     - Pass 1 failed local schema validation (retry on flagship);
     - Any `must` assertion failed or any voice gate failed;
     - `evaluation_reliable === false`;
     - Any gated voice dimension scored borderline (`3`);
     - `uat.emotional_load === "high"`; or
     - Prompt + spec context exceeds `100K` characters/tokens (`gpt-realtime-2.1` has a 256K window).
   - Runs with `reasoning: { effort: "medium" }` and the same `submit_unified_evaluation` tool.
   - **Blended Arch D2 cost:** **~$0.038 / call** across a round (80% Pass 1 + 20% Pass 2).

### Arch D3 Optional REST Fallback (`judge.engine: "audio-rest"`)

- Calls `POST /v1/chat/completions` with `model: "gpt-audio-1.5"`, `modalities: ["text"]`,
  base64 mono WAV in `input_audio`, and forced `submit_unified_evaluation` tool (~$0.065–$0.071 /
  call). Useful if a network environment prefers REST over WebSocket for judging.
- Note: `gpt-audio-1.5` does not support native `json_schema` or Batch API, and OpenAI offers no
  `gpt-audio-1.5-mini` model.

### Why `/v1/responses` (GPT-6.x / GPT-5.x) is not used

OpenAI's standard models (`gpt-6.2-astra`, `gpt-6.2-sol`, `gpt-6-luna`, GPT-5.x) and the
`/v1/responses` endpoint accept only `input_text`, `input_image`, and `input_file` — raw
`input_audio` is not supported on `/v1/responses`.

---

## Verified models, pricing & January 2027 deprecations

### Active models used by this skill (Dec 2026 list prices)

| Model | Role | Pricing (USD) | Context | Typical unit cost |
|---|---|---|---|---|
| `gpt-live-1.1` (default), `gpt-live-1` | Stage 1 S2S outbound SIP caller | $0.05 / active min ($0.02 / standby min), billed per second | 16K instructions | ~$0.125 / 2.5-min call |
| `gpt-realtime-2.1-mini` | Stage 2 Pass-1 judge + disk-cached barge-in fixtures | Audio $10 / $20 per 1M ($0.30 cached in); Text $0.60 / $2.40 per 1M ($0.06 cached in) | 128K | ~$0.018 / call (~$0.015 cached) |
| `gpt-realtime-2.1` | Stage 2 Pass-2 escalation judge (~20%) | Audio $32 / $64 per 1M ($0.40 cached in); Text $4.00 / $24.00 per 1M ($0.40 cached in) | 256K | ~$0.082–$0.111 / escalated call |
| `gpt-audio-1.5` | Optional Arch D3 REST judge (`audio-rest`) | Audio $32 / $64 per 1M; Text $2.50 / $10.00 per 1M | 128K | ~$0.065–$0.071 / call |

`dialInCostUsd()` computes exact cost dynamically from each call's actual `usage.live_seconds` and
the judge model's token usage (`judge_model`, `judge_escalated`, `judge_cost_usd`).

### January 2027 OpenAI Deprecations (DO NOT USE)

| Deprecated model(s) | Shutdown date | Status in this skill | Replacement |
|---|---|---|---|
| `gpt-4o-mini-tts`, `tts-1`, `tts-1-hd` | **January 6, 2027** | **Removed** (not called anywhere) | Disk-cached `gpt-realtime-2.1-mini` audio synthesis (exact persona voice) or `barge_in.mode: "native"` |
| `gpt-audio-mini`, `gpt-4o-mini-audio`, `gpt-audio` | **January 20, 2027** | **Never used** | `gpt-realtime-2.1-mini` (Arch D2 default) or `gpt-audio-1.5` (Arch D3 REST option) |
| Legacy `gpt-4o-realtime-preview`, `gpt-realtime-mini` (v1) | **January 20, 2027** | **Removed** | `gpt-realtime-2.1-mini` / `gpt-realtime-2.1` |

---

## Supported languages (57 spoken audio languages)

`scripts/lib/languages.js` validates `suite.ava.language` and per-UAT `language` tags against
OpenAI's **57 supported spoken audio languages** (regional BCP-47 tags such as `es-ES`, `es-MX`,
`en-GB`, `pt-BR`, `fr-CA`, `ar-SA` are preserved for `gpt-live-1.1` regional accent steering):

`af` Afrikaans, `ar` Arabic, `hy` Armenian, `az` Azerbaijani, `be` Belarusian, `bs` Bosnian,
`bg` Bulgarian, `ca` Catalan, `zh` Chinese, `hr` Croatian, `cs` Czech, `da` Danish, `nl` Dutch,
`en` English, `et` Estonian, `fi` Finnish, `fr` French, `gl` Galician, `de` German, `el` Greek,
`he` Hebrew, `hi` Hindi, `hu` Hungarian, `is` Icelandic, `id` Indonesian, `it` Italian,
`ja` Japanese, `kn` Kannada, `kk` Kazakh, `ko` Korean, `lv` Latvian, `lt` Lithuanian,
`mk` Macedonian, `ms` Malay, `mr` Marathi, `mi` Maori, `ne` Nepali, `no` Norwegian (`nb`/`nn`),
`fa` Persian, `pl` Polish, `pt` Portuguese, `ro` Romanian, `ru` Russian, `sr` Serbian,
`sk` Slovak, `sl` Slovenian, `es` Spanish, `sw` Swahili, `sv` Swedish, `tl` Tagalog (`fil`),
`ta` Tamil, `th` Thai, `tr` Turkish, `uk` Ukrainian, `ur` Urdu, `vi` Vietnamese, `cy` Welsh.

If a user requests a language outside this list, `normalizeOpenAiLanguage()` returns
`status: "unsupported"` with a polite refusal stating that Voice UATs cannot be run in that
language through `aux-ava-voice-tests`.
