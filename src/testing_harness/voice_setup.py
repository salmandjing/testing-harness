"""voice-enable: paid voice testing turned on for one AVA in one test org. The scan (voice_scan)
reads only and names, in one pass, everything that is missing with its fix; enabling then fills
the bundled CLI's workspace for a test line to the AVA you named (voice_only) and runs the bundled
dialin-setup: a dry run, then the apply, run again once for each of the two stops this tool works
around (voice_retry: a new trunk Genesys did not list yet; a call route the OAuth client may only
create in the flows' division, applied again only once the org lists it), then gc-check. Whatever
happens from the dry run on is recorded as a Voice setup record naming the org and each object by
id, and which of them this run created: a step the dry run planned to create whose id config.json
holds afterwards, however the run ended (an object the dry run found in the org never is). What
it found is marked for the bundled teardown to keep.

With `inbound_flow`, the test number is pointed at an inbound call flow that is already in the
org instead: config.json names that flow and its bot flow by id, so the same bundled dialin-setup
keeps both as they are and creates only the trunk, the number, the schema and the route (through
config.json alone: nothing else drives it). Its dry run must plan both flows as kept, by the ids
named, or nothing is applied; the record holds the `line` and never lists either flow as created.

Voice testing is per AVA and org: a second AVA of the project can be enabled in the same org, and
finds the shared trunk and schema there. This module also re-exports the scan (voice_scan.scan),
the removal entry points (voice_teardown.remaining, cleanup, DELETE_FLAGS) and the record queries
(voice_state.enabled, remains), so the command line imports them from one place."""

from __future__ import annotations

import shutil
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from testing_harness import (
    voice_config,
    voice_numbers,
    voice_only,
    voice_retry,
    voice_speech,
    voice_state,
)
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
    STEPS,
    TRUNK,
)
from testing_harness.voice_retry import NO_REASON, stopped
from testing_harness.voice_scan import scan
from testing_harness.voice_state import (
    VOICE_CLEANUP_STAGE,
    VOICE_SETUP_STAGE,
    enabled,
    refuse_production,
    remains,
)
from testing_harness.voice_stops import Stopped, stop_said, stopped_reason
from testing_harness.voice_teardown import DELETE_FLAGS, cleanup, remaining

__all__ = [
    "DELETE_FLAGS",
    "MAX_APPLIES",
    "VOICE_CLEANUP_STAGE",
    "VOICE_SETUP_STAGE",
    "cleanup",
    "enable",
    "enabled",
    "prepare",
    "refuse_elsewhere",
    "refusal",
    "refuse_production",
    "remaining",
    "remains",
    "scan",
]

MAX_APPLIES = 4  # dialin-setup --confirm-apply runs per enable, counting the runs again below
APPLY_TIMEOUT = 900  # seconds: dialin-setup waits up to 90 s for each new flow to be listed
MODEL = "gpt-live-1.1"
# dialin-setup's step for each flow of a line through flows already in the org
_FLOW_STEPS = {"bot_flow": BOT_FLOW, "inbound_flow": INBOUND_FLOW}
_YOURS = "your existing flow, used as it is: voice-cleanup never deletes it"


@dataclass(frozen=True)
class _Outcome:
    reason: str | None  # None: it passed
    created: frozenset[str]  # OBJECTS keys this run created in the org
    # what stopped the apply or its check (an interrupt, a terminate or a hang-up, a fault): it is
    # recorded with what was created, then raised as Stopped
    stopped: BaseException | None = None
    # the call route a create of this run made: {"id": the id it answered or None, "name"}
    route: dict | None = None


@dataclass
class _Applied:
    """What the apply has done so far, kept as it goes, so a stop keeps it too."""

    answers: list[dict] = field(default_factory=list)
    route: dict | None = None  # the call route this tool's own create made (voice_retry)


