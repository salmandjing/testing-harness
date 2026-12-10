---
name: monitor
description: Use when the user types /monitor or asks how their AVA is doing, for a snapshot, the dashboard, an alert rule, or to keep the Monitor running.
---

# Monitor

## Overview

The Monitor reads how an AVA handled its calls and shows it on a dashboard: a status word, three
readings (Contained, Response time, Calls with a fault), six lamps and the details under them.
It reads the org and writes nothing there, so none of its commands needs a question first. It
keeps numbers, ids and Genesys Cloud's codes, never what was said on a call.

`ID` is the project's id; every command is `uv run th <ID> <command>`. The project and its org
come from `/setup`.

## Steps

1. **Where it stands.** `uv run th <ID> status`. No org yet: `/setup` first.
2. **The AVA to monitor**, once per AVA. They name it by its id (`uv run th <ID> avas` lists
   them) under a short key:
   ```bash
   uv run th <ID> monitor-target --ava <key> --agent-id <id>
   ```
   It finds the bot flows that carry the AVA's calls from the last 7 days of calls, printing a
   line per flow read. Read back what it recorded: the AVA, its version and each flow by name,
   and ask whether those are the flows their callers come through.
   - No flow found, or the scan stops at its cap: ask which bot flow calls the AVA and add
     `--flow "<name or id>"` (repeatable).
   - Calls are counted from seven days back. Another day: `--since YYYY-MM-DD`. Genesys Cloud
     keeps 10 days.
3. **A snapshot.**
   ```bash
   uv run th <ID> monitor
   ```
   Read its headline back as printed: the status, the three readings, "counted twice", any
   alert. Never round or restate a figure, and never work out a rate the output did not print.
   A refusal names its cause (a permission the OAuth client's role lacks, credentials that reach
   another org): read it back and point at SETUP.md step 2.
4. **The dashboard.**
   ```bash
   uv run th <ID> view
   ```
   opens it in the browser with a Refresh button. Open it once: an open page reloads itself when
   a newer snapshot is written.
5. **Reading it with them.** When they ask what a number means, answer from README.md's "The
   Monitor" section, and say these plainly when they apply:
   - a hang-up counts as contained, and the tile names how many;
   - under 20 calls Contained is a count, not a percent;
   - response time is measured to the answer sent, before it is spoken;
   - in a production org the readings judge the last 24 hours;
   - "n/a" or "Not read" means not read, never zero;
   - a "Counted twice" difference means that number is not to be trusted until resolved.
   For one call's story, open its row: the timeline shows each turn, each tool and how it ended,
   and "Open in Genesys Cloud" opens the interaction, where the transcript is.
6. **Keeping it current**, when they ask:
   ```bash
   uv run th <ID> monitor --watch 15
   ```
   takes a snapshot every 15 minutes until Ctrl-C (run it in the background, or tell them to run
   it in a terminal of their own). Say why it matters: Genesys Cloud keeps 10 days of call
   detail, and the Monitor's history only grows for the days it took a snapshot.
7. **An alert rule**, when they ask for one:
   ```bash
   uv run th <ID> alerts --add "contained < 70" --window 24h
   ```
   `uv run th <ID> alerts` lists the rules and what each read at the latest snapshot;
   `--remove <id>` removes one. Every snapshot judges them.
8. **A cost estimate**, only when they give the two figures themselves:
   `uv run th <ID> facts --cost-per-person-call <n> --cost-per-ava-call <n> --currency USD`.
   Say it is arithmetic on their numbers, not a bill. Never supply a cost figure yourself.

## Never

- Restate, round or combine the Monitor's figures, or present an advisory target as a guarantee.
- Say the AVA is healthy from one snapshot with a handful of calls: say how many calls it judged.
- Quote or guess what was said on a call: the Monitor does not hold it.
- Change the AVA, a flow or anything else in the org on the strength of a reading. A finding
  goes to whoever owns the AVA or the Data Action.
- Offer a voice test as a next step: the user asks for one by name (`/voice-test`).
