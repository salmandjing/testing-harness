"""What tools built on voice testing rely on, pinned so a change to the engine never breaks them:
the voice commands and their flags keep their names and meaning, a golden test set in today's
format (every form voice-golden --from takes) is still accepted, and a Voice test record keeps
every key it has today. A key the test set does not read is refused, naming it (2026-12-14: it was
passed over without a word, so a misspelt check was silently never made). Adding a command, a
flag, an optional field or a key is fine; renaming or removing one fails here."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from voice_round_kit import Round

from test_voice_results import _evidence, _round
from testing_harness import cli, voice_golden
from testing_harness.voice_ids import VOICE_TEST_STAGE

# --- the commands and their flags ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "parsed"),
    [
        (
            ["voice-target", "--ava", "orders", "--org", "test", "--agent-id", "a-1"],
            {"ava": "orders", "org": "test", "agent_id": "a-1"},
        ),
        (
            ["voice-golden", "--ava", "orders", "--from", "set.json"],
            {"ava": "orders", "from_file": "set.json"},
        ),
        (
            ["voice-estimate", "--ava", "orders", "--org", "test", "--only", "UAT-01,UAT-02",
             "--attempts", "2", "--also", "UAT-903"],
            {"ava": "orders", "org": "test", "only": "UAT-01,UAT-02", "attempts": 2,
             "also": "UAT-903"},
        ),
        (
            ["voice-test", "--ava", "orders", "--org", "test", "--only", "UAT-01", "--attempts",
             "3", "--also", "UAT-903", "--max-usd", "3"],
            {"ava": "orders", "org": "test", "only": "UAT-01", "attempts": 3, "also": "UAT-903",
             "max_usd": "3"},
        ),
        (
            ["voice-cleanup", "--org", "test", "--ava", "orders", "--line-only"],
            {"org": "test", "ava": "orders", "line_only": True, "confirm_delete": False},
        ),
        (
            ["voice-reuse", "--ava", "orders", "--org", "test", "--site", "Example Site"],
            {"ava": "orders", "org": "test", "site": "Example Site"},
        ),
    ],
    ids=["voice-target", "voice-golden", "voice-estimate", "voice-test", "voice-cleanup",
         "voice-reuse"],
)  # fmt: skip
def test_each_voice_command_keeps_its_flags_and_their_meaning(argv, parsed):
    top, table = cli.parser()

    args = top.parse_args(["P-1", *argv])

    assert argv[0] in table
    assert {name: getattr(args, name) for name in parsed} == parsed


# --- the golden test set ------------------------------------------------------------------------

EVERY_FORM = {
    "company": "Acme Clinics",
    "about": "Tells a caller when their clinic visit is and what it costs.",
    "scenarios": [
        {
            "id": "s-visit-time",
            "title": "A caller asks when their visit is",
            "caller": ["My visit code is V-7. When is my visit?", "Thanks, that is all."],
            "expect": [
                {"tool": "Visit lookup", "inputs": {"visitCode": "V-7"}},
                "The agent says when the visit is",
                {"says": "Friday"},
                {"neverSays": "I cannot help"},
            ],
        },
        {
            "id": "s-menu",
            "caller": [{"keys": "2"}, "I need to move my visit.", {"keys": "1#", "afterTurn": 3}],
            "expect": [{"transfers": True}],
        },
        {"id": "s-plain", "caller": ["What is the fee?"], "expect": [{"tool": "Fees"}]},
    ],
}


def test_a_golden_test_set_in_today_s_format_is_still_accepted():
    golden = voice_golden.parse(EVERY_FORM)

    assert (golden.company, golden.about) == ("Acme Clinics", EVERY_FORM["about"])
    assert [s.id for s in golden.scenarios] == ["s-visit-time", "s-menu", "s-plain"]
    assert golden.scenarios[0].title == "A caller asks when their visit is"
    assert len(golden.scenarios[0].expect) == 4 and len(golden.scenarios[1].caller) == 3


@pytest.mark.parametrize(
    ("where", "key"),
    [("top", "language"), ("scenario", "notes")],
)
def test_a_field_the_test_set_does_not_read_is_refused_naming_it(where, key):
    data = {**EVERY_FORM, "scenarios": [dict(s) for s in EVERY_FORM["scenarios"]]}
    held = data if where == "top" else data["scenarios"][0]
    held[key] = "en-US" if key == "language" else "kept by whoever wrote it"

    with pytest.raises(ValueError, match=f'unknown key "{key}"'):
        voice_golden.parse(data)


def test_a_golden_test_set_needs_no_field_beyond_company_about_and_scenarios():
    least = {
        "company": "Acme",
        "about": "Answers questions about visits.",
        "scenarios": [{"id": "s-1", "caller": ["Hello?"], "expect": ["The agent greets them"]}],
    }

    assert [s.id for s in voice_golden.parse(least).scenarios] == ["s-1"]


# --- the Voice test record ----------------------------------------------------------------------

EVIDENCE_KEYS = {
    "attempts", "caller", "calls", "cost", "direction", "dropped", "language", "report", "round",
    "scenarios", "scoreBars", "scoreMeans", "setEdited", "summary", "unjudged", "version",
}  # fmt: skip
SCENARIO_KEYS = {
    "attempts", "audio", "conversations", "extra", "findings", "golden", "id", "judged",
    "judgedOnly", "passed", "scores", "status", "timing", "title",
}  # fmt: skip
COST_KEYS = {
    "actualUsd", "callSeconds", "callSecondsLimit", "capUsd", "estimateUsd", "judgeUsd",
    "notCounted", "pricesAsOf",
}  # fmt: skip
CALLS_KEYS = {"judged", "passed", "placed", "planned"}


def test_a_voice_test_record_keeps_every_key_it_has_today(tmp_path):
    # Arrange
    plan, round_dir = _round(tmp_path, Round(verdicts={"UAT-02-A1": {"A1": "fail"}}))

    # Act
    evidence, _ = _evidence(plan, round_dir)

    # Assert: more keys may come; none of these may go or change its name
    assert VOICE_TEST_STAGE == "Voice test"
    assert EVIDENCE_KEYS <= set(evidence)
    assert all(SCENARIO_KEYS <= set(scenario) for scenario in evidence["scenarios"])
    assert COST_KEYS <= set(evidence["cost"])
    assert CALLS_KEYS <= set(evidence["calls"])
    assert isinstance(evidence["summary"], str) and isinstance(evidence["scenarios"], list)
