"""The customer report's test results (customer_results, customer_calls): an AVA's latest voice
test in a customer's words, from its record and the round's own files, and the summary it opens
with. With the fixes a review of an earlier customer copy asked for: Fail only when a scenario
failed, "Not judged on this call", no "got what they called for", the pooled 90th percentile, the
local day, a shared finding counted in each scenario, and a first reply that only greets flagged.
Every name and number is invented (customer_kit)."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from customer_kit import AT, AVA, OTHER, SHARED, evidence, folder, project, round_dir, scenario
from testing_harness import customer_calls, customer_copy, customer_results


@pytest.fixture
def new_york(monkeypatch):
    """This computer's clock in New York, where AT is the evening of the 13th."""
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _voice(tmp_path, **over) -> dict:
    at = folder(tmp_path, **over)
    return customer_results.voice(project(**over), AVA, at)


def test_a_voice_test_reads_fail_only_when_a_scenario_failed():
    # Arrange
    failed = [{"status": "pass"}, {"status": "incomplete"}, {"status": "fail"}]
    unjudged = [{"status": "pass"}, {"status": "incomplete"}, {"status": "not judged"}]

    # Act
    said = [customer_results.scenarios_status(run) for run in (failed, unjudged, [], failed[:1])]

    # Assert
    assert said == ["fail", "incomplete", "not run", "pass"]


def test_a_round_with_no_failure_reads_incomplete_though_its_record_failed(tmp_path):
    # Arrange: the record's own status is fail (project() appends it as not passed)
    quiet = [scenario("UAT-01", "pass", "s-track-order"),
             scenario("UAT-02", "incomplete", "s-change-address")]  # fmt: skip

    # Act
    held = _voice(tmp_path, scenarios=quiet)

    # Assert
    assert held["status"] == "incomplete"
    assert held["passed"] == 1 and held["of"] == 2


def test_scenarios_are_named_by_the_golden_set_and_open_with_the_callers_first_line(tmp_path):
    # Act
    held = _voice(tmp_path)

    # Assert: failures first, then what could not be judged, passes, what never ran
    named = [(s["title"], s["opening"], s["status"]) for s in held["scenarios"]]
    assert named == [
        ("Track an order", "Where is my parcel?", "fail"),
        ("Cancel order", "Please cancel my order.", "fail"),  # no title: its id in words
        ("Change the delivery address", "I moved last week.", "incomplete"),  # keys skipped
        ("Opening hours", "When are you open?", "pass"),
        ("Silence on the line", None, "not run"),
    ]


def test_without_a_golden_set_a_scenario_is_named_by_its_id_in_words(tmp_path):
    # Act
    held = _voice(tmp_path, files=False)

    # Assert
    assert [s["title"] for s in held["scenarios"]][:3] == [
        "Track order",
        "Cancel order",
        "Change address",
    ]
    assert all(s["opening"] is None for s in held["scenarios"])


def test_what_the_judge_found_is_said_in_words_with_no_id_of_a_call():
    # Arrange
    found = [
        "A1 must: The agent reads back the order number (conversation conv-x-a1)",
        "A2 must not exercised: The agent confirms it (call UAT-02-A1)",
        "Turn-taking 3 < 4 (conversation 1b4e28ba-2fa1-11d2-883f-0016d3cca427)",
        "the judge marked this call's evaluation unreliable (conversation conv-x-a1)",
        "not exercised: the interruption did not happen on this call (call UAT-902-A1)",
    ]

    # Act
    said = [customer_results.voice_said(f) for f in found]

    # Assert
    assert said == [
        "Expected, not met: the agent reads back the order number.",
        "Not judged on this call: the agent confirms it.",
        "Turn-taking scored 3 of 5, under the bar of 4.",
        "The judge was unsure of its own verdicts on this call.",
        "The interruption did not happen on this call.",
    ]
    assert not any("Not shown" in s for s in said)


def test_nothing_says_the_caller_got_what_they_called_for_even_when_every_check_passed(
    tmp_path,
):
    # Arrange
    passed = [scenario("UAT-04", "pass", "s-opening-hours")]

    # Act
    held = customer_copy.results_only(project(scenarios=passed), folder(tmp_path))

    # Assert
    assert "called for" not in repr(held)
    assert held["avas"][0]["glance"]["lookFirst"] == []


def test_nine_in_ten_answers_is_the_rounds_pooled_percentile_not_a_median_of_each_calls(
    tmp_path,
):
    # Act
    held = _voice(tmp_path)

    # Assert: pooled over the ten answers of both calls; the record's 2260 ms is never used
    assert held["timing"] == {"gap": 1.8, "gap90": 2.0, "firstWords": 4.7, "calls": 4}
    assert customer_calls.p90([5, 1, 4, 2, 3]) == 5 and customer_calls.p90([]) is None


def test_with_no_gap_measured_on_the_recording_there_is_no_nine_in_ten_figure(tmp_path):
    # Act
    held = _voice(tmp_path, files=False)

    # Assert
    assert held["timing"]["gap90"] is None and held["timing"]["gap"] == 1.8


