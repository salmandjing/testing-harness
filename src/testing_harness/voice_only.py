"""The AVA a voice test calls: one already in the org, named by its id.

You name the AVA (`voice-target`), by its id, never by its name, and hand in a golden test set
(voice_golden). This module holds what a voice test knows about the AVA and its test line:

- the Voice target record: the AVA's id and name, its ProductionReady version (the one a call
  reaches), its tools' names and its own last words, as read from the org. Reading only: the AVA
  is never written to, and a target with no ProductionReady version is refused, never published.
- the test line: the bundled template's bot flow, which calls the AVA by name, with the template's
  speech settings. Its three objects carry "(standalone)" in their names, so they never share a
  name with voice objects another tool made for the same AVA.

- or a line through an inbound call flow that is already in the org (voice-enable
  --inbound-flow): that flow and the bot flow that carries the AVA's turns, each found by a read of
  the org (its exact id, else its exact name) and used as it is. Neither is created, changed,
  published or deleted, and a key stays on one kind of line until voice-cleanup (--line-only keeps
  the trunk, the number and the schema for the next line).

Everything after the target (the scan, the setup, the cap, the calls, the judging, the cleanup by
recorded id) reads the target from here."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from testing_harness import (
    brand,
    monitor_target,
    voice_config,
    voice_golden,
    voice_inputs,
    voice_language,
    voice_state,
)
from testing_harness.harness.client import HarnessError, McpHarnessReader
from testing_harness.project import Project, Record
from testing_harness.session import FLOW_DIVISION_ENV, Session
from testing_harness.voice_cli import VoiceRefused
from testing_harness.voice_config import BOT_FLOW, CALL_ROUTE, INBOUND_FLOW, LineSettings

VOICE_TARGET_STAGE = "Voice target"
# The test line's own objects, named apart from any other "Voice UAT - <name> Bot".
_PREFIX, _OWN_PREFIX = "Voice UAT - ", "Voice UAT (standalone) - "
_OWN = (BOT_FLOW, INBOUND_FLOW, CALL_ROUTE)
_NAME_AT = {BOT_FLOW: "bot_flow", INBOUND_FLOW: "inbound_flow", CALL_ROUTE: "call_route"}
_END_EVENTS = ("UserExit", "Escalation")  # the AVA's own last words: the caller hangs up on them
_HOME = "Home"
# Who starts the call: an inbound AVA answers callers; an outbound one places calls, and the
# person it calls answers first (voice_scenarios.answered).
INBOUND, OUTBOUND = "inbound", "outbound"
DIRECTIONS = (INBOUND, OUTBOUND)
# What in an AVA's name or role says it places calls: a hint the readback gives, never a choice.
_PLACES_CALLS = re.compile(
    r"\boutbound\b"
    r"|\b(?:place|places|make|makes|placing|making)\s+(?:an?\s+)?(?:outbound\s+|voice\s+"
    r"|phone\s+)*calls?\s+to\b"
    r"|\byou(?:'re| are) calling\b"
    r"|\b(?:reminder|follow-up|courtesy|collections?)\s+calls?\b"
    r"|\b(?:call|calls|calling|dial|dials|dialing|phone|phones|phoning)\s+(?:the\s+|our\s+)?"
    r"(?:leads?|prospects?|patients?|customers?|members?|clients?|policyholders?|borrowers?)\b",
    re.IGNORECASE,
)
# What the scan says of the test line's bot flow.
BOT_NOTE = "made from the bundled template: it calls the AVA and returns its exit reason"
FLOW_DIVISION = FLOW_DIVISION_ENV  # set from the credentials file's "Flow division" line
# The bundled template's speech settings: the platform's default voice, barge-in on, a re-prompt
# after seven seconds of silence. The language here is the default: a line takes the one its
# Voice target record holds (voice_language), in config().
TEMPLATE = LineSettings(
    division=None,
    language="en-us",
    tts_engine=None,
    tts_voice=None,
    stt_engine=None,
    greeting=None,
    barge_in=True,
    no_input_seconds=7,
)


# A line through flows already in the org: the flows' own settings apply, and none is known here.
# The flows' own language applies (the one set here is the target's, for the caller and judge);
# no re-prompt time is claimed (the template's is its own).
EXISTING = LineSettings(
    division=None,
    language="en-us",
    tts_engine=None,
    tts_voice=None,
    stt_engine=None,
    greeting=None,
    barge_in=True,
    no_input_seconds=None,
)
_EXISTING_NOTE = "the test calls reach it through an inbound flow that is already in the org"
_INBOUND_TYPE, _BOT_TYPE = "inboundcall", "bot"  # the Architect flow types a phone call runs
_LISTED = 20  # the most flows a missing line lists
_Check = tuple[bool, str, dict]


def target(project: Project, ava: str, org: str) -> Record | None:
    """The AVA you named for `ava` in `org`: its latest passing Voice target record there, or
    None."""
    if ava not in project.avas:
        return None
    return project.latest(ava, org, VOICE_TARGET_STAGE)


def required(project: Project, ava: str, org: str) -> Record:
    """The target, or a refusal saying how to name one."""
    found = target(project, ava, org)
    if found is None:
        raise VoiceRefused(
            f"no AVA is named for {ava} in {org}: voice-target --ava {ava} --org {org} "
            "--agent-id <id> names one, by the id the org gives it"
        )
    return found


def name(
    project: Project,
    ava: str,
    session: Session,
    agent_id: str,
    *,
    at: str,
    language: str | None = None,
    direction: str | None = None,
) -> tuple[Project, list[str]]:
    """Record the AVA with `agent_id` in the session's org as what `ava` calls, in `language`
    (voice_language: the one named before when None, else en-US), placing or answering calls as
    `direction` says (DIRECTIONS: the one named before when None, else inbound). Reads the org
    and writes nothing there. Refused for an AVA with no ProductionReady version (a call reaches
    that version, and this tool never publishes an AVA), for another language while its test
    line is up from the template (its flows were made in the one named before), and for another
    AVA than the one the key's test line was made for while that line may be in the org: a
    setup since its last cleanup, passed or failed, recorded something of it."""
    earlier = target(project, ava, session.org) if ava in project.avas else None
    up = ava in project.avas and voice_state.line(project, ava, session.org) is not None
    spoken = _language(language, earlier)
    was = voice_language.held(earlier.evidence) if earlier is not None else spoken
    if spoken != was and _template_line_up(project, ava, session.org):
        raise VoiceRefused(
            f"{ava}'s test line in {session.org} was made in {voice_language.name(was)}, so "
            f"its flows answer in that language. To test in {voice_language.name(spoken)}, take "
            f"the line down first (voice-cleanup --ava {ava} --line-only keeps the shared "
            "objects), then name the language again and enable. Nothing was changed."
        )
    if earlier is not None and up and earlier.evidence.get("agentId") != agent_id:
        # the test line was made for the AVA named first: its bot flow calls that one
        raise VoiceRefused(
            f"{ava} names {earlier.evidence.get('agentName')} ({earlier.evidence.get('agentId')}) "
            f"and its test line in {session.org} was made for that AVA: the line calls it, so "
            f"pointing {ava} at another would test the wrong one. Use another key for the other "
            f"AVA, or turn voice testing off first (voice-cleanup --ava {ava}). Nothing was "
            "changed."
        )
    reader = McpHarnessReader(session.invoke)
    held = reader.get_ava(agent_id)
    agent_name = str(held.get("name") or "").strip()
    version = reader.get_latest_published_version(agent_id)
    if not agent_name or version is None:
        raise VoiceRefused(
            f"AVA {agent_name or agent_id} has no ProductionReady version in {session.org}: a "
            "call reaches the latest ProductionReady version, so there is nothing to phone. Its "
            "owner publishes it; nothing was read further or written."
        )
    calls = direction or (earlier.evidence.get("direction") if earlier else None) or INBOUND
    if calls not in DIRECTIONS:
        raise VoiceRefused(f"--direction is inbound or outbound, not {calls}. Nothing was read.")
    evidence = {
        **_evidence(agent_id, agent_name, version, session.org_id),
        "language": spoken,
        "direction": calls,
    }
    places = bool(_PLACES_CALLS.search(f"{agent_name} {_definition(version).get('role') or ''}"))
    before = project.with_ava(ava, agent_name)
    # who callers phone, from the AVA's own role, when no brand was given (brand.py)
    found = None if project.brand else brand.from_role(_definition(version).get("role"))
    if found:
        before = replace(before, brand=found)
    after, _ = voice_state.append(
        before, ava, session, at=at, stage=VOICE_TARGET_STAGE, passed=True, evidence=evidence
    )
    return after, _named_lines(ava, session.org, evidence, found, places_calls=places)


def _template_line_up(project: Project, ava: str, org: str) -> bool:
    """Whether a template line of this AVA may still be in the org, its flows made in the
    language named before: a setup, passed or failed, with no passing cleanup of its line after it
    (voice_state.line). A line through flows already in the org keeps their own language, so it
    does not count."""
    if ava not in project.avas:
        return False
    held = voice_state.line(project, ava, org)
    return held is not None and not voice_state.flows_of(held)


def _language(given: str | None, earlier: Record | None) -> str:
    """The language to record: the one given, else the one named before, else en-US."""
    if given is None:
        return voice_language.held(earlier.evidence if earlier is not None else None)
    try:
        return voice_language.parse(given)
    except voice_language.LanguageRefused as refused:
        raise VoiceRefused(f"{refused}. Nothing was read or written.") from None


def _definition(version: dict) -> dict:
    held = version.get("definition")
    return held if isinstance(held, dict) else {}


def check_current(project: Project, ava: str, session: Session) -> None:
    """Refuse a voice test when the AVA is no longer what you named: another ProductionReady
    version, or other tools, than its Voice target record holds. One read; nothing is written."""
    held = required(project, ava, session.org).evidence
    version = McpHarnessReader(session.invoke).get_latest_published_version(held["agentId"])
    now = _evidence(held["agentId"], held["agentName"], version or {}, session.org_id)
    if version is not None and (now["version"], now["tools"]) == (held["version"], held["tools"]):
        return
    seen = f"version {now['version']}" if version is not None else "no ProductionReady version"
    raise VoiceRefused(
        f"{held['agentName']} changed since it was named for {ava}: version {held['version']} "
        f"then, {seen} now. Run voice-target --ava {ava} --org {session.org} --agent-id "
        f"{held['agentId']} again (it reads only), then voice-golden and voice-estimate, so the "
        "test set and the figures are the ones for what callers reach. Nothing was dialled."
    )


def _evidence(agent_id: str, agent_name: str, version: dict, org_id: str) -> dict:
    definition = _definition(version)
    tools = [t.get("name") for t in definition.get("tools") or [] if isinstance(t, dict)]
    events = [e for e in definition.get("events") or [] if isinstance(e, dict)]
    return {
        "agentId": agent_id,
        "agentName": agent_name,
        "version": str(version.get("version") or ""),
        "tools": sorted({str(name) for name in tools if name}),
        "endPhrases": [
            str(e["message"]) for e in events if e.get("type") in _END_EVENTS and e.get("message")
        ],
        "orgId": org_id,
        # the AVA's start inputs, name to type: a template line passes the ones --input gives
        "inputs": voice_inputs.offered(definition),
        # what a caller says for each tool: the test set needs a test value for each
        "callerInputs": _caller_inputs(definition),
        "published": str(version.get("dateModified") or "")[:10],
        "about": _about(definition),
    }


def _caller_inputs(definition: dict) -> dict[str, list[str]]:
    """Each tool's inputs the caller gives (source User), by tool name; tools with none left out."""
    found: dict[str, list[str]] = {}
    for tool in definition.get("tools") or []:
        if not isinstance(tool, dict) or not tool.get("name"):
            continue
        given = [
            str(item["targetName"])
            for item in tool.get("inputs") or []
            if isinstance(item, dict) and item.get("source") == "User" and item.get("targetName")
        ]
        if given:
            found[str(tool["name"])] = given
    return found