def enable(
    project: Project,
    ava: str,
    session: Session,
    cli: VoiceRunner,
    *,
    root: Path,
    workspace: Path,
    site: str | None,
    at: str,
    sleep: Callable[[float], object] = time.sleep,
    inbound_flow: str | None = None,
    bot_flow: str | None = None,
    inputs: Mapping[str, str] | None = None,
    speech: Mapping[str, str] | None = None,
) -> tuple[Project, list[str]]:
    """Turn voice testing on for `ava` in the session's org and record it: on a template test
    line (passing the AVA the start values `inputs`, voice_inputs, and speaking as `speech` says,
    voice_speech), or with `inbound_flow`
    through that inbound call flow of the org (and `bot_flow`, the bot flow that carries the
    AVA's turns), both used as they are. A refusal before the dry run writes nothing to the org
    or the project file."""
    org = session.org
    refuse_production(project, org)
    voice_only.refuse_switch(project, ava, org, existing=inbound_flow is not None)
    if enabled(project, ava, org) is not None:
        raise VoiceRefused(
            f"voice testing is already on for AVA {ava} in {org}: voice-cleanup --org {org} "
            f"--ava {ava} turns it off (--line-only removes just the test line, to set up "
            "another)"
        )
    refuse_elsewhere(project, ava, org)
    ready, lines, facts = scan(
        project, ava, session, cli, root=root, site=site, inbound_flow=inbound_flow,
        bot_flow=bot_flow, inputs=inputs, speech=speech,
    )  # fmt: skip
    if not ready:
        missing = "\n".join(line for line in lines if line.startswith("missing:"))
        raise VoiceRefused(f"voice-enable needs these first:\n{missing}")
    folder = voice_state.suite_dir(workspace, ava)
    division = prepare(ava, session, cli, folder, facts)
    outcome = _provision(
        cli, ava, folder, division["id"] or "", sleep, facts.get("line"), facts.get("inputs")
    )
    after, lines = _record(project, ava, session, at, folder, facts, outcome)
    if outcome.stopped is not None:  # recorded with what it created: the command writes it
        then = f"voice-cleanup --org {org} --ava {ava} lists what it created"
        raise Stopped(stop_said("voice setup", outcome.stopped, then), after, lines) from (
            outcome.stopped
        )
    return after, lines


def refuse_elsewhere(project: Project, ava: str, org: str) -> None:
    """One workspace per AVA in a project, so one org at a time: another org's objects would lose
    the ids their cleanup reads."""
    for other in project.orgs:
        if other != org and ava in voice_state.set_up(project, other):
            raise VoiceRefused(
                f"AVA {ava}'s voice workspace is set up in {other}: voice-cleanup --org {other} "
                f"--ava {ava} first, then enable voice testing in {org}"
            )


def prepare(ava: str, session, cli, folder: Path, facts: dict) -> dict:
    """The workspace ready for dialin-setup: init once, then config.json filled for a test line
    to the AVA you named, made from the bundled template (dialin-setup renders its bot flow), or
    for a line through the flows of the org the scan found (`facts["line"]`). Nothing is written
    to the org. Returns the division the flows go in."""
    aimed = facts["target"]
    if not (folder / "config.json").exists():
        made = cli.run(
            MAIN, "init", "--slug", ava, "--ava-name", aimed["agentName"], "--vendor", "openai",
            "--model", MODEL,
        )  # fmt: skip
        if not made.get("ok") or not (folder / "config.json").is_file():
            raise VoiceRefused(f"the bundled init made no voice workspace for {ava}: {said(made)}")
    config = voice_state.read_config(folder)
    fill = voice_only.existing_config if facts.get("line") else voice_only.config
    voice_state.write_config(folder, fill(config, facts, session))
    return voice_only.division()


def _export(cli: VoiceRunner, folder: Path, flow_id, kind: str) -> tuple[str, dict | None]:
    out = folder / f"{kind}.yaml"
    answer = cli.run("gc-architect", "flow-export", "--flow-id", str(flow_id), "--out", str(out))
    if not answer.get("ok") or not out.is_file():
        raise VoiceRefused(f"the {kind} flow {flow_id} could not be exported: {said(answer)}")
    flow = answer.get("flow") if isinstance(answer.get("flow"), dict) else {}
    division = {"id": flow.get("division.id"), "name": flow.get("division.name")}
    return out.read_text(encoding="utf-8"), division if division["id"] else None


