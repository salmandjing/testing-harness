"""Every snapshot counted twice: `monitor`, and so each `monitor --watch` round and Refresh, adds
the second count under the snapshot's `recount` key before writing it, and the command says it in
one line. Advisory: a count that differs changes no reading and no status."""

import json

from test_monitor_calls import _raw_call
from test_monitor_live import _project
from test_monitor_voice import REAL_WRITE, _FakeOrg, _file
from test_monitor_voice import _setup as _monitor_setup
from testing_harness import cli, monitor, monitor_counted


def _snapshot(folder):
    return json.loads((folder / "monitor.json").read_text())


def test_the_monitor_command_counts_a_lane_twice_and_says_the_counts_agree(
    tmp_path, monkeypatch, capsys
):
    _monitor_setup(monkeypatch, _FakeOrg([_raw_call()]))
    path = _file(tmp_path, _project())
    assert cli.main([str(path), "monitor"]) == 0
    told = _snapshot(tmp_path)["recount"]
    assert told["differs"] == [] and told["agreed"] == told["checked"] > 0
    assert f"\n  counted twice: {told['checked']} numbers agree\n" in capsys.readouterr().out


def test_a_second_count_that_differs_is_said_on_the_line_and_changes_no_status(
    tmp_path, monkeypatch, capsys
):
    real = monitor.snapshot_live

    def miscounted(*args, **kwargs):
        snap = real(*args, **kwargs)
        out = snap["readings"]["outcome"]
        return {**snap, "readings": {**snap["readings"], "outcome": {**out, "count": 7}}}

    _monitor_setup(monkeypatch, _FakeOrg([_raw_call()]))
    monkeypatch.setattr(monitor, "write", REAL_WRITE)  # this test makes the counts differ
    path = _file(tmp_path, _project())
    assert cli.main([str(path), "monitor"]) == 0
    honest = _snapshot(tmp_path)["status"]
    monkeypatch.setattr(monitor, "snapshot_live", miscounted)
    assert cli.main([str(path), "monitor"]) == 0
    snap = _snapshot(tmp_path)
    (row,) = snap["recount"]["differs"]
    assert row == {"where": "Contained", "page": "7 of 1", "recount": "1 of 1"}
    said = "  SECOND COUNT DIFFERS on 1 number: Contained (page 7 of 1, second count 1 of 1)"
    assert said in capsys.readouterr().out
    assert snap["status"]["word"] == honest["word"]


def test_the_line_names_the_first_two_numbers_that_differ_and_counts_them_all():
    rows = [
        {"where": "7 days: finished with the AVA", "page": "13 of 19", "recount": "12 of 19"},
        {"where": "Response time: median (ms)", "page": 951, "recount": 950},
        {"where": "Turn times: timed turns", "page": 8, "recount": 9},
    ]
    snap = {"recount": {"checked": 90, "agreed": 87, "differs": rows}}
    assert monitor_counted.line(snap) == (
        "  SECOND COUNT DIFFERS on 3 numbers: 7 days: finished with the AVA (page 13 of 19,"
        " second count 12 of 19); Response time: median (ms) (page 951, second count 950)"
    )
    agreed = {"recount": {"checked": 87, "agreed": 87, "differs": []}}
    assert monitor_counted.line(agreed) == "  counted twice: 87 numbers agree"
    assert monitor_counted.line({"lane": "test-line"}) is None  # a snapshot with no second count


def test_a_snapshot_under_other_rules_carries_no_second_count(tmp_path):
    snap = {"lane": "test-line", "org": "test", "rules": monitor.RULES - 1, "recount": {"old": 1}}
    assert "recount" not in monitor_counted.counted(tmp_path, snap)
    assert "recount" not in monitor_counted.counted(tmp_path, {**snap, "lane": "another"})
