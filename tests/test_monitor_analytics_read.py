"""A window and the span before it claim only the time the lane read: from the lane's start to the
end of what was wholly read, less the gaps Genesys no longer held. A span not wholly inside it is
`partial`, names the parts that were read, and no change is given against it."""

from datetime import UTC, datetime

from test_monitor_analytics import _convs, _line
from test_monitor_live import _project
from test_monitor_voice import LANE, READS, _calls
from testing_harness import monitor, monitor_analytics

TAKEN = datetime(2026, 12, 5, 6, 0, tzinfo=UTC)


def _review_calls():
    """25 calls finished on 1 to 4 December, 25 hung up on 26 November."""
    now = [
        _line("finished", f"a{i}", at=datetime(2026, 12, 1 + i % 4, 10, tzinfo=UTC))
        for i in range(25)
    ]
    before = [
        _line("before", f"b{i}", at=datetime(2026, 11, 26, 10, tzinfo=UTC)) for i in range(25)
    ]
    return _convs(*now, *before)


def _read(since, to=TAKEN, gaps=()):
    return {"from": since.isoformat(), "to": to.isoformat(), "gaps": list(gaps)}


def _week(read):
    out = monitor_analytics.analytics(_review_calls(), TAKEN.isoformat(), {}, read=read)
    return out["windows"][1]


def test_a_span_before_that_starts_before_the_lane_is_partial_and_gives_no_change():
    week = _week(_read(datetime(2026, 11, 26, tzinfo=UTC)))
    before = week["previous"]
    assert (before["from"], before["to"]) == (
        "2026-11-21T06:00:00+00:00",
        "2026-11-28T06:00:00+00:00",
    )
    assert before["partial"] is True
    assert before["covered"] == [
        {"from": "2026-11-26T00:00:00+00:00", "to": "2026-11-28T06:00:00+00:00"}
    ]
    assert before["kpis"]["calls"] == 25  # the calls kept are still counted, and said partial
    assert all(change is None for change in week["changes"].values())
    assert week["partial"] is False


def test_a_span_before_wholly_read_gives_its_change_as_before():
    week = _week(_read(datetime(2026, 11, 1, tzinfo=UTC)))
    assert (week["previous"]["partial"], week["partial"]) == (False, False)
    assert week["changes"]["finished"] == 100 and week["changes"]["hungUpBefore"] == -100


def test_a_gap_inside_the_span_before_leaves_it_partial_with_the_two_parts_read():
    gap = {"from": "2026-11-22T00:00:00+00:00", "to": "2026-11-23T00:00:00+00:00"}
    week = _week(_read(datetime(2026, 11, 1, tzinfo=UTC), gaps=[gap]))
    assert week["previous"]["partial"] is True
    assert week["previous"]["covered"] == [
        {"from": "2026-11-21T06:00:00+00:00", "to": "2026-11-22T00:00:00+00:00"},
        {"from": "2026-11-23T00:00:00+00:00", "to": "2026-11-28T06:00:00+00:00"},
    ]
    assert all(change is None for change in week["changes"].values())


def test_a_cut_read_leaves_the_window_itself_partial_and_gives_no_change():
    cut = _read(datetime(2026, 11, 1, tzinfo=UTC), to=datetime(2026, 12, 5, 5, 0, tzinfo=UTC))
    week = _week(cut)
    assert (week["partial"], week["previous"]["partial"]) == (True, False)
    assert week["covered"] == [
        {"from": "2026-11-28T06:00:00+00:00", "to": "2026-12-05T05:00:00+00:00"}
    ]
    assert all(change is None for change in week["changes"].values())


def test_with_what_was_read_not_known_no_span_is_claimed_as_read():
    out = monitor_analytics.analytics(_review_calls(), TAKEN.isoformat(), {})
    for window in out["windows"]:
        assert (window["partial"], window["covered"]) == (True, [])
    assert all(change is None for change in out["windows"][1]["changes"].values())


def test_a_live_snapshot_clips_its_spans_to_the_lanes_start_its_gaps_and_its_read_state():
    gap = {"from": "2026-11-20T00:00:00+00:00", "to": "2026-11-21T00:00:00+00:00"}
    snap = monitor.snapshot_live(
        _project(),
        LANE,
        _calls(_line(session="a", at=datetime(2026, 11, 25, 9, tzinfo=UTC))),
        taken_at="2026-11-25T10:30:00+00:00",
        reads=READS,
        window={
            "from": "2026-11-25T09:30:00+00:00",
            "to": "2026-11-25T10:30:00+00:00",
            "gap": None,
        },
        state={"to": "2026-11-25T10:30:00+00:00", "gaps": [gap]},
    )
    day, week, _ = snap["analytics"]["windows"]
    assert (day["partial"], day["previous"]["partial"]) == (False, False)
    # the week began before the lane's start (19 November) and holds the gap; the week before it
    # ended before the lane began: nothing of it was read
    assert (week["partial"], week["previous"]["partial"]) == (True, True)
    assert week["covered"] == [
        {"from": LANE.since, "to": "2026-11-20T00:00:00+00:00"},
        {"from": "2026-11-21T00:00:00+00:00", "to": "2026-11-25T10:30:00+00:00"},
    ]
    assert week["previous"]["covered"] == []
