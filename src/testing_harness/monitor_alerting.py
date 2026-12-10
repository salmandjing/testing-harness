"""Where the alerts meet the files and the commands: `monitor` hands each snapshot here before
writing it, so the rules are judged (monitor_alerts) over the lane's kept calls, the new firings
appended to the history (monitor_alert_log) and the snapshot carries its alerts; and the `alerts`
command lists, adds and removes the rules (monitor_rules). Nothing here reads an org, and nothing
here changes a reading or the status word."""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from pathlib import Path

from testing_harness import (
    monitor,
    monitor_alert_log,
    monitor_alerts,
    monitor_calls,
    monitor_counted,
    monitor_rules,
)
from testing_harness.monitor_conversations import voice_conversations
from testing_harness.monitor_live import PRODUCTION, TEST_LINE

LISTED = 10  # the latest firings the `alerts` command prints
ADD_FLAGS = ("window", "severity", "min_calls", "cooldown", "name")


def alerted(folder: Path, snap: Mapping) -> dict:
    """The snapshot with its alerts, judged against the snapshot on disk (the one before) and the
    rules and history beside the kept calls; the new firings are appended to the history. A rules
    file that is not one is said in `error` and judges no rule: the snapshot goes on, the status
    getting worse is still judged."""
    previous = monitor.read(folder)
    try:
        rules, why = monitor_rules.read(folder)["rules"], None
    except ValueError as exc:
        rules, why = [], str(exc)
    history = monitor_alert_log.read(folder)
    told = monitor_alerts.judge(snap, previous, rules, lane_calls(folder, snap), history)
    monitor_alert_log.append(folder, told["new"])
    return {**snap, "alerts": {**told, "error": why} if why else told}


def lane_calls(folder: Path, snap: Mapping) -> list[dict]:
    """The kept calls of the snapshot's lane and org as the Monitor's conversations, as the
    snapshot itself reads them (monitor.snapshot_live). A line whose ids are no ids
    (monitor_calls.has_ids, a line edited by hand) is in neither, so no alert counts a call the
    snapshot left out."""
    if snap.get("lane") not in (TEST_LINE, PRODUCTION):
        return []
    kept = monitor_calls.read(folder)
    lane, org = snap["lane"], snap["org"]
    mine = [c for c in kept if c.get("lane") == lane and c.get("org") == org]
    return voice_conversations([c for c in mine if monitor_calls.has_ids(c)])


def alert_lines(snap: Mapping) -> list[str]:
    """Each new alert as `monitor` prints it: ALERT (severity): name: what it read."""
    alerts = snap.get("alerts") if isinstance(snap.get("alerts"), Mapping) else {}
    return [f"ALERT ({a['severity']}): {a['name']}: {a['said']}" for a in alerts.get("new") or []]


# A judged rule that neither fires nor holds, as judged_line names it, by its state.
_UNSETTLED = {
    monitor_alerts.TOO_FEW: "with too few calls to judge",
    monitor_alerts.NOT_READ: "not read",
}


def judged_line(snap: Mapping) -> str | None:
    """How many alert rules the snapshot judged and how many fire, naming those it could not
    settle (a rule that read too few calls is said here, not only by `alerts`); None when it
    judged none."""
    alerts = snap.get("alerts") if isinstance(snap.get("alerts"), Mapping) else {}
    states = [r.get("state") for r in alerts.get("rules") or [] if isinstance(r, Mapping)]
    if not states:
        return None
    firing = states.count(monitor_alerts.FIRING)
    rest = [f"{n} {words}" for state, words in _UNSETTLED.items() if (n := states.count(state))]
    said = f"  alert rules: {len(states)} judged, {firing or 'none'} firing"
    return said + (f" ({', '.join(rest)})" if rest else "") + "; `alerts` lists what each read"


def told(snap: Mapping) -> list[str]:
    """What `monitor` prints of a snapshot's alerts: the rules it judged, then each new
    alert."""
    judged = judged_line(snap)
    return [*([judged] if judged else []), *alert_lines(snap)]


