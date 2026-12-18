"""voice-cleanup: what this project's voice-enable created in a test org, listed, then deleted,
for every AVA set up there or for one (--ava).

The project's records are the truth for what it created (voice_state.owned); the workspace's
config.json is the bundled CLI's working file and is never trusted for a delete. So before the
bundled teardown may delete anything (the call route, the inbound flow, the conversation schema):
each AVA's config.json is re-marked from the records, everything they do not show this cleanup
may delete marked for teardown to keep, and the trunk always (teardown can never delete a BYOC
Cloud trunk: its own instances count as references); then teardown's dry run is compared, id by
id, with what the records allow, and any other id refuses the whole cleanup before anything is
deleted. A config.json that is gone is rebuilt from the records for that one teardown and removed
after. Teardown runs again, after a wait, while it failed only because Genesys still lists a
consumer deleted a moment before. Then the bot flow, the DID pool and the trunk are deleted
here (voice_deletes), in that order. Each AVA cleaned gets a Voice cleanup record naming what is
gone by id (voice_cleaned, which also holds the plan read from the records).

A line through an inbound flow that is already in the org (voice-enable --inbound-flow) names
two flows that are yours. They are never deletable here, whatever a record or config.json says,
and the bundled teardown cannot reach them: while it runs, config.json does not hold their ids
(voice_config.hidden; it plans only what holds an id), and a config.json rebuilt from the records
leaves them out. Their ids are put back once teardown is done, however the cleanup ends.

With --line-only it removes the test line alone: the call route and the flows voice-enable made.
The trunk, the number and the conversation schema stay for the AVA's next line (voice_state
SHARED), so moving an AVA between a template line and a line through your own flow, or giving it
new start values, makes none of them again; a cleanup without --line-only removes them later.

A trunk or schema shared by two AVAs of the project stays while an AVA not being cleaned still
uses it. Known limit: when this project created the shared trunk and another project has reused
it since, this project's cleanup removes it; that project's next voice test is refused before
any call (its health check finds the trunk gone) until it runs voice-cleanup and voice-enable."""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from testing_harness import voice_cleaned, voice_config, voice_state
from testing_harness.project import Project
from testing_harness.session import Session
from testing_harness.voice_answers import rows, said
from testing_harness.voice_cleaned import NOT_OURS, Fate, Plan, kept_why
from testing_harness.voice_cli import MAIN, VoiceCliError, VoiceRefused, VoiceRunner
from testing_harness.voice_config import (
    BOT_FLOW,
    CALL_ROUTE,
    DID_POOL,
    INBOUND_FLOW,
    LABELS,
    SCHEMA,
    TRUNK,
)
from testing_harness.voice_deletes import DELETE_FLAGS, Own, delete_own

__all__ = ["DELETE_FLAGS", "NOT_OURS", "cleanup", "remaining"]

_TORN_DOWN = (SCHEMA, INBOUND_FLOW, CALL_ROUTE)  # what only the bundled teardown deletes
# gc-architect's refusal while Genesys still lists a consumer (gc-architect.js:1077): an
# inbound flow can be refused for its call route deleted a moment before, and go a minute
# later. Teardown --confirm-delete runs at most _RUNS times, _WAIT seconds apart.
_BUSY, _RUNS, _WAIT = "is used by", 3, 15
# gc-call-routing.js delete-route: refused while a number is still on the route
_UNROUTE = "still has inbound numbers"


