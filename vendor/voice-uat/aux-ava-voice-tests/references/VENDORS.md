# Models and vendors (OpenAI-only architecture)

This skill standardises on a **single-vendor OpenAI architecture (Arch D2)** verified against
official OpenAI and Genesys Cloud documentation and live calls on 2026-12-01. One OpenAI API key
powers both the native speech-to-speech customer caller and the unified post-call multimodal
audio+telemetry judge, with zero self-hosted SBCs, zero inbound tunnels, and zero Genesys outbound
campaigns or webhook relays.

## Stage 1 (Caller) vs Stage 2 (Judge)

| Role | Model (default) | Transport | Pricing (Dec 2026) | Why this model |
|---|---|---|---|---|
| **Stage 1: AI Caller** | `gpt-live-1.1` (`gpt-live-1` supported) | Direct outbound SIP (`POST /v1/live/sessions`, TLS 1.2 + SRTP into Genesys BYOC Cloud) + sideband WS | **$0.05 / active min** (per-second; $0.02/min standby) | Native full-duplex speech-to-speech with flagship human voice quality (`marin`, `cedar`, or custom voice), natural contractions/hesitations/emotional arcs, `transport.dtmf.send`, and `store: true` stereo WAV recording. Zero SBC or campaign plumbing |
| **Barge-in fixtures** | `gpt-realtime-2.1-mini` (disk-cached) | Single-turn WS (`output_modalities: ["audio"]`, 24 kHz PCM16LE) | ~$0.0002 / clip (cached across rounds) | Replaces legacy TTS shutting down Jan 6, 2027; uses the **exact same persona voice**, emotional state, pace, and locale as the caller so there is zero voice-switch discontinuity. Optional `barge_in.mode: "native"` lets `gpt-live-1.1` interrupt organically |
| **Stage 2: Unified Judge — Pass 1** | `gpt-realtime-2.1-mini` (100% of calls) | Single-pass non-interactive WS (`output_modalities: ["text"]`, `turn_detection: null`, `audio/pcmu`) | Audio in $10/1M ($0.30 cached), text $0.60/$2.40/1M → **~$0.018 / call** | Cheapest native raw-audio OpenAI model (3.7×–4.7× cheaper than `gpt-audio-1.5`); hears tone, overlaps, barge-in acoustics, and TTS glitches while grading assertions and 6-area root causes in one `submit_unified_evaluation` call |
| **Stage 2: Unified Judge — Pass 2 (escalation)** | `gpt-realtime-2.1` (~20% of calls) | Single-pass non-interactive WS (`reasoning.effort: "medium"`, 256K ctx) | Audio in $32/1M ($0.40 cached), text $4/$24/1M → **~$0.038 / call blended** | Triggered automatically ONLY on fail, borderline (score 3 on gated dim), `evaluation_reliable: false`, schema retry, high emotional load, or >100K context |
| **Stage 2: Optional REST fallback (Arch D3)** | `gpt-audio-1.5` (`judge.engine: "audio-rest"`) | REST `POST /v1/chat/completions` (`modalities: ["text"]`, `input_audio` WAV, `tools`) | Audio in $32/1M, text $2.50/$10/1M → **~$0.065–$0.071 / call** | Pure-REST fallback when WebSocket judging is not desired (note: no `gpt-audio-1.5-mini`, no native `json_schema`, and no Batch API) |

### Maximal customer voice quality & human realism

Voice UATs are only as faithful as the customer on the line:

- **Always use flagship `gpt-live-1.1` S2S as the caller.** Never downgrade the caller to a mini
  model or a chained STT → LLM → TTS pipeline: turn-taking latency, backchannel rhythm, mid-sentence
  barge-in timing, and vocal emotion degrade immediately on cascaded pipelines and produce false
  turn-taking failures.
- **Flagship voices & 100% voice consistency.** Default to OpenAI's highest-naturalness voices
  (`marin` and `cedar`, plus expressive built-in voices or custom `{ id: "voice_..." }` voices).
  Any deterministic barge-in fixture synthesized via `gpt-realtime-2.1-mini` matches the exact
  caller voice, emotional load, speech rate, and locale/accent (and `barge_in.mode: "native"` lets
  `gpt-live-1.1` interrupt organically with its own live voice).
- **Authentic human performance.** Caller briefs coach real phone speech (natural contractions,
  organic hesitations, grouped digits, realistic emotional escalation when misheard or looped, and
  unannounced silence pauses via `session.thinking.append`) while forbidding robotic phrasing or
  breaking character.

