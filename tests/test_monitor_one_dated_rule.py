"""One rule for which calls have a day: monitor_analytics.dated leaves out a call with no
readable start, or one that started after the snapshot; the tiles judge by the same rule, so a
call is never in the readings and out of every window."""

from test_monitor_call_ids import _snap
from test_monitor_voice import _calls, _kept


def test_a_call_after_the_snapshot_is_judged_by_no_tile_as_the_analytics_leave_it_out():
    """One rule for the tiles and the analytics (monitor_analytics.dated): a call with no start,
    or one after the snapshot, is in neither."""
    future = {**_kept("f"), "started": "2026-11-25T11:00:00.000Z"}  # after TAKEN, 10:30
    undated = {**_kept("u"), "started": None}
    snap = _snap(_calls(_kept("a"), future, undated))
    assert snap["window"]["judgedCalls"] == 1 and snap["window"]["undated"] == 2
    assert snap["readings"]["outcome"]["of"] == 1
    assert snap["analytics"]["undated"] == 2
    assert snap["analytics"]["windows"][2]["kpis"]["calls"] == 1
