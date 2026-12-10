"""The snapshot's shared rules, on kept calls: the one duration rule and the true median; a slow
turn in the status and the Response reading; a tool fault's words; each snapshot's headline in the
next one's history and the change since it; and monitor.json written whole."""

import pytest

from test_monitor_live import _project
from test_monitor_voice import ESCALATED, LANE, READS, TAKEN, WINDOW, _calls, _kept
from testing_harness import monitor, monitor_timing
from testing_harness.monitor_timing import duration, secs

OK = {"name": "Order status", "status": "Success", "latencyMs": 68}

SAID = {
    28: "28 ms",
    999: "999 ms",
    950.5: "951 ms",
    999.5: "1.0 s",
    1250: "1.3 s",
    37_276: "37.3 s",
    59_949: "59.9 s",
    59_950: "1 min 0 s",
    60_000: "1 min 0 s",
    90_000: "1 min 30 s",
    143_499: "2 min 23 s",
    143_500: "2 min 24 s",
    3_599_400: "59 min 59 s",
    3_599_600: "1 h 0 min",
    3_600_000: "1 h 0 min",
    3_720_000: "1 h 2 min",
    3_749_999: "1 h 2 min",
    3_750_000: "1 h 3 min",
    90_000_000: "25 h 0 min",
}


def _snap(kept, previous=None, lane=LANE, milestone="on request", taken=None):
    return monitor.snapshot_live(
        _project(),
        lane,
        _calls(*kept),
        taken_at=taken or TAKEN.isoformat(),
        reads=READS,
        window=WINDOW,
        previous=previous,
        milestone=milestone,
    )


def _lamp(snap, key):
    return next(lamp for lamp in snap["lamps"] if lamp["key"] == key)


def _quick(n, ms=900, tools=(OK,)):
    """`n` contained calls, each with one caller turn of `ms` that called these tools."""
    return [_kept(f"q{i}", ms=ms, tools=list(tools)) for i in range(n)]


# ---- one duration rule, a percentile that happened, the true median ----


def test_one_duration_rule_from_ms_to_hours_each_rounded_half_up_once():
    assert {ms: duration(ms) for ms in SAID} == SAID
    assert [secs(v) for v in (1250, 1050, 1150, 37276, 950.5)] == [
        "1.3 s",
        "1.1 s",
        "1.2 s",
        "37.3 s",
        "1.0 s",
    ]


def test_nearest_rank_is_always_a_value_that_happened():
    assert monitor_timing.nearest_rank([900, 1400, 900, 1400], 50) == 900
    assert monitor_timing.nearest_rank([900, 1400, 900, 1400], 90) == 1400
    assert monitor_timing.nearest_rank([5], 90) == 5


def test_the_response_reading_and_its_source_table_carry_the_true_median():
    kept = [_kept("a", ms=1400), _kept("b", ms=900), _kept("c", ms=1400), _kept("d", ms=900)]
    snap = _snap(kept)
    response = snap["readings"]["response"]
    assert response["medianMs"] == 1150 and "p50Ms" not in response
    assert response["p90Ms"] == 1400
    source = snap["details"]["response"]["sources"][0]
    assert source["medianMs"] == 1150 and source["method"] == "nearest rank"
    assert monitor_timing.median_ms([950, 951]) == 951  # 950.5 rounds half up


# ---- a slow turn in the status and the Response reading ----


def test_healthy_names_the_slowest_turn_when_one_went_over_its_limit():
    snap = _snap([*_quick(30), _kept("late", ms=7000)])
    assert snap["status"]["word"] == "Healthy"
    assert snap["status"]["why"] == (
        "100% (31 of 31) calls contained, and nothing failed in what was read. "
        "The slowest turn took 7.0 s on a call."
    )
    assert snap["readings"]["response"]["onTarget"] is True


def test_a_nine_second_turn_with_a_tool_stays_healthy():
    snap = _snap([*_quick(30), _kept("late", ms=9000)])
    assert snap["status"]["word"] == "Healthy"
    assert snap["status"]["why"].endswith("The slowest turn took 9.0 s on a call.")
    assert _lamp(snap, "slow-turns")["state"] == "clear"


