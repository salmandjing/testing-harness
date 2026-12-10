"""The 70% target is judged only from 20 calls. Under 20 calls the Contained reading is a count:
nothing judges, compares or prints a percent of it, containment alone never turns the status to
Watch, and the status says the count and that the target is judged from 20 calls. The slow-turns
lamp is a share too: a count under 20 turns, lit by its share only from 20 turns, and by one turn
over 10 s at any n."""

from test_monitor_live import _project
from test_monitor_voice import ESCALATED, LANE, READS, TAKEN, WINDOW, _calls, _kept, _voice
from testing_harness import monitor, monitor_status, monitor_timing

JUDGED = "the 70% target is judged from 20 calls"


def _many(contained, transferred):
    return [_kept(f"c{i}") for i in range(contained)] + [
        _kept(f"t{i}", exits=ESCALATED) for i in range(transferred)
    ]


def _snap(kept, previous=None):
    return monitor.snapshot_live(
        _project(),
        LANE,
        _calls(*kept),
        taken_at=TAKEN.isoformat(),
        reads=READS,
        window=WINDOW,
        previous=previous,
    )


def _lamp(snap, key):
    (lamp,) = [x for x in snap["lamps"] if x["key"] == key]
    return lamp


def test_under_20_calls_the_contained_reading_holds_a_count_and_no_percent():
    out = monitor_status.contained(_voice(*_many(2, 2)))
    assert (out["count"], out["of"], out["value"], out["rate"]) == (2, 4, None, None)
    assert (out["said"], out["judged"]) == ("2 of 4", JUDGED)
    full = monitor_status.contained(_voice(*_many(15, 5)))
    assert (full["value"], full["rate"], full["said"]) == (75, 75, "75% (15 of 20)")


def test_under_20_calls_containment_alone_never_turns_the_status_to_watch():
    status = _snap(_many(1, 2))["status"]
    assert status["word"] == "Healthy"
    assert status["why"].startswith(f"1 of 3 calls contained ({JUDGED}), and nothing failed")
    assert "%" not in status["why"].replace("70%", "")


def test_one_call_is_said_as_one_call_contained():
    assert _snap(_many(1, 0))["status"]["why"].startswith(f"1 of 1 call contained ({JUDGED})")


def test_under_20_calls_a_watch_for_another_reason_says_the_count_and_the_rule():
    failed = [{"name": "Order status", "status": "Failure", "latencyMs": 900}]
    status = _snap([_kept("a", tools=failed), *_many(0, 2)])["status"]
    assert status["word"] == "Watch"
    assert "under the 70% target" not in status["why"]
    assert status["why"].endswith(f"1 of 3 calls contained ({JUDGED}).")


def test_from_20_calls_containment_under_its_target_is_watch_as_before():
    status = _snap(_many(10, 10))["status"]
    assert status["word"] == "Watch"
    assert "50% (10 of 20) calls were contained, under the 70% target." in status["why"]
    assert JUDGED not in status["why"]


def test_under_20_calls_no_change_is_given_against_the_snapshot_before():
    first = _snap(_many(4, 0))
    second = _snap(_many(1, 1), previous=first)
    assert "change" not in second["readings"]["outcome"]


def test_a_percent_of_a_handful_kept_by_an_earlier_snapshot_is_never_compared():
    """A snapshot taken before this rule, under the same RULES, kept a percent of 4 calls."""
    first = _snap(_many(4, 0))
    held = {**first["readings"]["outcome"], "value": 100}
    earlier = {**first, "readings": {**first["readings"], "outcome": held}}
    later = _snap(_many(15, 10), previous=earlier)
    assert "change" not in later["readings"]["outcome"]
    assert later["history"][-1]["outcome"]["value"] is None


def test_from_20_calls_in_both_snapshots_the_change_is_in_points_as_before():
    first = _snap(_many(20, 0))
    second = _snap(_many(15, 5), previous=first)
    assert second["readings"]["outcome"]["change"] == -25


def test_the_history_row_and_the_printed_line_say_the_count_under_20():
    first = _snap(_many(4, 0))
    second = _snap(_many(2, 1), previous=first)
    assert second["history"][-1]["outcome"] == {
        "kind": "contained",
        "value": None,
        "count": 4,
        "of": 4,
    }
    first_line = monitor.line(second).splitlines()[1]
    assert first_line.startswith("  2 of 3 calls contained ·")
    full = monitor.headline(_snap(_many(15, 5)))["outcome"]
    assert full == {"kind": "contained", "value": 75, "count": 15, "of": 20}


def _turns(slow, fast, slow_ms=3100):
    """Calls whose one caller turn (no tool: a 3 s limit) took `slow_ms`, then 900 ms."""
    return [_kept(f"s{i}", ms=slow_ms, tools=[]) for i in range(slow)] + [
        _kept(f"f{i}", ms=900, tools=[]) for i in range(fast)
    ]


def test_under_20_turns_the_slow_turns_lamp_is_a_count_its_share_lights_nothing():
    snap = _snap(_turns(1, 7))
    lamp = _lamp(snap, "slow-turns")
    assert (lamp["value"], lamp["valueWhere"], lamp["state"]) == ("1 of 8", "on a call", "clear")
    assert "note" not in lamp  # one source: its share is said once, on the value
    assert snap["readings"]["response"]["onTarget"] is True
    assert snap["status"]["word"] == "Healthy"


def test_one_turn_over_10_s_lights_the_slow_turns_lamp_at_any_n():
    snap = _snap(_turns(1, 1, slow_ms=10_500))
    lamp = _lamp(snap, "slow-turns")
    assert (lamp["value"], lamp["state"]) == ("1 of 2", "lit")
    assert snap["status"]["word"] == "Watch"
    assert "One turn took 10.5 s on a call." in snap["status"]["why"]


def test_from_20_turns_the_slow_turns_lamp_is_a_rate_lit_over_5_percent():
    snap = _snap(_turns(2, 18))
    lamp = _lamp(snap, "slow-turns")
    assert (lamp["value"], lamp["state"]) == ("10% (2 of 20)", "lit")
    assert snap["readings"]["response"]["onTarget"] is False
    assert "More than 5% of turns on a call were slow." in snap["status"]["why"]
    calm = _lamp(_snap(_turns(1, 19)), "slow-turns")
    assert (calm["value"], calm["state"]) == ("5% (1 of 20)", "clear")


def test_the_slow_share_is_judged_from_the_one_rate_threshold():
    assert monitor_timing.RATE_MIN == monitor_status.RATE_MIN_CALLS == 20
    stat = {"turns": 19, "slowShare": 0.5, "slowestMs": 4000}
    assert not monitor_timing.slow_share_lit(stat) and monitor_timing.on_target(stat)
    assert monitor_timing.slow_share_lit({**stat, "turns": 20})
    assert "judged from 20 turns" in monitor_timing.rule_words()
