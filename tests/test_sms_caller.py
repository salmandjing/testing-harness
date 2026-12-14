"""Tests for the customer of a played SMS test (sms_caller): the brief a customer session is given
to play one scenario (its goal and lines to follow in spirit, the rules of a text, the greeting
the AVA may answer with, when to stop, and the exact commands that send a text and close the
conversation), and the check every text passes before it is sent (not empty, at most 320
characters, no real-looking card number or IBAN, which is never named). Pure: no org, no model."""

import pytest

from testing_harness import sms_caller
from testing_harness.scenarios import SAYS, Expectation, Scenario
from testing_harness.sms_caller import Brief, brief_of, customer_brief, text_problem

REAL_CARD = "4111 1111 1111 1111"  # the well-known test number: it passes the card check
BRIEF = Brief(
    scenario_id="s-move",
    lines=("I need to move my appointment", "Thursday at 3pm works"),
    company="Woodgrove Clinic",
)
TURN = "cd /tool && uv run th NORTHWIND-SMS-01 sms-turn --ava orders --text TEXT"
CLOSE = "cd /tool && uv run th NORTHWIND-SMS-01 sms-close --ava orders --stop STOP"


def _brief(brief: Brief = BRIEF, attempt: int = 1) -> str:
    return customer_brief(brief, attempt=attempt, turn_command=TURN, close_command=CLOSE)


def test_the_brief_holds_the_goal_the_lines_and_the_company():
    text = _brief()
    assert "s-move" in text and "attempt 1" in text
    assert "Woodgrove Clinic" in text
    assert sms_caller.GOAL in text
    assert "1. I need to move my appointment" in text
    assert "2. Thursday at 3pm works" in text
    assert "in spirit" in text


def test_the_brief_holds_the_rules_of_a_text_and_the_greeting():
    text = _brief()
    for words in ("no markdown", "320 characters", "real-looking", "IBAN", "greeting",
                  "never say you are a test"):  # fmt: skip
        assert words in text, words


def test_the_brief_says_when_to_stop_and_the_turn_limit():
    text = _brief()
    for stop in ("done", "gave-up", "turn-limit"):
        assert f"`{stop}`" in text, stop
    assert f"{sms_caller.TURN_LIMIT} texts" in text
    assert '"turnsLeft"' in text and '"handedOff"' in text and '"ended"' in text


def test_the_brief_gives_the_exact_commands_to_run():
    text = _brief()
    assert TURN in text and CLOSE in text
    assert "Run no other command" in text


def test_a_persona_is_said_when_given():
    assert "Who you are: a busy parent" in _brief(Brief("s", ("hi",), persona="a busy parent"))
    assert "Who you are" not in _brief()


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("", "empty"),
        ("   ", "empty"),
        ("x" * (sms_caller.MAX_TEXT_CHARS + 1), "320"),
        (f"my card is {REAL_CARD}", "payment card number"),
        ("my IBAN is GB82 WEST 1234 5698 7654 32", "IBAN"),
    ],
)
def test_a_text_that_may_not_be_sent_says_why(text, why):
    said = text_problem(text)
    assert said is not None and why in said
    assert "1111" not in said and "5698" not in said  # the number is never named


def test_a_plain_text_may_be_sent():
    assert text_problem("Hi, I need to move my appointment") is None
    assert text_problem("x" * sms_caller.MAX_TEXT_CHARS) is None


def test_a_brief_comes_from_a_golden_scenario():
    scenario = Scenario(
        id="s-pay",
        turns=("I want to pay my bill", "1234"),
        expectations=(Expectation("C1", SAYS, text="paid"),),
    )
    brief = brief_of(scenario, company="Contoso", persona="a busy parent")
    assert brief.scenario_id == "s-pay"
    assert brief.lines == ("I want to pay my bill", "1234")
    assert brief.goal == sms_caller.GOAL
    assert brief.persona == "a busy parent"
    assert brief.company == "Contoso"


# --- the customer marks a repeat, and a persona ------------------------------------------------


def test_the_brief_keeps_the_greeting_realism_and_marks_a_repeat_with_the_exact_flag():
    flat = " ".join(_brief().split())
    assert "only its greeting. Then say again what you want" in flat
    assert "send it with `--repeat`" in flat
    assert f"{TURN} --repeat" in _brief()


@pytest.mark.parametrize("kind", sms_caller.PERSONAS)
def test_each_persona_says_what_it_means_in_a_few_plain_lines(kind):
    text = customer_brief(BRIEF, attempt=1, turn_command=TURN, close_command=CLOSE,
                          persona_kind=kind)  # fmt: skip
    said = sms_caller.PERSONA_LINES[kind]
    assert said in text and "## How you behave" in text
    assert len(said) < 400


def test_no_persona_renders_nothing_new_and_an_unknown_one_is_refused():
    assert _brief() == customer_brief(BRIEF, attempt=1, turn_command=TURN, close_command=CLOSE,
                                      persona_kind=None)  # fmt: skip
    assert "## How you behave" not in _brief()
    assert set(sms_caller.PERSONAS) == {"terse", "impatient", "two-requests"}
    with pytest.raises(ValueError, match="angry"):
        customer_brief(BRIEF, attempt=1, turn_command=TURN, close_command=CLOSE,
                       persona_kind="angry")  # fmt: skip
