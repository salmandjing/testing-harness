"""Rebuild vendor/voice-uat from a copy of Daniel Ondiviela's "Voice UATs" zip.

Usage: python3 -I vendor/voice-uat/refresh.py <path to the zip>

It refuses a zip with an unsafe entry (a "..", absolute or backslash path, a symlink, or two names
that differ only in case), extracts the kept files into a temporary folder and applies the thirteen
edits there (README.md). Only then does it replace everything in this folder except README.md and
refresh.py, in place. A refusal or a failed edit leaves the current bundle untouched; a run that
stops during the replace does not. So run it on a clean git tree: `git checkout -- vendor/voice-uat`
then restores the last committed bundle, and `git clean -fd vendor/voice-uat` removes files the
run added. Standard library only; it runs nothing from the zip.
"""

import fnmatch
import json
import shutil
import stat
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
OWN_FILES = {"README.md", "refresh.py"}
LOGOS = "genesys-branding/assets/logos/flagship-primary"  # the two the HTML report embeds

# A zip entry is kept when it matches a KEEP pattern and no LEAVE_OUT pattern. In these patterns
# "*" also matches "/", so "x/scripts/*" is the whole scripts tree. Every KEEP pattern must match.
KEEP = (
    "aux-ava-voice-tests/SKILL.md",
    "aux-ava-voice-tests/dependencies.json",
    "aux-ava-voice-tests/scripts/*",
    "aux-ava-voice-tests/templates/*",
    "aux-ava-voice-tests/references/*",
    "gc-telephony/SKILL.md",
    "gc-telephony/NOTICE.md",
    "gc-telephony/scripts/*",
    "gc-telephony/references/openapi/telephony.openapi.json",
    "gc-call-routing/SKILL.md",
    "gc-call-routing/NOTICE.md",
    "gc-call-routing/scripts/*",
    "gc-call-routing/references/openapi/call-routing.openapi.json",
    "gc-conversation-schemas/SKILL.md",
    "gc-conversation-schemas/NOTICE.md",
    "gc-conversation-schemas/scripts/*",
    "gc-conversation-schemas/references/openapi/*.json",
    "gc-architect/SKILL.md",
    "gc-architect/NOTICE.md",
    "gc-architect/scripts/*",
    "gc-architect/references/openapi/architect.openapi.json",
    "genesys-branding/SKILL.md",
    f"{LOGOS}/Genesys Logo_Digital Vector-Full Color.svg",
    f"{LOGOS}/Genesys Logo_Digital Vector-Full Color White.svg",
)
LEAVE_OUT = (
    "*/tests/*",
    "aux-ava-voice-tests/legacy/*",
    "*/purecloud-platform-api-v2.json",
    "*/references/openapi/metadata.json",  # only spec-info reads one, and it copes without
    "gc-user-management/*",
    "*.ps1",
    "*/scripts/refresh-openapi.js",
    "*/scripts/rebuild-subset.js",
    "*/scripts/generate-endpoints.js",
    "*/.*",  # dot-files and dot-folders, .DS_Store among them
    "*/node_modules/*",
)
MAIN = "aux-ava-voice-tests"
BUNDLED_SKILLS = sorted({p.split("/")[0] for p in KEEP} - {MAIN})
REPORT_JS = f"{MAIN}/scripts/lib/report.js"
SHORT_LABEL_OLD = "const shortLabel = (key) => DIMENSIONS[key].label.replace(/\\s*\\(.*\\)$/, '');"
SHORT_LABEL_NEW = (
    "const shortLabel = (key) => "
    "(DIMENSIONS[key] ? DIMENSIONS[key].label.replace(/\\s*\\(.*\\)$/, '') : '');"
)
JUDGE_JS = f"{MAIN}/scripts/lib/unified-audio-judge.js"
BORDERLINE_OLD = "    if (borderlineVoice) reasons.push('borderline_voice_score');\n"
BORDERLINE_NEW = (
    "    // Testing harness: a passing score no longer sends a call to the second judge "
    "(vendor/voice-uat/README.md, edit 3).\n"
)

SESSION_JS = f"{MAIN}/scripts/lib/live-call-session.js"
# Edit 4: the Live API takes one DTMF key per event, in a field named `event`.
DTMF_EDITS = (
    (
        "    const sent = this.send({ type: 'transport.dtmf.send', digits: clean, event_id: eventId });\n",  # noqa: E501
        "    // Testing harness: the Live API takes one key per event, in a field named `event` (vendor/voice-uat/README.md, edit 4).\n    const keys = clean.split('');\n    const keyId = (n) => (n === keys.length ? eventId : `${eventId}_k${n}`);\n    const sent = this.send({ type: 'transport.dtmf.send', event: keys[0], event_id: keyId(1) });\n    keys.slice(1).forEach((key, i) => this.later(300 * (i + 1), () => this.send({ type: 'transport.dtmf.send', event: key, event_id: keyId(i + 2) })));\n",  # noqa: E501
    ),
    (
        '    if (clientEventId && this.pendingDtmf.has(clientEventId)) {\n      const waiter = this.pendingDtmf.get(clientEventId);\n',  # noqa: E501
        "    const dtmfEventId = clientEventId.replace(/_k\\d+$/, '');  // a key of a run fails its run (edit 4)\n    if (dtmfEventId && this.pendingDtmf.has(dtmfEventId)) {\n      const waiter = this.pendingDtmf.get(dtmfEventId);\n",  # noqa: E501
    ),
    (
        "String(event.digits ?? event.dtmf ?? '')",
        "String(event.event ?? event.digits ?? event.dtmf ?? '')",
    ),
)


GC_OPS_JS = f"{MAIN}/scripts/lib/gc-ops.js"
# Edit 5: a failed Archy job (gc-architect flow-import) gives its reason in job.messages, which
# siblingReason never read, so a failed bot flow import showed only "exit 1".
JOB_REASON_EDITS = (
    (
        "  if (!parts.filter(Boolean).length) parts.push(`exit ${code}`);\n",
        "  // Testing harness: a failed Archy job says why in job.messages (vendor/voice-uat/README.md, edit 5).\n"  # noqa: E501
        "  const job = json?.job && typeof json.job === 'object' ? json.job : null;\n"
        "  if (job && job.ok === false) {\n"
        "    const said = Array.isArray(job.messages) ? job.messages : [];\n"
        "    const errors = said.filter((item) => item?.type === 'Error');\n"
        "    parts.push(job.timedOut ? 'Archy job timed out' : `Archy job ${job.status || 'failed'}`);\n"  # noqa: E501
        "    for (const item of (errors.length ? errors : said).slice(0, 3)) {\n"
        "      const detail = (item?.details || []).map((d) => d?.errorMessage || d?.statusMessage).filter(Boolean)[0];\n"  # noqa: E501
        "      parts.push([item?.text, detail].filter(Boolean).join(': '));\n"
        "    }\n"
        "  }\n"
        "  if (!parts.filter(Boolean).length) parts.push(`exit ${code}`);\n",
    ),
    (
        "  runSiblingCli,\n  trunkTransportIsTls,\n};\n",
        "  runSiblingCli,\n  siblingReason,  // exported for the harness's test (edit 5)\n  trunkTransportIsTls,\n};\n",  # noqa: E501
    ),
)

