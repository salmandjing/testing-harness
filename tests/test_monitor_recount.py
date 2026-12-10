"""Every snapshot counted twice: monitor_recount is a second count of the Monitor's numbers,
written from the Monitor's rules in words and sharing no code with the first count, run on the
snapshot as written and the lane's kept calls. These tests hold the two counts to agreement on
real and made calls, show that one number changed in the snapshot is caught and named, and that
odd input never raises."""

import ast
import copy
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from test_monitor_live import _project
from test_monitor_voice import LANE, READS
from testing_harness import (
    monitor,
    monitor_alerting,
    monitor_alerts,
    monitor_calls,
    monitor_recount,
    monitor_recount_rows,
    monitor_rules,
)
from testing_harness.monitor_conversations import voice_conversations

REAL = Path(__file__).parent / "fixtures" / "monitor" / "test-line-calls-23.json"
MODULE = Path(monitor_recount.__file__)
ROWS = Path(monitor_recount_rows.__file__)
COSTS = {"costPerPersonCall": "6.50", "costPerAvaCall": "0.40", "costCurrency": "EUR"}


def _real(kind="test-line"):
    """23 real calls of a test lane (a capture, anonymized) as the Monitor keeps them, their
    lane and the read's end (the snapshot's time)."""
    data = json.loads(REAL.read_text())
    (agent,) = {t["agentId"] for c in data["calls"]["calls"] for t in c["turns"]}
    lane = replace(LANE, kind=kind, flows=(data["calls"]["botFlowId"],), agents={agent: "orders"})
    kept = monitor_calls.call_lines(data["calls"], data["metrics"], lane=lane)
    return lane, kept, data["window"]["until"]


def _tripled(kept):
    """The calls three times over, each copy with ids of its own: over 20 timed turns."""
    return [
        {**c, "sessionId": f"{c['sessionId']}-{n}", "conversationId": f"{c['conversationId']}-{n}"}
        for n in range(3)
        for c in kept
    ]


def _snap(lane, kept, taken, *, project=None, rules=()):
    """A lane's snapshot as the command builds it: the snapshot, then its alerts judged over the
    lane's kept calls."""
    snap = monitor.snapshot_live(
        project or _project(),
        lane,
        kept,
        taken_at=taken,
        reads=READS,
        window={"from": lane.since, "to": taken, "gap": None},
    )
    if not rules:
        return snap
    mine = [c for c in kept if c.get("lane") == lane.kind and c.get("org") == lane.org]
    return {
        **snap,
        "alerts": monitor_alerts.judge(snap, None, rules, voice_conversations(mine), []),
    }


def _agrees(snap, kept):
    told = monitor_recount.recount(snap, kept)
    assert told["differs"] == [], told["differs"]
    assert told["agreed"] == told["checked"] > 0
    return told


def _unread_latency(differs):
    """Whether a difference is the first count's one known quirk (a strict xfail in
    test_monitor_recount_rows.py records it): a call's faults, the same but for each tool fault
    whose latency Genesys never gave, which the first count words "after 0 ms" and the second count
    "latency not known"."""
    page, mine = differs.get("page"), differs.get("recount")
    if not differs["where"].startswith("Faults, call") or not isinstance(page, list):
        return False
    said = [
        [*f[:2], f[2].replace(" after 0 ms", ", latency not known")]
        if isinstance(f, list) and len(f) == 3 and isinstance(f[2], str)
        else f
        for f in page
    ]
    return said != page and said == mine


def _agrees_but_for_unread_latencies(snap, kept):
    """_agrees, but a call's faults may differ in the words of a tool fault Genesys gave no
    latency for, as the first count's quirk makes them (_unread_latency); nothing else differs."""
    told = monitor_recount.recount(snap, kept)
    quirks = [d for d in told["differs"] if _unread_latency(d)]
    assert quirks == told["differs"], told["differs"]
    assert told["agreed"] == told["checked"] - len(quirks) > 0
    return told


def _rule(text, window="24h", rid="r1", **more):
    return {**monitor_rules.parse(text, window=window, **more), "id": rid}


def _costed():
    return _project().with_facts(COSTS)


