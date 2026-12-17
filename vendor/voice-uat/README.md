# Voice UAT CLI (bundled)

A trimmed copy of `aux-ava-voice-tests`, a Node CLI that phones a Genesys AVA with an OpenAI
GPT-Live caller, judges each call and writes a report. It comes with the four `gc-*` CLIs it runs
against the org and the two Genesys logos its report uses. This tool never runs its `report`
command: the one report a voice test writes is this tool's own (`voice_report`), which adopts and
reworks the voice profile and the method section of his.

Daniel Ondiviela Abadia (Mission Control EMEA) wrote it and shared it on 2026-12-02 as the
"Voice UATs" zip. This tool bundles it with thanks.

## How this tool uses it

- Nothing in this tool imports it. Only `src/testing_harness/voice_cli.py` runs it, as a separate
  Node process.
- It needs Node 22 or newer.
- His `SKILL.md` files are kept as reference for the code. They are not this tool's instructions:
  nothing here follows them.
- `node vendor/voice-uat/aux-ava-voice-tests/scripts/voice-uat.js deps` checks that the CLI finds
  every bundled folder next to it.

## What is kept

| Folder | Kept |
|---|---|
| `aux-ava-voice-tests` | `SKILL.md`, `dependencies.json`, `scripts/`, `templates/`, `references/` |
| `gc-telephony` | `SKILL.md`, `NOTICE.md`, `scripts/`, `references/openapi/telephony.openapi.json` |
| `gc-call-routing` | `SKILL.md`, `NOTICE.md`, `scripts/`, `references/openapi/call-routing.openapi.json` |
| `gc-conversation-schemas` | `SKILL.md`, `NOTICE.md`, `scripts/`, `references/openapi/conversation-schemas.openapi.json` and `supplement.json` |
| `gc-architect` | `SKILL.md`, `NOTICE.md`, `scripts/`, `references/openapi/architect.openapi.json` |
| `genesys-branding` | `SKILL.md` and the two `Genesys Logo_Digital Vector-Full Color` SVG logos |

Each `NOTICE.md` says where that folder's API file comes from and under which Genesys terms;
the `gc-telephony` one also holds the Genesys trademark notice. They are kept unchanged.
`aux-ava-voice-tests` and `genesys-branding` have none.

## What is left out

- Every `tests/` folder. They hold fake keys that a secret scan would flag.
- `aux-ava-voice-tests/legacy/`, the old xAI caller.
- Every `purecloud-platform-api-v2.json`, the full platform API (24 MB each). Each CLI runs on its
  own smaller API file.
- `gc-user-management/`.
- The rest of `genesys-branding/` (about 100 MB of logos, icons and graphics).
- Every `*.ps1` (Windows credential helpers).
- The maintenance scripts `refresh-openapi.js`, `rebuild-subset.js` and `generate-endpoints.js`.
  They rebuild the API files from the full platform API, which is not bundled. No kept script
  loads them.
- Every `references/openapi/metadata.json`. In `gc-call-routing` and `gc-architect` only the
  `spec-info` command reads it, and it reports no metadata when the file is missing; no
  `gc-conversation-schemas` script reads it. The `gc-architect` one names its author's temporary
  folder.
- `gc-architect/templates/flows/`. Only its `flow-scaffold` and `navigator-scaffold` commands read
  it, and nothing in this tool runs them.
- Dot-files (such as `.DS_Store`) and `node_modules/` folders, if a zip ever holds them.
- Everything else not named above, such as the `gc-*` READMEs, `examples/`, other reference docs
  and two folders of backups.

## The sixteen edits to his code

1. `aux-ava-voice-tests/dependencies.json` lists only the five bundled folders, and its
   `not_dependencies` is empty. His list also names `gc-user-management` and the `ava-*` skills
   as required, which this tool does not need. While any required skill is missing, `deps`
   reports a problem and the workflow commands refuse to start. The file is rewritten from the
   parsed JSON with an indent of 2.
