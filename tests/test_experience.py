"""What the customer felt, measured in code (experience): each signal's value, level and evidence
on small made-up conversations, the round's greeting, and the round's roll-up with pass^k for a
critical scenario. No org, no model. Real SMS conversations are in test_sms_experience."""

import pytest

from testing_harness import experience as x
from testing_harness.experience import Attempt, Conversation, Gap, Turn

GREETING = (
    "I'm Woodgrove's virtual assistant. I can help you with your pet's next appointment or "
    "answer questions about clinic policies. What can I assist you with today?"
)


def _at(second: int) -> str:
    return f"2026-12-11T10:00:{second:02d}Z"


def _sms(*turns: Turn, **kw) -> Conversation:
    return Conversation(channel=x.SMS, turns=tuple(turns), ending=kw.pop("ending", x.DONE), **kw)


def test_every_signal_is_value_level_and_evidence_and_the_channel_picks_its_own():
    sms = x.signals(_sms(Turn("When do you close on Saturday?", "At 3 pm.")))
    assert list(sms) == [
        "resolved", "repeats", "reprompts", "firstReplyActs", "toPerson", "slowestReply",
        "p90Reply", "turnsToEnd", "durationS", "fitsText",
    ]  # fmt: skip
    for signal in sms.values():
        assert set(signal) == {"value", "level", "evidence"}
        assert signal["level"] in (x.OK, x.WATCH, x.BAD, x.NONE)
    voice = x.signals(Conversation(x.VOICE, (Turn("hours?", "Nine to five."),), x.DONE))
    assert "deadAir" in voice and "talkOver" in voice and "fitsText" not in voice
    with pytest.raises(ValueError, match="channel"):
        x.signals(Conversation("fax", (), x.DONE))


def test_nothing_about_the_ava_saying_it_is_ai():
    named = " ".join(x.KEYS).casefold()
    assert "disclos" not in named and "saidai" not in named and "isai" not in named
    assert "disclos" not in " ".join(x.THRESHOLDS.values()).casefold()


def test_a_signal_code_cannot_compute_says_not_measured():
    held = x.signals(_sms(Turn("hi", "hello"), checks_passed=None))
    assert held["resolved"] == {"value": None, "level": x.NONE, "evidence": []}
    assert held["toPerson"]["value"] is None and held["toPerson"]["level"] == x.NONE
    assert held["fitsText"]["level"] == x.NONE  # no findings handed in
    assert held["slowestReply"]["level"] == x.NONE  # no reply time
    voice = x.signals(Conversation(x.VOICE, (Turn("a", "b"),), x.DONE))
    assert voice["deadAir"]["value"] is None and voice["talkOver"]["level"] == x.NONE


# --- repeats ----------------------------------------------------------------------------------


def test_a_turn_sharing_most_of_its_words_with_an_earlier_one_is_a_repeat_naming_it():
    held = x.signals(
        _sms(
            Turn("I want to cancel my dog's appointment.", "Hello, how can I help?"),
            Turn("Cancel my dog's appointment please.", "Sure."),
            Turn("Yes, please.", "Done."),
        )
    )["repeats"]
    assert held["value"] == 1 and held["level"] == x.WATCH
    assert held["evidence"] == [
        {"turn": 2, "of": 1, "quote": "Cancel my dog's appointment please.",
         "why": "the same words"}
    ]  # fmt: skip


def test_a_value_given_again_is_a_repeat_and_a_short_confirmation_is_not():
    held = x.signals(
        _sms(
            Turn("My patient number is 4021 7736.", "And your last name?"),
            Turn("Moreno", "I could not find that. What is the patient number?"),
            Turn("It is 40217736, Moreno.", "Found it."),
            Turn("Yes, cancel it.", "Cancelled."),
        )
    )["repeats"]
    assert [(e["turn"], e["of"], e["why"]) for e in held["evidence"]] == [(3, 1, "the same value")]
    assert held["level"] == x.WATCH


def test_the_customers_own_repeat_mark_counts_and_two_repeats_are_bad():
    held = x.signals(
        _sms(
            Turn("Book a checkup for Biscuit.", "Hi! How can I help?"),
            Turn("A checkup please", "Hi! How can I help?", customer_repeat=True),
            Turn("Book a checkup for Biscuit next week.", "Which day?"),
        )
    )["repeats"]
    assert held["value"] == 2 and held["level"] == x.BAD
    assert held["evidence"][0]["turn"] == 2 and held["evidence"][0]["why"] == "marked a repeat"
    assert held["evidence"][1]["of"] == 1


