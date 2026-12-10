---
name: gc-conversation-schemas
compatibility: Requires Node.js 22 or newer and an AVA harness entry in Cursor MCP configuration with Genesys Cloud OAuth Client Credentials and AVA_HABITAT (one or several, one per org, chosen with --mcp-server; or --credentials env injected by a secret manager). The user confirms the org at the start of every conversation.
description: Manages Genesys Cloud conversation schemas (conversation custom attribute schemas), the typed records that Navigator short-term memory, AVA input and output properties, guide variables, Architect conversation attribute actions and schema-typed flow variables bind to, through the official Platform API. Covers list, get, versions, diffs, core types, limits, create, update, add fields, enable, disable, export, apply, usage and stale consumers to republish, schema search and delete, offline scaffold, validate and diff, per-conversation records (list, get, put, patch, delete, values masked) with full record search, and analytics extraction file metadata. Use when the user asks to design, create, inspect, change, version, find the consumers of, retire or delete a conversation schema or Navigator short-term memory schema, or to read, write or search conversation custom attribute records.
---

# Genesys Cloud conversation schemas

Use the official Genesys Cloud Platform API only. Resolve the target org and OAuth
credentials at runtime from the AVA harness entry in `~/.cursor/mcp.json` (or from a
secret-manager-injected environment with `--credentials env`). Never display, copy, or
persist credentials or access tokens.

Resolve `<SkillDir>` as the directory containing this file. Run commands from the user's
active workspace; exports and scaffolds are written there.

## Start here: confirm the org (every conversation, before anything else)

1. **Pick the entry.** If `mcp.json` has several AVA harness entries, run `harness-entries`
   (names and regions only, no API call) and choose the entry whose MCP server is enabled in
   this chat, or the one the user named. If it is still unclear, ask with AskQuestion.
2. **Connect.** Run `whoami --mcp-server "<entry name>"`.
3. **Ask the user.** Show the org name, ID and region with AskQuestion: "Yes, proceed with
   this org", "No, use another org", "Stop".
4. **Pin it.** After a "yes", add `--mcp-server "<entry name>" --expect-org <orgId>` to
   **every** later command. The examples below omit them for brevity.

Every command that calls Genesys Cloud, except `whoami`, refuses to run without
`--expect-org` and refuses a different org. Never reuse an org ID confirmed in another
conversation.

## Required reading

- [SCHEMA_AUTHORING.md](references/SCHEMA_AUTHORING.md): the dialect, core types, limits,
  which changes Genesys accepts on a live schema, and how a bot flow binds a schema for
  Navigator short-term memory. Read it before creating or changing a schema.
- [API_REFERENCE.md](references/API_REFERENCE.md): object model, endpoint behaviour,
  permissions, error codes
- [SAFETY.md](references/SAFETY.md): confirmation contract, guards, secrets, customer data
- [ENDPOINTS.md](references/ENDPOINTS.md): every allowlisted operation and its safety class

`references/openapi/conversation-schemas.openapi.json` is the pinned subset (28 operations,
definition of 2026-11-23) of the official definition plus `supplement.json`, which adds the
two Unstable operations (schema search and schema delete). See [NOTICE.md](NOTICE.md).

## What this skill touches

- **Schemas are shared contracts.** Every flow that binds a schema, and every record written
  against it, depends on its fields. Genesys only lets existing fields widen; a field cannot
  be removed or narrowed once created.
- **Delete cannot be undone.** Schema delete is an Unstable API and a soft delete: the schema
  disappears from the list, cannot be updated or re-enabled, and keeps its ID only for
  reads. Disable instead unless the user wants it gone.
- **Records are customer data.** They hold what Navigator remembered about real
  conversations.

## Operating rules

1. Confirm the org first and name it in every plan you show.
2. Identify one schema exactly: by ID, or by its exact title (titles are unique among
   enabled schemas). A deleted schema is reachable by ID only.
3. Default to read-only or dry-run. A write needs the user's explicit request plus the flags
   the plan lists in `missingConfirmations`.
4. Lint before creating: `validate --file <f> --strict`, then `validate --file <f> --online`
   (title uniqueness and org limits).
5. Change live schemas additively. When the user wants to remove or narrow a field, explain
   that Genesys refuses it and offer a new field or a new schema instead.
