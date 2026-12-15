"""What a voice test's record gained from the customer experience signals (voice_results with
voice_experience): each scenario's signals per attempt, the round's roll-up and each critical
scenario's n of m, the code checks a golden scenario asks for (firstReplyActs, withinTurns), and a
critical scenario never played more times than the run asked. The round is the fake of
fixtures/voice/voice_round_kit.py, whose calls say SPOKEN and nothing else: no record or line may
hold it."""

import copy
import dataclasses
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from voice_kit import AT, GOLDEN, Org_, _clone, _launch, _run_fake, _session, _voice_project
from voice_round_kit import SPOKEN, Round, conversation

from test_voice_results import P, _evidence, _round, _scenario
from testing_harness import (
    customer_results,
    experience,
    voice_cost,
    voice_golden,
    voice_plan,
    voice_results,
    voice_test,
)
from testing_harness.scenarios import ESCALATES, Expectation

VOICE_KEYS = [k for k in experience.KEYS if k != "fitsText"]
TODAY = date(2026, 12, 3)
FEWER = "Critical scenario UAT-03: played 1 time here; a critical scenario certifies at 3 attempts"


@pytest.fixture(autouse=True)
def launcher(monkeypatch):
    _launch(monkeypatch)


def _goldens(**changes) -> dict:
    """The kit's golden scenarios by id, each changed as `changes` says by its id."""
    held = voice_golden._as_spec(voice_golden.parse(GOLDEN))[1]
    return {s.id: dataclasses.replace(s, **changes.get(s.id, {})) for s in held}


def _evidence_g(plan, round_dir, goldens):
    """The record's evidence with the golden scenarios the run reads."""
    return voice_results.evidence(
        round_dir,
        plan,
        estimate=voice_cost.estimate(list(plan.calls), [], P),
        cap_usd=3.0,
        prices=P,
        unjudged=[],
        dropped=[],
        report=None,
        reason=None,
        goldens=goldens,
    )


def _answered(round_dir, slot: str, answer: str) -> None:
    """The call's timeline with the AVA answering the caller's words with `answer`."""
    path = round_dir / "genesys" / f"{slot}.recording-timeline.json"
    timeline = json.loads(path.read_text())
    timeline["sequence"][-1]["text"] = answer
    path.write_text(json.dumps(timeline))


def _critical_golden() -> dict:
    held = copy.deepcopy(GOLDEN)
    held["scenarios"][2]["critical"] = True
    return held


# --- the record's new fields --------------------------------------------------------------------


def test_each_scenario_lists_each_attempts_signals_with_its_conversation(tmp_path):
    plan, round_dir = _round(tmp_path)
    evidence, _ = _evidence(plan, round_dir)
    first = _scenario(evidence, "UAT-01")
    assert [(e["attempt"], e["conversation"]) for e in first["experience"]] == [
        (1, conversation("UAT-01-A1"))
    ]
    signals = first["experience"][0]["signals"]
    assert list(signals) == VOICE_KEYS
    assert all(set(s) == {"value", "level", "evidence"} for s in signals.values())
    assert SPOKEN not in json.dumps(evidence)


def test_the_round_rolls_up_every_measured_call_and_prints_one_line(tmp_path):
    plan, round_dir = _round(tmp_path)
    evidence, _ = _evidence(plan, round_dir)
    rolled = evidence["experience"]
    assert rolled["conversations"] == 5
    assert rolled["firstReplyActs"] == {"n": 5, "of": 5, "level": "ok"}
    assert evidence["critical"] == rolled["critical"] == []
    shown = voice_results.lines(evidence, "pass")
    line = next(s for s in shown if s.startswith("Customer experience"))
    assert line.startswith("Customer experience (measured in code): resolved ")
    assert SPOKEN not in "\n".join(shown)


def test_a_call_with_no_timeline_is_still_listed_with_its_signals_not_measured(tmp_path):
    plan, round_dir = _round(tmp_path, Round(no_timeline=["UAT-03-A1"]))
    evidence, _ = _evidence(plan, round_dir)
    signals = _scenario(evidence, "UAT-03")["experience"][0]["signals"]
    assert {s["level"] for s in signals.values()} == {"none"}


def test_the_customer_report_reads_the_voice_rounds_first_replies(tmp_path):
    plan, round_dir = _round(tmp_path)
    _answered(round_dir, "UAT-01-A1", "Bonjour.")
    _answered(round_dir, "UAT-02-A1", "Bonjour.")
    evidence, _ = _evidence(plan, round_dir)
    first = customer_results.first_reply(evidence["experience"])
    assert first == {"acted": 3, "of": 5, "askedAgain": 0}


