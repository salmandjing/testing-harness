---
name: setup
description: Use when the user types /setup or asks to set up the tool, start a project, connect a Genesys Cloud org, or name an AVA to monitor or test.
---

# Setup

## Overview

Four things, in order: the tool installed, a project started, an org connected, an AVA named.
Nothing here writes to an org. `ID` below is the project's id; every command is
`uv run th <ID> <command>`.

**Never ask for a secret in the chat, and never open, read or print a credentials file**
(`projects/<ID>/<org>.env`, `openai.env`). The user fills them in their own editor.

## Steps

1. **Installed?** Run `uv run th --version`. If it fails, run `bash scripts/setup.sh` and read
   back what it printed; fix what it names (ask before running an install command) and run it
   again.
2. **Which project.** `ls projects/` when it exists. To go on with one, run
   `uv run th <ID> status` and continue from where it stands. For a new one ask two things, one
   at a time: a short id (letters, digits, dashes: `ACME-01`), and who their callers think they
   phone (the brand). Then:
   ```bash
   uv run th <ID> start --brand "<brand>"
   ```
3. **The OAuth client.** Ask whether they have a Client Credentials OAuth client for the org
   with the Monitor's read-only role. If not, show them SETUP.md step 2 (the six permissions)
   and wait: they create it in Genesys Cloud's Admin pages.
4. **Which org, and its purpose.** Ask whether this org is `production` (it takes real callers)
   or `test`. Say what follows from it: the Monitor reads either; voice testing runs in a test
   org only. Never guess the purpose. Then, with a short key for the org (`main`):
   ```bash
   uv run th <ID> org --add main --purpose <production|test>
   ```
   The first run creates `projects/<ID>/main.env`, empty and readable by them only, and exits 1.
   Tell them to open that file in their editor, fill in Client ID, Client Secret and Region
   (the org's AWS region or its Genesys Cloud domain), and save. Then run the same command
   again. Read back the org's name and id as printed and ask them to confirm it is the org they
   meant. A failure names its cause: read it back.
5. **The AVA.** List, read-only:
   ```bash
   uv run th <ID> avas
   ```
   (`--name <text>` narrows a long list.) Read back each AVA with its id and published version.
   They say which one, **by its id**: never pick one by its name, and never the nearest match.
   Ask for a short key for it (`appointments`).
6. **What next.** Ask which they want: the Monitor (the `/monitor` skill takes over from here)
   or a voice test (`/voice-test`). Do not start a voice test yourself.

## Never

- Ask for, open, read or print a secret or a file that holds one.
- Create a credentials file with the Write or Edit tool: `org --add` makes the template.
- Record an org's purpose the user did not state.
- Pick an AVA by name.
