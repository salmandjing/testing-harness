"""Whether a voice call's caller stayed on its script (voice_script): each line said (its numbers
and names, however spoken), each planned event happened; a line after the last one said never
came. Names and numbers are made up."""

from testing_harness import voice_script

SCENARIO = {
    "persona": {"opening_line": "Hi, when is my dog's next visit?"},
    "script_beats": [
        "Say: Sure, the patient number is 51234567.",
        "Say: The last name is Okafor.",
        "Keypad pause 1: say nothing in answer to the agent here.",
        "Say: No, that's everything, thanks.",
    ],
    "voice_events": [],
    "source": {"ref": "next-visit"},
    "assertions": [{"id": "A1", "kind": "must"}],
}


def _call(*said: str, keys=None) -> dict:
    turns = []
    for line in said:
        turns += [{"speaker": "agent", "text": "Go on."}, {"speaker": "tester", "text": line}]
    return {"transcript": turns, "dtmf_sent": keys or []}


def test_the_scripts_lines_are_its_opening_and_each_say_beat():
    assert voice_script.lines(SCENARIO) == [
        "Hi, when is my dog's next visit?",
        "Sure, the patient number is 51234567.",
        "The last name is Okafor.",
        "No, that's everything, thanks.",
    ]


def test_a_paraphrased_line_with_its_number_spoken_as_words_is_said():
    call = _call(
        "Hi, uh, when's my dog's next visit?",
        "Yeah, that's five one two three four five six seven.",
        "And it's Okafor.",
        "No, that- that's everything. Thanks.",
    )
    assert voice_script.off_script(SCENARIO, call, None) == []


def test_a_line_skipped_before_one_said_is_off_script_in_the_scripts_words():
    call = _call("Hi, when is my dog's next visit?", "The name is Okafor.", "That's all, thanks.")
    assert voice_script.off_script(SCENARIO, call, None) == [
        'the caller never said line 2 of its script: "Sure, the patient number is 51234567."'
    ]


def test_lines_after_the_last_one_said_never_came_and_are_not_off_script():
    # the AVA transferred the call after the opening line
    call = _call("Hi, when is my dog's next visit?")
    assert voice_script.off_script(SCENARIO, call, None) == []


def test_an_extras_own_event_the_judge_found_never_came_up_is_off_script():
    # Arrange: a spelling extra; its own check (the last assertion) was not exercised
    extra = {
        **SCENARIO,
        "source": {"ref": "next-visit", "extra": True},
        "voice_events": [{"type": "spelling", "when": "when you give the number"}],
        "assertions": [{"id": "A1", "kind": "must"}, {"id": "A2", "kind": "must"}],
    }
    call = _call("Hi, when is my dog's next visit?", "It's 51234567, Okafor.", "That's everything.")

    # Act / Assert
    judge = {"assertions": [{"id": "A2", "verdict": "not_exercised"}]}
    assert voice_script.off_script(extra, call, judge) == [
        "the spelling its script plans did not happen"
    ]
    passed = {"assertions": [{"id": "A2", "verdict": "pass"}]}
    assert voice_script.off_script(extra, call, passed) == []


def test_keys_the_script_plans_and_the_caller_never_sent_are_off_script():
    keyed = {**SCENARIO, "voice_events": [{"type": "dtmf", "digits": "51234567#"}]}
    call = _call("Hi, when is my dog's next visit?", "51234567", "Okafor", "That's all.")
    assert voice_script.off_script(keyed, call, None) == [
        "the caller did not send the keys its script has it press"
    ]
    assert voice_script.off_script(keyed, {**call, "dtmf_sent": [{"digits": "5"}]}, None) == []