@pytest.mark.parametrize("module", [MODULE, ROWS], ids=["monitor_recount", "monitor_recount_rows"])
def test_the_second_count_imports_nothing_but_the_standard_library_and_itself(module):
    """Each of its two modules imports the standard library, and the first its second, nothing of
    the first count: the count's worth is being separate code."""
    tree = ast.parse(module.read_text())
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "a relative import reaches into the repo"
            if node.module == "testing_harness.monitor_recount_rows" and module == MODULE:
                continue
            found.add((node.module or "").split(".")[0])
    assert found, "the module imports something"
    assert found <= set(sys.stdlib_module_names) | {"__future__"}, found


def test_the_second_count_was_written_for_the_first_counts_rules():
    assert monitor_recount.RULES == monitor.RULES


def test_the_two_counts_agree_on_the_23_real_calls_of_a_test_lane():
    lane, kept, taken = _real()
    told = _agrees(_snap(lane, kept, taken), kept)
    assert told["version"] == 1
    # the two lamps read from Genesys first, then the folded rows' details it does not count yet
    assert told["notCounted"][:2] == ["the org-limits lamp", "the Genesys status lamp"]


def test_the_two_counts_agree_on_a_production_lane_judging_the_last_24_hours():
    lane, kept, taken = _real("production")
    snap = _snap(lane, kept, taken)
    assert snap["readings"]["outcome"]["of"] < snap["window"]["calls"]
    _agrees(snap, kept)


def test_the_two_counts_agree_on_a_lane_with_a_chat_as_well_as_calls():
    lane, kept, taken = _real()
    mixed = [{**c, "channel": "Messaging"} if i % 4 == 0 else c for i, c in enumerate(kept)]
    snap = _snap(lane, mixed, taken)
    assert {"voice", "chat"} <= set(snap["sources"])
    _agrees(snap, mixed)


def test_the_two_counts_agree_on_a_call_read_in_part_and_a_call_with_no_start():
    lane, kept, taken = _real()
    hung = next(c for c in kept if c["botResultCategory"] == "UserDisconnect")
    part = {**hung, "turnsComplete": False, "turns": [t for t in hung["turns"] if not t["caller"]]}
    one, two, *rest = [c for c in kept if c is not hung]
    no_start = {**one, "started": None}
    late = {**two, "started": "2026-12-06T09:00:00.000Z", "ended": "2026-12-06T09:01:00.000Z"}
    held = [part, *rest, no_start, late]
    snap = _snap(lane, held, taken)
    assert snap["window"]["undated"] == 2 and snap["window"]["partial"] >= 1
    _agrees(snap, held)


def test_the_two_counts_agree_under_20_calls_and_over_20_timed_turns():
    lane, kept, taken = _real()
    few = kept[:5]
    _agrees(_snap(lane, few, taken), few)
    many = _tripled(kept)
    snap = _snap(lane, many, taken)
    assert (
        snap["readings"]["response"]["turns"] > 20
        and snap["readings"]["response"]["basis"] == "p90"
    )
    _agrees(snap, many)


def test_the_two_counts_agree_with_cost_figures_and_alert_rules():
    lane, kept, taken = _real()
    rules = [
        _rule("contained < 70", "7d"),
        _rule("calls > 3", "24h", rid="r2"),
        _rule("response > 2", "7d", rid="r3"),
        _rule("tool-failures > 1", "7d", rid="r4", min_calls=1),
        _rule("slow-turns > 5", "7d", rid="r5"),
        _rule("faults > 0", "1h", rid="r6"),
        _rule("abandoned >= 10", "7d", rid="r7"),
    ]
    snap = _snap(lane, kept, taken, project=_costed(), rules=rules)
    every = snap["analytics"]["windows"][2]["value"]
    assert every["saved"] and every["formula"]
    told = _agrees(snap, kept)
    assert told["checked"] > 150


def test_the_two_counts_agree_by_ava_when_two_avas_answered():
    lane, kept, taken = _real()
    two = [
        {**c, "ava": "billing", "turns": [{**t, "ava": "billing"} for t in c["turns"]]}
        if i % 3 == 0
        else c
        for i, c in enumerate(kept)
    ]
    both = replace(lane, agents={**lane.agents, "agent-billing": "billing"})
    snap = _snap(both, two, taken)
    assert len(snap["analytics"]["byAva"]) == 2
    _agrees(snap, two)