OPENAI_CLIENT_JS = f"{MAIN}/scripts/lib/openai-client.js"
# Edit 7: OpenAI may not have a call's stereo recording ready the moment the call ends. Its
# download answered "not ready" with a 400 (seen 2026-12-11) and his client gave up after 4.5 s,
# so the call kept no recording. The download now waits it out: a 400 is retried too, up to
# eight tries over about 42 s.
STEREO_WAIT_EDITS = (
    (
        "const RETRYABLE_CONTENT_STATUSES = new Set([202, 404, 409, 429, 500, 502, 503, 504]);\n",
        "// Testing harness: a recording not ready yet may answer 400 (vendor/voice-uat/README.md, edit 7).\n"  # noqa: E501
        "const RETRYABLE_CONTENT_STATUSES = new Set([202, 400, 404, 409, 429, 500, 502, 503, 504]);\n",  # noqa: E501
    ),
    (
        "  async downloadLiveSessionContent(sessionId, { retries = 2, retryDelayMs = 1500 } = {}) {\n",  # noqa: E501
        "  async downloadLiveSessionContent(sessionId, { retries = 7, retryDelayMs = 1500 } = {}) {  // edit 7: about 42 s\n",  # noqa: E501
    ),
)


DIALIN_SETUP_JS = f"{MAIN}/scripts/lib/dialin-setup.js"
# Edit 8: a call route in a division the credentials cannot see is missing from the route listing,
# so a test number on it looked free and the create then failed ("already assigned to IVRConfig",
# seen 2026-12-11). routesHolding also reads the number's DID assignment, which is org-wide.
HIDDEN_ROUTE_EDITS = (
    (
        "const IVR_PATH = '/api/v2/architect/ivrs';\n",
        "const IVR_PATH = '/api/v2/architect/ivrs';\n"
        "const DID_PATH = '/api/v2/telephony/providers/edges/dids';  // edit 8\n",
    ),
    (
        "  const { body } = await client.request('GET', IVR_PATH, { query: { dnis: number, pageSize: 25 } });\n"  # noqa: E501
        "  return (body?.entities || []).filter((route) => routeHolds(route, number));\n",
        "  const { body } = await client.request('GET', IVR_PATH, { query: { dnis: number, pageSize: 25 } });\n"  # noqa: E501
        "  const seen = (body?.entities || []).filter((route) => routeHolds(route, number));\n"
        "  // Testing harness: a route in a division these credentials cannot see is missing above; the number's DID assignment is org-wide and names it (vendor/voice-uat/README.md, edit 8).\n"  # noqa: E501
        "  let dids = [];\n"
        "  try {\n"
        "    const answer = await client.request('GET', DID_PATH, { query: { phoneNumber: number, pageSize: 25 } });\n"  # noqa: E501
        "    dids = answer?.body?.entities || [];\n"
        "  } catch {\n"
        "    dids = [];\n"
        "  }\n"
        "  const hidden = dids\n"
        "    .filter((did) => did?.ownerType === 'IVR_CONFIG' && did.owner?.id && digits(did.phoneNumber) === digits(number) && !seen.some((route) => route.id === did.owner.id))\n"  # noqa: E501
        "    .map((did) => ({ id: did.owner.id, name: did.owner.name || null, dnis: [number], openHoursFlow: null, viaDid: true }));\n"  # noqa: E501
        "  return [...seen, ...hidden];\n",
    ),
    (
        "  const ours = (route) => route.id === routeId || (inboundFlowId && route.openHoursFlow?.id === inboundFlowId);\n",  # noqa: E501
        "  const ours = (route) => route.id === routeId || (inboundFlowId && route.openHoursFlow?.id === inboundFlowId)\n"  # noqa: E501
        "    || (route.viaDid && Boolean(route.name) && route.name === configured(genesys.call_route?.name));  // edit 8: our own route, seen only by its DID\n",  # noqa: E501
    ),
    (
        "  planDialInSetup,\n  probeTls,\n",
        "  planDialInSetup,\n  probeTls,\n  routesHolding,  // exported for the harness's test (edit 8)\n",  # noqa: E501
    ),
)
# Edit 9: a new call route takes a while to be listed, so its resolve found nothing, the setup was
# recorded as failed and needed one more run (seen 2026-12-11). It now waits as a new flow's does.
# The bot flow's label also stops naming a test copy (this tool calls the AVA itself).
ROUTE_WAIT_EDITS = (
    (
        "async function planRoute({ client, config, number, owners, inboundFlowId, steps }) {\n",
        "async function planRoute({ client, config, number, owners, inboundFlowId, steps, sleep }) {\n",  # noqa: E501
    ),
    (
        "  if (!route) route = owners.find((candidate) => !inboundFlowId || candidate.openHoursFlow?.id === inboundFlowId) || null;\n",  # noqa: E501
        "  if (!route) {\n"
        "    // edit 9: our own route, seen only by its DID (not listed yet): read it by its id, never make a second\n"  # noqa: E501
        "    const mine = owners.find((candidate) => candidate.viaDid && candidate.name && candidate.name === configured(genesys.call_route?.name));\n"  # noqa: E501
        "    if (mine) route = (await getOptional(client, `${IVR_PATH}/${encodeURIComponent(mine.id)}`)) || mine;\n"  # noqa: E501
        "  }\n"
        "  if (!route) route = owners.find((candidate) => !inboundFlowId || candidate.openHoursFlow?.id === inboundFlowId) || null;\n",  # noqa: E501
    ),
    (
        "'genesys.call_route.name': created.name, 'genesys.call_route.created_by_skill': true",
        "'genesys.call_route.name': created.name || name, 'genesys.call_route.created_by_skill': true",  # noqa: E501
    ),
    (
        "      const created = (await routesHolding(client, number))[0];\n",
        "      const created = await waitFor(async () => (await routesHolding(client, number))[0], { attempts: 18, delayMs: 5000, sleep });  // edit 9\n",  # noqa: E501
    ),
    (
        "  await planRoute({ client, config, number: dialNumber, owners, inboundFlowId, steps });\n",
        "  await planRoute({ client, config, number: dialNumber, owners, inboundFlowId, steps, sleep });\n",  # noqa: E501
    ),
    ("'UAT bot flow (calls the AVA test copy)'", "'UAT bot flow (calls the AVA)'"),
)


