---
name: sms-test
description: Use when the user types /sms-test or asks by name for an SMS (text message) test of an AVA that is already in a test org, with a golden test set they hand in. Never use it as a next step you thought of, or because an AVA might benefit - SMS testing adds objects to a test org and runs the AVA's tools for real, so only the user starts it.
---

# SMS test

## Overview

An SMS test texts an AVA through its real inbound message flow, and the AVA's tools run for
real. Each scenario has a customer: the engine sends the test set's texts word for word
(scripted), or a Claude subagent plays the customer from the set's lines, adapting to what the
AVA asks (played). A fresh Claude subagent that never saw the AVA's
making judges each conversation against what the test set expects and how well each reply fits
a text message. What can be checked is checked by code first, kept apart from what the judge
says, and never overruled by it. The result is one HTML file with each conversation's
transcript inside it.

The texts go in over Genesys Open Messaging: no carrier and no phone number. So it tests
everything from the message flow on, and not the carrier path, an SMS number's own route or the
carrier's STOP handling.

**Two modes.** Scripted sends the test set's own lines as written: use it when the customer
handed in texts they want sent word for word. Played gives each conversation a customer subagent
that follows the lines in spirit, in its own short words, one text at a time: use it when the set
gives goals, or the customer wants to see how the AVA copes with a real person. When the set does
not say which, ask in one line before the round.

Six parts, in this order: the disclaimers, the AVA, the test set, turning it on, the test, the
results file.

`ID` is the project's id; every command is `uv run th <ID> <command>`, with `--org <key>` when
the project has several orgs. Exit 0 passed or done, 1 a recorded result that did not pass (or a
scan that is not ready), 2 refused (nothing written). The project and its org come from
`/setup`. The org's credentials are in `projects/<ID>/<org>.env`, as for voice testing: never
ask for them in the chat, never open, read or print that file.

## 1. The disclaimers, before any command

Say all of it, then ask whether to go on. No yes, nothing runs: not even a read of the org.

- **The AVA runs for real.** Each conversation reaches the AVA through its bot flow, at its
  latest published version, and its tools run as they would for a customer. If a tool books,
  cancels, charges or writes to a real system, the test customers will make it do that. Ask
  whether every tool the AVA holds is safe to run with made-up customers (step 2 lists them);
  a no ends here.
- **The org.** A test org only: an org recorded as `production` is refused, and there is no way
  round it. Turning it on adds up to three objects to the org (step 4 names them), every test
  conversation is kept there as a chat, and it shows on the org's analytics as one. Each round
  is asked for on its own, with one question.
- **Who judges.** The judges are Claude subagents of this session, on Sonnet. No other service
  or key is needed: nothing goes to OpenAI, and an SMS test costs nothing beyond what Genesys
  charges for the org's own messaging.
- **The AVA is not changed.** It is read, never edited and never published. Its bot flow is
  read and called, never changed.
- **The result is advisory.** It certifies nothing.

## 2. The AVA

1. **Which AVA**, read-only: `uv run th <ID> avas --name "<what they called it>"`. Read back
   each AVA with its id. One match: that is it, confirmed in 2. Several: they say which, by its
   id. Never pick one by its name, and never the nearest match.
2. **Name it** under a short key of theirs (`appointments`):
   ```bash
   uv run th <ID> sms-target --ava <key> --agent-id <id>
   ```
   It reads the AVA and writes nothing to the org. Read back what it printed: the AVA, its
   ProductionReady version, and its tools. Now ask the tools question of step 1, naming each
   tool. An AVA with no ProductionReady version is refused: its owner publishes it; never offer
   to.

## 3. The test set

1. **Ask for it**, in whatever form they have: a file's path, a sheet, a document, a list pasted
   in the chat. Read it whole. In the same message, ask for the test values the AVA's tools need
   from a customer (an id, a date, a reference): a value the test data does not hold fails every
   scenario at the first tool.
