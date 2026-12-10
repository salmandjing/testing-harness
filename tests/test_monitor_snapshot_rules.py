"""No reading, lamp or sentence claims more than was read."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from test_monitor_live import _project
from test_monitor_voice import (
    ERRORED,
    ESCALATED,
    LANE,
    READS,
    TAKEN,
    WINDOW,
    _calls,
    _kept,
    _live,
    _voice,
)
from testing_harness import (
    evidence,
    monitor,
    monitor_calls,
    monitor_conversations,
    monitor_reads,
    monitor_status,
    org_readiness,
)

LIMITS = {
    "limits": [
        {
            "namespace": "agentic.virtual.agents",
            "key": "session.turn.requests.per.minute",
            "value": 100,
            "default": 100,
        }
    ]
}
INCIDENT = {"region": "r", "component": "c", "status": "major_outage", "incident": True}


def _reads(**more):
    return {"limits": LIMITS, "peak": {"busiestMinute": {"turns": 10}}, **more}


def test_calls_whose_endings_were_all_unread_are_watch_never_healthy():
    state, lamps = _live([_kept("a", read=False), _kept("b", read=False)], why="HTTP 403")
    assert state["word"] == "Watch"
    assert state["why"].startswith(
        "No call's ending was read (2 calls): containment and error exits are not known."
    )
    assert state["next"] == monitor_status.UNREAD_NEXT
    lamp = lamps["error-exits"]
    assert (lamp["state"], lamp["value"]) == ("unread", "n/a")
    assert "window metrics were not read" in lamp["why"] and "HTTP 403" in lamp["why"]


def test_a_healthy_sentence_names_the_calls_whose_endings_were_not_read():
    state, _ = _live([_kept("a"), _kept("b", read=False)])
    assert state["word"] == "Healthy"
    assert "1 call's ending was not read." in state["why"]
    state, _ = _live([_kept("a"), _kept("b", read=False), _kept("c", read=False)])
    assert "2 calls' endings were not read." in state["why"]


def test_a_call_in_the_error_category_is_an_error_whatever_its_exits_say():
    kept = [_kept("a", exits=[], category="Error")]
    convs = _voice(*kept)
    kinds = [s["kind"] for s in convs[0]["signals"]]
    assert kinds.count(evidence.ERROR_EXIT) == 1
    assert monitor_conversations.ending(convs[0]) == "error"
    assert monitor_status.faults(convs)["calls"] == 1
    state, lamps = _live(kept)
    assert (lamps["error-exits"]["state"], lamps["error-exits"]["value"]) == ("lit", "1")
    assert state["word"] == "Act" and "1 call with an error" in state["why"]
    assert "nothing failed" not in state["why"]


def test_an_error_category_call_whose_exits_were_not_read_still_ends_in_error():
    conv = _voice(_kept("a", read=False, category="Error"))[0]
    assert monitor_conversations.ending(conv) == "error"


def test_a_call_with_an_error_exit_and_the_error_category_is_one_error_not_two():
    kept = [_kept("a", exits=ERRORED, category="Error")]
    assert [s["kind"] for s in _voice(*kept)[0]["signals"]].count(evidence.ERROR_EXIT) == 1
    assert "1 call with an error" in _live(kept)[0]["why"]


def test_exactly_80_percent_of_the_limit_lights_the_lamp_and_just_under_it_does_not():
    peak = {"busiestMinute": {"turns": 80}, "busiestDay": {"turns": 90}}
    lamp = monitor_reads.limits_lamp(LIMITS, peak)
    room = org_readiness.headroom(100, peak)
    assert (lamp["state"], room["holds"], room["share"]) == ("lit", False, 0.8)
    below = {"busiestMinute": {"turns": 79}, "busiestDay": {"turns": 90}}
    assert monitor_reads.limits_lamp(LIMITS, below)["state"] == "clear"


def test_the_org_limits_lamp_says_what_was_read():
    assert monitor_reads.limits_lamp({"limits": []}, {})["state"] == "unread"
    empty = monitor_reads.limits_lamp(LIMITS, {"busiestDay": {"turns": 5}, "busiestMinute": None})
    assert empty["state"] == "unread" and "came back empty" in empty["why"]
    quiet = monitor_reads.limits_lamp(LIMITS, {"busiestDay": None, "busiestMinute": None})
    assert (quiet["state"], quiet["value"]) == ("clear", "0%")


def test_the_org_limits_watch_sentence_and_a_genesys_incident_pointing_at_its_status_page():
    def status(reads):
        snap = _snap([_kept("a")], reads={**READS, **reads})
        return snap["status"]

    hot = status(_reads(peak={"busiestMinute": {"turns": 85}}))
    assert hot["word"] == "Watch"
    assert "The busiest minute took 85% of the org's AVA turn limit." in hot["why"]
    act = status({"status": INCIDENT})
    assert act["word"] == "Act"
    assert act["next"] == "See status.mypurecloud.com for the incident."


def test_a_status_read_with_no_status_is_unread():
    assert monitor_reads.status_lamp(None)["state"] == "unread"
    assert monitor_reads.status_lamp({})["state"] == "unread"


def test_a_tool_down_on_every_call_in_the_last_15_minutes_is_act_and_says_so():
    down = [{"name": "Order status", "status": "Failure", "latencyMs": 30}]
    recent = [{**_kept(s, tools=down), "started": "2026-11-25T10:20:00.000Z"} for s in "ab"]
    state, _ = _live(recent)
    assert state["word"] == "Act"
    assert (
        "Order status failed on every tool call on a call in the last 15 minutes." in state["why"]
    )


def test_an_older_error_is_watch_and_says_how_many_calls():
    old = {**_kept("b", exits=ERRORED), "started": "2026-11-25T08:00:00.000Z"}
    state, _ = _live([old])
    assert state["word"] == "Watch"
    assert "The AVA ended 1 call with an error, none in the last hour." in state["why"]


def test_one_helper_counts_the_calls_whose_exits_were_not_read():
    convs = _voice(_kept("a"), _kept("b", read=False), _kept("c", exits=ESCALATED))
    assert monitor_conversations.exits_unread(convs) == 1
    assert monitor_status.contained(convs)["unread"] == 1
    assert monitor_status.faults(convs)["exitsUnread"] == 1
    assert datetime(2026, 1, 1, tzinfo=UTC) < TAKEN


# ---- the snapshot (items 3 to 10) ----


def _snap(kept, lane=LANE, project=None, **kw):
    project = project or _project()
    kw.setdefault("reads", READS)
    kw.setdefault("window", WINDOW)
    return monitor.snapshot_live(project, lane, kept, taken_at=TAKEN.isoformat(), **kw)


def _at(call, started):
    return {**call, "started": started}


def test_a_call_with_no_readable_start_is_never_judged_and_is_counted():
    lane = replace(LANE, kind="production")
    call = {**_kept("a"), "lane": "production", "started": None}
    dated = {**_kept("b"), "lane": "production"}
    snap = _snap(_calls(call, dated), lane=lane)
    assert snap["readings"]["outcome"]["of"] == 1
    assert snap["window"]["undated"] == 1
    assert [r["day"] for r in snap["details"]["contained"]] == [
        "25 Nov 2026",
        "no start time, or after the snapshot",
    ]


def test_only_calls_from_the_lanes_start_are_judged_and_the_older_are_named():
    early = _at(_kept("a"), "2026-11-18T10:00:00.000Z")
    snap = _snap(_calls(early, _kept("b")))
    assert snap["readings"]["outcome"]["of"] == 1
    assert (snap["window"]["before"], snap["window"]["calls"]) == (1, 2)
    assert snap["window"]["judgedCalls"] == 1


def test_production_names_how_many_kept_calls_it_judged():
    lane = replace(LANE, kind="production")
    old = {**_at(_kept("a"), "2026-11-20T10:00:00.000Z"), "lane": "production"}
    new = {**_kept("b"), "lane": "production"}
    snap = _snap(_calls(old, new), lane=lane)
    assert snap["window"]["label"] == "the last 24 hours: 1 of 2 kept calls"


def test_a_window_says_what_was_not_read():
    partial = {**_kept("a"), "turnsComplete": False}
    snap = _snap(_calls(partial, _kept("b")), window={**WINDOW, "cut": True})
    win = snap["window"]
    assert (win["partial"], win["cut"]) == (1, True)
    assert snap["status"]["word"] == "Watch"
    assert monitor_status.CUT_SAID in snap["status"]["why"]


def test_production_with_no_call_in_24_hours_says_how_many_were_kept_and_the_latest():
    lane = replace(LANE, kind="production")
    old = {**_at(_kept("a"), "2026-11-20T10:00:00.000Z"), "lane": "production"}
    snap = _snap(_calls(old), lane=lane)
    assert snap["status"]["why"] == (
        "No call in the last 24 hours (1 kept, the latest on 20 Nov 2026)."
    )
    assert _snap([], lane=lane)["status"]["why"] == monitor_status.NO_CALL_YET


def test_calls_that_reached_no_ava_of_the_project_are_named_on_the_window():
    stray = {**_kept("a"), "ava": None, "turns": [dict(_kept()["turns"][0])]}
    snap = _snap([stray, *_calls(_kept("b"))])
    assert snap["window"]["noAva"] == 1


def test_a_call_part_navigator_part_unknown_is_not_the_navigators():
    turns = _kept()["turns"]
    both = {**_kept("a"), "ava": None, "turns": [{**turns[0], "navigator": True}, turns[1]]}
    only = {**_kept("b"), "ava": None, "turns": [{**t, "navigator": True} for t in turns]}
    got = {
        c["sessionId"]: c["ava"] for c in monitor_conversations.voice_conversations([both, only])
    }
    assert got == {"a": monitor_conversations.UNKNOWN_AVA, "b": "navigator"}


def test_the_response_reading_knows_the_lanes_other_avas():
    lane = replace(
        LANE, agents={"8b199781-58db-57e8-aeb7-6e5d579dd2a1": "orders", "agent-x": "other"}
    )
    snap = _snap(_calls(_kept("a")), lane=lane)
    assert snap["readings"]["response"]["left"] == ["other"]


def test_the_contained_row_runs_earliest_day_first():
    old = _at(_kept("a"), "2026-11-20T10:00:00.000Z")
    rows = _snap(_calls(_kept("b"), old))["details"]["contained"]
    assert [r["day"] for r in rows] == ["20 Nov 2026", "25 Nov 2026"]


def test_a_taken_at_that_is_no_time_is_refused_by_name():
    with pytest.raises(ValueError, match="not-a-time"):
        monitor.snapshot_live(
            _project(),
            LANE,
            [],
            taken_at="not-a-time",
            reads=READS,
            window=WINDOW,
        )


def test_a_live_snapshot_carries_its_change_since_the_one_before_only_when_both_read_calls():
    # containment changes only between rates, from 20 calls on both sides
    twenty = [_kept(f"k{i}") for i in range(20)]
    first = _snap(_calls(*twenty))
    more = [_kept(f"t{i}", exits=ESCALATED) for i in range(5)]
    second = _snap(_calls(*twenty, *more), previous=first)
    out = second["readings"]["outcome"]
    assert out["change"] == 80 - 100 and out["since"]["at"] == first["takenAt"]
    few = _snap(_calls(_kept("a"), _kept("c", exits=ESCALATED)), previous=first)
    assert "change" not in few["readings"]["outcome"]
    empty = _snap([])
    after = _snap(_calls(_kept("a")), previous=empty)
    assert "change" not in after["readings"]["faults"]
    assert "change" in second["readings"]["faults"]


def test_the_gaps_come_from_the_lanes_read_state_merged_once():
    gap = {"from": "2026-11-19T04:17:16+00:00", "to": "2026-11-20T00:00:00+00:00"}
    again = {"from": "2026-11-19T12:00:00+00:00", "to": "2026-11-20T00:00:00+00:00"}
    state = {"to": "2026-11-25T09:00:00+00:00", "gaps": [gap]}
    snap = _snap([], state=state, window={**WINDOW, "gap": again})
    assert snap["window"]["gaps"] == [
        {"from": "2026-11-19T04:17:16+00:00", "to": "2026-11-20T00:00:00+00:00"}
    ]
    # the state passed after the read gives the same gaps
    after = monitor_calls.next_state(state, {**WINDOW, "gap": again}, cut=False)
    assert (
        _snap([], state=after, window={**WINDOW, "gap": again})["window"]["gaps"]
        == snap["window"]["gaps"]
    )


def test_the_printed_line_says_how_many_endings_were_not_read():
    snap = _snap(_calls(_kept("a"), _kept("b", read=False)))
    assert "endings not read for 1" in monitor.line(snap)


# ---- the read state (item 10) ----


def test_a_lanes_read_state_is_kept_beside_the_calls_and_defaults_before_the_first(tmp_path):
    assert monitor_calls.read_state(tmp_path, LANE) == {"to": None, "gaps": []}
    state = {"to": "2026-11-25T09:00:00+00:00", "gaps": []}
    monitor_calls.write_state(tmp_path, LANE, state)
    other = replace(LANE, kind="production")
    assert monitor_calls.read_state(tmp_path, LANE) == state
    assert monitor_calls.read_state(tmp_path, other) == {"to": None, "gaps": []}
    monitor_calls.write_state(tmp_path, other, {"to": "2026-11-26T00:00:00+00:00", "gaps": []})
    assert monitor_calls.read_state(tmp_path, LANE) == state


def test_a_broken_read_state_file_stops_the_read_naming_it(tmp_path):
    (tmp_path / ".state").mkdir()
    (tmp_path / ".state" / "monitor-reads.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="monitor-reads.json"):
        monitor_calls.read_state(tmp_path, LANE)


def test_a_normal_read_moves_the_state_on_and_a_cut_read_does_not():
    gap = {"from": "2026-11-19T00:00:00+00:00", "to": "2026-11-20T00:00:00+00:00"}
    window = {"from": "x", "to": "2026-11-26T00:00:00+00:00", "gap": gap}
    start = {"to": "2026-11-25T00:00:00+00:00", "gaps": []}
    moved = monitor_calls.next_state(start, window, cut=False)
    assert moved == {"to": "2026-11-26T00:00:00+00:00", "gaps": [gap]}
    held = monitor_calls.next_state(start, window, cut=True)
    assert held == {"to": "2026-11-25T00:00:00+00:00", "gaps": [gap]}
    # the same gap read again, or one that overlaps it, is one gap
    wider = {"from": "2026-11-19T12:00:00+00:00", "to": "2026-11-21T00:00:00+00:00"}
    again = monitor_calls.next_state(held, {**window, "gap": wider}, cut=True)
    assert again["gaps"] == [
        {"from": "2026-11-19T00:00:00+00:00", "to": "2026-11-21T00:00:00+00:00"}
    ]
    assert monitor_calls.next_state(moved, window, cut=False)["gaps"] == [gap]
    assert start == {"to": "2026-11-25T00:00:00+00:00", "gaps": []}
