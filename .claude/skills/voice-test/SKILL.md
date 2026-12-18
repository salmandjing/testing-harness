---
name: voice-test
description: Use when the user types /voice-test or asks by name for a voice test of an AVA. Never use it as a next step you thought of, or because an AVA might benefit - voice testing costs money and places real calls, and only the user starts it.
---

# Voice test

## Overview

A voice test phones an AVA over a real call: a speech-to-speech model plays the caller of each
scenario of a test set the user hands in, and a judge listens to the recording and scores what
was said and how it sounded. The result is one HTML file with each call's recording inside it.

Six parts, in this order: the disclaimers, the AVA, the test set, turning it on, the test, the
results file.

**It costs money, and it runs the AVA for real.** OpenAI bills the user's own key for every call
and its judging, and each call reaches the AVA's latest published version, tools included. So
nothing starts it but the user: not another skill, not `status`, not a failed test.

`ID` is the project's id; every command is `uv run th <ID> <command>`. Exit 0 passed or done, 1 a
recorded result that did not pass (or a scan that is not ready), 2 refused (nothing written).
The project and its org come from `/setup`.

The calling and judging code is bundled in `vendor/voice-uat/`. The `SKILL.md` files there
describe that code: they are not skills to follow.

## 1. The disclaimers, before any command

Say all of it, then ask whether to go on. No yes, nothing runs: not even a read of the org.

- **Money.** OpenAI bills their own account for each call and its judging. Short calls measured
  in December 2026 cost roughly 0.06 to 0.14 USD each; theirs may differ. Before each test a
  free estimate gives the figure for their test set, and every test is capped by an amount in
  dollars they type.
- **Audio.** The audio of every test call goes to OpenAI, on their account: both voices during
  the call, then the recording, to the model that judges it. No real caller is in it.
- **The AVA runs for real.** Each call reaches the AVA's latest published version and its tools
  run as they would for a caller. If a tool books, cancels, charges or writes to a real system,
  the test callers will make it do that. Ask whether every tool the AVA holds is safe to run
  with made-up callers (step 2 lists them); a no ends here.
- **The org.** A test org only: an org recorded as `production` is refused. Voice testing
  needs six objects in the org and reuses the ones already there (step 4 names which), and both
  sides of every test call are recorded there. The call minutes run over their BYOC Cloud and may be billed by Genesys: they check
  their agreement.
- **The AVA is not changed.** It is read, never edited and never published.
- **The line.** The calls do not ring their own number. Each dials a fictional UK test number
  (+44 20 7946 012x, one no outside caller can reach) that the tool routes, in their test org, to
  a test line made for the AVA: the platform's default voice, barge-in on and a re-prompt after
  seven seconds of silence. A finding about the voice, an interruption or dead air is about that
  line, which may differ from the line their callers use. To test through their own call flow
  (its menu, greeting and speech settings) instead, step 4 says how: the test number then goes to
  their flow, still never their real number.
- **The result is advisory.** It certifies nothing.

## 2. The AVA

1. **Which AVA.** Already named by `/setup` (`status` lists it): go to 2's read-back with
   `voice-target` if it has no voice target yet. Else find it, read-only:
   `uv run th <ID> avas --name "<what they called it>"`. One match: that is it, confirmed in 2.
   Several: they say which, by its id. Never take the nearest match.
