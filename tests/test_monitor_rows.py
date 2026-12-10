"""The Conversations rows of a lane: every kept call of the lane, newest first, at most 500, each
marked when the readings judge it, with its length, how it ended, its codes, its link into Genesys
Cloud and a timeline of its turns in numbers and codes, never words. Faults, tools and the slowest
turns still count the judged."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from test_monitor_calls import LANE as CALLS_LANE
from test_monitor_calls import METRICS, _raw_call
from test_monitor_live import _project
from test_monitor_voice import LANE, READS, TAKEN, WINDOW, _calls, _captured, _kept
from testing_harness import monitor, monitor_calls
from testing_harness.monitor_details import CALLS_SHOWN

FAILED = [{"name": "Order status", "status": "Failure", "latencyMs": 900}]


def _regioned(region="prod"):
    """A project whose org says its region (`prod` is us-east-1), so its calls get a link."""
    return _project(region=region)


def _snap(kept, lane=LANE, project=None, taken=TAKEN):
    return monitor.snapshot_live(
        project or _regioned(),
        lane,
        kept,
        taken_at=taken.isoformat(),
        reads=READS,
        window=WINDOW,
    )


def test_every_kept_call_is_listed_newest_first_and_marked_when_the_readings_judge_it():
    lane = replace(LANE, kind="production")
    old = {**_kept("old", tools=FAILED), "lane": "production", "started": "2026-11-20T10:00:00Z"}
    new = {**_kept("new"), "lane": "production"}
    snap = _snap(_calls(old, new), lane=lane)
    rows = snap["details"]["calls"]
    assert [(r["sessionId"], r["judged"]) for r in rows] == [("new", True), ("old", False)]
    assert snap["details"]["callsLeft"] == 0
    assert snap["readings"]["outcome"]["of"] == 1
    assert snap["details"]["faults"] == []  # the old call's failed tool is not judged
    assert [t["calls"] for t in snap["details"]["tools"]] == [1]


def test_at_most_500_calls_are_listed_the_newest_and_the_rest_are_counted():
    start = datetime(2026, 11, 20, tzinfo=UTC)
    kept = [
        {**_kept(f"s{i}"), "started": (start + timedelta(minutes=i)).isoformat()}
        for i in range(CALLS_SHOWN + 3)
    ]
    snap = _snap(_calls(*kept))
    rows = snap["details"]["calls"]
    assert CALLS_SHOWN == 500 and len(rows) == 500 and snap["details"]["callsLeft"] == 3
    assert rows[0]["sessionId"] == "s502" and rows[-1]["sessionId"] == "s3"


def _real_row(session, project=None):
    data, lane = _captured()
    kept = monitor_calls.call_lines(data["calls"], data["metrics"], lane=lane)
    taken = datetime.fromisoformat(data["window"]["until"])
    snap = _snap(kept, lane=lane, project=project, taken=taken)
    (row,) = [r for r in snap["details"]["calls"] if r["sessionId"].startswith(session)]
    return row


def test_a_calls_row_carries_its_length_how_it_ended_its_codes_and_its_link():
    row = _real_row("2dcb")
    assert (row["judged"], row["durationMs"], row["ending"], row["detail"]) == (
        True,
        34904,
        "contained",
        "finished with the AVA",
    )
    assert (row["botResult"], row["channel"]) == ("ExitRequestedByBot", "Call")
    assert row["link"] == (
        "https://apps.mypurecloud.com/directory/#/engage/admin/interactions/"
        "0b52cd72-273b-5445-99ef-74a9029a4975"
    )
    assert _real_row("2dcb", project=_regioned(region=""))["link"] is None


def test_a_calls_timeline_holds_each_turn_with_its_codes_and_no_words():
    row = _real_row("2dcb")
    assert row["history"] is None
    first, asked, last = row["timeline"]
    assert first == {
        "n": 0,
        "at": "2026-11-27T19:24:59.385Z",
        "offsetMs": 87,
        "ms": 1093,
        "caller": False,
        "navigator": False,
        "ava": "orders",
        "version": "1.0",
        "result": None,
        "slow": False,
        "guardrails": 0,
        "tools": [],
        "end": None,
    }
    assert (asked["n"], asked["offsetMs"], asked["caller"], asked["result"]) == (
        1,
        18240,
        True,
        "SuccessCollection",
    )
    assert asked["tools"] == [
        {
            "name": "Look up delivery",
            "type": "DataAction",
            "status": "Success",
            "latencyMs": 52,
            "fault": None,
        }
    ]
    assert (last["offsetMs"], last["end"]) == (34414, {"type": "Exit", "reason": "TriggeredByFlow"})


def test_a_timeline_marks_a_slow_turn_and_each_tools_fault_by_the_one_rules():
    tools = [
        {"name": "Order status", "status": "Failure", "latencyMs": 900},
        {"name": "Order status", "status": "Timeout", "latencyMs": 60001},
        {"name": "Find store", "status": "Success", "latencyMs": 50},
    ]
    snap = _snap(_calls(_kept("a", tools=tools, ms=7100)))
    (row,) = snap["details"]["calls"]
    greeting, asked = row["timeline"]
    assert (greeting["slow"], asked["slow"]) == (False, True)
    assert [t["fault"] for t in asked["tools"]] == ["failed", "timed out", None]
    assert len(snap["details"]["faults"]) == 2  # the Faults row counts the same two


def test_a_line_kept_before_the_codes_reads_them_as_not_recorded_and_never_stops_the_rows():
    (row,) = _snap(_calls(_kept("a")))["details"]["calls"]
    assert (row["botResult"], row["channel"], row["detail"]) == (
        None,
        None,
        "finished with the AVA",
    )
    for turn in row["timeline"]:
        assert all(turn[k] is None for k in ("result", "end", "guardrails", "ava", "version"))
    assert row["timeline"][1]["tools"][0]["type"] is None


def test_no_word_reaches_the_snapshot_through_a_calls_codes_or_timeline():
    raw = _raw_call()
    raw["ani"], raw["botResult"] = "+19998887777", "quokka sandwich"  # not the lane's number
    raw["turns"][1]["userInput"] = "zebra marmalade"
    raw["turns"][1]["result"] = "walrus tractor please"
    raw["turns"][1]["end"] = {"type": "Exit", "reason": "TriggeredByFlow", "words": "llama"}
    raw["turns"][1]["tools"][0]["errorText"] = "zebra"
    kept = monitor_calls.call_lines({"calls": [raw]}, METRICS, lane=CALLS_LANE)
    text = json.dumps(_snap(kept, lane=replace(LANE, agents=CALLS_LANE.agents)))
    for word in ("+1999", "quokka", "zebra", "walrus", "llama", "userInput", "errorText"):
        assert word not in text, word
