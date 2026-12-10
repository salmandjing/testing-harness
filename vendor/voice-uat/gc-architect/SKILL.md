---
name: gc-architect
compatibility: Requires Node.js 22 or newer and an AVA harness entry in Cursor MCP configuration with Genesys Cloud OAuth Client Credentials and AVA_HABITAT (one or several, one per org, chosen with --mcp-server; or --credentials env injected by a secret manager). The user confirms the org at the start of every conversation.
description: Manages Genesys Cloud Architect through the official Platform API - flows of every type (call, email, message, in-queue, outbound, secure call, voicemail, survey, bot, digital bot, common module, workflow, workitem), Archy YAML authoring, lint, bundling, import, publish, export, backup, clone, diff, versions, flow health, execution data, workflow inputs and outputs and the triggers that launch them, bot flow tests, Navigator bot flows (customer intents, short-term memory, routes to AVAs), data tables, prompts, schedules, emergency groups, IVRs, grammars, milestones, outcomes, dependencies and flow analytics. Use when the user asks to build, edit, publish, export, promote, test, troubleshoot or delete anything in Architect, or to build or change a Navigator or the workflow a trigger launches. Triggers themselves belong to gc-triggers. A new single-category en-US Navigator that only routes to published AVAs, Guides or bot flows is built by the AVA harness (ava-navigator) instead.
---

# Genesys Cloud Architect

Use the official Genesys Cloud Platform API only. Resolve the target org and OAuth
credentials at runtime from the AVA harness entry in `~/.cursor/mcp.json` (or from a
secret-manager-injected environment with `--credentials env`). Never display, copy, or
persist credentials or access tokens.

Resolve `<SkillDir>` as the directory containing this file. Run commands from the user's
active workspace; exports, backups, and scaffolds are written there.

## Start here: confirm the org (every conversation, before anything else)

Several orgs are usually reachable from this workstation: `~/.cursor/mcp.json` often holds
one AVA harness entry per org, with only one switched on in Cursor, and the on/off switch is
not stored in the file. So before any other command, read or write:

1. **Pick the entry.**
   - If `mcp.json` has a single harness entry, skip to step 2 without `--mcp-server`.
   - Otherwise, run `harness-entries` to list the entry names and regions. It prints no
     credentials and makes no API call.
   - Choose the entry whose MCP server is enabled in this chat: its tools are available to
     you under a name containing the entry name. If the user named an org, use that entry.
     If it is still unclear, ask with AskQuestion and offer the entry names.
2. **Connect.** Run `whoami --mcp-server "<entry name>"`.
3. **Ask the user.** Use AskQuestion with the `confirmation` text that `whoami` returns.
   Offer: "Yes, proceed with this org", "No, use another org" (then list the other entry
   names and repeat from step 2), and "Stop".
4. **Pin it.** Only after a "yes", add the flags from `whoami`'s `next` to **every** later
   command: `--mcp-server "<entry name>" --expect-org <orgId>`.

The CLI enforces this. Every command that calls Genesys Cloud, except `whoami`, refuses to
run without `--expect-org` and refuses a different org than the one named. Ask once per
conversation, and again whenever the user wants to switch orgs (for example to promote a
flow from a dev org to a prod org: each org is its own confirmed entry). Never guess an
entry, and never reuse an org ID confirmed in another conversation.

## Required reading

Before a mutation, read:

- [API_REFERENCE.md](references/API_REFERENCE.md): object model, flow types, resource map, quirks
- [FLOW_AUTHORING.md](references/FLOW_AUTHORING.md): Archy YAML lifecycle, references,
  substitutions, multi-file flows, cross-org promotion, troubleshooting import messages
- [SAFETY.md](references/SAFETY.md): confirmation contract, secret handling, refusals
- [ENDPOINTS.md](references/ENDPOINTS.md): every allowlisted operation, its safety class,
  permissions, and the command that reaches it

The bundled OpenAPI files are:

- `references/openapi/purecloud-platform-api-v2.json`: pinned official full definition
- `references/openapi/architect.openapi.json`: allowlisted Architect subset (266 operations:
  every operation under `/api/v2/flows` and `/api/v2/architect`, plus adjacent analytics,
  bot-session, worktype-rule, and speech operations and read-only dependency lookups,
  including customer intents and conversation schemas for Navigator, and the event and
  scheduled trigger listings)
- `references/openapi/metadata.json`: source, timestamp, hashes, counts, and drift

The upstream definition is not covered by an MIT license. See [NOTICE.md](NOTICE.md).

## What this skill touches

Architect flows run every customer interaction in the org. Mistakes here are live at once:

- **Publishing is immediate.** An Archy import, `flow-action --action publish`, or a revert
  changes what every new call, message, email, or workitem experiences on the next
  interaction. There is no staging slot.
- **Routing objects fan out.** A schedule, schedule group, emergency group, IVR (call
  route), data table, or prompt is shared by many flows; deleting or editing one changes all
  of them. Enabling an emergency group reroutes every number on its IVRs.
