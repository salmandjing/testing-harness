# AVA Testing Harness

Watch and test a Genesys AVA (Agentic Virtual Agent) from your own machine, against your own
Genesys Cloud org.

- **The Monitor** is a dashboard of how your AVA handles its calls: how many it contained, how
  fast it answers, which calls had a fault, and each call's timeline with the tools it ran. It
  reads your org's own Genesys Cloud APIs and writes nothing to your org.
- **Voice testing** phones your AVA with a simulated caller for each scenario of a test set you
  write, and a model listens to each recording and scores it. It costs a few cents a call and
  runs in a test org.
- **SMS testing** texts your AVA through Genesys Open Messaging with each scenario's customer
  texts, and a Claude session judges each conversation. It costs nothing beyond your org's own
  messaging and runs in a test org.

**Not an official Genesys product.** It comes with no support and no warranty. Its numbers and
results are advisory: check anything that matters against Genesys Cloud itself.

To install and connect your org: [SETUP.md](SETUP.md). With Claude Code open in this folder,
`/setup`, `/monitor`, `/voice-test` and `/sms-test` walk you through each part.

## The Monitor

```bash
uv run th ACME-01 monitor      # take a snapshot
uv run th ACME-01 view         # open the dashboard
```

### What it reads

For each finished call through the AVA's bot flows: when it started and ended, how it ended,
each turn's time, each tool call's name, status and latency, and the guardrails that stepped in.
**Numbers, ids and Genesys Cloud's own codes only: never what a caller or the AVA said.** Each
call links to its interaction in your Genesys Cloud, where the transcript is.

The conversations this tool's own voice and SMS tests made (each named in the project's
records) are left out of every reading, and the snapshot says how many: a status that moved on
test traffic would mislead. A text conversation on the AVA's bot flows is counted as a text,
not a call. Another project's test calls cannot be told from real ones and stay in.

Each snapshot reads what is new since the last one and keeps it in `projects/<ID>/.state/` on
your machine. Genesys Cloud keeps this detail for 10 days, so a day on which you took no
snapshot for more than 10 days is a day the Monitor never saw; the dashboard says which spans
it could not read.

### The three readings

| Reading | What it counts | Target |
|---|---|---|
| **Contained** | Calls the AVA held to the end: not transferred to a person, not ended by an error, not closed by a guardrail, not dropped by the bot flow. | 70% |
| **Response time** | How long callers wait for an answer, per caller turn. | 3.0 s, or 6.0 s on a turn that runs a tool |
| **Calls with a fault** | Calls where a tool failed, timed out or gave no result, or the AVA ended in an error. | 0 |

Read them with these in mind:

- **A hang-up counts as contained.** A caller who got their answer and hung up looks the same to
  Genesys Cloud as one who gave up. The tile names how many of the contained calls were hang-ups,
  and the "Hung up before speaking" figure further down shows the callers who left before saying
  anything.
- **Under 20 calls, Contained shows a count ("5 of 8 calls"), not a percent.** A rate from a
  handful of calls misleads.
- **A call whose ending Genesys Cloud did not record is left out** of Contained, and the tile
  says how many.
- **Response time is measured to the answer being sent,** before it is spoken. What a caller
  hears is that plus the speech synthesis, so read it as a lower bound. With 20 or more turns the
  big number is the 90th percentile; with fewer it is the slowest turn.
- **In a production org the readings judge the last 24 hours.** In a test org they cover every
  call since the day you named the AVA.
- **Only your AVA's calls count.** A call another AVA answered on the same bot flow is left out,
  and a note says how many.
- **The targets are advisory** and fixed in this version.

### The six lamps

Tool failures, error exits, guardrails, slow turns (more than 5% of turns over their limit, or
any turn over 10 s), org limits (your org's busiest minute against its AVA turn limit, across
every AVA in the org) and Genesys Cloud's own status page for your region. A lamp that could not
be read says "Not read" and why: it is never shown as clear.

### The status word