def _provision(
    cli,
    slug: str,
    folder: Path,
    division_id: str,
    sleep,
    line: dict | None = None,
    inputs: Mapping | None = None,
) -> _Outcome:
    """dialin-setup's dry run, then the apply and gc-check. A refusal of the dry run (a blocked
    step, a failed check, or for a `line` through flows of the org a plan that would not keep
    both as they are) writes nothing to the org and is a fail. What this run created comes
    from the dry run's plan and config.json read again after the apply, however it ended: a crash
    after the bundled code saved an id still counts that object, and so does an interrupt (a
    terminate and a hang-up are interrupts too) or a fault that stops the apply or its check,
    which is kept as the outcome's `stopped` (no org is read after it)."""
    planned = cli.run(MAIN, "dialin-setup", "--slug", slug)
    refused = refusal(planned, line, inputs)
    if refused is not None:
        return _Outcome(refused, frozenset())
    actions = _actions(planned)
    before = _ids_now(folder)
    done, stop = _Applied(), None
    try:
        reason = _apply(cli, slug, folder, division_id, sleep, done)
        if reason is None:
            reason = _checked(cli, slug)
    except BaseException as exc:  # an interrupt, a terminate or a hang-up, a fault
        stop, reason = exc, stopped_reason(exc, "during the apply or its check")
    after = _ids_now(folder)
    # A step the dry run planned to create whose new id config.json now holds (not a stale one).
    saved = {k for k, action in actions.items() if action == "create" and after[k] != before[k]}
    saved = {key for key in saved if after[key]}
    existed = {key for key, action in actions.items() if action != "create"}
    created = (saved | _created(done.answers, done.route is not None)) - existed
    return _Outcome(reason, frozenset(created), stop, done.route or _bundled_route(done.answers))


def refusal(planned: dict, line: dict | None, inputs: Mapping | None) -> str | None:
    """Why voice-enable would not apply dialin-setup's dry run (None: it applies it): a blocked
    step or a failed check, a line through flows of the org whose plan would not keep both as
    they are, or start values the plan's bot flow would not pass. voice-reuse asks the same."""
    return (
        _plan_refused(planned)
        or _flows_not_kept(planned, line)
        or _start_values_not_passed(planned, inputs)
    )


def _actions(planned: dict) -> dict[str, str]:
    """What the dry run planned for each object, by OBJECTS key: create, reuse, ok or update."""
    return {
        STEPS[step["step"]]: str(step.get("action"))
        for step in planned.get("steps") or []
        if isinstance(step, dict) and step.get("step") in STEPS
    }


def _ids_now(folder: Path) -> dict[str, str | None]:
    """The objects' ids config.json holds now; none when it cannot be read (an apply that
    crashed may have left it so)."""
    return voice_config.object_ids(_config_now(folder))


def _config_now(folder: Path) -> dict:
    try:
        return voice_state.read_config(folder)
    except (OSError, ValueError):
        return {}


def _plan_refused(planned: dict) -> str | None:
    steps = [step for step in planned.get("steps") or [] if isinstance(step, dict)]
    blocked = next((step for step in steps if step.get("action") == "blocked"), None)
    if blocked is not None:
        detail = str(blocked.get("detail") or f"{blocked.get('label')} is blocked")
        number = "did_pool" in (blocked.get("step"), blocked.get("key"))
        return voice_numbers.blocked_reason(detail) if number else detail
    if planned.get("ok"):
        return None
    failed = [
        f"{step.get('label')}: {check.get('check')} refused: {check.get('reason')}"
        for step in steps
        for check in step.get("validation") or []
        if isinstance(check, dict) and check.get("ok") is False
    ]
    return "; ".join(failed) or f"dialin-setup's dry run refused: {said(planned)}"


def _flows_not_kept(planned: dict, line: dict | None) -> str | None:
    """For a line through flows already in the org: why the dry run's plan may not be applied
    (None: it keeps both flows as they are, by the ids named). dialin-setup plans a flow it
    cannot read by its id as a create (dialin-setup.js planFlow), which would import the bundled
    template under your flow's name: that plan is never applied."""
    flows = voice_state.flows_of(line)
    steps = {s.get("step"): s for s in planned.get("steps") or [] if isinstance(s, dict)}
    for step_key, key in _FLOW_STEPS.items() if flows else ():
        step = steps.get(step_key) or {}
        if step.get("action") == "ok" and step.get("id") == flows[key]:
            continue
        planned_as = f"{step.get('action') or 'plan nothing for'} {step.get('id') or 'a new one'}"
        return (
            f"dialin-setup's dry run would {planned_as} as the {LABELS[key]} instead of keeping "
            f"your flow {flows[key]} as it is, so nothing was applied: check that the flow is "
            "still in the org and published, then run voice-enable again"
        )
    return None


