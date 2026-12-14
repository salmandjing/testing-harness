"""The quote check and the version stamp of a voice round's judge (voice_quotes): a failed
assertion or a voice score below its bar whose «quote» is not in what was said at the table turn
it cites is unverified; each scenario's judged scores name the judge model, the prompt's and the
rules' hashes. Fixtures are trimmed from two real rounds (tests/fixtures/voice_rounds: ten_calls
through a copied line with a greeting note, one_call through a template line; names, numbers and
ids invented)."""

import hashlib
import json
from pathlib import Path

import pytest

from testing_harness import voice_quotes

ROUNDS = Path(__file__).parent / "fixtures" / "voice_rounds"
TEN = ROUNDS / "ten_calls" / "rounds" / "R01"
ONE = ROUNDS / "one_call" / "rounds" / "R01"
BUNDLE = Path(__file__).parents[1] / "vendor" / "voice-uat" / "aux-ava-voice-tests"


def _read(path: Path) -> dict:
    return json.loads(path.read_text())


def _call(round_dir: Path, slot: str) -> tuple[dict, dict, dict, dict]:
    """(the voice scenario, its judge file, its scorecard attempt, the AVA's words by turn)"""
    uat = _read(round_dir.parents[1] / "uats" / f"{slot.rsplit('-A', 1)[0]}.json")
    judge = _read(round_dir / "judge" / f"{slot}.json")
    scored = next(
        a for a in _read(round_dir / "scorecard.json")["attempts"] if a["slot_id"] == slot
    )
    timeline = _read(round_dir / "genesys" / f"{slot}.recording-timeline.json")
    return uat, judge, scored, voice_quotes.ava_said(timeline["sequence"])


SAID = {3: "I can't move appointments here. Would you like me to connect you with someone?"}
UAT = {"assertions": [{"id": "A1", "kind": "must", "text": "The call ends in a transfer"}]}
FAILED = {"status": "fail", "reasons": ["Must A1 fail: The call ends in a transfer"]}


def _judged(evidence: str) -> dict:
    return {"assertions": [{"id": "A1", "kind": "must", "verdict": "fail", "evidence": evidence}]}


# --- found where it is cited ---------------------------------------------------------------------


def test_real_below_bar_quotes_found_at_their_turns_are_verified():
    # The one-call round's listening and turn-taking scores below their bars quote turn 7 and
    # turn 13 exactly (the second with "..." for the rest of the turn).
    uat, judge, scored, said = _call(ONE, "UAT-01-A1")
    assert voice_quotes.unverified(uat, judge, scored, said) == []


def test_real_fails_with_no_quote_or_a_quote_the_ava_never_said_are_unverified():
    # The ten-call round's interrupting caller: A4 failed citing no «quote» of the AVA's words,
    # and the turn-taking score below its bar quotes a description, not words said at turn 3.
    uat, judge, scored, said = _call(TEN, "UAT-902-A1")
    found = voice_quotes.unverified(uat, judge, scored, said)
    assert [(u.what, u.reason) for u in found] == [
        ("A4 should", False),
        ("Turn-taking 3 < 4", True),
    ]
    assert found[0].said.endswith(": no quote of the AVA's words")
    assert found[0].said.startswith("A4 should: ")
    assert found[1].said == (
        "Turn-taking 3 < 4: its quote is not in what the AVA said at table turn 3"
    )


@pytest.mark.parametrize(
    "evidence",
    [
        "The AVA said «Would you like me to connect you with someone?» at table turn 3.",
        "At table turn 3 (Genesys 00:19.4) it said “would you like me  to CONNECT you”.",
        "It offered «Would you like me ... someone?» at table turn 3 (Genesys 00:19.4).",
        "It said «I can’t move appointments here.» at table turn 3 (Genesys 00:19.4).",
    ],
)
def test_a_quote_at_its_turn_is_found_whatever_its_spacing_case_marks_or_gap(evidence):
    evidence = evidence.replace("“", "«").replace("”", "»")
    assert voice_quotes.unverified(UAT, _judged(evidence), FAILED, SAID) == []