def _about(definition: dict) -> str:
    """The role's first sentence, so the AVA can be told apart from others of a like name."""
    role = " ".join(str(definition.get("role") or "").split())
    first = role.split(". ")[0].rstrip(".")
    return first[:160] + ("..." if len(first) > 160 else "")


def is_outbound(evidence: dict | None) -> bool:
    """Whether a Voice target record names an AVA that places calls; inbound when it predates
    directions."""
    return (evidence or {}).get("direction") == OUTBOUND


def _direction_lines(evidence: dict, places_calls: bool) -> list[str]:
    if is_outbound(evidence):
        return [
            "  it places calls: the person it calls answers with each scenario's first caller "
            "line, then the AVA speaks. A start value that says why it calls (a call reason) is "
            "still a voice-enable --input"
        ]
    if places_calls:
        return [
            "  its name or role says it places calls: if it phones people, name it again with "
            "--direction outbound, so the person called answers first"
        ]
    return []


def _named_lines(
    ava: str,
    org: str,
    evidence: dict,
    brand_found: str | None = None,
    *,
    places_calls: bool = False,
) -> list[str]:
    tools = ", ".join(evidence["tools"]) or "none"
    given = evidence.get("callerInputs") or {}
    extra = [f"  about: {evidence['about']}"] if evidence.get("about") else []
    if given:
        listed = "; ".join(f"{tool} ({', '.join(names)})" for tool, names in given.items())
        extra.append(
            f"  what callers give its tools: {listed}: the test set needs a test value for each "
            "that its data accepts"
        )
    if brand_found:
        extra.append(
            f"  callers think they phone {brand_found} (from its role): the project's brand"
        )
    inputs = evidence.get("inputs") or {}
    takes = (
        [
            f"  its start values: {', '.join(f'{n} ({k})' for n, k in inputs.items())}: a "
            "template test line passes only the ones voice-enable --input NAME=VALUE gives"
        ]
        if inputs
        else []
    )
    return [
        f"voice target: {ava} in {org} is {evidence['agentName']} ({evidence['agentId']}), "
        f"ProductionReady version {evidence['version']}"
        + (f", published {evidence['published']}" if evidence.get("published") else ""),
        f"  its tools: {tools}",
        *extra,
        *takes,
        *_spoken_lines(voice_language.held(evidence)),
        *_direction_lines(evidence, places_calls),
        "  every test call runs these tools for real: go on only when each is safe to run with "
        "made-up callers",
        "  read only: the AVA was not changed, and a voice test never changes it",
    ]


