"""voice-enable --input: the AVA's start values on a template test line, from the command line to
the bot flow the bundled CLI renders. An AVA that reads start values (a lead's id, a name) was
reached without them on a template line (seen 2026-12-11). The bundled CLI and the org are fakes
(fixtures/voice/voice_kit.py); every name, id and value is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
import subprocess

import pytest
from voice_kit import (
    ENABLE,
    _aimed,
    _applied,
    _bare,
    _cli,
    _clone,
    _dry,
    _fake,
    _launch,
    _out,
    _project_folder,
    _written,
    node_ready,
)

from testing_harness.voice_cli import MAIN

TAKES = {"lead_id": "string", "returning": "boolean", "previous_callbacks": "integer"}
ENABLE_ARGS = ("voice-enable", "--ava", "orders", "--org", "test")
RENDER_JS = Path(__file__).resolve().parents[1] / "vendor" / "voice-uat" / "aux-ava-voice-tests"
RENDER_JS = RENDER_JS / "scripts" / "lib" / "render.js"


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    _launch(monkeypatch)


@pytest.fixture
def root(tmp_path) -> Path:
    return _clone(tmp_path)


@pytest.fixture
def folder(tmp_path) -> Path:
    return _project_folder(tmp_path)


@pytest.fixture(autouse=True)
def no_secret_printed(capsys):
    yield
    _out(capsys)


def _project(inputs=TAKES):
    return _aimed(_bare(), "orders", inputs=inputs)


def test_the_scan_says_which_start_values_the_line_passes(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Act
    code = _cli(
        monkeypatch, tmp_path, folder, root, _project(), _fake(folder), *ENABLE_ARGS,
        "--input", "lead_id=1234", "--input", "returning=true",
    )  # fmt: skip

    # Assert
    assert code == 0
    said = _out(capsys)
    assert (
        "ok: the test line passes the AVA 2 of its 3 start values (lead_id=1234, returning=True); "
        "not passed: previous_callbacks"
    ) in said


def test_enabling_passes_the_typed_values_to_the_bot_flow_and_records_them(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange
    fake = _fake(folder)

    # Act
    code = _cli(
        monkeypatch, tmp_path, folder, root, _project(), fake, *ENABLE_ARGS, "--confirm-apply",
        "--input", "lead_id=1234", "--input", "previous_callbacks=2",
    )  # fmt: skip

    # Assert
    assert code == 0
    config = json.loads(fake.config_path().read_text())
    assert config["genesys"]["bot_flow"]["ava_inputs"] == {
        "lead_id": {"kind": "string", "value": "1234"},
        "previous_callbacks": {"kind": "integer", "value": 2},
    }
    record = _written(folder).records[-1]
    assert record.status == "pass"
    assert record.evidence["startValues"] == {"lead_id": "1234", "previous_callbacks": 2}
    assert "start values the bot flow passes the AVA: lead_id=1234, previous_callbacks=2" in (
        _out(capsys)
    )


def test_a_line_with_no_start_values_writes_none(tmp_path, folder, root, monkeypatch):
    # Arrange
    fake = _fake(folder)

    # Act
    code = _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *ENABLE_ARGS,
                "--confirm-apply")  # fmt: skip

    # Assert
    assert code == 0
    assert "ava_inputs" not in json.loads(fake.config_path().read_text())["genesys"]["bot_flow"]
    assert "startValues" not in _written(folder).records[-1].evidence


@pytest.mark.parametrize(
    ("pair", "said"),
    [
        ("lead=1234", "missing: the AVA takes no start value lead"),
        ("returning=yes", "missing: returning is a boolean: true or false"),
    ],
)
def test_a_value_the_ava_cannot_take_stops_the_scan_and_writes_nothing(
    tmp_path, folder, root, monkeypatch, capsys, pair, said
):
    # Arrange
    fake = _fake(folder)

    # Act
    code = _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *ENABLE_ARGS,
                "--confirm-apply", "--input", pair)  # fmt: skip

    # Assert
    assert code == 2
    assert said in _out(capsys)
    assert fake.confirmed() == []


def test_start_values_through_your_own_inbound_flow_are_refused_before_anything_runs(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange
    fake = _fake(folder)

    # Act
    code = _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *ENABLE_ARGS,
                "--inbound-flow", "Acme Main", "--input", "lead_id=1")  # fmt: skip

    # Assert
    assert code == 2
    assert "your flow passes its own" in _out(capsys)
    assert fake.calls == []


def test_a_bot_flow_already_in_the_org_is_not_kept_when_it_would_not_pass_the_values(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: an earlier run made the template bot flow without these values
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): [_dry(bot_flow="reuse"), _applied()]})

    # Act
    code = _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *ENABLE_ARGS,
                "--confirm-apply", "--input", "lead_id=1234")  # fmt: skip

    # Assert: a recorded fail, and nothing applied
    record = _written(folder).records[-1]
    assert code == 1 and record.status == "fail"
    assert "would not pass the AVA the --input start values" in record.evidence["reason"]
    assert fake.confirmed() == []


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_the_config_voice_enable_writes_renders_a_bot_flow_that_passes_the_values(
    tmp_path, folder, root, monkeypatch
):
    # Arrange: the config.json the bundled setup is handed
    fake = _fake(folder)
    _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *ENABLE_ARGS, "--confirm-apply",
         "--input", "lead_id=1234", "--input", "returning=false")  # fmt: skip
    voice_dir = fake.config_path().parent

    # Act: the bundled renderer itself
    script = (
        "const { renderGenesysAssets } = require(process.argv[1]);"
        "console.log(JSON.stringify(renderGenesysAssets(process.argv[2], 'bot-flow').results[0]));"
    )
    out = subprocess.run(
        ["node", "-e", script, str(RENDER_JS), str(voice_dir)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    # Assert
    assert out.returncode == 0, out.stderr[-400:]
    text = Path(json.loads(out.stdout)["file"]).read_text()
    assert (
        "                    inputs:\n"
        "                      lead_id:\n"
        '                        lit: "1234"\n'
        "                      returning:\n"
        "                        lit: false\n"
    ) in text
