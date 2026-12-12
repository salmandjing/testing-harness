"""An AVA that places calls (voice-target --direction outbound): the person it calls answers with
the test set's first caller line, then the AVA speaks (vendor edit 10, caller_speaks_first). The
org and the bundled CLI are fakes; every id and name is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json

import pytest
from voice_kit import AT, ENABLE, _clone, _enable, _fake, _project_folder, _session

from test_voice_extras import _whole
from test_voice_only import AGENT, _golden_file, _org, _project_file
from test_voice_plan import EVERY_EXTRA
from test_voice_scenarios import SAID
from testing_harness import voice_cli, voice_only, voice_plan, voice_scenarios, voice_state
from testing_harness.scenarios import Keys, Scenario
from testing_harness.voice_cli import VoiceRefused
from testing_harness.voice_extras import EXTRA_TWO_ASKS

CALLS_A_LEAD = "You are Northwind's virtual agent. You place a voice call to a lead about a visit."


def _named(tmp_path, project=None, *, direction=None, role=None):
    session = _session(_org(role=role), tmp_path)
    return voice_only.name(
        project or _project_file(), "appointments", session, AGENT, at=AT, direction=direction
    )


def _evidence(project):
    return voice_only.target(project, "appointments", "test").evidence


# --- naming the AVA -----------------------------------------------------------------------------


def test_an_ava_named_outbound_is_recorded_so_and_the_readback_says_who_speaks_first(tmp_path):
    after, lines = _named(tmp_path, direction="outbound")

    assert _evidence(after)["direction"] == "outbound"
    assert voice_only.is_outbound(_evidence(after))
    assert any(
        "it places calls: the person it calls answers with each scenario's first caller line"
        in line
        for line in lines
    )


def test_an_ava_is_inbound_unless_named_outbound_and_a_rerun_keeps_the_direction(tmp_path):
    inbound, _ = _named(tmp_path)
    outbound, _ = _named(tmp_path, direction="outbound")
    again, _ = _named(tmp_path, outbound)

    assert _evidence(inbound)["direction"] == "inbound"
    assert _evidence(again)["direction"] == "outbound"
    assert not voice_only.is_outbound({})  # a record from before directions


def test_a_role_that_places_calls_gets_a_hint_never_a_choice(tmp_path):
    after, lines = _named(tmp_path, role=CALLS_A_LEAD)

    assert _evidence(after)["direction"] == "inbound"
    assert any("--direction outbound" in line for line in lines)


@pytest.mark.parametrize(
    "role",
    [
        "Your agent calls leads about their quote.",
        "It dials patients the day before a visit.",
        "It makes reminder calls.",
        "Rogers - Outbound callbacks.",
    ],
)
def test_other_ways_of_saying_it_places_calls_get_the_hint(tmp_path, role):
    _, lines = _named(tmp_path, role=role)

    assert any("--direction outbound" in line for line in lines)


@pytest.mark.parametrize(
    "role",
    [
        None,
        "You answer calls from patients who want to move a visit.",
        "Calls to us are recorded.",
        "Customers call us to move a visit.",
    ],
)
def test_a_role_that_answers_calls_gets_no_hint(tmp_path, role):
    _, lines = _named(tmp_path, role=role)

    assert not any("--direction outbound" in line for line in lines)


# --- the suite ----------------------------------------------------------------------------------


def test_every_person_an_outbound_ava_calls_answers_first():
    _, uats, suite_file = _whole(EVERY_EXTRA, outbound=True)

    assert uats and all(uat["caller_speaks_first"] is True for uat in uats)
    assert {uat["goal"] for uat in uats} == {voice_scenarios.ANSWERED_GOAL}
    assert all(voice_scenarios.ANSWERED_BRIEF in uat["scenario"] for uat in uats)
    assert all(voice_scenarios.SCENARIO_BRIEF not in uat["scenario"] for uat in uats)
    assert suite_file["uats"] == [uat["id"] for uat in uats]


def test_an_outbound_suite_leaves_out_the_two_requests_in_one_breath_and_nothing_else():
    _, inbound, _ = _whole(EVERY_EXTRA)
    _, outbound, _ = _whole(EVERY_EXTRA, outbound=True)

    assert EXTRA_TWO_ASKS in [uat["id"] for uat in inbound]
    assert [uat["id"] for uat in outbound] == [
        uat["id"] for uat in inbound if uat["id"] != EXTRA_TWO_ASKS
    ]


def test_an_outbound_suite_refuses_a_scenario_that_presses_keys():
    keyed = Scenario(id="s-menu", turns=(Keys("1"), *SAID.turns), expectations=SAID.expectations)

    with pytest.raises(ValueError, match="s-menu presses keys, but this AVA places its calls"):
        _whole((SAID, keyed), outbound=True)
    _whole((SAID, keyed))  # inbound: a menu before the AVA is fine


def test_an_inbound_suite_is_unchanged():
    _, uats, _ = _whole(EVERY_EXTRA)

    assert not any("caller_speaks_first" in uat for uat in uats)


# --- what a run plays ---------------------------------------------------------------------------


@pytest.fixture
def root(tmp_path) -> Path:
    return _clone(tmp_path)


@pytest.fixture
def folder(tmp_path) -> Path:
    return _project_folder(tmp_path, golden=False)


def test_a_plan_for_an_outbound_ava_has_every_person_answer_first(tmp_path, folder, root):
    named, _ = _named(tmp_path, direction="outbound")
    on, _ = _enable(named, _fake(folder, dict(ENABLE)), root, folder, tmp_path, ava="appointments")
    _golden_file(folder)

    plan = voice_plan.planned(
        on,
        "appointments",
        "test",
        workspace=folder / voice_cli.WORKSPACE,
        only=None,
        attempts=1,
    )

    assert plan.scenarios and all(s["caller_speaks_first"] for s in plan.scenarios)


def test_a_hand_edited_suite_written_for_inbound_is_refused_once_the_ava_is_outbound(
    tmp_path, folder, root
):
    # Arrange: an inbound run writes the suite, a scenario is edited by hand, then the AVA is
    # named outbound
    named, _ = _named(tmp_path)
    on, _ = _enable(named, _fake(folder, dict(ENABLE)), root, folder, tmp_path, ava="appointments")
    _golden_file(folder)
    workspace = folder / voice_cli.WORKSPACE
    plan = voice_plan.planned(
        on, "appointments", "test", workspace=workspace, only=None, attempts=1
    )
    voice_plan.write_suite(plan, "appointments", workspace=workspace, max_call_seconds=180)
    path = voice_state.suite_dir(workspace, "appointments") / "uats" / "UAT-01.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "title": "Edited by hand"}))
    outbound, _ = _named(tmp_path, on, direction="outbound")

    # Act / Assert
    with pytest.raises(VoiceRefused, match="for an AVA that answers its calls, but it is named"):
        voice_plan.planned(
            outbound, "appointments", "test", workspace=workspace, only=None, attempts=1
        )