def line(snap: Mapping) -> str:
    """What `monitor` prints: the snapshot's line (monitor.line), whether its numbers were
    counted twice and agree (monitor_counted.line), then the rules judged and each new alert
    (told), then why no rule was judged, when the rules file is not one."""
    why = (snap.get("alerts") or {}).get("error")
    more = [f"  alerts not judged: {why}"] if why else []
    twice = [said] if (said := monitor_counted.line(snap)) else []
    return "\n".join([monitor.line(snap), *twice, *told(snap), *more])


def command(path: Path, args: argparse.Namespace, now: str) -> list[str]:
    """The `alerts` command: list the rules (with what each read at the latest snapshot) and the
    latest alerts, or add one, or remove one; `now` is when a rule is added."""
    folder = path.parent
    if args.add is not None and args.remove is not None:
        raise ValueError("--add and --remove go one at a time")
    if args.add is None:
        for flag in ADD_FLAGS:
            if getattr(args, flag) is not None:
                raise ValueError(f"--{flag.replace('_', '-')} goes with --add")
    if args.add is not None:
        rule = monitor_rules.parse(args.add, **{flag: getattr(args, flag) for flag in ADD_FLAGS})
        held, new = monitor_rules.add(monitor_rules.read(folder), rule, now)
        monitor_rules.write(folder, held)
        said = f"added {new['id']}: {monitor_rules.described(new)} ({new['severity']})"
        return [f"{said}. The next monitor judges it."]
    if args.remove is not None:
        held, gone = monitor_rules.remove(monitor_rules.read(folder), args.remove)
        monitor_rules.write(folder, held)
        return [f"removed {gone['id']}: {monitor_rules.described(gone)}"]
    return listing(path)


def listing(path: Path) -> list[str]:
    """The rules, each with what it read at the latest snapshot (or that the next monitor judges
    it), the built-in alert, and the latest firings, newest first."""
    folder = path.parent
    rules = monitor_rules.read(folder)["rules"]
    snap = monitor.read(folder)
    alerts = (snap or {}).get("alerts")
    judged = {r.get("id"): r for r in (alerts or {}).get("rules") or [] if isinstance(r, Mapping)}
    if rules:
        when = f"the snapshot of {snap['takenAt']}" if snap else "no snapshot yet"
        lines = [f"Rules, as {when} read them:", *(_rule_line(r, judged) for r in rules)]
    else:
        add = f'uv run th {path.parent.name} alerts --add "contained < 70" --window 24h'
        lines = ["No rules yet. Add one:", f"  {add}"]
    lines.append(f"Built in: {monitor_alerts.STATUS_CONDITION} is an alert.")
    return [*lines, *_latest(monitor_alert_log.read(folder))]


def _rule_line(rule: Mapping, judged: Mapping) -> str:
    named = f' "{rule["name"]}"' if rule["name"] != monitor_rules.condition(rule) else ""
    floor = f", from {rule['minCalls']} calls" if rule.get("minCalls") else ""
    how = f"{rule['severity']}{floor}, cooldown {rule['cooldown']} min"
    seen = judged.get(rule["id"])
    return f"  {rule['id']}  {monitor_rules.described(rule)}{named} ({how}): {_judged_as(seen)}"


def _judged_as(seen: Mapping | None) -> str:
    """A rule's state, then what it read; a rule with too few calls only what it read, which
    says so ("too few calls to judge (1 of 20)")."""
    if not seen:
        return "not judged yet: the next monitor judges it"
    if seen["state"] == monitor_alerts.TOO_FEW:
        return seen["said"]
    return f"{seen['state']}, {seen['said']}"


def _latest(fired: Sequence[Mapping]) -> list[str]:
    if not fired:
        return ["No alert has fired yet."]
    newest = list(reversed(fired))[:LISTED]
    return [
        f"Latest alerts, newest first ({len(newest)} of {len(fired)}):",
        *(f"  {f['at']}  {f.get('severity')}  {f.get('name')}: {f.get('said')}" for f in newest),
    ]
