"""The Monitor's commands: `monitor-target`, `monitor`, `alerts` and `facts`.

`monitor-target` names the AVA to monitor in an org and the bot flows that carry its calls.
`monitor` takes one snapshot: it reads the calls that are new since the last one, keeps them
(`.state/monitor-calls.jsonl`), writes `monitor.json` beside the project and refreshes the page;
with `--watch` it does so on a timer. `alerts` lists, adds and removes the alert rules a snapshot
judges. `facts` records the two cost figures the value estimate needs. None of them writes to an
org."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from testing_harness import (
    monitor,
    monitor_alerting,
    monitor_calls,
    monitor_counted,
    monitor_own,
    monitor_reads,
    monitor_target,
    monitor_watch,
    org_readiness,
)
from testing_harness.cli import EXIT_OK, Context, Refused, WrongOrgError, now
from testing_harness.harness.client import HarnessError
from testing_harness.monitor_links import aws_region
from testing_harness.monitor_live import NumberLane
from testing_harness.project import (
    COST_AMOUNT,
    COST_CURRENCY,
    COST_FACTS,
    CURRENCY,
    Project,
    key_of,
    load,
)

PERSON, AVA = COST_FACTS


def register(commands: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    target = commands.add_parser(
        "monitor-target",
        parents=[common],
        help="name the AVA to monitor in an org and the bot flows that carry its calls (reads "
        "the org; writes the project only)",
    )
    target.add_argument("--ava", required=True, help="a short key for the AVA in this project")
    target.add_argument("--agent-id", required=True, help="the AVA's id in the org (`avas`)")
    target.add_argument(
        "--flow",
        action="append",
        default=[],
        metavar="ID_OR_NAME",
        help="a bot flow that calls the AVA, by id or exact name; repeat for several. Without "
        "it, the org's bot flows are read over the last 7 days and those the AVA answered in "
        "are kept",
    )
    target.add_argument(
        "--since",
        metavar="YYYY-MM-DD",
        help="read calls from this day (00:00 UTC) on; default: from now. Genesys keeps 10 days",
    )

    watching = commands.add_parser(
        "monitor",
        parents=[common],
        help="take the Monitor's snapshot: the status, three readings and six lamps (reads the "
        "org; writes monitor.json and the page, and keeps the calls in .state/)",
    )
    watching.add_argument(
        "--milestone",
        default="on request",
        help="what took the snapshot, as the page says it (default: on request)",
    )
    watching.add_argument(
        "--watch",
        metavar="MINUTES",
        help="take a snapshot now and then every MINUTES (at least 1) until Ctrl-C: each new "
        "alert is printed and raised as a desktop notification on macOS (the terminal bell "
        "elsewhere); a round that fails says why, and two in a row raise a notification",
    )

    alerting = commands.add_parser(
        "alerts",
        help="the Monitor's alert rules: list them with what each read at the latest snapshot "
        "and the latest alerts, add one or remove one (monitor judges them)",
    )
    alerting.add_argument(
        "--add",
        metavar='"METRIC OP VALUE"',
        help='a rule, like "contained < 70": metrics contained, finished, transferred, '
        "abandoned, tool-failures, slow-turns (percents), response (seconds), errors, faults, "
        "calls (counts); ops <, <=, >, >=",
    )
    alerting.add_argument("--window", help="with --add: the calls it judges, 1h, 24h or 7d")
    alerting.add_argument("--severity", help="with --add: watch (default) or act")
    alerting.add_argument(
        "--min-calls",
        metavar="N",
        help="with --add, a percent rule: the calls it needs to judge (default: 20)",
    )
    alerting.add_argument(
        "--cooldown",
        metavar="MINUTES",
        help="with --add: how long a rule that fired waits before it fires again (default: 60)",
    )
    alerting.add_argument("--name", help="with --add: the rule's name (default: its condition)")
    alerting.add_argument("--remove", metavar="ID", help="remove the rule with this id (r1, ...)")

    facts = commands.add_parser(
        "facts",
        help="record what a call costs, for the Monitor's value estimate; with no option, show "
        "what is recorded",
    )
    facts.add_argument(
        "--cost-per-person-call", metavar="AMOUNT", help="what a call a person handles costs: 6.50"
    )
    facts.add_argument(
        "--cost-per-ava-call", metavar="AMOUNT", help="what a call the AVA handles costs: 0.40"
    )
    facts.add_argument("--currency", metavar="CODE", help="the currency of both, as a code: USD")


def _now() -> str:
    """The time of the command (its own name here, so a test sets the clock)."""
    return now()


# --- monitor-target ---------------------------------------------------------------------------


def _monitor_target(ctx: Context) -> int:
    project = ctx.held()
    ava = key_of(ctx.args.ava, "AVA key")
    session = ctx.session()
    at = _now()
    try:
        since = monitor_target.since_of(ctx.args.since, at)
        agent_id = ctx.args.agent_id.strip()
        name, version = monitor_target.read_ava(session.invoke, agent_id)
        flows = monitor_target.settle(session.invoke, agent_id, ctx.args.flow, at)
    except monitor_target.TargetRefused as exc:
        raise Refused(str(exc)) from None
    evidence = monitor_target.target_evidence(agent_id, name, version, flows, session.org_id, since)
    if ava not in project.avas:
        project = project.with_ava(ava, name)
    project, _ = project.append(
        ava=ava,
        org=session.org,
        stage=monitor_target.MONITOR_TARGET_STAGE,
        passed=True,
        evidence=evidence,
        at=at,
        actor=session.actor,
        tools=session.tools,
    )
    before = monitor_target.lane_of(ctx.held(), session.org)
    ctx.save(project)
    print("\n".join(monitor_target.recorded_lines(ava, session.org, evidence)))
    after = monitor_target.lane_of(project, session.org)
    if before and after and monitor_target.earlier(after.since, before.since):
        # the lane starts earlier now: read it from there, or the span between is never read
        with monitor_calls.one_snapshot(ctx.folder):
            if monitor_calls.forget_state(ctx.folder, after):
                print(
                    "the Monitor now starts earlier: the next snapshot reads these flows again "
                    "from then (Genesys keeps 10 days of calls)"
                )
    print(f"next: uv run th {project.id} monitor   (takes a snapshot)")
    return EXIT_OK


# --- monitor ----------------------------------------------------------------------------------


def _lane(project: Project, org: str) -> NumberLane:
    """The lane the Monitor reads in `org`, or a refusal that names `monitor-target`."""
    lane = monitor_target.lane_of(project, org)
    if lane is None:
        raise Refused(
            f"no Monitor target in org {org}: name the AVA to monitor with `uv run th {project.id} "
            "monitor-target --ava <key> --agent-id <id>` (`avas` lists the org's AVAs and their "
            "ids)"
        )
    if not lane.flows:
        raise Refused(
            f"the Monitor targets in org {org} name no bot flow: run `uv run th {project.id} "
            "monitor-target` again for the AVA, with --flow <id or name>"
        )
    return lane


def _monitor(ctx: Context) -> int:
    if ctx.args.watch is None:
        try:
            return _take(ctx)
        except ValueError as exc:  # a read that stopped, a kept file that is not one
            raise Refused(str(exc)) from None
    try:
        minutes = monitor_watch.minutes_of(ctx.args.watch)
    except ValueError as exc:
        raise Refused(str(exc)) from None
    _lane(ctx.held(), ctx.org_key())  # refused now, before the first round, when there is none
    return monitor_watch.watch(
        lambda: _take(_again(ctx)),  # each round reads the project again: it may have moved on
        ctx.folder,
        minutes,
        wall=lambda: datetime.fromisoformat(_now()),
        repage=lambda: _repage(ctx.folder),
    )


def _again(ctx: Context) -> Context:
    """A context of its own for one round of the watch: the project as its file holds it now,
    and a connection made anew."""
    return Context(path=ctx.path, args=ctx.args, project=load(ctx.path))


def _take(ctx: Context) -> int:
    """Take one snapshot: read the lane's new calls, keep them, write monitor.json whole beside
    the project, print the status and the three readings, and refresh the page. One snapshot of
    a project at a time (monitor_calls.one_snapshot): a second waits. Nothing is written when a
    read stops it (ValueError, saying why)."""
    project = ctx.held()
    lane = _lane(project, ctx.org_key())
    folder = ctx.folder
    with monitor_calls.one_snapshot(folder):
        snap = _lane_snapshot(ctx, project, lane)
        snap = monitor_alerting.alerted(folder, snap)
        # every snapshot is counted twice: advisory, before it is written
        snap = monitor_counted.counted(folder, snap, monitor_own.own_ids(project))
        monitor.write(folder, snap)
    print(monitor_alerting.line(snap))
    _repage(folder)
    return EXIT_OK


def _lane_snapshot(ctx: Context, project: Project, lane: NumberLane) -> dict:
    """The lane's snapshot: the calls since the lane's last read (its read state beside the kept
    calls), kept, then the snapshot from every kept call."""
    folder = ctx.folder
    previous = monitor.read(folder)
    state = monitor_calls.read_state(folder, lane)
    kept = monitor_calls.read(folder)
    taken = _now()
    kept, reads, window, state = _read_and_keep(ctx, project, lane, (state, kept), taken)
    return monitor.snapshot_live(
        project,
        lane,
        kept,
        taken_at=taken,
        reads=reads,
        window=window,
        state=state,
        previous=previous,
        milestone=ctx.args.milestone,
    )


def _read_and_keep(
    ctx: Context,
    project: Project,
    lane: NumberLane,
    held: tuple[dict, list[dict]],
    taken: str,
) -> tuple[list[dict], dict, dict, dict]:
    """A lane's read at `taken` from its read state and kept calls (`held`), and what it keeps:
    each flow read from its own point, the kept calls and the read state written. The kept calls,
    the reads, the window (with what the reads left out) and the lane's read state after them."""
    folder = ctx.folder
    state, kept = held
    at = datetime.fromisoformat(taken)
    redo = monitor_calls.redo_calls(kept, lane, at)
    window, windows = monitor_calls.windows(lane, state, at, redo=redo)
    reads = _read_lane(ctx, project, lane, window, windows)
    new = monitor_calls.call_lines(reads["raw"], reads["metrics"], lane=lane)
    kept, _ = monitor_calls.merged(kept, new, tried=reads["metricsWhy"] is None)
    kept = monitor_calls.settled(kept, at)  # a call no longer read again is marked as such
    # a read cut at the page limit is read again in shorter spans and the flow's point moves on
    # from the last span read whole: what the reads left out is named in the window, and the
    # status is never Healthy
    unread = monitor_reads.unread(reads["flows"])
    window = {
        **window,
        "cut": bool(unread),
        "unread": unread,
        # a call whose ids are no ids is not kept (monitor_calls.has_ids): counted in one note
        "refusedIds": monitor_calls.refused_ids(reads["raw"]),
        # a call another AVA answered on a shared flow is not this project's: counted in one note
        "otherAvas": monitor_calls.left_to_others(reads["raw"], lane),
    }
    monitor_calls.write(folder, kept)
    state = monitor_calls.after_read(state, windows, reads["flows"], ran=taken)
    monitor_calls.write_state(folder, lane, state)
    return kept, reads, window, state


