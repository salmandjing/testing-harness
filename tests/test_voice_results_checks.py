"""What a voice test's record takes from each call's Genesys record (voice_results with
voice_checks and voice_record): the tool, says, neverSays and transfer checks are decided in code,
the judge's verdict on them is not read, and this tool decides each call's status, not the bundled
scorecard. The round is the kit's fake (fixtures/voice/voice_round_kit.py): UAT-01 must use Visit
lookup (A1) and has a judged sentence (A2), UAT-02 must end in a transfer (A1), UAT-03 must say
"40" (A1). Nothing said on a call may reach the record."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from voice_kit import _launch
from voice_round_kit import SPOKEN, Round

from test_voice_results import _round, _scenario, _text
from test_voice_results_experience import _evidence_g, _goldens
from testing_harness import voice_record, voice_results

HEARD = "the caller's words as heard"


@pytest.fixture(autouse=True)
def launcher(monkeypatch):
    _launch(monkeypatch)


def _kept(round_dir: Path, slot: str, *turns: tuple, exit_reason="TriggeredByUser") -> None:
    """The call's record as voice_record keeps it: each turn (reply, [(tool, input)])."""
    held = [
        {
            "user": HEARD,
            "reply": reply,
            "next": "WaitForInput",
            "calls": [{"tool": name, "input": given} for name, given in calls],
            "results": [],
        }
        for reply, calls in turns
    ]
    held[-1]["next"] = "Exit"
    tools = [{"tool": c["tool"], "success": True} for t in held for c in t["calls"]]
    metrics = {"found": True, "toolResults": tools, "exits": [{"reason": exit_reason}]}
    voice_record.path(round_dir, slot).write_text(
        json.dumps({"sessionId": "s", "turns": held, "metrics": metrics})
    )


def test_a_tool_the_record_shows_was_never_called_fails_though_the_judge_passed_it(tmp_path):
    # Arrange: the judge passed everything; the record holds no call to Visit lookup
    plan, round_dir = _round(tmp_path)
    _kept(round_dir, "UAT-01-A1", ("Hello.", []), ("Your visit costs 40 dollars.", []))

    # Act
    evidence, passed = _evidence_g(plan, round_dir, _goldens())

    # Assert
    first = _scenario(evidence, "UAT-01")
    assert passed is False and first["status"] == "fail"
    words = _text(round_dir, "UAT-01", "A1")
    assert first["findings"] == [
        f"A1 must: {words}; found: Visit lookup was never called (conversation conv-uat-01-a1)"
    ]
    assert first["decided"] == [{"attempt": 1, "id": "A1", "why": "Visit lookup was never called"}]
    assert first["judgedOnly"] is False
    assert HEARD not in json.dumps(evidence) and SPOKEN not in json.dumps(evidence)


def test_a_judge_fail_on_what_code_decides_is_not_read(tmp_path):
    # Arrange: the judge failed the transfer, but the record ends in an escalation
    plan, round_dir = _round(tmp_path, Round(verdicts={"UAT-02-A1": {"A1": "not_exercised"}}))
    _kept(round_dir, "UAT-02-A1", ("Please hold.", []), exit_reason="Escalation")

    # Act
    evidence, _ = _evidence_g(plan, round_dir, _goldens())

    # Assert
    second = _scenario(evidence, "UAT-02")
    assert (second["status"], second["passed"], second["findings"]) == ("pass", 1, [])
    assert "decided" not in second


def test_says_is_decided_over_the_avas_own_words(tmp_path):
    # Arrange: the judge passed it; the AVA never said "40"
    plan, round_dir = _round(tmp_path)
    _kept(round_dir, "UAT-03-A1", ("It costs forty-five.", []))

    # Act
    evidence, _ = _evidence_g(plan, round_dir, _goldens())

    # Assert
    third = _scenario(evidence, "UAT-03")
    assert third["status"] == "fail"
    assert third["decided"][0]["why"] == 'the AVA never said "40"'


def test_with_no_record_the_judge_decides_a_check_and_it_counts_as_a_must(tmp_path):
    # Arrange: the scenario file gives A1 to the judge as a should; no record was read
    plan, round_dir = _round(tmp_path, Round(verdicts={"UAT-03-A1": {"A1": "fail"}}))
    assert (
        json.loads((round_dir.parents[1] / "uats" / "UAT-03.json").read_text())["assertions"][0][
            "kind"
        ]
        == "should"
    )

    # Act
    evidence, _ = _evidence_g(plan, round_dir, _goldens())

    # Assert: the call fails on it, and the record names the call whose record was not read
    third = _scenario(evidence, "UAT-03")
    assert third["status"] == "fail"
    assert third["findings"] == [
        f"A1 must: {_text(round_dir, 'UAT-03', 'A1')} (conversation conv-uat-03-a1)"
    ]
    assert "UAT-03-A1" in evidence["recordUnread"]
    said = voice_results.lines(evidence, "fail")
    assert any(line.startswith("Genesys's record of ") for line in said)


