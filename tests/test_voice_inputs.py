"""The AVA's start values on a template test line (voice_inputs): which inputs the AVA takes, read
from its ProductionReady version, and the values voice-enable --input gives them, each checked
against the input's type before anything reaches the org. Every name and value is invented."""

import pytest

from testing_harness import voice_inputs
from testing_harness.voice_cli import VoiceRefused

# An AVA definition as the org returns it: its start inputs are the properties of the type with
# direction AgentInput; a property's type is a scalar or a named type that is one.
DEFINITION = {
    "types": [
        {"name": "LeadId", "direction": "Input", "type": "string"},
        {
            "name": "InputData",
            "direction": "AgentInput",
            "type": "object",
            "properties": [
                {"name": "lead_id", "type": "LeadId"},
                {"name": "first_name", "type": "string"},
                {"name": "language_switched", "type": "boolean"},
                {"name": "previous_callbacks", "type": "integer"},
                {"name": "score", "type": "number"},
                {"name": "history", "type": "array"},
            ],
        },
        {"name": "Result", "direction": "AgentOutput", "properties": [{"name": "outcome"}]},
    ]
}
TAKES = {
    "lead_id": "string",
    "first_name": "string",
    "language_switched": "boolean",
    "previous_callbacks": "integer",
    "score": "number",
    "history": "array",
}


def _target(inputs: dict | None = TAKES) -> dict:
    held = {"agentId": "a1", "agentName": "Northwind Callback", "version": "4.0"}
    return held if inputs is None else {**held, "inputs": inputs}


def test_the_inputs_an_ava_takes_are_read_from_its_definition_with_their_types():
    assert voice_inputs.offered(DEFINITION) == TAKES


def test_an_ava_with_no_start_inputs_takes_none():
    assert voice_inputs.offered({}) == {}
    assert voice_inputs.offered({"types": [{"name": "X", "direction": "Input"}]}) == {}


def test_input_pairs_are_read_as_name_and_value():
    given = voice_inputs.parsed(["lead_id=1234", "first_name=Sam = Q", "note="])

    assert given == {"lead_id": "1234", "first_name": "Sam = Q", "note": ""}
    assert voice_inputs.parsed(None) == {}


@pytest.mark.parametrize(
    ("pair", "said"),
    [
        ("lead_id", "NAME=VALUE"),
        ("=1234", "NAME=VALUE"),
        ("lead id=1234", "not an input name"),
    ],
)
def test_a_malformed_input_pair_is_refused(pair, said):
    with pytest.raises(VoiceRefused, match=said):
        voice_inputs.parsed([pair])


def test_an_input_given_twice_is_refused():
    with pytest.raises(VoiceRefused, match="lead_id is given twice"):
        voice_inputs.parsed(["lead_id=1", "lead_id=2"])


def test_given_values_are_typed_by_the_ava_s_own_input_types():
    given = {
        "lead_id": "1234",
        "language_switched": "false",
        "previous_callbacks": "2",
        "score": "0.5",
    }

    ok, line, facts = voice_inputs.check(_target(), given)

    assert ok and line.startswith("ok: the test line passes the AVA 4 of its 6 start values")
    assert facts == {
        "inputs": {
            "lead_id": {"kind": "string", "value": "1234"},
            "language_switched": {"kind": "boolean", "value": False},
            "previous_callbacks": {"kind": "integer", "value": 2},
            "score": {"kind": "number", "value": 0.5},
        }
    }
    assert "not passed: first_name, history" in line


@pytest.mark.parametrize(
    ("given", "said"),
    [
        ({"lead": "1"}, "takes no start value lead (it takes: lead_id, first_name"),
        ({"language_switched": "yes"}, "language_switched is a boolean: true or false"),
        ({"previous_callbacks": "2.5"}, "previous_callbacks is an integer"),
        ({"score": "high"}, "score is a number"),
        ({"history": "[]"}, "history is an array, which --input cannot set"),
    ],
)
def test_a_value_the_ava_cannot_take_is_missing_with_its_fix(given, said):
    ok, line, facts = voice_inputs.check(_target(), given)

    assert not ok and line.startswith("missing: ") and said in line and facts == {}


def test_an_ava_that_takes_start_values_and_gets_none_is_told_plainly():
    ok, line, facts = voice_inputs.check(_target(), {})

    assert ok and facts == {"inputs": {}}
    assert "takes 6 start values (lead_id, first_name" in line
    assert "the test line passes none" in line and "--input NAME=VALUE" in line


def test_an_ava_that_takes_no_start_values_needs_none():
    ok, line, facts = voice_inputs.check(_target({}), {})

    assert ok and line == "ok: the AVA takes no start values" and facts == {"inputs": {}}


def test_values_for_an_ava_named_before_its_inputs_were_read_ask_for_it_to_be_named_again():
    ok, line, _ = voice_inputs.check(_target(None), {"lead_id": "1"})
    quiet, said, facts = voice_inputs.check(_target(None), {})

    assert not ok and "voice-target" in line and "again" in line
    assert quiet and "were not read" in said and facts == {"inputs": {}}


@pytest.mark.parametrize(
    ("given", "said"),
    [
        ({"score": "nan"}, "score is a number"),
        ({"score": "inf"}, "score is a number"),
        ({"score": "1e400"}, "score is a number"),
        ({"score": "1e-7"}, "score is a number"),
        ({"score": "1_0"}, "score is a number"),
        ({"previous_callbacks": "٣"}, "previous_callbacks is an integer"),
        ({"previous_callbacks": "1_0"}, "previous_callbacks is an integer"),
        ({"previous_callbacks": "007"}, "would reach the AVA as 7"),
        ({"previous_callbacks": "12345678901234567890"}, "too large"),
        ({"lead_id": 'Sam "Q"'}, 'lead_id cannot hold "'),
        ({"lead_id": "a\nb"}, "control character"),
        ({"lead_id": "a\tb"}, "control character"),
        ({"lead_id": "a b"}, "control character"),
        ({"lead_id": " 42"}, "starts or ends with a space"),
        ({"lead_id": "{{avaName}}"}, "cannot hold {{"),
    ],
)
def test_a_value_that_would_not_reach_the_ava_as_typed_is_refused(given, said):
    # Act: each of these would break the workspace's config.json or reach the flow changed
    ok, line, facts = voice_inputs.check(_target(), given)

    # Assert
    assert not ok and said in line and facts == {}


def test_plain_values_pass_as_typed():
    given = {"lead_id": "", "score": "-12.5", "previous_callbacks": "-0"}

    ok, _, facts = voice_inputs.check(_target(), given)

    assert ok
    assert facts["inputs"]["lead_id"]["value"] == ""
    assert facts["inputs"]["score"]["value"] == -12.5
    assert facts["inputs"]["previous_callbacks"]["value"] == 0