def _start_values_not_passed(planned: dict, inputs: Mapping | None) -> str | None:
    """With start values to pass: why the dry run's plan may not be applied (None: it makes the
    bot flow, so the bundled template renders them into it). dialin-setup keeps a bot flow it
    finds under the template's name as it is (dialin-setup.js planFlow), and that one was made
    without these values."""
    if not inputs:
        return None
    steps = {s.get("step"): s for s in planned.get("steps") or [] if isinstance(s, dict)}
    step = steps.get("bot_flow") or {}
    if step.get("action") == "create":
        return None
    named = f" {step.get('name')}" if step.get("name") else ""
    return (
        f"the test line's bot flow{named} is already in the org and would be kept as it is, "
        "so it would not pass the AVA the --input start values: nothing was applied. "
        "voice-cleanup --line-only --confirm-delete removes the line and keeps the trunk, the "
        "number and the schema; then run voice-enable again with --input"
    )


def _apply(cli, slug: str, folder: Path, division_id: str, sleep, done: _Applied) -> str | None:
    """dialin-setup --confirm-apply until it stops for good: why it stopped, or None once applied
    through; `done` keeps its answers and whether this run sent its own create of the call route
    as it goes. A stop voice_retry works around is worked around once, and the apply runs again
    only after it: for the route, once the dry run lists the route this tool made."""
    worked: set[str] = set()
    try:
        for _ in range(MAX_APPLIES):
            answer = cli.run(
                MAIN, "dialin-setup", "--slug", slug, "--confirm-apply", timeout=APPLY_TIMEOUT
            )
            done.answers.append(answer)
            stop = _stop(answer)
            if stop is None:
                return None
            kind = voice_retry.kind(stop)
            if kind is None:
                return stopped(stop)
            if kind in worked:
                return voice_retry.again(kind, stop)
            worked.add(kind)
            if kind == TRUNK:
                sleep(voice_retry.TRUNK_WAIT_SECONDS)
                continue
            inbound = _inbound(answer, folder)
            where = division_id or _flow_division(cli, inbound)
            made, why = voice_retry.create_route(
                cli, stop, answer, inbound, where, _planned_route(folder)
            )
            done.route = done.route or made
            why = why or voice_retry.wait_listed(cli, slug, sleep)
            if why is not None:
                return why
    except (VoiceCliError, VoiceRefused) as exc:
        return f"a bundled command stopped part way: {exc}"
    return f"dialin-setup did not finish in {MAX_APPLIES} runs"


def _flow_division(cli: VoiceRunner, flow_id: str | None) -> str:
    """The division a flow is in, by its id, read from its export; "" when it cannot be read.
    The test line (voice_only) knows its division by name only until its flows exist."""
    if not flow_id:
        return ""
    folder = Path(tempfile.mkdtemp(prefix="th-voice-flows-"))
    try:
        _, division = _export(cli, folder, flow_id, "inbound")
    except VoiceRefused:
        return ""
    finally:
        shutil.rmtree(folder)
    return str((division or {}).get("id") or "")


def _planned_route(folder: Path) -> str | None:
    """The call route's name as config.json plans it, None when it names none."""
    try:
        route = (voice_state.read_config(folder).get("genesys") or {}).get("call_route") or {}
    except (OSError, ValueError):
        return None
    name = route.get("name") if isinstance(route, dict) else None
    return name if isinstance(name, str) and name.strip() else None


def _inbound(answer: dict, folder: Path) -> str | None:
    """The inbound flow's id, as the apply answered it or config.json holds it."""
    steps = [step for step in answer.get("steps") or [] if isinstance(step, dict)]
    inbound = next((s.get("id") for s in steps if s.get("step") == "inbound_flow"), None)
    return inbound or _ids_now(folder)[INBOUND_FLOW]


def _stop(answer: dict) -> dict | None:
    """The step an apply stopped at; None only when it applied through and handed over to
    gc-check (an `ok: false` with no stop and no gc_check is a failure, never a success)."""
    if answer.get("ok"):
        return None
    steps = [step for step in answer.get("steps") or [] if isinstance(step, dict)]
    key = answer.get("stopped_at")
    if key:
        found = next((step for step in steps if step.get("step") == key), None)
        return found or {"step": key, "label": key, "reason": said(answer)}
    blocked = next((step for step in steps if step.get("action") == "blocked"), None)
    if blocked is not None:
        return blocked
    if isinstance(answer.get("gc_check"), dict) and not answer.get("dryRun"):
        return None  # every step applied; gc-check says what is not ready
    reason = said(answer) if answer.get("error") or answer.get("refused") else None
    return {"step": None, "label": "dialin-setup", "reason": reason or NO_REASON}