- **Flows are executable.** `flow-launch` runs a workflow for real (its data actions call
  real systems); `botflow-session` and `bot-test` run bot logic and its integrations.

## Operating rules

1. Confirm the org with the user first, and name the org in every plan you show. Every later
   command carries `--mcp-server "<entry name>" --expect-org <orgId>`; the examples below
   omit them for brevity.
2. Identify one exact object by immutable ID before changing it. A name match is discovery
   evidence, not mutation authorization. Flow names are unique per type, so a flow is
   identified by `--flow-id` or by `--name` plus `--type`.
3. Default to read-only or dry-run. A write needs the user's explicit request plus the
   confirmation flags the plan lists in `missingConfirmations`.
4. Author flows as Archy YAML: scaffold or export, edit, `flow-lint`, `flow-refs`, then
   `flow-import` (dry-run first). Do not hand-build flow configuration JSON.
5. Credentials never go into a flow. Data actions carry them through their integration. The
   linter refuses literal tokens, keys, passwords, and secret-named fields in flow YAML.
6. Back up before overwriting. `flow-import` exports the live flow first and refuses to
   overwrite without a backup unless `--no-backup` is given; `delete --resource flow` backs
   the flow up too. Keep backups in the workspace, not in chat.
7. Check consumers before deleting. `delete --resource flow` refuses while other objects
   (IVRs, queues, message recipients, other flows) consume the flow, unless
   `--allow-consumers` is given after the user has seen the list.
8. Never enumerate the org's whole Architect inventory into chat. Filter, cap pages, and
   show only the fields needed to disambiguate. Execution and instance data can hold
   customer data; summarize rather than paste.
9. Honor `Retry-After` on 429. Do not blindly retry validation, permission, or conflict
   errors; read the job or error messages.
10. Never use the user's real MCP configuration in offline tests.

## CLI

```shell
node "<SkillDir>/scripts/gc-architect.js" help
node "<SkillDir>/scripts/gc-architect.js" resources
node "<SkillDir>/scripts/gc-architect.js" flow-types
node "<SkillDir>/scripts/gc-architect.js" describe --resource datatable
node "<SkillDir>/scripts/gc-architect.js" harness-entries
node "<SkillDir>/scripts/gc-architect.js" whoami --mcp-server "<entry name>"
node "<SkillDir>/scripts/gc-architect.js" inventory --mcp-server "<entry name>" --expect-org "<orgId>"
```

All output is JSON. Read commands execute immediately. Write commands print a plan (target
org, method, path, body with secrets redacted, permissions, safety class, and
`missingConfirmations`) and do nothing until every required confirmation flag is present.
`--set path=value` sends a **string**; `--set path:=json` sends parsed JSON.

### Discover

```shell
node "<SkillDir>/scripts/gc-architect.js" flow-types --probe
node "<SkillDir>/scripts/gc-architect.js" list --resource flow --type inboundcall --name "Main"
node "<SkillDir>/scripts/gc-architect.js" flow-status --name "DO - Main Inbound" --type inboundcall
node "<SkillDir>/scripts/gc-architect.js" flow-lookup --ids "<id1>,<id2>"
node "<SkillDir>/scripts/gc-architect.js" lookup --kind queue --name "Support"
node "<SkillDir>/scripts/gc-architect.js" lookup --kind data-action --category "Genesys Cloud Data Actions" --name "Queue"
```

`lookup` covers every object a flow can reference (queues, users, groups, skills, languages,
wrap-up codes, utilization labels, integrations, data actions and drafts, scripts, DIDs,
email domains and routes, message recipients, SMS numbers, NLU domains, knowledge bases,
survey forms, greetings, worktypes, workbins, Lex/Dialogflow/Nuance bots, TTS/STT engines,
agentic virtual agents, guides, contact lists, campaigns, response library entries, intent
categories, customer intents, conversation schemas) and every Architect resource key.

### Author and publish a flow (Archy YAML)

```shell
node "<SkillDir>/scripts/gc-architect.js" flow-scaffold --list
node "<SkillDir>/scripts/gc-architect.js" flow-scaffold --type inboundcall --name "DO - Main Inbound" --out flows/main.yaml --sub queueName="DO - Support Queue"
node "<SkillDir>/scripts/gc-architect.js" flow-lint --file flows/main.yaml --name-prefix "DO - "
node "<SkillDir>/scripts/gc-architect.js" flow-refs --file flows/main.yaml
node "<SkillDir>/scripts/gc-architect.js" flow-import --file flows/main.yaml --check-refs
node "<SkillDir>/scripts/gc-architect.js" flow-import --file flows/main.yaml --check-refs --confirm-apply --confirm-high-impact
```