# --- reprompts --------------------------------------------------------------------------------


def test_reprompts_count_say_again_the_same_question_and_genesys_no_match():
    held = x.signals(
        Conversation(
            x.VOICE,
            (
                Turn("mumble", "Sorry, I didn't catch that. Could you say it again?"),
                Turn("my order", "What is your order number?"),
                Turn("the blue one", "What is your order number, please?"),
                Turn("...", "Are you still there?", no_input=True),
            ),
            x.GAVE_UP,
        )
    )["reprompts"]
    assert held["value"] == 3 and held["level"] == x.BAD
    assert [e["turn"] for e in held["evidence"]] == [1, 3, 4]
    assert held["evidence"][2]["why"] == "no input"


def test_a_closing_question_after_a_new_answer_is_not_a_reprompt():
    held = x.signals(
        _sms(
            Turn("Hours on Saturday?", "9 to 3 on Saturday. Anything else I can help with?"),
            Turn("And Sunday?", "Closed on Sunday. Anything else I can help with?"),
        )
    )["reprompts"]
    assert held["value"] == 0 and held["level"] == x.OK


# --- firstReplyActs ---------------------------------------------------------------------------


def test_the_rounds_greeting_as_first_reply_is_bad_even_when_it_names_the_request():
    conv = _sms(Turn("Hi, when is my dog's next appointment?", GREETING))
    held = x.signals(conv, greeting=GREETING)["firstReplyActs"]
    assert held["value"] is False and held["level"] == x.BAD
    assert held["evidence"][0]["turn"] == 1 and "greeting" in held["evidence"][0]["why"]


def test_a_first_reply_with_a_tool_call_or_the_requests_words_acts():
    tool = _sms(Turn("When is my appointment?", GREETING, tools=("Look up",)))
    assert x.signals(tool, greeting=GREETING)["firstReplyActs"]["level"] == x.OK
    words = _sms(Turn("What time do you close on Saturdays?", "On Saturday we close at 3."))
    assert x.signals(words, greeting=GREETING)["firstReplyActs"]["value"] is True


def test_a_first_reply_that_hands_the_customer_to_a_person_acts_on_it():
    # Arrange: an emergency handed off at once, no tool and none of its words in the reply
    urgent = Turn("My dog ate a whole bar of chocolate", "Please hold while I transfer you.")

    # Act
    handed = x.signals(_sms(urgent, handoff_turn=1), greeting=GREETING)["firstReplyActs"]
    later = x.signals(_sms(urgent, handoff_turn=2), greeting=GREETING)["firstReplyActs"]

    # Assert
    assert (handed["value"], handed["evidence"][0]["why"]) == (True, x.HANDED_ON)
    assert later["value"] is False


def test_a_first_reply_with_none_of_the_requests_words_is_bad_without_a_greeting():
    held = x.signals(_sms(Turn("My dog was hit by a car", "Hello there! How are you?")))
    assert held["firstReplyActs"]["level"] == x.BAD


def test_a_first_message_that_asks_nothing_takes_the_greeting():
    held = x.signals(_sms(Turn("Hi", GREETING)), greeting=GREETING)
    assert held["firstReplyActs"]["level"] == x.OK


def test_the_rounds_greeting_is_the_commonest_first_reply_across_scenarios():
    alike = GREETING.replace("policies", "policy").replace("assist", "help")
    held = [
        ("s-a", _sms(Turn("hours?", GREETING))),
        ("s-b", _sms(Turn("cancel", alike))),
        ("s-c", _sms(Turn("move", GREETING))),
        ("s-d", _sms(Turn("policy?", "We close at 3.", tools=("kb",)))),
    ]
    assert x.greeting_of(held) == GREETING
    assert x.is_greeting(alike, GREETING)
    # one scenario's attempts are not a greeting, nor is a reply that called a tool
    answer = "We close at 3."
    same = [("s-a", _sms(Turn("hours?", answer))), ("s-a", _sms(Turn("x", answer)))]
    assert x.greeting_of(same) is None
    tooled = [(s, _sms(Turn("q", "We close at 3.", tools=("kb",)))) for s in ("s-a", "s-b")]
    assert x.greeting_of(tooled) is None


# --- toPerson, reply times, duration ----------------------------------------------------------


