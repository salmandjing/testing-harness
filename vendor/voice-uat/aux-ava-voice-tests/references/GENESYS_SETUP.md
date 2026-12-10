# Genesys setup (OpenAI GPT-Live direct SIP dial-in)

Every Genesys Cloud object the voice UAT harness needs, in build order, delegating through the
org-pinned `gc-*` sibling skills. Reuse is the default: existing `"Voice UAT"` objects are reused
or repaired rather than duplicated, and validated by `gc-check`.

**No outbound campaign stack needed.** Because OpenAI `gpt-live-1.1` dials into Genesys over
direct outbound SIP (TLS 1.2 + SRTP), you need **only** the inbound side of a BYOC Cloud TLS
trunk, a fictional DID pool, a call route, the `"Voice UAT Evaluation"` schema, the AVA test copy,
and two UAT flows (bot flow + inbound flow). There is no campaign, contact list, call analysis
response set, wrap-up code, calls webhook, or notification relay.

Notation used below:

| Placeholder | Meaning |
|---|---|
| `<GV>` | `node "<SkillDir>/scripts/voice-uat.js"` |
| `<GT>`, `<GCR>`, `<GS>`, `<GA>`, `<GU>`, `<GQ>` | Script paths of `gc-telephony`, `gc-call-routing`, `gc-conversation-schemas`, `gc-architect`, `gc-user-management`, and `gc-quality` (for example `node "<SkillDir>/../gc-telephony/scripts/gc-telephony.js"`) |
| `<org flags>` | `--mcp-server "<entry>" --expect-org <orgId>` after org confirmation; add `--mcp-config <path>` when using a `gc-sdd-setup` repo-local `mcp.json` |
| `--slug <s>` | The AVA's lifecycle slug (add `--workspace <dir>` when not in the workspace root) |
| `<gen>` | `.ava-lifecycle/<s>/voice-uat/genesys` (rendered files) |

Every write runs as a dry run first. Add `--confirm-apply` (and any sibling confirmation flags
such as `--confirm-high-impact`) only after explicit user approval.

---

## 0. Org confirmation and permissions

```bash
<GV> harness-entries
<GV> whoami --mcp-server "<entry>"      # confirm org with user before any write
```

Record in `config.json`:

- `genesys.mcp_server`, `genesys.org_id`, `genesys.org_name` (and `mcp_config` if repo-local) so
  every CLI command and delegated sibling skill pins the confirmed org automatically;
- `genesys.site` (required when the org has multiple sites), `genesys.division`;
- `genesys.queue` (existing escalation queue, or `null` to announce `"Escalation reached."` without
  transferring) and `genesys.users` (optional observer list, recorded only);
- `genesys.evaluation_store.mode`: `"api"` (default, writes evaluation records directly via
  `gc-conversation-schemas` / API) or `"off"` (local round files only).

**Permissions.** Check the harness OAuth client's roles with `<GU> get-my-grants <org flags>`.
Beyond what `gc-telephony`, `gc-call-routing`, `gc-architect`, and `gc-conversation-schemas`
require for provisioning writes, running and enriching rounds requires:

| Permission | Why |
|---|---|
| `analytics:conversationDetail:view` | `gc-evidence` conversation correlation and media/MOS telemetry |
| `architect:flow:view` | `gc-check` inspects bot and inbound flows |
| `conversation:customAttributes:view` | `gc-check` and `round-persist --verify` |
| `conversation:customAttributes:edit` | `evaluation_store.mode: "api"` writes evaluation records |
| `recording:recording:view` | `gc-latency-enrich --download-recordings` fetches dual-channel trunk WAV |

If any permission is missing, propose adding it to the client's role with `gc-user-management`
(never widen a role shared with production integrations without explicit approval).

## 1. Genesys STA is NOT required (`$0` telemetry + audio)

Do **not** enable Genesys Speech and Text Analytics (STA) for Voice UAT calls (keep
`config.genesys.outbound_transcription: false` unless a stakeholder specifically wants STA
transcripts in the Genesys UI).

- **Authoritative text, turn timing, `NoInputCollection` re-prompts, and `toolCalls`** come
  directly from Genesys bot-flow `reportingturns` (**$0**).
