"""Standalone voice testing, from the test set to the results file: an AVA the folder did not build
is estimated, tested under a cap and reported through the commands a project uses, and its results
file holds each call's recording. An AVA that changed since it was named is refused before anything
is dialled. The org and the bundled CLI are fakes (fixtures/voice/voice_kit.py,
fixtures/voice/voice_round_kit.py)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
from datetime import date
from pathlib import Path

import pytest
from voice_kit import (
    ENABLE,
    ORG_NAME,
    _cli,
    _clone,
    _enable,
    _fake,
    _launch,
    _out,
    _project_folder,
    _run_fake,
    _written,
)
from voice_round_kit import Round

from test_voice_only import GOLDEN, NAME, _named, _org
from testing_harness import cli_voice, voice_golden

ON = ("--ava", "appointments", "--org", "test")


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    _launch(monkeypatch)
    monkeypatch.setattr(cli_voice, "_today", lambda: date(2026, 12, 10))


@pytest.fixture
def root(tmp_path) -> Path:
    return _clone(tmp_path)


@pytest.fixture
def folder(tmp_path, root) -> Path:
    """A voice-only folder: the AVA named, voice testing on, the test set kept."""
    made = _project_folder(tmp_path, golden=False)
    on, _ = _enable(
        _named(tmp_path), _fake(made, dict(ENABLE)), root, made, tmp_path, ava="appointments"
    )
    (made / "project.json").write_text(json.dumps(on.to_dict()))
    kept = voice_golden.path(made, "appointments")
    kept.parent.mkdir()
    kept.write_text(json.dumps(GOLDEN))
    return made


def _run(monkeypatch, tmp_path, folder, root, fake, org, *argv) -> int:
    return _cli(monkeypatch, tmp_path, folder, root, None, fake, *argv, org=org)


def test_the_test_set_is_estimated_tested_under_a_cap_and_reported_in_one_file(
    monkeypatch, tmp_path, folder, root, capsys
):
    fake = _run_fake(folder, Round(recorded=True))

    assert _run(monkeypatch, tmp_path, folder, root, fake, _org(), "voice-estimate", *ON) == 0
    estimate = _out(capsys)
    code = _run(
        monkeypatch, tmp_path, folder, root, fake, _org(), "voice-test", *ON, "--max-usd", "3.00"
    )
    tested = _out(capsys)
    assert _run(monkeypatch, tmp_path, folder, root, fake, _org(), "voice-report", *ON) == 0
    reported = _out(capsys)

    assert "4 calls" in estimate and "version 4.0" in estimate
    assert code == 0, tested
    record = _written(folder).records[-1]
    assert record.stage == "Voice test" and record.evidence["version"] == "4.0"
    file = folder / "voice" / "reports" / "appointments-R01.html"
    assert str(file) in reported and "4 recordings inside" in reported
    page = file.read_text()
    assert NAME in page and "Moves an appointment" in page and ORG_NAME in page
    assert page.count("data:audio/wav;base64,") == 4
    assert "http://" not in page and "https://" not in page and page.count("<script") == 1


def test_an_ava_that_changed_since_it_was_named_is_refused_before_any_call(
    monkeypatch, tmp_path, folder, root, capsys
):
    fake = _run_fake(folder)
    before = len(_written(folder).records)

    code = _run(
        monkeypatch, tmp_path, folder, root, fake, _org(live="5.0"), "voice-test", *ON,
        "--max-usd", "3.00",
    )  # fmt: skip

    assert code == 2 and "version 4.0 then, version 5.0 now" in _out(capsys)
    assert fake.calls == [] and len(_written(folder).records) == before