The import dry-run shows whether the flow is created or updated, the structural diff against
the live version, missing references, the backup that will be written, and lint results.
Applying uploads the YAML to the server-side Archy job, polls it, and verifies the new
published version. Archy imports always publish. On failure, `job.messages` carries Archy's
path and reason; the previous published version stays live.

**Languages and speech defaults.** Unless the user names other languages, engines or
voices, every flow is en-us. Inbound call flows use TTS engine "Elevenlabs v4 turbo" with
voice "B - Receptionist & Customer Service". Bot flows keep the platform default STT. When
the user does name a language, TTS engine and voice, or STT engine, use it:

```shell
node "<SkillDir>/scripts/gc-architect.js" flow-scaffold --type inboundcall --name "DO - Main Inbound" --out flows/main.yaml --language en-gb,es-es --tts "en-gb=<engine>|<voice>" --tts "es-es=<engine>|<voice>"
node "<SkillDir>/scripts/gc-architect.js" flow-scaffold --type bot --name "DO - Bot" --out flows/bot.yaml --language es-es --stt-engine "<engine>"
```

Scaffold with the org flags so the choices are checked. If the default voice is missing,
the scaffold falls back to the platform default TTS and reports `speech.fallbacks`. If
a choice the user gave is missing, the scaffold refuses and lists the available names in
`problems.speech`; ask the user, never substitute silently. Without the org flags, run
`flow-refs`, which checks TTS engines, voices, and STT engines. Edits to hand-written or
exported flows follow the same rules. FLOW_AUTHORING.md (Languages, TTS and STT) has the
YAML layout and every flag.

Templates exist for 15 flow types (`flow-scaffold --list`). Their `evidence` says how the
layout is known: `export` (copied from real exports, or imported, published, and exported
back), `published` (Genesys-published examples), or `convention` (Archy naming, not yet
observed; the linter warns). Only `workitem` is still `convention`. Speech, email
send, voice, business process, and voice survey flows are created in Architect; manage them
with export, edit, and import or with the lifecycle commands.

Multi-file flows using Archy `ref` / `refArray` includes are bundled locally: pass the main
file to `flow-lint` / `flow-refs` / `flow-import`, or write the bundle with `flow-resolve`.
Includes are read only from the main file's folder (or `--include-root`). Substitution
tokens (`{{name}}`) are filled from `--sub name=value` and `--sub-file values.json`.

### Agent scripts and screen pop

Whenever human agents need a custom script (gc-scripts) with data from the flow, the
inbound flow must run **Set Screen Pop** before **Transfer to ACD**. A queue's default
script alone shows the script with empty inputs. Build it in from the start:

```shell
node "<SkillDir>/scripts/gc-architect.js" flow-scaffold --type inboundcall --name "DO - Main Inbound" --out flows/main.yaml --sub queueName="DO - Support Queue" --screen-pop-script "DO - Agent Desktop" --screen-pop-input customer_name=Call.CallingAddressName --screen-pop-input case_ref=Flow.case_ref
node "<SkillDir>/scripts/gc-architect.js" flow-lint --file flows/main.yaml --require-screen-pop --screen-pop-script "DO - Agent Desktop"
node "<SkillDir>/scripts/gc-architect.js" flow-refs --file flows/main.yaml
```

- `--screen-pop-script` with the org flags reads the script's **published** inputs and
  inserts Set Screen Pop before the template's transfer; inputs without
  `--screen-pop-input` are written as `noValue`. It refuses unpublished scripts and
  templates with no transfer.
- `flow-lint --require-screen-pop` makes `screenpop.missing` and
  `screenpop.not-before-transfer` errors; `screenpop.after-transfer` and
  `screenpop.script-mismatch` are always errors.
- `flow-refs` checks the popped script exists, is published, has the Inbound feature on,
  and that every input name and type matches (`found-misconfigured` otherwise).
- For an existing flow, `gc-scripts screenpop-snippet --script-id <id>` writes the YAML
  block to paste. After a test call, `gc-scripts verify-pop` proves the script reached the
  agent leg. Tell the user agents see it in the Agent Workspace **Script** panel, which
  may need opening from the toolbar and pinning. FLOW_AUTHORING.md has the YAML layout.

### Navigator (beta): customer intents, Agentic Ask for Intent, short-term memory

Navigator makes a bot flow the agentic front door: Agentic Ask for Intent classifies the
customer's reason against intents linked from the org's customer intents, branches per
intent (for example to an agentic virtual agent), and short-term memory keeps a conversation
schema record up to date. Both generators read the org and write local files only.

**Harness or this skill.** The AVA harness 1.7.0 (ava-navigator skill: `preview_navigator`,
`build_navigator`) builds a **new** en-US Navigator with one category whose intents route
only to published agentic virtual agents, Guides or voice bot flows, plus its inbound call
flow, creates the missing intents, attaches the memory schema, and can bind schema fields to
agent properties. Hand that case to it. Use this skill when the Navigator needs a queue
transfer or screen pop, an `exit:` route for the calling flow, re-entry (gate or Agentic
Anything Else), several categories, another language, its own wording, YAML to review and
promote between orgs, or a change to an existing Navigator (the harness only creates new
flows). Evaluation, tuning, `flow-refs` and the voice checklist work on flows from either.