def _checked(cli, slug: str) -> str | None:
    try:
        answer = cli.run(MAIN, "gc-check", "--slug", slug)
    except (VoiceCliError, VoiceRefused) as exc:
        return f"gc-check did not answer: {exc}"
    if answer.get("ready") is True:
        return None
    failing = [
        f"{check.get('item')}: {check.get('detail')}"
        for check in answer.get("checks") or []
        if isinstance(check, dict) and check.get("severity") == "error"
    ]
    return "gc-check is not ready: " + ("; ".join(failing) or said(answer))


def _created(answers: list[dict], route_made: bool) -> set[str]:
    """What the apply answers report as made: a create step that applied (its id found or not
    yet), and the call route this run's own create made."""
    made = {CALL_ROUTE} if route_made else set()
    for answer in answers:
        for step in answer.get("steps") or []:
            if not isinstance(step, dict) or step.get("action") != "create":
                continue
            key = STEPS.get(step.get("step"))
            if key and _applied_create(step):
                made.add(key)
    return made


def _applied_create(step: dict) -> bool:
    """Whether a create step of an apply answer wrote to the org: made, or made and not listed
    yet."""
    result = step.get("result")
    unlisted = result == "failed" and str(step.get("reason") or "").startswith("applied")
    return result == "created" or unlisted


def _bundled_route(answers: list[dict]) -> dict | None:
    """The call route the bundled apply's own create made, as its step names it (with its id once
    the bundle found it), or None when no create of it applied."""
    steps = [step for answer in answers for step in answer.get("steps") or []]
    made = [
        step
        for step in steps
        if isinstance(step, dict) and step.get("step") == "call_route"
        if step.get("action") == "create" and _applied_create(step)
    ]
    if not made:
        return None
    return {"id": made[-1].get("id") or None, "name": made[-1].get("name")}


def _route_made(route_id: str, route_name: str | None, made: list[dict]) -> bool:
    """Whether the call route config.json names is one a create of this AVA's setups made: by the
    id that create answered, or, for one that answered none, by the name it was made under."""
    return any(
        route.get("id") == route_id if route.get("id") else route.get("name") == route_name
        for route in made
        if route.get("id") or route.get("name")
    )


def _routes_recorded(project: Project, ava: str, org: str) -> list[dict]:
    """The call routes the AVA's earlier setups since its last voice cleanup recorded a create of
    (`routeMade`): a record with none credits no route found later."""
    setups = voice_state.set_up(project, org).get(ava, [])
    return [dict(made) for s in setups if isinstance(made := s.evidence.get("routeMade"), dict)]