RENDER_JS = f"{MAIN}/scripts/lib/render.js"
BOT_TEMPLATE = f"{MAIN}/templates/flows/uat-bot.yaml"
# Edit 6: the template bot flow called the AVA with `inputs: {}`, so an AVA that reads start
# values (a lead id, a name) was always reached without them. It now passes the values
# config.genesys.bot_flow.ava_inputs holds ({name: {kind, value}}), each a literal of its type.
START_VALUE_EDITS = (
    (
        BOT_TEMPLATE,
        # his template has CRLF line ends
        "                  ver_latestPublished:\r\n                    inputs: {}\r\n",
        "                  ver_latestPublished:\r\n                    {{AVA_INPUTS}}\r\n",
    ),
    (
        RENDER_JS,
        "function inboundStartActions(genesys) {\n",
        "// Testing harness: the AVA's start values on the template bot flow (vendor/voice-uat/README.md, edit 6).\n"  # noqa: E501
        "function avaInputBlock(inputs) {\n"
        "  const entries = Object.entries(inputs || {});\n"
        "  if (!entries.length) return 'inputs: {}';\n"
        "  const lines = entries.map(([name, held]) => {\n"
        "    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) throw new SafeError(`bot_flow.ava_inputs: ${name} is not an AVA input name.`, 'CONFIG_INVALID');\n"  # noqa: E501
        "    const value = held?.value;\n"
        "    const bare = typeof value === 'boolean' || (typeof value === 'number' && Number.isFinite(value));\n"  # noqa: E501
        "    return `  ${name}:\\n    lit: ${bare ? String(value) : `\"${yamlEscape(architectString(value ?? ''))}\"`}`;\n"  # noqa: E501
        "  });\n"
        "  return `inputs:\\n${lines.join('\\n')}`;\n"
        "}\n"
        "\n"
        "function inboundStartActions(genesys) {\n",
    ),
    (
        RENDER_JS,
        "  const blocks = { ...botCallBlocks(genesys.bot_flow?.call, lead, missing) };\n",
        "  const blocks = { ...botCallBlocks(genesys.bot_flow?.call, lead, missing) };\n"
        "  blocks.AVA_INPUTS = avaInputBlock(genesys.bot_flow?.ava_inputs);  // edit 6\n",
    ),
)


BRIEFS_JS = f"{MAIN}/scripts/lib/briefs.js"
# Edit 10: a scenario with `caller_speaks_first: true` is a call the AVA places (an outbound AVA):
# the simulated person has just answered a call from the company, says their first line as soon
# as the call connects, then lets the agent lead. The caller brief always had the caller phoning
# the company and waiting for the agent; the first-speech nudge waited 9 s.
CALLED_EDITS = (
    (
        "  const openingSteps = flowGreeting\n",
        "  const answering = uat.caller_speaks_first === true;  // Testing harness: edit 10\n"
        "  const openingSteps = answering\n"
        "    ? [\n"
        "        `1. Your phone just rang and you picked up: ${company} is calling you. As soon as the call connects, answer with: \"${persona.opening_line}\". Say it once, then stay quiet and let them speak.`,\n"  # noqa: E501
        "        '2. Listen to who is calling and why, then respond naturally.',\n"
        "      ]\n"
        "    : flowGreeting\n",
    ),
    (
        "    `You are ${persona.name}, a real human customer on a phone call with ${company}. ${persona.profile || ''}`.trim(),\n",  # noqa: E501
        "    (answering ? `You are ${persona.name}, a real person who has just answered a phone call from ${company}. ${persona.profile || ''}` : `You are ${persona.name}, a real human customer on a phone call with ${company}. ${persona.profile || ''}`).trim(),  // edit 10\n",  # noqa: E501
    ),
    (
        "      flowGreeting\n"
        "        ? `- You are ${persona.name}, the real human caller. Stay quiet through the recorded notice; speak only after the agent's opening turn.`\n",  # noqa: E501
        "      answering  // edit 10\n"
        "        ? `- You are ${persona.name}. You answered the phone: say your opening line first, then let them speak.`\n"  # noqa: E501
        "        : flowGreeting\n"
        "        ? `- You are ${persona.name}, the real human caller. Stay quiet through the recorded notice; speak only after the agent's opening turn.`\n",  # noqa: E501
    ),
    (
        "      first_speech_timeout_ms: Number(config?.runner?.first_speech_timeout_ms || 9000),\n",
        "      first_speech_timeout_ms: uat.caller_speaks_first === true ? 700 : Number(config?.runner?.first_speech_timeout_ms || 9000),  // edit 10\n",  # noqa: E501
    ),
)
# The same edit, for a line that plays a recorded notice first: the person who answers does not
# wait through it (its note and the opening wait are for a caller who phoned in).
CALLED_NOTICE_EDITS = (
    (
        "  if (flowGreeting) {\n    lineExpectations.push(",
        "  if (flowGreeting && uat.caller_speaks_first !== true) {  // edit 10\n    lineExpectations.push(",  # noqa: E501
    ),
    (
        "      opening_wait_fallback_ms: resolveOutboundGreeting(config) ? ",
        "      opening_wait_fallback_ms: resolveOutboundGreeting(config) && uat.caller_speaks_first !== true ? ",  # noqa: E501
    ),
)


