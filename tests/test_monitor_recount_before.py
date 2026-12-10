"""The second count of what a snapshot takes from the one before it: each reading's change since the
snapshot before and the Snapshots row, worked out by monitor_recount_rows from the snapshot
monitor.json held before this one was written (the first count's `previous`) and the second count's
own readings, and compared with the snapshot."""

import copy
import json
from dataclasses import replace

import pytest

from test_monitor_calls import _raw_call
from test_monitor_live import _project
from test_monitor_recount import _real, _snap, _tripled
from test_monitor_voice import READS, _FakeOrg, _file
from test_monitor_voice import _setup as _monitor_setup
from testing_harness import cli, monitor, monitor_recount, monitor_recount_rows

SNAP = {"lane": "test-line", "org": "test", "rules": 5, "window": {}}
SINCE = {"at": "2026-12-04T09:00:00+00:00", "milestone": "on request"}
NOW = {
    "percent": 96,
    "response": {"valueMs": 1041, "source": "voice", "basis": "slowest"},
    "faults": (0, 23),
}


def _before(**readings):
    """A snapshot before, as monitor.json held it: 18 of 20 contained, a slowest turn of 1 s on a
    call, 1 call of 20 with a fault."""
    held = {
        "outcome": {"kind": "contained", "value": 90, "count": 18, "of": 20},
        "response": {"valueMs": 1000, "source": "voice", "basis": "slowest"},
        "faults": {"calls": 1, "of": 20},
    }
    return {
        **SNAP,
        "version": 1,
        "milestone": "on request",
        "takenAt": SINCE["at"],
        "status": {"word": "Healthy"},
        "readings": {**held, **readings},
    }


def _after(lane, kept, taken, before):
    """The first count's snapshot taken after `before`, as `monitor` takes it."""
    return monitor.snapshot_live(
        _project(),
        lane,
        kept,
        taken_at=taken,
        reads=READS,
        window={"from": lane.since, "to": taken, "gap": None},
        previous=before,
    )


def _agrees(snap, kept, before):
    told = monitor_recount.recount(snap, kept, before)
    assert told["differs"] == [], told["differs"]
    return told


def test_each_readings_change_is_counted_against_the_snapshot_before():
    assert monitor_recount_rows.change_since(SNAP, _before(), NOW) == {
        "outcome": [6, SINCE],
        "response": [41, SINCE],
        "faults": [-1, SINCE],
    }


def test_no_change_is_counted_where_the_two_snapshots_cannot_be_compared():
    change = monitor_recount_rows.change_since
    assert change(SNAP, None, NOW) == {}
    few = {"kind": "contained", "value": 89, "count": 8, "of": 9}  # under 20 calls before
    assert set(change(SNAP, _before(outcome=few), NOW)) == {"response", "faults"}
    assert set(change(SNAP, _before(), {**NOW, "percent": None})) == {"response", "faults"}
    p90 = {"valueMs": 1000, "source": "voice", "basis": "p90"}
    assert set(change(SNAP, _before(response=p90), NOW)) == {"outcome", "faults"}
    chat = {"valueMs": 1000, "source": "chat", "basis": "slowest"}
    assert set(change(SNAP, _before(response=chat), NOW)) == {"outcome", "faults"}
    unread = {"calls": 0, "of": 0}
    assert set(change(SNAP, _before(faults=unread), NOW)) == {"outcome", "response"}
    assert set(change(SNAP, _before(), {**NOW, "faults": (0, 0)})) == {"outcome", "response"}
    for other in ({"lane": "production"}, {"org": "other"}, {"rules": 4}):
        assert change(SNAP, {**_before(), **other}, NOW) == {}


def test_a_file_that_is_no_snapshot_is_no_snapshot_before():
    earlier = monitor_recount_rows.earlier
    assert earlier(_before()) == _before()
    assert earlier({**_before(), "version": 2}) is None
    assert earlier({**_before(), "status": {"word": None}}) is None
    assert earlier({k: v for k, v in _before().items() if k != "milestone"}) is None
    assert earlier(_before(faults={"of": 20})) is None
    assert earlier(["not", "a", "snapshot"]) is None