def _spoken_lines(tag: str) -> list[str]:
    said = (
        f"  callers speak {voice_language.name(tag)}: the test line, the caller and the judge "
        "all use it"
    )
    if tag == voice_language.DEFAULT:
        said += " (voice-target --language fr-CA, for one, names another)"
    doubt = voice_language.unproven(tag)
    return [said, *([f"  {doubt}"] if doubt else [])]


# --- the test line ------------------------------------------------------------------------------


def line_check(project: Project, ava: str, org: str, *, existing: bool = False) -> _Check:
    """The scan's line check. The facts hold what enabling reads: the AVA to call and that its
    line is made from the bundled template (or, `existing`, runs through a flow in the org)."""
    found = target(project, ava, org)
    if found is None:
        fix = f"voice-target --ava {ava} --org {org} --agent-id <id>"
        return False, f"missing: an AVA to call for {ava} in {org} ({fix})", {}
    held = found.evidence
    tag = voice_language.held(held)
    line = (
        f"{_EXISTING_NOTE} (its own language applies; the caller speaks {voice_language.name(tag)})"
        if existing
        else "the test line is made for it from the bundled template, in "
        + voice_language.name(tag)
    )
    text = (
        f"{ava} calls {held['agentName']} ({held['agentId']}), ProductionReady version "
        f"{held['version']}: {line}"
    )
    if voice_language.unproven(tag):
        text += " (unproven: no voice test in it has passed here yet)"
    return True, f"ok: {text}", {"target": dict(held)}