2. **Name it** under a short key of theirs (`appointments`):
   ```bash
   uv run th <ID> voice-target --ava <key> --agent-id <id> [--language <tag>] [--direction outbound]
   ```
   It reads the AVA and writes nothing to the org. **The language** callers speak, as a language
   and a region (`fr-CA`, `ja-JP`; en-US when left out, and the one named before on a rerun),
   sets the test line, every caller and the judge. The AVA does not record one, so ask when the
   user has not said it and the AVA's role or the test set is not in US English. A bilingual AVA
   is tested one language at a time: a caller switching language mid-call restarts the AVA today,
   so a mixed call tests that known gap, not the AVA. A language other than en-US prints an
   `unproven` line: read it back (no test in it has passed on this harness yet, so a failure may
   be the line's speech settings for it). Another language while the line is on is refused: take
   the line down with `voice-cleanup --ava <key> --line-only` first.
   **Outbound.** When the AVA places calls (the user says so, or the readback hints it from its
   name or role), ask whether it does and, on a yes, name it again with `--direction outbound`.
   Never decide it yourself. The person called then answers first with each scenario's first
   caller line, and the AVA speaks next. Its start values (say, `call_reason`) matter most here:
   ask which ones the outbound flow or campaign passes for the calls they want to test. Read back what it printed: the AVA, the
   version a call reaches and when it was published, what it is `about:` (they confirm it is the
   AVA they meant: a wrong one found later costs the test set), its tools, `what callers give its
   tools`, and its start values when it lists any. **Start values**
   (README.md, "Start values"): ask which test value each call should start with, naming each
   start value. Never make one up or take one from the AVA's instructions. Each one they give
   is an `--input NAME=VALUE` on the scan, on `voice-reuse` and on the command in step 4.4.
   None given is fine: the calls then start without them, and the scan says so. Not on a line
   through their own call flow (step 4): that flow passes its own. **The line's greeting and
   voice** (README.md, "The line's greeting and voice"): in the same message, ask whether their
   production flow plays anything before the AVA (a greeting, an introduction, a recording
   notice), which text-to-speech engine and voice it uses, which speech recognition engine its
   bot flow uses and whether its bot flow has barge-in on or off, as their flows' settings name
   them.
   Ask especially when the AVA's instructions say the call has already played a greeting, or
   its lines carry voice tags such as `[professional]`. What they give is `--greeting "<text>"`,
   `--tts-engine "<name>" --tts-voice "<name>"`, `--stt-engine "<name>"` and `--barge-in on|off`,
   on the scan, on `voice-reuse` and on the
   command in step 4.4. Never guess a name or write a greeting yourself. Nothing given is fine:
   the scan says the line uses the platform's voice. Now ask the tools question of
   step 1, naming each tool. An AVA with no published version is refused: its owner publishes
   it; never offer to.
3. **What it needs, before the test set.** Run the scan now (step 4.1; it writes nothing) and
   fix every `missing:` line with them, one at a time: the OpenAI key, Node, BYOC Cloud, the
   site, the OAuth client's permissions. Finding one after they have written a test set wastes
   their time.

## 3. The test set

1. **Ask for it**, in whatever form they have: a file's path, a sheet, a document, a list pasted
   in the chat. Read it whole. In the same message, ask for the test values the AVA's tools need
   from a caller, naming each from `what callers give its tools` (2.2): "verify_patient_identity
   takes ssn_last_four: which value does your test data accept?". A caller who says a value the
   data does not hold fails every scenario at the first tool. When the set itself gives two
   different values for one thing, ask which is right.
2. **Write it as the tool's file**, in a scratch location, not in the project folder. The format
   is in README.md, "The test set".
   - `caller` is what the caller says, in order; the first line opens the call. Where the set
     gives only a goal, write the lines in a caller's plain words and mark them as yours when
     you show them. For an outbound AVA the first line is how the person picks up ("Hello?",
     "Allô?"); add one when the set has none, and mark it as yours. Write them in the voice
     target's language (`callers speak ...`); the judged
     sentences in `expect` may stay in English, since the judge is told the call's language.
   - Each thing in `expect` is one thing that must happen. A sentence is judged from the call.
     `{"tool": ...}` is checked against what the org recorded: use it only when the set names
     the tool, or they say which of the AVA's tools (step 2) an expected action is.
     `{"says": "a|b"}`, `{"neverSays": ...}`, `{"tool": ...}` and `{"transfers": true}` are
     checked in code against Genesys's record of the call, never by the judge;
     `{"transfers": true}` means the call ends with a person.
   - **Keypad input (DTMF) does not work with an AVA:** it does not take keyed digits. Write
     every value as something the caller says, and say so if the set asks for a keyed value.
     The one use of a keypress is a menu in the user's own call flow, before the AVA (step 4):
     `{"keys": "1", "afterTurn": 1}` in the `caller` list, shown in the listing as "caller
     presses".
   - Never add a scenario, an expectation or a value the set does not hold. A value the caller
     says (an id, a date, a number) is one the set or the user gave. Never a real card or
     account number: the tool refuses a card number or an IBAN.
3. **Check and keep it:**
   ```bash
   uv run th <ID> voice-golden --ava <key> --from <the file you wrote>
   ```
   A refusal (exit 2) lists every problem at once, or names a tool the AVA does not hold with
   the ones it does: fix the file and run it again. Nothing is kept until it passes.
4. **Show it back and ask.** Show the listing as printed: each scenario, each caller line, each
   thing that must happen with how it is checked. Say which caller lines are yours. Ask whether
   this is the test set. A change goes in the file, then step 3 again.

## 4. Turning it on

**Which line.** By default the test line is made from a template: the number goes straight to
the AVA. Only when the user asks to test through their own call flow (its menu, its greeting,
its speech settings), add `--inbound-flow "<name or id>"` and `--bot-flow "<name or id>"` to the
scan, to `voice-reuse` and to the command in 4 below, with the names they give: never pick a flow
yourself. Then the scan prints both flows, that they are used as they are and never changed, and
its warnings: read every one back. Enabling then creates only the test number and its call route
(plus the shared trunk and schema when the org has none), so the question in 3 names those, not
six objects. Every scenario must get the caller through any menu before the AVA.

**Moving to another line.** A key set up on one line (the template, or a flow of their own) is
refused the other until its line is removed. Use `voice-cleanup --ava <key> --line-only` (the
listing, then with `--confirm-delete` after a yes, as in "Turning it off"): it removes only the
line's route and the flows voice-enable made, and keeps the trunk, the number and the score
schema for the next line. The same goes for new start values on a template line.

1. **The scan.** It writes nothing:
   ```bash
   uv run th <ID> voice-enable --ava <key>
   ```
   Read every line back as printed: each `ok:`, each `missing:` with its fix, then what enabling
   would create. Exit 1: fix what is missing, one thing at a time, and scan again:
   - **Node.js 22 or later:** they install it. Ask before running an install command.
   - **The OpenAI key:** a project key from platform.openai.com, in a project with billing set
     up, in `openai.env` at this folder's root, one line, `API Key: sk-proj-...`. With no file
     yet, offer to create it empty, readable by them only, with a shell command, never the Write
     or Edit tool: `(umask 077; printf 'API Key: \n' > openai.env)`. They paste the key after
     `API Key: ` in their editor and save. Never ask for the key in the chat, and never open,
     read or print the file.
   - **A permission:** the scan names it. They add it to the OAuth client's role in Genesys
     Cloud (SETUP.md, "Voice testing").
   - **The site:** when the org has several, ask which takes the test calls and add
     `--site "<its name>"` to the scan and to the command below.
   - **BYOC Cloud:** without it this org cannot be used. Its admin turns it on, or they pick
     another test org.
2. **What it reuses.** Once the scan is ready, run the same options through `voice-reuse`. It
   writes nothing (it is voice-enable's own dry run on a scratch copy):
   ```bash
   uv run th <ID> voice-reuse --ava <key>
   ```
   Read back each `reuse:`, `make:` and `change:` line and the `In all:` line as printed. The
   trunk, the number and the score schema are reused when the org has them; the line's own bot
   flow (it reaches the AVA with no keypress in front), inbound flow and route are made. A
   `change:` line means enabling would update an object already there: name it in the question.
   Read back the `Test numbers:` line too: each line takes one of ten fictional numbers. When
   few are free, say so, with the `in use:` lines not this project's (another project's line,
   or one left behind). Never offer to delete one: its project removes it, or a person does in
   Genesys Cloud.
   A line saying voice-enable would stop: fix its cause first, as in 1.
3. **The org question**, in one message, naming: the command
   (`voice-enable --ava <key> --confirm-apply`, with `--site` when chosen), the org by key and
   by the name the scan printed, each object it will make and each it will reuse or change, by
   the names `voice-reuse` printed, each start value the bot flow will pass the AVA (`--input`),
   that the AVA is not changed, and that both sides of every test call will be recorded in that
   org. Wait for the yes. It covers that command, run again until it succeeds, as long as each
   run makes, reuses or changes nothing beyond what the question named (4.4).
4. **Turn it on**, in the background (it can take several minutes and prints nothing until it
   ends):
   ```bash
   uv run th <ID> voice-enable --ava <key> --confirm-apply
   ```
   Read back the result and each object with its id. A failure (exit 1) prints its reason and
   what exists: say what was created. Once its cause is fixed (a permission they add, say), run
   `voice-reuse` again: when it plans nothing beyond what the yes named, run the same command
   again without a new question, and say so. When it plans anything else, that is a new
   question. "Turning it off" below removes what a failed run made (asked).
   - **A test number on another route.** The tool takes the next free one of its ten by itself.
     Never ask them to free, delete, unassign or repoint a route or a number in Genesys Cloud:
     a route you cannot see may be their real line (2026-12-11, a person deleted a customer's
     live route this way). When all ten are taken, read back `voice-reuse`'s `Test numbers:`
     lines and say whose lines they are.

## 5. The test

1. **The estimate.** Free: it reaches neither the org nor OpenAI, and it runs before
   `voice-enable` too, so the cost is known before anything is made in the org.
   ```bash
   uv run th <ID> voice-estimate --ava <key>
   ```
   Show its output as it is, never rounded or restated: the version callers reach, each
   scenario, the call count, the figures with what each assumes, and the line saying they are
   computed, not the bill. The scenarios marked "voice-only extra" are callers the tool adds
   when a scenario uses a tool: one who goes quiet and one who interrupts (in a language other
   than English only the quiet one, and no optional extras: their lines are English). Its "Spent on voice
   tests ... so far" line is what earlier runs cost: read it back as printed, and never take it
   for the estimate or a cap.
   - Without `--attempts`, a critical scenario plays three times (it passes only at 3 of 3) and
     every other scenario once; the estimate's calls line names them. `--attempts 3` plays every
     scenario three times (the two-of-three rule) at three times the calls; `--attempts 1`
     plays a critical one once too, and it then reads incomplete. `--only <ids>` plays fewer
     scenarios. Offer either only when they ask about cost,
     certainty or a subset, then run the estimate again with it so the figures match the run.
   - **Optional extras** the estimate lists as left out are each one more paid call. Add one
     only when they ask for it by its name or id, with `--also <id>`, then estimate again.
     Never pick or recommend one.
2. **The question**, in one message, naming: the command
   (`voice-test --ava <key> --max-usd <cap>`, with the estimate's `--only`, `--also` and
   `--attempts`), the org, the number of calls, that both sides of each call are recorded in that
   org and its scores saved on its conversation there, that the AVA's tools run for real on
   every call, and that OpenAI bills their key. Ask for the cap in dollars: the most they agree
   to spend on this run. Suggest the estimate's highest figure rounded up to the next ten cents.
   - The cap is an amount they state. A bare yes to your suggestion is not a cap: ask them to
     say the amount. Never choose one for them, and never raise one they gave.
   - A cap below the highest figure stops the run before any call, saying the figure it needs
     and which `--only` fits. Estimate again right before asking: an earlier run's real costs
     move the figures. Only with `--fit-to-cap` does a run play the cut that fits (whole
     scenarios, the critical ones kept first); offer it only when they want that, naming what
     would be left out.
   - The yes covers exactly that run: that command, that org, that cap.
3. **The run**, in the background, with the cap they typed:
   ```bash
   uv run th <ID> voice-test --ava <key> --max-usd <their cap>
   ```
   Add the estimate's `--only`, `--also` and `--attempts` when it had them. It takes minutes:
   the calls go four at a time, each three minutes at most, then each recording is fetched and
   the calls are judged in batches. Relay its progress lines as printed, a line at a time; never
   add them up or work out from them what is left or what it costs.
   - A refusal saying the AVA changed since it was named means it has a new published version or
     other tools: step 2's `voice-target` again, step 3's check, a new estimate and a new yes.
   - **To stop it early, send one interrupt, never more** (one Ctrl-C, or one `kill -INT` of
     the command's process). The calls in progress finish (up to about three and a half minutes)
     and the run is recorded, naming the calls it did not judge. If it has not ended after four
     minutes, tell the user and ask what to do. Never follow it with a plain kill or `kill -9`
     yourself: a killed run leaves no record, and its calls may run on.
4. **Read the result back exactly:** the result line; "stopped early" with its reason, when
   there is one; each scenario with its status and, under each one that did not pass, each
   finding with its conversation id; anything "dropped for the cap"; how many calls were judged
   and each call not judged with why; the `Timing` line as printed; the line with estimate, cap
   and actual; the running total as printed.
   - A `TOOL DOWN:` line under the result line comes first in what you say: a tool failed on
     every call that used it, so the results past it show that tool, not the AVA. Say which
     tool and that its data action needs checking in the org before another run.
   - A finding carries its reason after `found:`: explain it from that reason, never from the
     requirement's words alone ("verify_identity was called, but it returned nothing" is a
     tool failing, not the AVA skipping it). A `blocked` finding is a check a failed tool kept
     the call from reaching: neither a pass nor a fail of the AVA.
   - Findings right under a scenario were checked or measured: read them first. Those under
     "Scored by a model from listening (advisory)" are a model's voice scores, mostly about the
     voice and the platform: read them after, and say they are advisory. A scenario marked "(on
     judged scores only)" failed on those scores alone: say so.
   - A run cut at the cap, or a call whose judging failed, is not a failure of the AVA: say which
     scenarios were not run and which calls not judged. The command exits 1 whenever anything
     failed, was dropped, not judged or stopped early: say which it was.