@pytest.mark.parametrize(
    "earlier_of",
    [
        lambda lane, kept, taken: _snap(lane, kept, taken),
        lambda lane, kept, taken: _snap(lane, kept[:5], taken),
        lambda lane, kept, taken: _snap(lane, _tripled(kept), taken),
        lambda lane, kept, taken: _snap(replace(lane, kind="production"), kept, taken),
        lambda lane, kept, taken: {**_snap(lane, kept, taken), "rules": 4},
        lambda lane, kept, taken: None,
    ],
    ids=[
        "the same calls",
        "5 calls before",
        "over 20 timed turns before",
        "another lane before",
        "other rules before",
        "no snapshot before",
    ],
)
def test_each_change_agrees_with_the_first_counts(earlier_of):
    lane, kept, taken = _real()
    before = earlier_of(lane, kept, taken)
    snap = _after(lane, kept[2:], taken, before)
    told = _agrees(snap, kept[2:], before)
    assert "the change since the snapshot before" not in told["notCounted"]


@pytest.fixture(scope="module")
def changed():
    lane, kept, taken = _real()
    before = _snap(lane, kept[:20], taken)
    return _after(lane, kept, taken, before), kept, before


CHANGE_CHANGES = [
    (("outcome", "change"), lambda v: v + 1, "Contained: the change since"),
    (("response", "change"), lambda v: v + 1, "Response time: the change since"),
    (("faults", "since"), lambda v: {**v, "at": "2026-12-01T00:00:00+00:00"}, "Calls with a fault"),
]


@pytest.mark.parametrize(
    ("path", "change", "where"), CHANGE_CHANGES, ids=[c[2] for c in CHANGE_CHANGES]
)
def test_a_change_altered_in_the_snapshot_is_caught_and_named(changed, path, change, where):
    snap, kept, before = changed
    out = copy.deepcopy(snap)
    reading = out["readings"][path[0]]
    reading[path[1]] = change(reading[path[1]])
    named = [d["where"] for d in monitor_recount.recount(out, kept, before)["differs"]]
    assert any(w.startswith(where) for w in named), named


def test_a_change_the_snapshot_left_out_is_caught(changed):
    snap, kept, before = changed
    out = copy.deepcopy(snap)
    del out["readings"]["response"]["change"]
    (row,) = monitor_recount.recount(out, kept, before)["differs"]
    assert row["where"] == "Response time: the change since the snapshot before (change, since)"


def test_the_monitor_command_counts_the_change_from_the_snapshot_monitor_json_held(
    tmp_path, monkeypatch
):
    _monitor_setup(monkeypatch, _FakeOrg([_raw_call()]))
    path = _file(tmp_path, _project())
    assert cli.main([str(path), "monitor"]) == 0
    first = json.loads((tmp_path / "monitor.json").read_text())
    assert cli.main([str(path), "monitor"]) == 0
    second = json.loads((tmp_path / "monitor.json").read_text())
    assert second["readings"]["faults"]["since"]["at"] == first["takenAt"]
    told = second["recount"]
    assert (
        told["differs"] == [] and "the change since the snapshot before" not in told["notCounted"]
    )


# The Snapshots row: one row per earlier snapshot, the newest 50
HEADLINE = {
    "takenAt": SINCE["at"],
    "rules": 5,
    "lane": "test-line",
    "org": "test",
    "milestone": "on request",
    "status": "Healthy",
    "outcome": {"kind": "contained", "value": 90, "count": 18, "of": 20},
    "responseMs": 1000,
    "basis": "slowest",
    "source": "voice",
    "faults": 1,
}


def test_the_snapshots_row_is_the_rows_the_snapshot_before_kept_and_its_own_headline():
    rows = monitor_recount_rows.snapshots_before
    assert rows(SNAP, None) == []
    assert rows(SNAP, _before()) == [HEADLINE]
    older = [{**HEADLINE, "takenAt": f"2026-11-{d:02d}T09:00:00+00:00"} for d in range(1, 31)]
    full = older + older[:20]  # 50 rows kept: the oldest goes
    assert rows(SNAP, {**_before(), "history": full}) == [*full[1:], HEADLINE]
    assert rows({**SNAP, "lane": "production"}, _before())[-1]["lane"] == "test-line"