def remaining(
    project: Project,
    session: Session,
    cli: VoiceRunner,
    *,
    workspace: Path,
    ava: str | None = None,
    line_only: bool = False,
) -> list[str]:
    """What cleanup would delete and keep, as lines. Deletes nothing, records nothing."""
    voice_state.refuse_production(project, session.org)
    plan = _plan(project, session, ava, line_only)
    nothing = not voice_state.remains(project, plan.org) if ava is None else not plan.lanes
    if nothing:
        return [
            f"nothing to remove in {plan.org}: no Voice setup is recorded there since its last "
            "voice cleanup"
        ]
    scope = f" --ava {ava}" if ava else ""
    scope += " --line-only" if line_only else ""
    lines = [f"voice-cleanup --org {plan.org}{scope} --confirm-delete would:"]
    for name in sorted(plan.lanes):
        for key, (object_id, label) in voice_state.recorded(plan.lanes[name]).items():
            why = kept_why(plan, object_id)
            shown = f"{LABELS[key]} {label} ({object_id})"
            lines.append(f"  delete: {shown}" if why is None else f"  keep: {shown}: {why}")
    lines += _config_lines(cli, workspace, plan, session.org_id)
    return [
        *lines,
        "Each object is read live first and deleted only by the id the records hold; nothing was "
        "deleted (--confirm-delete deletes).",
    ]


def cleanup(
    project: Project,
    session: Session,
    cli: VoiceRunner,
    *,
    workspace: Path,
    at: str,
    ava: str | None = None,
    sleep: Callable[[float], object] = time.sleep,
    line_only: bool = False,
) -> tuple[Project, list[str]]:
    """Delete what enabling created in the org (or for one AVA) and record it; with `line_only`
    the test line alone, the trunk, the number and the schema kept for the next line."""
    voice_state.refuse_production(project, session.org)
    plan = _plan(project, session, ava, line_only)
    if not plan.lanes:
        raise VoiceRefused(
            f"nothing was set up in {plan.org}{f' for AVA {ava}' if ava else ''}: no Voice setup "
            "is recorded there since its last voice cleanup"
        )
    ready = _Readied()
    try:
        _ready(workspace, plan, session.org_id, ready)
        slugs = ready.slugs
        note = _checked(cli, slugs, plan)
        sent = note is None and bool(slugs)  # teardown --confirm-delete is sent
        fate, torn = {}, []
        if sent:
            fate, torn, note = _tear_down(cli, slugs, plan, sleep)
        own = _own(plan, fate)
        fate = {**fate, **delete_own(cli, own)}
        if sent and _unrouted_late(fate, own):
            again, more, _ = _tear_down(cli, slugs, plan, sleep)
            fate, torn = {**fate, **again}, [*torn, *more]
        if sent:
            fate = _verified(cli, slugs, fate)
    finally:  # however it ends, part way through _ready included
        _drop(ready.rebuilt)
        _show(workspace, ready.marked, plan)
    gone = {object_id for object_id, why in fate.items() if why is None}
    for slug in ready.marked:
        folder = voice_state.suite_dir(workspace, slug)
        voice_state.write_config(
            folder, voice_config.forgotten(voice_state.read_config(folder), gone)
        )
    return voice_cleaned.record(project, session, at, plan, Fate(plan, fate, torn, note))


# --- what this cleanup may touch --------------------------------------------------------------


def _plan(project: Project, session: Session, ava: str | None, line_only: bool = False) -> Plan:
    """The plan from the records alone. Refused when the org key now points at another org than
    the one voice testing was set up in: nothing there may be read as gone or deleted. With
    `line_only`, what is shared with the next line (voice_state.SHARED) is kept, not deleted."""
    lanes = voice_state.set_up(project, session.org)
    scope = {key: setups for key, setups in lanes.items() if ava is None or key == ava}
    if line_only:  # an AVA whose line a --line-only cleanup removed has no line left to remove
        scope = {
            key: setups
            for key, setups in scope.items()
            if not all(voice_state.line_removed(setup) for setup in setups)
        }
        if not scope:
            raise VoiceRefused(
                f"no test line is set up in {session.org}{f' for AVA {ava}' if ava else ''}: "
                "only the trunk, the number and the schema a --line-only cleanup kept are "
                "there (voice-cleanup without --line-only removes them)"
            )
    for setups in scope.values():
        for record in setups:
            if record.evidence.get("orgId") != session.org_id:
                raise VoiceRefused(
                    f"the org key {session.org} now points at another org than the one voice "
                    f"testing was set up in ({record.evidence.get('orgId') or 'not recorded'}; it "
                    f"is now {session.org_id}): nothing was deleted"
                )
    owned = voice_state.owned(project, session.org)
    existing = voice_state.existing_flows(project, session.org)  # yours: never deletable
    users: dict[str, list[str]] = {}
    for other, setups in lanes.items():
        for object_id, _ in voice_state.recorded(setups).values() if other not in scope else ():
            users.setdefault(object_id, []).append(other)
    mine = {object_id for s in scope.values() for object_id, _ in voice_state.recorded(s).values()}
    deletable = (mine & owned) - set(users) - existing
    kept = set()
    if line_only:
        kept = {
            object_id
            for setups in scope.values()
            for key, (object_id, _) in voice_state.recorded(setups).items()
            if key in voice_state.SHARED
        } & deletable
        deletable -= kept
    shared = {object_id: tuple(avas) for object_id, avas in users.items()}
    earlier = frozenset(voice_state.deleted(project, session.org) - owned)
    return Plan(
        session.org, scope, frozenset(owned), frozenset(deletable), shared, frozenset(existing),
        frozenset(kept), line_only, earlier,
    )  # fmt: skip