6. Check consumers before disabling or deleting: `usage --schema <ref> --scan-saved
   --scan-guides`, and show the user the flows and guides.
7. Keep record values out of chat. Use `--show-values` only when the user asks, and summarize.
8. Test names: when the user has a naming convention (for example `DO - `), use it for every
   schema and flow you create.

## CLI

```shell
node "<SkillDir>/scripts/gc-conversation-schemas.js" help
node "<SkillDir>/scripts/gc-conversation-schemas.js" harness-entries
node "<SkillDir>/scripts/gc-conversation-schemas.js" whoami --mcp-server "<entry name>"
```

All output is JSON. Refusals (`ok: false`) print on stdout, while errors (API failures, bad
arguments) print on stderr; both exit with code 1. Read commands run at once. Write
commands print a plan (org, method, path, body, permissions, safety, `changes`, reasons) and
send nothing until every required confirmation flag is present.

### Inspect

```shell
node "<SkillDir>/scripts/gc-conversation-schemas.js" list --name "DO - *"
node "<SkillDir>/scripts/gc-conversation-schemas.js" get --schema "DO - Navigator Memory" --full
node "<SkillDir>/scripts/gc-conversation-schemas.js" versions --schema "<id>" --diff
node "<SkillDir>/scripts/gc-conversation-schemas.js" limits
node "<SkillDir>/scripts/gc-conversation-schemas.js" coretypes
node "<SkillDir>/scripts/gc-conversation-schemas.js" usage --schema "DO - Navigator Memory" --scan-saved --scan-guides
node "<SkillDir>/scripts/gc-conversation-schemas.js" stale-consumers --schema "DO - Navigator Memory"
node "<SkillDir>/scripts/gc-conversation-schemas.js" search --allow-unstable --page-size 25
```

`list` includes disabled schemas. `get --version <n>` reads an older version;
`--with-definitions` keeps the server's expanded core types. `usage` without `--scan-saved`
sees published versions only; each consumer has a `kind` (flow, guide, agentic virtual
agent). `--scan-saved` reads saved bot, digital bot and workflow flows; `--scan-guides` reads
guide versions whose variables bind the schema. `stale-consumers` lists consumers published
against an older schema version (republish them) or a deleted one.

### Author and create

```shell
node "<SkillDir>/scripts/gc-conversation-schemas.js" dialect
node "<SkillDir>/scripts/gc-conversation-schemas.js" scaffold --title "DO - Navigator Memory" --field "customer_request:string:Customer request:maxLength=300:description=What the customer asks for or tells us right now, in their own words." --field "summary:string:Summary:maxLength=1000:description=What the customer asked for and what happened." --field "last_intent:string:Last intent:maxLength=100:description=Name of the last intent Navigator detected." --out memory.json
node "<SkillDir>/scripts/gc-conversation-schemas.js" validate --file memory.json --navigator --strict
node "<SkillDir>/scripts/gc-conversation-schemas.js" validate --file memory.json --online --navigator
node "<SkillDir>/scripts/gc-conversation-schemas.js" create --file memory.json --confirm-apply
```

`examples/navigator-memory.schema.json` is a complete memory schema that passes
`--navigator --strict`; `examples/navigator-verified-state.schema.json` is the flow-owned
companion for facts the flow checks itself. `create --disabled` creates a schema disabled.
Add `--navigator` whenever a schema is or will be bound as Navigator short-term memory, and
`--ava-binding` whenever an agentic virtual agent will read or write its fields.

### Change

```shell
node "<SkillDir>/scripts/gc-conversation-schemas.js" add-fields --schema "<ref>" --field "channel:string:Channel:maxLength=20" --confirm-apply
node "<SkillDir>/scripts/gc-conversation-schemas.js" export --schema "<ref>" --out memory.json
node "<SkillDir>/scripts/gc-conversation-schemas.js" validate --file memory.json --online --schema "<ref>"
node "<SkillDir>/scripts/gc-conversation-schemas.js" apply --file memory.json
node "<SkillDir>/scripts/gc-conversation-schemas.js" update --schema "<ref>" --file memory.json --confirm-apply
node "<SkillDir>/scripts/gc-conversation-schemas.js" diff --file new.json --against old.json
```