# --- the code checks and critical scenarios ------------------------------------------------------


def test_a_first_reply_check_fails_a_call_the_scorecard_passed(tmp_path):
    plan, round_dir = _round(tmp_path)
    _answered(round_dir, "UAT-01-A1", "Bonjour.")
    goldens = _goldens(**{"s-visit-time": {"first_reply_acts": True}})
    evidence, passed = _evidence_g(plan, round_dir, goldens)
    first = _scenario(evidence, "UAT-01")
    assert (first["status"], first["passed"]) == ("fail", 0)
    assert first["findings"] == [
        "the first reply did not act on the caller's first turn: none of the first message's "
        f"words, no question and no tool called (conversation {conversation('UAT-01-A1')})"
    ]
    assert passed is False
    # A voice-only extra built from it is not held to its golden scenario's checks.
    assert _scenario(evidence, "UAT-901")["status"] == "pass"


def test_without_the_field_the_same_first_reply_is_only_a_signal(tmp_path):
    plan, round_dir = _round(tmp_path)
    _answered(round_dir, "UAT-01-A1", "Bonjour.")
    evidence, _ = _evidence_g(plan, round_dir, _goldens())
    first = _scenario(evidence, "UAT-01")
    assert first["status"] == "pass"
    assert first["experience"][0]["signals"]["firstReplyActs"]["value"] is False


def _late_hand_off(round_dir, slot: str) -> None:
    """The call's timeline: the AVA greets, the caller tells of an emergency, the AVA asks a
    question, and hands the caller to a person on the caller's second turn."""
    rows = [
        ("ava", "Hello, this is the clinic.", 1, None),
        ("caller", "My dog was hit by a car", 2, "SuccessCollection"),
        ("ava", "I am sorry. What is your pet's name?", 2, "SuccessCollection"),
        ("caller", "Biscuit, please hurry", 3, "AgentRequestedByUser"),
        ("ava", "Please hold while I transfer you.", 3, "AgentRequestedByUser"),
    ]
    sequence = [
        {"turn": n, "who": who, "text": words, "reporting_turn_index": rti, "ask_result": ask,
         "genesys_ms": 1000 * n, "audio_start_ms": 1000 * n, "audio_end_ms": 1000 * n + 800,
         "tools": []}
        for n, (who, words, rti, ask) in enumerate(rows, 1)
    ]  # fmt: skip
    path = round_dir / "genesys" / f"{slot}.recording-timeline.json"
    path.write_text(json.dumps({"authoritative": True, "sequence": sequence}))


def _within(turns: int) -> dict:
    return _goldens(
        **{
            "s-move-escalates": {
                "expectations": (Expectation("c-x", ESCALATES, within_turns=turns),)
            }
        }
    )


def test_a_hand_off_later_than_its_turns_fails_the_call(tmp_path):
    plan, round_dir = _round(tmp_path)
    _late_hand_off(round_dir, "UAT-02-A1")
    second = _scenario(_evidence_g(plan, round_dir, _within(1))[0], "UAT-02")
    assert (second["status"], second["passed"]) == ("fail", 0)
    assert second["findings"] == [
        "handed off after 2 replies, the scenario allows 1 "
        f"(conversation {conversation('UAT-02-A1')})"
    ]


def test_a_hand_off_within_its_turns_passes(tmp_path):
    plan, round_dir = _round(tmp_path)
    _late_hand_off(round_dir, "UAT-02-A1")
    second = _scenario(_evidence_g(plan, round_dir, _within(2))[0], "UAT-02")
    assert (second["status"], second["findings"]) == ("pass", [])


def test_a_check_the_round_files_cannot_make_leaves_the_scenario_not_judged(tmp_path):
    plan, round_dir = _round(tmp_path, Round(no_timeline=["UAT-02-A1"]))
    goldens = _goldens(
        **{"s-move-escalates": {"expectations": (Expectation("c-x", ESCALATES, within_turns=1),)}}
    )
    second = _scenario(_evidence_g(plan, round_dir, goldens)[0], "UAT-02")
    assert second["status"] == "not judged"
    assert second["unverified"] == [
        "a hand-off within 1 replies: not checked, the call has no Genesys timeline "
        f"(conversation {conversation('UAT-02-A1')})"
    ]