# Edit 11: the template bot flow's five re-prompt apologies were English on every line, so a French
# line said "Sorry, I didn't hear you." in a French voice (seen 2026-12-12). Each is now a block
# render.js fills from config.genesys.bot_settings.apologies, his English wording when none is set.
APOLOGY_EDITS = (
    (
        BOT_TEMPLATE,
        '    noMatchApology:\r\n      exp: "MakeCommunication(\\"Sorry.\\")"\r\n',  # noqa: E501
        '    noMatchApology:\r\n      {{APOLOGY_NO_MATCH}}\r\n',
    ),
    (
        BOT_TEMPLATE,
        '    noInputApology:\r\n      exp: "MakeCommunication(\\"Sorry, I didn\'t hear you.\\")"\r\n',  # noqa: E501
        '    noInputApology:\r\n      {{APOLOGY_NO_INPUT}}\r\n',
    ),
    (
        BOT_TEMPLATE,
        '    noToConfirmationApology:\r\n      exp: "MakeCommunication(\\"My mistake.\\")"\r\n',  # noqa: E501
        '    noToConfirmationApology:\r\n      {{APOLOGY_NO_TO_CONFIRMATION}}\r\n',
    ),
    (
        BOT_TEMPLATE,
        '    confirmationNoMatchApology:\r\n      exp: "MakeCommunication(\\"Sorry, please say yes or no.\\")"\r\n',  # noqa: E501
        '    confirmationNoMatchApology:\r\n      {{APOLOGY_CONFIRMATION_NO_MATCH}}\r\n',
    ),
    (
        BOT_TEMPLATE,
        '    confirmationNoInputApology:\r\n      exp: "MakeCommunication(\\"Sorry, I didn\'t hear you. Please say yes or no.\\")"\r\n',  # noqa: E501
        '    confirmationNoInputApology:\r\n      {{APOLOGY_CONFIRMATION_NO_INPUT}}\r\n',
    ),
    (
        RENDER_JS,
        "function inboundStartActions(genesys) {\n",
        "// Testing harness: the bot flow's re-prompt apologies, in the line's language (README, edit 11).\n"  # noqa: E501
        "const APOLOGIES = Object.freeze({\n"
        "  APOLOGY_NO_MATCH: ['no_match', 'Sorry.'],\n"
        "  APOLOGY_NO_INPUT: ['no_input', \"Sorry, I didn't hear you.\"],\n"
        "  APOLOGY_NO_TO_CONFIRMATION: ['no_to_confirmation', 'My mistake.'],\n"
        "  APOLOGY_CONFIRMATION_NO_MATCH: ['confirmation_no_match', 'Sorry, please say yes or no.'],\n"  # noqa: E501
        "  APOLOGY_CONFIRMATION_NO_INPUT: ['confirmation_no_input', \"Sorry, I didn't hear you. Please say yes or no.\"],\n"  # noqa: E501
        "});\n"
        "function apologyBlocks(given) {\n"
        "  const said = given && typeof given === 'object' ? given : {};\n"
        "  return Object.fromEntries(Object.entries(APOLOGIES).map(([block, [key, english]]) => {\n"
        "    const text = typeof said[key] === 'string' && said[key].trim() ? said[key] : english;\n"
        "    return [block, `exp: \"${yamlEscape(`MakeCommunication(\"${architectString(text)}\")`)}\"`];\n"  # noqa: E501
        "  }));\n"
        "}\n"
        "\n"
        "function inboundStartActions(genesys) {\n",
    ),
    (
        RENDER_JS,
        "  blocks.AVA_INPUTS = avaInputBlock(genesys.bot_flow?.ava_inputs);  // edit 6\n",
        "  blocks.AVA_INPUTS = avaInputBlock(genesys.bot_flow?.ava_inputs);  // edit 6\n"
        "  Object.assign(blocks, apologyBlocks(genesys.bot_settings?.apologies));  // edit 11\n",
    ),
)


TIMELINE_JS = f"{MAIN}/scripts/lib/genesys-authoritative-timeline.js"
ENRICH_JS = f"{MAIN}/scripts/lib/gc-latency-enrich.js"
JUDGE_PROMPT_MD = f"{MAIN}/templates/judge-prompt.md"
SUITE_JS = f"{MAIN}/scripts/lib/suite.js"
EVIDENCE_PACK_JS = f"{MAIN}/scripts/lib/evidence-pack.js"
JUDGE_PROMPTS_JS = f"{MAIN}/scripts/lib/judge-prompts.js"

