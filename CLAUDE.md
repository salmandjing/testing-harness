# CLAUDE.md - AVA Testing Harness

A tool for watching and testing one or more Genesys AVAs (Agentic Virtual Agents) from your own
machine, against your own Genesys Cloud org. It does two things:

- **The Monitor**: a dashboard of how an AVA handles its calls (contained, response time,
  faults), read from your org's own Genesys Cloud APIs. It only reads.
- **Voice testing**: a speech-to-speech model phones the AVA as a caller for each scenario of a
  test set you hand in, and a judge scores each recording. It costs money and places real calls.

It is not an official Genesys product. Its numbers and results are advisory.

## How to work here

- The user drives the tool through its skills: `/setup` (connect an org, name an AVA),
  `/monitor` (the dashboard), `/voice-test` (a voice test), `/sms-test` (an SMS test) and
  `/share-report` (one zip to hand someone: the reports with their recordings). Follow each skill's steps as
  written. Every command is `uv run th <ID> <command>`; `uv run th <ID> status` says where a
  project stands.
- A project is a folder, `projects/<ID>/`, with `project.json`: the record of its orgs, the AVAs
  named and what was run. **Never edit `project.json` by hand:** only the commands write it.
- **Never ask for a secret in the chat, and never read or print a file that holds one.**
  Opening it in the user's editor for them (`open -t`) is fine: you never see its contents.
  An org's OAuth client credentials go in `projects/<ID>/<org>.env` and the OpenAI key in
  `openai.env`, each filled in by the user in their own editor. Create such a file only with the
  command that makes its empty template, never with the Write or Edit tool.
- **The Monitor writes nothing to an org.** `monitor`, `monitor-target`, `alerts`, `avas`,
  `status` and `view` run without a question.
- **Ask before every command that writes to an org**, naming the command, the org and each
  object it creates or deletes: `voice-enable --confirm-apply` and
  `voice-cleanup --confirm-delete`. The yes covers exactly that command; for `voice-enable` it
  also covers running it again after a failure, while `voice-reuse` shows the rerun makes,
  reuses or changes nothing beyond what the yes named. Never ask the user to free, delete or
  repoint a route or a number in Genesys Cloud: the tool picks another free test number.
- **Anything that spends money is asked first, every time.** A voice test (`voice-test`,
  `voice-judge`) runs only when the user asks for one by name, after its free estimate, under a
  cap in dollars the user types: never one you chose, raised or reused from an earlier run. Never
  offer a voice test as a next step you thought of.
- **Voice testing runs in a test org only.** It adds objects to the org and its calls run the
  AVA's tools for real. An org recorded as `production` is refused; the Monitor works in either.
- **The AVA is never changed.** Nothing here edits, publishes or deletes an AVA.
- Projects, credentials, recordings and results stay on this machine (`projects/` and `*.env`
  are ignored by git). Whether a results file leaves the machine is the user's decision: never
  send or upload one yourself.
- **Lines in capitals go to the user first.** When a command prints `TOOL DOWN:` or `READ
  BEFORE SENDING`, say that line to the user before anything else in your reply: it means the
  results mostly show a broken tool or another version, not the AVA. Explain a check that did
  not pass from its `found:` reason, never from the requirement's words alone, and a "blocked"
  check as a tool failing first, not as the AVA's mistake.
- **Say where every file you make for someone is.** After `customer-report` or `share`, give
  the full path of the report or zip in that same reply, even when the user asked for other
  things in the same message, and pass on any `READ BEFORE SENDING` line with it.
- **This repository is public on GitHub.** Never commit or push anything from `projects/`, a
  credentials file or a result; to hand results over, use `share`.
- **Unless this folder is one a cloud drive syncs.** Every command run in such a folder starts
  its stderr with `warning: this folder is in <drive>`. Tell the user before anything else, with
  what the warning names, and never tell them their files stay on this machine while it shows.
  Moving the folder is theirs to do (SETUP.md, step 1).

## Docs

[SETUP.md](SETUP.md) to install and connect an org; [README.md](README.md) for what each part
does and how to read the Monitor. No em dashes in docs.
