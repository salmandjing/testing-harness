"""What a voice test would play (voice_plan): the voice scenarios written from the project by rule,
or the files on disk when they were edited by hand; the calls a run plans (scenario order, attempts
expanded); the project's earlier calls as the estimate's history; and the suite put on disk for the
bundled CLI, its call length limit included. Planning reads only: no org, no money, no file written.
The project is the invented clinic of fixtures/voice/voice_kit.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import dataclasses
import json
import os
from datetime import date
from pathlib import Path

import pytest
from voice_kit import SUITE_IDS, VOICE_IDS, _project_folder, _voice_project

from test_voice_scenarios import LOOKUP, MOVE_SCENARIO, SAID
from testing_harness import voice_extras, voice_plan, voice_test
from testing_harness.scenarios import SAYS, Expectation, Scenario
from testing_harness.voice_cli import VoiceRefused
from testing_harness.voice_cost import PastCall

TODAY = date(2026, 12, 3)
FEE_SCENARIO = Scenario(
    id="s-visit-fee",
    turns=("What is the fee for visit V-7?",),
    expectations=(Expectation("c-visit-time", SAYS, text="40"),),
)
GOLDEN = ("s-visit-time", "s-move-escalates", "s-visit-fee")
# A clinic whose first golden scenario's lookup carries the visit code the caller says: it offers
# all four optional extras, UAT-903 to UAT-906 (tests/test_voice_extras.py).
EVERY_EXTRA = (SAID, MOVE_SCENARIO, FEE_SCENARIO)
OPTIONAL = ("UAT-903", "UAT-904", "UAT-905", "UAT-906")


@pytest.fixture
def workspace(tmp_path) -> Path:
    return _project_folder(tmp_path) / "voice"  # the golden test set kept; no voice folder yet


def _planned(project=None, workspace=None, *, only=None, attempts=1, also=None):
    project = _voice_project(workspace.parent) if project is None else project
    return voice_plan.planned(
        project, "orders", "test", workspace=workspace, only=only, attempts=attempts, also=also
    )


def _ids(scenarios) -> list[str]:
    return [scenario["id"] for scenario in scenarios]


def _written(workspace, project=None, limit=180, **options):
    """The suite on disk, as a run writes it before its calls."""
    project = _voice_project(workspace.parent) if project is None else project
    plan = _planned(project, workspace, **options)
    voice_plan.write_suite(plan, "orders", workspace=workspace, max_call_seconds=limit)
    return plan


def _folder(workspace) -> Path:
    return voice_plan.voice_dir(workspace, "orders")


def _json(path: Path):
    return json.loads(path.read_text())


def _put(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))


def _snapshot(root: Path) -> dict[str, int]:
    return {str(p.relative_to(root)): p.stat().st_mtime_ns for p in sorted(root.rglob("*"))}


# --- the history --------------------------------------------------------------------------------


def test_the_voice_folder_is_the_bundled_clis_suite_folder(workspace):
    assert voice_plan.voice_dir(workspace, "orders") == (
        workspace / ".ava-lifecycle" / "orders" / "voice-uat"
    )


def test_history_joins_each_call_to_its_judge_file_and_skips_broken_ones(workspace):
    # Arrange
    rounds = _folder(workspace) / "rounds"
    _put(
        rounds / "R01" / "calls" / "UAT-01-A1.json",
        {"uat_id": "UAT-01", "usage": {"live_seconds": 50}},
    )
    _put(rounds / "R01" / "judge" / "UAT-01-A1.json", {"judge_cost_usd": 0.1})
    _put(
        rounds / "R01" / "calls" / "UAT-02-A1.json",
        {"uat_id": "UAT-02", "usage": {"live_seconds": 70}},
    )
    _put(rounds / "R02" / "calls" / "UAT-01-A1.json", "{not json")
    _put(rounds / "R02" / "calls" / "UAT-03-A1.json", {"uat_id": "UAT-03", "usage": {}})
    _put(
        rounds / "R02" / "calls" / "UAT-03-A2.json",
        {"uat_id": "UAT-03", "usage": {"live_seconds": -4}},
    )
    _put(
        rounds / "R02" / "calls" / "UAT-02-A1.json",
        {"uat_id": "UAT-02", "usage": {"live_seconds": 30}},
    )
    _put(rounds / "R02" / "judge" / "UAT-02-A1.json", "{broken")

    # Act
    history = voice_plan.history(workspace, "orders")

    # Assert
    assert history == [
        PastCall("UAT-01", 50, 0.1),
        PastCall("UAT-02", 70, None),
        PastCall("UAT-02", 30, None),
    ]


def test_with_no_voice_folder_there_is_no_history(workspace):
    assert voice_plan.history(workspace, "orders") == []


# --- what a run would play ----------------------------------------------------------------------


def test_the_plan_is_the_generated_suite_at_the_version_callers_reach(workspace):
    # Act
    plan = _planned(workspace=workspace)

    # Assert
    assert [s["id"] for s in plan.scenarios] == list(VOICE_IDS)
    assert plan.calls == VOICE_IDS
    assert (plan.attempts, plan.edited, plan.version) == (1, False, "3.0")
    assert plan.scenarios[0]["source"]["ref"] == "s-visit-time"
    assert plan.scenarios[3]["source"]["extra"] is True


def test_voice_testing_not_on_is_refused(workspace):
    with pytest.raises(VoiceRefused) as refused:
        _planned(_voice_project(enabled=False), workspace)
    assert str(refused.value) == (
        "voice testing is not on for orders in test: voice-enable --ava orders --org test scans "
        "what it needs, and with --confirm-apply turns it on"
    )


def test_a_test_set_with_no_scenario_is_refused(workspace):
    with pytest.raises(ValueError, match="scenarios: a list with at least one scenario"):
        _planned(_voice_project(workspace.parent, scenarios=()), workspace)


def test_an_unknown_only_id_is_refused_naming_it_and_the_valid_ones(workspace):
    with pytest.raises(ValueError) as refused:
        _planned(workspace=workspace, only=["UAT-02", "UAT-77"])
    said = str(refused.value)
    assert said.startswith("--only names UAT-77,")
    for valid in (*VOICE_IDS, *GOLDEN):
        assert valid in said


@pytest.mark.parametrize("attempts", [0, 6, True, 1.5])
def test_attempts_are_one_to_five(workspace, attempts):
    with pytest.raises(ValueError, match="1 to 5"):
        _planned(workspace=workspace, attempts=attempts)


def test_only_takes_voice_ids_in_the_suites_order(workspace):
    plan = _planned(workspace=workspace, only=["UAT-902", "UAT-02"])
    assert [s["id"] for s in plan.scenarios] == ["UAT-02", "UAT-902"]


def test_a_golden_id_picks_its_own_voice_scenario_and_not_the_extras(workspace):
    plan = _planned(workspace=workspace, only=["s-visit-time"])
    assert [s["id"] for s in plan.scenarios] == ["UAT-01"]


def test_attempts_expand_the_calls_in_scenario_order(workspace):
    plan = _planned(workspace=workspace, only=["UAT-02", "UAT-01"], attempts=2)
    assert plan.calls == ("UAT-01", "UAT-01", "UAT-02", "UAT-02")
    assert plan.attempts == 2


# --- the suite on disk --------------------------------------------------------------------------


def test_write_suite_puts_the_whole_suite_and_its_digest_on_disk(workspace):
    # Act: a plan of one scenario still writes the whole suite (round-plan takes --only).
    _written(workspace, limit=150, only=["UAT-02"], attempts=2)

    # Assert
    folder = _folder(workspace)
    suite = _json(folder / "suite.json")
    assert suite["uats"] == list(SUITE_IDS)
    assert suite["defaults"]["max_call_seconds"] == 150
    assert suite["defaults"]["attempts"] == 2
    assert sorted(p.stem for p in (folder / "uats").glob("*.json")) == sorted(SUITE_IDS)
    assert (
        (folder / "ava-spec.md").read_text().startswith("# Rules derived from the golden test set")
    )
    assert (folder / voice_plan.DIGEST).is_file()
    assert _planned(workspace=workspace).edited is False


def test_write_suite_removes_stale_scenario_files_and_keeps_inits_own_keys(workspace):
    # Arrange: what the bundled init wrote, and a scenario the project no longer has.
    folder = _folder(workspace)
    init = {"notes": "from init", "uats": [], "defaults": {"attempts": 3, "max_call_seconds": 300}}
    _put(folder / "suite.json", init)
    _put(folder / "uats" / "UAT-77.json", {"id": "UAT-77"})

    # Act
    _written(workspace)

    # Assert
    suite = _json(folder / "suite.json")
    assert suite["notes"] == "from init"
    assert suite["defaults"]["max_call_seconds"] == 180
    assert not (folder / "uats" / "UAT-77.json").exists()


def test_a_hand_edited_scenario_file_is_detected_and_played_as_it_is(workspace):
    # Arrange
    _written(workspace)
    path = _folder(workspace) / "uats" / "UAT-01.json"
    edited = {**_json(path), "title": "Hand edited title"}
    path.write_text(json.dumps(edited, indent=2))

    # Act
    plan = _planned(workspace=workspace)

    # Assert
    assert plan.edited is True
    assert plan.scenarios[0] == edited


def test_a_suite_regenerated_after_a_project_change_is_not_edited(workspace):
    # Arrange: the files were written by a run; then the golden scenario's line changes.
    _written(workspace)
    changed = dataclasses.replace(FEE_SCENARIO, turns=("How much is visit V-7?",))
    project = _voice_project(workspace.parent, scenarios=(LOOKUP, MOVE_SCENARIO, changed))

    # Act
    plan = _planned(project, workspace)

    # Assert
    assert plan.edited is False
    assert plan.scenarios[2]["persona"]["opening_line"] == "How much is visit V-7?"


def test_an_edited_suite_that_cannot_be_read_is_refused_with_the_fix(workspace):
    _written(workspace)
    (_folder(workspace) / "uats" / "UAT-02.json").write_text("{not json")
    with pytest.raises(VoiceRefused, match="delete suite.digest"):
        _planned(workspace=workspace)


def test_an_edited_suite_gets_only_its_call_limit_lowered_and_its_attempts_set(workspace):
    # Arrange: a hand edit of a scenario, and the call limit raised by hand.
    _written(workspace)
    folder = _folder(workspace)
    scenario = folder / "uats" / "UAT-03.json"
    scenario.write_text(json.dumps({**_json(scenario), "title": "Edited"}))
    suite = _json(folder / "suite.json")
    suite["defaults"]["max_call_seconds"] = 600
    (folder / "suite.json").write_text(json.dumps(suite))
    before = scenario.read_text()

    # Act
    project = _voice_project()
    plan = _planned(project, workspace, attempts=2)
    notes = voice_plan.write_suite(plan, "orders", workspace=workspace, max_call_seconds=180)

    # Assert
    assert plan.edited is True
    defaults = _json(folder / "suite.json")["defaults"]
    assert defaults["max_call_seconds"] == 180 and defaults["attempts"] == 2
    assert scenario.read_text() == before
    assert notes == [
        "suite.json's call length limit was 600 s: lowered to 180 s, the limit the cap is "
        "worked out from"
    ]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("thresholds", {"listening": 2}),
        ("depth", "high"),
        ("metric_limits", {"dead_air_fail_ms": 90000}),
        ("defaults", {"attempts": 1, "success_threshold": 0.1, "max_call_seconds": 180}),
    ],
)
def test_a_hand_edit_of_a_suite_setting_that_changes_cost_or_pass_rules_is_an_edit(
    workspace, key, value
):
    _written(workspace)
    path = _folder(workspace) / "suite.json"
    path.write_text(json.dumps({**_json(path), key: value}))
    assert _planned(workspace=workspace).edited is True


def test_a_hand_edit_of_a_suite_note_is_not_an_edit(workspace):
    _written(workspace)
    path = _folder(workspace) / "suite.json"
    path.write_text(json.dumps({**_json(path), "notes": "read me"}))
    assert _planned(workspace=workspace).edited is False


@pytest.mark.parametrize("held", [120, None, 0])
def test_an_edited_suites_lower_call_limit_stays_and_a_missing_one_is_set(workspace, held):
    _written(workspace)
    folder = _folder(workspace)
    scenario = folder / "uats" / "UAT-03.json"
    scenario.write_text(json.dumps({**_json(scenario), "title": "Edited"}))
    suite = _json(folder / "suite.json")
    suite["defaults"] = {k: v for k, v in suite["defaults"].items() if k != "max_call_seconds"}
    if held is not None:
        suite["defaults"]["max_call_seconds"] = held
    (folder / "suite.json").write_text(json.dumps(suite))
    _written(workspace)
    # Absent or 0, the bundled CLI would take 300 s (suite.js effectivePolicy).
    assert _json(folder / "suite.json")["defaults"]["max_call_seconds"] == (held or 180)


# --- the optional extras ------------------------------------------------------------------------


def _without_optional(monkeypatch) -> None:
    """The generator as it was before the optional extras: it offered none."""
    monkeypatch.setattr(voice_extras, "optional", lambda *args: [])


@pytest.mark.parametrize("scenarios", [None, EVERY_EXTRA], ids=["clinic", "every-extra"])
@pytest.mark.parametrize("attempts", [1, 3])
def test_the_default_plan_plays_exactly_what_it_played_before_the_optional_extras(
    workspace, monkeypatch, scenarios, attempts
):
    # Arrange: the plan as the generator before this change made it.
    project = _voice_project(workspace.parent, scenarios=scenarios)
    with monkeypatch.context() as before_the_change:
        _without_optional(before_the_change)
        before = _planned(project, workspace, attempts=attempts)

    # Act
    after = _planned(project, workspace, attempts=attempts)

    # Assert: same ids, same order, same calls
    assert _ids(after.scenarios) == _ids(before.scenarios) == list(VOICE_IDS)
    assert after.calls == before.calls
    assert len(after.calls) == len(before.calls) == len(VOICE_IDS) * attempts
    assert after.scenarios == before.scenarios
    assert before.offered == ()


def test_also_adds_the_named_optional_extras_after_the_others_in_id_order(workspace):
    # Act
    plan = _planned(
        _voice_project(workspace.parent, scenarios=EVERY_EXTRA),
        workspace,
        also=["UAT-906", "UAT-903"],
        attempts=2,
    )

    # Assert
    assert _ids(plan.scenarios) == [*VOICE_IDS, "UAT-903", "UAT-906"]
    assert plan.calls[-4:] == ("UAT-903", "UAT-903", "UAT-906", "UAT-906")
    assert len(plan.calls) == 2 * (len(VOICE_IDS) + 2)
    assert _ids(plan.offered) == ["UAT-904", "UAT-905"]


def test_the_plan_offers_every_optional_extra_it_does_not_play(workspace):
    assert _ids(
        _planned(_voice_project(workspace.parent, scenarios=EVERY_EXTRA), workspace).offered
    ) == list(OPTIONAL)
    assert _ids(_planned(workspace=workspace).offered) == ["UAT-906"]
    assert (
        _planned(_voice_project(workspace.parent, scenarios=(MOVE_SCENARIO,)), workspace).offered
        == ()
    )


def test_also_works_with_only_and_only_may_name_an_optional_extra_itself(workspace):
    project = _voice_project(workspace.parent, scenarios=EVERY_EXTRA)
    both = _planned(project, workspace, only=["UAT-02"], also=["UAT-905"])
    direct = _planned(project, workspace, only=["UAT-904", "UAT-01"])
    twice = _planned(project, workspace, only=["UAT-905"], also=["UAT-905", "UAT-903"])
    assert _ids(both.scenarios) == ["UAT-02", "UAT-905"]
    assert _ids(direct.scenarios) == ["UAT-01", "UAT-904"]
    assert _ids(twice.scenarios) == ["UAT-903", "UAT-905"]
    assert _ids(twice.offered) == ["UAT-904", "UAT-906"]


def test_a_golden_id_never_picks_an_optional_extra_built_from_it(workspace):
    plan = _planned(
        _voice_project(workspace.parent, scenarios=EVERY_EXTRA), workspace, only=["s-visit-said"]
    )
    assert _ids(plan.scenarios) == ["UAT-01"]


@pytest.mark.parametrize(
    ("named", "refused"),
    [
        (["UAT-901"], "UAT-901"),
        (["UAT-02"], "UAT-02"),
        (["UAT-907"], "UAT-907"),
        (["s-visit-said"], "s-visit-said"),
        (["UAT-903", "UAT-77", "UAT-902"], "UAT-77, UAT-902"),
        ([], "nothing"),
    ],
)
def test_also_naming_anything_but_an_optional_extra_is_refused_with_the_ones_offered(
    workspace, named, refused
):
    with pytest.raises(ValueError) as said:
        _planned(_voice_project(workspace.parent, scenarios=EVERY_EXTRA), workspace, also=named)
    assert str(said.value) == (
        f"--also names {refused}, not an optional extra of AVA orders: it offers UAT-903, "
        "UAT-904, UAT-905, UAT-906"
    )


def test_also_on_an_ava_that_offers_no_optional_extra_says_so(workspace):
    with pytest.raises(ValueError) as said:
        _planned(
            _voice_project(workspace.parent, scenarios=(MOVE_SCENARIO,)),
            workspace,
            also=["UAT-903"],
        )
    assert str(said.value) == (
        "--also names UAT-903, not an optional extra of AVA orders: it offers none"
    )


def test_the_written_suite_holds_the_optional_extras_a_run_does_not_play(workspace):
    # Act
    plan = _written(workspace, _voice_project(workspace.parent, scenarios=EVERY_EXTRA))

    # Assert
    folder = _folder(workspace)
    assert _json(folder / "suite.json")["uats"] == [*VOICE_IDS, *OPTIONAL]
    assert sorted(p.stem for p in (folder / "uats").glob("*.json")) == sorted(
        [*VOICE_IDS, *OPTIONAL]
    )
    assert _json(folder / "uats" / "UAT-904.json")["source"]["optional"] is True
    assert _ids(plan.scenarios) == list(VOICE_IDS)


def test_a_suite_written_before_the_optional_extras_is_not_taken_for_an_edited_one(
    workspace, monkeypatch
):
    # Arrange: the files and digest as a run before this change wrote them.
    project = _voice_project(workspace.parent, scenarios=EVERY_EXTRA)
    with monkeypatch.context() as before_the_change:
        _without_optional(before_the_change)
        _written(workspace, project)
    folder = _folder(workspace)
    assert _json(folder / "suite.json")["uats"] == list(VOICE_IDS)

    # Act
    plan = _planned(project, workspace)
    estimate = voice_test.estimate_lines(
        project, "orders", "test", workspace=workspace, only=None, attempts=1, today=TODAY
    )
    voice_plan.write_suite(plan, "orders", workspace=workspace, max_call_seconds=180)

    # Assert
    assert plan.edited is False
    assert not any("edited by hand" in line for line in estimate)
    assert _ids(plan.offered) == list(OPTIONAL)
    assert _json(folder / "suite.json")["uats"] == [*VOICE_IDS, *OPTIONAL]
    assert _planned(project, workspace).edited is False


def test_an_edited_suite_offers_its_optional_extras_and_plays_one_only_when_named(workspace):
    # Arrange
    project = _voice_project(workspace.parent, scenarios=EVERY_EXTRA)
    _written(workspace, project)
    path = _folder(workspace) / "uats" / "UAT-01.json"
    path.write_text(json.dumps({**_json(path), "title": "Edited"}))

    # Act
    default = _planned(project, workspace)
    added = _planned(project, workspace, also=["UAT-904"])

    # Assert
    assert default.edited is True
    assert _ids(default.scenarios) == list(VOICE_IDS)
    assert _ids(default.offered) == list(OPTIONAL)
    assert _ids(added.scenarios) == [*VOICE_IDS, "UAT-904"]


# --- planning writes nothing --------------------------------------------------------------------


def test_planning_and_the_estimate_write_nothing(workspace):
    # Arrange: a suite and an earlier round on disk.
    _written(workspace)
    rounds = _folder(workspace) / "rounds" / "R01"
    _put(rounds / "calls" / "UAT-01-A1.json", {"uat_id": "UAT-01", "usage": {"live_seconds": 40}})
    os.utime(workspace, (1, 1))
    before = _snapshot(workspace.parent)

    # Act
    _planned(_voice_project(), workspace)
    voice_test.estimate_lines(
        _voice_project(), "orders", "test", workspace=workspace, only=None, attempts=1, today=TODAY
    )

    # Assert
    assert _snapshot(workspace.parent) == before


def test_planning_with_no_voice_folder_creates_none(workspace):
    _planned(workspace=workspace)
    voice_test.estimate_lines(
        _voice_project(), "orders", "test", workspace=workspace, only=None, attempts=1, today=TODAY
    )
    assert not workspace.exists()


def test_a_run_marks_the_lines_end_phrases_as_the_avas_own_words(workspace):
    # Arrange: a line set up before voice-enable wrote the mark
    folder = _folder(workspace)
    folder.mkdir(parents=True)
    held = {"genesys": {"platform_end_phrases": ["Goodbye."], "language": "en-US"}, "x": 1}
    (folder / "config.json").write_text(json.dumps(held))

    # Act
    _written(workspace)

    # Assert: the mark is added and nothing else in the file changes
    config = _json(folder / "config.json")
    assert config == {"genesys": {**held["genesys"], "end_phrases_are_ava": True}, "x": 1}


def test_a_run_with_no_line_config_writes_none(workspace):
    _written(workspace)
    assert not (_folder(workspace) / "config.json").exists()