def planned_names(agent_name: str) -> dict[str, str]:
    """The six objects' names enabling gives: the trunk, the number range and the schema are the
    org's shared ones; the two flows and the route carry "(standalone)"."""
    names = voice_config.planned_names(agent_name)
    return {key: _own(value) if key in _OWN else value for key, value in names.items()}


def _own(name: str | None) -> str | None:
    if not name or not name.startswith(_PREFIX):
        return name
    return _OWN_PREFIX + name[len(_PREFIX) :]


def division() -> dict:
    """The division the test line's flows go in: the one the credentials file names ("Flow
    division"), else Home. Its id is not known before the flows exist; the setup reads it from
    the inbound flow it made, should the call route need it."""
    return {"id": None, "name": os.environ.get(FLOW_DIVISION, "").strip() or _HOME}


def _template_settings(aimed: dict, speech: dict) -> LineSettings:
    """The template's speech settings for this target: its language, the apologies in it, and
    what voice-enable gave of the production flow's greeting and voice (voice_speech)."""
    tag = voice_language.held(aimed)
    return replace(
        TEMPLATE,
        language=voice_language.line(tag),
        apologies=voice_language.apologies(tag),
        greeting=speech.get("greeting"),
        tts_engine=speech.get("ttsEngine"),
        tts_voice=speech.get("ttsVoice"),
        stt_engine=speech.get("sttEngine"),
        barge_in=speech.get("bargeIn", TEMPLATE.barge_in),
    )


