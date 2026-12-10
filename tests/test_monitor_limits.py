"""What a read can leave out, and how the Monitor never loses a call without saying so: a busy
window read in shorter spans, a span still cut at the floor named as a gap, the reads' cap, and
each flow read from its own point."""

import json
from dataclasses import replace as _replace
from datetime import timedelta

from test_monitor_calls import _raw_call
from test_monitor_live import LINE_FLOW, ORG_ID, _bare, _project, _target
from test_monitor_voice import _CLOCK, _file, _setup
from test_monitor_voice import LANE as _LANE
from testing_harness import cli, monitor_calls, monitor_reads, monitor_target
from testing_harness.monitor_lane import aware

T1 = "2026-11-26T12:00:00+00:00"


class _TimedOrg:
    """An org that answers deterministically: a flow's calls by their start (since <= started <
    until), at most `page` a read and then `truncated`, as the read's page limit does (made
    small here); every read it was asked is kept in `asked`."""

    def __init__(self, calls, page=1000, org_id=ORG_ID):
        self.calls, self.page, self.org_id = calls, page, org_id
        self.asked, self.tools = [], []

    def __call__(self, tool, args):
        self.tools.append(tool)
        if tool == "whoami":
            return {"orgId": self.org_id, "orgName": "Acme", "habitat": "mypurecloud.com"}
        if tool == "list_bot_flow_calls":
            self.asked.append((args["botFlowId"], args["since"], args["until"]))
            since, until = aware(args["since"]), aware(args["until"])
            found = [
                c
                for c in self.calls.get(args["botFlowId"], [])
                if since <= aware(c["started"]) < until
            ]
            return {"calls": found[: self.page], "truncated": len(found) > self.page}
        if tool == "get_ava_window_metrics":
            every = [c for calls in self.calls.values() for c in calls]
            held = {"turns": 2, "exits": [], "guardrails": []}
            return {"sessions": {c["sessionId"]: held for c in every}}
        if tool == "get_genesys_status":
            return {"region": args["region"], "unread": "no region"}
        if tool == "get_limits":
            return {"limits": []}
        if tool == "get_ava_turn_peak":
            return {"busiestMinute": None, "busiestDay": None}
        raise AssertionError(f"monitor called {tool}")


def _call(session, started):
    """A finished call that began at `started` (an ISO time) and ran 90 seconds."""
    began = aware(started)
    ended = (began + timedelta(seconds=90)).isoformat()
    return {**_raw_call(session, "c-" + session), "started": began.isoformat(), "ended": ended}


def _every(minutes, count, start="2026-11-26T08:00:00+00:00", prefix="s"):
    """`count` calls, one every `minutes` from `start`."""
    first = aware(start)
    return [
        _call(f"{prefix}{i:03d}", (first + timedelta(minutes=minutes * i)).isoformat())
        for i in range(count)
    ]


def _monitor(tmp_path, monkeypatch, org, now=T1, project=None):
    """One `monitor` against `org` at `now`; the snapshot written. `project` is the project to
    take it of (the one in `tmp_path`, else one with one target, when none is given)."""
    path = tmp_path / "project.json"
    if project is not None or not path.exists():
        _file(tmp_path, project or _project())
    _setup(monkeypatch, org, now)
    assert cli.main([str(path), "monitor"]) == 0
    return json.loads((tmp_path / "monitor.json").read_text())


def _since(at):
    """A project whose Monitor target begins at `at`: a short first window."""
    return _target(
        _bare(), "orders", "8b199781-58db-57e8-aeb7-6e5d579dd2a1", [LINE_FLOW], since=at, at=at
    )


def _lane(project):
    return monitor_target.lane_of(project, "test")


def _kept_ids(folder):
    return sorted(c["sessionId"] for c in monitor_calls.read(folder))


def _state(folder):
    return json.loads(monitor_calls.state_path(folder).read_text())["test-line:test"]


# ---- a read cut at the page limit never keeps its start ----


def test_a_busy_window_is_read_in_shorter_spans_and_every_call_is_kept(tmp_path, monkeypatch):
    calls = _every(10, 12)
    snap = _monitor(tmp_path, monkeypatch, _TimedOrg({LINE_FLOW: calls}, page=4))
    assert _kept_ids(tmp_path) == sorted(c["sessionId"] for c in calls)
    assert _state(tmp_path)["to"] == T1  # the read moved on to the end of the last span
    assert snap["window"]["cut"] is False and snap["status"]["word"] != "Watch"