def _caller_turn(call, **changes):
    """The call with its first caller turn changed (as it is when the caller never spoke)."""
    first = next((i for i, t in enumerate(call["turns"]) if t["caller"]), None)
    turns = [{**t, **changes} if i == first else t for i, t in enumerate(call["turns"])]
    return {**call, "turns": turns}


ORDER_FAILED = {"name": "Order status", "type": "DataAction", "status": "Failure", "latencyMs": 900}
ORDER_LATE = {"name": "Order status", "type": "DataAction", "status": "Timeout", "latencyMs": 61000}
ORDER_AT_LIMIT = {
    "name": "Order status",
    "type": "DataAction",
    "status": "Success",
    "latencyMs": 60000,
}
KINDS = (
    lambda c: {**c, "metricsRead": False},
    lambda c: {**c, "exits": [{"type": "Exit", "reason": "Escalation", "count": 1}]},
    lambda c: {**c, "exits": [{"type": "Exit", "reason": "Error", "count": 1}] * 2},
    lambda c: {**c, "botResultCategory": "Error", "metricsRead": False},
    lambda c: {**c, "botResult": "DisconnectSessionExpired", "botResultCategory": "SessionExpired"},
    lambda c: _caller_turn(c, tools=[ORDER_FAILED], ms=6500),
    lambda c: _caller_turn(c, tools=[ORDER_LATE, ORDER_AT_LIMIT], ms=11000),
    lambda c: {**c, "guardrails": [{"category": "Custom", "count": 3}, {"category": "Jailbreak"}]},
    lambda c: {k: v for k, v in c.items() if k not in ("botResult", "channel")},  # kept before
    lambda c: {
        **c,
        "turns": [{**t, "ava": None, "version": None} for t in c["turns"]],
        "versions": ["1.0", "2.0"],
    },
    lambda c: {
        **c,
        "ava": None,
        "turns": [{**t, "navigator": True, "ava": None} for t in c["turns"]],
    },
    lambda c: _caller_turn(c, tools=[{"name": "Lookup", "status": "Unknown"}], ms=3001),
    lambda c: {
        **c,
        "channel": "Messaging",
        "botResultCategory": "UserDisconnect",
        "turnsComplete": False,
        "turns": [t for t in c["turns"] if not t["caller"]],
    },
    lambda c: _caller_turn(c, version="2.0"),
    lambda c: {**c, "ended": c["started"]},  # a call of no length
    lambda c: {**c, "ended": "2026-11-01T00:00:00.000Z"},  # one that ends before it starts
)


@pytest.mark.parametrize(
    "lane_of",
    [
        lambda lane: lane,
        lambda lane: replace(lane, since="2026-12-01T00:00:00+00:00"),
        lambda lane: replace(lane, kind="production"),
    ],
    ids=["a test lane", "a test lane that began after some calls", "Production"],
)
def test_the_two_counts_agree_on_every_kind_of_ending_fault_and_older_line(lane_of):
    real, kept, taken = _real()
    lane = lane_of(real)
    held = [{**KINDS[i % len(KINDS)](c), "lane": lane.kind} for i, c in enumerate(_tripled(kept))]
    snap = _snap(lane, held, taken)
    faults = snap["readings"]["faults"]
    assert faults["calls"] > 0 and faults["exitsUnread"] > 0
    _agrees_but_for_unread_latencies(snap, held)


def _set(snap, path, change):
    """A copy of the snapshot with the one value at `path` changed by `change`."""
    out = copy.deepcopy(snap)
    held = out
    for key in path[:-1]:
        held = held[key]
    held[path[-1]] = change(held[path[-1]])
    return out


def _lamp(snap, key):
    return next(i for i, lamp in enumerate(snap["lamps"]) if lamp["key"] == key)


def _plus(n):
    return n + 1


def _share_plus(share):
    return {**share, "count": share["count"] + 1}


@pytest.fixture(scope="module")
def full():
    lane, kept, taken = _real()
    many = _tripled(kept)
    rules = [_rule("contained < 70", "7d")]
    return _snap(lane, many, taken, project=_costed(), rules=rules), many