def test_a_headline_says_no_percent_under_20_calls_and_an_older_snapshots_p90():
    few = {"kind": "contained", "value": 89, "count": 8, "of": 9}
    (row,) = monitor_recount_rows.snapshots_before(SNAP, _before(outcome=few))
    assert row["outcome"] == {"kind": "contained", "value": None, "count": 8, "of": 9}
    old = {k: v for k, v in _before().items() if k != "rules"}
    old["readings"] = {**old["readings"], "response": {"p90Ms": 2100, "source": "preview"}}
    (row,) = monitor_recount_rows.snapshots_before(SNAP, old)
    assert (row["rules"], row["responseMs"], row["basis"]) == (1, 2100, "p90")


@pytest.mark.parametrize(
    "earlier_of",
    [
        lambda lane, kept, taken: _snap(lane, kept, taken),
        lambda lane, kept, taken: _snap(lane, kept[:5], taken),
        lambda lane, kept, taken: _snap(replace(lane, kind="production"), kept, taken),
        lambda lane, kept, taken: {**_snap(lane, kept, taken), "rules": 4},
        lambda lane, kept, taken: _after(lane, kept, taken, _snap(lane, kept[3:], taken)),
        lambda lane, kept, taken: {
            **_snap(lane, kept, taken),
            "history": [monitor.headline(_snap(lane, kept[i:], taken)) for i in range(50)],
        },
        lambda lane, kept, taken: None,
    ],
    ids=[
        "one snapshot before",
        "5 calls before",
        "another lane before",
        "other rules before",
        "two snapshots before",
        "50 rows kept before",
        "no snapshot before",
    ],
)
def test_the_snapshots_row_agrees_with_the_first_counts(earlier_of):
    lane, kept, taken = _real()
    before = earlier_of(lane, kept, taken)
    snap = _after(lane, kept[1:], taken, before)
    told = _agrees(snap, kept[1:], before)
    assert "the Snapshots row" not in told["notCounted"]


@pytest.fixture(scope="module")
def chained():
    lane, kept, taken = _real()
    before = _after(lane, kept[2:], taken, _snap(lane, kept[4:], taken))
    return _after(lane, kept, taken, before), kept, before


HISTORY_CHANGES = [
    ((-1, "status"), lambda v: "Act", "Snapshots: the snapshot before"),
    ((-1, "outcome"), lambda v: {**v, "count": v["count"] + 1}, "Snapshots: the snapshot before"),
    ((-1, "responseMs"), lambda v: v + 1, "Snapshots: the snapshot before"),
    ((0, "faults"), lambda v: v + 1, "Snapshots: the earlier rows"),
]


@pytest.mark.parametrize(
    ("path", "change", "where"),
    HISTORY_CHANGES,
    ids=[f"{p[0]} {p[1]}" for p, _, _ in HISTORY_CHANGES],
)
def test_a_snapshots_row_altered_in_the_snapshot_is_caught_and_named(chained, path, change, where):
    snap, kept, before = chained
    out = copy.deepcopy(snap)
    row = out["history"][path[0]]
    row[path[1]] = change(row[path[1]])
    named = [d["where"] for d in monitor_recount.recount(out, kept, before)["differs"]]
    assert any(w.startswith(where) for w in named), named


def test_a_snapshots_row_that_lost_a_row_is_caught(chained):
    snap, kept, before = chained
    told = monitor_recount.recount({**snap, "history": snap["history"][1:]}, kept, before)
    named = [d["where"] for d in told["differs"]]
    assert "Snapshots: the rows" in named


def test_the_monitor_command_counts_the_snapshots_row_from_the_snapshot_monitor_json_held(
    tmp_path, monkeypatch
):
    _monitor_setup(monkeypatch, _FakeOrg([_raw_call()]))
    path = _file(tmp_path, _project())
    for _ in range(3):
        assert cli.main([str(path), "monitor"]) == 0
    snap = json.loads((tmp_path / "monitor.json").read_text())
    assert len(snap["history"]) == 2
    assert (
        snap["recount"]["differs"] == []
        and "the Snapshots row" not in snap["recount"]["notCounted"]
    )