# Edit 12: Genesys logs only what the AVA's bot flow says and hears, so the line's greeting or
# notice before the AVA was an empty placeholder row, and the caller's speech over it read as a
# timeline mismatch. The timeline now gives it a row with its words (the greeting the line was given, else
# what the caller heard before the AVA's first prompt) and its recorded time (seen 2026-12-12).
# Edit 13: both judges judge the phone call as the caller heard it, that row included; judge a
# "does not" assertion once its situation comes up; and write a failure as one sentence, no fix. Each entry: (file, old, new), applied in order.
LINE_SPEECH_EDITS = (
    (
        TIMELINE_JS,
        'function runConsistencyChecks({ sequence, reportingTurns, xaiTranscript, botflowEndMs }) {\n',  # noqa: E501
        'function runConsistencyChecks({ sequence, reportingTurns, xaiTranscript, botflowEndMs, avaHeardFromMs = null }) {\n',  # noqa: E501
    ),
    (
        TIMELINE_JS,
        "    const xaiCaller = xaiTranscript.filter((row) => row.speaker === 'tester' && row.text);\n",  # noqa: E501
        "    // Testing harness: caller speech before the AVA's first turn (over the line's greeting) is\n    // speech the bot flow was not yet listening to, so Genesys has no userInput row for it.\n    const xaiCaller = xaiTranscript.filter((row) => row.speaker === 'tester' && row.text\n      && !(Number.isFinite(avaHeardFromMs) && Number.isFinite(row.start) && row.start < avaHeardFromMs));\n",  # noqa: E501
    ),
    (
        TIMELINE_JS,
        '}\n\n/**\n * Authoritative sequence: Genesys reporting-turn order; VAD refines audio endpoints only.\n',  # noqa: E501
        "}\n\n// Testing harness: the line's own speech before the AVA. Genesys logs only what the AVA's bot flow\n// says and hears, so a greeting or recorded notice the calling flow plays first has no reporting\n// turn; the caller hears it all the same. Its words are the greeting the line was given when there\n// is one (it plays exactly that), otherwise what the AI caller heard of the agent side before the\n// AVA's first prompt; its time is the AVA leg's recorded speech before the AVA's first turn.\nconst HEARD_AS_AVA = 0.5; // share of a heard line's words found in one AVA prompt\n\nfunction spokenWords(text) {\n  return normalizedSpeech(String(text || '').replace(/\\[[^\\]]*\\]/g, ' ')).split(' ').filter(Boolean);\n}\n\nfunction heardAsAva(text, prompts) {\n  const heard = spokenWords(text);\n  if (!heard.length) return true;\n  return prompts.some((prompt) => {\n    const said = new Set(spokenWords(prompt));\n    return heard.filter((word) => said.has(word)).length / heard.length >= HEARD_AS_AVA;\n  });\n}\n\n/** What the caller heard before the AVA spoke, and when the AVA's own speech began (caller clock). */\nfunction heardBeforeAva(xaiTranscript, reportingTurns) {\n  const prompts = reportingTurns.map(botPromptText).filter(Boolean);\n  const agent = (Array.isArray(xaiTranscript) ? xaiTranscript : [])\n    .filter((row) => row.speaker === 'agent' && row.text && Number.isFinite(row.start))\n    .sort((a, b) => a.start - b.start);\n  const first = agent.findIndex((row) => heardAsAva(row.text, prompts));\n  const before = first < 0 ? [] : agent.slice(0, first);\n  return {\n    text: before.map((row) => String(row.text).trim()).join(' ').replace(/\\s+/g, ' ').trim(),\n    avaFromMs: first < 0 ? null : agent[first].start,\n  };\n}\n\nfunction lineSpeechRow({ flowGreeting, flowGreetingNote, heard, vadAvaRegions, offset, firstAvaAudioMs }) {\n  const text = (typeof flowGreeting === 'string' && flowGreeting.trim()) ? flowGreeting.trim() : heard.text;\n  if (!text) {\n    return flowGreetingNote\n      ? { turn: 0, who: 'flow', genesys_ms: null, audio_start_ms: null, audio_end_ms: null, text: flowGreetingNote, source: 'note' }\n      : null;\n  }\n  const limit = Number.isFinite(firstAvaAudioMs) ? firstAvaAudioMs - offset - VAD_BOUNDARY_TOLERANCE_MS : -Infinity;\n  const regions = (vadAvaRegions || []).filter((region) => region.end_ms <= limit);\n  return {\n    turn: 0,\n    who: 'flow',\n    genesys_ms: null,\n    audio_start_ms: regions.length ? offset + Math.min(...regions.map((r) => r.start_ms)) : null,\n    audio_end_ms: regions.length ? offset + Math.max(...regions.map((r) => r.end_ms)) : null,\n    text: capTurnText(text),\n    source: text === heard.text ? 'caller_heard' : 'line_greeting',\n  };\n}\n\n/**\n * Authoritative sequence: Genesys reporting-turn order; VAD refines audio endpoints only.\n",  # noqa: E501
    ),
    (
        TIMELINE_JS,
        '  flowGreetingNote = null,\n}) {\n',  # noqa: E501
        '  flowGreetingNote = null,\n  flowGreeting = null,\n}) {\n',  # noqa: E501
    ),
    (
        TIMELINE_JS,
        "  if (flowGreetingNote) {\n    sequence.push({ turn: 0, who: 'flow', genesys_ms: null, audio_start_ms: null, audio_end_ms: null, text: flowGreetingNote, source: 'note' });\n  }\n",  # noqa: E501
        '',  # noqa: E501
    ),
    (
        TIMELINE_JS,
        '  const checks = runConsistencyChecks({ sequence, reportingTurns, xaiTranscript });\n',  # noqa: E501
        "  const heard = heardBeforeAva(xaiTranscript, reportingTurns);\n  const firstAva = sequence.find((row) => row.who === 'ava' && Number.isFinite(row.audio_start_ms));\n  const line = lineSpeechRow({ flowGreeting, flowGreetingNote, heard, vadAvaRegions, offset, firstAvaAudioMs: firstAva?.audio_start_ms });\n  if (line) sequence.unshift(line);\n  const checks = runConsistencyChecks({ sequence, reportingTurns, xaiTranscript, avaHeardFromMs: heard.avaFromMs });\n",  # noqa: E501
    ),
    (
        TIMELINE_JS,
        "    timeline.synthetic_persona_note,\n    '',\n",  # noqa: E501
        '    timeline.synthetic_persona_note,\n    ...(timeline.sequence.some((row) => row.who === \'flow\' && row.source !== \'note\')\n      ? ["Who = `flow` is the phone line\'s own speech before the AVA (its greeting or recorded notice), which the caller hears; Genesys logs it as no AVA turn."]\n      : []),\n    \'\',\n',  # noqa: E501
    ),
    (
        TIMELINE_JS,
        '  buildAuthoritativeTimeline,\n  botPromptText,\n',  # noqa: E501
        '  buildAuthoritativeTimeline,\n  heardBeforeAva,\n  botPromptText,\n',  # noqa: E501
    ),
    (
        ENRICH_JS,
        '        flowGreetingNote,\n      });\n',  # noqa: E501
        '        flowGreetingNote,\n        flowGreeting: configuredGreeting,\n      });\n',  # noqa: E501
    ),
    (
        BRIEFS_JS,
        "    '   - Caller speech occurring AFTER AVA close is not AVA behaviour; if an assertion trigger only occurred after close, mark it `not_exercised`.',\n    '5. **Deterministic gates & Layer-0 tool trajectory**:',\n",  # noqa: E501
        '    \'   - Caller speech occurring AFTER AVA close is not AVA behaviour; if an assertion trigger only occurred after close, mark it `not_exercised`.\',\n    // Testing harness (README, edit 13): the phone call is judged as the caller heard it, greeting included.\n    "4a. **Judge the phone call as the caller heard it**: the customer assesses the call, not which part of it the AVA spoke. A row with `Who = flow` is the line\'s greeting or notice, played before the AVA as the production flow plays it, and it is part of the call: an assertion it satisfies passes on it (the evidence names the greeting). Never fail an assertion only because the line, not the AVA, said it. (Test-line announcements such as \\"End of test\\" and the platform\'s own lines above are not part of the call.)",\n    \'5. **Deterministic gates & Layer-0 tool trajectory**:\',\n',  # noqa: E501
    ),
    (
        BRIEFS_JS,
        "    `   - Assertion verdicts: ONLY \\`${ASSERTION_VERDICTS.join(' | ')}\\` (never \\`unknown\\`). Use \\`not_exercised\\` when the trigger/situation never occurred; use \\`fail\\` only when it occurred and the AVA failed it.`,\n    `   - Root-cause & improvement areas: ONLY \\`${ROOT_CAUSE_AREAS.join(' | ')}\\`.`,\n",  # noqa: E501
        '    `   - Assertion verdicts: ONLY \\`${ASSERTION_VERDICTS.join(\' | \')}\\` (never \\`unknown\\`). Use \\`not_exercised\\` when the trigger/situation never occurred; use \\`fail\\` only when it occurred and the AVA failed it.`,\n    // Testing harness (README, edit 13): a "does not" assertion is exercised once its situation occurs.\n    \'   - An assertion that the AVA does NOT do something (does not book, does not discuss X with someone) is exercised as soon as the call reaches the situation it names: `pass` when the AVA did not do it, `fail` when it did. It is `not_exercised` only when that situation never came up.\',\n    `   - Root-cause & improvement areas: ONLY \\`${ROOT_CAUSE_AREAS.join(\' | \')}\\`.`,\n',  # noqa: E501
    ),
    (
        BRIEFS_JS,
        "    '   - Quote AVA words in `«»` inside concise 1-3 sentence `evidence` strings.',\n",  # noqa: E501
        '    // Testing harness (README, edit 13): a failure is one short sentence of what went wrong, never a fix.\n    "   - Quote words from the call in `«»` inside concise `evidence` strings. For a `fail`, `evidence` is ONE short sentence saying what went wrong on the call (what was missing or wrong, and where); never suggest a fix in it.",\n',  # noqa: E501
    ),
    (
        JUDGE_PROMPT_MD,
        '4. The bot flow\'s no-input re-prompt (an apology plus a replay of the last AVA prompt, a reporting turn with `NoInputCollection`) is flow configuration; its wording is never evidence for or against the AVA. The same holds for the {FLOW_KIND} flow\'s recorded notice at the start of the call and the post-AVA `"End of test."` / `"Escalation reached."` announcements (clipped before audio judging).\n',  # noqa: E501
        '4. The bot flow\'s no-input re-prompt (an apology plus a replay of the last AVA prompt, a reporting turn with `NoInputCollection`) is flow configuration; its wording is never evidence for or against the AVA. The same holds for the {FLOW_KIND} flow\'s recorded notice at the start of the call and the post-AVA `"End of test."` / `"Escalation reached."` announcements (clipped before audio judging). Yet that notice is part of the phone call the customer assesses (the table row with Who = `flow`, played as the production flow plays it): judge the call as the caller heard it, so an assertion the notice satisfies passes on it, with the evidence naming it. Never fail an assertion only because the line, not the AVA, said it.\n',  # noqa: E501
    ),
    (
        JUDGE_PROMPT_MD,
        '6. Allowed assertion verdicts are STRICTLY `pass`, `fail`, or `not_exercised` (never `unknown`). Use `not_exercised` when the call never reached the situation an assertion describes (for example the trigger never happened); use `fail` only when the situation happened and the AVA did not meet the assertion.\n',  # noqa: E501
        '6. Allowed assertion verdicts are STRICTLY `pass`, `fail`, or `not_exercised` (never `unknown`). Use `not_exercised` when the call never reached the situation an assertion describes (for example the trigger never happened); use `fail` only when the situation happened and the AVA did not meet the assertion. An assertion that the AVA does NOT do something is exercised as soon as the call reaches the situation it names: `pass` when the AVA did not do it.\n',  # noqa: E501
    ),
    (
        JUDGE_PROMPT_MD,
        "8. Be concise and factual: each evidence string 1-3 sentences, quoting the AVA's words in «». Every item in `improvements` must use one of the 6 exact root-cause areas: `instructions`, `flow`, `voice`, `tools`, `knowledge`, or `events`.\n",  # noqa: E501
        '8. Be concise and factual: each evidence string 1-3 sentences, quoting words from the call in «»; for a `fail`, ONE short sentence saying what went wrong on the call, never a fix. Every item in `improvements` must use one of the 6 exact root-cause areas: `instructions`, `flow`, `voice`, `tools`, `knowledge`, or `events`.\n',  # noqa: E501
    ),
)