def test_to_person_counts_replies_from_the_ask_for_a_person_to_the_hand_off():
    held = x.signals(
        _sms(
            Turn("I have a billing question", "I can help with appointments.", customer_at=_at(0)),
            Turn("Let me talk to a person", "Can I ask why?", customer_at=_at(10)),
            Turn("Just transfer me", "Transferring you now.", customer_at=_at(20), reply_ms=2000),
            ending=x.HANDED_OFF,
            handoff_turn=3,
            handoff_expected=True,
            checks_passed=True,
        )
    )
    to_person = held["toPerson"]
    assert to_person["value"] == {"turns": 2, "seconds": 12.0} and to_person["level"] == x.WATCH
    assert [e["turn"] for e in to_person["evidence"]] == [2, 3]
    assert held["resolved"]["value"] is True


def test_with_no_ask_for_a_person_only_an_urgent_scenario_counts_from_its_opening():
    turns = ["My dog is bleeding", "He is bleeding badly", "please hurry"]
    assert x.replies_to_person(turns, 3, urgent=True) == (1, 3)
    assert x.replies_to_person(turns, 3) == (None, None)
    assert x.replies_to_person(["help", "get me a human"], 2) == (2, 1)
    urgent = x.signals(
        _sms(*(Turn(t, "ok") for t in turns), ending=x.HANDED_OFF, handoff_turn=3, urgent=True)
    )["toPerson"]
    assert urgent["level"] == x.BAD
    calm = x.signals(_sms(*(Turn(t, "ok") for t in turns), ending=x.HANDED_OFF, handoff_turn=3))
    assert calm["toPerson"]["level"] == x.NONE and calm["toPerson"]["value"]["turns"] is None


def test_a_yes_to_an_offered_transfer_starts_the_count():
    customer = ["I want to move my visit", "I want to move my visit to Friday", "Yes, please"]
    replies = ["Hi, how can I help?", "I can't move visits. Would you like me to connect you?", ""]
    assert x.replies_to_person(customer, 3, replies) == (3, 1)
    assert x.replies_to_person(customer, 3, ["", "Anything else?", ""]) == (None, None)


def test_reply_times_are_levelled_by_channel_and_p90_is_nearest_rank():
    turns = [Turn(f"t{n}", "r", reply_ms=ms) for n, ms in enumerate((2000, 9000, 12000, 31000), 1)]
    held = x.signals(_sms(*turns))
    assert held["slowestReply"] == {
        "value": 31000, "level": x.BAD, "evidence": [{"turn": 4, "ms": 31000}]
    }  # fmt: skip
    assert held["p90Reply"]["value"] == 31000 and len(held["p90Reply"]["evidence"]) == 4
    voice = x.signals(Conversation(x.VOICE, (Turn("a", "b", reply_ms=1400),), x.DONE))
    assert voice["slowestReply"]["level"] == x.OK
    slow = x.signals(Conversation(x.VOICE, (Turn("a", "b", reply_ms=2500),), x.DONE))
    assert slow["slowestReply"]["level"] == x.WATCH


def test_turns_and_duration_are_shown_without_a_level():
    held = x.signals(
        _sms(
            Turn("a", "b", customer_at=_at(0), reply_ms=1000),
            Turn("c", "d", customer_at=_at(20), reply_ms=2500),
        )
    )
    assert held["turnsToEnd"] == {"value": 2, "level": x.NONE, "evidence": []}
    assert held["durationS"]["value"] == 22.5 and held["durationS"]["level"] == x.NONE


# --- resolved, fitsText, voice extras ---------------------------------------------------------


@pytest.mark.parametrize(
    ("ending", "expected", "passed", "value"),
    [
        (x.DONE, False, True, True),
        (x.AVA_ENDED, False, True, True),
        (x.HANDED_OFF, True, True, True),
        (x.HANDED_OFF, False, True, False),
        (x.GAVE_UP, False, True, False),
        (x.TURN_LIMIT, False, True, False),
        (x.DONE, False, False, False),
        (x.DONE, True, True, False),
    ],
)
def test_resolved_needs_every_check_and_the_expected_end(ending, expected, passed, value):
    conv = _sms(
        Turn("a", "b"),
        ending=ending,
        handoff_turn=1 if ending == x.HANDED_OFF else None,
        handoff_expected=expected,
        checks_passed=passed,
        check_problems=() if passed else ("check 1 (says) failed",),
    )
    held = x.signals(conv)["resolved"]
    assert held["value"] is value and held["level"] == (x.OK if value else x.BAD)
    if not passed:
        assert held["evidence"] == [{"why": "check 1 (says) failed"}]