def config(held: dict, facts: dict, session: Session) -> dict:
    """config.json as `init` wrote it, filled for a template line to the target: the AVA itself
    (no copy), the template's speech settings, the AVA's own last words, the three own objects
    renamed. A new dict; nothing is written."""
    aimed = facts["target"]
    # a config.json last on flows already in the org gets the template's own names back first
    held = voice_config.off_existing(held, voice_config.planned_names(aimed["agentName"]))
    filled = voice_config.filled(
        held,
        agent_id=aimed["agentId"],
        org_id=session.org_id,
        org_name=facts["orgName"],
        division=division(),
        site=facts["site"],
        settings=_template_settings(aimed, dict(facts.get("speech") or {})),
        end_phrases=list(aimed.get("endPhrases") or []),
    )
    genesys = dict(filled["genesys"])
    # what a setup already made keeps its name (the bundled setup finds its bot flow by name):
    # the name the project's records hold (voice_state.made_names, in facts["made"]: it outlives
    # the id enable clears in config.json), else the one config.json holds by an id. What is new
    # is named after the AVA's whole name, not init's cut (voice_config.planned_names).
    recorded = dict(facts.get("made") or {})
    saved = voice_config.object_ids(held)
    named = planned_names(aimed["agentName"])
    for key in _OWN:
        block = dict(genesys.get(_NAME_AT[key]) or {})
        kept = _own(block.get("name")) if saved.get(key) else None
        genesys[_NAME_AT[key]] = {**block, "name": recorded.get(key) or kept or named[key]}
    # the AVA's start values the scan checked (voice_inputs), passed by the template bot flow;
    # none given leaves config.json as the bundled template knows it
    inputs = dict(facts.get("inputs") or {})
    passed = {"ava_inputs": inputs} if inputs else {}
    genesys["bot_flow"] = {**genesys["bot_flow"], "source": "template", **passed}
    genesys["tts"] = {**genesys["tts"], "copied_from": None}
    return {**filled, "genesys": genesys}


# --- a line through a flow that is already in the org --------------------------------------------


def refuse_switch(
    project: Project, ava: str, org: str, *, existing: bool, line: dict | None = None
) -> None:
    """Refuse to move a key from one kind of line to another (a template line, or a line through
    an existing flow; with `line`, another existing flow than the one it is set up on) while
    anything of its voice setup is still recorded: the objects made for the first would be read
    as the second's. voice-cleanup first."""
    held = voice_state.line(project, ava, org)
    if held is None:
        return
    was, wanted = voice_state.flows_of(held), voice_state.flows_of(line)
    if bool(was) == existing and (not was or line is None or was == wanted):
        return
    clean = f"voice-cleanup --org {org} --ava {ava} --line-only --confirm-delete first"
    kept = "(it keeps the trunk, the number and the conversation schema for the next line)"
    if not was:
        raise VoiceRefused(
            f"voice testing for {ava} in {org} is set up on a template test line, and "
            f"--inbound-flow would move it to a flow of your own: {clean} {kept}, then "
            "voice-enable with --inbound-flow. Nothing was changed."
        )
    raise VoiceRefused(
        f"voice testing for {ava} in {org} runs through the existing inbound flow "
        f"{held.get('inboundFlowName')} ({held.get('inboundFlowId')}) with the bot flow "
        f"{held.get('botFlowName')} ({held.get('botFlowId')}). To move it to another line, "
        f"{clean} {kept}, then voice-enable again; to go on with this one, pass --inbound-flow "
        f"{held.get('inboundFlowId')} --bot-flow {held.get('botFlowId')}. Nothing was changed."
    )