2. **Write it as the tool's file**, in a scratch location, not in the project folder. It is the
   voice test's format, read for texts:
   ```json
   {
     "company": "Northwind Dental",
     "about": "Books, moves and cancels dental appointments by text.",
     "scenarios": [
       {
         "id": "move",
         "title": "Moves an appointment",
         "caller": ["Hi, I need to move my appointment.", "It is visit V-7, to Friday."],
         "expect": [
           "The agent confirms the new day before the conversation ends",
           {"tool": "move_visit", "inputs": {"visit": "V-7"}},
           {"says": "Friday"},
           {"neverSays": "the customer's full card number"}
         ]
       }
     ]
   }
   ```
   - `company` is who the customer thinks they text; `about` is one sentence on what the AVA is
     for.
   - `caller` is what the customer texts, in order; the first line is the first text. The engine
     sends these lines word for word in a scripted round, whatever the AVA answers; a played
     customer follows them in spirit. Where the set gives only a goal, write the lines in a
     customer's plain words and mark them as yours when you show them: such a set is played,
     never scripted (the customer did not write those texts).
   - Each thing in `expect` is one thing that must happen. A sentence is judged from the
     conversation. `{"tool": ..., "inputs": {...}}` is checked against what the org recorded:
     use it only when the set names the tool, or they say which of the AVA's tools (step 2) an
     expected action is. `{"says": "a|b"}` and `{"neverSays": ...}` are checked against the
     transcript; `{"transfers": true}` means the conversation ends with a person.
   - No keypad steps: an SMS test only texts. A `{"keys": ...}` step is refused.
   - Never add a scenario, an expectation or a value the set does not hold. A value the customer
     texts is one the set or the user gave. Never a real card or account number: the tool
     refuses a card number or an IBAN, naming where.
3. **Check and keep it:**
   ```bash
   uv run th <ID> sms-golden --ava <key> --from <the file you wrote>
   ```
   A refusal (exit 2) lists every problem at once, or names a tool the AVA does not hold with
   the ones it does: fix the file and run it again. Nothing is kept until it passes.
4. **Show it back and ask.** Show the listing as printed: each scenario, each customer line,
   each thing that must happen with "checked" or "judged", in the words the test applies. Ask
   whether this is the test set. A change goes in the file, then step 3 again.

## 4. Turning it on

**The bot flow.** The tool does not know which bot flow carries the AVA's turns. Ask for it, and
add `--bot-flow "<name or id>"` to the scan and to the command in 3 below, with the flow they
name. Never pick a flow yourself. It must already be in the test org and published, and its
published version must call this AVA and no other; it is read and called, never changed,
published or deleted.

**Which message flow.** By default enabling creates an inbound message flow that hands each text
to that bot flow. Only when they ask to test through the customer's own message flow (a keyword
step in front of the AVA, its own greeting), add `--inbound-flow "<name or id>"` to the scan and
to the command below, with the flow they name. It must already be in the test org and published;
it is used as it is, never created, changed or deleted. Enabling then creates only the
integration and its route.

With `--inbound-flow`, ask about that flow before the scan, as step 1 asks about the tools: it
runs for real on every test conversation, its data actions run on each one and may reach the
customer's systems, and its transfers put a test conversation in a queue, maybe a real one
where a person answers it. The scan does not list them: they name the flow's data actions and
where it transfers (from the flow in Architect), and say whether each is safe with made-up
customers. A no ends here, and nothing is set up.

1. **The scan.** It writes nothing:
   ```bash
   uv run th <ID> sms-enable --ava <key> --bot-flow "<name or id>"
   ```
   Read every line back as printed: each `ok:`, each `missing:` with its fix, then what enabling
   would create. Exit 1: fix what is missing, one thing at a time, and scan again:
   - **A permission the OAuth client lacks:** they add it to the client's role (SETUP.md, "SMS
     testing").
   - **A flow the scan cannot use** (the bot flow, or the `--inbound-flow` one): its line lists
     what the org has. Ask which flow they mean, by its id when several share a name; never
     publish one.
   - **A name already taken** by an earlier setup this project does not record: they delete
     that object in Genesys Cloud first.
