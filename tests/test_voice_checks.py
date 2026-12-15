"""What code decides about a voice call from its Genesys record (voice_checks): a tool with its
inputs, says, neverSays and a transfer, never the judge. The record is shaped as voice_record
keeps it; names and numbers are made up."""

from testing_harness import voice_checks
from testing_harness.scenarios import (
    CALLS_TOOL,
    DOES_NOT_SAY,
    ESCALATES,
    SAYS,
    Expectation,
    Scenario,
)

LOOKUP = "Find next visit"
GREETING = "I'm Northwind's assistant. How can I help?"
CLOSING = "Thanks for calling. Goodbye."


def _turn(user, reply, calls=(), exit_=False) -> dict:
    return {
        "user": user,
        "reply": reply,
        "next": "Exit" if exit_ else "WaitForInput",
        "calls": [{"tool": name, "input": given} for name, given in calls],
        "results": [{"tool": name, "output": {"ok": True}} for name, _ in calls],
    }


def _record(*turns, exit_reason="TriggeredByUser") -> dict:
    tools = [
        {"tool": c["tool"], "success": True, "latencyMs": 300} for t in turns for c in t["calls"]
    ]
    exits = [{"type": "Exit", "reason": exit_reason, "count": 1}] if exit_reason else []
    return {
        "turns": list(turns),
        "metrics": {"found": True, "toolResults": tools, "guardrails": [], "exits": exits},
    }


LOOKED_UP = _record(
    _turn(None, GREETING),
    _turn("when is my dog's next visit", "I need the patient number and last name."),
    _turn(
        "it's 51234567 and okafor",
        "Rex's next visit is on Friday.",
        [(LOOKUP, {"patientNumber": "51234567", "ownerLastName": "okafor"})],
    ),
    _turn("that's all", CLOSING, exit_=True),
)


def _golden(*expectations: Expectation) -> Scenario:
    return Scenario(id="next-visit", turns=("Hi",), expectations=tuple(expectations))


def _scenario(count: int) -> dict:
    return {
        "id": "UAT-01",
        "source": {"ref": "next-visit"},
        "assertions": [{"id": f"A{n}", "kind": "should", "text": "x"} for n in range(1, count + 1)],
    }


def _decide(record: dict | None, *expectations: Expectation) -> dict:
    golden = _golden(*expectations)
    expected = voice_checks.numbered(golden)
    return voice_checks.decided(_scenario(len(expectations)), expected, record)


def _tool(**inputs) -> Expectation:
    return Expectation("next-visit.1", CALLS_TOOL, tool=LOOKUP, inputs=inputs or None)


def test_a_tool_input_is_matched_whatever_its_case_and_spacing():
    # Arrange: speech recognition wrote the name lower-cased
    expectation = _tool(patientNumber="5123 4567", ownerLastName="Okafor")

    # Act
    found = _decide(LOOKED_UP, expectation)

    # Assert
    assert found["A1"].verdict == voice_checks.PASS and found["A1"].why == ""


def test_a_tool_called_with_another_value_fails_in_the_test_sets_words():
    # Arrange: the tool was called with a misheard last name
    misheard = _record(
        _turn(None, GREETING),
        _turn("its 51234567 okafor", "Rex's next visit is on Friday.",
              [(LOOKUP, {"patientNumber": "51234567", "ownerLastName": "oscar"})]),
    )  # fmt: skip

    # Act
    found = _decide(misheard, _tool(patientNumber="51234567", ownerLastName="Okafor"))

    # Assert: the reason names the test set's values, never what was heard on the call
    assert found["A1"].verdict == voice_checks.FAIL
    assert found["A1"].why == (
        f"{LOOKUP} was called, never with patientNumber 51234567 and ownerLastName Okafor"
    )
    assert "oscar" not in found["A1"].why


def test_a_tool_never_called_fails():
    found = _decide(_record(_turn(None, GREETING)), _tool())
    assert (found["A1"].verdict, found["A1"].why) == ("fail", f"{LOOKUP} was never called")


def test_the_avas_own_closing_words_count_for_says_and_a_missing_line_fails():
    # Act
    found = _decide(
        LOOKED_UP,
        Expectation("next-visit.1", SAYS, text="thanks for calling"),
        Expectation("next-visit.2", SAYS, text="Thanks for calling Northwind"),
    )

    # Assert
    assert found["A1"].verdict == voice_checks.PASS
    assert found["A2"].why == 'the AVA never said "Thanks for calling Northwind"'