## Why OpenAI dials in (and why outbound Realtime SIP is not used)

Direct SIP between Genesys Cloud BYOC Cloud and OpenAI only works in one direction today:

- **Genesys → OpenAI (`sip.api.openai.com:5061`) fails the TLS handshake.** Genesys BYOC Cloud
  trunks offer only TLS 1.2 with RSA cipher suites (no ECDSA suites and no TLS 1.3), whereas
  OpenAI's SIP ingress requires ECDSA on TLS 1.2 or TLS 1.3. No certificate import or trunk setting
  changes the offered cipher list.
- **OpenAI → Genesys (`sips:<termination-id>.byoc.<region>.genesys.cloud:5061`) succeeds cleanly.**
  OpenAI's SIP edges connect to BYOC Cloud over TLS 1.2 with an RSA cipher suite Genesys accepts,
  negotiating SRTP media directly into a BYOC Cloud inbound trunk.

Using `gpt-live-1.1` direct outbound SIP (`POST /v1/live/sessions`) eliminates the entire outbound
dialer stack: no agentless campaign, no contact list, no call analysis response set, no outbound
flow, no calls webhook, and no notification relay.

One engineering consequence shapes the inbound flow: Genesys's own TLS connection back to OpenAI
hits the same cipher mismatch, so Genesys's SIP `BYE` never reaches OpenAI. The runner handles
hang-up cleanly via **fast RTP-cessation detection** (with a short `"End of test."` in-band
failsafe) calling `POST /v1/live/sessions/{id}/hangup`, and Layer-0 `audio-prep` clips post-AVA
announcements before the judge listens.

## Why standard GPT-6.x / Responses API models cannot judge call audio

As verified against official OpenAI documentation on 2026-12-01:

- Standard OpenAI models (`gpt-6.2-astra`, `gpt-6.2-sol`, `gpt-6-luna`, and the GPT-5.x family)
  accept **text, image, and document (`input_file`) inputs only** — none accept raw `input_audio`.
- The OpenAI **Responses API (`/v1/responses`)** supports strictly `input_text`, `input_image`,
  and `input_file` content items; raw audio input is not supported on `/v1/responses` for any model.
- Transcription-only models (`gpt-transcribe`, `$0.0045/min`) strip vocal tone, empathy, pacing,
  TTS glitches, pronunciation, and barge-in acoustics.
- Within OpenAI's native audio-input catalog, `gpt-audio-mini` shuts down **January 20, 2027**
  with no `gpt-audio-1.5-mini` replacement. Driving `gpt-realtime-2.1-mini` in non-interactive
  single-pass mode (`output_modalities: ["text"]`, `turn_detection: null`, `audio/pcmu`) is
  therefore **3.7×–4.7× cheaper** than non-realtime `gpt-audio-1.5` while keeping everything under
  one OpenAI API key.

## Why other caller vendors are not offered

- **Google Gemini Live (caller):** Has no native SIP ingress/egress endpoint and requires a
  self-hosted or third-party SIP/RTP media gateway transcoding G.711 to WebSocket PCM — breaking
  this skill's zero-hosting design and adding media-path latency that distorts timing metrics.
  *(Note: outside OpenAI, non-realtime Gemini 3.x models such as `gemini-3.5-flash-lite` or
  `gemini-3.8-flash` support REST audio judging if an org ever chooses to manage a second vendor
  key, though this skill defaults to OpenAI-only Arch D2 so teams manage a single credential.)*
- **Another Genesys AVA as caller:** Costs an additional ~1.2 Genesys AVA Experience Units per
  call (~$1.20/call vs $0.125 for `gpt-live-1.1`), requires hairpin/outbound plumbing, and runs
  cascaded STT → LLM → TTS instead of native full-duplex S2S.
- **Legacy third-party TCP SIP callers:** Unencrypted SIP/RTP without SRTP, outbound campaign and
  webhook relay complexity, and separate vendor credentials have been removed in favour of the
  cleaner, encrypted TLS+SRTP OpenAI GPT-Live dial-in path.

See [OPENAI_API.md](OPENAI_API.md) for exact endpoints, payloads, pricing, and January 2027
deprecation dates, and [OPENAI_SETUP.md](OPENAI_SETUP.md) for cross-platform credential setup.