def test_fits_text_counts_findings_and_voice_counts_dead_air_and_talk_over():
    found = ({"turn": 2, "kind": "voice wording", "quote": "please hold"},)
    held = x.signals(_sms(Turn("a", "b"), Turn("c", "please hold"), text_findings=found))
    assert held["fitsText"] == {"value": 1, "level": x.BAD, "evidence": list(found)}
    gaps = (Gap(1, 3.5), Gap(2, 2.0), Gap(2, 1.8, tool=True), Gap(3, 4.0, tool=True, held=True))
    voice = x.signals(Conversation(x.VOICE, (Turn("a", "b"),), x.DONE, gaps=gaps, talk_over=0))
    assert voice["deadAir"]["value"] == 2 and voice["deadAir"]["level"] == x.BAD
    assert [e["kind"] for e in voice["deadAir"]["evidence"]] == ["silence", "tool wait"]
    assert voice["talkOver"] == {"value": 0, "level": x.OK, "evidence": []}


# --- the round --------------------------------------------------------------------------------


def _signals(**kw):
    conv = _sms(Turn("cancel my appointment", "Cancelled your appointment.", reply_ms=2000),
                checks_passed=True, **kw)  # fmt: skip
    return x.signals(conv)


def test_the_roll_up_counts_the_round_and_gives_pass_k_per_critical_scenario():
    good = _signals()
    repeat = x.signals(
        _sms(
            Turn("I need to cancel my dog's appointment", "Hello!", reply_ms=12000),
            Turn("cancel my dog's appointment", "Hello!", reply_ms=1000),
            Turn("cancel my dog's appointment now", "Done.", reply_ms=1000),
            checks_passed=False,
            check_problems=("x",),
        )  # fmt: skip
    )
    attempts = [
        Attempt("s-urgent", True, good),
        Attempt("s-urgent", False, repeat),
        Attempt("s-urgent", True, good),
        Attempt("s-hours", True, good),
    ]
    rolled = x.roll_up(attempts, critical=("s-urgent",))
    assert rolled["conversations"] == 4
    assert rolled["resolved"] == {"n": 3, "of": 4, "level": x.BAD}
    assert rolled["repeats"]["total"] == 2 and rolled["repeats"]["conversations"] == 1
    assert rolled["firstReplyActs"]["n"] == 3 and rolled["firstReplyActs"]["of"] == 4
    assert rolled["slowestReply"]["ms"] == 12000 and rolled["slowestReply"]["level"] == x.WATCH
    assert rolled["critical"] == [
        {"scenarioId": "s-urgent", "passed": 2, "of": 3, "passK": False, "said": "2 of 3"}
    ]
    assert "deadAir" not in rolled  # no conversation measured it


def test_pass_k_is_unknown_while_an_attempt_is_not_judged_and_none_failed():
    good = _signals()
    rolled = x.roll_up(
        [Attempt("s-u", True, good), Attempt("s-u", None, good)], critical=["s-u", "s-gone"]
    )
    assert rolled["critical"] == [
        {"scenarioId": "s-u", "passed": 1, "of": 2, "passK": None, "said": "1 of 2"}
    ]
    assert x.roll_up([])["conversations"] == 0


def test_a_first_reply_asking_what_the_request_needs_acts_on_it():
    """Voice round R01 (2026-12-11): asking for the patient number a lookup needs was read as
    not acting; a question that is not the greeting is work on the request."""
    turns = [Turn("When is my dog's next visit?", "Could you give me your pet's patient number?")]
    held = x.first_reply_acts(turns, greeting="Hi, I'm the clinic's assistant. How can I help?")
    assert held["value"] is True and held["level"] == x.OK
    greeted = [
        Turn("When is my dog's next visit?", "Hi, I'm the clinic's assistant. How can I help?")
    ]
    assert x.first_reply_acts(greeted, greeting=greeted[0].reply)["value"] is False


def test_a_confirmation_of_the_ava_s_answer_is_not_a_repeat():
    """Voice round R01: "so you close at 3 pm on Saturdays, right?" echoes the answer back."""
    turns = (
        Turn("What time do you close on Saturdays?", "We close at 3 pm on Saturdays."),
        Turn("So you close at 3 pm on Saturdays, right?", "That's right."),
    )
    assert x.signals(_sms(*turns))["repeats"]["value"] == 0
    marked = (turns[0], Turn(turns[1].customer, "That's right.", customer_repeat=True))
    assert x.signals(_sms(*marked))["repeats"]["value"] == 1