CHANGES = [
    (("readings", "outcome", "count"), _plus, "Contained"),
    (("readings", "outcome", "hungUp"), _plus, "Contained: hung up"),
    (("readings", "response", "medianMs"), _plus, "Response time: median"),
    (("readings", "response", "p90Ms"), _plus, "Response time: p90"),
    (("readings", "response", "turns"), _plus, "Response time: timed turns"),
    (("readings", "faults", "of"), _plus, "Calls with a fault: of"),
    (("readings", "faults", "calls"), _plus, "Calls with a fault"),
    (("lamps", "slow-turns", "value"), lambda v: "99 of 99", "Lamp slow turns"),
    (("lamps", "tool-failures", "value"), lambda v: "7", "Lamp tool failures"),
    (("analytics", "windows", 1, "kpis", "finished"), _share_plus, "7 days: finished with the AVA"),
    (("analytics", "windows", 0, "kpis", "calls"), _plus, "24 hours: calls"),
    (
        ("analytics", "windows", 2, "kpis", "handle", "medianMs"),
        _plus,
        "every kept call: handle time",
    ),
    (
        ("analytics", "windows", 2, "kpis", "turns", "median"),
        _plus,
        "every kept call: caller turns",
    ),
    (
        ("analytics", "windows", 2, "kpis", "toolSuccess"),
        _share_plus,
        "every kept call: tool success",
    ),
    (("analytics", "windows", 1, "previous", "kpis", "calls"), _plus, "the 7 days before: calls"),
    (("analytics", "byDay", 0, "calls"), _plus, "Over time, 2026-11-27: calls"),
    (("analytics", "byDay", 1, "contained"), _share_plus, "Over time, 2026-12-03: contained"),
    (("analytics", "whyNot", "read"), _plus, "Why the AVA did not finish"),
    (("analytics", "byVersion", 0, "kpis", "calls"), _plus, "By version, orders 1.0: calls"),
    (
        ("analytics", "byVersion", 0, "response", "medianMs"),
        _plus,
        "By version, orders 1.0: response",
    ),
    (("analytics", "turnTimes", "n"), _plus, "Turn times: timed turns"),
    (("analytics", "turnTimes", "buckets", 2, "noTool"), _plus, "Turn times, 1.0 to 1.5 s"),
    (("window", "judgedCalls"), _plus, "Conversations: calls the readings judge"),
    (("details", "callsLeft"), _plus, "Conversations: kept calls not listed"),
    (("details", "calls", 0, "detail"), lambda v: "went silent", "Conversations: the listed calls"),
    (
        ("analytics", "windows", 2, "value", "saved"),
        lambda v: "1.00",
        "every kept call: value, saved",
    ),
    (("alerts", "rules", 0, "number"), _plus, "Alert contained under 70%"),
]


@pytest.mark.parametrize(("path", "change", "where"), CHANGES, ids=[c[2] for c in CHANGES])
def test_one_number_changed_in_the_snapshot_is_caught_and_named_in_plain_words(
    full, path, change, where
):
    snap, kept = full
    if path[0] == "lamps":
        path = ("lamps", _lamp(snap, path[1]), *path[2:])
    told = monitor_recount.recount(_set(snap, path, change), kept)
    assert len(told["differs"]) >= 1
    named = [d["where"] for d in told["differs"]]
    assert any(w.startswith(where) for w in named), named
    assert told["agreed"] == told["checked"] - len(told["differs"])


def test_the_second_count_never_changes_what_it_is_given():
    lane, kept, taken = _real()
    snap = _snap(lane, kept, taken)
    before = (json.dumps(snap, sort_keys=True), json.dumps(kept, sort_keys=True))
    monitor_recount.recount(snap, kept)
    assert (json.dumps(snap, sort_keys=True), json.dumps(kept, sort_keys=True)) == before