def test_one_turn_over_ten_seconds_is_watch_however_rare():
    snap = _snap([*_quick(30), _kept("late", ms=37000)])
    response = snap["readings"]["response"]
    assert (response["p90Ms"], response["basis"], response["onTarget"]) == (900, "p90", False)
    assert (_lamp(snap, "slow-turns")["value"], _lamp(snap, "slow-turns")["state"]) == (
        "3% (1 of 31)",
        "lit",
    )
    assert snap["status"]["word"] == "Watch"
    assert snap["status"]["why"] == "One turn took 37.0 s on a call."
    assert snap["status"]["next"].startswith("Open Response time below")


def test_a_long_turn_and_a_slow_share_are_both_said_the_long_turn_first():
    late = [_kept(f"late{i}", ms=11000) for i in range(3)]
    why = _snap([*_quick(30), *late])["status"]["why"]
    assert why.startswith("3 turns took over 10 s on a call, the slowest 11.0 s.")
    assert "More than 5% of turns on a call were slow." in why


def test_a_tool_turn_within_its_six_seconds_is_on_target_in_the_tile_and_the_status():
    snap = _snap([_kept("a", ms=1400), _kept("b", ms=4500)])
    response = snap["readings"]["response"]
    assert response["valueMs"] == 4500 and response["onTarget"] is True
    assert snap["status"]["word"] == "Healthy"
    assert "On time: 2 turns timed on a call." in snap["status"]["why"]


def test_turns_over_their_limit_put_the_tile_off_target_only_from_20_turns():
    few = _snap([_kept("slow", ms=3500, tools=[]), *_quick(3)])
    assert few["readings"]["response"]["onTarget"] is True
    assert few["status"]["why"].endswith("The slowest turn took 3.5 s on a call.")
    slow = [_kept(f"s{i}", ms=3500, tools=[]) for i in range(2)]
    many = _snap([*slow, *_quick(18)])
    assert many["readings"]["response"]["onTarget"] is False  # 2 of 20 is 10%, over 5%
    assert "More than 5% of turns on a call were slow." in many["status"]["why"]


def test_a_p90_inside_the_limits_of_its_tool_turns_is_on_target():
    response = _snap(_quick(25, ms=4500))["readings"]["response"]
    assert (response["basis"], response["valueMs"], response["onTarget"]) == ("p90", 4500, True)


def test_the_status_never_speaks_for_turns_that_were_not_timed():
    why = _snap([_kept("a"), _kept("b", ms=None)])["status"]["why"]
    assert "On time: 1 turn timed on a call. 1 caller turn was not timed." in why


def test_with_no_turn_timed_the_response_reading_says_so_and_the_status_too():
    snap = _snap([_kept("a", ms=None)])
    assert snap["readings"]["response"]["unavailable"] == "no turn was timed"
    assert _lamp(snap, "slow-turns")["state"] == "unread"
    assert snap["status"]["why"].endswith("Turns were not timed.")
    assert "response not timed" in monitor.line(snap)


# ---- a tool fault's words ----


def test_a_tool_that_answered_after_the_timeout_is_said_to_have_timed_out_not_failed():
    late = {"name": "Order status", "status": "Success", "latencyMs": 61_000}
    snap = _snap([_kept("a", tools=[late]), _kept("b")])
    assert snap["status"]["why"].startswith("Order status timed out once (on a call).")
    assert (_lamp(snap, "tool-failures")["value"], snap["readings"]["faults"]["calls"]) == ("1", 1)


def test_a_tool_that_failed_once_and_timed_out_once_is_said_to_have_done_both():
    late = {"name": "Order status", "status": "Timeout", "latencyMs": 5000}
    failed = {"name": "Order status", "status": "Failure", "latencyMs": 900}
    why = _snap([_kept("a", tools=[late]), _kept("b", tools=[failed]), _kept("c")])["status"]["why"]
    assert why.startswith("Order status failed or timed out 2 times (on a call).")


# ---- the history, and the change since the snapshot before ----