def inbound_check(project: Project, session: Session, named: str) -> _Check:
    """The scan's check of --inbound-flow: the one published inbound call flow of the org with
    exactly this id, else exactly this name (case does not matter). One read of the org; none,
    or several, is a missing line that lists what was found."""
    org, wanted = session.org, named.strip()
    asked = f'inbound flow "{wanted}"'
    try:
        got = session.invoke(
            "list_flows", {"flowType": _INBOUND_TYPE, "pageSize": 100, "fetchAll": True}
        )
    except HarnessError as exc:
        return _missing(asked, f"the inbound call flows of {org} could not be read: {exc}")
    flows = _flows(got.get("items"))
    found = _matches(flows, wanted)
    again = "Rerun with --inbound-flow"
    if not found:
        cut = " (the listing was cut short)" if got.get("truncated") else ""
        listed = _listing(flows, "Its inbound call flows: ", f"{org} lists no inbound call flow")
        return _missing(
            asked,
            f"no inbound call flow of {org} has that id or that name{cut}. {listed}. "
            f'{again} "<name or id>"',
        )
    if len(found) > 1:
        return _missing(
            asked,
            f"{len(found)} inbound call flows of {org} have that name: {_named(found)}. {again} "
            "<the id of the one you mean>",
        )
    flow = found[0]
    shown = f"{flow.get('name')} ({flow['id']})"
    if flow["id"] in voice_state.owned(project, org):
        return _missing(
            "an inbound flow of your own",
            f"{shown} is a test line flow this project's voice-enable created: name the flow "
            "your callers reach",
        )
    if not flow.get("publishedVersion"):
        return _missing(
            f"a published version of inbound flow {shown}",
            "a call route only sends calls to a published flow: its owner publishes it, this "
            "tool never does",
        )
    said = f"ok: inbound flow {shown} is published in {org}: it is used as it is"
    return True, said, {"inboundFlow": {"id": str(flow["id"]), "name": str(flow.get("name"))}}


def bot_check(project: Project, ava: str, session: Session, named: str | None) -> _Check:
    """The scan's check of the bot flow that carries the AVA's turns, which the pipeline reads
    each call's tool calls and timing from: the one --bot-flow names (its exact id, else its
    exact name), else the one flow of this AVA's Monitor target in the org. It must be in the
    org, of the type a phone call runs, and published. One read of the org."""
    org = session.org
    aimed = target(project, ava, org)
    whose = f"the bot flow that carries {aimed.evidence['agentName'] if aimed else ava}'s turns"
    again = 'rerun with --bot-flow "<name or id>"'
    wanted, source = (named or "").strip(), "named with --bot-flow"
    if not wanted:
        wanted, why = _monitored(project, ava, org, aimed)
        if wanted is None:
            return _missing(whose, f"{why}: {again}")
        source = f"taken from the Monitor target of {ava}, which holds this one flow"
    try:
        flows, cut = monitor_target.bot_flows(session.invoke)
    except HarnessError as exc:
        return _missing(whose, f"the bot flows of {org} could not be read: {exc}")
    found = _matches(flows, wanted)
    if not found and cut:  # the listing was cut short: ask for the flows named like it
        try:
            flows = monitor_target.bot_flows(session.invoke, wanted)[0]
        except HarnessError as exc:
            return _missing(whose, f"the bot flows of {org} could not be read: {exc}")
        found = _matches(flows, wanted)
    if len(found) != 1:
        lead = f'no bot flow of {org} has the id or the name "{wanted}"'
        if found:
            lead = f'{len(found)} bot flows of {org} are named "{wanted}": {_named(found)}'
        elif flows or cut:
            lead += f". {_listing(flows, 'Its bot flows: ', 'the listing was cut short')}"
        return _missing(whose, f"{lead}: {again}")
    flow = found[0]
    shown = f"{flow.get('name')} ({flow['id']})"
    if flow["id"] in voice_state.owned(project, org):
        return _missing(
            "a bot flow of your own",
            f"{shown} is a test line flow this project's voice-enable created: {again}",
        )
    if str(flow.get("type") or "").lower() != _BOT_TYPE:
        return _missing(
            "a bot flow for phone calls",
            f"{shown} is a {flow.get('type')} flow, and a call runs a flow of type {_BOT_TYPE}: "
            f"{again}",
        )
    if not flow.get("publishedVersion"):
        return _missing(
            f"a published version of bot flow {shown}",
            "its owner publishes it, this tool never does",
        )
    said = f"ok: bot flow {shown} carries the AVA's turns ({source})"
    return True, said, {"botFlow": {"id": str(flow["id"]), "name": str(flow.get("name"))}}