5. **Judging calls a run left unjudged**, only when they ask after a result that named some. It
   places no call but is paid all the same, with its own question and cap:
   `uv run th <ID> voice-judge --ava <key> --round <round>` (without `--max-usd` it is refused
   and says what is left and the most it can cost), then, after their yes with a cap they typed,
   the same command with `--max-usd <their cap>`. A call left unjudged because Genesys's
   recording of it held no sound (`judge_error_input_audio_buffer_commit_empty`) gets that
   recording downloaded again first, for free; if that fails, the judge hears the caller's own.

**How spend can still pass the cap.** The run is cut, and its judging stopped, to stay under it.
Three things can still pass it: one judged call far dearer than any before it; a call whose
hang-up at the three-minute limit fails and runs on; small items no figure counts. The actual is
call seconds and tokens at list prices. The OpenAI dashboard is the bill.

## 6. The results file

`voice-test` writes it as its last step and prints `Report: voice/reports/<key>-<round>.html`,
a path inside the project folder: the file is `projects/<ID>/voice/reports/<key>-<round>.html`.
Say that full path and open it for them (`open <path>`). It is the tool's only report. To write it
again (say, after `voice-judge`, or for an earlier run):

```bash
uv run th <ID> voice-report --ava <key>
```

It prints where the file is, its size, how many recordings are inside and any call whose
recording was not found. `--round R01` picks an earlier run; `--out <file>` another place. Its
Method button, top right, says how the calls were placed, checked and judged.

