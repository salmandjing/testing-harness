# Setup

About 15 minutes, most of it creating the OAuth client in Genesys Cloud.

## What you need

- A Mac or Linux machine (on Windows, use WSL).
- `git`, and [`uv`](https://docs.astral.sh/uv/) (it finds or downloads Python 3.12 for you).
- A Genesys Cloud user who can create an OAuth client and a role (an admin).
- [Claude Code](https://claude.com/claude-code), if you want the guided `/setup`, `/monitor`
  and `/voice-test`. Every step also works by hand from a terminal.
- For voice testing only: Node.js 22 or later, an OpenAI API key with billing set up, and a
  **test** org with BYOC Cloud.

## 1. Install

```bash
git clone <this repository's address> testing-harness
cd testing-harness
bash scripts/setup.sh
```

The script checks git and uv, installs the Python packages into this folder, checks the command
line starts, and says whether Node.js is there for voice testing. It touches nothing else. Run it
again any time.

**Clone it into a folder no cloud drive syncs**, such as your home folder (`cd ~` first). The tool
keeps each org's client secret, the OpenAI key and every test call's recording in this folder.
On many work Macs the Desktop and Documents are backed up to OneDrive or iCloud Drive, even when
they look local, and a clone there sends all of that to the cloud. The setup script stops in a
folder OneDrive, iCloud Drive, Dropbox, Google Drive or Box syncs, and every command run in one
warns. If you already used such a folder, move it out; copies the drive already made stay in its
history and recycle bin, so replace the client secret and the key if that matters to you.

## 2. Create an OAuth client in Genesys Cloud

The tool signs in to your org as an OAuth client, never as a person.

1. **A role for the Monitor.** In Genesys Cloud: Admin, then Roles/Permissions, then Add Role.
   Name it `AVA Monitor (read only)` and give it these six permissions, all of them views:

   | Permission | What it reads |
   |---|---|
   | `agentic:virtualAgent:view` | the AVA and its name |
   | `agentic:virtualAgentVersion:view` | which version callers reach |
   | `analytics:agenticVirtualAgentAggregate:view` | how each call ended, guardrails, turn counts |
   | `analytics:botFlowSession:view` | each call through the AVA's bot flow |
   | `analytics:botFlowReportingTurn:view` | each turn's timing and tool calls |
   | `architect:flow:view` | the bot flows, to find the ones that call the AVA |

2. **The client.** Admin, then Integrations, then OAuth, then Add Client. Grant type **Client
   Credentials**. On its Roles tab, assign the role above (and a division, if your org uses
   them: the one your flows are in). Save, and keep the page open: you need the Client ID and
   the Client Secret in step 3.

The Monitor never writes to your org, and this role cannot.

Voice testing needs more, in a test org: see "Voice testing" at the end.

## 3. Start a project and connect the org

With Claude Code, open it in this folder and type `/setup`: it walks these steps with you. By
hand:

```bash
uv run th ACME-01 start
uv run th ACME-01 org --add main --purpose production
```

- `ACME-01` is a short id you pick (the AVA's name works well). Who your callers think they
  phone is read from the AVA once you name it (`--brand "Acme Health"` sets it yourself).
- `--purpose` is `production` or `test`. The Monitor reads either. In a production org the
  dashboard judges the last 24 hours; in a test org, every call since you started.

The first `org --add` creates `projects/ACME-01/main.env`, readable by you only, with three
empty lines. Open it in your editor and fill them in:

```
Client ID: <from the OAuth client>
Client Secret: <from the OAuth client>
Region: us-east-1
```

(`CLIENT_ID=...`, `CLIENT_SECRET=...`, `REGION=...` lines work too.)

`Region` is your org's AWS region (`us-east-1`, `us-west-2`, `eu-west-1`, ...) or its Genesys
Cloud domain (`mypurecloud.com`, `usw2.pure.cloud`, `mypurecloud.ie`, ...). Save, then run the
same command again:

```bash
uv run th ACME-01 org --add main --purpose production
```

It reads which org the credentials reach and records its name and id. From then on every command
refuses to run if the credentials ever reach a different org.

**The secret stays in that file.** Git ignores `*.env` and `projects/`. Never paste a secret
into a chat with an assistant.

## 4. Name the AVA

```bash
uv run th ACME-01 avas
```

lists your org's AVAs with their ids (`--name appoint` narrows it). Then name the one to
monitor, by its id, under a short key of your own:

```bash
uv run th ACME-01 monitor-target --ava appointments --agent-id <the AVA's id>
```

It finds the bot flows that carry the AVA's calls by looking at the last 7 days of calls on each
bot flow. If your org has many bot flows, or the AVA had no call this week, name the flow
yourself: `--flow "<the bot flow's name or id>"` (repeat it for several). Calls are counted
from seven days back; `--since 2026-12-01` names another day (Genesys Cloud keeps 10 days).

## 5. Take a snapshot and open the dashboard

```bash
uv run th ACME-01 monitor
uv run th ACME-01 view
```

`monitor` reads the calls since the last snapshot and prints the headline. `view` opens the
dashboard in your browser, with a Refresh button. To keep it current while you work:

```bash
uv run th ACME-01 monitor --watch 15
```

takes a snapshot every 15 minutes until you press Ctrl-C; an open dashboard reloads itself.

**Take snapshots regularly.** Genesys Cloud keeps call detail for 10 days. Each snapshot saves
what it read on your machine (numbers and ids only, never what callers said), so your history
grows past 10 days only for the days you took one.

The [README](README.md) says how to read each number.

## Voice testing (optional, costs money)

A voice test places real phone calls to your AVA from a simulated caller, and a model judges each
recording. Read the README's "Voice testing" section first: it says what it costs, what it
records and what it adds to your org.

It needs:

- **A test org.** An org recorded with `--purpose production` is refused: the test calls run
  your AVA's tools for real, and turning voice testing on adds up to six objects to the org
  (`voice-reuse` names which it reuses).
- **BYOC Cloud** in that org (the simulated caller dials in over a SIP trunk).
- **Node.js 22 or later** on this machine.
- **An OpenAI API key** (a project key from platform.openai.com, with billing set up), in a
  file named `openai.env` in this folder, one line: `API Key: sk-proj-...`
- **An OAuth client with more permissions** than the Monitor's: besides the six above it must
  be able to create and delete a BYOC Cloud trunk, a DID pool, Architect flows, a call route and
  a conversation attribute schema, and to read recordings, conversation details and the org's
  speech engines (`integrations:integration:view`). In a test
  org the simplest is to give the client an admin role. The scan in the next step names each
  permission that is missing, so you can also add them one at a time.

Then, with Claude Code, type `/voice-test`. By hand, the order is:

```bash
uv run th ACME-01 voice-target --ava appointments --agent-id <the AVA's id>   # --language fr-CA for French callers, --direction outbound for an AVA that places calls
uv run th ACME-01 voice-golden --ava appointments --from my-test-set.json
uv run th ACME-01 voice-enable --ava appointments            # a scan: writes nothing
uv run th ACME-01 voice-enable --ava appointments --confirm-apply
uv run th ACME-01 voice-estimate --ava appointments          # free
uv run th ACME-01 voice-test --ava appointments --max-usd 1.00
uv run th ACME-01 voice-report --ava appointments
uv run th ACME-01 voice-cleanup --ava appointments           # a listing: deletes nothing
uv run th ACME-01 voice-cleanup --ava appointments --confirm-delete
```

The test set's format is in the README, along with how to run the test calls through your own
inbound call flow instead of the template line. Keypad input (DTMF) does not work with an AVA.

## SMS testing (optional)

An SMS test texts your AVA through Genesys Open Messaging (no carrier, no phone number) and a
Claude session judges each conversation. Read the README's "SMS testing" section first. It needs
no OpenAI key and no Node.js.

It needs:

- **A test org.** An org recorded with `--purpose production` is refused, with no override: the
  test conversations run your AVA's tools for real, and turning SMS testing on adds objects to
  the org.
- **A published bot flow that calls the AVA,** already in that org: you name it with
  `--bot-flow`. Its published version must call this AVA and no other. It is read and called,
  never changed, published or deleted.
- **An OAuth client with these permissions,** besides the Monitor's:
  - `messaging:integration:view`, `messaging:integration:add`, `messaging:integration:delete`
    (the Open Messaging integration)
  - `routing:message:manage` (read and set the integration's route to a message flow)
  - `architect:flow:view`, `architect:job:create`, `architect:job:view`,
    `architect:flow:delete` (read the flows, publish the test's message flow, delete it)
  - `conversation:message:receive` (send a test customer's text)
  - `conversation:message:view`, or `conversation:webmessaging:view` (read the texts back)
  - `conversation:communication:disconnect`, or `conversation:message:park` (end a test
    conversation)

`sms-enable --confirm-apply` creates, in that org:

- an **Open Messaging integration** named
  `SMS UAT (standalone) - <project> <org> <ava> - SMS UAT`. Its webhook is
  `https://example.com/testing-harness-sms-uat`, a reserved domain that never acts on what it
  gets: the replies are read by polling;
- an **inbound message flow** named `SMS UAT (standalone) - <project> <org> <ava> - SMS Messages`
  that hands each text to the bot flow you named, unless `--inbound-flow` names your own
  published inbound message flow, which is then used as it is and never changed or deleted;
- the **integration's route** to that message flow.

`sms-cleanup` lists them, and with `--confirm-delete` deletes only what the project's records say
it created, by id. The test conversations stay in the org under its retention policy.

Then, with Claude Code, type `/sms-test`. By hand, the order is in the README's "SMS testing"
section.

## If something goes wrong

- **`could not reach the org`**: check the three lines of the credentials file, that the client's
  grant type is Client Credentials, and that it has a role.
- **A read fails with a permission error**: the role is missing one of the six permissions, or
  the client's role has no division that covers your flows.
- **`monitor-target` finds no flow**: the AVA had no call in the last 7 days, or its bot flow is
  past the first 80. Name it with `--flow`.
- **The dashboard shows "n/a"**: nothing was read for that number yet. The line under it says
  why.
- `uv run th <ID> status` says where a project stands; `uv run th <ID> <command> --help` lists a
  command's options.