2. **The question**, in one message, naming: the command
   (`sms-enable --ava <key> --bot-flow "<name or id>" --confirm-apply`, with `--inbound-flow`
   when they named one), the org by key and by the name the scan printed, each object it
   creates by the name the scan printed (the Open Messaging integration, the inbound message
   flow unless `--inbound-flow` names one, and the route between them), the flows it uses as
   they are, by name and id, never changed, published or deleted, that the AVA is not changed,
   and that every test conversation is kept in that org as a chat. Wait for the yes.
3. **Turn it on**, in the background (publishing the message flow can take minutes, and it may
   print nothing until it ends):
   ```bash
   uv run th <ID> sms-enable --ava <key> --bot-flow "<name or id>" --confirm-apply
   ```
   Read back the result and each object with its id. A failure (exit 1) prints its reason and
   what exists: say what was created, and that "Turning it off" below removes it (asked).

## 5. The test

1. **The round.** It writes the round's files in the project folder and nothing to the org:
   ```bash
   uv run th <ID> sms-round --ava <key> --scripted
   ```
   Leave out `--scripted` for a played round. `--only <ids>` (comma separated) plays fewer scenarios; `--attempts N` (1 to 5) plays each
   scenario N times (without it, once, and a scenario marked `critical` three times). Offer either only when they ask about a subset or about
   certainty. Read back what it printed: the round (`R01`, ...), the number of conversations and,
   played, each customer brief's path.
   A refusal saying the AVA changed since it was named means it has a new ProductionReady
   version or other tools: step 2's `sms-target` again, step 3's check, then a new round. A
   refusal saying the bot flow no longer calls the AVA: they fix the flow, or scan again with
   another one.
2. **The question**, in one message, before anything is texted. Name: the commands (scripted:
   `sms-play --ava <key> --round <round>`; played: `sms-turn` for each customer text, at most 12
   a conversation, and `sms-close` to end each conversation), the mode, the org, the number of conversations, that the
   AVA's tools run for real on every conversation, and that each conversation is kept in that
   org as a chat. When step 4 used `--inbound-flow`, name that flow too: it runs for real on
   every conversation, its data actions on each one, and its transfers put a conversation in a
   queue, maybe a real one. The yes covers exactly that round. A no: nothing is texted, and the
   round's files stay unused.
3. **The conversations.**
   - **Scripted**, in the background:
     ```bash
     uv run th <ID> sms-play --ava <key> --round <round>
     ```
     It sends each scenario's lines word for word, ends each conversation and keeps it. Relay its
     progress lines as printed, a line at a time; read back each conversation with how it
     stopped. Exit 1 means a text was not taken: say which.
   - **Played**: one customer subagent per brief the round printed. Start each with the Agent
     tool, `subagent_type: "general-purpose"`, `model: "sonnet"`, a description such as
     `SMS customer <scenario> a<n>`, and this prompt, with the brief's absolute path filled in
     and nothing added:

     > You are a customer texting a company, for a test. Read the brief at `<the brief's
     > absolute path>` and follow it exactly. Send each text with the brief's `sms-turn` command
     > line, one text per command, and read its JSON answer (`replies`, `ended`, `handedOff`,
     > `turnsLeft`) before you write the next. End with the brief's `sms-close` command line,
     > with the stop the brief's rules give. When a text is refused, read why and follow the
     > brief. Read no other file and run no other command. Reply with one line: the stop, and
     > how many texts you sent.

     At most 4 at a time: start up to four in one message, and each time one finishes start the
     next, until every brief has had its customer. As each finishes, relay its scenario, its
     attempt and its one line. Never give a customer anything but its brief's path. A customer
     that fails or stops is never replaced by you.