def _monitored(
    project: Project, ava: str, org: str, aimed: Record | None
) -> tuple[str | None, str]:
    """The id of the one bot flow this AVA's Monitor target in the org holds, or None and why
    there is not exactly one to take."""
    held = monitor_target.targets(project, org).get(ava)
    if held is None:
        return None, f"{ava} has no Monitor target in {org}"
    agent = held.evidence.get("agentId")
    if aimed is not None and agent != aimed.evidence.get("agentId"):
        return None, f"the Monitor target of {ava} is for another AVA ({agent})"
    flows = _flows(held.evidence.get("flows"))
    if len(flows) != 1:
        listed = f": {_named(flows)}" if flows else ""
        return None, f"the Monitor target of {ava} holds {len(flows)} bot flows{listed}"
    return str(flows[0]["id"]), ""


def line_of(facts: Mapping) -> dict | None:
    """The line through existing flows a scan found, as a setup record holds it (`line`); None
    until both of its flows are found."""
    inbound, bot = facts.get("inboundFlow"), facts.get("botFlow")
    if not inbound or not bot:
        return None
    return {
        "existing": True,
        "inboundFlowId": inbound["id"],
        "inboundFlowName": inbound["name"],
        "botFlowId": bot["id"],
        "botFlowName": bot["name"],
    }


def existing_names(agent_name: str, inbound_flow_id: str = "") -> dict[str, str]:
    """The names of what enabling creates for a line through an existing flow: the org's shared
    trunk, number range and schema, and a call route named apart from a template line's."""
    names = voice_config.planned_names(agent_name)
    route = voice_config.existing_route_name(agent_name, inbound_flow_id)
    return {**{k: v for k, v in names.items() if k not in _OWN}, CALL_ROUTE: route}


def existing_config(held: dict, facts: dict, session: Session) -> dict:
    """config.json as `init` wrote it, filled for a line through the flows the scan found: the
    AVA itself, its own last words (they still end a call), both flows by id and marked as not
    this tool's, and the call route's own name. A new dict; nothing is written."""
    aimed, line = facts["target"], facts["line"]
    filled = voice_config.filled(
        held,
        agent_id=aimed["agentId"],
        org_id=session.org_id,
        org_name=facts["orgName"],
        division=division(),
        site=facts["site"],
        settings=replace(EXISTING, language=voice_language.line(voice_language.held(aimed))),
        end_phrases=list(aimed.get("endPhrases") or []),
    )
    return voice_config.on_existing(
        filled,
        inbound={"id": line["inboundFlowId"], "name": line["inboundFlowName"]},
        bot={"id": line["botFlowId"], "name": line["botFlowName"]},
        route_name=voice_config.existing_route_name(aimed["agentName"], line["inboundFlowId"]),
    )


def _missing(what: str, fix: str) -> _Check:
    return False, f"missing: {what} ({fix})", {}


def _flows(listed: object) -> list[dict]:
    rows = listed if isinstance(listed, list) else []
    return [dict(flow) for flow in rows if isinstance(flow, Mapping) and flow.get("id")]


def _matches(flows: list[dict], wanted: str) -> list[dict]:
    """The flow with exactly this id; else every flow with exactly this name, whatever its case."""
    by_id = [flow for flow in flows if flow["id"] == wanted]
    if by_id:
        return by_id[:1]
    name = wanted.casefold()
    return [flow for flow in flows if str(flow.get("name") or "").casefold() == name]


def _named(flows: list[dict]) -> str:
    return ", ".join(f"{flow.get('name')} ({flow['id']})" for flow in flows)


def _listing(flows: list[dict], lead: str, none: str) -> str:
    """The flows a missing line names, _LISTED at most."""
    if not flows:
        return none
    more = f", and {len(flows) - _LISTED} more" if len(flows) > _LISTED else ""
    return f"{lead}{_named(flows[:_LISTED])}{more}"


def source(
    project: Project, ava: str, org: str, *, workspace: Path, attempts: int
) -> tuple[str, tuple[str, tuple[dict, ...], dict]]:
    """What a voice test plays: the version a call reaches and the suite written from the golden
    test set. Reads the folder; writes nothing."""
    held = required(project, ava, org).evidence
    golden = voice_golden.load(voice_golden.path(workspace.parent, ava))
    text, uats, suite_file = voice_golden.suite(
        golden,
        held["tools"],
        slug=ava,
        ava_name=held["agentName"],
        attempts=attempts,
        language=voice_language.held(held),
        outbound=is_outbound(held),
    )
    return held["version"], (text, tuple(uats), suite_file)
