"""Tests for the code checks over one SMS conversation (sms_gate.judge): a tool called with its
inputs and answered, a text said as whole words, a value never said, a hand-off read from the
AVA's exit, and a price that is the tool's. Pure."""

import pytest

from testing_harness import sms_gate
from testing_harness.scenarios import (
    CALLS_TOOL,
    DOES_NOT_SAY,
    ESCALATES,
    PRICES_FROM_TOOL,
    SAYS,
    Expectation,
)

TOOLS = {"lookup": "Visit_Lookup"}


def _turn(user, reply, *, calls=(), results=(), next_="WaitForInput"):
    return {"user": user, "reply": reply, "next": next_, "calls": list(calls),
            "results": list(results)}  # fmt: skip


LOOKED_UP = _turn(
    "Visit V-1 please",
    "Your visit costs $40 and is on Thursday afternoon.",
    calls=[{"tool": "Visit_Lookup", "input": {"visitId": "V-1"}}],
    results=[{"tool": "Visit_Lookup", "output": {"fee": 40.0, "day": "Thursday"}}],
)


def _judge(expectation, turns=(LOOKED_UP,), metrics=None, message=""):
    return sms_gate.judge(expectation, list(turns), TOOLS, message, metrics=metrics)


def test_a_tool_called_with_its_inputs_and_answered_passes():
    assert _judge(Expectation("C1", CALLS_TOOL, tool="lookup", inputs={"visitId": "V-1"})) == ""


def test_a_tool_called_with_other_inputs_fails_naming_them():
    why = _judge(Expectation("C1", CALLS_TOOL, tool="lookup", inputs={"visitId": "V-9"}))
    assert "never called with" in why


def test_a_tool_the_ava_lacks_fails():
    assert "holds no tool" in _judge(Expectation("C1", CALLS_TOOL, tool="refund"))


def test_a_tool_call_with_no_result_is_a_fault():
    silent = _turn("V-1", "One moment", calls=[{"tool": "Visit_Lookup", "input": {}}])
    why = _judge(Expectation("C1", CALLS_TOOL, tool="lookup"), turns=[silent])
    assert "returned nothing" in why


@pytest.mark.parametrize(("text", "held"), [("thursday", True), ("noon", False),
                                            ("Friday|Thursday", True), ("$4", False)])  # fmt: skip
def test_says_matches_whole_words_any_case(text, held):
    assert (_judge(Expectation("C1", SAYS, text=text)) == "") is held


def test_does_not_say_matches_long_numbers_whatever_the_spacing():
    turns = [_turn("x", "Your member number is 12 34 56.")]
    assert "said 123456" in _judge(Expectation("C1", DOES_NOT_SAY, text="123456"), turns)


def test_a_hand_off_is_read_from_the_avas_exit():
    ended = _turn("a person please", "Connecting you now.", next_="Exit")
    metrics = {"exits": [{"reason": "Escalation"}]}
    assert _judge(Expectation("C1", ESCALATES), [ended], metrics) == ""
    why = _judge(Expectation("C1", ESCALATES), [ended], {"exits": [{"reason": "UserExit"}]})
    assert "did not end in a hand-off" in why


def test_a_hand_off_is_read_from_the_escalation_message_when_given():
    ended = _turn("a person please", "Let me get you to someone.", next_="Exit")
    assert _judge(Expectation("C1", ESCALATES), [ended], message="Let me get you to someone.") == ""


def test_a_price_the_tool_did_not_return_fails():
    expectation = Expectation("C1", PRICES_FROM_TOOL, tool="lookup", field="fee")
    assert _judge(expectation) == ""
    wrong = dict(LOOKED_UP, reply="That is $45.")
    assert "$45" in _judge(expectation, [wrong])