def test_reading_a_window_in_spans_keeps_the_same_calls_as_reading_it_whole(tmp_path, monkeypatch):
    calls = [*_every(10, 12), *_every(240, 9, start="2026-11-24T01:00:00+00:00", prefix="e")]
    whole, spans = tmp_path / "whole", tmp_path / "spans"
    whole.mkdir(), spans.mkdir()
    one = _TimedOrg({LINE_FLOW: calls})
    _monitor(whole, monkeypatch, one)
    cut = _TimedOrg({LINE_FLOW: calls}, page=4)
    _monitor(spans, monkeypatch, cut)
    assert len(one.asked) == 1 and len(cut.asked) > 1
    assert monitor_calls.read(spans) == monitor_calls.read(whole)
    assert len(monitor_calls.read(whole)) == len(calls)
    assert _state(spans)["to"] == _state(whole)["to"] == T1


def test_the_spans_of_one_read_follow_each_other_with_no_hole(tmp_path, monkeypatch):
    org = _TimedOrg({LINE_FLOW: _every(10, 12)}, page=4)
    _monitor(tmp_path, monkeypatch, org)
    reached = aware(org.asked[0][1])
    for _, since, until in org.asked:
        assert aware(since) <= reached  # each span starts where the read had reached, or before
        reached = max(reached, aware(until))
    assert reached == aware(T1)


def test_a_span_still_cut_at_the_floor_is_a_gap_named_and_the_read_moves_past_it(
    tmp_path, monkeypatch
):
    burst = _every(1, 6, start="2026-11-26T09:00:00+00:00", prefix="b")
    later = _every(30, 3, start="2026-11-26T10:30:00+00:00", prefix="l")
    org = _TimedOrg({LINE_FLOW: [*burst, *later]}, page=3)
    snap = _monitor(tmp_path, monkeypatch, org, project=_since("2026-11-26T06:00:00Z"))
    kept = _kept_ids(tmp_path)
    assert all(c["sessionId"] in kept for c in later)  # the read went on past the burst
    assert sum(c["sessionId"] in kept for c in burst) >= 3  # what the cut read gave is kept
    (gap,) = [g for g in _state(tmp_path)["gaps"] if g.get("why")]
    assert aware(gap["from"]) <= aware(burst[0]["started"]) < aware(gap["to"])
    assert aware(gap["to"]) - aware(gap["from"]) <= monitor_reads.FLOOR
    assert _state(tmp_path)["to"] == T1
    said = monitor_reads.page_gap_said(gap)
    assert said.startswith("Calls from 26 Nov 2026 ") and "were not all read" in said
    assert said in snap["window"]["notes"] and said in snap["status"]["why"]
    assert snap["status"]["word"] == "Watch" and snap["window"]["cut"] is True
    assert gap not in snap["window"]["gaps"]  # the page's gap line is for what Genesys dropped


def test_a_floor_gap_found_before_stays_named_but_no_longer_sets_the_status(tmp_path, monkeypatch):
    burst = _every(1, 6, start="2026-11-26T09:00:00+00:00", prefix="b")
    org = _TimedOrg({LINE_FLOW: burst}, page=3)
    first = _monitor(tmp_path, monkeypatch, org, project=_since("2026-11-26T06:00:00Z"))
    _CLOCK["now"] = "2026-11-26T16:00:00+00:00"
    assert cli.main([str(tmp_path / "project.json"), "monitor"]) == 0
    later = json.loads((tmp_path / "monitor.json").read_text())
    (said,) = [n for n in first["window"]["notes"] if "were not all read" in n]
    assert said in later["window"]["notes"] and said not in later["status"]["why"]
    assert later["window"]["cut"] is False