def _own(plan: Plan, fate: dict) -> list[Own]:
    """What this cleanup deletes itself, in order: each AVA's bot flow (with the inbound flow
    its setup recorded, when `fate` shows this cleanup deleted that flow or found it gone) and DID
    pool, then the trunk last, once however many AVAs share it."""
    out, trunks = [], {}
    for ava in sorted(plan.lanes):
        found = voice_state.recorded(plan.lanes[ava])
        inbound = found[INBOUND_FLOW][0] if INBOUND_FLOW in found else None
        removed = inbound if inbound and fate.get(inbound, "unread") is None else None
        for key in (BOT_FLOW, DID_POOL, TRUNK):
            if key not in found or found[key][0] not in plan.deletable:
                continue
            if key == TRUNK:
                trunks.setdefault(found[key][0], Own(key, *found[key]))
            else:
                out.append(Own(key, *found[key], removed if key == BOT_FLOW else None))
    return out + list(trunks.values())


# --- the workspace, rechecked against the records ---------------------------------------------


@dataclass
class _Readied:
    """What _ready has done so far, kept as it goes, so every way out of the cleanup undoes it (a
    stop part way through _ready included): the slugs teardown runs on, the config.json files it
    re-marked (_show puts their flow ids back), and those it rebuilt from the records (removed)."""

    slugs: list[str] = field(default_factory=list)
    marked: list[str] = field(default_factory=list)
    rebuilt: dict[str, Path] = field(default_factory=dict)


def _ready(workspace: Path, plan: Plan, org_id: str, ready: _Readied) -> None:
    """Each AVA's config.json re-marked from the records for teardown, or rebuilt from them when
    it is gone, each kept in `ready` as it goes. Refused first, with nothing written, when a
    config.json names another org. Either way the file holds no id of a flow of the org a line
    runs through (plan.existing), until _show."""
    configs = {}
    for ava in sorted(plan.lanes):
        folder = voice_state.suite_dir(workspace, ava)
        if (folder / "config.json").is_file():
            configs[ava] = voice_state.read_config(folder)
            named = voice_state.config_org(configs[ava])
            if named != org_id:
                raise VoiceRefused(
                    f"config.json for AVA {ava} names org {named}, not {org_id} where the "
                    "project's records set voice testing up: config.json disagrees with the "
                    "project's records, so nothing was deleted"
                )
    for ava in sorted(plan.lanes):
        folder = voice_state.suite_dir(workspace, ava)
        found = _made(plan, ava)
        if ava in configs:
            ready.marked.append(ava)  # before the write: _show only fills an id the file lacks
            marked = voice_config.for_cleanup(configs[ava], plan.deletable)
            voice_state.write_config(folder, voice_config.hidden(marked, plan.existing))
        elif any(key in found for key in _TORN_DOWN):
            ready.rebuilt[ava] = _rebuild(folder, org_id, ava, found, plan.deletable)
        else:
            continue  # nothing recorded that only teardown deletes
        ready.slugs.append(ava)