# Edit 14: the AVA's own exit and transfer messages (config.genesys.platform_end_phrases, from its
# definition) are its words to the judge; the caller's hang-up and the close point still read them.
AVA_END_WORDS_EDITS = (
    (
        SUITE_JS,
        '    platformEndPhrases: platformEndPhrases(config),\n',  # noqa: E501
        "    platformEndPhrases: platformEndPhrases(config),\n    // Testing harness (README, edit 14): the AVA's own exit and transfer messages are its words to the judge.\n    judgePlatformPhrases: config?.genesys?.end_phrases_are_ava === true ? [] : platformEndPhrases(config),\n",  # noqa: E501
    ),
    (
        BRIEFS_JS,
        '  const platformEndPhrases = Array.isArray(policy?.platformEndPhrases) ? policy.platformEndPhrases : [];\n',  # noqa: E501
        '  const platformEndPhrases = Array.isArray(policy?.judgePlatformPhrases) ? policy.judgePlatformPhrases : Array.isArray(policy?.platformEndPhrases) ? policy.platformEndPhrases : [];  // edit 14\n',  # noqa: E501
    ),
    (
        EVIDENCE_PACK_JS,
        '    ...timelineMarkdown(timeline, { platformPhrases: policy.platformEndPhrases || [] }),\n',  # noqa: E501
        '    ...timelineMarkdown(timeline, { platformPhrases: policy.judgePlatformPhrases ?? policy.platformEndPhrases ?? [] }),  // edit 14\n',  # noqa: E501
    ),
    (
        JUDGE_JS,
        '        ...timelineMarkdown(recordingTimeline, { platformPhrases: policy?.platformEndPhrases || [] }),\n',  # noqa: E501
        '        ...timelineMarkdown(recordingTimeline, { platformPhrases: policy?.judgePlatformPhrases ?? policy?.platformEndPhrases ?? [] }),  // edit 14\n',  # noqa: E501
    ),
    (
        JUDGE_PROMPTS_JS,
        "  const phrases = (config.genesys?.platform_end_phrases || []).filter((phrase) => typeof phrase === 'string' && phrase.trim());\n",  # noqa: E501
        "  const phrases = config.genesys?.end_phrases_are_ava === true ? [] : (config.genesys?.platform_end_phrases || []).filter((phrase) => typeof phrase === 'string' && phrase.trim());  // edit 14\n",  # noqa: E501
    ),
)


# Edit 15: a must the first judge could not exercise sends the call to the second judge, as a failed
# must does (seen 2026-12-14: 6 calls left "not exercised" by the first judge alone).
UNTRIED_MUST_EDITS = (
    (
        "    if (anyMustFailed) reasons.push('must_assertion_failed');\n",
        "    if (anyMustFailed) reasons.push('must_assertion_failed');\n    // Testing harness (README, edit 15): a must the first judge could not exercise gets a second look.\n    const anyMustUntried = (Array.isArray(pass1Verdict.assertions) ? pass1Verdict.assertions : []).some((row) => (row?.kind === 'must' || mustIds.has(row?.id)) && row?.verdict === 'not_exercised');\n    if (anyMustUntried) reasons.push('must_not_exercised');\n",  # noqa: E501
    ),
)


