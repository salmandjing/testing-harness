"""A caller step that presses keys (voice_golden, voice_scenarios, voice_extras): `{"keys": "2468"}`
in a scenario's `caller` list is keyed on the phone's keypad at that point of the script instead of
spoken. The test set is an invented clinic's; the contract tests run the bundled CLI's own
validator and brief over a keyed suite when Node is present, and place no call."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import copy
import json
import subprocess

import pytest
from voice_kit import node_ready

from test_voice_scenarios import ASK, CLI, FEE, LOOKUP, SAID, THANKS, TOOL_NAMES, _refs, _spec
from testing_harness import voice_extras, voice_golden
from testing_harness import voice_scenarios as vs
from testing_harness.scenarios import MAX_CALLS, Expectation, Keys, Scenario

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "voice"
BRIEFS = CLI.parent / "lib" / "briefs.js"
SUITE_JS = CLI.parent / "lib" / "suite.js"
NAME = "Northwind Appointments"
TOOLS = ["move_visit", "find_visit"]
MEMBER = "40217736#"
WRITTEN_DOWN = "(however the caller's words were written down)"
KEYED = "(exactly as keyed by the caller)"
PAUSE = (
    "Keypad pause {n}: say nothing in answer to the agent here. Your phone keypad sends your "
    "answer for you. Stay silent until the agent has replied, then carry on."
)
WHEN = "at keypad pause {n} of your script, in place of a spoken answer"
# The test set of tests/fixtures/voice/suite_without_keys.json, written by the code as it was
# before a caller could press keys.
SPOKEN_ONLY = {
    "company": "Northwind Clinics",
    "about": "Books, moves and cancels a clinic appointment for the caller.",
    "scenarios": [
        {
            "id": "move",
            "title": "Moves an appointment",
            "caller": ["Hi, I need to move my appointment.", "It is visit V-7, to Friday."],
            "expect": [
                "The agent confirms the new day before the call ends",
                {"tool": "move_visit", "inputs": {"visit": "V-7"}},
                {"neverSays": "4111111"},
            ],
        },
        {
            "id": "person",
            "caller": ["I want to talk to a person."],
            "expect": [{"transfers": True}, "The agent says a person will take the call"],
        },
        {
            "id": "member",
            "caller": ["Hello, when is my next visit?", "My member number is 40217736.", "Moreno"],
            "expect": [
                {"tool": "find_visit", "inputs": {"member": 40217736, "name": "Moreno"}},
                {"says": "Friday|Saturday"},
            ],
        },
    ],
}
NEXT = {
    "id": "next",
    "title": "Finds the next visit",
    "caller": ["Hi, I need my next appointment.", {"keys": MEMBER}, "Moreno"],
    "expect": [
        {"tool": "find_visit", "inputs": {"member": "40217736", "name": "Moreno"}},
        "The agent says the day of the visit",
    ],
}
KEYS_SET = {
    "company": "Northwind Clinics",
    "about": "Tells a caller when their next clinic visit is.",
    "scenarios": [NEXT],
}


def _set(*scenarios: dict) -> dict:
    return {**KEYS_SET, "scenarios": [copy.deepcopy(s) for s in scenarios]}


def _with_caller(*steps: object, **changes: object) -> dict:
    return _set({**NEXT, "caller": list(steps), **changes})


def _suite(data: dict, **options) -> tuple[str, list[dict], dict]:
    return voice_golden.suite(
        voice_golden.parse(data), TOOLS, slug="appointments", ava_name=NAME, **options
    )


def _first(data: dict) -> dict:
    return _suite(data)[1][0]


def _refused(data: dict) -> str:
    with pytest.raises(ValueError) as refused:
        voice_golden.parse(data)
    return str(refused.value)


def _keyed(*turns: object, expectations=()) -> dict:
    scenario = Scenario(id="s-keys", turns=tuple(turns), expectations=tuple(expectations))
    return vs.convert(scenario, 0, _spec(), _refs(), TOOL_NAMES)


# --- reading a keys step ------------------------------------------------------------------------


def test_a_keys_step_keeps_its_place_among_the_spoken_lines():
    [scenario] = voice_golden.parse(KEYS_SET).scenarios

    assert scenario.caller == ("Hi, I need my next appointment.", Keys(MEMBER), "Moreno")


@pytest.mark.parametrize("keys", ["0", "*", "#", "2468", "*72#", "1" * 32])
def test_one_to_thirty_two_keypad_keys_are_taken(keys):
    [scenario] = voice_golden.parse(_with_caller("Hello.", {"keys": keys})).scenarios

    assert scenario.caller[1] == Keys(keys)


@pytest.mark.parametrize(
    "keys", ["", " ", "12 34", "12-34", "12a4", "123A", "1234D", "1" * 33, 2468, None, ["1"], True]
)
def test_keys_that_are_not_keypad_keys_are_refused_naming_the_scenario_and_the_step(keys):
    said = _refused(_with_caller("Hello.", {"keys": keys}, "Moreno"))

    assert "scenario next, caller step 2: keys is 1 to 32 of the keypad's keys" in said
    assert "0 to 9, * and #" in said
    assert "caller step 1" not in said and "caller step 3" not in said


def test_the_letter_keys_the_bundled_check_allows_are_not_taken():
    # suite.js takes A to D as well; a phone's keypad has no such keys
    assert "caller step 2: keys is" in _refused(_with_caller("Hello.", {"keys": "12AB"}))


def test_every_bad_keys_step_is_named_in_one_pass_with_the_other_problems():
    bad = _set(
        {**NEXT, "caller": [{"keys": "x"}, "Hello.", {"keys": "1 2"}]},
        {**NEXT, "id": "a b", "caller": ["Hello.", {"keys": ""}], "expect": []},
    )

    said = _refused(bad)

    for part in (
        "scenario next, caller step 1: keys is",
        "scenario next, caller step 3: keys is",
        "scenario 2: id is letters",
        "scenario 2, caller step 2: keys is",
        "scenario 2: expect names at least one thing",
    ):
        assert part in said


@pytest.mark.parametrize("step", [{"press": "1"}, {"keys": "1", "after": 3}, {}, 7, " ", None])
def test_a_step_that_is_neither_a_line_nor_keys_is_refused_saying_what_a_step_is(step):
    said = _refused(_with_caller("Hello.", step))

    assert "scenario next: caller is what the caller says, in order" in said
    assert '{"keys": "2468"}' in said


def test_a_scenario_with_keys_and_no_spoken_line_is_refused():
    said = _refused(_with_caller({"keys": "1"}, {"keys": MEMBER}))

    assert "scenario next: caller needs at least one spoken line" in said


@pytest.mark.parametrize("keys", ["4111111111111111", "4111111111111111#", "4111*1111*1111*1111"])
def test_a_real_card_number_keyed_is_refused_and_never_printed(keys):
    said = _refused(_with_caller("Hello.", "I will key my card in.", {"keys": keys}))

    where = "scenario next, caller step 3 (keys)"
    assert f"{where}: it holds what reads as a payment card number" in said
    assert "never holds a real card or account number" in said
    assert keys not in said and "4111" not in said


@pytest.mark.parametrize("keys", [MEMBER, "4111111111111112#", "0000000000000000", "*72#5550100"])
def test_made_up_keys_are_not_taken_for_a_real_number(keys):
    voice_golden.parse(_with_caller("Hello.", {"keys": keys}))


def test_a_spoken_lines_refusal_still_names_its_place_in_the_caller_list():
    said = _refused(_with_caller("Hello.", {"keys": "1"}, "My card is 4111 1111 1111 1111."))

    assert "scenario next, caller line 3: it holds what reads as a payment card number" in said


# --- the listing --------------------------------------------------------------------------------


def test_the_listing_shows_a_keys_step_as_its_own_line_in_its_place():
    lines = voice_golden.listing(voice_golden.parse(KEYS_SET), TOOLS)

    at = lines.index('    caller: "Hi, I need my next appointment."')
    assert lines[at + 1 : at + 3] == [f"    caller presses: {MEMBER}", '    caller: "Moreno"']


# --- the voice scenario -------------------------------------------------------------------------


def test_a_keys_step_becomes_a_keypad_event_on_its_own_agent_turn_and_a_silent_beat():
    uat = _first(KEYS_SET)

    assert uat["voice_events"] == [
        {"type": "dtmf", "when": WHEN.format(n=1), "digits": MEMBER, "on_agent_turn": 2}
    ]
    assert uat["persona"]["opening_line"] == "Hi, I need my next appointment."
    assert uat["script_beats"] == [PAUSE.format(n=1), "Say: Moreno"]
    assert uat["scenario"] == vs.SCENARIO_BRIEF


def test_the_caller_is_never_handed_the_keys_as_something_to_say():
    uat = _first(KEYS_SET)

    script = json.dumps([uat["persona"], uat["scenario"], uat["goal"], uat["script_beats"]])
    assert "40217736" not in script and "Say: " + MEMBER not in script
    assert all("when" in event and "40217736" not in event["when"] for event in uat["voice_events"])


@pytest.mark.parametrize("place", [1, 2, 3, 4])
def test_a_keys_step_fires_on_the_agent_turn_of_its_place_in_the_caller_list(place):
    # The greeting is agent turn 1 and each caller step answers one agent turn, so the step at
    # place N is keyed once agent turn N is over (live-call-session.js maybeTriggerPlannedDtmf).
    lines = ["One.", "Two.", "Three.", "Four."]
    steps = [*lines[: place - 1], Keys("2468"), *lines[place - 1 :]]

    [event] = _keyed(*steps)["voice_events"]

    assert event["on_agent_turn"] == place and event["digits"] == "2468"


def test_keys_as_the_first_step_answer_the_greeting_and_the_opening_line_waits():
    uat = _first(_with_caller({"keys": "2"}, "Hi, I need my next appointment.", "Moreno"))

    assert uat["voice_events"] == [
        {
            "type": "dtmf",
            "when": "in answer to the agent's turn 1, before your opening line",
            "digits": "2",
            "on_agent_turn": 1,
        }
    ]
    assert uat["persona"]["opening_line"] == "Hi, I need my next appointment."
    assert uat["script_beats"] == ["Say: Moreno"]
    assert uat["scenario"] == (
        "You are phoning the company about the request in your opening line. Your phone keypad "
        "answers the agent's first turn for you, before you speak: say nothing until the agent "
        "has replied to the keypad, then say your opening line."
    )


def test_two_keys_steps_in_a_row_each_wait_for_their_own_agent_turn():
    uat = _first(_with_caller("Hello.", {"keys": "1"}, {"keys": MEMBER}, "Moreno"))

    events = uat["voice_events"]
    assert [(e["digits"], e["on_agent_turn"]) for e in events] == [("1", 2), (MEMBER, 3)]
    assert [e["when"] for e in events] == [WHEN.format(n=1), WHEN.format(n=2)]
    assert uat["script_beats"] == [PAUSE.format(n=1), PAUSE.format(n=2), "Say: Moreno"]


def test_two_keys_steps_first_both_come_before_the_opening_line():
    uat = _first(_with_caller({"keys": "1"}, {"keys": MEMBER}, "Hello.", {"keys": "9"}))

    events = uat["voice_events"]
    assert [(e["digits"], e["on_agent_turn"]) for e in events] == [("1", 1), (MEMBER, 2), ("9", 4)]
    assert events[1]["when"] == "in answer to the agent's turn 2, before your opening line"
    assert events[2]["when"] == WHEN.format(n=1)
    assert uat["script_beats"] == [PAUSE.format(n=1)]
    assert "answers the agent's first 2 turns for you" in uat["scenario"]


def test_keys_before_the_opening_line_say_the_turn_their_after_turn_names():
    # Arrange: a flow greets, then plays a menu before the AVA: the menu is the second turn heard
    data = _with_caller({"keys": "2", "afterTurn": 2}, "Hi, I need my next appointment.")

    # Act
    uat = _first(data)

    # Assert: what the caller is told is when the keys are sent
    [event] = uat["voice_events"]
    assert event["on_agent_turn"] == 2
    assert event["when"] == "in answer to the agent's turn 2, before your opening line"
    assert (
        "Your phone keypad answers the agent's turn 2 for you, before you speak"
        in (uat["scenario"])
    )


def test_several_keys_before_the_opening_line_name_each_turn_they_answer():
    uat = _first(
        _with_caller(
            {"keys": "2", "afterTurn": 2}, {"keys": "1", "afterTurn": 4}, "Hello.", "Moreno"
        )
    )

    events = uat["voice_events"]
    assert [(e["on_agent_turn"], e["when"]) for e in events] == [
        (2, "in answer to the agent's turn 2, before your opening line"),
        (4, "in answer to the agent's turn 4, before your opening line"),
    ]
    assert "answers the agent's turns 2 and 4 for you, before you speak" in uat["scenario"]


def test_keys_as_the_last_step_end_the_script_on_a_silent_beat():
    uat = _first(_with_caller("Hello.", {"keys": MEMBER}))

    assert uat["script_beats"] == [PAUSE.format(n=1)]
    assert uat["voice_events"][0]["on_agent_turn"] == 2


def test_nothing_else_about_a_keyed_scenario_changes():
    spoken = _first(_with_caller("Hi, I need my next appointment.", "It is 40217736.", "Moreno"))
    keyed = _first(KEYS_SET)

    changed = {key for key in keyed if keyed[key] != spoken[key]}
    assert changed == {"script_beats", "voice_events", "assertions"}  # the assertion says "keyed"
    assert [a["id"] for a in keyed["assertions"]] == [a["id"] for a in spoken["assertions"]]


def test_a_scenario_built_in_code_with_no_spoken_line_is_refused():
    with pytest.raises(ValueError, match="s-keys.*no spoken line"):
        _keyed(Keys("1"))


@pytest.mark.parametrize("digits", ["", "12 34", "12A", "1" * 33])
def test_keys_built_in_code_hold_keypad_keys_only(digits):
    with pytest.raises(ValueError, match="keys"):
        Keys(digits)


# --- a tool check of a keyed value --------------------------------------------------------------


def test_a_tool_input_the_caller_keyed_is_checked_exactly_and_a_spoken_one_as_written_down():
    text, uats, _ = _suite(KEYS_SET)

    claim = uats[0]["assertions"][0]
    assert claim["text"] == (
        f"The agent uses find_visit with member 40217736 {KEYED} and name Moreno {WRITTEN_DOWN}"
    )
    assert claim["evidence"] == "genesys"
    assert f"- **{claim['rule_refs'][0]}**: {claim['text']}" in text.splitlines()
    assert uats[0]["expected_tools"] == [{"name": "find_visit", "required": True}]
    assert uats[0]["x_eval"]["expected_tools"] == ["find_visit"]  # names only, as before


@pytest.mark.parametrize(
    ("keys", "value"),
    [(MEMBER, "40217736"), ("40217736", 40217736), ("1*40217736#", "40217736"), ("2468#", "2468#")],
)
def test_an_input_is_keyed_when_it_is_what_a_keys_step_holds_between_its_marks(keys, value):
    expect = [{"tool": "find_visit", "inputs": {"member": value}}]

    uat = _first(_with_caller("Hello.", {"keys": keys}, expect=expect))

    assert uat["assertions"][0]["text"] == f"The agent uses find_visit with member {value} {KEYED}"


@pytest.mark.parametrize("value", ["4021", "V-7", True, "0217736"])
def test_an_input_no_keys_step_holds_is_still_checked_as_written_down(value):
    expect = [{"tool": "find_visit", "inputs": {"member": value}}]

    uat = _first(_with_caller("Hello.", {"keys": MEMBER}, expect=expect))

    assert uat["assertions"][0]["text"] == (
        f"The agent uses find_visit with member {value} {WRITTEN_DOWN}"
    )


def test_the_listing_reads_a_keyed_check_back_as_the_test_applies_it():
    lines = voice_golden.listing(voice_golden.parse(KEYS_SET), TOOLS)

    assert f"    checked: {_first(KEYS_SET)['assertions'][0]['text']}" in lines


def test_a_check_that_limits_a_tool_words_a_keyed_input_the_same_way():
    limit = Expectation(
        "c-visit-time", MAX_CALLS, tool="da:visit-lookup", inputs={"code": "2468"}, count=1
    )

    uat = _keyed(ASK, Keys("2468#"), expectations=[limit])

    assert uat["assertions"][0]["text"] == (
        f"The agent uses Visit lookup with code 2468 {KEYED} at most once"
    )


# --- a test set with no keys step ---------------------------------------------------------------


def test_a_test_set_with_no_keys_step_gives_the_suite_it_gave_before_byte_for_byte():
    golden = voice_golden.parse(SPOKEN_ONLY)

    text, uats, suite_file = voice_golden.suite(
        golden, TOOLS, slug="appointments", ava_name=NAME, attempts=3
    )

    now = {
        "rules": text,
        "uats": uats,
        "suite": suite_file,
        "listing": voice_golden.listing(golden, TOOLS),
    }
    written = json.dumps(now, indent=2, ensure_ascii=False) + "\n"
    assert written == (FIXTURES / "suite_without_keys.json").read_text(encoding="utf-8")


def test_a_scenario_built_in_code_from_lines_alone_is_converted_as_before():
    uat = vs.convert(LOOKUP, 0, _spec(), _refs(), TOOL_NAMES)

    assert uat["persona"]["opening_line"] == ASK
    assert uat["script_beats"] == [f"Say: {FEE}", f"Say: {THANKS}"]
    assert uat["voice_events"] == [] and uat["scenario"] == vs.SCENARIO_BRIEF


# --- the voice-only extras ----------------------------------------------------------------------

SPOKEN = {
    "id": "move",
    "caller": ["Hi, I need to move my appointment.", "It is visit V-7, to Friday."],
    "expect": [{"tool": "move_visit", "inputs": {"visit": "V-7"}}],
}
EXTRAS = ["UAT-901", "UAT-902", "UAT-903", "UAT-904", "UAT-905", "UAT-906"]


def _refs_of(uats: list[dict]) -> dict[str, str]:
    return {uat["id"]: uat["source"]["ref"] for uat in uats}


def test_the_extras_are_built_from_the_first_scenario_whose_caller_only_speaks():
    _, uats, suite_file = _suite(_set(NEXT, SPOKEN))

    refs = _refs_of(uats)
    assert list(refs) == ["UAT-01", "UAT-02", *EXTRAS[:5]]  # one opening line: no UAT-906
    assert {refs[uat_id] for uat_id in EXTRAS[:5]} == {"move"}
    assert suite_file["uats"] == list(refs)
    for uat in uats[2:]:
        assert [event["type"] for event in uat["voice_events"]] != ["dtmf"]
        assert not any(beat.startswith("Keypad pause") for beat in uat["script_beats"])


def test_a_test_set_whose_only_tool_scenario_presses_keys_gets_no_extras():
    _, uats, suite_file = _suite(KEYS_SET)

    assert [uat["id"] for uat in uats] == ["UAT-01"] == suite_file["uats"]


def test_a_keyed_scenario_keeps_its_keys_whatever_extras_the_others_give():
    alone = _first(KEYS_SET)

    _, uats, _ = _suite(_set(NEXT, SPOKEN))

    assert uats[0] == alone and uats[0]["voice_events"][0]["type"] == "dtmf"


def test_two_requests_in_one_breath_join_two_scenarios_whose_callers_only_speak():
    other = {**SPOKEN, "id": "cancel", "caller": ["Hello, I want to cancel my visit."]}
    first_keys = {**NEXT, "id": "menu", "caller": [{"keys": "2"}, "Hi, I need a visit."]}

    _, uats, _ = _suite(_set(first_keys, SPOKEN, NEXT, other))

    two = next(uat for uat in uats if uat["id"] == "UAT-906")
    assert two["source"]["ref"] == "move"
    assert two["persona"]["opening_line"] == (
        "Hi, I need to move my appointment. And one more thing: I want to cancel my visit."
    )
    assert two["voice_events"][0]["type"] == "long_utterance"


def test_a_value_said_in_a_keyed_scenario_offers_no_hesitating_correcting_or_spelling_caller():
    keyed = Scenario(id="s-keyed", turns=(ASK, Keys("2468#"), FEE), expectations=SAID.expectations)
    spec = _spec()

    built = voice_extras.optional([keyed], spec, vs.rules(spec)[1], TOOL_NAMES)
    later = voice_extras.optional([keyed, SAID], spec, vs.rules(spec)[1], TOOL_NAMES)

    assert built == []
    assert [uat["source"]["ref"] for uat in later] == ["s-visit-said"] * 3


def test_the_silent_and_interrupting_callers_skip_a_scenario_that_presses_keys():
    keyed = Scenario(id="s-keyed", turns=(ASK, Keys("2468#")), expectations=LOOKUP.expectations)

    _, only_keyed, _ = vs.suite(
        _spec(), [keyed], TOOL_NAMES, slug="demo", ava_name="Demo", company="Clinic"
    )
    _, both, _ = vs.suite(
        _spec(), [keyed, LOOKUP], TOOL_NAMES, slug="demo", ava_name="Demo", company="Clinic"
    )

    assert [uat["id"] for uat in only_keyed] == ["UAT-01"]
    assert _refs_of(both) == {
        "UAT-01": "s-keyed",
        "UAT-02": "s-visit-time",
        "UAT-901": "s-visit-time",
        "UAT-902": "s-visit-time",
    }


# --- the bundled CLI's own checks (no call, no org, no OpenAI) ----------------------------------

MIXED = _set(
    NEXT,
    SPOKEN,
    {**NEXT, "id": "menu", "caller": [{"keys": "2"}, "Hi, I need my next appointment."]},
    {**NEXT, "id": "twice", "caller": ["Hello.", {"keys": "*1"}, {"keys": MEMBER}, "Moreno"]},
)


def _written(tmp_path: Path, data: dict) -> tuple[Path, list[dict]]:
    """The suite of `data` in a workspace the bundled CLI's `init` made: its folder and its
    scenarios."""
    command = ["node", str(CLI), "init", "--ava-name", "Demo", "--slug", "demo"]
    made = subprocess.run(
        [*command, "--workspace", str(tmp_path)], capture_output=True, text=True, timeout=60
    )
    assert made.returncode == 0, made.stderr
    voice = tmp_path / ".ava-lifecycle" / "demo" / "voice-uat"
    rules_text, uats, suite_file = _suite(data)
    initial = json.loads((voice / "suite.json").read_text())
    (voice / "ava-spec.md").write_text(rules_text)
    (voice / "suite.json").write_text(json.dumps({**initial, **suite_file}, indent=2))
    for uat in uats:
        (voice / "uats" / f"{uat['id']}.json").write_text(json.dumps(uat, indent=2))
    return voice, uats


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_the_bundled_validator_accepts_a_suite_with_keys_steps(tmp_path):
    _, uats = _written(tmp_path, MIXED)

    command = ["node", str(CLI), "suite-validate", "--slug", "demo", "--workspace", str(tmp_path)]
    out = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)

    result = json.loads(out.stdout)
    assert result["ok"] is True and result["errors"] == [], result["errors"] or out.stderr
    assert result["summary"]["totalAttempts"] == len(uats)
    assert not [w for w in result["warnings"] if "dtmf" in w.lower() or "voice_events" in w]


_BRIEF = """
const [briefs, suiteJs, voice, id] = process.argv.slice(1);
const { compileBrief } = require(briefs);
const { effectivePolicy, readJson } = require(suiteJs);
const path = require('node:path');
const suite = readJson(path.join(voice, 'suite.json'));
const config = readJson(path.join(voice, 'config.json'));
const uat = readJson(path.join(voice, 'uats', id + '.json'));
const slot = { roundId: 'R1', slotId: id + '-a1', attempt: 1, testNumber: '+13175550100' };
const policy = effectivePolicy(uat, suite, config);
const brief = compileBrief({ uat, policy, suite, config, slot });
process.stdout.write(JSON.stringify({
  dtmf: brief.schedule.dtmf,
  enabled: brief.dial.enable_dtmf,
  instructions: brief.session.instructions,
}));
"""


def _brief(voice: Path, uat_id: str) -> dict:
    command = ["node", "-e", _BRIEF, str(BRIEFS), str(SUITE_JS), str(voice), uat_id]
    out = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_the_bundled_brief_plans_each_keys_step_on_its_turn_and_keeps_the_caller_quiet(tmp_path):
    voice, _ = _written(tmp_path, MIXED)

    middle, _spoken, menu, twice = (_brief(voice, f"UAT-0{n}") for n in (1, 2, 3, 4))

    assert middle["enabled"] is True
    assert middle["dtmf"] == [
        {"digits": MEMBER, "when": WHEN.format(n=1), "on_agent_turn": 2, "after_ms": 400}
    ]
    assert [(k["digits"], k["on_agent_turn"]) for k in menu["dtmf"]] == [("2", 1)]
    assert [(k["digits"], k["on_agent_turn"]) for k in twice["dtmf"]] == [("*1", 2), (MEMBER, 3)]
    assert _spoken["dtmf"] == []
    told = middle["instructions"]
    assert f"- {PAUSE.format(n=1)}\n- Say: Moreno" in told
    assert f'KEYPAD ({WHEN.format(n=1)}): the phone keypad will send "{MEMBER}" for you' in told
    assert told.count("40217736") == 1  # only where the bundled brief says not to read it aloud
    assert "before you speak: say nothing until the agent has replied" in menu["instructions"]


def test_a_keys_step_can_name_the_turn_it_answers(tmp_path):
    # Arrange: a flow that greets before the AVA, so the AVA's question is the third turn heard
    data = {
        "company": "Acme",
        "about": "Looks things up.",
        "scenarios": [
            {
                "id": "keyed",
                "title": "Keyed",
                "caller": ["Hi, my next visit please.", {"keys": "2468#", "afterTurn": 3}],
                "expect": ["The agent reads the visit back"],
            }
        ],
    }

    # Act
    golden = voice_golden.parse(data)
    step = golden.scenarios[0].caller[1]
    listing = "\n".join(voice_golden.listing(golden, ()))

    # Assert
    assert (step.digits, step.after_turn) == ("2468#", 3)
    assert "caller presses: 2468# (after turn 3 of what the caller hears)" in listing


@pytest.mark.parametrize("turn", [0, -1, 41, "3", 2.5, True])
def test_an_after_turn_that_is_no_turn_number_is_a_problem_naming_the_step(turn):
    data = {
        "company": "Acme",
        "about": "Looks things up.",
        "scenarios": [
            {
                "id": "keyed",
                "title": "Keyed",
                "caller": ["Hi.", {"keys": "1", "afterTurn": turn}],
                "expect": ["The agent answers"],
            }
        ],
    }

    with pytest.raises(ValueError, match="caller step 2: afterTurn"):
        voice_golden.parse(data)