def _odd_snapshots():
    lane, kept, taken = _real()
    snap = _snap(lane, kept, taken)
    yield None, None
    yield {}, []
    yield "a snapshot", "calls"
    yield snap, None
    yield snap, [1, "x", None, {}]
    yield {**snap, "readings": "x", "lamps": 3, "analytics": []}, kept
    yield (
        {**snap, "analytics": {"windows": "x", "byDay": [1], "turnTimes": {"buckets": [None]}}},
        kept,
    )
    yield {**snap, "takenAt": "not a time"}, kept
    yield {**snap, "window": {"since": 5}}, kept
    yield {**snap, "alerts": {"rules": [{"metric": "nope", "window": "2y"}, 7]}}, kept
    yield {**snap, "details": {"calls": [{"sessionId": ["x"]}, 4]}}, kept
    odd = [
        {**kept[0], "turns": 5},
        {**kept[1], "exits": "x", "guardrails": 3, "versions": 4},
        {**kept[2], "turns": [{"tools": {"a": 1}, "ms": "fast", "caller": True}, 7]},
        {**kept[3], "started": 12345, "ended": [1], "ava": ["x"], "botResult": {"a": 1}},
        {**kept[4], "sessionId": ["x"]},
        {**kept[5], "turns": [{"ava": {"a": 1}, "version": [1], "tools": [{"latencyMs": "x"}]}]},
    ]
    yield snap, [*kept[6:], *odd]


@pytest.mark.parametrize("snap, kept", list(_odd_snapshots()))
def test_odd_input_never_raises_and_says_what_could_not_be_recounted(snap, kept):
    told = monitor_recount.recount(snap, kept)
    assert set(told) == {"version", "checked", "agreed", "differs", "notCounted"}
    assert told["agreed"] == told["checked"] - len(told["differs"])
    for row in told["differs"]:
        assert set(row) == {"where", "page", "recount"} and isinstance(row["where"], str)
    json.dumps(told)  # it goes into monitor.json


def test_a_snapshot_it_cannot_read_is_said_not_recounted_rather_than_agreeing():
    told = monitor_recount.recount({"lane": "test-line", "takenAt": "not a time"}, [])
    assert told["agreed"] == 0
    assert told["differs"][0]["recount"].startswith("could not be recounted: ")


def test_a_kept_line_of_a_shape_it_does_not_know_is_said_rather_than_skipped():
    lane, kept, taken = _real()
    snap = _snap(lane, kept, taken)
    odd = [{**kept[0], "turns": 5}, *kept[1:]]
    said = [d for d in monitor_recount.recount(snap, odd)["differs"] if "could not" in str(d)]
    assert said and "turns" in said[0]["recount"]


def test_a_snapshot_taken_under_other_rules_is_not_recounted_by_these():
    lane, kept, taken = _real()
    told = monitor_recount.recount({**_snap(lane, kept, taken), "rules": 4}, kept)
    assert [d["recount"] for d in told["differs"]] == [
        "could not be recounted: taken under version 4 of the Monitor's counting rules; the "
        "second count counts by version 6"
    ]


def test_an_alert_judges_the_calls_the_snapshot_keeps_so_a_line_with_no_id_is_in_neither(tmp_path):
    lane, kept, taken = _real()
    bad = {**max(kept, key=lambda c: c["started"]), "sessionId": "no/id", "conversationId": "c-x"}
    held = [*kept, bad]
    monitor_calls.write(tmp_path, held)
    rule = monitor_rules.parse("calls > 0", window="7d")
    monitor_rules.write(tmp_path, monitor_rules.add(monitor_rules.empty(), rule, taken)[0])
    snap = monitor_alerting.alerted(tmp_path, _snap(lane, held, taken))
    assert snap["window"]["refusedIds"] == 1
    (judged,) = snap["alerts"]["rules"]
    week = snap["analytics"]["windows"][1]["kpis"]["calls"]
    assert (judged["number"], judged["calls"]) == (week, week)
    _agrees(snap, held)


def test_a_call_naming_an_ava_not_on_the_lane_reached_no_ava_of_the_project_in_both_counts():
    lane, kept, taken = _real()
    stray = [{**c, "ava": "deliveries"} if i % 5 == 0 else c for i, c in enumerate(kept)]
    snap = _snap(lane, stray, taken)
    assert snap["window"]["avas"] == ["orders"] and snap["window"]["noAva"] >= 5
    _agrees(snap, stray)
    unnamed = {**snap, "window": {k: v for k, v in snap["window"].items() if k != "avas"}}
    (row,) = monitor_recount.recount(unnamed, stray)["differs"]
    assert row["recount"] == "could not be recounted: the snapshot does not name the lane's AVAs"
