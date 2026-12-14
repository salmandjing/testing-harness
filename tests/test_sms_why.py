"""Why an SMS conversation did not pass, in one sentence (sms_why.sms_why)."""

from testing_harness import sms_why


def test_a_reason_for_not_judging_that_ends_in_a_full_stop_is_closed_once():
    # Act
    said = sms_why.sms_why("not_judged", None, "the customer went off script: it said so.")

    # Assert
    assert said == "Not judged: the customer went off script: it said so."


def test_not_judged_with_no_reason_and_no_reply_says_the_ava_never_answered():
    # Arrange
    turns = [{"user": "Hello?", "reply": "", "replies": [""]}]

    # Act
    said = sms_why.sms_why("not_judged", None, None, turns)

    # Assert
    assert said == "Not judged: the AVA never answered a text."


def test_a_pass_has_no_sentence():
    assert sms_why.sms_why("pass", {"status": "pass"}, None) is None