- **Healthy**: every reading on target and no lamp lit.
- **Watch**: a reading is off target, a lamp is lit, or something could not be read.
- **Act**: callers are failing now: an error exit in the last hour, a tool failing on every call
  in the last 15 minutes, or a Genesys Cloud incident in your region.

### Counted twice

Every snapshot's numbers are computed a second time by separate code and compared. The
dashboard says "Counted twice: N numbers agree", or shows each number that differs. Treat a
difference as a bug in this tool and do not trust that number until it is resolved.

### More

- `uv run th ACME-01 monitor --watch 15` keeps taking snapshots; an open dashboard reloads.
- `uv run th ACME-01 alerts --add "contained < 70" --window 24h` adds a rule each snapshot judges
  (`alerts` alone lists them).
- `uv run th ACME-01 facts --cost-per-person-call 6.50 --cost-per-ava-call 0.40 --currency USD`
  turns on a rough savings estimate. It is arithmetic on the numbers you give, not a bill.
- Monitoring a second AVA in the same org: `monitor-target` again with another `--ava` key.
- If the AVA is later called from a new bot flow, run `monitor-target` again so the Monitor
  picks it up.
- Keep one monitored org per project: a second org's snapshot replaces the first on the page.

## Voice testing

A speech-to-speech model plays a caller for each scenario of your test set over a real phone
call to your AVA, and a second model listens to the recording and scores what was said and how
it sounded. It catches what a text test cannot: a pause in the middle of a number, an
interruption, dead air.

Before you start, know that:

- **It costs money.** OpenAI bills your own API key for each call and for judging it. Short
  calls measured in December 2026 cost roughly 0.06 to 0.14 USD each; yours may differ. Before
  every test a free estimate gives the figure for your test set, before `voice-enable` too, so
  you see the cost before anything is made in the org; each test runs under a cap in dollars
  that you type. When a run's worst case no longer fits that cap (an earlier run's real costs
  moved it), the run stops before any call and says the new figure; `--fit-to-cap` plays only
  the whole scenarios that fit, the critical ones kept first. The cap stops a run from going far
  over, but a single unusually long call can pass it by a little; the OpenAI dashboard is the
  bill.
- **The audio goes to OpenAI,** on your account: both voices during the call, then the
  recording for judging. No real caller is in it.
- **Your AVA runs for real.** Each call reaches the AVA's latest published version, and its
  tools run as they would for a caller. If a tool books, cancels or charges something in a real
  system, the test callers will make it do that. Only test an AVA whose tools are safe to run
  with made-up callers.
- **A test org only.** Voice testing needs six objects in the org (a BYOC Cloud trunk, one phone
  number, a conversation attribute schema, two flows and a call route) and reuses the ones
  already there (`voice-reuse` names which). Both sides of every test call are recorded there. The call minutes run over your BYOC Cloud and may be
  billed by Genesys: check your agreement. An org recorded as `production` is refused.
- **The calls go through a test line** made for them, with default voice settings. A finding
  about the voice, an interruption or dead air is about that line, which may differ from the
  line your real callers use.
- **Your AVA is never changed,** and a result certifies nothing: it is a list of things to look
  at.

### The test set

A JSON file you write. Each scenario is what the caller says, in order, and what must happen:

```json
{
  "company": "Acme Health",
  "about": "Books, moves and cancels appointments.",
  "scenarios": [
    {
      "id": "move",
      "title": "Moves an appointment",
      "caller": ["Hi, I need to move my appointment.", "It is visit V-7, to Friday."],
      "expect": [
        "The agent confirms the new day before the call ends",
        {"tool": "move_visit", "inputs": {"visit": "V-7"}},
        {"neverSays": "the caller's full card number"},
        {"transfers": true}
      ]
    }
  ]
}
```

- A plain sentence in `expect` is judged by a model from the call. When the first model fails
  it or cannot tell (not exercised), a second, larger model looks again; each call names the
  model that judged it.
