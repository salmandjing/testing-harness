# OpenAI setup

This skill uses a single OpenAI API project and key for the entire pipeline:

- **Stage 1 (Caller):** OpenAI `gpt-live-1.1` (or `gpt-live-1`) via Direct Outbound SIP into your
  Genesys BYOC Cloud inbound trunk (`dialin-setup` provisions the Genesys side in one approved
  run).
- **Barge-in fixtures:** Disk-cached 24 kHz PCM clips generated on demand via `gpt-realtime-2.1-mini`
  matching the exact caller voice, pace, emotion, and locale (or `barge_in.mode: "native"` for
  organic full-duplex interruptions).
- **Stage 2 (Unified Judge — Arch D2):** Pass 1 on `gpt-realtime-2.1-mini` (100% of calls),
  escalating automatically (~20%) to `gpt-realtime-2.1` (`reasoning.effort: "medium"`). Optional
  pure-REST fallback (`judge.engine: "audio-rest"`) uses `gpt-audio-1.5`.

There is **no OpenAI project webhook**, no per-number registration, and no Genesys outbound
campaign or notification relay.

## Quick checklist (give to the user once)

1. **Dedicated OpenAI API project** with organization billing enabled and a monthly project budget
   cap.
2. **Model access in the project's Limits tab:**
   - `gpt-live-1.1` (with **GPT-Live SIP calls** enabled for the project)
   - `gpt-realtime-2.1-mini` (Pass-1 unified judge + disk-cached barge-in fixtures)
   - `gpt-realtime-2.1` (Pass-2 escalation judge)
   - *(Optional)* `gpt-audio-1.5` — only required if you set `config.judge.engine` to `"audio-rest"`.
3. **Project API key** (`sk-proj-...` or service account key `sk-svcacct-...`; admin keys
   `sk-admin-...` are refused). Never paste the key into chat.

## Manual steps (once)

Guide the user through these steps. Never ask them to paste an API key into chat.