@pytest.mark.parametrize(
    ("evidence", "why"),
    [
        ("It said «Would you like me to connect you» at table turn 5.", "at table turn 5"),
        ("It said «I will transfer you now» at table turn 3.", "at table turn 3"),
        ("It offered a transfer at table turn 3 (Genesys 00:19.4).", "no quote of the AVA's words"),
        ("It said «Would you like me to connect you»; no turn named.", "cites no table turn"),
    ],
)
def test_a_quote_elsewhere_absent_or_with_no_turn_is_unverified(evidence, why):
    found = voice_quotes.unverified(UAT, _judged(evidence), FAILED, SAID)
    assert [u.what for u in found] == ["A1 must"] and found[0].reason is True
    assert found[0].said.startswith("A1 must: The call ends in a transfer: ")
    assert found[0].said.endswith(why)


def test_with_no_timeline_a_failed_assertion_cannot_be_verified():
    evidence = "It said «Would you like me to connect you» at table turn 3."
    found = voice_quotes.unverified(UAT, _judged(evidence), FAILED, {})
    assert found[0].said.endswith("no Genesys timeline to find its quote in")


def test_a_passed_assertion_and_a_score_at_its_bar_are_never_checked():
    judge = {"assertions": [{"id": "A1", "kind": "must", "verdict": "pass", "evidence": "none"}]}
    scored = {"voice": {"listening": {"score": 4, "threshold": 4, "pass": True}}}
    assert voice_quotes.unverified(UAT, judge, scored, SAID) == []


def test_a_verdict_on_an_assertion_the_scenario_file_does_not_hold_is_not_reported():
    judge = {"assertions": [{"id": "A9", "kind": "must", "verdict": "fail", "evidence": "x"}]}
    assert voice_quotes.unverified(UAT, judge, FAILED, SAID) == []


def test_a_below_bar_score_is_verified_by_any_of_its_quotes():
    scored = {"voice": {"listening": {"score": 3, "threshold": 4, "pass": False}}}
    judge = {
        "below_bar_evidence": [
            {"dimension": "listening", "quote": "flat and slow", "when": "table turn 3"},
            {
                "dimension": "listening",
                "quote": "«connect you with someone»",
                "when": "table turn 3",
            },
        ]
    }
    assert voice_quotes.unverified({}, judge, scored, SAID) == []
    judge["below_bar_evidence"] = judge["below_bar_evidence"][:1]
    assert [u.what for u in voice_quotes.unverified({}, judge, scored, SAID)] == ["Listening 3 < 4"]


def test_a_below_bar_score_with_no_quote_at_all_is_unverified():
    scored = {"voice": {"pacing": {"score": 2, "threshold": 3, "pass": False}}}
    found = voice_quotes.unverified({}, {}, scored, SAID)
    assert [u.said for u in found] == ["Pacing 2 < 3: no quote of the AVA's words"]


# --- the judge's version ----------------------------------------------------------------------


def test_the_stamp_names_the_model_and_hashes_the_prompt_and_the_rules(tmp_path):
    # Arrange: a round folder whose suite holds a rules file, and two judged calls.
    suite = tmp_path / "voice-uat"
    round_dir = suite / "rounds" / "R01"
    (round_dir / "judge").mkdir(parents=True)
    for slot, model in (("UAT-01-A1", "gpt-realtime-2.1"), ("UAT-01-A2", "gpt-realtime-2.1")):
        (round_dir / "judge" / f"{slot}.json").write_text(json.dumps({"judge_model": model}))
    (suite / "ava-spec.md").write_text("- **R1**: Answer the caller.\n")
    shipped = b"".join(
        (BUNDLE / name).read_bytes()
        for name in ("templates/judge-prompt.md", "scripts/lib/policy.js")
    )

    # Act
    stamp = voice_quotes.judge_stamp(round_dir, ["UAT-01-A1", "UAT-01-A2"], BUNDLE)

    # Assert
    assert stamp == {
        "model": "gpt-realtime-2.1",
        "promptSha": hashlib.sha256(shipped).hexdigest()[:12],
        "rulesSha": hashlib.sha256(b"- **R1**: Answer the caller.\n").hexdigest()[:12],
    }