```shell
node "<SkillDir>/scripts/gc-architect.js" navigator-preflight --memory-schema "DO - Navigator Memory"
node "<SkillDir>/scripts/gc-architect.js" lookup --kind intent-category --name "Network"
node "<SkillDir>/scripts/gc-architect.js" lookup --kind customer-intent --category "<categoryId>"
node "<SkillDir>/scripts/gc-architect.js" lookup --kind conversation-schema --name "Memory"
node "<SkillDir>/scripts/gc-architect.js" navigator-scaffold --name "DO - Navigator" --out flows/navigator.yaml --intent-category "PG - Network types" --memory-schema "DO - Navigator Memory" --memory-read Flow.Memory --route "Wifi networks=HelloWorld_AVA" --route "Wired networks=queue:DO - Network Support" --route "Fibre=exit:fibre" --name-prefix "DO - "
node "<SkillDir>/scripts/gc-architect.js" navigator-intents --file exports/navigator.yaml --out flows/navigator.yaml
node "<SkillDir>/scripts/gc-architect.js" navigator-intents --out snippet.yaml --intent-category "Wave Coffee"
node "<SkillDir>/scripts/gc-architect.js" navigator-voice-checklist --file flows/navigator.yaml --out eval/calls.md
```

- `navigator-preflight` (read-only) shows what this client can read, the taxonomy size, and
  which permissions each Navigator step lacks. Navigator enrolment is not visible through the
  API: only an import tells.
- Select with `--intent-category` (all its intents), `--intent` (itself plus its category),
  or `--all-categories`; names or IDs, repeatable.
- **Routes**, one per intent: `<agent>` or `ava:<agent>` calls a published agentic virtual
  agent; `queue:<queue>` transfers to the queue (`--transfer-message`), then disconnects, and
  speaks `--transfer-failure-message` when the transfer fails (`--screen-pop-script` pops a
  script first); `exit:<code>` sets the output `Flow.NavigatorRoute` and exits, so the
  inbound call flow (which calls the bot with Call Bot Flow) routes on it (the fallback sets
  `fallback`). All three route kinds, with a screen pop, imported, published and exported
  back unchanged on 2026-10-29.
- `navigator-intents --file` re-syncs a flow by org ID. With no selection it refreshes the
  intents the flow links; local IDs, order and branch actions are kept, and dropping a branch
  that has actions needs `--allow-drop`. Runtime descriptions tuned in the flow survive a
  re-sync (`--reset-descriptions` takes the org text); intents have no keyword or DTMF
  setting, so the description is the tuning lever.
- `navigator-voice-checklist` (offline) writes the voice test calls: one per route, then
  disambiguation, out of scope, silence, noise, barge-in, re-entry, failed transfers, screen
  pops and each language. Text sessions cannot test these.