`apply` creates the schema when no schema has its title, updates it otherwise, and does
nothing when the live schema already matches. Every update is compared with the live
version first:

- **Additive changes** (new optional fields, wider limits, new enum values, titles and
  descriptions) need `--confirm-apply`.
- **Changes Genesys refuses** (removing a field, narrowing a limit, removing an enum value,
  changing a core type, adding a required field) fail locally with `update.server-rejects`
  or `update.required-new-field`. No flag overrides this.
- **Breaking changes Genesys accepts** (making an existing field required, narrowing list
  limits, turning `uniqueItems` on, narrowing currency limits) need `--allow-breaking` and
  `--confirm-high-impact`.
- **Renames, disables, and any update while flows use the schema** need
  `--confirm-high-impact`.

Flows are pinned to the schema version they were built with: after an update, tell the user
to republish the consumers (the plan's `next` says so; `stale-consumers` lists them).

The linter also warns on rules Genesys documents but this skill has not seen enforced:
enum values with characters other than letters, digits and spaces (use camelCase), duplicate
field or enum titles, string fields without both `minLength` and `maxLength`, and currency
limits outside the documented shape. `--strict` fails on them.

### Retire

```shell
node "<SkillDir>/scripts/gc-conversation-schemas.js" usage --schema "<ref>" --scan-saved
node "<SkillDir>/scripts/gc-conversation-schemas.js" disable --schema "<ref>" --confirm-apply --confirm-high-impact
node "<SkillDir>/scripts/gc-conversation-schemas.js" enable --schema "<ref>" --confirm-apply
node "<SkillDir>/scripts/gc-conversation-schemas.js" delete --schema "<id>" --allow-unstable --scan-saved --confirm-apply --confirm-delete --confirm-high-impact
```

`delete` refuses while flows or guides use the schema (`--allow-consumers` overrides after
the user has seen them; add `--scan-guides` so guides count) and reports
`verified: { deleted, listed, readableById }` afterwards.

### Records

```shell
node "<SkillDir>/scripts/gc-conversation-schemas.js" record-list --conversation "<conversationId>"
node "<SkillDir>/scripts/gc-conversation-schemas.js" record-get --conversation "<conversationId>" --record "<recordId>"
node "<SkillDir>/scripts/gc-conversation-schemas.js" record-search --schema "<ref>" --where "last_intent=Replace Card"
node "<SkillDir>/scripts/gc-conversation-schemas.js" record-search --schema "<ref>" --starts-with "last_intent=replace" --range "attempts=2..50" --has summary --updated-after 2026-11-01
node "<SkillDir>/scripts/gc-conversation-schemas.js" record-search --conversation "<conversationId>"
node "<SkillDir>/scripts/gc-conversation-schemas.js" record-search --file "<SkillDir>/examples/record-search-advanced.json"
node "<SkillDir>/scripts/gc-conversation-schemas.js" record-put --conversation "<conversationId>" --file record.json --schema "<ref>" --confirm-apply
node "<SkillDir>/scripts/gc-conversation-schemas.js" record-patch --conversation "<conversationId>" --file patch.json --confirm-apply
node "<SkillDir>/scripts/gc-conversation-schemas.js" record-delete --conversation "<conversationId>" --record "<recordId>" --confirm-apply --confirm-delete
node "<SkillDir>/scripts/gc-conversation-schemas.js" extract-files --since 2026-11-20T00:00:00Z
```

Values are shown as type and size unless `--show-values`. Search is index-backed, so a fresh
record may not be found yet; read it with `record-get`.

- **Search criteria** (combine freely): `--where` exact, `--starts-with` case-insensitive
  prefix, `--range low..high`, `--date-range from..to` (`--date-format` for other date
  shapes), `--has` field present, and the reserved `--schema`, `--conversation`, `--record`,
  `--updated-after`/`--updated-before`, `--division` (never alone). Groups and `values` lists
  go through `--file`. Results stop at 10,000; Genesys returns no total, so read
  `mayHaveMore` and `nextPage`. `--expand conversation` adds the conversation, masked to its
  ID unless `--show-values`.
- **Record writes** refuse record IDs other than 1-50 letters, digits, `-` and `_`, warn
  above 32 KB per record or 64 KB per conversation, and turn a bulk write with failed records
  into `ok: false` with each record's status.
- **`extract-files`** lists the analytics data extraction files of record events (metadata
  only; the files hold customer data and expire after 72 hours).

## Navigator short-term memory

A bot flow binds a schema under Bot Flow Settings → Short Term Memory (`settingsBotFlow.
conversationAttribute` in Archy YAML: the schema **title** plus a Record ID expression). Only
bot flows can bind one: Archy refuses the binding, and Navigator mode, in digital bot flows
(verified 2026-10-14). A digital bot can read a record with a schema-typed variable and Get
Conversation Attribute. Create or check the schema here, then author the flow with
gc-architect (`navigator-scaffold --memory-schema`), whose linter and `flow-refs` check the
binding. SCHEMA_AUTHORING.md shows the YAML, the Get Conversation Attribute action and
schema-typed variables.

Navigator fills the record from the conversation, so every value in it is customer-stated.
Never design a memory field that a flow or agent trusts to skip authentication, grant
access or raise priority (`authenticated`, `is_vip`, `tier`, `fraud_flag`, ...), and keep
secrets and card data out. `validate --navigator` flags these (`navigator.overwrite-risk`,
`navigator.secret-like`), fields without descriptions, required fields, and a schema with no
field for the customer's current request (`navigator.request-field`): an agent Navigator
routes to never receives the customer's words, only the fields it reads, so give every memory
a `customer_request` field and one outcome field per agent (SCHEMA_AUTHORING.md). Put facts the
flow verifies itself in a separate flow-owned schema written with the Create and Update
Conversation Attribute actions, which the 2026-09-28 release notes added to bot and digital
bot flows (workflows have them too, with a Conversation ID input). Only Get Conversation
Attribute has been verified by import. An Update action with an empty Divisions field
removes the record's divisions. SCHEMA_AUTHORING.md lists the actions' error types.

`usage` lists deleted flows that dependency tracking still reports under `deletedConsumers`;
they do not block `disable` or `delete`.

## Agentic virtual agent properties and the AVA harness

An agentic virtual agent reads a schema field through an input property (Start Context in AI
Studio) and writes one through an output property (End Context). The AVA harness 1.7.0 sets
these bindings (ava-navigator: `build_navigator` with a `cca_binding`, or by hand on a
published agent) and attaches a schema to the Navigator bot flows it builds, but it **never
creates a schema**: deletes are permanent soft deletes, so it only picks an existing one.
Create the schema here first, then hand its ID to the harness.

`validate --ava-binding` applies the harness rules before that hand-over:

- `ava.required` (error): any required field makes the whole schema unbindable, not only
  that field.
- `ava.unbindable-type` (warning): only string, boolean, integer and number fields bind.
  An agent can never read or write a date field; enum, datetime, list and currency fields
  stay for flows.

Types must match the property, except that an integer field can feed a number input and an
integer output can fill a number field. A memory schema is usually checked with both flags:
`validate --file memory.json --navigator --ava-binding --strict`.

## OpenAPI maintenance

Only when the user asks to update the pinned definition:

```shell
node "<SkillDir>/scripts/refresh-openapi.js" --check
node "<SkillDir>/scripts/refresh-openapi.js"
node "<SkillDir>/tests/run-tests.js"
```

The refresh downloads the public definition (Genesys hosts only), keeps the allowlisted
operations and the definitions they reach, merges `supplement.json` (a public definition
always wins), and regenerates `metadata.json` and ENDPOINTS.md. Its `drift` report lists
Unstable operations that became public (`promotedFromSupplement`), supplement definitions
now published (`publishedSupplementDefinitions`), new custom attribute operations
(`notAllowlistedInDomain`), and new operations elsewhere in the API that reference these
schemas (`referencingOperations`; the reviewed guide writes are in
`knownReferencingOperations`). Drop, allowlist or mark known what it reports.

## Completion report

After a read, report the org, the schema (title, ID, version, enabled or deleted), and counts.
After a write, report the org, the operation, the schema ID, the new version, the `changes`
list as the plan gave it, and the verification result. On failure, give the Genesys error
code, the `errorCode` and `fieldName` from its details, and the correlation ID. Never paste
record values, OAuth client values, or access tokens into chat.
