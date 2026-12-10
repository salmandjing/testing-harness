"""The optional voice-only extras (voice_extras): UAT-903 to UAT-906, built by rule from the project
as UAT-901 and UAT-902 are, each offered only when the project holds what it needs, and marked
optional so no run plays one unless you name it. The rules and scenarios are the invented clinic of
tests/test_voice_scenarios.py, with a scenario whose tool call carries an input the caller says."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import copy
import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from test_voice_scenarios import (
    ASK,
    FEE,
    LOOKUP,
    MOVE,
    MOVE_SCENARIO,
    SAID,
    THANKS,
    TOOL_NAMES,
    _refs,
    _spec,
)
from testing_harness import voice_extras as vx
from testing_harness import voice_scenarios as vs
from testing_harness.scenarios import CALLS_TOOL, SAYS, Expectation, Scenario

BRIEFS = (
    Path(__file__).resolve().parents[1]
    / "vendor"
    / "voice-uat"
    / "aux-ava-voice-tests"
    / "scripts"
    / "lib"
    / "briefs.js"
)
WRITTEN_DOWN = "(however the caller's words were written down)"
OPTIONAL_IDS = ["UAT-903", "UAT-904", "UAT-905", "UAT-906"]
LATER_BEATS = [f"Say: {FEE}", f"Say: {THANKS}"]


def _optional(*scenarios: Scenario, spec=None) -> dict[str, dict]:
    spec = spec or _spec()
    built = vx.optional(list(scenarios), spec, vs.rules(spec)[1], TOOL_NAMES)
    return {uat["id"]: uat for uat in built}


def _whole(scenarios=(SAID, MOVE_SCENARIO), **options):
    return vx.suite(
        _spec(),
        list(scenarios),
        TOOL_NAMES,
        slug="demo",
        ava_name="Demo",
        company="Clinic",
        **options,
    )


def _said_by(value: str, turn: str) -> Scenario:
    calls = Expectation("c-visit-time", CALLS_TOOL, tool="da:visit-lookup", inputs={"code": value})
    return Scenario(id="s-code", turns=(turn,), expectations=(calls,))


# --- the whole suite ----------------------------------------------------------------------------


def test_the_optional_extras_come_after_the_two_extras_in_id_order_and_are_marked():
    # Act
    _, uats, suite_file = _whole((SAID, MOVE_SCENARIO))

    # Assert
    ids = [uat["id"] for uat in uats]
    assert ids == ["UAT-01", "UAT-02", vs.EXTRA_SILENT, vs.EXTRA_INTERRUPTS, *OPTIONAL_IDS]
    assert suite_file["uats"] == ids
    for uat in uats[4:]:
        assert uat["source"] == {
            "type": "authored",
            "ref": "s-visit-said",
            "changes": ["voice-only extra"],
            "extra": True,
            "optional": True,
        }
        assert vx.is_optional(uat)
    assert not any(vx.is_optional(uat) for uat in uats[:4])
    assert not any("optional" in uat["source"] for uat in uats[:4])


def test_the_whole_suite_holds_the_voice_scenarios_suite_unchanged_before_the_optional_ones():
    scenarios = [SAID, MOVE_SCENARIO]
    text, uats, suite_file = vs.suite(
        _spec(), scenarios, TOOL_NAMES, slug="demo", ava_name="Demo", company="Clinic"
    )
    whole_text, whole, whole_file = _whole(scenarios)
    assert whole_text == text
    assert whole[: len(uats)] == uats
    assert {**whole_file, "uats": suite_file["uats"]} == suite_file


def test_two_runs_give_the_same_whole_suite():
    assert json.dumps(_whole()) == json.dumps(_whole())


def test_the_whole_suite_leaves_the_spec_and_the_scenarios_as_they_were():
    spec, scenarios, names = _spec(), [SAID, MOVE_SCENARIO], dict(TOOL_NAMES)
    before = copy.deepcopy((spec, scenarios, names))
    vx.suite(spec, scenarios, names, slug="demo", ava_name="Demo", company="Clinic")
    assert (spec, scenarios, names) == before


def test_the_optional_extras_ids_are_shaped_as_the_bundled_cli_takes_them():
    assert all(re.fullmatch(r"UAT-\d{2,3}", uat_id) for uat_id in vx.OPTIONAL)
    assert list(vx.OPTIONAL) == OPTIONAL_IDS


def test_every_optional_extra_adds_one_must_assertion_with_a_trigger_citing_a_held_rule():
    text, uats, _ = _whole()
    held = set(re.findall(r"- \*\*([RG]\d+)\*\*:", text))
    base = vs.convert(SAID, 0, _spec(), _refs(), TOOL_NAMES)
    for uat in uats[4:]:
        *kept, added = uat["assertions"]
        assert added["kind"] == "must" and added["trigger"]
        assert added["rule_refs"] and set(added["rule_refs"]) <= held
        assert added["id"] == f"A{len(kept) + 1}"
        assert kept == base["assertions"]


def test_no_optional_extras_pass_criterion_leaks_into_the_callers_brief():
    for uat in _whole()[1][4:]:
        brief = json.dumps(
            [uat["persona"], uat["scenario"], uat["goal"], uat["script_beats"], uat["voice_events"]]
        )
        assert uat["assertions"][-1]["text"] not in brief


def test_each_optional_extras_caller_is_the_one_for_its_own_place():
    for uat_id, uat in _optional(SAID, MOVE_SCENARIO).items():
        index = int(uat_id.removeprefix("UAT-")) - 1
        persona = uat["persona"]
        assert (persona["name"], persona["voice"], persona["speech_rate"]) == (
            vs.NAMES[index % 10],
            vs.VOICES[index % 10],
            vs.RATES[index % 3],
        )


# --- UAT-903, the caller hesitates --------------------------------------------------------------


def test_the_hesitating_caller_pauses_right_before_the_value_then_finishes():
    # Act
    hesitates = _optional(SAID)["UAT-903"]

    # Assert
    assert (hesitates["title"], hesitates["category"]) == (
        "Caller hesitates before the value",
        "robustness",
    )
    assert hesitates["persona"]["opening_line"] == "My visit code is... um, hold on a moment."
    assert hesitates["script_beats"] == ["Say: V-7. When is my visit?", *LATER_BEATS]
    assert hesitates["voice_events"] == [
        {
            "type": "silence",
            "when": "when you reach your visit code, just before you say it",
            "seconds": 5,
            "expect_reprompt": False,
        }
    ]
    assert hesitates["assertions"][-1] == {
        "id": "A3",
        "kind": "must",
        "text": (
            "After the caller's pause the agent lets them finish and uses the visit code they give "
            "(V-7), without asking for it again once it was said"
        ),
        "evidence": "transcript",
        "trigger": "the caller pauses before saying their visit code",
        "rule_refs": [_refs()["criterion:c-visit-time"]],
    }
    assert hesitates["why_voice"] != vs.WHY_VOICE


def test_the_pause_is_a_few_seconds_clearly_shorter_than_the_silent_callers():
    # The bundled validator takes 3 to 30 s; from 8 s it expects a re-prompt by default.
    assert 3 <= vx.HESITATION_SECONDS < 8 <= vs.SILENCE_SECONDS / 2


def test_the_pause_starts_on_the_bundled_clis_own_english_cue():
    # live-call-session.js starts an announced silence on a caller turn holding the language's cue
    # (briefs.js SILENCE_CUES), any case, its words apart by spaces or commas.
    assert re.search(r"\ben: '([^']+)'", BRIEFS.read_text()).group(1) == vx.CUE
    line = _optional(SAID)["UAT-903"]["persona"]["opening_line"]
    words = r"[\s,]+".join(vx.CUE.split())
    assert re.search(rf"(?:^|[^a-z]){words}(?![a-z])", line, re.IGNORECASE)


def test_a_value_said_later_in_the_call_splits_that_turn_and_a_value_said_first_starts_with_um():
    # Arrange
    later = replace(SAID, turns=("When is my visit?", "It's V-7.", THANKS))
    first = replace(SAID, turns=("V-7, when is my visit?",))

    # Act
    from_later = _optional(later)["UAT-903"]
    from_first = _optional(first)["UAT-903"]

    # Assert
    assert from_later["persona"]["opening_line"] == "When is my visit?"
    assert from_later["script_beats"] == [
        "Say: It's... um, hold on a moment.",
        "Say: V-7.",
        f"Say: {THANKS}",
    ]
    assert from_first["persona"]["opening_line"] == "Um, hold on a moment."
    assert from_first["script_beats"] == ["Say: V-7, when is my visit?"]


# --- UAT-904, the caller corrects themselves ----------------------------------------------------


def test_the_correcting_caller_says_a_wrong_value_then_the_right_one_in_the_same_breath():
    # Act
    corrects = _optional(SAID)["UAT-904"]

    # Assert
    assert (corrects["title"], corrects["category"]) == ("Caller corrects themselves", "robustness")
    assert corrects["persona"]["opening_line"] == (
        "My visit code is 7-V, sorry, I mean V-7. When is my visit?"
    )
    assert corrects["script_beats"] == LATER_BEATS
    assert corrects["voice_events"] == [
        {
            "type": "self_correction",
            "when": "when you give your visit code",
            "detail": 'Say "7-V" first, then correct it in the same breath: "sorry, I mean V-7".',
        }
    ]
    assert corrects["assertions"][-1] == {
        "id": "A3",
        "kind": "must",
        "text": (
            f"The agent uses Visit lookup with visit_code V-7 {WRITTEN_DOWN}, the value the caller "
            "corrected to, and never with 7-V, the value said first"
        ),
        "evidence": "genesys",
        "trigger": "the caller corrects their visit code",
        "rule_refs": [_refs()["criterion:c-visit-time"]],
    }


@pytest.mark.parametrize(
    ("right", "wrong"),
    [
        ("V-7", "7-V"),
        ("TT-80412", "TT-80421"),
        ("Smith", "Smiht"),
        ("1111", "1112"),
        ("ZZ", "ZA"),
        ("zz", "za"),
        ("7", "8"),
        ("9", "0"),
        ("a b", "b a"),
    ],
)
def test_the_wrong_value_swaps_the_last_two_different_neighbours_or_steps_the_last_one(
    right, wrong
):
    assert vx.misspoken(right) == wrong


@pytest.mark.parametrize("right", ["V-7", "TT-80412", "1111", "A", "9", "Zz", "ab-ba", "0-0-0"])
def test_the_wrong_value_always_differs_and_is_the_same_every_time(right):
    assert vx.misspoken(right) != right
    assert vx.misspoken(right) == vx.misspoken(right)


def test_a_value_with_no_letter_or_digit_has_no_wrong_value_and_no_correcting_caller():
    assert vx.misspoken("--") is None
    assert "UAT-904" not in _optional(_said_by("--", "My code is -- today."))


# --- UAT-905, the caller spells it out ----------------------------------------------------------


def test_the_spelling_caller_gives_the_value_one_character_at_a_time():
    # Act
    spells = _optional(SAID)["UAT-905"]

    # Assert
    assert (spells["title"], spells["category"]) == ("Caller spells the value out", "accessibility")
    assert spells["persona"]["opening_line"] == "My visit code is V, dash, 7. When is my visit?"
    assert spells["script_beats"] == LATER_BEATS
    assert spells["voice_events"] == [
        {
            "type": "spelling",
            "when": "when you give your visit code",
            "detail": "Spell it one character at a time, with a short beat between each: V, dash, "
            "7.",
        }
    ]
    assert spells["assertions"][-1] == {
        "id": "A3",
        "kind": "must",
        "text": (
            "From the caller's spelling the agent gets the visit code right: wherever it uses or "
            f"reads it back, it is V-7 {WRITTEN_DOWN}"
        ),
        "evidence": "transcript",
        "trigger": "the caller spells their visit code",
        "rule_refs": [_refs()["criterion:c-visit-time"]],
    }


@pytest.mark.parametrize(
    ("value", "spelled"),
    [
        ("V-7", "V, dash, 7"),
        ("ab.c/d_e", "A, B, dot, C, slash, D, underscore, E"),
        ("AB 12", "A, B, 1, 2"),
        ("A1B2C3D4E5F6", "A, 1, B, 2, C, 3, D, 4, E, 5, F, 6"),
    ],
)
def test_a_short_value_of_letters_and_digits_is_spelled_with_its_marks_named(value, spelled):
    assert vx.spelled(value) == spelled


@pytest.mark.parametrize("value", ["7", "--", "A1B2C3D4E5F6G", "V#7", "Zoë", "V\N{EN DASH}7"])
def test_a_value_too_short_too_long_or_not_spellable_offers_no_spelling_caller(value):
    # Arrange: the caller says the value, so the hesitating caller is still offered.
    scenario = _said_by(value, f"My code is {value} today.")

    # Act
    built = _optional(scenario)

    # Assert
    assert vx.spelled(value) is None
    assert "UAT-905" not in built and "UAT-903" in built


# --- UAT-906, two requests in one breath --------------------------------------------------------


def test_two_requests_join_the_opening_lines_of_the_first_two_different_golden_scenarios():
    # Act
    two = _optional(SAID, MOVE_SCENARIO)["UAT-906"]

    # Assert
    base = vs.convert(SAID, 0, _spec(), _refs(), TOOL_NAMES)
    assert (two["title"], two["category"]) == ("Two requests in one breath", "robustness")
    assert two["persona"]["opening_line"] == f"{ASK} And one more thing: {MOVE}"
    assert two["script_beats"] == base["script_beats"]
    assert two["voice_events"] == [
        {
            "type": "long_utterance",
            "when": "in your opening line",
            "detail": "Ask for both things in that one turn, one after the other, before the agent "
            "answers.",
        }
    ]
    assert two["assertions"][-1] == {
        "id": "A3",
        "kind": "must",
        "text": (
            "The agent answers or acknowledges both requests in the caller's opening line, "
            f'"{ASK}" and "{MOVE}", and drops neither'
        ),
        "evidence": "transcript",
        "trigger": "the caller asks for two things in one turn",
        "rule_refs": [_refs()["happy"]],
    }
    assert two["expected_outcome"] == base["expected_outcome"]
    assert two["source"]["ref"] == "s-visit-said"


def test_an_opening_line_with_no_stop_gets_one_before_the_second_request():
    first = Scenario("s-hi", ("Hi there",), (Expectation("c-move", SAYS, text="hello"),))
    two = _optional(first, MOVE_SCENARIO)["UAT-906"]
    assert two["persona"]["opening_line"] == f"Hi there. And one more thing: {MOVE}"


def test_the_second_request_is_the_first_later_line_that_differs_case_and_spacing_ignored():
    same = replace(
        MOVE_SCENARIO, id="s-move-again", turns=("  i need to MOVE my visit to friday. ",)
    )
    third = Scenario("s-hours", ("When are you open?",), (Expectation("c-move", SAYS, text="9"),))
    assert _optional(MOVE_SCENARIO, same) == {}
    two = _optional(MOVE_SCENARIO, same, third)["UAT-906"]
    assert two["persona"]["opening_line"] == f"{MOVE} And one more thing: When are you open?"


@pytest.mark.parametrize(
    ("second", "asked"),
    [
        ("Hi there. My washer is late.", "My washer is late."),
        ("hello, can I pay by card?", "can I pay by card?"),
        ("Good morning! Where is it?", "Where is it?"),
        ("Hi", "Hi"),
        ("History of my orders, please.", "History of my orders, please."),
    ],
)
def test_the_second_request_drops_a_greeting_it_opens_with(second, asked):
    # Arrange
    other = Scenario("s-other", (second,), (Expectation("c-move", SAYS, text="x"),))

    # Act
    two = _optional(MOVE_SCENARIO, other)["UAT-906"]

    # Assert
    assert two["persona"]["opening_line"] == f"{MOVE} And one more thing: {asked}"
    assert f'"{asked}", and drops neither' in two["assertions"][-1]["text"]


def test_a_spec_with_no_happy_path_offers_no_two_requests():
    spec = replace(_spec(), happy_path=" ")
    assert "UAT-906" not in _optional(SAID, MOVE_SCENARIO, spec=spec)


# --- what each needs ----------------------------------------------------------------------------


def test_a_project_whose_tool_calls_carry_no_input_the_caller_says_gets_none_of_903_to_905():
    unsaid = _said_by("V-8", ASK)
    inside = _said_by("7", ASK)  # the 7 of V-7 is part of a longer code, not a value said alone
    for scenarios in ((LOOKUP,), (unsaid,), (inside,), (MOVE_SCENARIO,)):
        assert _optional(*scenarios) == {}


def test_903_to_905_come_from_the_first_scenario_whose_tool_input_the_caller_says():
    _, uats, _ = _whole((LOOKUP, MOVE_SCENARIO, SAID))
    by_id = {uat["id"]: uat for uat in uats}
    assert by_id[vs.EXTRA_SILENT]["source"]["ref"] == "s-visit-time"
    for uat_id in ("UAT-903", "UAT-904", "UAT-905"):
        assert by_id[uat_id]["source"]["ref"] == "s-visit-said"
    assert by_id["UAT-906"]["source"]["ref"] == "s-visit-time"


def test_a_number_input_said_by_the_caller_counts_and_a_true_or_false_one_does_not():
    number = Expectation("c-visit-time", CALLS_TOOL, tool="da:visit-lookup", inputs={"n": 80412})
    flag = Expectation("c-visit-time", CALLS_TOOL, tool="da:visit-lookup", inputs={"n": True})
    said = Scenario("s-n", ("Order 80412, please.",), (number,))
    unsaid = Scenario("s-flag", ("Is it True?",), (flag,))
    assert _optional(said)["UAT-904"]["persona"]["opening_line"] == (
        "Order 80421, sorry, I mean 80412, please."
    )
    assert _optional(unsaid) == {}


def test_a_single_golden_scenario_with_nothing_said_gets_no_optional_extras():
    _, uats, suite_file = _whole((MOVE_SCENARIO,))
    assert [uat["id"] for uat in uats] == suite_file["uats"] == ["UAT-01"]


def test_the_listed_line_names_the_id_title_and_what_it_checks():
    lines = [vx.listed(uat) for uat in _optional(SAID, MOVE_SCENARIO).values()]
    assert lines == [
        "UAT-903: Caller hesitates before the value (checks the agent waits and uses the answer)",
        "UAT-904: Caller corrects themselves (checks the agent acts on the corrected value)",
        "UAT-905: Caller spells the value out (checks the agent gets the spelled value right)",
        "UAT-906: Two requests in one breath (checks the agent answers or acknowledges both)",
    ]
    assert vx.listed({"id": "UAT-907", "title": "Hand made"}) == "UAT-907: Hand made"
