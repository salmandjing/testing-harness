"""The AVA a voice test calls: one already in the org, named by its id.

You name the AVA (`voice-target`), by its id, never by its name, and hand in a golden test set
(voice_golden). This module holds what a voice test knows about the AVA and its test line:

- the Voice target record: the AVA's id and name, its ProductionReady version (the one a call
  reaches), its tools' names and its own last words, as read from the org. Reading only: the AVA
  is never written to, and a target with no ProductionReady version is refused, never published.
- the test line: the bundled template's bot flow, which calls the AVA by name, with the template's
  speech settings. Its three objects carry "(standalone)" in their names, so they never share a
  name with voice objects another tool made for the same AVA.

Everything after the target (the scan, the setup, the cap, the calls, the judging, the cleanup by
recorded id) reads the target from here."""

from __future__ import annotations

import os
from pathlib import Path

from testing_harness import voice_config, voice_golden, voice_state
from testing_harness.harness.client import McpHarnessReader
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
# What the scan says of the test line's bot flow.
BOT_NOTE = "made from the bundled template: it calls the AVA and returns its exit reason"
FLOW_DIVISION = FLOW_DIVISION_ENV  # set from the credentials file's "Flow division" line
# The bundled template's speech settings: the platform's default voice, barge-in on, a re-prompt
# after seven seconds of silence.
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
    project: Project, ava: str, session: Session, agent_id: str, *, at: str
) -> tuple[Project, list[str]]:
    """Record the AVA with `agent_id` in the session's org as what `ava` calls. Reads the org and
    writes nothing there. Refused for an AVA with no ProductionReady version (a call reaches that
    version, and this tool never publishes an AVA)."""
    earlier = target(project, ava, session.org) if ava in project.avas else None
    on = voice_state.enabled(project, ava, session.org) if ava in project.avas else None
    if earlier is not None and on is not None and earlier.evidence.get("agentId") != agent_id:
        # the test line was made for the AVA named first: its bot flow calls that one
        raise VoiceRefused(
            f"{ava} names {earlier.evidence.get('agentName')} ({earlier.evidence.get('agentId')}) "
            f"and voice testing is on for it in {session.org}: its test line calls that AVA, so "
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
    evidence = _evidence(agent_id, agent_name, version, session.org_id)
    before = project.with_ava(ava, agent_name)
    after, _ = voice_state.append(
        before, ava, session, at=at, stage=VOICE_TARGET_STAGE, passed=True, evidence=evidence
    )
    return after, _named_lines(ava, session.org, evidence)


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
    definition = version.get("definition") if isinstance(version.get("definition"), dict) else {}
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
    }


def _named_lines(ava: str, org: str, evidence: dict) -> list[str]:
    tools = ", ".join(evidence["tools"]) or "none"
    return [
        f"voice target: {ava} in {org} is {evidence['agentName']} ({evidence['agentId']}), "
        f"ProductionReady version {evidence['version']}",
        f"  its tools: {tools}",
        "  every test call runs these tools for real: go on only when each is safe to run with "
        "made-up callers",
        "  read only: the AVA was not changed, and a voice test never changes it",
    ]


# --- the test line ------------------------------------------------------------------------------


def line_check(project: Project, ava: str, org: str) -> tuple[bool, str, dict]:
    """The scan's line check. The facts hold what enabling reads: the AVA to call and that its
    line is made from the bundled template."""
    found = target(project, ava, org)
    if found is None:
        fix = f"voice-target --ava {ava} --org {org} --agent-id <id>"
        return False, f"missing: an AVA to call for {ava} in {org} ({fix})", {}
    held = found.evidence
    text = (
        f"{ava} calls {held['agentName']} ({held['agentId']}), ProductionReady version "
        f"{held['version']}: the test line is made for it from the bundled template"
    )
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


def config(held: dict, facts: dict, session: Session) -> dict:
    """config.json as `init` wrote it, filled for a template line to the target: the AVA itself
    (no copy), the template's speech settings, the AVA's own last words, the three own objects
    renamed. A new dict; nothing is written."""
    aimed = facts["target"]
    filled = voice_config.filled(
        held,
        agent_id=aimed["agentId"],
        org_id=session.org_id,
        org_name=facts["orgName"],
        division=division(),
        site=facts["site"],
        settings=TEMPLATE,
        end_phrases=list(aimed.get("endPhrases") or []),
    )
    genesys = dict(filled["genesys"])
    for key in _OWN:
        block = dict(genesys.get(_NAME_AT[key]) or {})
        genesys[_NAME_AT[key]] = {**block, "name": _own(block.get("name"))}
    genesys["bot_flow"] = {**genesys["bot_flow"], "source": "template"}
    genesys["tts"] = {**genesys["tts"], "copied_from": None}
    return {**filled, "genesys": genesys}


def source(
    project: Project, ava: str, org: str, *, workspace: Path, attempts: int
) -> tuple[str, tuple[str, tuple[dict, ...], dict]]:
    """What a voice test plays: the version a call reaches and the suite written from the golden
    test set. Reads the folder; writes nothing."""
    held = required(project, ava, org).evidence
    golden = voice_golden.load(voice_golden.path(workspace.parent, ava))
    text, uats, suite_file = voice_golden.suite(
        golden, held["tools"], slug=ava, ava_name=held["agentName"], attempts=attempts
    )
    return held["version"], (text, tuple(uats), suite_file)