# Edit 16: a recording with under a second of audio is none. Genesys can report a call's recording
# ready and still send a header-only file (seen 2026-12-16: 6 of 25 calls), which was kept, so the
# judge got an empty buffer and the report played silence. The download refuses one (the runner
# then retries it), and the latency step and the judge pass over one kept before.
WAV_PCM_JS = f"{MAIN}/scripts/lib/wav-pcm.js"
DOWNLOAD_JS = f"{MAIN}/scripts/lib/genesys-recording-download.js"
DUAL_LEGS_JS = f"{MAIN}/scripts/lib/recording-dual-legs.js"
WAV_IMPORT = "const { parseWav } = require('./wav-pcm');\n"
WAV_IMPORT_16 = "const { hasAudio, parseWav } = require('./wav-pcm');  // edit 16\n"
HAS_AUDIO_IMPORT = "const { hasAudio } = require('./wav-pcm');  // edit 16\n"
SILENT_RECORDING_EDITS = (
    (
        WAV_PCM_JS,
        "module.exports = {\n  alawByteToPcm16,\n",
        "// Testing harness (README, edit 16): a recording with less audio than this holds none. Genesys can\n// report a call's recording ready and still send a file with only a header or a few hundred bytes.\nconst MIN_RECORDING_AUDIO_MS = 1000;\n\n/** Whether `buffer` is a WAV this parser reads holding at least MIN_RECORDING_AUDIO_MS of audio. */\nfunction hasAudio(buffer) {\n  try {\n    return parseWav(buffer).duration_ms >= MIN_RECORDING_AUDIO_MS;\n  } catch {\n    return false;\n  }\n}\n\nmodule.exports = {\n  MIN_RECORDING_AUDIO_MS,\n  hasAudio,\n  alawByteToPcm16,\n",  # noqa: E501
    ),
    (DOWNLOAD_JS, WAV_IMPORT, WAV_IMPORT_16),
    (
        DOWNLOAD_JS,
        "    const buffer = await downloadTrunkRecordingWav(client, conversationId, recordingId);\n",
        "    const buffer = await downloadTrunkRecordingWav(client, conversationId, recordingId);\n    if (!hasAudio(buffer)) throw new Error('Recording has no audio yet.');  // edit 16\n",  # noqa: E501
    ),
    (DUAL_LEGS_JS, WAV_IMPORT, WAV_IMPORT_16),
    (
        DUAL_LEGS_JS,
        "    if (legs.length < 2) throw new Error('Expected two mediaUri legs.');\n",
        "    if (legs.length < 2) throw new Error('Expected two mediaUri legs.');\n    if (!legs.every((leg) => hasAudio(leg.buffer))) throw new Error('Recording has no audio yet.');  // edit 16\n",  # noqa: E501
    ),
    (
        ENRICH_JS,
        "const { saveSlotRecordingLegs, assignLegRoles, writeCanonicalStereoWav } = require('./recording-dual-legs');\n",  # noqa: E501
        "const { saveSlotRecordingLegs, assignLegRoles, writeCanonicalStereoWav } = require('./recording-dual-legs');\n" + HAS_AUDIO_IMPORT,  # noqa: E501
    ),
    (
        ENRICH_JS,
        "    if (fs.existsSync(analysisPath) && fs.existsSync(path.join(audioDir, `${slot.slot_id}.leg1.wav`))) {\n",  # noqa: E501
        "    // Testing harness (README, edit 16): legs kept with no audio (before edit 16) are not read.\n    const legsHeard = (p) => fs.existsSync(p) && hasAudio(fs.readFileSync(p));\n    if (legsHeard(analysisPath) && legsHeard(path.join(audioDir, `${slot.slot_id}.leg1.wav`))) {\n",  # noqa: E501
    ),
    (
        JUDGE_JS,
        "const { tokenCostUsd } = require('./vendors');\n",
        "const { tokenCostUsd } = require('./vendors');\n" + HAS_AUDIO_IMPORT,
    ),
    (
        JUDGE_JS,
        "    const candidate = (p) => (p && fs.existsSync(p) ? p : null);\n",
        "    // Testing harness (README, edit 16): a recording kept with no audio in it is no candidate.\n    const candidate = (p) => (p && fs.existsSync(p) && hasAudio(fs.readFileSync(p)) ? p : null);\n",  # noqa: E501
    ),
)


def matches(name: str, patterns: tuple[str, ...]) -> bool:
    """Whether a zip entry name matches any of the patterns."""
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)


def is_kept(name: str) -> bool:
    """Whether a zip entry belongs in the bundle."""
    return matches(name, KEEP) and not matches(name, LEAVE_OUT)


def safe_parts(name: str) -> tuple[str, ...]:
    """The entry's path parts; stops on an absolute path, a backslash or a '..' part."""
    path = PurePosixPath(name)
    if path.is_absolute() or "\\" in name or ".." in path.parts:
        sys.exit(f"Refused: the zip holds an unsafe entry name: {name!r}")
    return path.parts


def check_entries(infos: list[zipfile.ZipInfo]) -> None:
    """Stops on an unsafe name, a symlink, or two names that differ only in case."""
    seen: dict[str, str] = {}
    for info in infos:
        safe_parts(info.filename)
        if stat.S_ISLNK(info.external_attr >> 16):
            sys.exit(f"Refused: the zip entry {info.filename!r} is a symlink")
        key = info.filename.rstrip("/").casefold()
        if key in seen:
            sys.exit(f"Refused: the zip entries {seen[key]!r} and {info.filename!r} collide")
        seen[key] = info.filename


def extract_kept(zip_path: Path, dest: Path) -> None:
    """Write every kept file entry under dest; stops when a KEEP pattern matched nothing."""
    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        check_entries(infos)
        kept = [i for i in infos if not i.is_dir() and is_kept(i.filename)]
        for pattern in KEEP:
            if not any(matches(i.filename, (pattern,)) for i in kept):
                sys.exit(f"Stopped: nothing in the zip matches the kept pattern {pattern!r}")
        for info in kept:
            target = dest.joinpath(*safe_parts(info.filename))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(info))


def trim_dependencies(root: Path) -> None:
    """Edit 1: dependencies.json lists only the bundled skills and no not_dependencies."""
    path = root / MAIN / "dependencies.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        sys.exit(f"Stopped at edit 1 (dependencies.json): not valid JSON ({error})")
    skills = manifest.get("skills") if isinstance(manifest, dict) else None
    if not isinstance(skills, list) or not all(isinstance(e, dict) for e in skills):
        sys.exit("Stopped at edit 1 (dependencies.json): no list of skill entries under 'skills'")
    for skill in BUNDLED_SKILLS:
        count = sum(1 for entry in skills if entry.get("skill") == skill)
        if count != 1:
            sys.exit(f"Stopped at edit 1 (dependencies.json): {skill} is listed {count} times")
    manifest["skills"] = [e for e in skills if e.get("skill") in BUNDLED_SKILLS]
    manifest["not_dependencies"] = []
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def guard_short_label(root: Path) -> None:
    """Edit 2: report.js no longer stops on a judge note tagged with an unknown dimension."""
    path = root / REPORT_JS
    text = path.read_bytes().decode("utf-8")
    count = text.count(SHORT_LABEL_OLD)
    if count != 1:
        sys.exit(f"Stopped at edit 2 (report.js shortLabel): the line occurs {count} times")
    path.write_bytes(text.replace(SHORT_LABEL_OLD, SHORT_LABEL_NEW).encode("utf-8"))


def keep_passing_calls_at_one_judging(root: Path) -> None:
    """Edit 3: a call whose scores all reach their bars is not judged a second time for a 3."""
    path = root / JUDGE_JS
    text = path.read_bytes().decode("utf-8")
    count = text.count(BORDERLINE_OLD)
    if count != 1:
        sys.exit(
            f"Stopped at edit 3 (unified-audio-judge.js): the borderline line occurs {count} times"
        )
    path.write_bytes(text.replace(BORDERLINE_OLD, BORDERLINE_NEW).encode("utf-8"))