def test_the_test_is_dated_by_the_local_day_of_its_utc_time(tmp_path, new_york):
    # Act
    held = _voice(tmp_path)

    # Assert
    assert AT.startswith("2026-12-14") and held["on"] == "2026-12-13"
    assert customer_results.local_day("2026-12-14") == "2026-12-14"  # a bare date is kept


def test_a_finding_shared_by_several_scenarios_is_counted_in_each(tmp_path):
    # Act
    held = customer_copy.results_only(project(), folder(tmp_path))

    # Assert
    look = held["avas"][0]["glance"]["lookFirst"]
    assert [(x["title"], x["status"]) for x in look] == [
        ("Track an order", "fail"),
        ("Track an order and Cancel order (2 scenarios)", "fail"),
        ("Change the delivery address", "incomplete"),
    ]
    assert look[1]["why"] == f"{SHARED}." and look[1]["index"] == 1


def test_a_first_reply_that_only_greets_is_something_to_look_at(tmp_path):
    # Arrange
    experience = {"firstReplyActs": {"n": 1, "of": 4}, "repeats": {"conversations": 2}}

    # Act
    held = customer_copy.results_only(project(experience=experience), folder(tmp_path))

    # Assert
    look = held["avas"][0]["glance"]["lookFirst"]
    greeted = [x for x in look if x["status"] == "watch"]
    assert greeted == [
        {
            "test": "Voice calls",
            "part": "voice",
            "status": "watch",
            "title": "first replies (3 calls)",
            "why": "The AVA's first reply only greeted in 3 of 4 calls, without acting on the "
            "customer's first words, so they had to ask again.",
        }
    ]
    assert look[-1] == greeted[0]  # after every failure


def test_the_summary_row_says_the_result_the_counts_and_when(tmp_path, new_york):
    # Act
    held = customer_copy.results_only(project(), folder(tmp_path))

    # Assert
    assert held["avas"][0]["glance"]["rows"] == [
        {
            "test": "Voice calls",
            "part": "voice",
            "status": "fail",
            "said": "1 of 4 scenarios passed, 1 not run",
            "on": "2026-12-13",
            "version": "3",
        }
    ]


def test_what_was_said_on_a_call_is_the_callers_and_the_avas_words_alone(tmp_path):
    # Act
    held = _voice(tmp_path)

    # Assert: the line's own row, the times and the slot are left out
    first = held["scenarios"][0]
    assert first["calls"] == [
        {
            "attempt": 1,
            "turns": [
                {"who": "ava", "said": "Thanks for calling Northwind, how can I help?"},
                {"who": "caller", "said": "Where is my parcel?"},
                {"who": "ava", "said": "It left the warehouse this morning."},
            ],
        }
    ]
    assert held["scenarios"][1]["calls"] == []  # no evidence pack for that call


def test_a_round_folder_reached_through_a_link_is_never_read(tmp_path):
    # Arrange
    at = folder(tmp_path)
    real = round_dir(at)
    moved = tmp_path / "elsewhere"
    real.rename(moved)
    real.symlink_to(moved, target_is_directory=True)

    # Act
    held = customer_results.voice(project(), AVA, at)

    # Assert
    assert held["timing"]["gap90"] is None and held["scenarios"][0]["calls"] == []


def test_an_ava_with_no_test_is_left_out_and_its_sms_slot_is_empty_with_no_sms_test(tmp_path):
    # Act
    held = customer_copy.results_only(project(), folder(tmp_path))

    # Assert
    assert [a["name"] for a in held["avas"]] == ["Order Desk"]
    assert held["avas"][0]["sms"] is None
    assert customer_copy.results_only(project(), folder(tmp_path / "x"), OTHER)["avas"] == []


def test_an_sms_part_in_its_slot_gets_its_own_row_and_items_in_the_summary():
    # Arrange: the shape customer_copy.sms_part names
    sms = {
        "on": "2026-12-12",
        "version": "3",
        "status": "fail",
        "passed": 1,
        "of": 2,
        "conversations": [
            {"title": "Track an order", "opening": "Where is my parcel?", "status": "fail",
             "why": "Text 2 uses phone wording.",
             "results": [{"name": "Tone", "verdict": "fail", "why": "Too long for a text."}]},
            {"title": "Opening hours", "status": "pass", "why": None, "results": []},
        ],
        "firstReply": {"acted": 2, "of": 2},
    }  # fmt: skip

    # Act
    held = customer_results.glance({"voice": None, "sms": sms})

    # Assert
    assert [r["test"] for r in held["rows"]] == ["Text messages"]
    assert held["rows"][0]["said"] == "1 of 2 conversations passed"
    assert [x["why"] for x in held["lookFirst"]] == [
        "Text 2 uses phone wording.",
        "Too long for a text.",
    ]


