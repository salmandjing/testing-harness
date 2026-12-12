---
name: setup
description: Use when the user types /setup or asks to set up the tool, start a project, connect a Genesys Cloud org, or name an AVA to monitor or test.
---

# Setup

## Overview

Four things, in order: the tool installed, a project started, an org connected, an AVA named.
Nothing here writes to an org. `ID` below is the project's id; every command is
`uv run th <ID> <command>`.

**Never ask for a secret in the chat, and never read or print a credentials file**
(`projects/<ID>/<org>.env`, `openai.env`). The user fills them in their own editor; opening the
file in their editor for them (`open -t`) is fine, since you never see what is in it.

## Steps

1. **Installed?** Run `uv run th --version`. If it fails, run `bash scripts/setup.sh` and read
   back what it printed; fix what it names (ask before running an install command) and run it
   again.
2. **Which project.** `ls projects/` when it exists. To go on with one, run
   `uv run th <ID> status` and continue from where it stands. For a new one, ask in **one
   message**, before anything else: which AVA they want to watch or test (its name is fine, or a
   part of it), whether the org it lives in is `production` (it takes real callers) or `test`,
   and, for a voice test, the language its callers speak when it is not US English (as a language
   and a region: `fr-CA`, `ja-JP`) and whether it answers calls or places them (outbound: it
   phones people, such as leads or reminders). Say what follows from the purpose: the Monitor
   reads either; voice testing runs in a test org only. Never guess the purpose, and never guess
   outbound: an answer of "places them" is `--direction outbound` in step 5. Make the project id
   from the AVA they named (letters, digits, dashes, upper case: "ascension health" becomes
   `ASCENSION-HEALTH`) and say it, so they can
   change it; do not ask for a brand (naming the AVA reads it from the AVA's role). Then:
   ```bash
   uv run th <ID> start
   ```
3. **The org's credentials.** Say, before they hunt for anything: the tool signs in as a Client
   Credentials OAuth client of that org; its id and secret go in a file on this machine, which
   you create and they fill in, never in the chat. For the Monitor the client needs the six read
   permissions of SETUP.md step 2; when they want a voice test too, say now that it needs more
   (SETUP.md, "Voice testing"; in a test org an admin role is simplest). Then, with a short key
   for the org (`main`):
   ```bash
   uv run th <ID> org --add main --purpose <production|test>
   ```
   The first run creates the file, empty and readable by them only, prints its full path and the
   three lines it holds, and exits 1. Open it for them in their editor (`open -t "<the path>"`
   on a Mac; elsewhere give them the path), and tell them to fill in the three lines and save.
   `CLIENT_ID=...` lines work too. Then run the same command again. Read back the org's name and
   id as printed and ask them to confirm it is the org they meant. A failure names its cause:
   read it back.
4. **The AVA.** Find the one they named, read-only:
   ```bash
   uv run th <ID> avas --name "<what they called it>"
   ```
   Exactly one match: that is the AVA; go on to 5 with its id, and they confirm it there. Several:
   read back each with its id and version and ask which, by its id. None: list them all
   (`avas`) and ask. Never take the nearest match of several.
5. **Name it** under a short key (the AVA's own short word, `ascension`; say it so they can
   change it), for what they want (the Monitor, a voice test, or both):
   ```bash
   uv run th <ID> voice-target --ava <key> --agent-id <id> [--language fr-CA] [--direction outbound]  # a voice test
   uv run th <ID> monitor-target --ava <key> --agent-id <id>   # the Monitor
   ```
   Read back what it printed in one message and ask them to confirm it is the AVA they meant:
   its name and id, the version a call reaches and when it was published, what it is `about:`,
   the brand it read (`callers think they phone ...`), and the language (`callers speak ...`,
   with its `unproven` line when it prints one). When it says the AVA's name or role places
   calls and they said it answers them (or the other way round), ask which is right; for one that
   places calls, run the same command with `--direction outbound`. A wrong AVA found here costs nothing;
   found after the test set, it costs the test set.
6. **What next.** The `/monitor` skill takes over for the Monitor, `/voice-test` for a voice
   test. Do not start a voice test yourself.

## Never

- Ask for, read or print a secret or a file that holds one (opening it in their editor is fine).
- Create a credentials file with the Write or Edit tool: `org --add` makes the template.
- Record an org's purpose the user did not state.
- Pick an AVA from several by its name, or take the nearest match.
- Ask for a brand: naming the AVA reads it.
