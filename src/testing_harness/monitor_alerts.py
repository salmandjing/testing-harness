"""Alerts, judged at every snapshot. Pure: each rule (monitor_rules) is judged over the kept calls
of its window ending at the snapshot's time, by the one KPI function (monitor_analytics.kpis) and
the Response reading's own functions (monitor_timing), never a second way to count. A percent rule
waits for its minimum calls; a rule that fired waits out its cooldown, though it stays firing
while it holds; the status getting worse is an alert of its own, built in. Advisory: an alert
never changes a reading or the status word. A firing holds the rule's name, numbers and times,
never a caller's words."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta

from testing_harness.monitor_analytics import kpis
from testing_harness.monitor_lane import aware
from testing_harness.monitor_rules import (
    METRIC_WORDS,
    PERCENT,
    SECONDS,
    WINDOWS,
    condition,
    window_words,
)
from testing_harness.monitor_status import ACT, HEALTHY, WATCH, percent, share
from testing_harness.monitor_timing import (
    P90,
    WHERE,
    duration,
    response,
    source_stats,
    timed_turns,
)

FIRING, OK, TOO_FEW, NOT_READ = "firing", "ok", "too few calls", "not read"
FIRED_KEPT = 50  # the latest firings a snapshot carries, newest first
STATUS_RULE = "status"  # the built-in alert's id: the status getting worse
STATUS_CONDITION = "the status got worse (Healthy to Watch, or anything to Act)"
# what a percent rule says when its window had calls but nothing it counts
NOTHING = {
    "calls": "no call's ending was read",
    "tool calls": "no tool was called",
    "turns": "no turn was timed",
}
# a KPI's key in monitor_analytics.kpis, for the metrics that are one of its shares
KPI_KEYS = {
    "contained": "contained",
    "finished": "finished",
    "transferred": "transferred",
    "abandoned": "hungUpBefore",
}
FIRING_KEYS = (
    "at",
    "rule",
    "name",
    "severity",
    "metric",
    "said",
    "number",
    "op",
    "threshold",
    "window",
    "condition",
    "windowWords",
    "calls",
    "lane",
    "org",
)
HOLDS = {
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
}


def judge(
    snap: Mapping,
    previous: Mapping | None,
    rules: Sequence[Mapping],
    conversations: Sequence[Mapping],
    history: Sequence[Mapping],
) -> dict:
    """The snapshot's alerts: each rule with its state and what it reads now; the firings of this
    snapshot (`new`: the status getting worse first, then each rule that holds and is past its
    cooldown); and the latest FIRED_KEPT firings, newest first, these included. A snapshot no
    later than the one before fires nothing."""
    taken = aware(snap["takenAt"])
    if taken is None:
        raise ValueError(f"takenAt {snap['takenAt']!r} is not a time")
    read = [reading(rule, conversations, taken) for rule in rules]
    moved = _moved_on(taken, previous)
    new = [
        firing(rule, snap)
        for rule in read
        if moved and rule["state"] == FIRING and not _cooling(rule, history, taken)
    ]
    worse = status_alert(snap, previous) if moved else None
    if worse is not None:
        new = [worse, *new]
    return {"rules": read, "fired": [*reversed([*history, *new])][:FIRED_KEPT], "new": new}


def reading(rule: Mapping, conversations: Sequence[Mapping], taken: datetime) -> dict:
    """One rule as it reads at `taken`: its state (firing, ok, too few calls, not read), what it
    read in the Monitor's words and as a number, and the calls of its window."""
    said = {**rule, "condition": condition(rule), "windowWords": window_words(rule["window"])}
    mine = in_window(conversations, taken, WINDOWS[rule["window"]])
    told = measured(rule["metric"], mine)
    return {**said, **_state(rule, told, len(mine)), "calls": len(mine)}


def in_window(conversations: Sequence[Mapping], taken: datetime, span: timedelta) -> list[Mapping]:
    """The calls that started from `taken - span` through `taken`, the edges as the analytics'
    windows count them (monitor_analytics.window); a call with no readable start is in none."""
    return [
        c for c in conversations if (when := aware(c.get("at"))) and taken - span <= when <= taken
    ]


def measured(metric: str, mine: Sequence[Mapping]) -> dict:
    """What a metric reads over a window's calls: `number` (None when nothing was read), the
    Monitor's words, and for a percent its count, its n (`of`) and what it counts (`noun`)."""
    told = kpis(mine)
    if metric in KPI_KEYS:
        return _percent(metric, told[KPI_KEYS[metric]], "calls")
    if metric == "tool-failures":
        tools = told["toolSuccess"]
        return _percent(metric, share(tools["of"] - tools["count"], tools["of"]), "tool calls")
    stats = source_stats(timed_turns(mine))
    if metric == "slow-turns":
        slow = share(stats[0]["slow"], stats[0]["turns"]) if stats else share(0, 0)
        return _percent(metric, slow, "turns")
    if metric in SECONDS:
        return _seconds(response(stats, ()))
    return _count(metric, told)