def test_each_snapshot_keeps_the_one_before_as_a_headline_and_says_what_changed():
    first = _snap(_quick(20), milestone="the first")
    later = "2026-11-25T11:00:00+00:00"
    kept = [*_quick(19), _kept("t", exits=ESCALATED, ms=1500)]
    second = _snap(kept, previous=first, taken=later)
    assert second["history"] == [monitor.headline(first)]
    assert monitor.headline(first) == {
        "takenAt": TAKEN.isoformat(),
        "lane": "test-line",
        "org": "test",
        "milestone": "the first",
        "status": "Healthy",
        "rules": monitor.RULES,
        "outcome": {"kind": "contained", "value": 100, "count": 20, "of": 20},
        "responseMs": 900,
        "basis": "p90",
        "source": "voice",
        "faults": 0,
    }
    since = {"at": TAKEN.isoformat(), "milestone": "the first"}
    out = second["readings"]["outcome"]
    assert (out["change"], out["since"]) == (-5, since)
    assert second["readings"]["faults"]["change"] == 0
    assert second["readings"]["response"]["change"] == 0  # the p90 of 20 turns is still 900


def test_the_history_keeps_the_newest_fifty():
    first = _snap(_quick(2))
    first["history"] = [monitor.headline(first)] * 50
    second = _snap(_quick(2), previous=first)
    assert len(second["history"]) == 50 and second["history"][-1] == monitor.headline(first)


def test_an_odd_earlier_snapshot_is_treated_as_none():
    snap = _snap(_quick(2), previous={"version": 1, "readings": {}})
    assert snap["history"] == []
    assert all("change" not in snap["readings"][k] for k in ("outcome", "response", "faults"))


def test_an_earlier_snapshot_missing_a_reading_field_is_treated_as_none():
    first = _snap(_quick(2))
    first["readings"]["faults"] = {}
    snap = _snap(_quick(2), previous=first)
    assert snap["history"] == []
    assert all("change" not in snap["readings"][k] for k in ("outcome", "response", "faults"))


def test_a_history_that_is_no_list_counts_as_empty():
    first = _snap(_quick(2))
    first["history"] = "oops"
    assert _snap(_quick(2), previous=first)["history"] == [monitor.headline(first)]


def test_a_change_is_computed_only_against_a_snapshot_of_the_same_lane_and_org():
    first = _snap(_quick(20))
    for field, value in (("org", "prod"), ("lane", "production")):
        snap = _snap(_quick(20), previous={**first, field: value})
        assert all("change" not in snap["readings"][k] for k in ("outcome", "response", "faults"))
    same = _snap(_quick(20), previous=first)
    assert same["readings"]["outcome"]["change"] == 0


def test_a_change_is_not_computed_across_rules():
    first = {**_snap(_quick(20)), "rules": 1}
    snap = _snap(_quick(20), previous=first)
    assert all("change" not in snap["readings"][k] for k in ("outcome", "response", "faults"))
    assert snap["history"][-1]["rules"] == 1


def test_a_response_change_needs_the_same_source_and_basis():
    first = _snap(_quick(20))
    first["readings"]["response"] = {**first["readings"]["response"], "source": "chat"}
    snap = _snap(_quick(20), previous=first)
    assert "change" not in snap["readings"]["response"]
    assert "change" in snap["readings"]["outcome"]
    under = _snap(_quick(19), previous=_snap(_quick(20)))  # the slowest turn, not a p90
    assert "change" not in under["readings"]["response"]


def test_the_headline_and_the_snapshot_carry_the_rules_they_were_computed_under():
    snap = _snap(_quick(2))
    assert snap["rules"] == monitor.RULES == 6
    assert monitor.headline(snap)["rules"] == 6
    old = {k: v for k, v in snap.items() if k != "rules"}
    assert monitor.headline(old)["rules"] == 1


# ---- monitor.json ----


def test_write_replaces_monitor_json_whole_and_read_ignores_anything_else(tmp_path):
    snap = _snap(_quick(2))
    monitor.write(tmp_path, snap)
    assert monitor.read(tmp_path) == snap
    assert not list(tmp_path.glob("*.partial"))
    (tmp_path / "monitor.json").write_text("{not json")
    assert monitor.read(tmp_path) is None
    assert monitor.read(tmp_path / "missing") is None


def test_a_failed_write_keeps_the_earlier_file_and_leaves_no_temp_file(tmp_path, monkeypatch):
    first = _snap(_quick(2))
    monitor.write(tmp_path, first)

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(monitor.os, "replace", fail)
    with pytest.raises(OSError):
        monitor.write(tmp_path, _snap(_quick(2), milestone="later"))
    monkeypatch.undo()
    assert monitor.read(tmp_path) == first
    assert sorted(p.name for p in tmp_path.iterdir()) == ["monitor.json"]
