"""One failed read never discards a whole round. A snapshot reads each flow in spans, hundreds
of reads on a busy lane; when a read fails part way (a 502 on one page), what was read whole
before the failure is kept, each flow's point moves only past that, and the snapshot says the read
stopped short in the words it has for a read that did not reach now. A round in which nothing
could be read stops the snapshot."""

import json
from datetime import timedelta

import pytest

from test_monitor_limits import T1, _call, _every, _since, _state, _TimedOrg
from test_monitor_live import LINE_FLOW
from test_monitor_voice import _CLOCK, _file, _setup
from testing_harness import cli, monitor_calls, monitor_reads
from testing_harness.harness.client import HarnessError
from testing_harness.monitor_lane import aware

FAILED = "the list_bot_flow_calls read failed (HarnessError)"
SINCE = "2026-11-26T06:00:00+00:00"


class _FailsOn(_TimedOrg):
    """A _TimedOrg whose list_bot_flow_calls reads fail at the reads numbered in `fail`, as a
    502 on one page fails the whole read of a span."""

    def __init__(self, calls, page, fail=()):
        super().__init__(calls, page=page)
        self.fail, self.reads = set(fail), 0

    def __call__(self, tool, args):
        if tool == "list_bot_flow_calls":
            self.reads += 1
            if self.reads in self.fail:
                raise HarnessError("list_bot_flow_calls: HTTP 502 Bad Gateway on page 37")
        return super().__call__(tool, args)


def _calls():
    """One call in the first hour and a half of the lane, then twelve from 08:00."""
    return [_call("early", "2026-11-26T06:30:00+00:00"), *_every(10, 12)]


def _window():
    return {"from": SINCE, "to": T1}


def test_a_read_that_fails_part_way_keeps_what_was_read_whole_before_it():
    """Reads: the window, cut; its first half, cut; its first quarter (06:00 to 07:30), whole;
    from 07:30, cut; then the fifth read fails."""
    org = _FailsOn({LINE_FLOW: _calls()}, page=4, fail={5})
    got = monitor_reads.read_flow(org, LINE_FLOW, _window())
    assert got["to"] == got["left"] == "2026-11-26T07:30:00+00:00"
    assert "early" in {c["sessionId"] for c in got["calls"]}
    assert isinstance(got["error"], HarnessError)


def test_a_flow_that_fails_leaves_the_others_read_and_the_reads_say_where_it_stopped(capsys):
    from dataclasses import replace

    from test_monitor_voice import LANE

    lane = replace(LANE, flows=(LINE_FLOW, "flow-two"), since=SINCE)
    calls = {LINE_FLOW: _calls(), "flow-two": [_call("two", "2026-11-26T09:00:00+00:00")]}
    org = _FailsOn(calls, page=4, fail={5})
    got = monitor_reads.read_calls(org, lane, _window(), {f: _window() for f in lane.flows})
    assert {"early", "two"} <= {c["sessionId"] for c in got["raw"]["calls"]}
    assert got["flows"]["flow-two"]["to"] == T1 and "failed" not in got["flows"]["flow-two"]
    assert got["flows"][LINE_FLOW]["failed"] == FAILED
    assert "error" not in got["flows"][LINE_FLOW]  # an exception is no part of a read's record
    (said,) = monitor_reads.unread(got["flows"])
    assert said == (
        f"The read stopped when {FAILED}; calls from 26 Nov 2026 07:30 UTC on are read by the "
        "next snapshot."
    )
    assert "HTTP 502" in capsys.readouterr().err  # the read's own words go to stderr alone


def test_a_round_in_which_nothing_could_be_read_stops_as_before():
    from test_monitor_voice import LANE

    org = _FailsOn({LINE_FLOW: _calls()}, page=4, fail={1})
    with pytest.raises(HarnessError):
        monitor_reads.read_calls(org, LANE, _window(), {LINE_FLOW: _window()})


def test_a_failed_read_again_keeps_the_round_that_reached_now(capsys):
    from test_monitor_voice import LANE

    window = {**_window(), "redo": {"from": "2026-11-26T05:00:00+00:00", "to": SINCE}}
    org = _FailsOn({LINE_FLOW: _every(30, 3, start="2026-11-26T10:00:00+00:00")}, page=50)
    org.fail = {2}  # the window is read whole in one read; the read again fails
    got = monitor_reads.read_calls(org, LANE, window, {LINE_FLOW: _window()})
    assert got["flows"][LINE_FLOW]["to"] == T1 and "failed" not in got["flows"][LINE_FLOW]
    assert len(got["raw"]["calls"]) == 3 and monitor_reads.unread(got["flows"]) == []
    assert "HTTP 502" in capsys.readouterr().err


def _monitor(tmp_path, monkeypatch, org, now=T1):
    _setup(monkeypatch, org, now)
    return cli.main([str(tmp_path / "project.json"), "monitor"])


def test_monitor_keeps_what_it_read_moves_on_only_past_it_and_the_next_round_goes_on(
    tmp_path, monkeypatch
):
    _file(tmp_path, _since(SINCE))
    org = _FailsOn({LINE_FLOW: _calls()}, page=4, fail={5})
    assert _monitor(tmp_path, monkeypatch, org) == 0
    kept = {c["sessionId"] for c in monitor_calls.read(tmp_path)}
    assert "early" in kept
    assert _state(tmp_path)["to"] == "2026-11-26T07:30:00+00:00"
    snap = json.loads((tmp_path / "monitor.json").read_text())
    assert snap["window"]["cut"] is True and snap["status"]["word"] == "Watch"
    said = f"The read stopped when {FAILED}; calls from 26 Nov 2026 07:30 UTC on"
    assert any(n.startswith(said) for n in snap["window"]["notes"])
    assert said in snap["status"]["why"]
    org.fail = set()  # the next round, the org answers every read
    later = (aware(T1) + timedelta(minutes=10)).isoformat()
    assert _monitor(tmp_path, monkeypatch, org, later) == 0
    assert _state(tmp_path)["to"] == later
    assert {c["sessionId"] for c in monitor_calls.read(tmp_path)} == {
        c["sessionId"] for c in _calls()
    }
    assert json.loads((tmp_path / "monitor.json").read_text())["window"]["cut"] is False
    assert _CLOCK["now"] == later