def _percent(metric: str, told: Mapping, noun: str) -> dict:
    """A share as a percent (monitor_status.percent: whole, rounded once half up), said as the
    share says it: a count under RATE_MIN_CALLS, a rate from it; of nothing, what was missing."""
    said = f"{METRIC_WORDS[metric]} {told['said']}" if told["of"] else NOTHING[noun]
    return {
        "number": percent(told["count"], told["of"]),
        "of": told["of"],
        "noun": noun,
        "said": said,
    }


def _seconds(told: Mapping) -> dict:
    """The Response reading's own number: the p90 from 20 turns, else the slowest, on the source
    its rule chooses, compared in seconds to the millisecond."""
    if told.get("valueMs") is None:
        return {"number": None, "said": "no turn was timed"}
    word = "p90" if told["basis"] == P90 else "slowest turn"
    where = WHERE.get(told["source"], "")
    return {
        "number": told["valueMs"] / 1000,
        "said": f"{word} {duration(told['valueMs'])} {where} (n {told['turns']})",
    }


def _count(metric: str, told: Mapping) -> dict:
    """A count: the calls, or those ended in error or with a fault. No call at all is a count of
    0; calls none of which had their ending (or metrics) read are not read."""
    if metric == "calls":
        n = told["calls"]
        return {"number": n, "said": f"{n} call" if n == 1 else f"{n} calls"}
    held = told["errors" if metric == "errors" else "faults"]
    if told["calls"] and not held["of"]:
        what = "ending" if metric == "errors" else "metrics"
        return {"number": None, "said": f"no call's {what} read ({told['calls']} calls)"}
    return {"number": held["count"], "said": f"{METRIC_WORDS[metric]} {held['said']}"}


def _state(rule: Mapping, told: Mapping, calls: int) -> dict:
    window = window_words(rule["window"])
    if told["number"] is None:
        said = f"no call in {window}" if not calls else told["said"]
        return {"state": NOT_READ, "said": said, "number": None}
    if rule["metric"] in PERCENT and told["of"] < rule["minCalls"]:
        said = f"too few {told['noun']} to judge ({told['of']} of {rule['minCalls']})"
        return {"state": TOO_FEW, "said": said, "number": told["number"]}
    holds = HOLDS[rule["op"]](told["number"], rule["value"])
    return {"state": FIRING if holds else OK, "said": told["said"], "number": told["number"]}


def _moved_on(taken: datetime, previous: Mapping | None) -> bool:
    was = aware(previous.get("takenAt")) if isinstance(previous, Mapping) else None
    return was is None or taken > was


def _cooling(rule: Mapping, history: Sequence[Mapping], taken: datetime) -> bool:
    """Whether the rule fired less than its cooldown before `taken` (a firing after `taken`, from
    a clock that went back, counts as recent)."""
    times = [aware(f.get("at")) for f in history if f.get("rule") == rule["id"]]
    last = max((t for t in times if t is not None), default=None)
    return last is not None and taken - last < timedelta(minutes=rule["cooldown"])


def firing(rule: Mapping, snap: Mapping) -> dict:
    """One line of the history: when, the rule, what it read, its threshold and window, the calls
    judged, and the lane it was judged on."""
    return {
        "at": snap["takenAt"],
        "rule": rule["id"],
        "name": rule["name"],
        "severity": rule["severity"],
        "metric": rule["metric"],
        "said": rule["said"],
        "number": rule["number"],
        "op": rule["op"],
        "threshold": rule["value"],
        "window": rule["window"],
        "condition": rule["condition"],
        "windowWords": rule["windowWords"],
        "calls": rule["calls"],
        "lane": snap["lane"],
        "org": snap["org"],
    }


def status_alert(snap: Mapping, previous: Mapping | None) -> dict | None:
    """The built-in alert, always on: the status word worse than the snapshot before's (Healthy
    to Watch, or anything to Act), its words the status sentence. Compared only with a snapshot
    of the same lane, org and rules, as a reading's change is (monitor._with_changes)."""
    if not isinstance(previous, Mapping) or any(
        previous.get(key) != snap.get(key) for key in ("lane", "org", "rules")
    ):
        return None
    was = (previous.get("status") or {}).get("word")
    now = snap["status"]["word"]
    if not ((now == ACT and was in (HEALTHY, WATCH)) or (was == HEALTHY and now == WATCH)):
        return None
    return {
        **dict.fromkeys(FIRING_KEYS),
        "at": snap["takenAt"],
        "rule": STATUS_RULE,
        "name": f"Status went from {was} to {now}",
        "severity": "act" if now == ACT else "watch",
        "metric": STATUS_RULE,
        "said": snap["status"]["why"],
        "condition": STATUS_CONDITION,
        "calls": (snap.get("window") or {}).get("judgedCalls"),
        "lane": snap["lane"],
        "org": snap["org"],
    }
