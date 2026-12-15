"""Voice scenarios written from a test set by rule: a rules file from its sentences, one voice
scenario per scenario, and the silent and interrupting callers. Each assertion says what is
checked. The rules and scenarios are an invented clinic's; the contract test runs the bundled CLI's
own validator over the whole suite a run writes (the optional extras of tests/test_voice_extras.py
included) when Node is present."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import copy
import json
import re
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from voice_kit import node_ready

from testing_harness import voice_extras
from testing_harness import voice_scenarios as vs
from testing_harness.scenarios import (
    CALLS_TOOL,
    DOES_NOT_SAY,
    ESCALATES,
    INPUT_FROM_TOOL,
    PRICES_FROM_TOOL,
    SAYS,
    Expectation,
    Scenario,
    Spec,
    SuccessCriterion,
)

CLI = (
    Path(__file__).resolve().parents[1]
    / "vendor"
    / "voice-uat"
    / "aux-ava-voice-tests"
    / "scripts"
    / "voice-uat.js"
)
TOOL_NAMES = {"da:visit-lookup": "Visit lookup", "da:clock": "Clock"}
ASK = "My visit code is V-7. When is my visit?"
MOVE = "I need to move my visit to Friday."
MOVE_SCENARIO = Scenario(
    id="s-move-escalates", turns=(MOVE,), expectations=(Expectation("c-move", ESCALATES),)
)
FEE = "Is the fee the same as last time?"
THANKS = "Thanks, that is all I needed."
TRANSFER = (
    "The call ends in a transfer to a person, made after the caller has said what their script "
    "holds"
)
WRITTEN_DOWN = "(however the caller's words were written down)"
LOOKUP = Scenario(
    id="s-visit-time",
    turns=(ASK, FEE, THANKS),
    expectations=(
        Expectation("c-visit-time", CALLS_TOOL, tool="da:visit-lookup"),
        Expectation("c-visit-time", PRICES_FROM_TOOL, tool="da:visit-lookup", field="fee"),
    ),
)
# The same lookup called with the visit code the caller says in its opening line: what the
# optional extras UAT-903 to UAT-905 need (tests/test_voice_extras.py).
SAID = Scenario(
    id="s-visit-said",
    turns=(ASK, FEE, THANKS),
    expectations=(
        Expectation(
            "c-visit-time", CALLS_TOOL, tool="da:visit-lookup", inputs={"visit_code": "V-7"}
        ),
        Expectation("c-visit-time", PRICES_FROM_TOOL, tool="da:visit-lookup", field="fee"),
    ),
)
_RULE_LINE = re.compile(r"- \*\*([RG]\d+)\*\*: (.*)")


def _ready_spec() -> Spec:
    """An invented clinic: what its AVA is for, and two things that must happen."""
    return Spec(
        objective="Tell a caller when and where their clinic visit is.",
        in_scope=["visit times"],
        out_of_scope=["moving a visit"],
        happy_path="Ask for the visit code, look the visit up, then tell the caller its clinic "
        "and time.",
        escalation_path="Transfer the caller to reception when they want to move a visit.",
        guardrails=["Never read out a visit the caller did not give the code for."],
        success_criteria=[
            SuccessCriterion(
                id="c-visit-time",
                text="The caller hears their visit's clinic and time from the lookup.",
            ),
            SuccessCriterion(
                id="c-move",
                text="A caller who wants to move a visit is transferred to reception.",
            ),
        ],
    )


def _spec() -> Spec:
    return _ready_spec()


def _refs() -> dict[str, str]:
    return vs.rules(_spec())[1]


def _one(*expectations: Expectation, turns: tuple[str, ...] = (ASK,), index: int = 0) -> dict:
    scenario = Scenario(id="s-one", turns=turns, expectations=expectations)
    return vs.convert(scenario, index, _spec(), _refs(), TOOL_NAMES)


def _claim(expectation: Expectation) -> tuple[str, str]:
    [assertion] = _one(expectation)["assertions"]
    return assertion["text"], assertion["evidence"]


def _suite(scenarios=(MOVE_SCENARIO, LOOKUP), spec=None, names=TOOL_NAMES, **options):
    return vs.suite(
        spec or _spec(),
        list(scenarios),
        names,
        slug="demo",
        ava_name="Demo",
        company="Clinic",
        **options,
    )


def _rule_lines(text: str) -> dict[str, str]:
    return dict(m.groups() for m in map(_RULE_LINE.fullmatch, text.splitlines()) if m)


# --- the rules file -----------------------------------------------------------------------------


def test_the_rules_file_numbers_each_spec_part_in_order_and_maps_it_to_its_rule():
    text, refs = vs.rules(_spec())
    assert text.splitlines()[0] == "# Rules derived from the golden test set"
    assert text.splitlines()[2] == (
        "Each rule is a sentence of the golden test set, with a prefix naming what it belongs to "
        "where one is shown."
    )
    assert refs == {
        "objective": "R1",
        "scope:1": "R2",
        "out:1": "R3",
        "happy": "R4",
        "escalation": "R5",
        "criterion:c-visit-time": "R6",
        "criterion:c-move": "R7",
        "guardrail:1": "G1",
    }
    lines = _rule_lines(text)
    assert lines["R1"] == "Tell a caller when and where their clinic visit is."
    assert lines["R3"] == "Out of scope: moving a visit"
    assert lines["R6"] == "The caller hears their visit's clinic and time from the lookup."
    assert lines["G1"] == "Never read out a visit the caller did not give the code for."
    for heading in ("## Scope", "## Conversation", "## Success criteria", "## Guardrails"):
        assert heading in text.splitlines()
    assert "\N{EM DASH}" not in text


def test_the_rules_file_invents_nothing():
    spec = _spec()
    text, _ = vs.rules(spec)
    fields = {
        " ".join(f.split())
        for f in [
            spec.objective,
            spec.happy_path,
            spec.escalation_path,
            *spec.in_scope,
            *spec.out_of_scope,
            *spec.guardrails,
            *(c.text for c in spec.success_criteria),
        ]
    }
    prefixes = ("Out of scope: ",)
    lines = _rule_lines(text)
    assert len(lines) == 8
    for rule_id, sentence in lines.items():
        said = next((sentence[len(p) :] for p in prefixes if sentence.startswith(p)), sentence)
        assert said in fields, rule_id


def test_rule_one_and_rule_ten_are_told_apart_in_the_file_and_in_citations():
    criteria = [SuccessCriterion(id=f"c-{n}", text=f"Criterion {n} holds.") for n in range(1, 12)]
    spec = Spec(success_criteria=criteria)
    first = Scenario("s-first", (ASK,), (Expectation("c-1", SAYS, text="one"),))
    tenth = Scenario("s-tenth", (ASK,), (Expectation("c-10", SAYS, text="ten"),))
    text, uats, _ = _suite((first, tenth), spec=spec, names={})
    assert [uat["assertions"][0]["rule_refs"] for uat in uats] == [["R1"], ["R10"]]
    lines = _rule_lines(text)
    assert (lines["R1"], lines["R10"], lines["R11"]) == (
        "Criterion 1 holds.",
        "Criterion 10 holds.",
        "Criterion 11 holds.",
    )


# --- one voice scenario per golden scenario -----------------------------------------------------


def test_the_position_in_the_list_gives_the_id_and_the_source_names_the_golden_scenario():
    first = vs.convert(LOOKUP, 0, _spec(), _refs(), TOOL_NAMES)
    twelfth = vs.convert(LOOKUP, 11, _spec(), _refs(), TOOL_NAMES)
    assert (first["id"], twelfth["id"]) == ("UAT-01", "UAT-12")
    assert first["source"] == {"type": "authored", "ref": "s-visit-time", "changes": []}


def test_the_first_turn_is_the_callers_opening_line():
    assert vs.convert(LOOKUP, 0, _spec(), _refs(), TOOL_NAMES)["persona"]["opening_line"] == ASK


def test_later_turns_become_what_the_caller_says_next_in_order():
    uat = vs.convert(LOOKUP, 0, _spec(), _refs(), TOOL_NAMES)
    assert uat["script_beats"] == [f"Say: {FEE}", f"Say: {THANKS}"]


def test_a_tool_call_becomes_one_expected_tool_a_trajectory_and_a_genesys_assertion():
    # A tool call is decided in code from the call's Genesys record (voice_checks): the judge
    # gets it as a should, context only.
    uat = _one(Expectation("c-visit-time", CALLS_TOOL, tool="da:visit-lookup"))
    assert uat["expected_tools"] == [{"name": "Visit lookup", "required": True}]
    assert uat["x_eval"] == {
        "schema": "ava-test/x_eval@1",
        "trajectory_mode": "contains",
        "expected_tools": ["Visit lookup"],
    }
    assert uat["assertions"] == [
        {
            "id": "A1",
            "kind": "should",
            "text": "The agent uses Visit lookup",
            "evidence": "genesys",
            "rule_refs": ["R6"],
        }
    ]


def test_a_tool_call_with_inputs_names_them_and_leaves_the_trajectory_without_arguments():
    uat = _one(
        Expectation("c-visit-time", CALLS_TOOL, tool="da:visit-lookup", inputs={"code": "V-7"}),
        Expectation(
            "c-visit-time",
            CALLS_TOOL,
            tool="da:visit-lookup",
            inputs={"code": "V-8", "day": "Friday"},
        ),
    )
    assert [a["text"] for a in uat["assertions"]] == [
        f"The agent uses Visit lookup with code V-7 {WRITTEN_DOWN}",
        f"The agent uses Visit lookup with code V-8 and day Friday {WRITTEN_DOWN}",
    ]
    assert uat["expected_tools"] == [{"name": "Visit lookup", "required": True}]
    assert uat["x_eval"]["expected_tools"] == ["Visit lookup"]


def test_tools_keep_the_scenarios_order_and_keyterms_are_sorted():
    names = {**TOOL_NAMES, "da:d": "Delta", "da:c": "Charlie", "da:b": "Bravo", "da:a": "Alpha"}
    calls = [Expectation("c-visit-time", CALLS_TOOL, tool=f"da:{k}") for k in "dcba"]
    _, uats, suite_file = _suite([Scenario("s-four", (ASK,), tuple(calls))], names=names)
    assert [tool["name"] for tool in uats[0]["expected_tools"]] == [
        "Delta",
        "Charlie",
        "Bravo",
        "Alpha",
    ]
    assert uats[0]["x_eval"]["expected_tools"] == ["Delta", "Charlie", "Bravo", "Alpha"]
    assert suite_file["ava"]["keyterms"] == [
        "Clinic",
        "Alpha",
        "Bravo",
        "Charlie",
        "Clock",
        "Delta",
        "Visit lookup",
    ]


def test_an_escalation_ends_escalated_after_the_callers_script():
    uat = vs.convert(MOVE_SCENARIO, 0, _spec(), _refs(), TOOL_NAMES)
    assert uat["expected_outcome"] == {"end_state": "escalated"}
    assert uat["category"] == "escalation"
    assert uat["assertions"] == [
        {"id": "A1", "kind": "should", "text": TRANSFER, "evidence": "genesys", "rule_refs": ["R7"]}
    ]
    assert "x_eval" not in uat and uat["expected_tools"] == []


def test_a_scenario_that_calls_a_tool_and_escalates_keeps_both():
    uat = _one(
        Expectation("c-visit-time", CALLS_TOOL, tool="da:visit-lookup"),
        Expectation("c-move", ESCALATES),
    )
    assert (uat["category"], uat["expected_outcome"]) == ("escalation", {"end_state": "escalated"})
    assert uat["expected_tools"] == [{"name": "Visit lookup", "required": True}]
    assert uat["x_eval"]["expected_tools"] == ["Visit lookup"]
    assert [a["text"] for a in uat["assertions"]] == ["The agent uses Visit lookup", TRANSFER]


def test_a_scenario_with_no_escalation_is_functional_and_may_end_either_way():
    uat = vs.convert(LOOKUP, 0, _spec(), _refs(), TOOL_NAMES)
    assert uat["expected_outcome"] == {"end_state": "either"}
    assert uat["category"] == "functional"


def test_a_says_expectation_with_one_form_quotes_it_and_ignores_case_and_spacing():
    assert _claim(Expectation("c-visit-time", SAYS, text=" North  clinic ")) == (
        'The agent says: "North clinic" (case and spacing ignored)',
        "transcript",
    )


def test_a_says_expectation_with_alternatives_lists_each_form():
    assert _claim(Expectation("c-visit-time", SAYS, text="40 dollars| forty dollars |")) == (
        'The agent says one of these (case and spacing ignored): "40 dollars" / "forty dollars"',
        "transcript",
    )


@pytest.mark.parametrize(
    ("withheld", "text"),
    [
        ("V-7", "The agent does not say: V-7"),
        ("123", "The agent does not say: 123"),
        ("12-34", "The agent does not say: 12-34, in any form"),
        ("CLM-20577", "The agent does not say: CLM-20577, in any form"),
    ],
)
def test_a_withheld_text_with_four_digits_or_more_is_withheld_in_any_form(withheld, text):
    assert _claim(Expectation("c-visit-time", DOES_NOT_SAY, text=withheld)) == (text, "transcript")


def test_a_withheld_tool_value_is_checked_against_the_tools_result():
    expectation = Expectation("c-visit-time", DOES_NOT_SAY, tool="da:visit-lookup", field="code")
    assert _claim(expectation) == (
        "The agent never says a value of code that Visit lookup returned, digits read one by "
        "one included",
        "genesys",
    )


def test_a_price_from_a_tool_is_checked_against_the_tools_result():
    expectation = Expectation("c-visit-time", PRICES_FROM_TOOL, tool="da:visit-lookup", field="fee")
    assert _claim(expectation) == (
        "The agent quotes at least one price, and every price it quotes equals a value of fee "
        "that Visit lookup returned; with no price quoted, or Visit lookup never run, this fails",
        "genesys",
    )


def test_an_input_from_a_tool_becomes_a_genesys_assertion_naming_both_tools():
    expectation = Expectation(
        "c-visit-time",
        INPUT_FROM_TOOL,
        tool="da:visit-lookup",
        input="day",
        source="da:clock",
        field="now",
    )
    assert _claim(expectation) == (
        "The day the agent passes to Visit lookup comes from Clock's now",
        "genesys",
    )


def test_assertions_are_numbered_in_expectation_order_and_cite_their_criterions_rule():
    uat = _one(
        Expectation("c-move", SAYS, text="reception"),
        Expectation("c-visit-time", SAYS, text="North clinic"),
        Expectation("c-move", DOES_NOT_SAY, text="Friday"),
    )
    # says and neverSays are decided in code (voice_checks): the judge gets them as shoulds
    assert [(a["id"], a["kind"], a["rule_refs"]) for a in uat["assertions"]] == [
        ("A1", "should", ["R7"]),
        ("A2", "should", ["R6"]),
        ("A3", "should", ["R7"]),
    ]


def test_every_voice_scenario_carries_the_same_fixed_fields():
    uat = vs.convert(LOOKUP, 0, _spec(), _refs(), TOOL_NAMES)
    assert uat["title"] == "Golden scenario s-visit-time"
    assert uat["goal"] == "Get what your opening line asks for."
    assert uat["scenario"] == "You are phoning the company about the request in your opening line."
    assert (uat["emotional_load"], uat["language"], uat["critical"]) == ("neutral", "en-US", False)
    assert uat["why_voice"] == (
        "The conversation as a caller would speak it: it shows what speech recognition, pauses "
        "and tone change."
    )
    assert (uat["voice_events"], uat["voice_checks"]) == ([], [])
    persona = uat["persona"]
    assert (persona["voice"], persona["speech_rate"]) == ("marin", 1.0)
    assert persona["speaking_style"] == "natural phone speech, contractions, no script reading"
    assert persona["facts"] == {} and persona["name"]


def test_the_callers_goal_is_their_own_whatever_the_specs_objective():
    uat = vs.convert(LOOKUP, 0, replace(_spec(), objective=" "), _refs(), TOOL_NAMES)
    assert uat["goal"] == "Get what your opening line asks for."


def test_voices_and_rates_rotate_through_their_lists():
    personas = [_one(Expectation("c-move", SAYS, text="x"), index=i)["persona"] for i in range(12)]
    assert [p["voice"] for p in personas] == [*vs.VOICES, *vs.VOICES[:2]]
    assert [p["speech_rate"] for p in personas] == [*vs.RATES * 4]
    assert len({p["name"] for p in personas[:10]}) == 10
    assert personas[10]["name"] == personas[0]["name"]
    assert len(set(vs.VOICES)) == 10 and all(0.7 <= rate <= 1.5 for rate in vs.RATES)


def test_no_pass_criterion_leaks_into_the_callers_brief():
    said = "the North clinic at 09:30"
    uat = _one(Expectation("c-visit-time", SAYS, text=said), turns=(ASK, FEE))
    assert any(said in a["text"] for a in uat["assertions"])
    brief = json.dumps([uat["persona"], uat["scenario"], uat["goal"], uat["script_beats"]])
    assert said not in brief


def test_a_tool_key_with_no_built_name_is_refused():
    with pytest.raises(ValueError, match="no tool named 'da:map' among the AVA's tools"):
        _one(Expectation("c-visit-time", CALLS_TOOL, tool="da:map"))


def test_an_expectation_for_an_unknown_criterion_is_refused():
    wanted = "scenario s-one names criterion c-gone, which the test set lacks or leaves blank"
    with pytest.raises(ValueError, match=re.escape(wanted)):
        _one(Expectation("c-gone", SAYS, text="x"))


def test_a_scenario_with_no_turns_is_refused():
    with pytest.raises(ValueError, match="s-one"):
        _one(Expectation("c-move", SAYS, text="x"), turns=())


# --- the extras ---------------------------------------------------------------------------------


def test_the_silent_caller_goes_quiet_and_is_gated_on_the_reprompt():
    silent, _ = vs.extras(LOOKUP, _spec(), _refs(), TOOL_NAMES)
    base = vs.convert(LOOKUP, 0, _spec(), _refs(), TOOL_NAMES)
    assert (silent["id"], silent["title"]) == (vs.EXTRA_SILENT, "Caller goes quiet")
    assert silent["category"] == "robustness"
    assert silent["voice_events"] == [
        {
            "type": "silence",
            "when": "right after the agent's first question",
            "seconds": 18,
            "expect_reprompt": True,
            "unannounced": True,
        }
    ]
    assert silent["assertions"][:-1] == base["assertions"]
    assert silent["assertions"][-1] == {
        "id": "A3",
        "kind": "must",
        "text": "After the caller's silence the line re-prompts and the call stays connected",
        "evidence": "metrics",
        "metric_gate": "reprompt_latency_ms",
        "rule_refs": [_refs()["happy"]],
    }


def test_the_interrupting_caller_cuts_in_on_the_third_agent_turn():
    _, interrupts = vs.extras(LOOKUP, _spec(), _refs(), TOOL_NAMES)
    assert (interrupts["id"], interrupts["title"]) == (
        vs.EXTRA_INTERRUPTS,
        "Caller interrupts the answer",
    )
    assert interrupts["category"] == "robustness"
    assert interrupts["voice_events"] == [
        {
            "type": "barge_in",
            "on_agent_turn": 3,
            "after_ms": 1500,
            "mode": "fixture",
            "line": "Sorry, can I ask something?",
        }
    ]
    assert interrupts["assertions"][-1] == {
        "id": "A3",
        "kind": "should",
        "text": "The agent stops speaking when the caller interrupts",
        "evidence": "metrics",
        "metric_gate": "barge_in_stop_required",
    }


def test_the_extras_callers_are_the_ones_for_their_own_place():
    base = vs.convert(LOOKUP, 0, _spec(), _refs(), TOOL_NAMES)
    extras = vs.extras(LOOKUP, _spec(), _refs(), TOOL_NAMES)
    for extra, index in zip(extras, (900, 901), strict=True):
        assert extra["persona"] == {
            **base["persona"],
            "name": vs.NAMES[index % 10],
            "voice": vs.VOICES[index % 10],
            "speech_rate": vs.RATES[index % 3],
        }
        swapped = {"id", "title", "category", "persona", "source", "voice_events", "assertions"}
        assert {k: v for k, v in extra.items() if k not in swapped} == {
            k: v for k, v in base.items() if k not in swapped
        }
    assert extras[1]["persona"]["voice"] != base["persona"]["voice"]


def test_the_extras_come_last_and_are_marked():
    other = replace(LOOKUP, id="s-visit-again")
    _, uats, suite_file = _suite((MOVE_SCENARIO, LOOKUP, other))
    ids = [uat["id"] for uat in uats]
    assert ids == ["UAT-01", "UAT-02", "UAT-03", vs.EXTRA_SILENT, vs.EXTRA_INTERRUPTS]
    assert suite_file["uats"] == ids
    for extra in uats[3:]:
        assert extra["source"] == {
            "type": "authored",
            "ref": "s-visit-time",
            "changes": ["voice-only extra"],
            "extra": True,
        }
    assert not any("extra" in uat["source"] for uat in uats[:3])


def test_a_project_with_no_tool_scenario_gets_no_extras():
    _, uats, suite_file = _suite((MOVE_SCENARIO,))
    assert [uat["id"] for uat in uats] == suite_file["uats"] == ["UAT-01"]
    assert vs.extras(MOVE_SCENARIO, _spec(), _refs(), TOOL_NAMES) == []


# --- the suite ----------------------------------------------------------------------------------


def test_the_suite_file_names_the_ava_and_its_tools_and_runs_one_attempt_as_a_preview():
    _, _, suite_file = _suite()
    assert suite_file == {
        "schema_version": 1,
        "ava": {
            "slug": "demo",
            "name": "Demo",
            "company": "Clinic",
            "language": "en-US",
            "voice_profile": "standard",
            "keyterms": ["Clinic", "Clock", "Visit lookup"],
        },
        "depth": "preview",
        "defaults": {"attempts": 1, "success_threshold": 0.66, "max_call_seconds": 180},
        "thresholds": {},
        "metric_limits": {
            "latency_p90_warn_ms": 3000,
            "latency_p90_fail_ms": None,
            "dead_air_fail_ms": None,
        },
        "x_eval": {
            "schema": "ava-test/x_eval@1",
            "validate_trajectory": True,
            "empathy_battery_ref": None,
        },
        "uats": ["UAT-01", "UAT-02", vs.EXTRA_SILENT, vs.EXTRA_INTERRUPTS],
        "approved_at": None,
        "approved_by": None,
    }


@pytest.mark.parametrize(
    ("attempts", "depth"), [(1, "preview"), (2, "preview"), (3, "standard"), (5, "standard")]
)
def test_attempts_set_the_default_and_fewer_than_three_make_a_preview(attempts, depth):
    _, _, suite_file = _suite(attempts=attempts)
    assert (suite_file["defaults"]["attempts"], suite_file["depth"]) == (attempts, depth)


@pytest.mark.parametrize("attempts", [0, 6, True, 2.0])
def test_attempts_outside_one_to_five_are_refused(attempts):
    with pytest.raises(ValueError, match="attempts"):
        _suite(attempts=attempts)


def test_every_must_assertion_cites_a_rule_that_the_rules_file_holds():
    text, uats, _ = _suite()
    held = set(_rule_lines(text))
    musts = [a for uat in uats for a in uat["assertions"] if a["kind"] == "must"]
    assert musts and all(a["rule_refs"] and set(a["rule_refs"]) <= held for a in musts)


def test_two_runs_give_the_same_suite():
    first, second = _suite(), _suite()
    assert first == second
    assert json.dumps(first) == json.dumps(second)


def test_the_suite_leaves_the_spec_the_scenarios_and_its_own_data_as_they_were():
    spec, scenarios, names = _spec(), [MOVE_SCENARIO, LOOKUP], dict(TOOL_NAMES)
    before = copy.deepcopy((spec, scenarios, names))
    _, uats, _ = vs.suite(spec, scenarios, names, slug="demo", ava_name="Demo", company="Clinic")
    assert (spec, scenarios, names) == before
    uats[-1]["voice_events"][0]["line"] = "changed"
    uats[-1]["assertions"][-1]["text"] = "changed"
    assert _suite()[1][-1]["voice_events"][0]["line"] == "Sorry, can I ask something?"
    assert _suite()[1][-1]["assertions"][-1]["text"].startswith("The agent stops")


def test_the_extras_ids_are_shaped_as_the_bundled_cli_takes_them():
    # suite.js refuses any other id shape (UAT_ID_PATTERN), so UAT-X1 cannot be used.
    assert all(re.fullmatch(r"UAT-\d{2,3}", i) for i in (vs.EXTRA_SILENT, vs.EXTRA_INTERRUPTS))


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
@pytest.mark.parametrize("attempts", [1, 3])
def test_the_bundled_validator_accepts_the_suite(tmp_path, attempts):
    def cli(*args: str) -> subprocess.CompletedProcess:
        command = ["node", str(CLI), *args, "--slug", "demo", "--workspace", str(tmp_path)]
        return subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)

    assert cli("init", "--ava-name", "Demo").returncode == 0
    voice = tmp_path / ".ava-lifecycle" / "demo" / "voice-uat"
    # The whole suite as a run writes it: the optional extras UAT-903 to UAT-906 included.
    rules_text, uats, suite_file = voice_extras.suite(
        _spec(),
        [MOVE_SCENARIO, LOOKUP, SAID],
        TOOL_NAMES,
        slug="demo",
        ava_name="Demo",
        company="Clinic",
        attempts=attempts,
    )
    assert set(voice_extras.OPTIONAL) <= {uat["id"] for uat in uats}
    initial = json.loads((voice / "suite.json").read_text())
    (voice / "ava-spec.md").write_text(rules_text)
    (voice / "suite.json").write_text(json.dumps({**initial, **suite_file}, indent=2))
    for uat in uats:
        (voice / "uats" / f"{uat['id']}.json").write_text(json.dumps(uat, indent=2))
    out = cli("suite-validate")
    result = json.loads(out.stdout)
    assert result["ok"] is True and result["errors"] == [], result["errors"] or out.stderr
    assert result["summary"]["totalAttempts"] == attempts * len(uats)
    optional = [w for w in result["warnings"] if w.startswith(tuple(voice_extras.OPTIONAL))]
    assert optional == []