2. `aux-ava-voice-tests/scripts/lib/report.js`: a judge note tagged with a dimension outside the
   eight voice dimensions (seen: `functional`) stopped the report. The line

   ```js
   const shortLabel = (key) => DIMENSIONS[key].label.replace(/\s*\(.*\)$/, '');
   ```

   becomes

   ```js
   const shortLabel = (key) => (DIMENSIONS[key] ? DIMENSIONS[key].label.replace(/\s*\(.*\)$/, '') : '');
   ```
3. `aux-ava-voice-tests/scripts/lib/unified-audio-judge.js`: a call whose scores all reach their
   bars is no longer judged a second time. His `shouldEscalate` sent a call to the stronger judge
   whenever any score was a 3, although 3 is the passing bar for five of the eight scores. On
   2026-12-03 that sent 6 of 6 calls to the second judge, 4 of them for that reason alone, and
   those four second judgings cost 0.23 USD of a 0.73 USD run. The line

   ```js
       if (borderlineVoice) reasons.push('borderline_voice_score');
   ```

   becomes a comment naming this edit. A failed `must` assertion, a score below its bar, an
   unreliable or malformed first verdict, a high emotional load and a large context still send a
   call to the second judge. What is given up: a second opinion on a call that passed with a 3.
   His `ARCHITECTURE.md`, `SKILL.md` and the scorecard's price note still describe the old rule.

4. `aux-ava-voice-tests/scripts/lib/live-call-session.js` sends keypad tones the way the Live
   API takes them: one `transport.dtmf.send` event per key, with the key in a field named
   `event`, 300 ms apart. His code sent the whole run of digits in one event under `digits`,
   which the API refused ("Missing required parameter: 'event'"), so no tone was ever sent. A
   key that is refused fails its run, and a received tone is read from `event` too. Three
   lines are replaced.

5. `aux-ava-voice-tests/scripts/lib/gc-ops.js`: when an Archy job fails (the bot flow or inbound
   flow import, through `gc-architect flow-import`), the step's reason now says what Archy
   reported. `flow-import` returns the reason in `job.messages`, which `siblingReason` never read,
   so a failed import showed only "exit 1" (seen 2026-12-11, twice in one setup, with no way to
   tell why). `siblingReason` now adds the job's status ("Archy job Failure", or "Archy job timed
   out") and the text of up to three of its Error messages (or of its first messages when none
   is an Error), each with its first detail. It is also exported, so a test can call it. The
   line before its `exit ${code}` fallback gains that block, and one line is added to
   `module.exports`.

6. `aux-ava-voice-tests/templates/flows/uat-bot.yaml` and `scripts/lib/render.js`: the template
   bot flow passes the AVA its start values. His template called the AVA with `inputs: {}`, so an
   AVA that reads start values (a lead's id, a caller's name) was always reached without them
   (seen 2026-12-11). That line becomes a `{{AVA_INPUTS}}` placeholder (the template has CRLF
   line ends, kept), and `render.js` gains `avaInputBlock`, which fills it from
   `config.genesys.bot_flow.ava_inputs` (`{name: {kind, value}}`, written by `voice-enable
   --input`): each value a literal of its type (a quoted string, a bare boolean or number). With
   no values it renders `inputs: {}` as before. A name that is not a plain identifier stops the
   render. His `bot_flow.call.inputs` is a different thing (what the inbound flow passes the bot
   flow) and is unchanged.

7. `aux-ava-voice-tests/scripts/lib/openai-client.js`: `downloadLiveSessionContent` waits longer
   for a call's stereo recording. OpenAI may not have it ready the moment the call ends: on
   2026-12-11 one call's download answered `invalid_request_error`, his client gave up after
   4.5 s, and the call kept no recording, although the same download worked later. A 400 is now
   retried like a 404, and the default goes from 2 retries to 7 (eight tries over about 42 s,
   1.5 s longer each time). A recording that never comes is still given up, and the call is
   kept without it as before. Two lines are replaced.