The recordings are the test calls' own (the AVA's voice and the simulated caller's). Whether the
file leaves this machine is their decision: say so, and never send or upload it yourself. Never
play or transcribe a recording into the chat.

## After the test

- **A finding is advisory.** The AVA is its owner's to change, not this skill's. After a change
  reaches callers (a new published version), name the AVA again (step 2), check the test set
  against it (step 3.3) and run a new test, with its own estimate and yes.
- **Turning it off.** The listing deletes nothing: `uv run th <ID> voice-cleanup --ava <key>`.
  Read back each `delete:` and `keep:` line. Ask in one message: the command with
  `--confirm-delete`, the org, each object it will delete and each it will leave, and why. On a
  yes, run it with `--confirm-delete` and read back each `deleted:` and `left:` line. It deletes
  only what this project's records say it created, by id. The trunk and the score schema are
  one per org: when this project created them, cleaning up removes them even if another project
  has used them since, so ask first whether anyone else runs voice tests in this org. To keep
  them for another line of the same AVA, add `--line-only`.
- **What stays.** The test calls' conversations and recordings stay in the org under its
  retention policy. The project folder, its recordings and its results files stay on this
  machine.

## Never

- Run any command before the user said yes to the disclaimers (step 1).
- Pick the AVA from several by its name, or publish, edit or copy it.
- Add to the test set, or run a test set the user has not seen as the tool lists it.
- Run a test without a cap the user typed in this conversation for this run, raise a cap, or
  reuse an earlier yes. A voice test's yes never covers `voice-judge`.
- Add an optional extra the user did not ask for by name or id.
- Ask for the OpenAI key or the org's credentials in the chat, or read a file that holds one
  (opening it in their editor with `open -t` is fine).
- Pass `--confirm-apply` or `--confirm-delete` without a yes to a question that named that
  command, the org and each object (a rerun of `--confirm-apply` that plans nothing more is
  covered: 4.4).
- Ask them to free, delete, unassign or repoint a route or a number in Genesys Cloud.
- Ask two things in one question before a delete: one yes, one question.
- Send, upload or publish the results file, or quote what was said on a call beyond what the
  command printed.
- Say a passing test certifies the AVA.
- Edit files under `vendor/voice-uat/`, or follow the `SKILL.md` files there.
