"""The scan voice-enable runs first, and alone without --confirm-apply: one line per thing voice
testing needs, `ok:` or `missing:` with its fix, every check run whatever the ones before it said
(so you fix several things in one pass), then what enabling would create in the org, by name. It
reads only: the bundled CLI's read commands, the project file and openai.env's state; nothing in
the project folder or the org changes."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from testing_harness import voice_cli, voice_only
from testing_harness.project import Project
from testing_harness.session import Session
from testing_harness.voice_answers import said
from testing_harness.voice_cli import MAIN, VoiceCliError, VoiceRefused, VoiceRunner
from testing_harness.voice_config import BOT_FLOW, DID_POOL, LABELS, OBJECTS, SCHEMA, TRUNK
from testing_harness.voice_state import refuse_production

RECORDED = "Both sides of every test call are recorded in this org."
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
) -> tuple[bool, list[str], dict]:
    """(ready, lines to print, facts). Reads only: nothing in the project folder or the org changes.
    Every check runs, whatever the ones before it said, so you fix all of it in one pass;
    `facts` carries what enable needs (the org's name, the AVA to call, the site)."""
    refuse_production(project, session.org)
    blockers: list[str] = []  # what stops every bundled command (Node, the bundle)
    org = session.org
    checks: list[Callable[[], _Check]] = [
        lambda: _node(blockers),
        lambda: _bundle(root, blockers),
        lambda: _key(root, cli, blockers),
        lambda: _org(session, cli, blockers),
        lambda: voice_only.line_check(project, ava, org),
        lambda: _byoc(org, cli, blockers),
        lambda: _site(org, cli, site, blockers),
    ]
    ready, lines, facts = True, [], {}
    for check in checks:
        passed, line, found = check()
        ready, facts = ready and passed, {**facts, **found}
        lines.append(line)
    return ready, lines + _would_create(project, ava, org, facts.get("orgName")), facts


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
    names = voice_only.planned_names(aimed.evidence["agentName"])
    where = f"{org} ({org_name})" if org_name else org
    lines = [f"Enabling would create in {where}:"]
    for key in OBJECTS:
        note = f" ({_NOTES[key]})" if key in _NOTES else ""
        lines.append(f"  {LABELS[key]}: {names[key]}{note}")
    return [*lines, "The AVA and its own line are not changed.", RECORDED]