def test_a_judge_that_marked_itself_unreliable_no_longer_voids_a_call(tmp_path):
    # Arrange: everything passed, the transfer is in the record, the judge was unsure
    plan, round_dir = _round(tmp_path)
    path = round_dir / "judge" / "UAT-02-A1.json"
    judge = json.loads(path.read_text())
    path.write_text(json.dumps({**judge, "evaluation_reliable": False}))
    _kept(round_dir, "UAT-02-A1", ("Please hold.", []), exit_reason="Escalation")

    # Act
    evidence, _ = _evidence_g(plan, round_dir, _goldens())

    # Assert: it passes, and the note stays among its findings for the report to show
    second = _scenario(evidence, "UAT-02")
    assert second["status"] == "pass"
    assert any("evaluation unreliable" in f for f in second["findings"])


def test_a_call_that_failed_a_check_is_never_counted_as_open(tmp_path):
    # Arrange: a judged must was not exercised, and the record shows the tool never called
    plan, round_dir = _round(tmp_path, Round(verdicts={"UAT-01-A1": {"A2": "not_exercised"}}))
    _kept(round_dir, "UAT-01-A1", ("Hello.", []))

    # Act
    evidence, _ = _evidence_g(plan, round_dir, _goldens())

    # Assert
    assert _scenario(evidence, "UAT-01")["status"] == "fail"


def test_the_lines_say_which_model_judged_how_many_calls():
    evidence = {
        "scenarios": [
            {"judgedBy": [{"attempt": 1, "model": "small", "secondLook": False}]},
            {
                "judgedBy": [
                    {"attempt": 1, "model": "small", "secondLook": False},
                    {"attempt": 2, "model": "large", "secondLook": True},
                ]
            },
        ]
    }
    assert voice_results._judges_line(evidence) == [
        "Judged by: small on 2 calls; large on 1 call (a second look)"
    ]


def test_a_call_whose_caller_skipped_a_line_is_off_script_and_never_an_ava_result(tmp_path):
    # Arrange: the caller said its first and last lines and skipped the middle one; the record
    # shows the tool never called, which would fail the call
    from voice_kit import ASK, THANKS

    plan, round_dir = _round(tmp_path)
    path = round_dir / "calls" / "UAT-01-A1.json"
    call = json.loads(path.read_text())
    call["transcript"] = [
        {"speaker": "tester", "text": ASK},
        {"speaker": "agent", "text": "Sure."},
        {"speaker": "tester", "text": THANKS},
    ]
    path.write_text(json.dumps(call))
    _kept(round_dir, "UAT-01-A1", ("Hello.", []))

    # Act
    evidence, _ = _evidence_g(plan, round_dir, _goldens())

    # Assert: neither passed nor failed; the reason comes first, in the script's words
    first = _scenario(evidence, "UAT-01")
    assert first["status"] == "incomplete"
    assert first["findings"][0].startswith("caller off script: the caller never said line 2 ")
    assert first["outcomes"][0]["result"] == "open"


def test_a_critical_scenario_passes_only_at_three_of_three(tmp_path):
    # Arrange: UAT-03 is critical; one round of one call, one of three calls with one failing
    goldens = _goldens(**{"s-visit-fee": {"critical": True}})
    for name in ("one", "three", "all"):
        (tmp_path / name).mkdir()
    plan, one = _round(tmp_path / "one")
    plan3, three = _round(
        tmp_path / "three", Round(verdicts={"UAT-03-A2": {"A1": "fail"}}), attempts=3
    )
    plan_all, all_three = _round(tmp_path / "all", attempts=3)

    # Act
    once = _scenario(_evidence_g(plan, one, goldens)[0], "UAT-03")
    two_of_three = _scenario(_evidence_g(plan3, three, goldens)[0], "UAT-03")
    every = _scenario(_evidence_g(plan_all, all_three, goldens)[0], "UAT-03")

    # Assert: one passing call cannot certify it, and says why; 2 of 3 fails; 3 of 3 passes
    assert (once["status"], once["passed"]) == ("incomplete", 1)
    assert once["findings"][-1] == (
        "critical: it passes only when 3 of 3 calls pass, and 1 call passed here"
    )
    assert (two_of_three["status"], two_of_three["passed"]) == ("fail", 2)
    assert (every["status"], every["passed"]) == ("pass", 3)


def test_a_record_with_no_exit_leaves_the_end_state_to_the_scorecard(tmp_path):
    # Arrange: UAT-02 must end in a transfer; its record holds turns but no exit
    plan, round_dir = _round(tmp_path)
    _kept(round_dir, "UAT-02-A1", ("Please hold.", []), exit_reason=None)
    path = voice_record.path(round_dir, "UAT-02-A1")
    held = json.loads(path.read_text())
    held["metrics"]["exits"] = []
    path.write_text(json.dumps(held))

    # Act
    evidence, _ = _evidence_g(plan, round_dir, _goldens())

    # Assert: no "ended contained" from a missing exit (the transfer check itself fails)
    second = _scenario(evidence, "UAT-02")
    assert not any("ended contained" in f for f in second["findings"])