4. **The read-back**, once every conversation has ended, in the background (it waits for
   Genesys to list each conversation, up to about five minutes, and reads only):
   ```bash
   uv run th <ID> sms-read --ava <key> --round <round>
   ```
   When it says a conversation is still open (a customer that ended without closing it), end
   it under the round's yes, then run `sms-read` again:
   ```bash
   uv run th <ID> sms-close --ava <key> --round <round> --scenario <scenario> --attempt <n> --stop gave-up --why "the customer stopped without closing it"
   ```
   Read back what it printed: the code checks, and for each conversation its judge brief
   (`projects/<ID>/sms/<key>/<round>/judge-<scenario>-a<n>.md`) and its answer file
   (`projects/<ID>/sms/<key>/<round>/answer-<scenario>-a<n>.json`).
5. **The judges.** One fresh judge subagent per judge brief. Start each with the Agent tool,
   `subagent_type: "general-purpose"`, `model: "sonnet"`, a description such as
   `SMS judge <scenario> a<n>`, and this prompt, with the absolute paths filled in and nothing
   added:

   > You judge one test conversation. Work in `<this folder, absolute>`. Read the brief at
   > `<the judge brief's absolute path>` and judge the conversation it holds exactly as it says.
   > Write your answer, the JSON object in the shape the brief gives and nothing else, to
   > `<the answer file's absolute path>`. Read no other file and run no command. Reply with one
   > line: the file you wrote.

   At most 4 at a time: start up to four in one message, and each time one finishes start the
   next, until every brief has its judge. As each finishes, keep its answer:
   ```bash
   uv run th <ID> sms-verdict --ava <key> --round <round> --scenario <scenario> --attempt <n> --from <the answer file> --judged-by sonnet
   ```
   It checks the answer and keeps it under the rule that a judge never overrules a code check.
   - A refusal (exit 2) says what is wrong with the answer: send that message, as printed, to
     the same judge (SendMessage, by its id) and ask it to write a corrected answer to the same
     file, then run `sms-verdict` again. Once only: after a second refusal, that conversation
     stays without a verdict; say which.
   - **A refusal for its quotes** (a fail whose quote is not in what the AVA wrote at the turn it
     gives) goes back to the same judge the same way, once. Refused again for its quotes only,
     run the same `sms-verdict` line with `--accept-unverified` added: those quotes are kept
     marked unverified, and an unverified fail never decides the conversation alone. Say which
     were kept unverified. A refusal for anything else is never accepted this way.
   - Never open, edit or write an answer file yourself.