- **Authoritative separated audio** comes from BYOC Cloud dual-channel trunk recording
  (`trunk_recording_enabled: true`, `trunk_recording_dualChannel: true`, **$0** extra analytics
  fee; BYOC Cloud fair-use minutes apply).

## 2. One-command provisioning (`dialin-setup`)

First publish the AVA test copy (section 3d) and copy the production inbound flow's TTS engine
and voice into `config.genesys.tts` (read with `<GA> flow-export`). Then run `dialin-setup`:

```bash
<GV> dialin-setup --slug <s>                  # dry run: plans all 7 steps + runs sibling dry runs
<GV> dialin-setup --slug <s> --confirm-apply  # after user approval: applies, saves IDs, runs gc-check
```

`dialin-setup` delegates every write to the owning org-pinned sibling skill (`--mcp-server` and
`--expect-org`), reuses what exists, repairs missing trunk properties without clobbering unrelated
allow-list IPs, saves each created ID to `config.json` immediately, resumes cleanly after any
interruption, and finishes with `gc-check`:

| Step | Owner skill | What it finds, repairs, or builds |
|---|---|---|
| `trunk` | `gc-telephony` | Shared TLS BYOC Cloud trunk `"Voice UAT - OpenAI dial-in"` (`termination-id`: `voiceuat<orgId prefix>`, OpenAI's 5 `/28` CIDR ranges on inbound ACL, inbound digest off, omit-plus off, conversation header on, dual-channel trunk recording on) |
| `inbound_host` | `dialin-setup` | Derives `<termination-id>.byoc.<region>.genesys.cloud:5061` (override with `--inbound-host` on `us-east-2` or EU sovereign cloud) and runs a non-blocking TLS probe |
| `did_pool` | `gc-telephony` | One-number DID pool for `config.openai.dial_in.number` (default `+44 20 7946 0120`; auto-picks next free up to `+44 20 7946 0129` if another suite already routes `0120`, strictly outside the caller-ID block `0110–0119`) |
| `evaluation_schema` | `gc-conversation-schemas` | `"Voice UAT Evaluation"` conversation schema (skipped if `evaluation_store.mode` is `"off"`) |
| `bot_flow` | `gc-architect` | Cloned production bot flow (recommended, preserving STT/barge-in parity) or template `uat-bot.yaml`, stamped with `created_by_skill: true` so `teardown` cleans it reliably |
| `inbound_flow` | `gc-architect` | Rendered `uat-inbound.yaml` (production TTS, optional start notice, bot call, escalation check, `"End of test."` failsafe + 2 s flush + disconnect) |
| `call_route` | `gc-call-routing` | `"Voice UAT - <AVA> dial-in"` mapping the dial-in DID to the inbound flow at all hours (no schedule group) |

Options: `--number +E164`, `--termination-id <label>`, `--inbound-host <fqdn>`, `--skip-validate`.

---

## 3. Manual recipes and asset details (when customising or repairing)

### 3a. BYOC Cloud inbound TLS trunk (`gc-telephony`)

OpenAI's five SIP source ranges (inbound ACL):
`13.79.45.80/28`, `20.204.17.112/28`, `23.98.140.64/28`, `40.67.149.176/28`, `40.83.204.240/28`.

To update an existing trunk's ACL, recording, or digest settings (note: `--allow-ip` replaces the
full list, so include any pre-existing entries):

```shell
<GT> sip-trunk-update --id <trunkBaseId> --allow-ip 13.79.45.80/28 --allow-ip 20.204.17.112/28 --allow-ip 23.98.140.64/28 --allow-ip 40.67.149.176/28 --allow-ip 40.83.204.240/28 --inbound-digest false --set "properties.trunk_sip_conversationHeader.value.instance=true" --set "properties.trunk_recording_enabled.value.instance=true" --set "properties.trunk_recording_dualChannel.value.instance=true" <org flags>
```

Dry-run first, then add `--confirm-apply --confirm-high-impact`. Inspect any reused trunk with
`<GT> trunk-doctor --trunk-base-id <id> <org flags>`.