def _read_lane(
    ctx: Context, project: Project, lane: NumberLane, window: dict, windows: dict
) -> dict:
    """Connect to the lane's org and read it (monitor_reads.read). A connection or a read that
    stops raises ValueError naming the read and the kind of failure in fixed words
    (org_readiness.failed: the read's own message goes to stderr alone, so it never reaches
    monitor.json, the watch's heartbeat or the page)."""
    try:
        session = ctx.session(lane.org)
    except WrongOrgError as exc:
        said = org_readiness.failed("whoami", exc)
        raise ValueError(f"the org could not be read: {said}") from None
    region = aws_region(project.orgs[lane.org].region)
    try:
        return monitor_reads.read(session.invoke, lane, window, region, windows)
    except HarnessError as exc:
        said = org_readiness.failed(getattr(exc, "tool", monitor_reads.CALLS_READ), exc)
        raise ValueError(f"the org could not be read: {said}") from None


def _repage(folder: Path) -> None:
    """The page written again after a snapshot (testing_harness.page.render), when the page is
    there to write it. A page that is not written says so on stderr and never fails the
    snapshot, which is written already."""
    try:
        from testing_harness import page
    except ImportError:
        return
    try:
        page.render(folder)
    except Exception as exc:  # whatever stops the page, the snapshot stands
        print(f"monitor: the page was not written ({exc})", file=sys.stderr)


