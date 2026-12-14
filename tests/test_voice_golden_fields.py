"""The golden test set's own fields for what code checks: a transfer's `withinTurns`, a scenario's
`firstReplyActs` and `critical`, read, refused with plain words when malformed, and left out when
unset so a set that holds none reads as before. Every other key is refused, at every level, naming
the key, where it is and the keys read there. Every name is invented."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from testing_harness import sms_only, voice_golden
from testing_harness.scenarios import ESCALATES

NAME = "Woodgrove Pet Clinic Assistant"


def _golden(**scenario) -> dict:
    base = {
        "id": "s-urgent",
        "caller": ["My dog was hit by a car"],
        "expect": [{"transfers": True}],
    }
    return {"company": "Woodgrove", "about": "Pet clinic help", "scenarios": [{**base, **scenario}]}


def _refused(data: dict) -> str:
    with pytest.raises(ValueError) as refused:
        voice_golden.parse(data)
    return str(refused.value)


# --- the three fields ---------------------------------------------------------------------------


def test_the_golden_set_takes_them_and_gives_them_to_the_checks():
    golden = voice_golden.parse(
        _golden(critical=True, firstReplyActs=True, expect=[{"transfers": True, "withinTurns": 1}])
    )
    held = golden.scenarios[0]
    assert held.critical is True and held.first_reply_acts is True
    assert held.expect[0].within_turns == 1
    _, (gated,) = voice_golden._as_spec(golden)
    assert gated.critical is True and gated.first_reply_acts is True
    assert gated.expectations[0].kind == ESCALATES and gated.expectations[0].within_turns == 1


def test_a_golden_set_without_them_is_as_before():
    _, (gated,) = voice_golden._as_spec(voice_golden.parse(_golden()))
    assert (gated.critical, gated.first_reply_acts) == (False, False)
    assert gated.expectations[0].within_turns is None


def test_false_reads_as_left_out():
    held = voice_golden.parse(_golden(critical=False, firstReplyActs=False)).scenarios[0]
    assert (held.critical, held.first_reply_acts) == (False, False)


@pytest.mark.parametrize(
    ("scenario", "said"),
    [
        ({"critical": "yes"}, "scenario s-urgent: critical is true, or leave it out"),
        ({"firstReplyActs": 0}, "scenario s-urgent: firstReplyActs is true, or leave it out"),
        (
            {"expect": [{"transfers": True, "withinTurns": "one"}]},
            "scenario s-urgent, expect 1: withinTurns is a whole number from 1",
        ),
        (
            {"expect": [{"transfers": True, "withinTurns": 0}]},
            "scenario s-urgent, expect 1: withinTurns is a whole number from 1",
        ),
        (
            {"expect": [{"transfers": True, "withinTurns": True}]},
            "scenario s-urgent, expect 1: withinTurns is a whole number from 1",
        ),
        (
            {"expect": [{"says": "hello", "withinTurns": 1}]},
            "scenario s-urgent, expect 1: withinTurns goes with transfers only",
        ),
    ],
)
def test_the_golden_set_refuses_a_malformed_field(scenario, said):
    assert said in _refused(_golden(**scenario))


def test_the_suite_a_call_plays_is_the_same_with_the_fields_as_without():
    """The fields are checked in code: the judge's rules and the voice scenarios do not change."""
    plain = voice_golden.suite(
        voice_golden.parse(_golden()), [], slug="clinic", ava_name=NAME
    )  # fmt: skip
    flagged = voice_golden.suite(
        voice_golden.parse(
            _golden(
                critical=True, firstReplyActs=True, expect=[{"transfers": True, "withinTurns": 2}]
            )
        ),
        [],
        slug="clinic",
        ava_name=NAME,
    )
    assert flagged == plain
    assert all(uat["critical"] is False for uat in flagged[1])  # never more calls on their own


def test_the_listing_says_what_code_also_checks():
    golden = voice_golden.parse(
        _golden(critical=True, firstReplyActs=True, expect=[{"transfers": True, "withinTurns": 2}])
    )
    lines = voice_golden.listing(golden, [])
    assert any(x.startswith("    checked: The call ends in a transfer to a person") for x in lines)
    assert any("also checked: the transfer comes within 2 of the AVA's replies" in x for x in lines)
    assert any("also checked: the AVA's first reply acts on what the caller" in x for x in lines)
    assert voice_golden.CRITICAL_SAID["caller"] in lines


def test_a_listing_with_none_of_them_adds_nothing():
    lines = voice_golden.listing(voice_golden.parse(_golden()), [])
    assert not any("also checked" in line or "critical" in line for line in lines)


