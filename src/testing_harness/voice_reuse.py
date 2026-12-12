"""voice-reuse: what voice-enable would reuse in the org and what it would make, object by object,
before anything is made. Voice testing needs six objects in a test org (a BYOC trunk, a number in
a DID pool, a conversation schema, a bot flow, an inbound flow and a call route). Three are not
tied to one line and are reused whenever the org already has them: the trunk and the schema (one
of each per org, found by name) and a fictional number in a DID pool no route uses yet. The other
three belong to the line: a bot flow that reaches the AVA straight away, with no menu or keypress
in front (an AVA takes no keypad input), the inbound flow that answers the number, and the route
between them. Through --inbound-flow your own two flows are used instead, so only the route is
made for the line.

The answer is voice-enable's own: its scan, then the bundled dialin-setup's dry run on config.json
filled exactly as voice-enable fills it, in a scratch copy of the AVA's workspace that is removed
after. So it reads the org and writes nothing, neither to the org nor to the project folder. Each
object found is said to be this project's (voice-cleanup removes it) or already in the org
(voice-cleanup leaves it)."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path

from testing_harness import voice_numbers, voice_setup, voice_state
from testing_harness.project import Project
from testing_harness.session import Session
from testing_harness.voice_cli import MAIN, VoiceRunner
from testing_harness.voice_config import (
    BOT_FLOW,
    CALL_ROUTE,
    DID_POOL,
    INBOUND_FLOW,
    LABELS,
    OBJECTS,
    SCHEMA,
    STEPS,
    TRUNK,
    TRUNK_NAME,
)
from testing_harness.voice_config import SCHEMA_NAME as SCHEMA_TITLE

_SCRATCH = "th-reuse-"  # not th-voice-: voice_cli sweeps those as left behind by a killed command
_COPIED = ("config.json", "suite.json")  # what dialin-setup reads of a workspace's suite
_REUSED = ("ok", "reuse")
# Why each object is made when the org has none to reuse.
MADE_WHY = {
    TRUNK: (
        f"the org has no BYOC trunk named {TRUNK_NAME}. Voice testing needs one that takes "
        "OpenAI's SIP calls (TLS, OpenAI's address ranges allowed); voice-enable never changes a "
        "trunk under another name"
    ),
    DID_POOL: (
        "no DID pool in the org holds a free fictional test number. Only a fictional number is "
        "used, so no outside caller can reach the test line"
    ),
    SCHEMA: (
        f"the org has no enabled conversation schema titled {SCHEMA_TITLE}, which each call's "
        "scores are saved under"
    ),
    BOT_FLOW: (
        "the line's own: it calls the AVA straight away, with no menu or keypress in front (an "
        "AVA takes no keypad input)"
    ),
    INBOUND_FLOW: "the line's own: it answers the test number and hands the call to the bot flow",
    CALL_ROUTE: "the line's own: it sends the test number to the inbound flow at any hour",
}
OURS = "made by this project for an earlier line: voice-cleanup removes it"
FOUND = "already in the org: voice-cleanup leaves it"
YOURS = "your flow, used as it is: never changed or deleted"
NOTHING_WRITTEN = (
    "Nothing was written to the org or the project: this is voice-enable's own dry run, on a "
    "scratch copy of the AVA's workspace."
)
LATER = (
    "Moving the AVA to another line later: voice-cleanup --line-only removes the line and keeps "
    "the trunk, the number and the schema for it."
)


def plan(
    project: Project,
    ava: str,
    session: Session,
    runner_at: Callable[[Path], VoiceRunner],
    *,
    root: Path,
    workspace: Path,
    site: str | None,
    inbound_flow: str | None = None,
    bot_flow: str | None = None,
    inputs: Mapping[str, str] | None = None,
    speech: Mapping[str, str] | None = None,
) -> tuple[bool, list[str]]:
    """(whether voice-enable --confirm-apply would go ahead, the lines). `runner_at` gives the
    bundled CLI for a workspace folder: here a scratch one, removed after."""
    voice_setup.refuse_elsewhere(project, ava, session.org)
    on = voice_setup.enabled(project, ava, session.org) is not None
    scratch = Path(tempfile.mkdtemp(prefix=_SCRATCH))
    try:
        cli = runner_at(scratch)
        ready, lines, facts = voice_setup.scan(
            project, ava, session, cli, root=root, site=site, inbound_flow=inbound_flow,
            bot_flow=bot_flow, inputs=inputs, speech=speech,
        )  # fmt: skip
        if not ready:
            missing = [line for line in lines if line.startswith("missing:")]
            return False, [
                *missing,
                "voice-reuse asks the org through voice-enable's own setup, so it needs these "
                "first (voice-enable without --confirm-apply lists the whole scan)",
            ]
        folder = voice_state.suite_dir(scratch, ava)
        _copy(voice_state.suite_dir(workspace, ava), folder)
        voice_setup.prepare(ava, session, cli, folder, facts)
        planned = cli.run(MAIN, "dialin-setup", "--slug", ava)
        owned = voice_state.owned(project, session.org)
        numbers = voice_numbers.said(session, owned, cli)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    refused = voice_setup.refusal(planned, facts.get("line"), facts.get("inputs"))
    yours = set(voice_state.flows_of(facts.get("line")).values())
    where = f"{session.org} ({facts['orgName']})" if facts.get("orgName") else session.org
    lines = [f"voice-enable --confirm-apply for {ava} in {where} would:"]
    lines += [_said(step, owned, yours) for step in _steps(planned)]
    lines.append(_tally(_steps(planned)))
    lines += numbers
    if on:
        lines[0] = f"Voice testing is already on for {ava} in {where}; it uses:"
        refused = (
            f"voice testing is already on for {ava}: voice-cleanup --ava {ava} --line-only "
            "removes the line, keeping the trunk, the number and the schema, to set up another"
        )
    if refused is not None:
        lines.append(f"voice-enable would stop before it applies anything: {refused}")
    return refused is None, [*lines, LATER, NOTHING_WRITTEN]


def _copy(held: Path, folder: Path) -> None:
    """The AVA's workspace files dialin-setup reads, so the dry run sees the ids a setup saved;
    nothing when there is no workspace yet (voice_setup.prepare runs the bundled init)."""
    if not (held / "config.json").is_file():
        return
    folder.mkdir(parents=True, exist_ok=True)
    for name in _COPIED:
        if (held / name).is_file():
            shutil.copy2(held / name, folder / name)


def _steps(planned: dict) -> list[dict]:
    """The dry run's step for each of the six objects, in their order (not the SIP address)."""
    by_key = {
        STEPS[step["step"]]: step
        for step in planned.get("steps") or []
        if isinstance(step, dict) and step.get("step") in STEPS
    }
    return [{**by_key[key], "key": key} for key in OBJECTS if key in by_key]


def _said(step: dict, owned: set[str], yours: set[str]) -> str:
    key, action = step["key"], str(step.get("action"))
    shown = f"{LABELS[key]} {step.get('name') or '(no name)'}"
    object_id = str(step.get("id") or "")
    if action in _REUSED:
        whose = YOURS if object_id in yours else OURS if object_id in owned else FOUND
        return f"  reuse: {shown} ({object_id}): {whose}"
    if action == "update":
        return f"  change: {shown} ({object_id}): {step.get('detail') or 'its settings'}"
    if action == "create":
        return f"  make: {shown}: {MADE_WHY[key]}"
    return f"  {action}: {shown}: {step.get('detail') or 'no reason given'}"


def _tally(steps: list[dict]) -> str:
    reused = sum(1 for step in steps if step.get("action") in _REUSED)
    made = sum(1 for step in steps if step.get("action") == "create")
    changed = sum(1 for step in steps if step.get("action") == "update")
    told = f"In all: {reused} reused, {made} made"
    return told + (f", {changed} changed" if changed else "") + "."
