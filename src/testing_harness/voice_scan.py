"""The scan voice-enable runs first, and alone without --confirm-apply: one line per thing voice
testing needs, `ok:` or `missing:` with its fix, every check run whatever the ones before it said
(so you fix several things in one pass), then what enabling would create in the org, by name. It
reads only: the bundled CLI's read commands, the project file and openai.env's state; nothing in
the project folder or the org changes.

With --inbound-flow the test number is pointed at an inbound call flow that is already in the org:
the scan finds that flow and its bot flow by a read of the org, names both by name and id as used
as they are, lists only what enabling creates (no flow), and says in plain words what running your
own flow in a test means."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from testing_harness import voice_cli, voice_inputs, voice_only, voice_speech, voice_state
from testing_harness.harness.client import HarnessError
from testing_harness.org.permissions import voice
from testing_harness.project import Project
from testing_harness.session import Session
from testing_harness.voice_answers import said
from testing_harness.voice_cli import MAIN, VoiceCliError, VoiceRefused, VoiceRunner
from testing_harness.voice_config import (
    BOT_FLOW,
    CALL_ROUTE,
    DID_POOL,
    INBOUND_FLOW,
    LABELS,
    OBJECTS,
    SCHEMA,
    TRUNK,
)
from testing_harness.voice_state import refuse_production

RECORDED = "Both sides of every test call are recorded in this org."
# Said after what enabling would create: the trunk, the number and the schema are reused whenever
# the org has them, and voice-reuse names which, from voice-enable's own dry run.
REUSE_HINT = "voice-reuse names which of these the org already has: enabling reuses those."
_KEY_FIX = (
    "put a project key from platform.openai.com in openai.env at the repo root as "
    "`API Key: sk-proj-...` (in your editor, never in a chat), then `chmod 600 openai.env`"
)
_KEY_STATES = {
    "missing": "no usable openai.env at the repo root",
    "not owner-only": "openai.env can be read by other users",
    "no API Key line": "openai.env has no `API Key:` line",
    "not a project key": "the key in openai.env is not a project key",
}
_NOTES = {
    TRUNK: "one for every AVA voice-tested in the org, reused when it is there",
    DID_POOL: "nobody can dial it from outside",
    SCHEMA: "one per org, reused when it is there",
    BOT_FLOW: voice_only.BOT_NOTE,
}
# What a line through your own flow means, said before anything is created; {inbound} and {bot}
# are the two flows' names.
EXISTING_WARNINGS = (
    "Every test call runs {inbound} for real, including its menus, its data actions and its "
    "transfers.",
    "A call the flow transfers to a queue waits there until the call's time limit unless "
    "something answers.",
    "The flow's own speech settings apply (its voice, its language, when a caller can "
    "interrupt): that is the point of testing through it.",
    "A scenario must get the caller through any menu before the AVA: a spoken choice, or a "
    'keypad step ({{"keys": "1"}} in the test set).',
    "A call ends when the flow hangs up or the AVA says its last words. A flow that keeps the "
    "line open after the AVA runs each call to its time limit.",
    'A {{"transfers": true}} check passes when the call reaches a queue or a person in this '
    "org. Another kind of transfer may not be seen as one.",
    "What the flow says before the AVA (a greeting, a menu) is heard and judged with the AVA's "
    "own words.",
    "Tool-call checks and timing are read from {bot}: a call that never reaches it, or reaches "
    "another bot flow first, has none.",
)

_Check = tuple[bool, str, dict]


def _ok(text: str, **facts) -> _Check:
    return True, f"ok: {text}", facts


def _missing(what: str, fix: str) -> _Check:
    return False, f"missing: {what} ({fix})", {}


def scan(
    project: Project,
    ava: str,
    session: Session,
    cli: VoiceRunner,
    *,
    root: Path,
    site: str | None,
    inbound_flow: str | None = None,
    bot_flow: str | None = None,
    inputs: Mapping[str, str] | None = None,
    speech: Mapping[str, str] | None = None,
) -> tuple[bool, list[str], dict]:
    """(ready, lines to print, facts). Reads only: nothing in the project folder or the org changes.
    Every check runs, whatever the ones before it said, so you fix all of it in one pass;
    `facts` carries what enable needs (the org's name, the AVA to call, the site, on a template
    line the AVA's start values `inputs` checked against its own inputs (voice_inputs), and with
    `inbound_flow` the `line`: that flow and its bot flow, as found in the org). A key set up on
    one kind of line is refused the other before anything is read (voice_only.refuse_switch)."""
    refuse_production(project, session.org)
    blockers: list[str] = []  # what stops every bundled command (Node, the bundle)
    org, existing = session.org, inbound_flow is not None
    if existing and inputs:
        raise VoiceRefused(
            "--input sets the AVA's start values on a template test line: through "
            "--inbound-flow, your flow passes its own"
        )
    if existing and speech:
        raise VoiceRefused(
            "--greeting, --tts-engine, --tts-voice, --stt-engine and --barge-in set how a "
            "template test line speaks: through --inbound-flow, your flow's own apply"
        )
    voice_only.refuse_switch(project, ava, org, existing=existing)
    checks: list[Callable[[], _Check]] = [
        lambda: _node(blockers),
        lambda: _bundle(root, blockers),
        lambda: _key(root, cli, blockers),
        lambda: _org(session, cli, blockers),
        lambda: voice_only.line_check(project, ava, org, existing=existing),
    ]
    if inbound_flow is not None:
        checks += [
            lambda: voice_only.inbound_check(project, session, inbound_flow),
            lambda: voice_only.bot_check(project, ava, session, bot_flow),
        ]
    checks += [
        lambda: _byoc(org, cli, blockers),
        lambda: _site(org, cli, site, blockers),
        lambda: _permissions(session),
    ]
    ready, lines, facts = True, [], {}
    for check in checks:
        passed, line, found = check()
        ready, facts = ready and passed, {**facts, **found}
        lines.append(line)
    if not existing:
        if "target" in facts:  # the AVA to call is known: its start values on the template line
            passed, line, found = voice_inputs.check(facts["target"], dict(inputs or {}))
            ready, facts = ready and passed, {**facts, **found}
            lines.append(line)
            held = dict(speech or {})
            passed, line, found = voice_speech.check(facts["target"], held, _speech(session, held))
            ready, facts = ready and passed, {**facts, **found}
            lines.append(line)
        # the line's objects a setup of this AVA already made keep their names (voice_only.config)
        facts = {**facts, "made": voice_state.made_names(project, ava, org)}
        return ready, lines + _would_create(project, ava, org, facts.get("orgName")), facts
    line = voice_only.line_of(facts)
    if line is None:  # a flow is missing: its line above says how to name it
        return ready, lines, facts
    voice_only.refuse_switch(project, ava, org, existing=True, line=line)
    lines += _called_by(cli, blockers, line)
    lines += _would_create_existing(project, ava, org, facts.get("orgName"), line)
    return ready, lines, {**facts, "line": line}


def _speech(session: Session, speech: dict) -> dict:
    """The org's speech engines (list_speech), and the named engine's voices, for the template
    line's names to be checked against before anything is written; {"unread": why} when the
    org could not be asked (the names then pass as given, and the scan says so)."""
    args = {"ttsEngine": speech["ttsEngine"]} if speech.get("ttsEngine") else {}
    try:
        return session.invoke("list_speech", args)
    except HarnessError as exc:
        return {"unread": f"the org's speech engines were not read: {exc}"}


def _ask(cli: VoiceRunner, blockers: list[str], skill: str, *args: str) -> tuple[dict, str | None]:
    """A bundled command's answer, or why it gave none (shortened when it is a blocker above)."""
    try:
        return cli.run(skill, *args), None
    except (VoiceRefused, VoiceCliError) as exc:
        return {}, "it needs what is missing above first" if str(exc) in blockers else str(exc)


