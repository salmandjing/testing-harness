"""The calibration set (voice_calibrate, voice-calibrate): recorded calls judged again on a copy,
judge-lint and score only, compared with their right answers. No call is placed, nothing is
written to the org (never round-persist) and the project's own round and records are left as
they were. The bundled CLI is the kit's fake."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
from datetime import date

import pytest
from voice_kit import _cli, _clone, _launch, _out, _project_folder, _run_fake, _written
from voice_round_kit import Round

from test_voice_judge import CALLING, _tested
from testing_harness import cli_voice, voice_calibrate, voice_plan
from testing_harness.voice_cli import MAIN

TODAY = date(2026, 12, 3)
CALIBRATE = ("voice-calibrate", "--ava", "orders", "--org", "test")
SET = {
    "calls": [
        {"round": "R01", "slot": "UAT-01-A1", "expect": "pass"},
        {"round": "R01", "slot": "UAT-02-A1", "expect": "fail", "note": "labelled wrong here"},
        {"round": "R01", "slot": "UAT-03-A1", "expect": None},
    ]
}


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    _launch(monkeypatch)
    monkeypatch.setattr(cli_voice, "_today", lambda: TODAY)


@pytest.fixture
def root(tmp_path) -> Path:
    return _clone(tmp_path)


@pytest.fixture
def folder(tmp_path) -> Path:
    return _project_folder(tmp_path)


def _set(folder: Path, held: dict) -> None:
    file = voice_calibrate.path(folder, "orders")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(held))


def test_the_set_is_judged_again_on_a_copy_and_compared_with_its_right_answers(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: a voice test whose five calls passed, and a set naming three of them
    assert _tested(monkeypatch, tmp_path, folder, root, Round(), "--max-usd", "3") == 0
    own = voice_plan.voice_dir(folder / "voice", "orders") / "rounds" / "R01"
    judged_before = (own / "judge" / "UAT-01-A1.json").read_text()
    records = len(_written(folder).records)
    _set(folder, SET)
    _out(capsys)

    # Act
    fake = _run_fake(folder, Round())
    code = _cli(monkeypatch, tmp_path, folder, root, None, fake, *CALIBRATE, "--max-usd", "1")

    # Assert: the three named calls judged on the copy, scored, never persisted to the org
    assert code == 0
    assert fake.round.judged == [["UAT-01-A1", "UAT-02-A1", "UAT-03-A1"]]
    ran = [command for _, command in fake.commands()]
    assert not set(ran) & CALLING and "round-persist" not in ran
    assert (MAIN, "score") in fake.commands()
    said = _out(capsys).splitlines()
    assert said[0].startswith("Calibration: 1 of 2 calls right; ")
    assert "  R01 UAT-02-A1: pass, right answer fail (labelled wrong here)" in said
    assert "  R01 UAT-03-A1: pass (unlabelled)" in said
    # the project's own round and records are as they were
    assert (own / "judge" / "UAT-01-A1.json").read_text() == judged_before
    assert len(_written(folder).records) == records
    kept = sorted((folder / "calibration").glob("orders-*.json"))
    assert len(kept) == 1 and json.loads(kept[0].read_text())["calls"][0]["right"] is True


def test_a_call_not_on_file_is_refused_before_anything_is_judged(
    tmp_path, folder, root, monkeypatch, capsys
):
    assert _tested(monkeypatch, tmp_path, folder, root, Round(), "--max-usd", "3") == 0
    _set(folder, {"calls": [{"round": "R07", "slot": "UAT-01-A1", "expect": "pass"}]})
    _out(capsys)

    fake = _run_fake(folder, Round())
    code = _cli(monkeypatch, tmp_path, folder, root, None, fake, *CALIBRATE, "--max-usd", "1")

    assert code == 2 and fake.round.judged == []
    assert "names round R07, which is not on file" in _out(capsys)


@pytest.mark.parametrize(
    ("call", "said"),
    [
        ({"round": "1", "slot": "UAT-01-A1", "expect": "pass"}, "round is a round id"),
        ({"round": "R01", "slot": "x", "expect": "pass"}, "slot is a call"),
        ({"round": "R01", "slot": "UAT-01-A1", "expect": "ok"}, "expect is pass, fail or null"),
        (
            {"round": "R01", "slot": "UAT-01-A1", "expect": "pass", "assertions": {"A1": "x"}},
            "assertions maps an id",
        ),
    ],
)
def test_a_set_that_is_not_well_formed_is_refused_naming_what(tmp_path, call, said):
    file = tmp_path / "orders.json"
    file.write_text(json.dumps({"calls": [call]}))
    with pytest.raises(ValueError, match=said):
        voice_calibrate.load(file)


def test_a_named_assertion_is_compared_with_what_was_found():
    label = voice_calibrate.Label("R01", "UAT-01-A1", "fail", {"A1": "fail", "A2": "pass"})
    found = {"result": "fail", "failed": ["A1"], "model": "m"}
    compared = voice_calibrate._compared(label, found)
    assert compared["right"] is True
    assert {aid: a["right"] for aid, a in compared["assertions"].items()} == {
        "A1": True,
        "A2": True,
    }


def test_an_assertions_value_that_is_not_a_map_is_refused_as_a_set_error(tmp_path):
    file = tmp_path / "orders.json"
    call = {"round": "R01", "slot": "UAT-01-A1", "expect": "pass", "assertions": ["A1"]}
    file.write_text(json.dumps({"calls": [call]}))
    with pytest.raises(ValueError, match="assertions maps an id"):
        voice_calibrate.load(file)


def test_only_the_named_calls_are_judged_and_a_judging_outage_is_not_judged(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: a round where UAT-03-A1's judging failed (no judge file); the set names UAT-01-A1
    failed = Round(judge_errors={"UAT-03-A1": "judge_no_audio_available"})
    assert _tested(monkeypatch, tmp_path, folder, root, failed, "--max-usd", "3") == 1
    _set(folder, {"calls": [{"round": "R01", "slot": "UAT-01-A1", "expect": "pass"}]})
    _out(capsys)

    # Act: the judge fails this time too
    fake = _run_fake(folder, Round(judge_errors={"UAT-01-A1": "judge_no_audio_available"}))
    code = _cli(monkeypatch, tmp_path, folder, root, None, fake, *CALIBRATE, "--max-usd", "1")

    # Assert: UAT-03-A1, never named, is not judged; UAT-01-A1 reads not judged, not wrong
    assert code == 0
    assert fake.round.judged == [["UAT-01-A1"]]
    said = _out(capsys).splitlines()
    assert said[0].startswith("Calibration: 0 of 0 calls right")
    assert "  R01 UAT-01-A1: not judged" in said