# --- alerts -----------------------------------------------------------------------------------


def _alerts(ctx: Context) -> int:
    ctx.held()
    try:
        print("\n".join(monitor_alerting.command(ctx.path, ctx.args, _now())))
    except ValueError as exc:
        raise Refused(str(exc)) from None
    return EXIT_OK


# --- facts ------------------------------------------------------------------------------------


def _facts(ctx: Context) -> int:
    """Record the cost of a call a person handles, of a call the AVA handles, and their
    currency; with no option, print what is recorded. An empty value removes a fact."""
    project = ctx.held()
    args = ctx.args
    given = {
        PERSON: args.cost_per_person_call,
        AVA: args.cost_per_ava_call,
        COST_CURRENCY: args.currency,
    }
    given = {key: value.strip() for key, value in given.items() if value is not None}
    for key in COST_FACTS:
        if given.get(key) and not COST_AMOUNT.fullmatch(given[key]):
            raise Refused(
                f"{key} takes an amount like 6.50 (digits, at most 4 after the point, no "
                f"currency sign): got {given[key]!r}"
            )
    if given.get(COST_CURRENCY) and not CURRENCY.fullmatch(given[COST_CURRENCY]):
        raise Refused(
            f"--currency takes a three-letter code in capitals, like USD: got "
            f"{given[COST_CURRENCY]!r}"
        )
    if given:
        project = project.with_facts(given)
        ctx.save(project)
    held = project.facts
    currency = f" {held[COST_CURRENCY]}" if held.get(COST_CURRENCY) else ""
    for key, words in ((PERSON, "a call a person handles"), (AVA, "a call the AVA handles")):
        said = f"{held[key]}{currency}" if held.get(key) else "not recorded"
        print(f"{words}: {said}")
    if not (held.get(PERSON) and held.get(AVA)):
        print("The value estimate needs both: --cost-per-person-call and --cost-per-ava-call.")
    return EXIT_OK


COMMANDS = {
    "monitor-target": _monitor_target,
    "monitor": _monitor,
    "alerts": _alerts,
    "facts": _facts,
}