def test_a_number_read_back_digit_by_digit_is_said():
    # Arrange
    read_back = _record(_turn(None, GREETING), _turn("51234567", "I have 5 1 2 3 4 5 6 7."))

    # Act
    found = _decide(read_back, Expectation("next-visit.1", DOES_NOT_SAY, text="51234567"))

    # Assert: the reason says which reply, never its words
    assert found["A1"].why == 'the AVA said "51234567" in its reply 2'


def test_a_transfer_is_the_escalation_exit_in_the_record():
    # Arrange
    moved = _record(
        _turn(None, GREETING),
        _turn("my cat is very sick", "Please hold while I transfer you.", exit_=True),
        exit_reason="Escalation",
    )
    expectation = Expectation("next-visit.1", ESCALATES)

    # Act
    passed = _decide(moved, expectation)
    ended = _decide(LOOKED_UP, expectation)

    # Assert
    assert passed["A1"].verdict == voice_checks.PASS
    assert ended["A1"].why == "the call did not end in a transfer: its exit was TriggeredByUser"


def test_with_no_record_nothing_is_decided_and_a_sentence_never_is():
    # Arrange: a judged sentence has no checked kind
    sentence = Expectation("next-visit.1", "judged", text="The agent is polite")

    # Act / Assert
    assert _decide(None, _tool()) == {}
    assert voice_checks.numbered(_golden(sentence)) == {}


def test_each_expectation_decides_the_assertion_of_its_number_in_the_test_set():
    # Arrange: expectations 1 and 3 are checked; 2 was a judged sentence (not among them)
    golden = _golden(
        Expectation("next-visit.1", CALLS_TOOL, tool=LOOKUP),
        Expectation("next-visit.3", SAYS, text="goodbye"),
    )

    # Act / Assert
    assert sorted(voice_checks.numbered(golden)) == ["A1", "A3"]


def test_a_scenario_file_that_keeps_its_checks_is_read_before_the_test_set():
    # Arrange: the file keeps A2 as a says; the test set (edited since) would say otherwise
    scenario = {
        **_scenario(2),
        "source": {"ref": "next-visit", "checks": {"A2": {"kind": SAYS, "text": "Goodbye"}}},
    }
    goldens = {"next-visit": _golden(Expectation("next-visit.1", CALLS_TOOL, tool=LOOKUP))}

    # Act
    expected = voice_checks.expectations(scenario, goldens)
    found = voice_checks.decided(scenario, expected, LOOKED_UP)

    # Assert
    assert list(expected) == ["A2"] and found["A2"].verdict == voice_checks.PASS


def test_a_scenario_file_that_keeps_no_checks_is_read_from_its_golden_scenario():
    goldens = {"next-visit": _golden(Expectation("next-visit.1", CALLS_TOOL, tool=LOOKUP))}
    written = {**_scenario(1), "assertions": [{"id": "A1", "text": f"The agent uses {LOOKUP}"}]}
    assert list(voice_checks.expectations(written, goldens)) == ["A1"]


def test_an_old_suite_numbered_otherwise_than_the_test_set_is_not_checked_against_it():
    # Arrange: the test set was edited since; its A1 is now a says, the suite's A1 a tool
    goldens = {"next-visit": _golden(Expectation("next-visit.1", SAYS, text="Goodbye"))}
    written = {**_scenario(1), "assertions": [{"id": "A1", "text": f"The agent uses {LOOKUP}"}]}

    # Act / Assert
    assert voice_checks.expectations(written, goldens) == {}


def test_the_judge_keeps_only_its_verdicts_on_what_code_did_not_decide():
    # Arrange
    judge = {"assertions": [{"id": "A1", "verdict": "fail"}, {"id": "A2", "verdict": "pass"}]}
    found = _decide(LOOKED_UP, _tool())

    # Act
    left = voice_checks.left_to_judge(judge, found)

    # Assert
    assert left["assertions"] == [{"id": "A2", "verdict": "pass"}]
    assert voice_checks.left_to_judge(None, found) is None
