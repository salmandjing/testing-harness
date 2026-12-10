"""The analytics in a lane's snapshot: computed over every kept call of the lane, not only the
calls the tiles judge, with the value from the project's cost facts, and monitor.json keeps its
version."""

import json
from dataclasses import replace

from test_monitor_calls import METRICS, _raw_call
from test_monitor_live import _project
from test_monitor_voice import ESCALATED, LANE, READS, TAKEN, WINDOW, _calls, _kept
from testing_harness import monitor, monitor_calls

PRODUCTION = replace(LANE, kind="production")


def _production_calls():
    old = {
        **_kept("old"),
        "lane": "production",
        "started": "2026-11-20T10:00:00Z",
        "ended": "2026-11-20T10:01:00Z",
    }
    return _calls(old, {**_kept("new"), "lane": "production"})


def _snap(project, kept, lane=PRODUCTION):
    return monitor.snapshot_live(
        project, lane, kept, taken_at=TAKEN.isoformat(), reads=READS, window=WINDOW
    )


def test_a_number_lanes_snapshot_carries_analytics_over_every_kept_call_of_the_lane():
    snap = _snap(_project(), _production_calls())
    assert snap["readings"]["outcome"]["of"] == 1  # the tiles judge the last 24 hours
    day, _, every = snap["analytics"]["windows"]
    assert (day["kpis"]["calls"], every["kpis"]["calls"]) == (1, 2)
    assert every["to"] == TAKEN.isoformat()
    assert [d["day"] for d in snap["analytics"]["byDay"]] == ["2026-11-20", "2026-11-25"]
    assert snap["version"] == monitor.VERSION == 1


def test_the_snapshots_value_reads_the_projects_cost_facts():
    costs = {"costPerPersonCall": "6.50", "costPerAvaCall": "0.40", "costCurrency": "EUR"}
    costed = _project().with_facts(costs)
    every = _snap(costed, _production_calls())["analytics"]["windows"][2]
    # two calls: too few for an estimate (from 20), the figures still said
    assert (every["value"]["tooFew"], every["value"]["currency"]) == ({"calls": 2, "of": 20}, "EUR")
    plain = _snap(_project(), _production_calls())["analytics"]["windows"][2]
    assert plain["value"]["missing"] == ["costPerPersonCall", "costPerAvaCall"]


def test_another_lanes_calls_are_not_in_its_analytics():
    kept = [*_production_calls(), {**_kept("test-line"), "ava": "orders"}]
    every = _snap(_project(), kept)["analytics"]["windows"][2]
    assert every["kpis"]["calls"] == 2


def test_the_analytics_hold_numbers_ids_and_the_monitors_words_only():
    """The input holds words in every place a read can: the caller's words, the AVA's, a tool's
    error, the numbers, and a name and a phone number where a code and a version go."""
    raw = _raw_call()
    raw["ani"], raw["dnis"] = "+15551110001", "+15552220002"
    turn = raw["turns"][1]
    turn.update(userInput="zebra marmalade", botPrompts=["quokka sandwich"], result="JohnSmith")
    turn["agentVersion"] = "4155550123"
    turn["tools"][0].update(errorText="walrus tractor", status="order 12345 for Jane Doe")
    words = ("5551110001", "5552220002", "zebra", "quokka", "walrus", "JohnSmith", "Jane Doe")
    words = (*words, "4155550123")
    assert all(word in json.dumps(raw) for word in words)  # the input holds every one
    lane = replace(PRODUCTION, agents={"8b199781-58db-57e8-aeb7-6e5d579dd2a1": "orders"})
    kept = monitor_calls.call_lines({"calls": [raw]}, METRICS, lane=lane)
    snap = _snap(_project(), kept, lane=lane)
    text, whole = json.dumps(snap["analytics"]), json.dumps(snap)
    for key in ("userInput", "botPrompts", "errorText", "ani", "dnis", "Order status", *words):
        assert key not in text, key
    for key in ("userInput", "botPrompts", "errorText", "ani", "dnis", *words):
        assert key not in whole, key


def test_a_day_has_one_contained_count_in_the_contained_row_and_the_analytics():
    """The Contained row is built from the analytics' rows, so contained counts the hang-ups as
    the tile does, and names them apart."""
    kept = _calls(
        _kept("a"),
        _kept("b", exits=[], category="UserDisconnect"),
        _kept("c", exits=ESCALATED),
        _kept("d", read=False),
    )
    snap = _snap(_project(), kept, lane=LANE)
    (row,) = snap["details"]["contained"]
    (day,) = snap["analytics"]["byDay"]
    assert row == {
        "day": "25 Nov 2026",
        "calls": 4,
        "contained": 2,
        "hungUp": 1,
        "transferred": 1,
        "errors": 0,
        "guardrail": 0,
        "dropped": 0,
        "unread": 1,
    }
    assert row["contained"] == day["contained"]["count"] == snap["readings"]["outcome"]["count"]


def test_a_call_after_the_snapshot_is_on_no_day_of_the_contained_row_and_counted_undated():
    future = {**_kept("f"), "started": "2026-11-25T11:00:00.000Z"}  # after TAKEN, 10:30
    snap = _snap(_project(), _calls(_kept("a"), future), lane=LANE)
    rows = snap["details"]["contained"]
    assert [(r["day"], r["calls"]) for r in rows] == [
        ("25 Nov 2026", 1),
        ("no start time, or after the snapshot", 1),
    ]
    assert snap["analytics"]["undated"] == 1
