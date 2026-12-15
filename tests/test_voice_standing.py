"""An AVA's voice result per version and test set, not per run (voice_standing): each scenario's
latest verdict across the records of the latest version and test set in one org, so a short
rerun adds to what earlier rounds found instead of hiding it."""

from types import SimpleNamespace

from testing_harness import voice_standing
from testing_harness.project import Record
from testing_harness.voice_ids import VOICE_TEST_STAGE


def _record(seq, rid, scenarios, *, version="3.0", test_set="abc", org="test", ava="orders"):
    evidence = {"version": version, "testSet": test_set, "round": rid, "scenarios": scenarios}
    return Record(seq, f"2026-12-1{seq}T10:00:00Z", VOICE_TEST_STAGE, "fail", ava=ava, org=org,
                  evidence=evidence)  # fmt: skip


def _s(sid, status, passed=0):
    return {"id": sid, "status": status, "passed": passed}


def _project(*records):
    return SimpleNamespace(records=list(records))


def test_a_short_rerun_updates_its_scenario_and_keeps_the_others_results():
    # Arrange: a full round with two privacy fails, then a rerun of UAT-16 alone
    full = _record(1, "R01", [_s("UAT-01", "fail"), _s("UAT-02", "fail"), _s("UAT-16", "fail")])
    rerun = _record(
        2, "R02", [_s("UAT-01", "not run"), _s("UAT-02", "not run"), _s("UAT-16", "pass", 3)]
    )

    # Act
    held = voice_standing.standing(_project(full, rerun), "orders")

    # Assert
    statuses = {s["id"]: (s["status"], r.evidence["round"]) for s, r in held["scenarios"]}
    assert statuses == {
        "UAT-01": ("fail", "R01"),
        "UAT-02": ("fail", "R01"),
        "UAT-16": ("pass", "R02"),
    }
    assert [r.evidence["round"] for r in held["runs"]] == ["R01", "R02"]


def test_another_version_test_set_or_org_starts_a_new_result():
    old = _record(1, "R01", [_s("UAT-01", "fail"), _s("UAT-02", "fail")], version="2.0")
    other_set = _record(2, "R02", [_s("UAT-01", "fail")], test_set="xyz")
    other_org = _record(3, "R03", [_s("UAT-02", "fail")], org="lab")
    latest = _record(4, "R04", [_s("UAT-01", "pass", 1), _s("UAT-02", "not run")])

    held = voice_standing.standing(_project(old, other_set, other_org, latest), "orders")

    assert [(s["id"], s["status"]) for s, _ in held["scenarios"]] == [
        ("UAT-01", "pass"),
        ("UAT-02", "not run"),
    ]


def test_with_no_voice_test_record_there_is_no_result():
    assert voice_standing.standing(_project(), "orders") is None


def test_the_note_says_how_many_runs_and_how_much_of_the_test_set():
    runs = [object(), object(), object()]
    assert voice_standing.span_note(runs, ["14 Dec", "14 Dec", "15 Dec"], 24, 26) == (
        "Each scenario's latest result on this version, from 3 test runs (14 Dec and 15 Dec): "
        "24 of 26 scenarios have one."
    )
    assert voice_standing.span_note(runs[:1], ["14 Dec"], 5, 5) is None
    assert voice_standing.span_note(runs[:1], ["14 Dec"], 4, 5) == (
        "Each scenario's latest result on this version, from one test run (14 Dec): "
        "4 of 5 scenarios have one."
    )


def test_records_are_taken_in_round_order_so_judging_an_old_round_hides_no_newer_one():
    # Arrange: R01 failed, R02 passed, then a voice-judge record of R01 appended last
    first = _record(1, "R01", [_s("UAT-01", "fail")])
    second = _record(2, "R02", [_s("UAT-01", "pass", 1)])
    judged_again = _record(3, "R01", [_s("UAT-01", "fail")])

    # Act
    held = voice_standing.standing(_project(first, second, judged_again), "orders")

    # Assert
    [(scenario, record)] = held["scenarios"]
    assert (scenario["status"], record.evidence["round"]) == ("pass", "R02")
    assert held["last"].evidence["round"] == "R02"


def test_a_later_undecided_verdict_never_hides_an_earlier_fail():
    failed = _record(1, "R01", [_s("UAT-01", "fail")])
    unsure = _record(2, "R02", [_s("UAT-01", "incomplete")])
    held = voice_standing.standing(_project(failed, unsure), "orders")
    assert [(s["status"], r.evidence["round"]) for s, r in held["scenarios"]] == [("fail", "R01")]