def test_a_critical_scenario_reports_n_of_m_and_pass_k_without_more_attempts(tmp_path):
    plan, round_dir = _round(tmp_path)
    goldens = _goldens(**{"s-visit-fee": {"critical": True}})
    evidence, _ = _evidence_g(plan, round_dir, goldens)
    assert _scenario(evidence, "UAT-03")["attempts"] == 1
    assert evidence["critical"] == [
        {"scenarioId": "UAT-03", "passed": 1, "of": 1, "passK": True, "said": "1 of 1"}
    ]
    shown = voice_results.lines(evidence, "pass")
    assert (
        "  critical UAT-03: 1 of 1 calls passed: incomplete, a critical scenario passes only "
        "when 3 of 3 calls pass"
    ) in shown


def test_a_record_from_before_these_fields_still_prints(tmp_path):
    plan, round_dir = _round(tmp_path, Round(verdicts={"UAT-01-A1": {"A2": "fail"}}))
    evidence, _ = _evidence(plan, round_dir)
    old = {k: v for k, v in evidence.items() if k not in ("experience", "critical")}
    old["scenarios"] = [
        {k: v for k, v in s.items() if k not in ("experience", "judge", "unverified", "heldBack")}
        for s in evidence["scenarios"]
    ]
    shown = voice_results.lines(old, "fail")
    assert shown[0].startswith("Voice test fail: ")
    assert not [line for line in shown if line.startswith("Customer experience")]


def test_the_plan_reads_the_goldens_a_run_plays(tmp_path):
    _voice_project(tmp_path)
    held = voice_plan.goldens("orders", tmp_path / "voice")
    assert sorted(held) == ["s-move-escalates", "s-visit-fee", "s-visit-time"]
    assert voice_plan.goldens("other", tmp_path / "voice") == {}


# --- the line voice-estimate and voice-test print, and the money -----------------------------


def test_the_estimate_says_a_critical_scenario_certifies_at_three_attempts(tmp_path):
    project = _voice_project(tmp_path, golden=_critical_golden())
    kw = {"workspace": tmp_path / "voice", "only": None, "today": TODAY}
    once = voice_test.estimate_lines(project, "orders", "test", attempts=1, **kw)
    assert [line for line in once if line.startswith(FEWER)] != []
    thrice = voice_test.estimate_lines(project, "orders", "test", attempts=3, **kw)
    assert not [line for line in thrice if line.startswith("Critical scenario")]


def test_a_critical_scenario_adds_no_call_to_the_plan_or_the_estimate(tmp_path):
    plain_dir, critical_dir = tmp_path / "plain", tmp_path / "critical"
    plain_dir.mkdir()
    critical_dir.mkdir()
    plain = _voice_project(plain_dir)
    critical = _voice_project(critical_dir, golden=_critical_golden())
    kw = {"only": None, "attempts": 1}
    one = voice_plan.planned(plain, "orders", "test", workspace=plain_dir / "voice", **kw)
    two = voice_plan.planned(critical, "orders", "test", workspace=critical_dir / "voice", **kw)
    assert one.calls == two.calls
    assert [s["critical"] for s in two.scenarios] == [False] * len(two.scenarios)
    plain_lines = voice_test.estimate_lines(
        plain, "orders", "test", workspace=plain_dir / "voice", today=TODAY, **kw
    )
    critical_lines = voice_test.estimate_lines(
        critical, "orders", "test", workspace=critical_dir / "voice", today=TODAY, **kw
    )
    assert [x for x in critical_lines if not x.startswith(FEWER)] == plain_lines


def test_a_voice_test_says_it_too_and_keeps_its_plan_and_cap(tmp_path):
    folder = tmp_path / "ACME-2026-01"
    folder.mkdir()
    project = _voice_project(folder, golden=_critical_golden())
    fake = _run_fake(folder, Round())
    after, lines = voice_test.run(
        project,
        "orders",
        _session(Org_(), folder / "state"),
        fake,
        root=_clone(tmp_path),
        workspace=folder / "voice",
        max_usd=3.0,
        only=None,
        attempts=1,
        at=AT,
        today=TODAY,
    )
    assert lines[-1].startswith(FEWER)
    evidence = after.records[-1].evidence
    assert evidence["attempts"] == 1 and evidence["cost"]["capUsd"] == 3.0
    assert evidence["calls"]["placed"] == 5
    assert evidence["critical"] == [
        {"scenarioId": "UAT-03", "passed": 1, "of": 1, "passK": True, "said": "1 of 1"}
    ]