def _node(blockers: list[str]) -> _Check:
    try:
        path = voice_cli.node()
    except VoiceRefused as exc:
        blockers.append(str(exc))
        return _missing(f"Node.js {voice_cli.MIN_NODE} or later", str(exc))
    return _ok(f"Node.js {voice_cli.MIN_NODE} or later ({path})")


def _bundle(root: Path, blockers: list[str]) -> _Check:
    try:
        voice_cli.bundle(root)
    except VoiceRefused as exc:
        blockers.append(str(exc))
        return _missing("the bundled voice CLI", str(exc))
    return _ok("the bundled voice CLI (vendor/voice-uat)")


def _key(root: Path, cli: VoiceRunner, blockers: list[str]) -> _Check:
    state = voice_cli.key_state(root)
    if state != "set":
        fix = "run `chmod 600 openai.env`" if state == "not owner-only" else _KEY_FIX
        return _missing(f"the OpenAI key, {_KEY_STATES.get(state, state)}", fix)
    answer, error = _ask(cli, blockers, MAIN, "doctor")
    if error or not answer.get("ok"):
        problems = [str(problem) for problem in answer.get("problems") or []]
        return _missing(
            "an OpenAI key OpenAI accepts", error or "; ".join(problems) or said(answer)
        )
    return _ok(
        "the OpenAI key in openai.env: OpenAI accepts it and offers the caller and judge models"
    )


