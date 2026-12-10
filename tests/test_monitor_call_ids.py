"""A kept call's ids are ids: `sessionId` and `conversationId` are the two values a kept line
holds unchecked by a code list, so each is kept only when it looks like an id Genesys gives
(letters, digits and hyphens, at most 64 characters). A call whose id is anything else is not
kept, neither when read from Genesys nor when a kept line (a file someone edited) is read again,
and the snapshot's notes count it."""

import pytest

from test_monitor_calls import LANE, METRICS, _raw_call
from test_monitor_limits import _every, _kept_ids, _monitor, _TimedOrg
from test_monitor_live import LINE_FLOW, _project
from test_monitor_voice import LANE as NUMBER_LANE
from test_monitor_voice import READS, TAKEN, WINDOW, _calls, _kept
from testing_harness import monitor, monitor_calls, monitor_codes

GOOD = ("2dcb86a2-934f-5048-80a9-de29b0107434", "s-1", "a", "A" * 64)
BAD = (
    "",
    "A" * 65,
    "Jane Doe",
    "jane.doe@example.com",
    "call_1",
    "../etc/passwd",
    "<b>x</b>",
    "a\nb",
    4155550123,
    None,
    ["s-1"],
)


@pytest.mark.parametrize("value", GOOD)
def test_an_id_genesys_gives_is_kept(value):
    assert monitor_codes.ident(value) == value


@pytest.mark.parametrize("value", BAD)
def test_anything_else_is_no_id(value):
    assert monitor_codes.ident(value) is None


@pytest.mark.parametrize("field", ["sessionId", "conversationId"])
def test_a_call_read_with_an_id_that_is_no_id_is_not_kept_and_is_counted(field):
    good = _raw_call()
    bad = {**_raw_call(session="s-2", conversation="c-2"), field: "Jane Doe"}
    raw = {"calls": [good, bad]}
    lines = monitor_calls.call_lines(raw, METRICS, lane=LANE)
    assert [line["sessionId"] for line in lines] == ["s-1"]
    assert monitor_calls.refused_ids(raw) == 1


def test_a_call_still_waiting_is_not_counted_as_refused():
    """A text session (no conversation) and a call not yet ended wait, as before: not refused."""
    raw = {"calls": [{**_raw_call(), "conversationId": None}, {**_raw_call(), "ended": None}]}
    assert monitor_calls.refused_ids(raw) == 0


def _snap(kept, window=WINDOW):
    return monitor.snapshot_live(
        _project(),
        NUMBER_LANE,
        kept,
        taken_at=TAKEN.isoformat(),
        reads=READS,
        window=window,
    )


def test_a_kept_line_whose_id_is_no_id_is_left_out_and_the_snapshot_notes_say_so():
    kept = _calls(_kept("a"), _kept("b"))
    kept[1] = {**kept[1], "conversationId": "Jane Doe"}
    snap = _snap(kept)
    assert snap["window"]["calls"] == 1
    assert [row["sessionId"] for row in snap["details"]["calls"]] == ["a"]
    assert snap["window"]["refusedIds"] == 1
    assert monitor.REFUSED_IDS_SAID.format(n="1 call") in snap["window"]["notes"]
    assert "Jane Doe" not in str(snap)


def test_the_calls_a_read_refused_are_counted_with_the_kept_lines_refused():
    kept = _calls(_kept("a"), _kept("b"))
    kept[1] = {**kept[1], "sessionId": "b c"}
    snap = _snap(kept, window={**WINDOW, "refusedIds": 2})
    assert snap["window"]["refusedIds"] == 3
    said = monitor.REFUSED_IDS_SAID.format(n="3 calls")
    assert said in snap["window"]["notes"]
    assert not any("not kept" in note for note in _snap(_calls(_kept("a")))["window"]["notes"])


def test_monitor_keeps_no_call_whose_id_is_no_id_and_its_snapshot_counts_it(tmp_path, monkeypatch):
    calls = _every(30, 3, start="2026-11-26T08:00:00+00:00")
    calls[1] = {**calls[1], "conversationId": "Jane Doe"}
    snap = _monitor(tmp_path, monkeypatch, _TimedOrg({LINE_FLOW: calls}))
    assert _kept_ids(tmp_path) == sorted([calls[0]["sessionId"], calls[2]["sessionId"]])
    assert snap["window"]["refusedIds"] == 1
    assert monitor.REFUSED_IDS_SAID.format(n="1 call") in snap["window"]["notes"]
    assert "Jane Doe" not in (tmp_path / "monitor.json").read_text()