def _made(plan: Plan, ava: str) -> dict[str, tuple[str, str]]:
    """What an AVA's setups recorded, by OBJECTS key, less the flows of the org its line runs
    through: all that a config.json rebuilt from the records may name."""
    found = voice_state.recorded(plan.lanes[ava])
    return {key: held for key, held in found.items() if held[0] not in plan.existing}


def _rebuild(folder: Path, org_id: str, ava: str, found: dict, deletable: frozenset) -> Path:
    """A config.json from the records alone, for one teardown; the path to remove after: the
    highest folder this made, else the file."""
    chain = [folder.parents[2], folder.parents[1], folder.parents[0], folder]
    made = next((path for path in chain if not path.exists()), None)
    folder.mkdir(parents=True, exist_ok=True)
    voice_state.write_config(folder, voice_config.rebuilt(org_id, ava, found, deletable))
    return made or folder / "config.json"


def _show(workspace: Path, slugs: list[str], plan: Plan) -> None:
    """config.json with the ids _ready hid put back, for each AVA whose line runs through flows
    of the org: a cleanup that refused or failed leaves the file as a voice test reads it."""
    for slug in slugs:
        flows = voice_state.flows_of(voice_state.line_of(plan.lanes[slug]))
        folder = voice_state.suite_dir(workspace, slug)
        if not flows:
            continue
        try:
            config = voice_state.read_config(folder)
        except (OSError, ValueError):
            continue  # gone or unreadable since: nothing to put back
        voice_state.write_config(folder, voice_config.shown(config, flows))


def _drop(rebuilt: dict[str, Path]) -> None:
    for path in rebuilt.values():
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)


def _config_lines(cli: VoiceRunner, workspace: Path, plan: Plan, org_id: str) -> list[str]:
    """For the listing: a config.json that is gone, and what teardown's dry run would delete as
    config.json stands that the records do not allow (voice-cleanup marks it kept or refuses)."""
    lines, slugs = [], []
    for ava in sorted(plan.lanes):
        folder = voice_state.suite_dir(workspace, ava)
        named = (
            voice_state.config_org(voice_state.read_config(folder))
            if (folder / "config.json").is_file()
            else None
        )
        if named is not None and named != org_id:
            lines.append(
                f"  config.json for AVA {ava} names org {named}, not {org_id}: "
                "voice-cleanup refuses until it agrees with the project's records"
            )
        elif (folder / "config.json").is_file():
            slugs.append(ava)
        elif any(key in _made(plan, ava) for key in _TORN_DOWN):
            lines.append(
                f"  config.json for AVA {ava} is gone: teardown runs on one rebuilt from "
                "the records"
            )
    if not slugs:
        return lines
    try:
        answer = cli.run(MAIN, "teardown", "--slug", ",".join(slugs))
    except VoiceCliError as exc:
        return [*lines, f"  teardown gave no plan ({exc})"]
    if answer.get("error"):
        return [*lines, f"  teardown gave no plan ({said(answer)})"]
    return lines + [
        f"  config.json disagrees with the records about {r.get('what')} {r.get('name')} "
        f"({r['id']}): voice-cleanup will not let teardown delete it"
        for r in rows(answer, "would_delete")
        if r["id"] not in plan.deletable and r["id"] not in plan.kept
    ]


def _checked(cli: VoiceRunner, slugs: list[str], plan: Plan) -> str | None:
    """teardown's dry run on the re-marked configs: None when every id it would delete is one
    the records allow; why it will not run when it refuses; VoiceRefused, before anything is
    deleted, when it would delete anything else."""
    if not slugs:
        return None
    answer = cli.run(MAIN, "teardown", "--slug", ",".join(slugs))
    if answer.get("error") or (not answer.get("ok") and not rows(answer, "would_delete")):
        return f"teardown refused: {said(answer)}"
    offenders = [row for row in rows(answer, "would_delete") if row["id"] not in plan.deletable]
    if offenders:
        named = "; ".join(f"{r.get('what')} {r.get('name')!r} ({r['id']})" for r in offenders)
        raise VoiceRefused(
            f"config.json disagrees with the project's records: the bundled teardown would "
            f"delete {named}, which the records do not show this project created in {plan.org}, "
            "so nothing was deleted. Fix or remove the AVA's config.json under "
            "voice/.ava-lifecycle/<ava>/voice-uat, then run voice-cleanup again"
        )
    return None