1. **Create a dedicated project.** Sign in at [platform.openai.com](https://platform.openai.com),
   pick the billing organization, and create a project for voice UATs (for example
   `"Genesys voice UAT"`). Separating the project isolates rate limits, spend caps, and key
   rotation.
2. **Verify billing and budget.** A typical 12-UAT `standard` round (36 calls × ~2.5 min average
   = ~90 active minutes) costs roughly **$5.90 USD** on OpenAI:
   - `gpt-live-1.1` caller ($0.05/min): ~$4.50
   - Arch D2 unified judge (~$0.038/call blended: ~$0.018 Pass 1 + ~20% Pass 2 escalation): ~$1.37
   - Disk-cached `gpt-realtime-2.1-mini` barge-in fixtures: <$0.02
   *(Scorecards compute actual spend from each call's billed `usage.live_seconds` and judge token
   usage. Genesys AVA Experience Units and BYOC Cloud fair-use minutes are billed separately by
   Genesys.)*
3. **Allow models in Project Settings → Limits.** Confirm `gpt-live-1.1` (and SIP outbound calling),
   `gpt-realtime-2.1-mini`, and `gpt-realtime-2.1` are enabled (`gpt-audio-1.5` too if using
   `audio-rest`).
4. **Create a project API key.** Under **API Keys**
   ([platform.openai.com/api-keys](https://platform.openai.com/api-keys)), click **Create new
   secret key** in that project with permissions **All** (or restricted permissions allowing the
   Live API, Realtime API, Chat Completions if using `audio-rest`, and Models listing).
5. **Store the key with the cross-platform setup helper.** Run `scripts/credentials-setup.js` —
   zero external dependencies, works natively on **macOS, Linux, and Windows**:

   ```bash
   node "<SkillDir>/scripts/credentials-setup.js"
   ```

   - Prompts for the API key with hidden TTY input (nothing echoes to the terminal or reaches the
     coding agent; optional `--project-id` / prompt only if you want `doctor` to cross-check
     project ownership).
   - Writes `~/.cursor/openai-realtime.json` atomically with strict owner-only permissions
     (`chmod 0600` on macOS/Linux; restricted user-only ACL on Windows).
   - Prints metadata only (file path, key presence, length, key prefix kind, permission status) —
     never the secret value.
   - **Secret managers / CI:** Skip the file entirely by passing `--openai-credentials env` and
     injecting `OPENAI_API_KEY` (plus optional `OPENAI_PROJECT_ID`) from your secret manager (for
     example `op run --env-file=.env.tpl -- node "<SkillDir>/scripts/voice-uat.js" doctor --openai-credentials env`).
6. **Verify with `doctor`.**

   ```bash
   node "<SkillDir>/scripts/voice-uat.js" doctor --slug <s>
   ```

   `doctor` verifies sibling skills (`deps`), Node.js 22+, credential file metadata, live API key
   validity (`GET /v1/models`), availability of `gpt-live-1.1`, `gpt-realtime-2.1-mini`, and
   `gpt-realtime-2.1` (plus `gpt-audio-1.5` when `judge.engine: "audio-rest"`), and the
   `config.openai.dial_in` block.
7. **Run surgical pre-flight probes (`smoke-check`).** After `dialin-setup --confirm-apply` passes
   `gc-check`, validate the live OpenAI ↔ Genesys features before running a full round:

   ```bash
   # Dry-run plan (default, $0): shows the 3 surgical 1-call probes and estimated cost
   node "<SkillDir>/scripts/voice-uat.js" smoke-check --slug <s> --dry-run

   # Live execution (only after user approval):
   node "<SkillDir>/scripts/voice-uat.js" smoke-check --slug <s> --live --probes stereo-content,dtmf,judge-calibration
   ```

   The three probes confirm in your org:
   - `stereo-content`: `store: true` → `GET /v1/live/sessions/{id}/content` returns aligned L/R
     stereo WAV (including fixture clips) as a backup to Genesys dual-channel trunk recordings.
   - `dtmf`: `transport.dtmf.send` over outbound SIP is detected by Genesys BYOC Cloud / Architect.
   - `judge-calibration`: Layer-0 audio prep (`pcmu` + silence trim + announcement clip) + Arch D2
     Pass-1/Pass-2 judge produces a valid `submit_unified_evaluation` verdict.

## Local tools and network

- **Node.js 22+** (built-in `fetch` and `WebSocket`). Works on **macOS, Linux, and Windows**.
  Zero external binaries required for audio decoding, μ-law encoding, silence trimming, or
  credentials storage.
- **Network:** Outbound HTTPS and WSS only to `api.openai.com` and your org's Genesys Cloud API
  domain (for example `api.mypurecloud.ie` / `api.mypurecloud.de`). No inbound ports, tunnels,
  proxies, or self-hosted SBCs. SIP/TLS and SRTP flow directly between OpenAI's SIP edges and
  Genesys BYOC Cloud.

## `openai-realtime.json`

Shape (also in `templates/openai.example.json`):

```json
{
  "description": "...",
  "openai": {
    "apiKey": "<YOUR_OPENAI_API_KEY>",
    "baseUrl": "https://api.openai.com",
    "projectId": null
  }
}
```

- Default path: `~/.cursor/openai-realtime.json` (on Windows `%USERPROFILE%\.cursor\openai-realtime.json`).
  Override with `--openai-config <path>` or `OPENAI_REALTIME_CONFIG_PATH`.
- Treat it as a secret file like `mcp.json`: never open, print, copy, or commit it. Keep
  `openai-realtime.json` and `openai-realtime.json.*` in `.gitignore` and `.cursorignore`.
- `teardown --remove-openai-config` deletes the file and any backups without reading them.

## Key rotation

| What | How | Then |
|---|---|---|
| API key | Create a new project key in the OpenAI dashboard, run `node scripts/credentials-setup.js` to overwrite `~/.cursor/openai-realtime.json`, and revoke the old key in the dashboard | `doctor --slug <s>` |
| SIP digest | Nothing to rotate — each dial-in call generates a fresh random digest pair (Genesys uses IP ACL with inbound digest off) | — |

Rotate immediately if an API key was ever pasted into chat, printed in logs, or committed to git.
