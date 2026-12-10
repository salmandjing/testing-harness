"""A tool is down only when it failed on every call of at least two callers in the last 15
minutes (Act is callers failing now). One caller whose lookup failed twice is one failing call:
Watch, with the tool failures lamp lit, not Act."""

from test_monitor_voice import _kept, _live, _voice
from testing_harness import monitor_conversations

DOWN = [{"name": "Order status", "status": "Failure", "latencyMs": 30}]
TWICE = DOWN * 2
RECENT = "2026-11-25T10:20:00.000Z"  # 10 minutes before the snapshot (TAKEN, 10:30)


def _recent(session, tools):
    return {**_kept(session, tools=tools), "started": RECENT}


def test_one_caller_whose_lookup_failed_twice_is_watch_not_act():
    state, lamps = _live([_recent("a", TWICE)])
    assert state["word"] == "Watch"
    assert (lamps["tool-failures"]["state"], lamps["tool-failures"]["value"]) == ("lit", "2")
    assert "Order status failed 2 times (on a call)." in state["why"]
    assert "every tool call" not in state["why"]


def test_two_callers_whose_lookups_all_failed_are_act():
    state, _ = _live([_recent("a", TWICE), _recent("b", DOWN)])
    assert state["word"] == "Act"
    assert (
        "Order status failed on every tool call on a call in the last 15 minutes." in state["why"]
    )


def test_two_callers_where_one_lookup_came_back_are_watch_not_down():
    ok = [{"name": "Order status", "status": "Success", "latencyMs": 40}]
    state, _ = _live([_recent("a", TWICE), _recent("b", ok)])
    assert state["word"] == "Watch"


def test_a_tool_row_counts_the_calls_that_used_it_apart_from_its_results():
    rows = monitor_conversations.tool_rows(_voice(_recent("a", TWICE), _recent("b", DOWN)))
    row = rows[("Order status", "voice")]
    assert (row["calls"], len(row["results"]), row["failed"]) == (2, 3, 3)


def test_two_failed_tool_calls_in_one_conversation_are_not_a_tool_down():
    convs = _voice(_recent("a", TWICE))
    assert monitor_conversations.down_by_source(convs) == {}
    both = _voice(_recent("a", TWICE), _recent("b", DOWN))
    assert monitor_conversations.down_by_source(both) == {"voice": ["Order status"]}
