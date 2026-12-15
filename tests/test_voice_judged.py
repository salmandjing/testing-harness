"""What was checked kept apart from what was judged by ear (voice_scores through
voice_results): a scenario's `findings` hold only the
checked and measured findings (assertions, gates, the outcome), its `judged` the eight voice scores
below their bars; each call's eight scores and the round's mean of each are recorded; a scenario
that failed on judged scores alone says so. What is decided does not move: a scenario's status, its
passes, the summary and whether the run passed are the scorecard's, as before. The round is made
on disk by the fake of fixtures/voice/voice_round_kit.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json

from voice_round_kit import GOOD_SCORES, SPOKEN, Round, conversation

from test_voice_results import _evidence, _round, _scenario, _text
from testing_harness import voice_results

HEADING = "    Scored by a model from listening (advisory):"


def _where(slot: str) -> str:
    return f"(conversation {conversation(slot)})"


# --- the scores ---------------------------------------------------------------------------------


def test_each_call_s_eight_scores_and_the_round_s_mean_of_each_are_recorded(tmp_path):
    # Arrange
    plan, round_dir = _round(tmp_path, Round(scores={"UAT-02": {"listening": 3, "pacing": 2}}))

    # Act
    evidence, _ = _evidence(plan, round_dir)

    # Assert: passing calls' scores too, in the eight dimensions' order
    second = _scenario(evidence, "UAT-02")
    assert second["scores"] == [{"attempt": 1, **GOOD_SCORES, "listening": 3, "pacing": 2}]
    assert list(second["scores"][0])[1:] == list(GOOD_SCORES)
    assert _scenario(evidence, "UAT-01")["scores"] == [{"attempt": 1, **GOOD_SCORES}]
    assert evidence["scoreMeans"] == {"calls": 5, **GOOD_SCORES, "listening": 3.8, "pacing": 3.6}


def test_the_round_s_means_are_rounded_to_two_places_half_up(tmp_path):
    # three calls: turn-taking 4, 4 and 3 (11 / 3 = 3.666...), clarity 4, 3 and 3 (3.333...)
    script = Round(scores={"UAT-02": {"turn_taking": 3, "clarity": 3}, "UAT-03": {"clarity": 3}})
    plan, round_dir = _round(tmp_path, script, ran=["UAT-01", "UAT-02", "UAT-03"])
    evidence, _ = _evidence(plan, round_dir, dropped=["UAT-901", "UAT-902"])
    means = evidence["scoreMeans"]
    assert (means["calls"], means["turn_taking"], means["clarity"]) == (3, 3.67, 3.33)


def test_a_call_not_judged_has_no_scores_and_is_not_in_the_means(tmp_path):
    plan, round_dir = _round(tmp_path, ran=["UAT-01", "UAT-02"], judged=["UAT-01-A1"])
    evidence, _ = _evidence(plan, round_dir, unjudged=["UAT-02-A1"], dropped=["UAT-03"])
    assert _scenario(evidence, "UAT-02")["scores"] == []
    assert evidence["scoreMeans"]["calls"] == 1


def test_a_round_with_no_judged_call_has_no_means(tmp_path):
    plan, round_dir = _round(tmp_path, ran=["UAT-01"], judged=[])
    evidence, _ = _evidence(plan, round_dir, unjudged=["UAT-01-A1"], dropped=["UAT-02"])
    assert "scoreMeans" not in evidence


# --- checked apart from judged ------------------------------------------------------------------


def test_a_scenario_that_failed_on_judged_scores_only_says_so_and_still_fails(tmp_path):
    # Arrange
    plan, round_dir = _round(tmp_path, Round(scores={"UAT-02": {"listening": 3}}))

    # Act
    evidence, passed = _evidence(plan, round_dir)

    # Assert: what was decided is the scorecard's, as before
    second = _scenario(evidence, "UAT-02")
    assert (second["status"], second["passed"], second["judgedOnly"]) == ("fail", 0, True)
    assert second["findings"] == [] and second["judged"] == [
        f"Listening 3 < 4 {_where('UAT-02-A1')}"
    ]
    assert passed is False
    assert evidence["summary"].startswith("4 of 5 calls passed; ")
    assert evidence["calls"]["passed"] == 4
    assert all(s["judgedOnly"] is False for s in evidence["scenarios"] if s["id"] != "UAT-02")


def test_a_scenario_with_a_checked_finding_too_did_not_fail_on_judged_scores_only(tmp_path):
    script = Round(verdicts={"UAT-02-A1": {"A1": "fail"}}, scores={"UAT-02": {"turn_taking": 3}})
    plan, round_dir = _round(tmp_path, script)
    evidence, _ = _evidence(plan, round_dir)
    second = _scenario(evidence, "UAT-02")
    words = _text(round_dir, "UAT-02", "A1")
    assert second["findings"] == [f"A1 must: {words} {_where('UAT-02-A1')}"]
    assert second["judged"] == [f"Turn-taking 3 < 4 {_where('UAT-02-A1')}"]
    assert second["judgedOnly"] is False


def test_a_reason_only_the_scorecard_gives_no_longer_decides_the_call(tmp_path):
    # Arrange: the scorecard failed the call for one more reason than its low score, one that no
    # finding of this tool shows. This tool decides the call (voice_results._attempt), so that
    # reason is not read: the call failed on its judged score alone.
    plan, round_dir = _round(tmp_path, Round(scores={"UAT-02": {"listening": 3}}))
    card = json.loads((round_dir / "scorecard.json").read_text())
    attempt = next(a for a in card["attempts"] if a["slot_id"] == "UAT-02-A1")
    attempt["reasons"].append("Must A1 unknown: " + SPOKEN)
    (round_dir / "scorecard.json").write_text(json.dumps(card))

    # Act
    evidence, _ = _evidence(plan, round_dir)

    # Assert
    second = _scenario(evidence, "UAT-02")
    assert second["status"] == "fail" and second["judgedOnly"] is True
    assert SPOKEN not in json.dumps(evidence)


def test_a_must_the_judge_gave_no_verdict_on_fails_the_call(tmp_path):
    # Arrange: the judge's verdict leaves out A2 of UAT-01, a judged sentence (a must)
    plan, round_dir = _round(tmp_path)
    path = round_dir / "judge" / "UAT-01-A1.json"
    judge = json.loads(path.read_text())
    judge["assertions"] = [a for a in judge["assertions"] if a["id"] != "A2"]
    path.write_text(json.dumps(judge))

    # Act
    evidence, _ = _evidence(plan, round_dir)

    # Assert
    first = _scenario(evidence, "UAT-01")
    words = _text(round_dir, "UAT-01", "A2")
    assert first["status"] == "fail" and first["judgedOnly"] is False
    assert first["findings"] == [f"A2 must: {words} {_where('UAT-01-A1')}"]


def test_a_should_the_judge_gave_no_verdict_on_fails_nothing(tmp_path):
    # Arrange: A1 of UAT-02 (a transfer) is code's, given to the judge as a should; no record
    plan, round_dir = _round(tmp_path)
    path = round_dir / "judge" / "UAT-02-A1.json"
    judge = json.loads(path.read_text())
    judge["assertions"] = [a for a in judge["assertions"] if a["id"] != "A1"]
    path.write_text(json.dumps(judge))

    # Act
    evidence, _ = _evidence(plan, round_dir)

    # Assert
    assert _scenario(evidence, "UAT-02")["status"] == "pass"


def test_a_scenario_failed_on_judged_scores_in_every_attempt_that_did_not_pass(tmp_path):
    # three attempts, two of them below a bar, one passing: two of three needed, so it fails
    script = Round(scores={"UAT-01-A1": {"clarity": 3}, "UAT-01-A3": {"listening": 2}})
    plan, round_dir = _round(tmp_path, script, ran=["UAT-01"], attempts=3)
    evidence, _ = _evidence(plan, round_dir)
    first = _scenario(evidence, "UAT-01")
    assert (first["status"], first["passed"], first["judgedOnly"]) == ("fail", 1, True)
    assert first["judged"] == [
        f"Clarity 3 < 4 {_where('UAT-01-A1')}",
        f"Listening 2 < 4 {_where('UAT-01-A3')}",
    ]


# --- the printed lines --------------------------------------------------------------------------


def test_the_lines_show_the_checked_findings_then_the_judged_under_their_heading(tmp_path):
    # Arrange
    script = Round(verdicts={"UAT-02-A1": {"A1": "fail"}}, scores={"UAT-02": {"turn_taking": 3}})
    plan, round_dir = _round(tmp_path, script)
    evidence, _ = _evidence(plan, round_dir)

    # Act
    lines = voice_results.lines(evidence, "fail")

    # Assert
    at = lines.index("  UAT-02 (s-move-escalates): fail, 0 of 1 passed")
    words = _text(round_dir, "UAT-02", "A1")
    assert lines[at + 1 : at + 4] == [
        f"    A1 must: {words} {_where('UAT-02-A1')}",
        HEADING,
        f"      Turn-taking 3 < 4 {_where('UAT-02-A1')}",
    ]


def test_the_lines_say_a_scenario_failed_on_judged_scores_only(tmp_path):
    plan, round_dir = _round(tmp_path, Round(scores={"UAT-02": {"listening": 3}}))
    evidence, _ = _evidence(plan, round_dir)
    lines = voice_results.lines(evidence, "fail")
    at = lines.index("  UAT-02 (s-move-escalates): fail, 0 of 1 passed (on judged scores only)")
    assert lines[at + 1 : at + 3] == [HEADING, f"      Listening 3 < 4 {_where('UAT-02-A1')}"]
    # a passing scenario's lines are as they were: no heading, no scores
    assert sum(line == HEADING for line in lines) == 1


def test_lines_of_a_record_from_before_the_split_read_as_they_did():
    # an older evidence: no judged, no judgedOnly, no timing; its findings hold both kinds
    scenario = {
        "id": "UAT-02",
        "golden": "s-move-escalates",
        "extra": False,
        "attempts": 1,
        "passed": 0,
        "status": "fail",
        "findings": ["A1 must: x (call UAT-02-A1)", "Listening 3 < 4 (call UAT-02-A1)"],
    }
    cost = {"estimateUsd": 0.1, "capUsd": 1, "actualUsd": 0.1, "callSeconds": 60, "judgeUsd": 0}
    evidence = {
        "summary": "0 of 1 call passed",
        "scenarios": [scenario],
        "cost": {**cost, "pricesAsOf": "2026-12-03"},
        "dropped": [],
        "unjudged": [],
        "report": None,
    }
    assert voice_results.lines(evidence, "fail")[1:4] == [
        "  UAT-02 (s-move-escalates): fail, 0 of 1 passed",
        "    A1 must: x (call UAT-02-A1)",
        "    Listening 3 < 4 (call UAT-02-A1)",
    ]
