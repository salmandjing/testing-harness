"""The quote check in a voice test's record (voice_results with voice_quotes): a fail whose quote is
not at the turn it cites never decides a status alone, each scenario lists such fails as
`unverified` and the calls held back on them as `heldBack`, and names its judge's version. The
round is the fake of fixtures/voice/voice_round_kit.py, whose calls say SPOKEN and nothing else:
no record or line may hold it."""

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from voice_round_kit import ANSWER_TURN, SPOKEN, Round, conversation

from test_voice_results import _evidence, _round, _scenario
from testing_harness import voice_quotes, voice_results

OVER = {"value": 41000, "limit": 30000, "pass": False, "gate": True}


def test_a_failed_assertion_quoted_where_the_ava_said_it_still_fails(tmp_path):
    plan, round_dir = _round(tmp_path, Round(verdicts={"UAT-01-A1": {"A2": "fail"}}))
    first = _scenario(_evidence(plan, round_dir)[0], "UAT-01")
    assert (first["status"], first["unverified"], first["heldBack"]) == ("fail", [], [])


def test_a_failed_assertion_whose_quote_is_not_at_its_turn_never_decides_alone(tmp_path):
    # Arrange: the judge fails A2 quoting words the AVA never said at the turn it cites.
    script = Round(verdicts={"UAT-01-A1": {"A2": "fail"}}, misquoted=["UAT-01-A1"])
    plan, round_dir = _round(tmp_path, script)

    # Act
    evidence, passed = _evidence(plan, round_dir)

    # Assert
    first = _scenario(evidence, "UAT-01")
    where = f"(conversation {conversation('UAT-01-A1')})"
    assert (first["status"], first["passed"], first["findings"]) == ("not judged", 0, [])
    assert first["heldBack"] == [1]
    assert len(first["unverified"]) == 1
    assert first["unverified"][0].startswith("A2 must: ")
    assert first["unverified"][0].endswith(
        f": its quote is not in what the AVA said at table turn {ANSWER_TURN} {where}"
    )
    assert passed is False
    shown = voice_results.lines(evidence, "fail")
    at = shown.index(f"    {voice_results.UNVERIFIED_HEADING}:")
    assert shown[at + 1] == f"      {first['unverified'][0]}"
    assert SPOKEN not in json.dumps(evidence) + "\n".join(shown)


def test_a_score_below_its_bar_on_a_quote_found_fails_and_on_one_not_found_does_not(tmp_path):
    plan, round_dir = _round(tmp_path, Round(scores={"UAT-02": {"listening": 3}}))
    second = _scenario(_evidence(plan, round_dir)[0], "UAT-02")
    assert (second["status"], second["judgedOnly"], second["unverified"]) == ("fail", True, [])

    script = Round(scores={"UAT-02": {"listening": 3}}, misquoted=["UAT-02-A1"])
    (tmp_path / "again").mkdir()
    plan, round_dir = _round(tmp_path / "again", script)
    second = _scenario(_evidence(plan, round_dir)[0], "UAT-02")
    assert second["status"] == "not judged"
    assert second["judged"] == [f"Listening 3 < 4 (conversation {conversation('UAT-02-A1')})"]
    assert second["unverified"][0].startswith("Listening 3 < 4: its quote is not in")


def test_an_unverified_fail_beside_a_checked_one_leaves_the_call_failed(tmp_path):
    script = Round(
        verdicts={"UAT-03-A1": {"A1": "fail"}},
        gates={"UAT-03": {"longest_agent_turn_ms": OVER}},
        misquoted=["UAT-03-A1"],
    )
    plan, round_dir = _round(tmp_path, script)
    third = _scenario(_evidence(plan, round_dir)[0], "UAT-03")
    assert third["status"] == "fail"
    assert len(third["unverified"]) == 1 and third["heldBack"] == []


def test_with_no_timeline_a_failed_assertion_is_unverified_and_held_back(tmp_path):
    script = Round(verdicts={"UAT-01-A1": {"A2": "fail"}}, no_timeline=["UAT-01-A1"])
    plan, round_dir = _round(tmp_path, script)
    first = _scenario(_evidence(plan, round_dir)[0], "UAT-01")
    assert first["status"] == "not judged"
    assert first["unverified"][0].endswith(
        f"no Genesys timeline to find its quote in (conversation {conversation('UAT-01-A1')})"
    )


def test_a_held_back_call_does_not_fail_a_scenario_its_other_calls_passed(tmp_path):
    # Three calls, two needed: two pass, the third fails on a misquote only.
    script = Round(verdicts={"UAT-01-A3": {"A2": "fail"}}, misquoted=["UAT-01-A3"])
    plan, round_dir = _round(tmp_path, script, ran=["UAT-01"], attempts=3)
    first = _scenario(_evidence(plan, round_dir)[0], "UAT-01")
    assert (first["status"], first["passed"], first["heldBack"]) == ("pass", 2, [3])


def test_a_scenario_short_of_passes_even_with_its_held_back_calls_still_fails(tmp_path):
    # Three calls, two needed: one fails on a confirmed quote, one on a misquote, one passes.
    script = Round(
        verdicts={"UAT-01-A1": {"A2": "fail"}, "UAT-01-A2": {"A2": "fail"}},
        misquoted=["UAT-01-A2"],
    )
    plan, round_dir = _round(tmp_path, script, ran=["UAT-01"], attempts=3)
    first = _scenario(_evidence(plan, round_dir)[0], "UAT-01")
    assert (first["status"], first["passed"], first["heldBack"]) == ("not judged", 1, [2])

    script = Round(
        verdicts={"UAT-01-A1": {"A2": "fail"}, "UAT-01-A2": {"A2": "fail"}},
        misquoted=["UAT-01-A3"],
    )
    (tmp_path / "again").mkdir()
    plan, round_dir = _round(tmp_path / "again", script, ran=["UAT-01"], attempts=3)
    first = _scenario(_evidence(plan, round_dir)[0], "UAT-01")
    assert (first["status"], first["heldBack"]) == ("fail", [])


def test_each_scenarios_judged_calls_carry_the_judges_version(tmp_path):
    plan, round_dir = _round(tmp_path)
    evidence, _ = _evidence(plan, round_dir)
    rules = (round_dir.parents[1] / "ava-spec.md").read_bytes()
    assert _scenario(evidence, "UAT-02")["judge"] == {
        "model": "gpt-realtime-2.1",
        "promptSha": voice_quotes.prompt_sha(),
        "rulesSha": hashlib.sha256(rules).hexdigest()[:12],
    }


def test_a_scenario_with_no_judged_call_has_no_judge_version(tmp_path):
    plan, round_dir = _round(tmp_path, judged=["UAT-01-A1"])
    evidence, _ = _evidence(plan, round_dir, unjudged=["UAT-02-A1"])
    assert _scenario(evidence, "UAT-02")["judge"] is None


def test_a_record_from_before_these_fields_still_prints(tmp_path):
    plan, round_dir = _round(tmp_path, Round(verdicts={"UAT-01-A1": {"A2": "fail"}}))
    evidence, _ = _evidence(plan, round_dir)
    old = dict(evidence)
    old["scenarios"] = [
        {k: v for k, v in s.items() if k not in ("judge", "unverified", "heldBack")}
        for s in evidence["scenarios"]
    ]
    assert voice_results.lines(old, "fail") == voice_results.lines(evidence, "fail")