# --- keys the test set does not read ------------------------------------------------------------


def test_an_unknown_key_at_the_top_is_refused_naming_it_and_the_keys_read_there():
    said = _refused({**_golden(), "version": 2})
    assert (
        'the top of the test set: unknown key "version": the test set holds company, about, '
        "scenarios"
    ) in said


def test_an_unknown_key_in_a_scenario_is_refused_naming_it_and_the_keys_read_there():
    said = _refused(_golden(priority="high"))
    assert (
        'scenario s-urgent: unknown key "priority": a scenario holds id, title, caller, expect, '
        "critical, firstReplyActs"
    ) in said


def test_a_misspelt_field_is_refused_instead_of_dropped():
    said = _refused(_golden(firstReplyAct=True))
    assert 'unknown key "firstReplyAct"' in said


def test_an_unknown_key_in_an_expect_entry_is_refused_naming_it_and_the_keys_read_there():
    said = _refused(_golden(expect=[{"transfers": True, "within": 1}]))
    assert (
        'scenario s-urgent, expect 1: unknown key "within": an expect entry holds tool, inputs, '
        "says, neverSays, transfers, withinTurns"
    ) in said


def test_an_expect_entry_of_unknown_keys_only_says_both_what_is_wrong():
    said = _refused(_golden(expect=[{"mentions": "refund"}]))
    assert 'scenario s-urgent, expect 1: unknown key "mentions"' in said
    assert 'a sentence, or one of {"tool"}' in said


def test_an_unknown_key_in_a_caller_step_is_refused_naming_it_and_the_keys_read_there():
    said = _refused(_golden(caller=["Hi", {"keys": "12", "pause": 2}]))
    assert (
        'scenario s-urgent, caller step 2: unknown key "pause": a caller step that presses keys '
        "holds keys, afterTurn"
    ) in said
    assert "caller is what the caller says, in order" in said  # what a step is, as before


def test_a_caller_step_of_unknown_keys_only_says_both_what_is_wrong():
    said = _refused(_golden(caller=["Hi", {"say": "hello"}]))
    assert 'scenario s-urgent, caller step 2: unknown key "say"' in said
    assert "caller is what the caller says, in order" in said


def test_every_unknown_key_is_named_in_one_pass():
    data = {**_golden(note="x", expect=[{"says": "Hi", "exact": True}]), "owner": "y"}
    said = _refused(data)
    for key in ("owner", "note", "exact"):
        assert f'unknown key "{key}"' in said


def test_a_long_unknown_key_is_cut_in_the_message():
    said = _refused(_golden(**{"k" * 300: 1}))
    assert f'unknown key "{"k" * 40}..."' in said
    assert "k" * 41 not in said


def test_every_key_read_today_still_reads():
    """A set using every key read before this change loads as before."""
    data = {
        "company": "Woodgrove",
        "about": "Pet clinic help",
        "scenarios": [
            {
                "id": "book",
                "title": "Books a visit",
                "caller": ["Hi, I need a visit.", {"keys": "12#", "afterTurn": 2}, "Friday."],
                "expect": [
                    "The agent confirms the day",
                    {"tool": "book_visit", "inputs": {"day": "Friday"}},
                    {"says": "Friday"},
                    {"neverSays": "Saturday"},
                    {"transfers": True},
                ],
            }
        ],
    }
    golden = voice_golden.parse(data)
    assert [e.kind for e in golden.scenarios[0].expect][1:] == [
        "calls_tool",
        "says",
        "does_not_say",
        "escalates",
    ]


# --- the SMS test set reads the same format -----------------------------------------------------


def _sms_set(tmp_path: Path, data: dict) -> Path:
    held = tmp_path / "golden" / "concierge.json"
    held.parent.mkdir(exist_ok=True)
    held.write_text(json.dumps(data))
    return held


def test_the_sms_test_set_takes_the_fields_and_lists_them_for_a_customer(tmp_path):
    data = _golden(
        critical=True, firstReplyActs=True, expect=[{"transfers": True, "withinTurns": 1}]
    )
    found = sms_only.golden(tmp_path, "concierge", [], _sms_set(tmp_path, data))
    assert found.scenarios[0].critical is True
    text = "\n".join(sms_only.listing(found))
    assert "the customer's ask for a person" in text
    assert "what the customer first says" in text
    assert "critical: an SMS round plays it three times by default, all to pass" in text


def test_the_sms_test_set_refuses_an_unknown_key(tmp_path):
    with pytest.raises(ValueError, match='unknown key "priority"'):
        sms_only.golden(tmp_path, "concierge", [], _sms_set(tmp_path, _golden(priority=1)))
