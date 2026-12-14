"""The AVA an SMS test texts: one already in the org, named by its id, as voice_only is for a
voice test.

You name the AVA (`sms-target`), by its id, never by its name, and hand in a golden test set
(`sms-golden`, voice_golden's format). This module holds:

- the SMS target record: the AVA's id and name, its ProductionReady version (the one a bot flow
  reaches), its tools' names, as read from the org. Reading only: the AVA is never written to,
  and a target with no ProductionReady version is refused, never published.
- the golden test set, checked as voice_golden checks it, and refused for SMS when a step presses
  keys: an SMS test only texts.

`sms-enable` takes the bot flow that calls the AVA by `--bot-flow`, read only, and checks that its
published version calls the target (sms_flows)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from testing_harness import voice_golden
from testing_harness.endings import ESCALATION_EXIT
from testing_harness.harness.client import McpHarnessReader
from testing_harness.project import Project, Record
from testing_harness.scenarios import CALLS_TOOL, Keys
from testing_harness.session import Session
from testing_harness.sms_state import SmsRefused, append
from testing_harness.voice_golden import JUDGED, Golden

SMS_TARGET_STAGE = "SMS target"


def applies(project: Project, ava: str) -> bool:
    """Whether `ava` has an AVA named for it in some org of the project."""
    return any(target(project, ava, org) is not None for org in project.orgs)


def target(project: Project, ava: str, org: str) -> Record | None:
    """The AVA named for `ava` in `org`: its latest passing SMS target record there, or None."""
    if ava not in project.avas:
        return None
    return project.latest(ava, org, SMS_TARGET_STAGE)


def required(project: Project, ava: str, org: str) -> Record:
    """The target, or a refusal saying how to name one."""
    found = target(project, ava, org)
    if found is None:
        raise SmsRefused(
            f"no AVA is named for {ava} in {org}: sms-target --ava {ava} --org {org} "
            "--agent-id <id> (`avas` lists the org's AVAs with their ids)"
        )
    return found


def escalation_message(definition: Mapping) -> str:
    """The message an AVA version's Escalation event says when it hands off; "" with none."""
    for event in definition.get("events") or []:
        if isinstance(event, dict) and event.get("type") == ESCALATION_EXIT:
            return str(event.get("message") or "")
    return ""


def _evidence(agent_id: str, agent_name: str, version: dict, org_id: str) -> dict:
    """What the SMS target record keeps of the version a bot flow reaches: its tools' names, and
    its escalation message, which the escalates check reads a hand-off by."""
    definition = version.get("definition") if isinstance(version.get("definition"), dict) else {}
    tools = [t.get("name") for t in definition.get("tools") or [] if isinstance(t, dict)]
    return {
        "agentId": agent_id,
        "agentName": agent_name,
        "version": str(version.get("version") or ""),
        "tools": sorted({str(name) for name in tools if name}),
        "escalation": escalation_message(definition),
        "orgId": org_id,
    }


def name(
    project: Project, ava: str, session: Session, agent_id: str, *, at: str
) -> tuple[Project, list[str]]:
    """Record the AVA with `agent_id` in the session's org as what `ava` texts. Reads the org and
    writes nothing there. Refused for an AVA with no ProductionReady version (a bot flow reaches
    that version; this tool never publishes)."""
    reader = McpHarnessReader(session.invoke)
    agent_name = str(reader.get_ava(agent_id).get("name") or "").strip()
    version = reader.get_latest_published_version(agent_id)
    if not agent_name or version is None:
        raise SmsRefused(
            f"AVA {agent_name or agent_id} has no ProductionReady version in {session.org}: a bot "
            "flow reaches the latest ProductionReady version, so there is nothing to text. Its "
            "owner publishes it; nothing was read further or written."
        )
    evidence = _evidence(agent_id, agent_name, version, session.org_id)
    before = project if ava in project.avas else project.with_ava(ava, agent_name)
    after, _ = append(
        before, ava, session, at=at, stage=SMS_TARGET_STAGE, passed=True, evidence=evidence
    )
    tools = ", ".join(evidence["tools"]) or "none"
    return after, [
        f"SMS target: {ava} in {session.org} is {agent_name} ({agent_id}), ProductionReady "
        f"version {evidence['version']}",
        f"  its tools: {tools}",
        "  read only: the AVA was not changed, and an SMS test never changes it",
    ]


def check_current(project: Project, ava: str, session: Session) -> None:
    """Refuse an SMS test when the target is no longer what you named: another ProductionReady
    version, or other tools, than its SMS target record holds. One read; nothing is written."""
    held = required(project, ava, session.org).evidence
    version = McpHarnessReader(session.invoke).get_latest_published_version(held["agentId"])
    now = _evidence(held["agentId"], held["agentName"], version or {}, session.org_id)
    if version is not None and (now["version"], now["tools"]) == (held["version"], held["tools"]):
        return
    seen = f"version {now['version']}" if version is not None else "no ProductionReady version"
    raise SmsRefused(
        f"{held['agentName']} changed since it was named for {ava}: version {held['version']} "
        f"then, {seen} now. Run sms-target --ava {ava} --org {session.org} --agent-id "
        f"{held['agentId']} again (it reads only), then sms-golden and sms-round. Nothing was "
        "texted."
    )


# --- the golden test set ------------------------------------------------------------------------


def golden(folder: Path, ava: str, tools: list[str], file: Path | None = None) -> Golden:
    """The AVA's golden test set (golden/<ava>.json in the folder, or `file`), checked as
    voice_golden checks it (no real card or account number), with no step that presses keys and
    no tool the AVA lacks."""
    wanted = file or voice_golden.path(folder, ava)
    if not wanted.is_file():
        raise SmsRefused(
            f"no golden test set at {wanted}: sms-golden --ava {ava} --from <file> checks one and "
            "keeps it"
        )
    found = voice_golden.load(wanted)
    keyed = [
        f"scenario {s.id}, caller step {n}"
        for s in found.scenarios
        for n, step in enumerate(s.caller, 1)
        if isinstance(step, Keys)
    ]
    if keyed:
        raise SmsRefused(
            f"the golden test set presses keys ({'; '.join(keyed)}): keys are pressed on a "
            "phone's keypad, and an SMS test only texts. Write each such step as a text."
        )
    unknown = [
        f"{s.id}: {e.tool}"
        for s in found.scenarios
        for e in s.expect
        if e.kind == CALLS_TOOL and e.tool not in tools
    ]
    if unknown:
        raise SmsRefused(
            f"the golden test set names a tool the AVA does not hold ({'; '.join(unknown)}): "
            f"its tools are {', '.join(sorted(tools)) or 'none'}. Name one as its definition "
            "does, or make it a sentence."
        )
    return found


def listing(found: Golden) -> list[str]:
    """The test set as you read it back before any text: each scenario, what the customer
    texts in order, and each thing that must happen with how it is judged."""
    count = len(found.scenarios)
    lines = [
        f"golden test set: {count} scenario{'' if count == 1 else 's'}",
        f"  the customer texts: {found.company}",
        f"  the AVA is for: {found.about}",
    ]
    for scenario in found.scenarios:
        lines.append(f"  {scenario.id}" + (f": {scenario.title}" if scenario.title else ""))
        lines += [f'    customer: "{step}"' for step in scenario.caller]
        for expect in scenario.expect:
            how = "judged from the conversation" if expect.kind == JUDGED else "checked"
            lines.append(f"    {how}: {expect.sentence()}")
        lines += voice_golden.in_code(scenario, "customer")
    return lines