def _org(session: Session, cli: VoiceRunner, blockers: list[str]) -> _Check:
    answer, error = _ask(cli, blockers, MAIN, "whoami")
    org = answer.get("org") if isinstance(answer.get("org"), dict) else {}
    if error is None and answer.get("ok") and org.get("id") == session.org_id:
        name = str(org.get("name") or "")
        reached = f"the credentials reach {session.org}"
        return _ok(f"{reached}: {name} ({session.org_id})", orgName=name)
    if error is None:
        error = said(answer) if not answer.get("ok") else f"they reach {org.get('id')}"
    fix = f"{error}; check the Client ID, Client Secret and Region lines of {session.org}.env"
    return _missing(f"credentials that reach {session.org}", fix)


def _byoc(org: str, cli: VoiceRunner, blockers: list[str]) -> _Check:
    answer, error = _ask(cli, blockers, "gc-telephony", "trunk-types")
    kinds = [t for t in answer.get("trunkTypes") or [] if isinstance(t, dict)]
    if error is None and any(t.get("profile") == "byoc-carrier" for t in kinds):
        return _ok(f"{org} offers BYOC Cloud trunks (BYOC carrier)")
    if error is None:
        error = (
            said(answer)
            if not answer.get("ok")
            else ("its trunk types include no BYOC carrier: the org's admin turns on BYOC Cloud")
        )
    return _missing(f"BYOC Cloud in {org}", error)


_FOR = {
    voice.SETUP: "to set the test line up",
    voice.TEST: "to run a test",
    voice.CLEANUP: "to turn it off",
}


def _permissions(session: Session) -> _Check:
    """Whether the OAuth client may set the test line up, run a test and turn it off, asked of
    Genesys before anything is written (check_voice_access). A permission held only in another
    division counts as missing: the client then cannot see that division's call routes and
    flows, and a test number on a route it cannot see looks free (2026-12-11)."""
    try:
        found = session.invoke("check_voice_access", {}).get("permissions") or {}
    except HarnessError as exc:
        return _ok(
            f"the OAuth client's permissions were not checked ({exc}): a missing one stops "
            "voice-enable partway, naming it"
        )
    where = found.get("division") or "the home division"
    if found.get("ready"):
        return _ok(
            "the OAuth client holds the permissions voice testing needs to set the test line "
            f"up, run a test and turn it off, in {where}"
        )
    parts = [_wanted(need) for need in found.get("missing") or []]
    for need in found.get("elsewhere") or []:
        held = ", ".join(need.get("divisions") or []) or "another division"
        parts.append(
            f"{' or '.join(need.get('permissions') or [])} is held only in {held}, not in "
            f"{where}, where the test line goes: the client cannot see that division's call "
            "routes and flows"
        )
    fix = (
        "add them to the OAuth client's role in Genesys Cloud (in a test org, an admin role is "
        "simplest), or name the division the role holds them in as a `Flow division:` line in "
        f"{session.org}.env; then scan again"
    )
    return _missing(f"permissions for voice testing: {'; '.join(parts)}", fix)


def _wanted(need: dict) -> str:
    names = " or ".join(need.get("permissions") or [])
    stages = [_FOR.get(stage, stage) for stage in need.get("tools") or []]
    return f"{names} ({', '.join(stages)})" if stages else names


