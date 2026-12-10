"""The Guardrails lamp counts firings. Genesys lists each guardrail category a session hit with
the AVA turns it fired on (`count`); a category on a turn is one firing, so the lamp's value is
the counts' sum, and the status says how often. An entry with no count of at least 1 still fired
(it is listed): it counts once and the lamp says the number is at least that. The Faults row keeps
one row per call and category. The second count counts the same on its own and catches a changed
lamp."""

import copy

import pytest

from test_monitor_recount import _agrees, _real, _snap
from testing_harness import evidence, monitor_recount, monitor_status

GUARD = {"kind": evidence.GUARDRAIL, "turn": None, "detail": "Jailbreak (1 turn(s))"}


def _lamp(snap):
    return next(lamp for lamp in snap["lamps"] if lamp["key"] == "guardrails")


def _guarded(*per_call):
    """The 23 real calls of a test lane, the first ones holding these guardrails, and
    their snapshot: (snapshot, kept calls)."""
    lane, kept, taken = _real()
    held = [{**c, "guardrails": list(g)} for c, g in zip(kept, per_call, strict=False)]
    held += kept[len(per_call) :]
    return _snap(lane, held, taken), held


def test_a_call_whose_guardrail_fired_on_three_turns_reads_3_and_fired_3_times():
    snap, kept = _guarded([{"category": "Jailbreak", "count": 3}])
    lamp = _lamp(snap)
    assert (lamp["value"], lamp["state"], lamp.get("floor")) == ("3", "lit", None)
    assert "A guardrail fired 3 times on calls." in snap["status"]["why"]
    assert "at least" not in snap["status"]["why"] + lamp["note"]
    _agrees(snap, kept)


def test_two_categories_on_one_call_count_each_by_its_turns_and_keep_a_faults_row_each():
    snap, kept = _guarded(
        [{"category": "Jailbreak", "count": 2}, {"category": "Custom", "count": 1}]
    )
    assert (_lamp(snap)["value"], _lamp(snap)["state"]) == ("3", "lit")
    assert "A guardrail fired 3 times on calls." in snap["status"]["why"]
    rows = [r for r in snap["details"]["faults"] if r["kind"] == evidence.GUARDRAIL]
    assert [r["detail"] for r in rows] == ["Jailbreak (2 turn(s))", "Custom (1 turn(s))"]
    assert len({r["sessionId"] for r in rows}) == 1
    _agrees(snap, kept)


def test_one_firing_on_each_of_two_calls_is_two():
    snap, kept = _guarded(
        [{"category": "Custom", "count": 1}], [{"category": "Custom", "count": 1}]
    )
    assert _lamp(snap)["value"] == "2"
    assert "A guardrail fired 2 times on calls." in snap["status"]["why"]
    _agrees(snap, kept)


@pytest.mark.parametrize(
    "unread",
    [
        {"category": "Jailbreak"},
        {"category": "Jailbreak", "count": 0},
        {"category": "Jailbreak", "count": None},
    ],
    ids=["no count", "a count of 0", "a count of none"],
)
def test_a_guardrail_listed_without_a_count_counts_once_and_the_lamp_says_at_least(unread):
    snap, kept = _guarded([unread, {"category": "Custom", "count": 2}])
    lamp = _lamp(snap)
    assert (lamp["value"], lamp["state"], lamp["floor"]) == ("3", "lit", True)
    assert lamp["note"] == f"on calls (23); {monitor_status.GUARDRAILS_FLOOR}"
    assert "A guardrail fired at least 3 times on calls." in snap["status"]["why"]
    _agrees(snap, kept)


def test_one_guardrail_listed_without_a_count_fired_at_least_once():
    snap, kept = _guarded([{"category": "Harmful"}])
    assert (_lamp(snap)["value"], _lamp(snap)["floor"]) == ("1", True)
    assert "A guardrail fired at least once on calls." in snap["status"]["why"]
    _agrees(snap, kept)


def test_no_guardrail_keeps_the_lamp_clear_at_zero_and_says_nothing_of_it():
    snap, kept = _guarded()
    lamp = _lamp(snap)
    assert (lamp["value"], lamp["state"], lamp.get("floor")) == ("0", "clear", None)
    assert "guardrail" not in snap["status"]["why"].lower()
    _agrees(snap, kept)


def test_a_call_whose_aggregates_were_not_read_counts_none_of_its_guardrails():
    lane, kept, taken = _real()
    unread = {**kept[0], "metricsRead": False, "guardrails": [{"category": "Custom", "count": 4}]}
    held = [unread, *kept[1:]]
    snap = _snap(lane, held, taken)
    assert (_lamp(snap)["value"], _lamp(snap)["note"]) == ("0", "on calls (22)")
    _agrees(snap, held)


def _lamp_at(snap):
    return next(i for i, lamp in enumerate(snap["lamps"]) if lamp["key"] == "guardrails")


@pytest.mark.parametrize(
    "change",
    [
        lambda lamp: {**lamp, "value": "1"},
        lambda lamp: {k: v for k, v in lamp.items() if k != "floor"},
        lambda lamp: {**lamp, "value": "2", "floor": True},
    ],
    ids=["one firing a call", "the floor dropped", "two said as at least two"],
)
def test_the_second_count_catches_a_guardrails_lamp_changed_in_the_snapshot(change):
    snap, kept = _guarded([{"category": "Jailbreak", "count": 3}], [{"category": "Custom"}])
    assert (_lamp(snap)["value"], _lamp(snap)["floor"]) == ("4", True)
    changed = copy.deepcopy(snap)
    at = _lamp_at(changed)
    changed["lamps"][at] = change(changed["lamps"][at])
    told = monitor_recount.recount(changed, kept)
    assert [d["where"] for d in told["differs"]] == ["Lamp guardrails"]


def test_the_second_count_catches_a_floor_added_to_a_lamp_whose_counts_were_all_read():
    snap, kept = _guarded([{"category": "Jailbreak", "count": 3}])
    changed = copy.deepcopy(snap)
    at = _lamp_at(changed)
    changed["lamps"][at] = {**changed["lamps"][at], "floor": True}
    told = monitor_recount.recount(changed, kept)
    assert [d["where"] for d in told["differs"]] == ["Lamp guardrails"]


def test_firings_are_the_counts_sum_and_a_count_not_of_at_least_one_is_one_and_a_floor():
    fired = evidence.guardrail_firings
    assert fired({"guardrails": [{"category": "Custom", "count": 3}]}) == (3, False)
    assert fired({"guardrails": [{"count": 2}, {"count": 1}]}) == (3, False)
    assert fired({"guardrails": []}) == (0, False)
    for odd in (0, -2, None, True, 2.0, "3"):
        assert fired({"guardrails": [{"count": odd}, {"count": 2}]}) == (3, True), odd
    assert fired({"guardrails": ["Jailbreak"]}) == (1, True)  # listed, so it fired


def test_firings_read_the_kept_signals_only_when_the_metrics_hold_no_list():
    assert evidence.guardrail_firings({}, [GUARD, GUARD]) == (2, True)
    assert evidence.guardrail_firings({"guardrails": None}, [GUARD]) == (1, True)
    assert evidence.guardrail_firings({}, []) == (0, False)
    assert evidence.guardrail_firings({"guardrails": [{"count": 2}]}, [GUARD]) == (2, False)


def test_counting_firings_never_changes_what_it_is_given():
    metrics = {"guardrails": [{"category": "Custom", "count": 3}, {"category": "Jailbreak"}]}
    before = copy.deepcopy(metrics)
    evidence.guardrail_firings(metrics, [GUARD])
    assert metrics == before
