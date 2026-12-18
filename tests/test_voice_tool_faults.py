"""A tool that fails on a voice call (Genesys records the call and nothing came back): the tool
checks it kept the call from testing read "blocked", never an AVA fail, and say why; the call
reads incomplete. The round is the kit's fake (fixtures/voice/voice_round_kit.py): UAT-01 must
use Visit lookup (A1)."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from voice_kit import _launch

from test_voice_results import _round, _scenario
from test_voice_results_experience import _evidence_g, _goldens
from testing_harness import customer_results, voice_checks, voice_record
from testing_harness.scenarios import CALLS_TOOL, Expectation


@pytest.fixture(autouse=True)
def launcher(monkeypatch):
    _launch(monkeypatch)


def _faulted(round_dir: Path, slot: str, tool: str) -> None:
    """A record where the AVA called `tool`, nothing came back, and it went on to hand off."""
    turns = [
        {"user": "hi", "reply": "Hello.", "next": "WaitForInput", "calls": [], "results": []},
        {
            "user": "my name",
            "reply": "Something went wrong.",
            "next": "WaitForInput",
            "calls": [{"tool": tool, "input": {"name": "x"}}],
            "results": [],
        },
        {"user": "ok", "reply": "I'll connect you.", "next": "Exit", "calls": [], "results": []},
    ]
    metrics = {
        "found": True,
        "toolResults": [{"tool": tool, "success": None, "latencyMs": 600}],
        "exits": [{"reason": "Escalation"}],
    }
    voice_record.path(round_dir, slot).write_text(
        json.dumps({"sessionId": "s", "turns": turns, "metrics": metrics})
    )


def _record(tool: str, last: bool = False) -> dict:
    """A record where `tool` returned nothing, then (unless `last`) the AVA went on to a turn."""
    turns = [{"reply": "One moment.", "calls": [{"tool": tool, "input": {}}], "results": []}]
    if not last:
        turns.append({"reply": "I'll connect you.", "calls": [], "results": []})
    return {"turns": turns, "metrics": {"found": True, "toolResults": [{"tool": tool}]}}


def _one(tool: str) -> dict:
    return {"A1": Expectation(criterion_id="x.1", kind=CALLS_TOOL, tool=tool)}


SCENARIO = {"assertions": [{"id": "A1", "kind": "must", "text": "The agent uses Visit lookup"}]}


def test_a_tool_that_returned_nothing_is_blocked_with_why():
    found = voice_checks.decided(SCENARIO, _one("Visit lookup"), _record("Visit lookup"))

    assert found["A1"].verdict == voice_checks.BLOCKED
    assert found["A1"].why == "Visit lookup was called, but it returned nothing"


def test_a_tool_never_reached_after_another_failed_is_blocked_and_names_it():
    found = voice_checks.decided(SCENARIO, _one("Visit lookup"), _record("Member check"))

    assert found["A1"].verdict == voice_checks.BLOCKED
    assert found["A1"].why == (
        "Visit lookup was never called, after Member check failed (returned nothing)"
    )


def test_with_no_tool_fault_a_tool_never_called_still_fails():
    record = {"turns": [{"reply": "Hi.", "calls": []}], "metrics": {"found": True}}

    found = voice_checks.decided(SCENARIO, _one("Visit lookup"), record)

    assert found["A1"].verdict == voice_checks.FAIL


def test_a_tool_that_failed_only_at_the_end_and_is_not_expected_blocks_nothing():
    # a log of how the call ended, failing in the last turn, after the AVA already handed off
    found = voice_checks.decided(SCENARIO, _one("Visit lookup"), _record("Log call", last=True))

    assert found["A1"].verdict == voice_checks.FAIL
    assert found["A1"].why == "Visit lookup was never called"


def test_faulted_names_each_blocking_tool_once():
    assert voice_checks.faulted(_record("Member check")) == ["Member check returned nothing"]
    assert voice_checks.faulted(_record("Log call", last=True)) == []
    assert voice_checks.faulted(None) == []


def test_a_call_a_tool_failure_blocked_reads_incomplete_with_why(tmp_path):
    # Arrange: the judge passed everything; Member check returned nothing, Visit lookup never ran
    plan, round_dir = _round(tmp_path)
    _faulted(round_dir, "UAT-01-A1", "Member check")

    # Act
    evidence, passed = _evidence_g(plan, round_dir, _goldens())

    # Assert: neither a pass nor an AVA fail, and the reason is on the line
    first = _scenario(evidence, "UAT-01")
    assert first["status"] == "incomplete" and passed is False
    assert any(
        f.startswith("A1 blocked: ")
        and "; found: Visit lookup was never called, after Member check failed (returned nothing)"
        in f
        for f in first["findings"]
    )
    assert any(
        f.startswith(
            "a tool failed, so the call could not test what comes after it: Member "
            "check returned nothing"
        )
        for f in first["findings"]
    )


def test_the_customer_reads_why_a_check_failed_or_was_blocked():
    failed = "A2 must: The agent uses get_care_team; found: get_care_team was never called"
    blocked = (
        "A1 blocked: The agent uses verify_identity; found: verify_identity was called, but it "
        "returned nothing (conversation c-1)"
    )

    assert customer_results.voice_said(failed) == (
        "Expected, not met: the agent uses get_care_team (get_care_team was never called)."
    )
    assert customer_results.voice_said(blocked) == (
        "Not tested on this call, a tool failed first: the agent uses verify_identity "
        "(verify_identity was called, but it returned nothing)."
    )


def test_a_tool_name_is_never_capitalised_for_the_customer():
    assert customer_results.first_sentence("verify_identity was never called") == (
        "verify_identity was never called."
    )


def test_wrong_inputs_stay_a_fail_whatever_else_failed():
    # Member check times out first; the AVA then calls Visit lookup with the wrong visit
    record = {
        "turns": [
            {"reply": "One moment.", "calls": [{"tool": "Member check", "input": {}}]},
            {
                "reply": "Here it is.",
                "calls": [{"tool": "Visit lookup", "input": {"visit": "V-9"}}],
                "results": [{"tool": "Visit lookup"}],
            },
            {"reply": "Bye.", "calls": []},
        ],
        "metrics": {
            "found": True,
            "toolResults": [
                {"tool": "Member check"},
                {"tool": "Visit lookup", "success": True},
            ],
        },
    }
    wanted = {
        "A1": Expectation(
            criterion_id="x.1", kind=CALLS_TOOL, tool="Visit lookup", inputs={"visit": "V-7"}
        )
    }

    found = voice_checks.decided(SCENARIO, wanted, record)

    assert found["A1"].verdict == voice_checks.FAIL