def _site(org: str, cli: VoiceRunner, wanted: str | None, blockers: list[str]) -> _Check:
    """The site the trunk takes calls at: one of the org's own, never a Genesys-managed one."""
    answer, error = _ask(cli, blockers, "gc-telephony", "list", "--resource", "site", "--all")
    if error is not None or not answer.get("ok"):
        return _missing(f"a site for the trunk in {org}", error or said(answer))
    sites = [
        {"id": e["id"], "name": e["name"]}
        for e in answer.get("entities") or []
        if isinstance(e, dict) and e.get("id") and e.get("name")
        if not (e.get("managed") or e.get("coreSite"))
    ]
    choose = f'rerun with --site "<one of: {", ".join(s["name"] for s in sites)}>"'
    chosen = [s for s in sites if wanted is None or s["name"] == wanted]
    if not sites:
        fix = "it has only Genesys-managed sites: its admin creates one"
        return _missing(f"a site of {org}'s own for the trunk", fix)
    if wanted is not None and len(chosen) != 1:
        why = "two sites have that name" if chosen else f"not one of {org}'s own sites"
        return _missing(f'site "{wanted}"', f"{why}: {choose}")
    if len(chosen) != 1:
        return _missing("which site", choose)
    return _ok(f"site {chosen[0]['name']} takes the test calls", site=chosen[0])


def _would_create(project: Project, ava: str, org: str, org_name: str | None) -> list[str]:
    aimed = voice_only.target(project, ava, org)
    if aimed is None:  # no AVA named yet: the line check above says how to name one
        return []
    names = {
        **voice_only.planned_names(aimed.evidence["agentName"]),
        **voice_state.made_names(project, ava, org),  # what a setup made keeps its name
    }
    where = f"{org} ({org_name})" if org_name else org
    lines = [f"Enabling would create in {where}:"]
    for key in OBJECTS:
        note = f" ({_NOTES[key]})" if key in _NOTES else ""
        lines.append(f"  {LABELS[key]}: {names[key]}{note}")
    return [*lines, REUSE_HINT, "The AVA and its own line are not changed.", RECORDED]


def _called_by(cli: VoiceRunner, blockers: list[str], line: dict) -> list[str]:
    """A note, never a refusal, when the org does not list the inbound flow among the flows that
    call the bot flow: the calls may still reach it through another flow, and only a call that
    reaches it has tool calls and timing to read. One read (gc-architect flow-dependencies)."""
    inbound, bot = line["inboundFlowName"], line["botFlowName"]
    answer, error = _ask(
        cli, blockers, "gc-architect", "flow-dependencies", "--flow-id", line["botFlowId"],
        "--direction", "consumers",
    )  # fmt: skip
    listed = answer.get("consumers") if isinstance(answer.get("consumers"), dict) else {}
    rows = listed.get("entities")
    if error is not None or not answer.get("ok") or not isinstance(rows, list):
        why = error or said(answer)
        return [f"note: what calls {bot} could not be read ({why}): check that {inbound} does"]
    callers = [row for row in rows if isinstance(row, dict) and row.get("deleted") is not True]
    if any(row.get("id") == line["inboundFlowId"] for row in callers):
        return []
    names = ", ".join(str(row.get("name")) for row in callers[:5]) or "no flow"
    return [
        f"note: {inbound} does not call {bot} itself (the org lists {names} as calling it). If "
        "the test calls reach it another way, go on; if they never reach it, every tool-call "
        "check fails and no timing is read"
    ]


def _would_create_existing(
    project: Project, ava: str, org: str, org_name: str | None, line: dict
) -> list[str]:
    """What enabling a line through your own flow creates (no flow), the two flows it uses as
    they are, by name and id, and what running them in a test means."""
    aimed = voice_only.target(project, ava, org)
    if aimed is None:
        return []
    inbound, bot = line["inboundFlowName"], line["botFlowName"]
    names = voice_only.existing_names(aimed.evidence["agentName"], line["inboundFlowId"])
    notes = {**_NOTES, CALL_ROUTE: f"from that number to {inbound}"}
    where = f"{org} ({org_name})" if org_name else org
    lines = [f"Enabling would create in {where}:"]
    lines += [f"  {LABELS[key]}: {names[key]} ({notes[key]})" for key in OBJECTS if key in names]
    lines += [
        REUSE_HINT,
        "Used as they are, never changed, published or deleted:",
        f"  {LABELS[INBOUND_FLOW]}: {inbound} ({line['inboundFlowId']})",
        f"  {LABELS[BOT_FLOW]}: {bot} ({line['botFlowId']})",
        "Before you turn it on:",
    ]
    lines += [f"  {text.format(inbound=inbound, bot=bot)}" for text in EXISTING_WARNINGS]
    return [*lines, "The AVA and the two flows are not changed.", RECORDED]