def _record(project, ava, session, at, folder: Path, facts: dict, outcome: _Outcome):
    """The Voice setup record, from config.json as the bundled setup left it, and the lines."""
    config = _config_now(folder)
    ids = voice_config.object_ids(config)
    line = facts.get("line")
    yours = voice_state.flows_of(line)  # the flows of the org this line runs through, never ours
    # What this run made, and what an earlier run made but could not find, found now by its id.
    earlier = {key for key in voice_state.unfound(project, ava, session.org) if ids[key]}
    mine = {key for key in outcome.created | earlier if ids[key] != yours.get(key, "")}
    # A flow config.json now names in place of yours is one the apply made (_strayed).
    mine |= {key for key, flow_id in yours.items() if ids[key] and ids[key] != flow_id}
    # The bundled setup takes any route into the same inbound flow for the number as its own
    # (dialin-setup.js planRoute): the route is this setup's only when a create of it made it.
    routes = [*_routes_recorded(project, ava, session.org), outcome.route]
    route_name = voice_config.object_names(config)[CALL_ROUTE]
    if ids[CALL_ROUTE] and not _route_made(ids[CALL_ROUTE], route_name, [r for r in routes if r]):
        mine -= {CALL_ROUTE}
    ours = voice_state.owned(project, session.org) | {ids[k] for k in mine if ids[k]}
    ours -= set(yours.values())
    reused = {key for key in OBJECTS if ids[key] and ids[key] not in ours}
    if config:
        voice_state.write_config(folder, voice_config.for_teardown(config, ours))
    number = voice_config.object_names(config)[DID_POOL] if ids[DID_POOL] else None
    names = {**voice_config.object_names(config), DID_POOL: number}
    site = facts["site"]["name"]
    reason = outcome.reason or _strayed(yours, ids)
    on = f"Voice testing on for {ava} in {session.org}"
    summary = reason or (
        f"{on} through the existing inbound flow {line['inboundFlowName']}: number {number}, "
        f"site {site}"
        if yours
        else f"{on}: 6 objects, number {number}, site {site}"
    )
    evidence = {
        "summary": summary,
        "orgId": session.org_id,
        "site": site,
        "number": number,
        "objects": ids,
        "names": names,
        "created": [key for key in OBJECTS if key in mine],
        **({"routeMade": dict(outcome.route)} if outcome.route else {}),
        **({"line": dict(line)} if yours else {}),
        **({"startValues": _start_values(facts)} if facts.get("inputs") else {}),
        **({"speech": dict(facts["speech"])} if facts.get("speech") else {}),
        **({"lineSpeech": dict(facts["lineSpeech"])} if facts.get("lineSpeech") else {}),
        **({"reason": reason} if reason else {}),
    }
    after, attempt = voice_state.append(
        project,
        ava,
        session,
        at=at,
        stage=VOICE_SETUP_STAGE,
        passed=reason is None,
        evidence=evidence,
    )
    return after, _lines(ava, session.org, attempt, evidence, reused, mine)


def _start_values(facts: dict) -> dict:
    """The start values the template bot flow passes the AVA, name to value."""
    return {name: held["value"] for name, held in facts["inputs"].items()}


def _strayed(yours: dict[str, str], ids: dict[str, str | None]) -> str | None:
    """Why a setup through flows of the org fails although the apply went through: config.json
    now names another flow than yours, so the bundled setup made or took one in its place (yours
    was gone when it applied). What it made is recorded as created, for voice-cleanup."""
    for key, flow_id in yours.items():
        if ids[key] and ids[key] != flow_id:
            return (
                f"dialin-setup did not keep your {LABELS[key]} {flow_id}: config.json now names "
                f"{ids[key]} in its place, so the test number does not run through your flow"
            )
    return None


def _lines(ava, org, attempt, evidence, reused, created) -> list[str]:
    passed = "reason" not in evidence
    ids, names = evidence["objects"], evidence["names"]
    yours = set(voice_state.flows_of(evidence.get("line")).values())
    head = f"Voice setup attempt {attempt} for {ava} in {org}: {'pass' if passed else 'fail'}"
    lines = [f"{head} (number {evidence['number']}, site {evidence['site']})" if passed else head]
    if evidence.get("startValues"):
        given = ", ".join(f"{n}={v}" for n, v in evidence["startValues"].items())
        lines.append(f"  start values the bot flow passes the AVA: {given}")
    speech = evidence.get("speech") or {}
    if speech.get("greeting"):
        lines.append(f'  played before the AVA: "{speech["greeting"]}"')
    if passed and evidence.get("lineSpeech"):  # what the line now on speaks with
        lines.append(f"  the line {voice_speech.said(evidence['lineSpeech'])}")
    if not passed:
        lines.append(f"  reason: {evidence['reason']}")
    for key in OBJECTS:
        name = names.get(key) or "(no name yet)"
        if ids[key]:
            note = "; already in the org: voice-cleanup leaves it" if key in reused else ""
            note = f"; {_YOURS}" if ids[key] in yours else note
            lines.append(f"  {LABELS[key]}: {name} ({ids[key]}{note})")
        elif key in created:
            lines.append(
                f"  {LABELS[key]}: {name} (made, but the org did not list it yet: run "
                "voice-enable again in a minute so its id is known)"
            )
    if passed:
        return [*lines, f"  voice testing is on for {ava} in {org}: it spends nothing by itself."]
    if any(ids[key] for key in OBJECTS if ids[key] not in yours) or created:
        same = " (with the same --inbound-flow)" if yours else ""
        return [
            *lines,
            f"  voice-cleanup --org {org} --ava {ava} lists what voice-enable created, and "
            "with --confirm-delete removes it; or fix the cause and run voice-enable again: it "
            f"resumes{same}",
        ]
    return [*lines, f"  nothing was created in {org}"]