8. `aux-ava-voice-tests/scripts/lib/dialin-setup.js`: `routesHolding` also reads the number's DID
   assignment (`GET /api/v2/telephony/providers/edges/dids?phoneNumber=`). Genesys lists only the
   call routes in divisions the credentials' roles cover, so a test number on a route in another
   division looked free, the plan took it, and the route create failed ("already assigned to
   IVRConfig ...", seen 2026-12-11; the person then went into Admin to free it). A DID's
   assignment is org-wide and names the route, so such a number now counts as taken and the next
   free fictional number is used. A route found this way is marked `viaDid` (with no name when
   the DID gives none, never its id), and `planNumberAndPool` counts it as this suite's own when
   its name is the route name config.json holds: a route made but not yet listed is then never
   taken for another's. A DID read that fails leaves the route listing as it was. The function is
   also exported, so a test can call it.
9. `aux-ava-voice-tests/scripts/lib/dialin-setup.js`: a new call route is waited for (18 reads,
   5 s apart, as a new flow is). It takes a while to be listed, so the setup found no id for it,
   was recorded as failed and needed another run (seen 2026-12-11). `planRoute` gains the
   `sleep` its caller already has. `planRoute` reads this suite's own route, found only by its
   DID (edit 8), by its id instead of planning a second one, and a route read back with no name
   keeps the planned one. The bot flow's step label stops saying "calls the AVA test copy": this
   tool calls the AVA itself.
10. `aux-ava-voice-tests/scripts/lib/briefs.js`: a scenario with `caller_speaks_first: true` is a
   call an outbound AVA places. The simulated person has just answered a call from the company:
   the brief says so, has them say their first line as soon as the call connects and then let
   the agent lead, and the first-speech nudge fires after 0.7 s instead of 9 s. Without it, the
   caller always believed it had phoned the company and waited for the agent to speak.
11. `aux-ava-voice-tests/templates/flows/uat-bot.yaml` and `scripts/lib/render.js`: the template
   bot flow's five re-prompt apologies ("Sorry, I didn't hear you." and the rest) are blocks
   render.js fills from `config.genesys.bot_settings.apologies`, his English wording when none
   is given. They were English on every line, so a French line said "Sorry, he didn't hear you"
   in a French voice and the judge failed "speaks French the whole call" on it (seen 2026-12-12).
12. `aux-ava-voice-tests/scripts/lib/genesys-authoritative-timeline.js` and `gc-latency-enrich.js`:
   the line's own speech before the AVA is a timeline row the caller heard. Genesys logs only what
   the AVA's bot flow says and hears, so a greeting or recorded notice the calling flow plays
   first was an empty placeholder row ("flow legal greeting"), with no words and no time. The row
   now holds the greeting the line was given (`--greeting`), or, for a line through the
   customer's own flow, what the AI caller heard of the agent side before the AVA's first prompt,
   with its time from the AVA leg's recording. The caller's speech over that greeting ("Allô?")
   is no longer counted against Genesys's caller turns, which had marked the timeline unreliable.
13. `aux-ava-voice-tests/scripts/lib/briefs.js` and `templates/judge-prompt.md`: three judging rules.
   - The phone call is judged as the caller heard it. The customer assesses the call, not which
     part of it the AVA spoke, so the line's greeting (the row with Who = `flow`) is part of it:
     an assertion it satisfies passes on it, and none fails only because the line, not the AVA,
     said it. Test-line announcements ("End of test") and platform lines are still not the call.
     In the audio judge this is its own rule, 4a: as a line under rule 4 ("Platform / flow words
     are NOT the AVA") the judge kept failing "says it is Exemple's virtual agent" on a call whose
     greeting said exactly that (seen 2026-12-12, twice).
   - A "does not" assertion (does not book, does not discuss the lead's projects with whoever
     answered) is exercised as soon as the call reaches the situation it names, and passes when
     the AVA did not do it. The judge had called both not exercised on a call where the lead's
     spouse answered and the AVA said goodbye.
   - A failure's evidence is one short sentence of what went wrong on the call, never a fix: the
     report shows a failure as "Fail" and one line of why.
14. `aux-ava-voice-tests/scripts/lib/suite.js`, `briefs.js`, `evidence-pack.js`,
   `unified-audio-judge.js` and `judge-prompts.js`: the AVA's own exit and transfer messages are
   its words to the judge. This tool fills `config.genesys.platform_end_phrases` with the AVA's
   configured exit and transfer messages ("Thanks for calling. Goodbye.", "Please hold while I
   transfer you."), which the AVA itself says (Genesys's record of the call holds them among its
   replies). His code uses that list twice: for the caller's hang-up and the close point, which
   is right, and to tell the judge such a row is "platform, never AVA speech", which is not: the
   judge then failed or skipped what the AVA said in its own closing line (seen 2026-12-14). With
   `config.genesys.end_phrases_are_ava: true` (which this tool writes), the policy's new
   `judgePlatformPhrases` is empty, the judge's timeline and brief read those rows as the AVA's,
   and the hang-up and close point still read `platformEndPhrases`. Without the flag nothing
   changes. Five lines are replaced and one added.
15. `aux-ava-voice-tests/scripts/lib/unified-audio-judge.js`: a `must` the first judge marks
   `not_exercised` sends the call to the second judge, as a failed `must` does. On 2026-12-14 the
   first judge (gpt-realtime-2.1-mini) gave the final verdict on 19 of 32 calls, and 6 of the 7
   "not exercised" verdicts were its own, several of them wrong (a transfer that happened; a
   "does not" the AVA kept to). His `shouldEscalate` read only fails, so a must left untried
   stood. Three lines are added after the failed-must check. This tool decides tools,
   says, neverSays and transfers in code and gives them to the judge as `should`, so the second
   look goes to judged sentences only.
16. `aux-ava-voice-tests/scripts/lib/wav-pcm.js`, `genesys-recording-download.js`,
   `recording-dual-legs.js`, `gc-latency-enrich.js` and `unified-audio-judge.js`: a recording
   with under a second of audio holds none. On 2026-12-16 Genesys reported 6 of 25 calls'
   recordings ready and sent files of a few hundred bytes, which were kept: the judge got an empty
   buffer (`judge_error_input_audio_buffer_commit_empty`) and the report played silence.
   `wav-pcm.js` gains `hasAudio` (and `MIN_RECORDING_AUDIO_MS`, 1000). Both downloads refuse a
   recording without audio and write nothing, so the runner's leg retry asks again. The latency
   step does not read legs kept with no audio before this edit, and the judge passes over such a
   file as it does a missing one, falling back to the caller's own recording. Each file gains its
   import and one or two lines.

Nothing else in his files is changed.

## Taking a newer zip

```sh
python3 -I vendor/voice-uat/refresh.py "/path/to/Voice UATs.zip"
```

`refresh.py` uses the standard library only and runs nothing from the zip. It:

1. refuses the zip if an entry name holds `..`, a backslash or an absolute path, if an entry is
   a symlink, or if two entry names differ only in case, naming the entry;
2. extracts the kept files into a temporary folder, and stops if a kept pattern matches nothing;
3. applies the sixteen edits there, and stops naming the edit if its target is not found exactly
   once or `dependencies.json` has no list of skills;
4. replaces everything in this folder except `README.md` and `refresh.py`, in place, sets files
   to 0644 and folders to 0755, and deletes the temporary folder;
5. prints the file count and total bytes.

A stop in steps 1 to 3 leaves the current bundle untouched. A run that stops during step 4 does
not, so run the script on a clean git tree: `git checkout -- vendor/voice-uat` then restores the
last committed bundle, and `git clean -fd vendor/voice-uat` removes files the run added.

The kept and left-out lists live in one place, `KEEP` and `LEAVE_OUT` in `refresh.py`. After a
refresh, run `uv run pytest tests/test_voice_vendor.py -q` and update this README if a list
changed.