# --- deleting ---------------------------------------------------------------------------------


def _tear_down(
    cli: VoiceRunner, slugs: list[str], plan: Plan, sleep: Callable[[float], object]
) -> tuple[dict, list[dict], str | None]:
    """teardown --confirm-delete, run again after a wait (_RUNS runs at most) while it failed on
    an object this cleanup may delete only as still used (_BUSY): each object's fate by id across
    the runs (None: gone; else why it is still there), the rows it deleted or found gone, and why
    it did nothing (None: it ran). A later run plans only what teardown has not forgotten."""
    fate: dict[str, str | None] = {}
    torn: dict[str, dict] = {}
    for run in range(1, _RUNS + 1):
        answer, note = _confirmed(cli, slugs)
        if note is not None:  # a later run that did nothing leaves the earlier fates standing
            return (fate, list(torn.values()), None) if run > 1 else ({}, [], note)
        fate = {**fate, **_fates(answer)}
        torn |= {row["id"]: row for row in rows(answer, "deleted") + rows(answer, "already_gone")}
        if run == _RUNS or not _busy(answer, plan):
            break
        sleep(_WAIT)
    return fate, list(torn.values()), None


def _unrouted_late(fate: dict, own: list[Own]) -> bool:
    """Whether teardown refused a call route only for the number still on it, and this cleanup
    has since deleted that number's DID pool: on a line through an existing flow the number is
    tied to the route as its owner, which teardown does not unroute, so it runs again once."""
    pools = {item.object_id for item in own if item.key == DID_POOL}
    refused = any(_UNROUTE in str(why or "") for why in fate.values())
    return refused and any(fate.get(pool, "unread") is None for pool in pools)


def _confirmed(cli: VoiceRunner, slugs: list[str]) -> tuple[dict, str | None]:
    """One teardown --confirm-delete: its answer, and why it did nothing (None: it ran)."""
    try:
        answer = cli.run(MAIN, "teardown", "--slug", ",".join(slugs), "--confirm-delete")
    except VoiceCliError as exc:
        return {}, f"teardown stopped part way: {exc}"
    if not answer.get("ok") and not _fates(answer):
        return answer, f"teardown refused: {said(answer)}"
    return answer, None


def _busy(answer: dict, plan: Plan) -> bool:
    """Whether teardown failed on an object this cleanup may delete as still used (_BUSY)."""
    return any(
        row["id"] in plan.deletable and _BUSY in str(row.get("reason") or "")
        for row in rows(answer, "failed")
    )


def _fates(answer: dict) -> dict[str, str | None]:
    """One teardown answer's fates by id: None when deleted or gone, else why it is still there."""
    fate: dict[str, str | None] = {
        row["id"]: None for row in rows(answer, "deleted") + rows(answer, "already_gone")
    }
    fate |= {row["id"]: f"teardown kept it: {row.get('reason')}" for row in rows(answer, "kept")}
    return fate | {
        row["id"]: f"teardown could not delete it: {row.get('reason') or row.get('code')}"
        for row in rows(answer, "failed")
    }


def _verified(cli: VoiceRunner, slugs: list[str], fate: dict) -> dict:
    """The fates once teardown --verify read back what it deleted: one still there is left."""
    try:
        answer = cli.run(MAIN, "teardown", "--slug", ",".join(slugs), "--verify")
    except (VoiceCliError, VoiceRefused):
        return fate  # unverified: what teardown said stands
    still = {row["id"] for row in rows(answer, "still_present")}
    left = "still in the org after teardown deleted it (teardown --verify)"
    return {object_id: (left if object_id in still else why) for object_id, why in fate.items()}