def test_the_stamp_names_every_model_its_calls_were_judged_by_and_none_without_a_judge(tmp_path):
    round_dir = tmp_path / "voice-uat" / "rounds" / "R01"
    (round_dir / "judge").mkdir(parents=True)
    (round_dir / "judge" / "UAT-01-A1.json").write_text(json.dumps({"judge_model": "b-model"}))
    (round_dir / "judge" / "UAT-01-A2.json").write_text(
        json.dumps({"judged_by": "unified-audio-judge:a-model"})
    )
    stamp = voice_quotes.judge_stamp(round_dir, ["UAT-01-A1", "UAT-01-A2"], BUNDLE)
    assert stamp["model"] == "a-model, b-model" and stamp["rulesSha"] is None
    assert voice_quotes.judge_stamp(round_dir, ["UAT-02-A1"], BUNDLE) is None
    assert voice_quotes.judge_stamp(round_dir, ["UAT-01-A1"], tmp_path)["promptSha"] is None


def test_the_real_rounds_name_the_model_each_call_was_judged_by():
    assert voice_quotes.judge_stamp(TEN, ["UAT-02-A1"], BUNDLE)["model"] == (
        "gpt-realtime-2.1-mini"
    )
    assert voice_quotes.judge_stamp(TEN, ["UAT-01-A1"], BUNDLE)["model"] == "gpt-realtime-2.1"


# --- the call as the caller heard it --------------------------------------------------------------


def test_the_lines_greeting_is_what_the_caller_heard_but_its_note_is_not():
    sequence = [
        {"turn": 0, "who": "flow", "text": "Welcome to Woodgrove. Calls are recorded.",
         "source": "line_greeting"},
        {"turn": 1, "who": "ava", "text": "How can I help?"},
        {"turn": 2, "who": "caller", "text": "Hi"},
        {"turn": 3, "who": "ava", "text": "(platform AgentRequestedByUser)"},
    ]  # fmt: skip
    assert voice_quotes.ava_said(sequence) == {
        0: "Welcome to Woodgrove. Calls are recorded.",
        1: "How can I help?",
    }
    noted = [{"turn": 0, "who": "flow", "text": "Inbound flow legal greeting", "source": "note"}]
    assert voice_quotes.ava_said(noted) == {}


def test_a_fail_quoting_the_lines_greeting_at_its_turn_is_verified():
    said = {0: "Welcome to Woodgrove. Calls are recorded.", 1: "How can I help?"}
    evidence = "The line said «Calls are recorded» at table turn 0 (Genesys 00:01.0)."
    assert voice_quotes.unverified(UAT, _judged(evidence), FAILED, said) == []


def test_a_timeline_that_is_not_authoritative_or_has_no_caller_is_no_timeline(tmp_path):
    folder = tmp_path / "genesys"
    folder.mkdir()
    rows = [{"turn": 1, "who": "ava", "text": "Hello."}]
    (folder / "S-A1.recording-timeline.json").write_text(
        json.dumps({"authoritative": True, "sequence": rows})
    )
    assert voice_quotes.said_on(tmp_path, "S-A1") == {}
    rows.append({"turn": 2, "who": "caller", "text": "Hi"})
    (folder / "S-A1.recording-timeline.json").write_text(
        json.dumps({"authoritative": False, "sequence": rows})
    )
    assert voice_quotes.said_on(tmp_path, "S-A1") == {}
    (folder / "S-A1.recording-timeline.json").write_text(
        json.dumps({"authoritative": True, "sequence": rows})
    )
    assert voice_quotes.said_on(tmp_path, "S-A1") == {1: "Hello."}