def test_the_reads_of_a_flow_stop_at_the_cap_say_so_and_the_next_snapshot_goes_on(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(monitor_reads, "SPANS", 8)
    calls = _every(20, 30, start="2026-11-26T00:00:00+00:00")
    org = _TimedOrg({LINE_FLOW: calls}, page=1)
    snap = _monitor(tmp_path, monkeypatch, org, project=_since("2026-11-26T00:00:00Z"))
    assert len(org.asked) == 8
    left = _state(tmp_path)["to"]
    assert left is not None and aware(left) < aware(T1)
    (said,) = [n for n in snap["window"]["notes"] if "the next snapshot" in n]
    assert said.startswith("The read stopped after 8 reads of a flow; calls from ")
    assert snap["status"]["word"] == "Watch" and said in snap["status"]["why"]
    points = [aware(left)]
    for step in range(1, 40):  # later snapshots go on from where each stopped, never back
        _CLOCK["now"] = (aware(T1) + timedelta(minutes=10 * step)).isoformat()
        assert cli.main([str(tmp_path / "project.json"), "monitor"]) == 0
        points.append(aware(_state(tmp_path)["to"]))
        if not json.loads((tmp_path / "monitor.json").read_text())["window"]["cut"]:
            break
    assert points == sorted(points) and points[-1] == aware(_CLOCK["now"])
    assert _kept_ids(tmp_path) == sorted(c["sessionId"] for c in calls)
    assert not [g for g in _state(tmp_path)["gaps"] if g.get("why")]


def test_the_floor_and_the_cap_let_a_ten_day_window_reach_the_floor_in_one_snapshot():
    """Halving a 10-day window to the floor takes 10 cuts: the cap leaves room to go on."""
    spans, size = 1, monitor_calls.RETENTION
    while size > monitor_reads.FLOOR:
        size, spans = size / 2, spans + 1
    assert spans < monitor_reads.SPANS


def test_a_window_read_with_every_span_cut_still_ends_and_names_its_gaps(tmp_path, monkeypatch):
    calls = _every(1, 400, start="2026-11-26T08:00:00+00:00")
    org = _TimedOrg({LINE_FLOW: calls}, page=1)
    snap = _monitor(tmp_path, monkeypatch, org)
    assert len(org.asked) == monitor_reads.SPANS
    floor = [(s, u) for _, s, u in org.asked if aware(u) - aware(s) <= monitor_reads.FLOOR]
    assert floor  # the reads went down to the floor and on past it
    gaps = [g for g in _state(tmp_path)["gaps"] if g.get("why")]
    assert gaps and aware(gaps[0]["from"]) <= aware("2026-11-26T08:01:00+00:00")
    assert aware("2026-11-26T08:00:00+00:00") < aware(_state(tmp_path)["to"])
    assert any("the next snapshot" in n for n in snap["window"]["notes"])
    # the spans cut side by side are one gap, said once
    assert len([n for n in snap["window"]["notes"] if "were not all read" in n]) == 1


def test_a_read_that_stopped_at_its_cap_goes_on_from_where_it_stopped():
    """The overlap is counted back from when the last read ran: a read that stopped well before
    then goes on from its point, and a state that does not say when its read ran starts an
    hour before its point."""
    since, now, ran = "2026-11-19T04:17:16+00:00", aware(T1), "2026-11-26T11:00:00+00:00"
    stopped = monitor_calls.read_window(since, "2026-11-26T06:00:00+00:00", now, last_read=ran)
    assert stopped["from"] == "2026-11-26T06:00:00+00:00"
    late = monitor_calls.read_window(since, "2026-11-26T10:30:00+00:00", now, last_read=ran)
    assert late["from"] == "2026-11-26T10:00:00+00:00"  # an hour before the read ran
    older = monitor_calls.read_window(since, "2026-11-26T06:00:00+00:00", now)
    assert older["from"] == "2026-11-26T05:00:00+00:00"


# ---- each flow is read from its own point ----


def test_a_flow_left_out_of_the_target_is_read_from_its_own_point_when_it_is_back(
    tmp_path, monkeypatch
):
    before = _call("before", "2026-11-26T11:00:00+00:00")
    during = [_call("during-1", "2026-11-26T14:00:00+00:00")]
    during.append(_call("during-2", "2026-11-26T16:00:00+00:00"))
    org = _TimedOrg({LINE_FLOW: [before, *during], "flow-other": []})
    since = "2026-11-26T00:00:00Z"
    project = _since(since)
    _monitor(tmp_path, monkeypatch, org, project=project)
    # the target names another flow for a while: the first flow is not read, and keeps its point
    other = _target(
        project,
        "orders",
        "8b199781-58db-57e8-aeb7-6e5d579dd2a1",
        ["flow-other"],
        since=since,
        at="2026-11-26T17:00:00Z",
    )
    _monitor(tmp_path, monkeypatch, org, "2026-11-26T18:00:00+00:00", project=other)
    assert [flow for flow, _, _ in org.asked[1:]] == ["flow-other"]
    again = _target(
        other,
        "orders",
        "8b199781-58db-57e8-aeb7-6e5d579dd2a1",
        [LINE_FLOW],
        since=since,
        at="2026-11-26T23:00:00Z",
    )
    _monitor(tmp_path, monkeypatch, org, "2026-11-27T00:00:00+00:00", project=again)
    assert aware(org.asked[-1][1]) <= aware("2026-11-26T11:00:00+00:00")
    assert _kept_ids(tmp_path) == sorted(["before", "during-1", "during-2"])


def test_a_read_state_written_before_read_points_per_flow_reads_the_same_span_or_more(
    tmp_path, monkeypatch
):
    """The state file today's code wrote (one point a lane) is read as that point for every flow
    of the lane: the next snapshot reads from where it would have, never later, and the kept
    calls and gaps stay."""
    project = _since("2026-11-20T00:00:00Z")
    _file(tmp_path, project)
    point = "2026-11-26T09:00:00+00:00"
    gap = {"from": "2026-11-15T00:00:00+00:00", "to": "2026-11-16T00:00:00+00:00"}
    held = {"test-line:test": {"to": point, "gaps": [gap]}}
    (tmp_path / ".state").mkdir()
    monitor_calls.state_path(tmp_path).write_text(json.dumps(held, indent=2) + "\n")
    old = _call("old", "2026-11-26T08:00:00+00:00")
    (line,) = monitor_calls.call_lines({"calls": [old]}, {"sessions": {}}, lane=_lane(project))
    monitor_calls.write(tmp_path, [line])
    org = _TimedOrg({LINE_FLOW: [_call("new", "2026-11-26T11:30:00+00:00")]})
    _monitor(tmp_path, monkeypatch, org)
    today = monitor_calls.read_window(_lane(project).since, point, aware(T1))
    ((flow, since, until),) = org.asked
    assert flow == LINE_FLOW and aware(since) <= aware(today["from"]) and until == T1
    assert _kept_ids(tmp_path) == ["new", "old"]
    state = _state(tmp_path)
    assert state["gaps"] == [gap] and state["flows"][LINE_FLOW]["to"] == T1 == state["to"]


def test_every_flow_of_a_lane_reads_from_the_point_of_a_state_written_before():
    lane = _replace(_LANE, flows=("flow-a", "flow-b"))
    old = {"to": "2026-11-26T09:00:00+00:00", "gaps": []}
    _, windows = monitor_calls.windows(lane, old, aware(T1))
    assert {f: w["from"] for f, w in windows.items()} == {
        "flow-a": "2026-11-26T08:00:00+00:00",
        "flow-b": "2026-11-26T08:00:00+00:00",
    }


def test_a_flow_new_to_the_read_state_is_read_from_the_lanes_start():
    lane = _replace(_LANE, since="2026-11-25T00:00:00+00:00", flows=("flow-a", "flow-new"))
    point = {"to": "2026-11-26T09:00:00+00:00", "read": "2026-11-26T09:00:00+00:00"}
    state = {"to": point["to"], "gaps": [], "flows": {"flow-a": point}}
    _, windows = monitor_calls.windows(lane, state, aware(T1))
    assert windows["flow-a"]["from"] == "2026-11-26T08:00:00+00:00"
    assert windows["flow-new"]["from"] == "2026-11-25T00:00:00+00:00"


def test_a_flow_back_after_more_than_ten_days_names_what_fell_out(tmp_path, monkeypatch):
    project = _since("2026-11-01T00:00:00Z")
    _file(tmp_path, project)
    point = {"to": "2026-11-10T00:00:00+00:00", "read": "2026-11-10T00:00:00+00:00"}
    held = {"test-line:test": {"to": point["to"], "gaps": [], "flows": {LINE_FLOW: point}}}
    (tmp_path / ".state").mkdir()
    monitor_calls.state_path(tmp_path).write_text(json.dumps(held))
    snap = _monitor(tmp_path, monkeypatch, _TimedOrg({LINE_FLOW: []}))
    gap = {"from": "2026-11-10T00:00:00+00:00", "to": "2026-11-16T12:00:00+00:00"}
    assert snap["window"]["gaps"] == [gap] and _state(tmp_path)["gaps"] == [gap]


def test_a_flow_not_read_keeps_its_point_while_another_moves_on():
    state = {
        "to": "2026-11-26T09:00:00+00:00",
        "gaps": [],
        "flows": {
            "flow-a": {"to": "2026-11-26T09:00:00+00:00", "read": "2026-11-26T09:00:00+00:00"},
            "flow-b": {"to": "2026-11-26T07:00:00+00:00", "read": "2026-11-26T07:00:00+00:00"},
        },
    }
    lane = _replace(_LANE, flows=("flow-a",))
    _, windows = monitor_calls.windows(lane, state, aware(T1))
    read = {"flow-a": {"to": T1, "gaps": [], "left": None}}
    after = monitor_calls.after_read(state, windows, read, ran=T1)
    assert after["flows"]["flow-b"] == state["flows"]["flow-b"]
    assert after["flows"]["flow-a"] == {"to": T1, "read": T1}
    assert after["to"] == "2026-11-26T07:00:00+00:00"  # the earliest point, for an older reader
    assert state["flows"]["flow-a"]["to"] == "2026-11-26T09:00:00+00:00"  # the input unchanged