def test_more_than_eight_items_says_how_many_more_there_are():
    # Arrange
    scenarios = [
        {"title": f"Scenario {n}", "status": "fail", "why": f"Reason {n}."} for n in range(11)
    ]

    # Act
    held = customer_results.glance({"voice": {"status": "fail", "scenarios": scenarios}})

    # Assert
    assert len(held["lookFirst"]) == 8 and held["more"] == 3


def test_evidence_of_a_scenario_is_kept_out_of_its_record(tmp_path):
    # Arrange: nothing said on a call is in the record
    assert "parcel" not in repr(evidence())

    # Act
    held = _voice(tmp_path)

    # Assert: it comes from the round's own files
    assert "parcel" in repr(held)


def test_a_note_that_the_texts_reached_another_version_leads_what_to_look_at():
    # Arrange: more failures than the summary lists, and a version note
    failed = [{"title": f"Case {n}", "status": "fail", "why": f"Reason {n}.", "results": []}
              for n in range(1, 11)]  # fmt: skip
    sms = {"status": "fail", "passed": 0, "of": 10, "conversations": failed,
           "versionNote": "The texts reached version 3 of the AVA."}  # fmt: skip

    # Act
    held = customer_results.glance({"voice": None, "sms": sms})

    # Assert
    assert held["lookFirst"][0]["why"] == "The texts reached version 3 of the AVA."
    assert len(held["lookFirst"]) == 8 and held["more"] == 3


def test_a_fail_not_counted_is_never_a_fail_and_says_why(tmp_path):
    # Arrange: the call failed only on a fail and a score its judge's quotes did not confirm
    held_back = scenario(
        "UAT-01", "not judged", "s-track-order",
        judged=["Turn-taking 3 < 4 (conversation conv-uat-01-a1)"],
        unverified=[
            "A1 must: The agent reads back the order number: no quote of the AVA's words "
            "(conversation conv-uat-01-a1)",
            "Turn-taking 3 < 4: its quote is not in what the AVA said at table turn 3 "
            "(conversation conv-uat-01-a1)",
        ],
        heldBack=[1],
    )  # fmt: skip

    # Act
    held = _voice(tmp_path, scenarios=[held_back, scenario("UAT-04", "pass", "s-opening-hours")])

    # Assert
    assert held["status"] == "incomplete"
    first = held["scenarios"][0]
    assert first["status"] == "not judged"
    assert first["why"] == customer_results.HELD_BACK
    assert first["found"] == []
    looked = customer_results.glance({"voice": held})["lookFirst"]
    assert all(item["status"] != "fail" for item in looked)


def test_a_short_rerun_never_hides_what_an_earlier_round_found(tmp_path):
    # Arrange: the kit's round (two scenarios failed), then a rerun of UAT-04 alone, passed
    from customer_kit import scenario as one

    at = folder(tmp_path)
    held = project()
    first = held.records[-1].evidence
    rerun = {
        **first,
        "round": "R02",
        "scenarios": [_rerun(s, one) for s in first["scenarios"]],
    }
    held, _ = held.append(
        ava=AVA, org="test", stage="Voice test", passed=True, evidence=rerun, at=AT
    )

    # Act
    said = customer_results.voice(held, AVA, at)

    # Assert: the earlier fails still lead, and the result says it spans two test runs
    assert said["status"] == "fail"
    assert said["passed"] == 1 and said["of"] == 4
    assert said["spanNote"].startswith("Each scenario's latest result on this version, from 2 ")


def test_timing_and_first_reply_are_taken_across_the_calls_the_result_comes_from(tmp_path):
    # Arrange: three calls of the first run answered in 1.5 s; the rerun's one call in 3.0 s, its
    # first reply acting. The rerun's own round figures (copied from the first) say 1.8 s
    from customer_kit import scenario as one

    at = folder(tmp_path)
    held = project()
    first = held.records[-1].evidence
    rerun = {**first, "round": "R02", "scenarios": [_rerun(s, one) for s in first["scenarios"]]}
    held, _ = held.append(
        ava=AVA, org="test", stage="Voice test", passed=True, evidence=rerun, at=AT
    )

    # Act
    said = customer_results.voice(held, AVA, at)

    # Assert: the median of the four calls' own figures, not the latest run's line
    assert (said["timing"]["gap"], said["timing"]["calls"]) == (1.5, 4)
    assert said["timing"]["firstWords"] == 5.0
    assert said["firstReply"] == {"acted": 1, "of": 1, "askedAgain": 0}


def _rerun(held: dict, one) -> dict:
    """A scenario of the rerun: UAT-04 played again and passed (answered in 3.0 s, its first
    reply acting), every other one not run."""
    if held["id"] == "UAT-04":
        acted = {"firstReplyActs": {"value": True}, "repeats": {"value": 0}}
        return one(
            "UAT-04", "pass", held["golden"],
            timing=[{"attempt": 1, "responseGapMedianMs": 3000, "firstWordsMs": 5000}],
            experience=[{"attempt": 1, "signals": acted}],
        )  # fmt: skip
    return {**held, "status": "not run"}
