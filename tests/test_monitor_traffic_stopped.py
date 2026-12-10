"""A route that stops delivering calls is said within the hour, not after 24 hours of none: on
the Production lane, no call in the last hour where the same hour a week before had at least 20
(the Monitor's RATE_MIN_CALLS) is Watch, named. Fewer than 20 then, a call this hour, a test lane,
or a read that left calls out, and nothing is said of it."""

from dataclasses import replace
from datetime import timedelta

from test_monitor_live import _project
from test_monitor_voice import LANE, READS, TAKEN, WINDOW, _calls, _kept
from testing_harness import monitor, monitor_status

PRODUCTION = replace(LANE, kind="production", since="2026-11-10T00:00:00+00:00")
SAID = "No call in the last hour; the same hour a week before had {}."


def _call(session, at):
    started = at.isoformat().replace("+00:00", "Z")
    ended = (at + timedelta(seconds=90)).isoformat().replace("+00:00", "Z")
    return {**_kept(session), "lane": "production", "started": started, "ended": ended}


def _week_before(n):
    """`n` calls in the hour a week before the snapshot, a minute apart."""
    start = TAKEN - timedelta(days=7, minutes=59)
    return [_call(f"w{i}", start + timedelta(minutes=i)) for i in range(n)]


def _earlier_today(n=5):
    """`n` calls four hours before the snapshot: inside the 24 hours judged, outside the hour."""
    return [_call(f"e{i}", TAKEN - timedelta(hours=4, minutes=i)) for i in range(n)]


def _status(kept, lane=PRODUCTION, window=WINDOW):
    snap = monitor.snapshot_live(
        _project(),
        lane,
        _calls(*kept),
        taken_at=TAKEN.isoformat(),
        reads=READS,
        window=window,
    )
    return snap["status"]


def test_no_call_this_hour_where_the_same_hour_last_week_had_twenty_is_watch_named():
    state = _status([*_week_before(20), *_earlier_today()])
    assert state["word"] == "Watch"
    assert state["why"].startswith(SAID.format(20))
    assert state["next"] == monitor_status.TRAFFIC_NEXT


def test_nineteen_calls_that_hour_last_week_say_nothing_of_traffic():
    state = _status([*_week_before(19), *_earlier_today()])
    assert state["word"] == "Healthy" and "the same hour a week before" not in state["why"]


def test_one_call_this_hour_says_nothing_of_traffic():
    now = _call("n0", TAKEN - timedelta(minutes=20))
    state = _status([*_week_before(30), *_earlier_today(), now])
    assert state["word"] == "Healthy" and "the same hour a week before" not in state["why"]


def test_the_test_line_says_nothing_of_traffic():
    test_line = [{**c, "lane": "test-line"} for c in [*_week_before(20), *_earlier_today()]]
    state = _status(test_line, lane=replace(PRODUCTION, kind="test-line"))
    assert "the same hour a week before" not in state["why"]


def test_a_read_that_left_calls_out_says_so_and_nothing_of_traffic():
    state = _status([*_week_before(20), *_earlier_today()], window={**WINDOW, "cut": True})
    assert state["word"] == "Watch"
    assert monitor_status.CUT_SAID in state["why"]
    assert "the same hour a week before" not in state["why"]


def test_the_counts_come_from_every_kept_call_by_its_start():
    convs = monitor_status.traffic(
        "production",
        [{"at": c["started"]} for c in [*_week_before(21), *_earlier_today()]],
        TAKEN,
    )
    assert convs == {"lastHour": 0, "weekBefore": 21}
    assert monitor_status.traffic("test-line", [], TAKEN) is None