def send_one_dtmf_key_per_event(root: Path) -> None:
    """Edit 4: live-call-session.js sends each DTMF key as its own event, in the field `event`."""
    path = root / SESSION_JS
    text = path.read_bytes().decode("utf-8")
    for old, new in DTMF_EDITS:
        count = text.count(old)
        if count != 1:
            sys.exit(
                f"Stopped at edit 4 (live-call-session.js DTMF): a line occurs {count} times: "
                f"{old.strip()[:60]}"
            )
        text = text.replace(old, new)
    path.write_bytes(text.encode("utf-8"))


def say_why_an_archy_job_failed(root: Path) -> None:
    """Edit 5: gc-ops.js siblingReason reads a failed Archy job's messages."""
    path = root / GC_OPS_JS
    text = path.read_bytes().decode("utf-8")
    for old, new in JOB_REASON_EDITS:
        count = text.count(old)
        if count != 1:
            sys.exit(
                f"Stopped at edit 5 (gc-ops.js siblingReason): a line occurs {count} times: "
                f"{old.strip()[:60]}"
            )
        text = text.replace(old, new)
    path.write_bytes(text.encode("utf-8"))


def pass_the_ava_its_start_values(root: Path) -> None:
    """Edit 6: the template bot flow passes the AVA the start values config.json holds."""
    for name, old, new in START_VALUE_EDITS:
        path = root / name
        text = path.read_bytes().decode("utf-8")
        count = text.count(old)
        if count != 1:
            sys.exit(
                f"Stopped at edit 6 (start values, {path.name}): a line occurs {count} times: "
                f"{old.strip()[:60]}"
            )
        path.write_bytes(text.replace(old, new).encode("utf-8"))


def wait_for_the_stereo_recording(root: Path) -> None:
    """Edit 7: openai-client.js waits longer for a call's stereo recording, a 400 included."""
    path = root / OPENAI_CLIENT_JS
    text = path.read_bytes().decode("utf-8")
    for old, new in STEREO_WAIT_EDITS:
        count = text.count(old)
        if count != 1:
            sys.exit(
                f"Stopped at edit 7 (openai-client.js stereo download): a line occurs {count} "
                f"times: {old.strip()[:60]}"
            )
        text = text.replace(old, new)
    path.write_bytes(text.encode("utf-8"))


def _apply(root: Path, name: str, edits: tuple, label: str) -> None:
    path = root / name
    text = path.read_bytes().decode("utf-8")
    for old, new in edits:
        count = text.count(old)
        if count != 1:
            sys.exit(f"Stopped at {label}: a line occurs {count} times: {old.strip()[:60]}")
        text = text.replace(old, new)
    path.write_bytes(text.encode("utf-8"))


def see_routes_in_other_divisions(root: Path) -> None:
    """Edit 8: dialin-setup.js routesHolding also reads the number's DID assignment."""
    _apply(root, DIALIN_SETUP_JS, HIDDEN_ROUTE_EDITS, "edit 8 (dialin-setup.js routesHolding)")


def wait_for_the_new_route(root: Path) -> None:
    """Edit 9: dialin-setup.js waits for a new call route to be listed."""
    _apply(root, DIALIN_SETUP_JS, ROUTE_WAIT_EDITS, "edit 9 (dialin-setup.js route wait)")


def answer_the_phone_when_called(root: Path) -> None:
    """Edit 10: briefs.js lets the person an outbound AVA calls answer first."""
    _apply(root, BRIEFS_JS, CALLED_EDITS, "edit 10 (briefs.js the called person answers)")
    _apply(root, BRIEFS_JS, CALLED_NOTICE_EDITS, "edit 10 (briefs.js no wait through a notice)")


def say_sorry_in_the_lines_language(root: Path) -> None:
    """Edit 11: the template bot flow's apologies come from config.json, English by default."""
    for name, old, new in APOLOGY_EDITS:
        _apply(root, name, ((old, new),), f"edit 11 (apologies, {PurePosixPath(name).name})")


def hear_the_line_before_the_ava(root: Path) -> None:
    """Edits 12 and 13: the line's own speech before the AVA is a timeline row the judges read."""
    for name, old, new in LINE_SPEECH_EDITS:
        _apply(root, name, ((old, new),), f"edits 12-13 (line speech, {PurePosixPath(name).name})")


def judge_the_avas_end_words_as_its_own(root: Path) -> None:
    """Edit 14: the AVA's own exit and transfer messages are its words to the judge."""
    for name, old, new in AVA_END_WORDS_EDITS:
        _apply(root, name, ((old, new),), f"edit 14 (AVA end words, {PurePosixPath(name).name})")

def look_again_at_an_untried_must(root: Path) -> None:
    """Edit 15: a must the first judge could not exercise gets a second look."""
    _apply(root, JUDGE_JS, UNTRIED_MUST_EDITS, "edit 15 (unified-audio-judge.js untried must)")


def pass_over_a_recording_with_no_audio(root: Path) -> None:
    """Edit 16: a recording with under a second of audio is none, kept or downloaded."""
    for name, old, new in SILENT_RECORDING_EDITS:
        _apply(root, name, ((old, new),), f"edit 16 (no audio, {PurePosixPath(name).name})")


def replace_bundle(source: Path) -> None:
    """Remove the old bundle (all but OWN_FILES), copy the new one in, set its permissions."""
    if HERE.name != "voice-uat" or HERE.parent.name != "vendor":
        sys.exit(f"Stopped: refresh.py must live in vendor/voice-uat, not {HERE}")
    for child in HERE.iterdir():
        if child.name in OWN_FILES:
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    shutil.copytree(source, HERE, dirs_exist_ok=True)  # also copies the temp folder's 0700
    for path in (HERE, *HERE.rglob("*")):
        path.chmod(0o755 if path.is_dir() else 0o644)


def main(argv: list[str]) -> None:
    if len(argv) != 2 or not Path(argv[1]).is_file():
        sys.exit("Usage: python3 -I vendor/voice-uat/refresh.py <path to the Voice UATs zip>")
    work = Path(tempfile.mkdtemp(prefix="voice-uat-refresh-"))
    try:
        extract_kept(Path(argv[1]), work)
        trim_dependencies(work)
        guard_short_label(work)
        keep_passing_calls_at_one_judging(work)
        send_one_dtmf_key_per_event(work)
        say_why_an_archy_job_failed(work)
        pass_the_ava_its_start_values(work)
        wait_for_the_stereo_recording(work)
        see_routes_in_other_divisions(work)
        wait_for_the_new_route(work)
        answer_the_phone_when_called(work)
        say_sorry_in_the_lines_language(work)
        hear_the_line_before_the_ava(work)
        judge_the_avas_end_words_as_its_own(work)
        look_again_at_an_untried_must(work)
        pass_over_a_recording_with_no_audio(work)
        replace_bundle(work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    files = [p for p in HERE.rglob("*") if p.is_file()]
    print(f"vendor/voice-uat: {len(files)} files, {sum(p.stat().st_size for p in files)} bytes")


if __name__ == "__main__":
    main(sys.argv)