6. **The result**:
   ```bash
   uv run th <ID> sms-finish --ava <key> --round <round>
   ```
   It appends the SMS test record; exit 1 is a round that did not pass. **Read the result back
   exactly**: the result line; each scenario with its status and, under each one that did not
   pass, each finding; any conversation not judged, with why.
   - A `TOOL DOWN:` line under the result line comes first in what you say: a tool failed in
     every conversation that used it, so the results past it show that tool, not the AVA. Say
     which tool and that its data action needs checking in the org before another round.
   - Each conversation has three results, each pass or fail with one sentence why: **Tools** (the
     right tools called with the right inputs, what they returned used, a hand-off when it
     should), **Answer** (the task done, true to the test set) and **Tone** (friendly, and reads
     like a text).
   - **Code decides first.** A failed tool or hand-off check fails Tools; any other failed check
     fails Answer (a price the tool returned but the AVA said wrong included); a text finding
     fails Tone. The judge never overrules what was checked. Any failed result fails the
     conversation, and each fail quotes the AVA's words at their turn, except a result code
     already failed: it stands on the check (a tool never called has no turn to quote).
   - **Tone fails on a reply that does not fit a text**: one worded for a call ("Thanks for
     calling", "Please hold"), with markdown or lists, or too long for a text. Such a finding is
     fixed in the AVA's instructions, not in the message flow.
   - **The greeting first.** The AVA may answer the first text with only its greeting, and the
     next line is then sent. That alone is not a finding, except in a scenario whose test set
     sets `firstReplyActs`: there the first reply must act on the first text, and a greeting
     alone fails that check.
   - **Through a voice bot flow, the tool texts "Hi" first.** The AVA behind a voice bot flow
     answers whatever text opens a conversation with its greeting alone, and never acts on that
     text later (tested 2026-12-15: a full request as the first text got the greeting, and "Did
     you get my message?" after it got the greeting again, with no tool called). So a scripted
     round through one sends the tool's own "Hi" first, marked as the tool's in the files, the
     judge's brief and both reports, and the script's lines follow it; the experience signals
     and the checks count from the customer's first text. The scan says so for a voice bot flow.
     Tell the user the finding behind it: a real customer who texts this flow loses their first
     text and has to say it again. That is how the flow is built, not the AVA's instructions. A
     round opened before this (its plan names no `botFlowKind`) still sends the script alone.
   - **"The customer went off script"**: in a played round, a conversation where the customer
     did not keep to its brief is the customer's fault, never the AVA's: say so, and offer to
     play that scenario again (`--only`, a new round with its own question).

## 6. The results file

```bash
uv run th <ID> sms-report --ava <key>
```

It writes one HTML file and prints where it is. `--round R01` picks an earlier round;
`--out <file>` another place. Say the path and open it for them (`open <path>`). It holds the
result, each scenario, and each conversation with its findings and its transcript: it opens
anywhere, with nothing beside it.

The transcripts are the test conversations' own. Whether the file leaves this machine is their
decision: say so, and never send or upload it yourself. Never quote a conversation into the chat
beyond what a command printed.

## Stopping a round early

Played: stop the customer subagents that are still running, then end each conversation still
open with step 4's `sms-close`, `--why "stopped by the user"`. Scripted: send `sms-play` one
interrupt, never more: one Ctrl-C in a terminal, or for a background command
one `kill -INT` of its process. Check after a minute that it has ended; if not, tell the user
and ask what to do. Never follow it with a plain kill or `kill -9`. Then go on from step 5.4 with
what was played, when they want its result.

## After the test

- **A finding is advisory.** The AVA is its owner's to change, not this skill's. After a change
  reaches customers (a new ProductionReady version), name the AVA again (step 2), check the test
  set against it (step 3.3) and run a new round, with its own question.
- **Turning it off.** The listing deletes nothing:
  `uv run th <ID> sms-cleanup --ava <key>`. Read back each line: what it would end, delete and
  keep. Ask in one message: the command with `--confirm-delete`, the org, each object it will
  delete and each it will leave, and why. On a yes, run it with `--confirm-delete` and read back
  each line. It deletes only what this project's records say it created, by id; the flows named
  with `--bot-flow` and `--inbound-flow` are never deleted.
- **What stays.** The test conversations stay in the org under its retention policy. The project
  folder, its rounds and its results files stay on this machine.

## Never

- Run any command before the user said yes to the disclaimers (step 1).
- Run it in an org recorded as `production`, or look for a way round that refusal.
- Pick the AVA by its name, or a flow yourself; publish, edit or copy either.
- Add to the test set, or run a test set the user has not seen as the tool lists it.
- Send texts you wrote as scripted: a scripted round sends only the customer's own lines.
- Write a customer's text in this session: no `sms-turn` of your own.
- Write a verdict in this session: no answer file of your own, no change to a judge's answer,
  no verdict from reading a conversation yourself.
- Give a customer anything but its brief's path, or a judge anything but its brief's path and
  its answer file's path.
- Run more than 4 customer or judge subagents at once.
- Reuse an earlier yes for another round.
- Ask for the org's credentials in the chat, or open a file that holds them.
- Pass `--confirm-apply` or `--confirm-delete` without a yes to a question that named that
  command, the org and each object.
- Send, upload or publish the results file, or quote a conversation beyond what a command
  printed.
- Say a passing test certifies the AVA, or that it tested the carrier or an SMS number.