- **Layout: Agentic Anything Else (default, verified 2026-11-11).** `navigator-scaffold`
  writes a greeting Communicate (a statement: Ask for Intent asks its own question), then
  one Agentic Anything Else whose loop holds the flow's only Agentic Ask for Intent and a
  served-need counter, then the goodbye. One loop serves every need in the call with no
  intent-specific logic, so new intents need only a classifier entry and a branch.
  - **Built-in wording.** The loop asks its own "Is there anything else I can help you with
    today?", so `--anything-else` and a closing Communicate are not used.
  - **Answers.** "Yes, <request>" routes straight away. A bare "yes" gets "What can I help
    you with?". "No" leaves the loop, and the goodbye plays.
  - **Silence and nonsense.** Navigator reprompts in wording built from the category
    description. On silence number `noInputsMax` + 1 the fallback task runs, and it says the
    goodbye once a need was served.
  - **Limits must be enabled.** The inner Ask for Intent needs `maxNoInputs` and
    `maxNoMatches` enabled and pointing to the fallback task. Otherwise the fallback's Exit
    Bot Flow is ignored there and the caller is stuck (`navigator.anything-else-limits`).
  - **What agents must do.** Close with a statement and never ask "anything else?" (the
    loop does). On thanks, call `end_conversation` silently (UserExit message `" "`).
    Read context from short-term memory instead of re-asking, and write back through End
    Context any field they had to ask for.
  - **System context must be on.** `settingsBotFlow.enableSystemContext: { lit: true }` (Bot
    Flow Settings → Enable System Context) passes the classified intent and the caller's last
    5 turns to the agents and Guides the flow calls. It is off by default and omitted from
    exports while off, so check it on every existing Navigator: without it an agent hears
    nothing said before it joined, and a detail Navigator missed in memory is lost (seen
    live 2026-11-16: the card agent asked for an account reference the caller had given).
    `navigator-scaffold` sets it; the linter warns `navigator.system-context-off`. The AVA
    test API does not send system context, so verify it on real calls.
  - **Known limitation.** A request said inside an agent is not carried over, so the caller
    repeats it at the loop's question, where it routes at once.
  - **Category descriptions.** When `partialCategories` is reported (the flow routes only
    some of a category's intents), rewrite those category descriptions in the flow so the
    reprompts offer only what it handles.
  - **The gate.** `--reentry gate` (a yes/no task, verified 2026-10-15) is for orgs where
    Agentic Anything Else does not publish (one failed on 2026-10-15). With a captured
    `next_need` switch, it is also for flows where a request said inside an agent must route
    without being repeated.
  - Never loop straight back to the Ask for Intent. FLOW_AUTHORING.md, "Agentic Anything
    Else", has the YAML, the runtime behaviour, the agent contract and the test list.
- The linter enforces the layout. Errors: more than one Ask for Intent; tasks without a
  terminating action; `endTask` without a declared output path; task error handling in bot
  flows; and the Archy 2.44.0 rules (classic Ask for Intent in Navigator mode, Navigator
  actions without Navigator mode, more than one Agentic Anything Else). Warnings: no
  greeting, unhandled `failure` or `timeout`, direct loops, Agentic Anything Else issues
  (no Ask for Intent or a terminating action in the loop, disabled limits on the inner Ask
  for Intent, a closing question), languages other than `en-us` (the server decides at
  import), anything that re-engages after a Transfer to ACD, and agent or Guide calls with
  system context off (`navigator.system-context-off`).
- **Short-term memory rules.** Every schema attribute must be Optional; types must match what
  the agents write; one record per session, and the latest write wins. Navigator locks the
  schema version at publish, so republish after schema changes. Failed reads and writes never
  stop the conversation, so agents re-ask for missing details. An agent reads a field through
  an input property (Start Context) and writes one through an output property (End Context):
  a `CustomConversationAttributes` target in its version definition, which the AVA harness
  sets (`build_navigator` with `cca_binding`, or by hand after publish). Only string, boolean,
  integer and number fields bind, never from a schema with a required field; check with
  gc-conversation-schemas `validate --ava-binding`. Flow variables remain the other way.
- **No intent for a request for a person.** Navigator handles it before classification and
  exits the bot flow, so the calling flow routes it. The linter's description summary flags
  such intents (`navigator.person-request`).
- **Never trust memory for decisions.** Navigator fills it from what the customer says, so
  never skip authentication, grant access or raise priority on a memory attribute, and keep
  secrets out of the schema. `flow-refs` lists attributes that look like such facts
  (`memoryRisks`).
- **Memory ends with the conversation.** A short-term memory record belongs to one
  conversation (Archy 2.44.0: the Record ID is "a unique ID within a conversation"), so the
  next call starts with an empty record whatever the Record ID expression. Data a later
  conversation needs must live outside it, for example on the customer's External Contact or
  in a data table, and be read by the flow when that conversation starts.
- Before launch, test direct routing, disambiguation, fallback, and re-entry: yes plus a new
  request, bare yes, no, silence after a served need and before one (`"[NoInput]"` steps in
  `botflow-session`; the timeout itself on voice), a person request inside an agent. Run
  sessions one at a time: parallel ones draw throttling and `Error` exits. Keep
  authentication and PCI data in the surfaces, not in Navigator. FLOW_AUTHORING.md
  (Navigator) has the full best-practice list.
- `flow-refs` checks the memory schema (missing or disabled, Required attributes, the version
  that publishing locks, `memoryRisks`), the linked intents and categories by ID (renames are
  reported as `drift`, changed org descriptions as `descriptionDrift`), the called agentic
  virtual agents, and Call Guide targets (both must be published).
- **Navigator and the memory binding work in bot flows only.** Archy refuses both in digital
  bot flows (verified 2026-10-14); the linter flags them and the generators refuse
  `digitalbot`. A digital bot can still read a memory record with Get Conversation Attribute.
- This skill only reads schemas and the taxonomy. Create and change schemas with
  gc-conversation-schemas (the harness never creates one) and the taxonomy with
  gc-customer-intents, whose `validate --navigator` applies the harness rules (80 to 500
  character descriptions, names up to 80, reserved names, distinct descriptions within a
  category, at most 100 nodes). The harness only adds missing intents; it never updates,
  moves or removes one.

Measure Navigator (intent accuracy, disambiguation, out-of-scope handling, consistency,
latency) with synthetic test sets on an evaluation copy whose branches only record the
outcome and exit:

```shell
node "<SkillDir>/scripts/gc-architect.js" navigator-eval-flow --file exports/navigator.yaml --out flows/navigator-eval.yaml
node "<SkillDir>/scripts/gc-architect.js" flow-import --file flows/navigator-eval.yaml --confirm-apply --confirm-high-impact
node "<SkillDir>/scripts/gc-architect.js" navigator-testset --file flows/navigator-eval.yaml --out eval/set.json
node "<SkillDir>/scripts/gc-architect.js" navigator-testset --file flows/navigator-eval.yaml --test-set eval/set.json
node "<SkillDir>/scripts/gc-architect.js" navigator-eval --name "DO - Navigator (eval)" --type bot --flow-file flows/navigator-eval.yaml --test-set eval/set.json --report eval/report.md --confirm-apply --confirm-high-impact
node "<SkillDir>/scripts/gc-architect.js" navigator-eval-report --results-file eval/results.json --test-set eval/set.json --report eval/report.md --force
node "<SkillDir>/scripts/gc-architect.js" navigator-tune --results-file eval/results.json --out eval/tune.md --taxonomy eval/taxonomy.export.json --desired-out eval/tune.subset.json
node "<SkillDir>/scripts/gc-architect.js" navigator-eval-report --results-file eval/results-2.json --baseline eval/results.json --report eval/compare.md
```

Navigator throttles bursts by answering `failure` instantly, and sometimes ends a session on
an `Error` exit; sessions are paced (`--pace-ms`, default 6000, never lower) and both are
retried. If the result shows `throttling.suspected`, rerun the affected cases with
`--pace-ms 10000` before reporting any figures.

- **Tune loop.** `navigator-tune` (offline) turns the failed runs into a worksheet:
  confused intent pairs with both descriptions, missed intents, routed out-of-scope requests,
  re-entry divergences, weak intents. Change one description, make and import a new copy,
  rerun the same set, and compare with `--baseline` (before, after, intents that moved, cases
  that improved or regressed). For org descriptions, `--taxonomy <gc-customer-intents export>
  --desired-out` writes only the intents to tune as a desired-state file for gc-customer-intents
  `plan` and `apply`. Never plan it with `--prune`, which would delete the rest of the taxonomy.
  Then re-sync with `navigator-intents --reset-descriptions` if the flow had tuned ones.
- **Re-entry.** `navigator-eval-flow --multi-turn` records every classification and
  anything-else answer instead of exiting, and `navigator-testset --multi-turn` adds
  `expect.sequence` starters (yes, no, silence, "yes" with the next request). Pass the
  multi-turn copy as `--flow-file`. Silence takes `noInputsMax` + 1 NoInput events.
  - **Agentic Anything Else** (verified live 2026-11-11). Leaving the loop records "no",
    and the recognition failure task records "silence". A "yes" is not a step, since the
    request said with it routes.
  - **The gate** (verified 2026-10-29). The request said with "yes" is dropped and
    Navigator asks again, so that starter repeats it.
- **One language per test set**, one set per language the flow supports. Results name the
  org, region and language.

Test utterances are synthetic, never real customer text. Report the pass rate, per-intent
precision and recall, the disambiguation figures, inconsistent cases, and the failed cases
(from the report, not the whole results file).

FLOW_AUTHORING.md (Navigator) has the YAML layout, the verified rules, and the lint rules.

### Export, back up, clone, diff, promote

```shell
node "<SkillDir>/scripts/gc-architect.js" flow-export --name "DO - Main Inbound" --type inboundcall --out-dir exports
node "<SkillDir>/scripts/gc-architect.js" flow-export --flow-id "<id>" --export-type flowinfospec --out exports/main.flowinfospec.json
node "<SkillDir>/scripts/gc-architect.js" flow-validate --flow-id "<id>"
node "<SkillDir>/scripts/gc-architect.js" architect-capabilities --language en-us
node "<SkillDir>/scripts/gc-architect.js" flow-backup --all-types --out-dir backups --name-prefix "DO - "
node "<SkillDir>/scripts/gc-architect.js" flow-clone --name "DO - Main Inbound" --type inboundcall --new-name "DO - Main Inbound Copy" --out flows/copy.yaml
node "<SkillDir>/scripts/gc-architect.js" flow-diff --file flows/main.yaml --name "DO - Main Inbound" --type inboundcall
```

To promote between orgs: export from the source org, replace org-specific names with
`{{tokens}}`, then `flow-refs` and `flow-import` against the target org's own confirmed
entry (`--mcp-server "<target entry>" --expect-org <targetOrgId>`), with a `--sub-file`
per org. `--create-stubs` lets Archy create placeholder flows for missing flow references.

### Lifecycle, configuration, diagnostics

```shell
node "<SkillDir>/scripts/gc-architect.js" flow-action --action unlock --flow-id "<id>" --confirm-apply --confirm-high-impact
node "<SkillDir>/scripts/gc-architect.js" flow-action --action revert --flow-id "<id>" --confirm-apply --confirm-delete --confirm-high-impact
node "<SkillDir>/scripts/gc-architect.js" list --resource flow-version --flow-id "<id>"
node "<SkillDir>/scripts/gc-architect.js" flow-history --flow-id "<id>"
node "<SkillDir>/scripts/gc-architect.js" flow-configuration --flow-id "<id>" --out flow-config.json
node "<SkillDir>/scripts/gc-architect.js" flow-health --flow-id "<id>" --version-id "<v>"
node "<SkillDir>/scripts/gc-architect.js" flow-dependencies --flow-id "<id>" --direction both
node "<SkillDir>/scripts/gc-architect.js" flow-instances --flow-id "<id>" --since 2026-10-01T00:00:00Z --errors-only
node "<SkillDir>/scripts/gc-architect.js" flow-instance --instance-id "<id>"
node "<SkillDir>/scripts/gc-architect.js" loglevels --characteristics
```

`flow-action` covers checkout, checkin, unlock, revert, publish, and deactivate. Revert
discards the saved draft. `flow-health` reports NLU health for bot flows.
`flow-instances` and `flow-instances-job` read execution data, which must be enabled
(`execution-data-setting`) and log levels raised (`flow-loglevel`, `loglevel-default`).

### Workflows started by triggers

**Split with gc-triggers.** gc-triggers owns triggers: the topic catalogue, deciding whether
a use case is possible, event and scheduled trigger create/update/delete, enable/disable, and
the trigger test endpoints. This skill owns the workflow they launch: its YAML, its inputs and
outputs, publishing, deactivation and deletion. Each skill reads the other's objects but never
writes them. This subset forbids every trigger write and test operation, and gc-triggers
forbids every flow write. The handover is an input contract file (`required`, `available`,
`reserved`; see `examples/workflow-input-contract.json`) that gc-triggers writes for a
topic and data format.

```shell
node "<SkillDir>/scripts/gc-architect.js" flow-scaffold --type workflow --name "DO - Conversation End Reader" --out flows/reader.yaml --input-contract contract.json --json-field "conversationId=Flow.conversation_id"
node "<SkillDir>/scripts/gc-architect.js" flow-lint --file flows/reader.yaml --input-contract contract.json
node "<SkillDir>/scripts/gc-architect.js" flow-import --file flows/reader.yaml --confirm-apply --confirm-high-impact
node "<SkillDir>/scripts/gc-architect.js" flow-io --name "DO - Conversation End Reader" --type workflow --input-contract contract.json
```

- Data format `Json` sends the whole event to `Flow.jsonData`, which must be a JSON input.
  `TopLevelPrimitives` sends each top-level string, number or boolean to the input with
  the same case-sensitive name (`--input-var conversationId:string`). A non-input variable
  with an event field's name stops the workflow. The trigger needs it published and active.
- `--json-field <path>=Flow.<var>[:type]` writes the Update Data statements that read the
  event (`ToString(GetJsonObjectProperty(Flow.jsonData, "conversationId"))`).
  `--input-var` / `--output-var name:type` declare other inputs and outputs. Declarations
  replace the template logic with one state that ends the workflow.
- `flow-io` shows the published inputs and outputs and the triggers that launch the
  workflow. `flow-dependencies` lists them too, because dependency tracking has no trigger
  type.
- Deleting (single or batch) or deactivating a workflow that triggers target is refused.
  So is an import that removes or retypes their inputs, and any of these when the trigger
  listing cannot be read. Show the user `problems.triggers` and re-point the triggers with
  gc-triggers. Pass `--allow-consumers` only after the user agrees.
- FLOW_AUTHORING.md (Workflow inputs and triggers) has the verified YAML, the variable
  types, and the lint rules.

### Workflows and bots

```shell
node "<SkillDir>/scripts/gc-architect.js" flow-launch --name "DO - Order Lookup" --type workflow --input-file "<SkillDir>/examples/flow-launch-input.json" --wait-seconds 60 --confirm-apply --confirm-high-impact
node "<SkillDir>/scripts/gc-architect.js" botflow-session --name "DO - Digital Bot" --type digitalbot --say "track my order" --say "yes" --confirm-apply --confirm-high-impact
node "<SkillDir>/scripts/gc-architect.js" bot-test --body bot-test.json --confirm-apply --confirm-high-impact
```

`flow-launch` checks input names against the published input schema (they are
case-sensitive `Flow.<name>` variables) and refuses unknown names with a `didYouMean`.

### Configuration resources

```shell
node "<SkillDir>/scripts/gc-architect.js" create --resource schedule --body "<SkillDir>/examples/schedule.json" --confirm-apply
node "<SkillDir>/scripts/gc-architect.js" update --resource schedule-group --id "<id>" --set "timeZone=Europe/Istanbul" --confirm-apply --confirm-high-impact
node "<SkillDir>/scripts/gc-architect.js" create --resource ivr --body "<SkillDir>/examples/ivr.json" --confirm-apply --confirm-high-impact
node "<SkillDir>/scripts/gc-architect.js" create --resource datatable --body "<SkillDir>/examples/datatable-create.json" --confirm-apply
node "<SkillDir>/scripts/gc-architect.js" datatable-import --datatable-id "<id>" --file rows.csv --mode append --confirm-apply
node "<SkillDir>/scripts/gc-architect.js" datatable-export --datatable-id "<id>" --out rows.csv
node "<SkillDir>/scripts/gc-architect.js" create --resource prompt --body "<SkillDir>/examples/prompt.json" --confirm-apply
node "<SkillDir>/scripts/gc-architect.js" prompt-audio-upload --prompt-id "<id>" --language en-us --file welcome.wav --confirm-apply
node "<SkillDir>/scripts/gc-architect.js" grammar-file-upload --grammar-id "<id>" --language en-us --mode dtmf --file digits.grxml --confirm-apply --confirm-high-impact
node "<SkillDir>/scripts/gc-architect.js" create --resource worktype-rule-onattributechange --worktype-id "<id>" --body "<SkillDir>/examples/worktype-rule-onattributechange.json" --confirm-apply --confirm-high-impact
```

Resources update in **put** mode (the live record is read, projected onto the request schema,
merged, and sent back whole; versioned objects carry their `version`) or **patch** mode, as
`describe` shows. The plan shows the exact `changes`; after applying, the read-back reports
`unappliedChanges`. Prompt names allow only letters, digits, and underscores, so a
`DO - ` naming convention becomes `DO_` for prompts.

### Dependency tracking and analytics

```shell
node "<SkillDir>/scripts/gc-architect.js" dependency-search --name "DO - Support Queue" --object-type QUEUE
node "<SkillDir>/scripts/gc-architect.js" dependency-consumers --id "<queueId>" --object-type QUEUE
node "<SkillDir>/scripts/gc-architect.js" dependency-build
node "<SkillDir>/scripts/gc-architect.js" flow-analytics --kind flow-aggregates --interval "2026-10-01T00:00:00Z/2026-10-08T00:00:00Z" --flow-id "<id>" --metrics nFlow,nFlowOutcome,tFlow
node "<SkillDir>/scripts/gc-architect.js" botflow-reporting --flow-id "<id>" --kind sessions --interval "2026-10-01T00:00:00Z/2026-10-08T00:00:00Z"
```

`dependency-build --rebuild` restarts the org-wide dependency index (high-impact; it takes a
while and results are partial until it finishes).

### Generic allowlisted operation

```shell
node "<SkillDir>/scripts/gc-architect.js" invoke --operation-id "<operationId>" --path "flowId=<uuid>" --query "pageSize=25" --body "request.json"
```

`invoke` runs any operation in the subset with the same validation, confirmation gates, and
secret guard as the named commands. It does not merge; a `PUT` body sent through `invoke`
replaces the record exactly as supplied. It refuses `postFlowsJobs` (use `flow-import`).
Find operation IDs in [ENDPOINTS.md](references/ENDPOINTS.md).

## OpenAPI maintenance

Refresh only when the user explicitly asks to update the bundled definition:

```shell
node "<SkillDir>/scripts/refresh-openapi.js" --confirm-refresh
node "<SkillDir>/scripts/generate-endpoints.js"
node "<SkillDir>/tests/run-tests.js"
```

The refresh downloads the official definition, checks every allowlisted operation still
exists and is not deprecated, re-asserts key permissions, detects new or newly deprecated
operations under the Architect path roots, and atomically replaces the three artifacts. It
refuses when upstream added an Architect operation that is not classified; classify its
safety in `scripts/lib/openapi-operations.js`, add it to the allowlist or the exclusions in
`scripts/refresh-openapi.js`, map it to a command, and regenerate ENDPOINTS.md. The test
suite fails while any allowlisted operation has no command. `rebuild-subset.js` regenerates
the subset from the pinned file without downloading. Neither reads MCP configuration.
Navigator is a beta, so every refresh also records its public endpoints (`navigatorWatch` in
`metadata.json`) and prints what was added, removed or deprecated since the last one; when
anything changed, recheck the Navigator commands and FLOW_AUTHORING.md (Navigator).

## Completion report

After a read, report the org, region, operation, result count, and any truncation.
After a mutation, report:

- the org, the exact operation, and the immutable target ID;
- for an import: created or updated, the new published version, the backup path, and the
  Archy message counts (errors and warnings by text, never by pasting whole job payloads);
- the `changes` list (secrets appear as `[REDACTED]`), not a prose summary of it;
- for Navigator flows: the linked categories and intents, the memory schema and record ID,
  the routes (agents, queues, exit codes), and any taxonomy `drift`, `descriptionDrift`,
  `memoryRisks` or `droppedBranches`;
- for workflows: the inputs and outputs, `workflowInputs` changes, and the triggers that
  launch it (by name and ID);
- the verification result (`unappliedChanges`, `deleted`, job status);
- the sanitized Genesys correlation ID on failure.

Never paste access tokens, OAuth client values, signed upload or download URLs, customer
data from execution records, or unbounded inventories into chat.