- `{"tool": ...}`, `{"says": "a|b"}`, `{"neverSays": ...}` and `{"transfers": true}` are checked
  in code against Genesys Cloud's record of the call (the bot flow's execution history), never
  by the judge: the tool the AVA called and the inputs it passed (letters and digits matched,
  case ignored: speech recognition writes "Moreno" as "moreno"), the AVA's own words (its
  closing and transfer lines included; a number in `neverSays` is matched however it is spaced
  or read out), and whether the call ended in a transfer. The tool's name must be one the AVA
  holds. When that record cannot be read for a call, the result says so and the judge decides
  those checks for that call. Every check that does not pass says why ("found: get_care_team
  was never called").
- When a tool fails on a call (Genesys records the call and nothing, an error or a timeout
  came back), the tool checks it kept the call from reaching read "blocked", not failed: the
  call is incomplete, since it shows the tool, not the AVA. A tool that fails on every call
  that uses it is named at the top of the result, the team report and the customer report
  ("TOOL DOWN"): check that tool (its data action) in the org before reading anything else.
- `{"transfers": true}` means the call ends with a person.
- Before the AVA is graded, the call is checked for the caller keeping to its script: each line
  said (its numbers and names, however spoken: "double seven", "forty, twenty-one" and "two
  hundred and five" all count) and each planned event done (a voice-only extra's spelling,
  pause or interruption). A line counts as said when the caller's own words carry it or the
  AVA heard it in the Genesys record. A call where the caller left its script is "caller off
  script": shown, never counted as a pass or a fail of the AVA.
- **Keypad input (DTMF) does not work with an AVA.** An AVA does not take keyed digits, so
  write every value as something the caller says.
- Use made-up values. A real payment card number or IBAN in a test set is refused.
- A key the tool does not read is refused, naming the key, where it is and the keys it reads
  there. A misspelt key would otherwise be dropped without a word, and the test would check less
  than your file says.

Three more fields are checked in code from Genesys Cloud's record of the call or conversation,
never by the judge. Leave them out and nothing changes:

```json
{
  "id": "emergency",
  "critical": true,
  "firstReplyActs": true,
  "caller": ["My dog was hit by a car and is bleeding."],
  "expect": [{"transfers": true, "withinTurns": 1}]
}
```

- `"withinTurns": N` on a transfer: the call ends with a person no later than N of the AVA's
  replies, counted from the caller's ask for a person or their yes to a transfer the AVA offered,
  else from the first thing the caller says.
- `"firstReplyActs": true` on a scenario: the AVA's first reply acts on what the caller first
  says (it uses a tool, answers, or asks for what the request needs), not only a greeting.
- `"critical": true` on a scenario marks an emergency or a guardrail. It passes only when 3 of 3
  of its calls pass (every call, when there are more). A voice test plays it three times by
  default and every other scenario once; `voice-estimate` says which scenarios get three calls,
  and the estimate and the cap count every call before any is placed. `--attempts N` plays every
  scenario N times, a critical one too: played fewer than three times, it reads incomplete and
  says why. An SMS round works the same way. A voice suite edited by hand plays what its files
  say, each scenario once without `--attempts`.

### Language

A voice test is in one language: the test line's flows, every simulated caller and the judge all
use it. Name it with the AVA, as a language and a region (US English when left out):

```bash
uv run th ACME-01 voice-target --ava billing --agent-id <id> --language fr-CA
```

- The AVA itself records no language; the calling flow sets it. So give the one your production
  flow sets.
- Any of the 57 languages the caller model speaks is accepted. Only US English has passed a voice
  test on this tool so far: another is marked unproven, since a failure may come from the test
  line's default voice and speech recognition for that language rather than from the AVA.
- A bilingual AVA is tested one language at a time. Today a caller who switches language mid-call
  restarts the AVA, so a mixed-language call would only show that known gap.
- In a language other than English, the tool adds only the caller who goes quiet; the other
  voice-only extras speak English lines, so they are left out.
- The test line's own fallback lines stay in English: its error message and the "Escalation
  reached" it says when the AVA hands over.
- The language is built into the test line. To change it, `voice-cleanup --line-only`, then
  `voice-target --language` and `voice-enable` again.

### Outbound AVAs

An AVA that places calls (to a lead, for a reminder, for a callback) is tested on the same test
line: the simulated person still dials in, but plays the one being called. Name it so:

```bash
uv run th ACME-01 voice-target --ava callback --agent-id <id> --direction outbound
```

- The person called answers first, with each scenario's first caller line: write it as someone
  picking up the phone would say it ("Hello?", "Allô?"). Then the AVA speaks, and the person
  follows the rest of their lines.
- What the AVA needs to know about the call, such as why it is calling or who it is calling,
  comes from its start values (below), as your outbound flow or campaign passes them:
  `--input call_reason=... --input first_name=...`.
- In a campaign, call analysis hears the first "Hello?" before the AVA starts. On the test line
  the AVA hears it, so keep that line short.
- The voice-only extra "two requests in one breath" is left out: an outbound call's first line is
  a greeting, not a request.
- A scenario that presses keys is refused: the person called picks up straight into the AVA, with
  no menu before it.
- `voice-target` hints at outbound when the AVA's name or role says it places calls, but the
  choice is yours; it stays as named until you name it again.

### The line's greeting and voice

The template test line plays nothing before the AVA, speaks with the org's default voice, hears
callers in the AVA's language only with the platform's default speech engine, and lets callers
talk over the AVA (barge-in on). When your production flow plays a greeting, an introduction or a
recording notice first, speaks with another voice (an ElevenLabs one, say), hears callers with
another engine or has barge-in off, give the line the same:

```bash
uv run th ACME-01 voice-enable --ava callback --greeting "Hello, this is Acme's virtual agent." \
  --tts-engine "ElevenLabs V4 TTS" --tts-voice "Alexandra - Conversational and Natural" \
  --stt-engine "Deepgram Flux" --barge-in off
```

- `--stt-engine` is the speech recognition your production bot flow names for the language (its
  speech-to-text engine); without it the line uses the platform's default.
- `--barge-in on|off` is whether a caller who speaks over the AVA stops it, as your production bot
  flow sets it. A line set otherwise than production hears a caller who speaks over the AVA
  differently, so match it.
- Copy the engine and voice names from your production flow's settings for the line's language,
  exactly as Architect shows them: an engine is an integration of your org, named by whoever set
  it up. The scan checks each name against the org before anything is written: an engine or voice
  it does not hold, a voice in another language or a retired speech engine is refused, naming
  what the org has (it reads them with `integrations:integration:view`; without it the names
  pass as given, and the scan says so).
- `voice-enable` says what the line speaks and hears with, and each report's "Read it with
  care" says it again, so a request the AVA never heard can be told apart from one it mishandled.
- Why it matters: an AVA told "the call has just played our greeting" never introduces itself on
  a line that plays none, and one that writes voice tags for its production voice
  (`[professional]`) has them read aloud by the default voice. Both are the line, not the AVA.
- In French, Spanish, German, Italian, Portuguese, Dutch and Japanese the line's re-prompt
  apologies ("Sorry, I didn't hear you") are in that language (this tool's own wording); in other
  languages they stay English, and the scan says so.
- They are built into the test line, like start values: to change them, `voice-cleanup
  --line-only`, then `voice-enable` again. A line through your own flow (`--inbound-flow`) takes
  none of them: its own settings apply.

### Start values

Some AVAs expect values from the flow that calls them, such as a lead's id or a caller's name.
A production bot flow passes them. `voice-target` lists the ones an AVA takes ("its start
values"). The template test line passes only the ones you give, once each, on `voice-enable`:

```bash
uv run th ACME-01 voice-enable --ava callback --input lead_id=1234 --input first_name=Sam
```

- Each value is checked against the AVA's own input type before anything is created: a boolean
  takes `true` or `false`, an integer a whole number. A name the AVA does not take is refused.
- Every test call starts with the same values. The AVA's tools run with them for real, so use
  test values.
- The values are built into the test line's bot flow. To change them,
  `voice-cleanup --line-only`, then `voice-enable` again with the new ones.
- Through your own call flow (below), your flow passes its own values, so `--input` is refused.

### Testing through your own call flow

By default the test line is a plain one made from a template: the number goes straight to the
AVA. To test what your callers go through first (a menu, a greeting, your own speech settings),
point the test number at an inbound call flow that already exists in the test org:

```bash
uv run th ACME-01 voice-enable --ava appointments --inbound-flow "Main line" --bot-flow "Appointments bot"
```

The scan prints both flows and what it would create: only the test number and a call route to
your flow. Your flows are used as they are and are never changed, published or deleted;
`voice-cleanup` removes only the number and the route. Know before you use it:

- **Every test call runs that flow for real:** its menus, its data actions and its transfers.
  A call the flow transfers to a queue waits there until the call's time limit unless something
  answers.
- **A scenario must get the caller through any menu** before the AVA: a spoken choice, or a
  keypress written as `{"keys": "1", "afterTurn": 1}` in the `caller` list (`afterTurn` is which
  thing the caller hears that the keypress answers, counted from 1). Keypresses reach a menu in
  your flow; they do not reach the AVA.
- **Whatever the flow says before the AVA is part of the recording** and is judged with it.
- **Tool and timing checks read the bot flow you name** with `--bot-flow`. If another bot flow
  runs first in the call, they come back empty.
- A transfer to an outside phone number is not seen as a transfer.
- Switching an AVA between the template line and your own flow needs `voice-cleanup --line-only`
  first (see "What it reuses").

### What it reuses

Of the six objects, three are not tied to one line, and voice-enable reuses them whenever the
org has them: the BYOC trunk and the conversation schema (one of each per org, found by name) and
a DID pool that holds a free fictional test number (one no call route uses yet). The other three
belong to the line and are made for it: a bot flow that reaches the AVA straight away, with no menu or keypress in
front (an AVA takes no keypad input), the inbound flow that answers the number, and the call
route between them. Through your own call flow, your two flows are used instead and only the
route is made.

To see which, before anything is made:

```bash
uv run th ACME-01 voice-reuse --ava appointments
```

It takes the same options as `voice-enable` and runs voice-enable's own dry run on a scratch copy
of the workspace, so it writes nothing. Each object is listed as `reuse:` (with whether this
project made it, so `voice-cleanup` removes it, or it was already in the org, so `voice-cleanup`
leaves it), `make:` with why nothing in the org fits, or `change:` when an object already there
would be updated.

**The test numbers.** Each line takes a number of its own from ten fictional ones, +442079460120
to +442079460129, each in a DID pool of its own, so an org holds at most ten test lines across
every project testing in it. `voice-reuse` says how many are free and names the call route on each
one in use, with whether this project made it. A line no project here made (another project's, or
one left behind) holds its number until the project that made it runs `voice-cleanup`, or a person
deletes it in Genesys Cloud. When all ten are taken, voice-enable stops before it makes anything.

**Names.** A new line's flows and route are named after the AVA's whole name, cut at a word when
it is longer than 50 characters. A line made before 2026-12-11 keeps the names it has (the AVA's
name cut at 40 characters), so setup still finds it.

To move an AVA to another line, or give a template line new start values, remove the line alone:

```bash
uv run th ACME-01 voice-cleanup --ava appointments --line-only               # the listing
uv run th ACME-01 voice-cleanup --ava appointments --line-only --confirm-delete
```

It deletes the call route and the flows voice-enable made, and keeps the trunk, the number and
the schema for the next line. A later `voice-cleanup` without `--line-only` removes them.

### The result

Every `voice-test` writes one HTML file, `voice/reports/<ava>-<round>.html`. It leads with the
result: how many calls passed, then Key trends (collapsed): each failure pattern, then each
warning (a slow answer, a voice score below its bar), with links to the scenarios it was in. Each scenario that did not pass lists every requirement it failed as
"Fail", the requirement and one line of why: for a tool, says, neverSays or transfer check the
reason code found in the call's Genesys record, for a sentence the judge's (read from the
round's files on this machine), with a button that plays the call from that moment; it names
what went wrong, never a fix. The judge grades the phone call as the caller heard it, the
line's greeting and the AVA's own closing words included, and each call names the model that
judged it. This tool decides each call and scenario from those checks, never the bundled
scorecard's own status. A
fail the judge reports counts only when the words it quotes are what was said at the point of
the call it names: one that is not reads "Not counted", with why, and never fails a call on its
own. A scenario whose calls failed only that way reads "not judged", here and in the customer
report, never "fail". A check code could not make (a call with no Genesys record of its turns)
reads "Not checked", and the call does not pass. What passed follows, one line each. Scores
show only when below their bar and timing only when out of
range; the run's org, round, version, calls, timing and cost are in a footer. The How it works
button, top right, opens a sheet on how calls are placed and graded, the voice scores across the
run and what to read with care. It opens anywhere with nothing beside it. `voice-report` writes it again, for an earlier
round with `--round`. This is the tool's only report: the bundled CLI's own is never made. Whether the file leaves your machine is your decision.

Each result also records what the caller felt, measured in code rather than by the judge:
whether the first reply acted on what they asked, how often they had to say something again or
were asked to, how long they took to reach a person, the slowest reply, dead air and talk-over.
`voice-test` prints it in one line; the customer report flags first replies that only greeted.

### The calibration set

A judge is a model, and a change to its prompts, to the wording of your checks or to the models
can make it better or worse. A calibration set holds recorded calls whose right answers you know,
in `projects/<ID>/calibration/<ava>.json`:

```json
{"calls": [
  {"round": "R02", "slot": "UAT-15-A1", "expect": "pass", "note": "transferred at once"},
  {"round": "R01", "slot": "UAT-03-A1", "expect": "fail", "assertions": {"A3": "fail"}},
  {"round": "R01", "slot": "UAT-07-A1", "expect": null}
]}
```

`expect` is the call's right result (`null` leaves it unlabelled: judged and shown, never
counted), `assertions` the right verdict of named checks. `uv run th <ID> voice-calibrate --ava
<key> --max-usd <cap>` judges those calls again (judging only: no call is placed and nothing is
written to the org; it reads each call's record in Genesys) on a copy of their rounds, with your
test set as it is now, and prints how many right answers it matched, naming each miss; the result
is kept beside the set. Your rounds and records are never touched.

### The customer report

`voice-report` is yours: it holds the cost, the scores and the recordings. To share results with
a customer, `uv run th <ID> customer-report` writes `reports/customer-<day>.html` in the project
folder and a PDF beside it (printed by Chrome or Chromium on your machine, in a profile of its
own; without one, open the HTML and use Save as PDF; `--no-pdf` skips it). Its voice part is
each scenario's latest result on the AVA's latest version and test set, across every voice test
of them: a short rerun of one scenario updates that scenario and hides nothing an earlier run
found, and the part says when it spans several test runs and how much of the test set it
covers. Its SMS part works the same way across the SMS tests: each scenario's conversations
from the latest test that decided it (`--ava` for one AVA; `--out` for another file). A summary comes first: each
kind of test with its result, then what to look at first, failures first, a reason shared by
several scenarios said once. Then each scenario, named by your test set's title and its first
caller line, with its result and why; what was said on each call is folded under it. Each text
conversation follows the same way, with its three results (Tools, Answer, Tone), each with why,
and the texts of one that did not pass folded under it (never what a tool was sent or returned). A contents
list sits beside the page (folded on a phone). It holds no cost or cap, model, recording,
conversation or org id, file path or tool data, and a voice score only as a finding that it fell
under its bar. It is made from the project file and the round's files on your machine; nothing
is sent anywhere.

When you are done, `voice-cleanup` lists what it would remove from the org, and
`--confirm-delete` removes it: only what this project created, by id. The test calls'
conversations and recordings stay in the org under its retention policy.

## SMS testing

The engine texts your AVA the customer lines of each scenario of a test set, word for word, and
reads back what it answered and which tools it ran. Code checks what can be checked; a fresh
Claude subagent judges each conversation from a brief the engine writes, and never overrules a
code check. The texts go in over Genesys Open Messaging: no carrier and no phone number, so it
tests everything from the message flow on, not the carrier path or an SMS number's own route.

- **It costs nothing of its own.** No OpenAI: the judge is a Claude session (with `/sms-test`,
  subagents on Sonnet). Genesys may charge for the org's messaging, as for any chat.
- **Your AVA runs for real,** tools included, through the bot flow you name. Only test an AVA
  whose tools are safe to run with made-up customers.
- **A test org only.** An org recorded as `production` is refused, with no override. Turning it
  on adds up to three objects to the org (SETUP.md, "SMS testing"), and every test conversation
  is kept there as a chat.
- **Your AVA and your bot flow are never changed,** and a result certifies nothing.

The test set is the voice test's format ("The test set" above), read as texts: `caller` is what
the customer texts, in order, and a keypad step is refused. Each conversation gets three
results, each pass or fail with one sentence why: **Tools**, **Answer** and **Tone**. Code
decides first: a failed tool or hand-off check fails Tools, any other failed check fails Answer,
and a reply that does not fit a text (worded for a call, markdown, too long) fails Tone. Any
failed result fails the conversation, and each fail quotes the AVA's words at their turn. A
scenario's `firstReplyActs` and a transfer's `withinTurns` are code checks too, and a critical
scenario is played three times unless `--attempts` says otherwise, all to pass. `sms-finish`
records what the customer felt, measured in code, and prints it in one line.

One scripted test from scratch, after `/setup`:

```bash
uv run th ACME-01 sms-target --ava appointments --agent-id <the AVA's id>
uv run th ACME-01 sms-golden --ava appointments --from my-test-set.json
uv run th ACME-01 sms-enable --ava appointments --bot-flow "<bot flow>"   # a scan: writes nothing
uv run th ACME-01 sms-enable --ava appointments --bot-flow "<bot flow>" --confirm-apply
uv run th ACME-01 sms-round --ava appointments --scripted                 # opens round R01
uv run th ACME-01 sms-play --ava appointments --round R01                 # texts the AVA
uv run th ACME-01 sms-read --ava appointments --round R01                 # reads back, writes judge briefs
# one judge per brief, then for each conversation:
uv run th ACME-01 sms-verdict --ava appointments --round R01 --scenario move --attempt 1 \
    --from projects/ACME-01/sms/appointments/R01/answer-move-a1.json --judged-by sonnet
uv run th ACME-01 sms-finish --ava appointments --round R01
uv run th ACME-01 sms-report --ava appointments                           # one HTML file
uv run th ACME-01 sms-cleanup --ava appointments                          # a listing
uv run th ACME-01 sms-cleanup --ava appointments --confirm-delete
```

`--inbound-flow "<name or id>"` on `sms-enable` texts through your own inbound message flow
instead of one the tool makes: it is used as it is, never changed or deleted. An AVA behind a
digital bot flow is reached too; its start values go in with `--input NAME=EXPRESSION` (one per
value) and its language with `--language` (default `en-us`) on `sms-enable`. Both are checked
before anything is written; `--input` is for a digital bot flow only, and neither goes with
`--inbound-flow`, whose flow is used as it is. Without
`--scripted`, the round is played: a Claude subagent plays each customer from its brief, one text
at a time (`sms-turn`, then `sms-close`), adapting to what the AVA asks. With Claude Code,
`/sms-test` walks you through either mode, customers and judges included.

A bot flow's Call Agentic Virtual Agent actions name one exact AVA version, so a newly published
version reaches texts only once the bot flow is published again with it. Before any text goes
out, `sms-round` reads which version the bot flow names and warns when it is older than the
AVA's latest ProductionReady version: texts through a bot flow, digital or voice, reach exactly
the version it names (calls through a voice bot flow run the latest, texts do not). The reports
then name the version the texts reached.

Through a voice bot flow, the AVA answers whatever text opens a conversation with its greeting
alone and never acts on that text later (tested 2026-12-15), so a real customer who texts it loses
their first text. A scripted round through one therefore texts the tool's own "Hi" first, marked
as the tool's in the files, the judge's brief and the reports, and the script follows it; the
checks and the experience signals count from the customer's first text. The scan says so when the
bot flow is a voice one. A played customer needs no opener: it says its request again.

## What stays on your machine

Everything under `projects/`: the project record, credentials files, the calls the Monitor kept
(numbers and ids), the dashboard, test sets, recordings and results files. Git ignores
`projects/` and `*.env`. Nothing is sent anywhere except the reads from your Genesys Cloud org
and, for voice testing, the calls and their audio to OpenAI. An SMS test's texts go to your org
only, and its judge briefs to the Claude session you run it in.

## Commands

`uv run th <ID> <command>`; add `--help` to any command for its options.

| Command | What it does | Writes to your org |
|---|---|---|
| `start`, `org`, `avas`, `status` | set a project up, connect an org, list its AVAs | no |
| `monitor-target` | name the AVA to monitor and find its bot flows | no |
| `monitor`, `view`, `alerts`, `facts` | the snapshot, the dashboard, alert rules, cost facts | no |
| `voice-target`, `voice-golden`, `voice-estimate`, `voice-report` | name the AVA, check the test set, the free estimate, the results file | no |
| `customer-report` | the latest voice and SMS test of each AVA as an HTML page and a PDF to send a customer | no |
| `share` | one zip to hand someone: one page on the latest test, earlier ones in tabs, recordings inside | no |
| `voice-reuse` | what voice-enable would reuse in the org and what it would make | no |
| `voice-enable` | a scan; with `--confirm-apply`, creates the test line | with the flag |
| `voice-test`, `voice-judge` | place and judge calls under your dollar cap | call records and scores |
| `voice-calibrate` | judge the recorded calls of `calibration/<ava>.json` again under your dollar cap and compare with their right answers (after a change of prompts, wording or models) | no |
| `voice-cleanup` | a listing; with `--confirm-delete`, removes the test line (`--line-only`: keeps the trunk, number and schema) | with the flag |
| `sms-target`, `sms-golden`, `sms-round`, `sms-read`, `sms-verdict`, `sms-finish`, `sms-report` | name the AVA, check the test set, open a round, read it back, keep a judge's answer, the result, the results file | no |
| `sms-enable` | a scan; with `--confirm-apply`, creates the Open Messaging integration, message flow and route | with the flag |
| `sms-play` | texts the AVA a round's scripted lines | test conversations |
| `sms-turn`, `sms-close` | a played round: one customer text, then the conversation's end | test conversations |
| `sms-cleanup` | a listing; with `--confirm-delete`, removes what `sms-enable` created | with the flag |

## Credits and licences

The voice calling and judging code under `vendor/voice-uat/` was written by Daniel Ondiviela
Abadia; see [vendor/voice-uat/README.md](vendor/voice-uat/README.md) and the `NOTICE.md` files
beside it. The Monitor's page uses the Inter and Roboto Mono typefaces and the voice report the
Roboto and Roboto Mono typefaces, each bundled under its open font licence (`ui/NOTICE.md`).

### Sharing a report: the capsule

A voice report is one file per round, 20 to 40 MB with every recording inside, so it is awkward to
hand over. `uv run th <ID> share --ava <KEY>` packs the AVA's voice reports into one zip in
`projects/<ID>/share/`, built for a business user: one folder, and in it one file to open,
`Open this - <title>.html`. It opens on the latest round, each earlier round a tab away, every
recording playing inside it, and it works on its own, even double-clicked from inside the zip.
`--round R07,R08` carries only those rounds; `--extra` adds your own files under `Extras/` (csv,
xlsx, pdf, md, txt, html, json, mp3, wav); `Details/MANIFEST.txt` lists each file's size and
SHA-256. The voice reports are internal; for a customer, `--for customer` carries the customer
reports instead (newest first) and the latest one's PDF, and the rounds' recordings as mp3 files
only with `--with-recordings`. Every text going in is scanned for what looks like a secret, and a
match refuses the zip without printing it. Nothing is uploaded: past 20 MB it suggests your
company file share and a link. The `/share-report` skill walks through it.