- **Why inbound digest is off:** GPT-Live sends a fresh random digest pair per call; the BYOC
  Cloud inbound IP ACL (restricted to OpenAI's five `/28` ranges) is the access control.
- **Keep `"omit plus"` off** (`--omit-plus-called false --omit-plus-calling false`) so E.164
  caller IDs (`+44207946011x`) match `gc-evidence` cleanly.
- **Trunk recording properties:** Live on the external trunk base metabase
  (`external_sip_pcv_byoc_carrier.json`): `trunk_recording_enabled`,
  `trunk_recording_dualChannel`, and `trunk_recording_audioFormat` (`audio/PCMU`, `audio/PCMA`,
  `audio/L16`, or `audio/opus`). Inspect keys with
  `<GT> trunk-properties --profile byoc-carrier --search trunk_recording <org flags>`.
- **Recording lag after a round:** Trunk capture can lag `conversationEnd` by 1–4 minutes.
  `round-close` polls `recordingmetadata` in parallel (concurrency 6). If a recording still shows
  missing, check with `<GQ> conversation-check --conversation-id <uuid> <org flags>` (expect
  `mediaSubtype: Trunk`, `fileState: AVAILABLE`). QM retention policies (optional via `gc-quality`)
  are only for bounded retention/deletion; they are not required to capture trunk recordings.

### 3b. DID pool (`gc-telephony`)

```bash
<GT> create --resource did-pool --body <did-pool.json> <org flags>   # provider: PURE_CLOUD
```

Store the resulting ID in `config.genesys.call_route.did_pool_id` for inventory and auditability.
**Teardown note (consistent policy):** Because a DID pool can hold additional numbers outside this
suite, `teardown` **intentionally keeps DID pools** (`keepAlways`) and never deletes them
automatically. Once you have verified nothing else uses the pool, remove it explicitly via
`<GT> delete --resource did-pool --id <didPoolId> <org flags>` (or in Admin → Telephony → DID
Numbers).

### 3c. Evaluation schema (`gc-conversation-schemas`)

Required for `evaluation_store.mode: "api"`:

```bash
<GV> gc-render --slug <s> --what evaluation-schema
<GS> validate --file "<gen>/evaluation-schema.json" --online <org flags>
<GS> create --file "<gen>/evaluation-schema.json" <org flags>        # dry run, then --confirm-apply
<GS> get --schema "Voice UAT Evaluation" <org flags>                 # id -> config.genesys.evaluation_schema.id
```

The schema holds optional fields including calibrated metrics plus `openai_session_id`,
`vendor_call_id`, `judge_model`, `judge_escalated`, `judge_cost_usd`, and `trajectory_passed`
(40 fields total, within Genesys's 50-field schema limit). When upgrading an existing org schema,
add new optional fields with `gc-conversation-schemas update` (never remove fields used by older
records).

### 3d. AVA test copy and UAT flows (harness MCP + `gc-architect`)

- **AVA test copy (load-bearing for safe SDD loops):** Architect bot flows only run
  `ProductionReady` (`testOnly: false`) AVA versions. Creating `"<name> - Voice UAT"` via
  `create_ava` → `create_version` → `publish_version` (`testOnly: false`) isolates iterative
  critique/design/build loops from live customers. (`ava.mode: "direct"` is available only when
  explicitly auditing production read-only.) A save or publish error goes to
  `gc-ava-ui-save-errors`.
- **UAT bot flow (clone production whenever possible):** Cloning preserves exact production STT
  engine, barge-in sensitivity, and no-input timeouts:

  ```shell
  <GA> flow-clone --name "<production bot flow>" --type bot --new-name "Voice UAT - <AVA short name> Bot" --out "<gen>/uat-bot.yaml" <org flags>
  ```

  Repoint `callAgenticVirtualAgent` to the AVA test copy's name, set
  `config.genesys.bot_flow.source` to `"clone"`, and ensure
  `config.genesys.bot_flow.created_by_skill` is `true` (stamped automatically by `dialin-setup` so
  `teardown` removes the UAT clone cleanly). Otherwise `gc-render --what bot-flow` renders from
  `bot_settings`.
- **UAT inbound flow (`uat-inbound.yaml`):** Carries the production inbound flow's TTS voice
  (`config.genesys.tts`, because bot flows have no TTS setting), optional `outbound_greeting` /
  `initial_pause_ms`, the `callBotFlow` step, escalation isolation (`Flow.handoff`), and the short
  `"End of test."` failsafe + 2 s flush + immediate `disconnect` (stopping RTP to trigger fast
  hang-up in `LiveCallSession`):

  ```bash
  <GV> gc-render --slug <s> --what bot-flow,inbound-flow
  <GA> flow-lint --file "<gen>/uat-bot.yaml"
  <GA> flow-refs --file "<gen>/uat-bot.yaml" <org flags>
  <GA> flow-import --file "<gen>/uat-bot.yaml" --check-refs <org flags>   # then --confirm-apply --confirm-high-impact
  <GA> flow-status --name "<bot flow name>" --type bot <org flags>
  ```

  Repeat lint/refs/import/status for `<gen>/uat-inbound.yaml` (`--type inboundcall`). Re-render
  and re-import whenever `tts`, `bot_settings`, `outbound_greeting`, `queue`, or flow names change.

### 3e. Call route (`gc-call-routing`)

```shell
<GCR> who-routes --number +442079460120 <org flags>
<GCR> create-route --name "Voice UAT - <AVA> dial-in" --flow-id <inboundFlowId> --set-dnis +442079460120 <org flags>     # dry run, then --confirm-apply
```

Leave schedule group empty so UAT calls route at any hour. To repoint an existing route owned by
this suite, run `<GCR> route-number --number <number> --flow-id <inboundFlowId> --route-id <id> <org flags>`.

---

## 4. Validate (`gc-check`) and pre-flight probes (`smoke-check`)

```bash
<GV> gc-check --slug <s>
<GV> smoke-check --slug <s> --dry-run    # approve, then --live --probes stereo-content,dtmf,judge-calibration
```

`gc-check` must report `ready: true` before placing calls: it verifies the dial-in target, trunk
termination ID and 5 OpenAI ACL ranges, inbound digest off, dual-channel recording, published bot
and inbound flows, call route (number, flow, no schedule group), escalation queue, and evaluation
schema.

## 5. Per-round operations

```bash
<GV> round-plan --slug <s> --ava-version <v> --purpose iteration
<GV> run-round --slug <s> --round R01                                # background; wait for READY, then DONE
<GV> round-close --slug <s> --round R01 --confirm-apply              # evidence -> parallel recordings + Layer-0 -> Arch D2 judge -> lint -> scorecard -> triage prompt -> persist
# Host coding agent: 1 lightweight round-triage & SDD fix-routing pass over judge/*.json + scorecard.md
<GV> round-finish --slug <s> --round R01 --confirm-apply             # verify records (instant in api mode), render HTML report
```

Browse persisted records in Genesys via `gc-conversation-schemas`:

```bash
<GS> record-search --schema "Voice UAT Evaluation" --where "round_id=R01" <org flags>
<GS> record-get --conversation <conversationUuid> --record voice-uat-R01-<slot> <org flags>
```

## 6. Cleanup (`teardown`)

Keep the UAT assets between regression cycles unless the user asks to remove them. To clean up:

```bash
<GV> teardown --slug <s>[,<s2>]                                      # dry run: live object list in delete order
<GV> teardown --slug <s>[,<s2>] --confirm-delete [--remove-openai-config]
<GV> teardown --slug <s>[,<s2>] --verify
```

`teardown` inspects every asset live, deletes ONLY objects created by this skill (including cloned
UAT bot flows stamped `created_by_skill: true`) whose live name still starts with `"Voice UAT"`,
and delegates deletions to org-pinned sibling CLIs (`gc-call-routing` for call routes,
`gc-architect` for inbound/bot flows, `gc-telephony` for trunk bases, `gc-conversation-schemas`
for the evaluation schema).

It **never deletes**:

- AVAs (neither the production AVA nor the `"<name> - Voice UAT"` test copy),
- production flows, sites, queues, users, or reused assets,
- **DID pools (`config.genesys.call_route.did_pool_id`)** — always listed under `keepAlways`
  because a DID pool can carry other numbers; delete manually with
  `<GT> delete --resource did-pool --id <didPoolId> <org flags>` once nothing else uses it,
- historical evaluation records attached to past conversations, or local round files/reports.
