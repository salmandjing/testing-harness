"""The voice commands' own refusals (cli_voice): a production org, an AVA not named yet, no cap,
an AVA that changed since it was named, a second voice command while one runs. A refusal exits 2
and writes nothing: no bundled command runs, the org is not reached where the rule says so, and
the project file stays as it was. The org and the bundled CLI are fakes; every id is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import argparse
import ast
import json
from datetime import date

import pytest
from voice_flow_kit import ENABLE_ARGV, ENABLE_EXISTING, _org
from voice_kit import (
    AGENTS,
    AVA_NAME,
    ORG_ID,
    Org_,
    _bare,
    _cli,
    _clone,
    _fake,
    _launch,
    _out,
    _project,
    _project_folder,
    _record,
    _run_fake,
    _voice_project,
    _written,
)

from testing_harness import cli, cli_voice, voice_lock
from testing_harness.project import Org, load

ON = ("--ava", "orders", "--org", "test")
PACKAGE = Path(__file__).resolve().parents[1] / "src" / "testing_harness"
# Every voice command, as it is run on AVA orders in org test.
COMMANDS = {
    "voice-target": ("voice-target", *ON, "--agent-id", AGENTS["orders"]),
    "voice-golden": ("voice-golden", *ON),
    "voice-reuse": ("voice-reuse", *ON),
    "voice-enable": ("voice-enable", *ON),
    "voice-enable --confirm-apply": ("voice-enable", *ON, "--confirm-apply"),
    "voice-estimate": ("voice-estimate", *ON),
    "voice-test": ("voice-test", *ON, "--max-usd", "3"),
    "voice-judge": ("voice-judge", *ON, "--round", "R01", "--max-usd", "1"),
    "voice-calibrate": ("voice-calibrate", *ON, "--max-usd", "1"),
    "voice-report": ("voice-report", *ON),
    "voice-cleanup": ("voice-cleanup", "--org", "test"),
    "voice-cleanup --confirm-delete": ("voice-cleanup", "--org", "test", "--confirm-delete"),
}


class _Unreached(Org_):
    """An org no command may reach."""

    def __call__(self, tool: str, args: dict) -> dict:
        raise AssertionError(f"the org was reached: {tool}")


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    _launch(monkeypatch)
    monkeypatch.setattr(cli_voice, "_today", lambda: date(2026, 12, 3))


@pytest.fixture
def root(tmp_path) -> Path:
    return _clone(tmp_path)


@pytest.fixture
def folder(tmp_path) -> Path:
    return _project_folder(tmp_path)


def _refused(monkeypatch, tmp_path, folder, root, project, argv, capsys, org=None) -> str:
    """Run a command that must be refused: exit 2, no bundled command run, the project file as
    it was. Returns what it printed."""
    fake = _fake(folder)
    before = json.dumps(project.to_dict())
    code = _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv, org=org)
    assert code == 2
    assert fake.calls == []
    assert json.dumps(_written(folder).to_dict()) == before
    return _out(capsys)


# --- the commands there are ---------------------------------------------------------------------


def test_the_feature_brings_exactly_the_ten_voice_commands_each_with_its_ava_and_org():
    top, table = cli.parser()

    assert set(cli_voice.COMMANDS) == {
        "voice-target",
        "voice-golden",
        "voice-reuse",
        "voice-enable",
        "voice-estimate",
        "voice-test",
        "voice-judge",
        "voice-calibrate",
        "voice-report",
        "voice-cleanup",
    }
    for name, argv in COMMANDS.items():
        args = top.parse_args(["P", *argv])
        assert table[args.command] is cli_voice.COMMANDS[args.command], name
        assert args.org == "test" and hasattr(args, "ava")


@pytest.mark.parametrize("command", ["voice-test", "voice-judge", "voice-calibrate"])
def test_a_cap_has_no_default(command):
    top, _ = cli.parser()
    extra = ("--round", "R01") if command == "voice-judge" else ()

    args = top.parse_args(["P", command, *ON, *extra])

    assert args.max_usd is None  # nothing is spent on an amount nobody typed


def test_only_the_two_confirm_flags_write_to_the_org_and_both_are_off_unless_typed():
    top, _ = cli.parser()

    assert top.parse_args(["P", "voice-enable", *ON]).confirm_apply is False
    assert top.parse_args(["P", "voice-cleanup", "--org", "test"]).confirm_delete is False
    with pytest.raises(SystemExit):  # no other command takes either flag
        top.parse_args(["P", "voice-test", *ON, "--confirm-apply"])
    with pytest.raises(SystemExit):
        top.parse_args(["P", "voice-reuse", *ON, "--confirm-apply"])


def test_no_other_part_of_the_tool_starts_voice_testing():
    """Only the voice command line imports the modules that place calls or write to the org."""
    paid = {"voice_test", "voice_judge", "voice_setup", "voice_teardown", "voice_spend"}
    readers = set()
    for path in PACKAGE.rglob("*.py"):
        if path.name.startswith("voice") or path.name == "cli_voice.py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or "", *(alias.name for alias in node.names)]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            if any(name.rsplit(".", 1)[-1] in paid for name in names):
                readers.add(path.name)
    assert readers == set()


# --- a production org ---------------------------------------------------------------------------


@pytest.mark.parametrize("command", list(COMMANDS))
def test_every_voice_command_refuses_a_production_org_before_it_reaches_it(
    monkeypatch, tmp_path, folder, root, capsys, command
):
    project = _voice_project(purpose="production")

    said = _refused(
        monkeypatch, tmp_path, folder, root, project, COMMANDS[command], capsys, org=_Unreached()
    )

    assert "org 'test' is a production org: voice testing runs in a test org only" in said
    assert "it adds objects to the org and its calls run the AVA's tools for real" in said
    assert "The Monitor works in a production org." in said


@pytest.mark.parametrize("command", ["voice-enable --confirm-apply", "voice-test"])
def test_a_test_org_that_is_the_same_org_as_a_production_one_is_refused(
    monkeypatch, tmp_path, folder, root, capsys, command
):
    project = _voice_project().with_org("live", Org(purpose="production", org_id=ORG_ID))

    said = _refused(
        monkeypatch, tmp_path, folder, root, project, COMMANDS[command], capsys, org=_Unreached()
    )

    assert "org 'test' is a production org" in said


def test_there_is_no_flag_that_lets_a_voice_command_into_a_production_org():
    top, _ = cli.parser()
    [commands] = [a for a in top._actions if isinstance(a, argparse._SubParsersAction)]
    for name in cli_voice.COMMANDS:
        options = {flag for a in commands.choices[name]._actions for flag in a.option_strings}
        assert not [flag for flag in options if "prod" in flag or "force" in flag], name
        assert "--org" in options


# --- a line through an existing flow (voice-enable --inbound-flow) ------------------------------


@pytest.mark.parametrize("confirm", [(), ("--confirm-apply",)])
def test_bot_flow_without_inbound_flow_is_refused_before_anything_runs(
    tmp_path, folder, root, monkeypatch, capsys, confirm
):
    fake = _fake(folder)
    org = _org()
    argv = ("voice-enable", "--ava", "orders", "--org", "test", "--bot-flow", "x", *confirm)
    assert _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *argv, org=org) == 2
    assert fake.calls == [] and org.asked == []
    assert "--bot-flow names the bot flow of an existing inbound flow" in _out(capsys)


@pytest.mark.parametrize("confirm", [(), ("--confirm-apply",)])
def test_a_production_org_is_refused_with_an_existing_flow_too(
    tmp_path, folder, root, monkeypatch, capsys, confirm
):
    fake = _fake(folder, ENABLE_EXISTING)
    org = _org()
    project = _project(purpose="production")
    argv = (*ENABLE_ARGV, *confirm)
    assert _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv, org=org) == 2
    assert fake.calls == [] and org.asked == []
    assert "voice testing runs in a test org only" in _out(capsys)


@pytest.mark.parametrize(
    "speech", [("--greeting", "Hello."), ("--tts-engine", "E", "--tts-voice", "V")]
)
def test_the_production_greeting_and_voice_are_refused_with_an_existing_flow(
    tmp_path, folder, root, monkeypatch, capsys, speech
):
    fake = _fake(folder, ENABLE_EXISTING)
    org = _org()
    argv = (*ENABLE_ARGV, *speech)
    assert _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *argv, org=org) == 2
    assert fake.calls == [] and org.asked == []
    assert "your flow's own apply" in _out(capsys)


def test_a_voice_engine_without_its_voice_is_refused_before_anything_runs(
    tmp_path, folder, root, monkeypatch, capsys
):
    fake = _fake(folder)
    org = _org()
    argv = ("voice-enable", "--ava", "orders", "--org", "test", "--tts-engine", "ElevenLabs V4 TTS")
    assert _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *argv, org=org) == 2
    assert fake.calls == [] and org.asked == []
    assert "--tts-engine and --tts-voice go together" in _out(capsys)


# --- an AVA not named yet -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [name for name in COMMANDS if name not in ("voice-target", "voice-cleanup")]
    + ["voice-cleanup --ava"],
)
def test_a_key_the_project_does_not_hold_is_refused_saying_how_to_name_an_ava(
    monkeypatch, tmp_path, folder, root, capsys, command
):
    argv = COMMANDS.get(command) or ("voice-cleanup", *ON)
    if command == "voice-cleanup --confirm-delete":
        argv = ("voice-cleanup", *ON, "--confirm-delete")

    said = _refused(monkeypatch, tmp_path, folder, root, _bare(), argv, capsys, org=_Unreached())

    assert "no AVA 'orders' in the project: voice-target --ava orders --agent-id <id>" in said


@pytest.mark.parametrize("command", ["voice-golden", "voice-estimate", "voice-test"])
def test_a_key_with_no_ava_named_for_it_is_refused(
    monkeypatch, tmp_path, folder, root, capsys, command
):
    project = _bare().with_ava("orders", AVA_NAME)  # the key is known; no AVA was named for it

    said = _refused(monkeypatch, tmp_path, folder, root, project, COMMANDS[command], capsys)

    assert "voice-target --ava orders --org test --agent-id <id>" in said


def test_enabling_a_key_with_no_ava_named_scans_then_refuses_and_writes_nothing(
    monkeypatch, tmp_path, folder, root, capsys
):
    project = _bare().with_ava("orders", AVA_NAME)
    fake = _fake(folder)
    argv = COMMANDS["voice-enable --confirm-apply"]

    code = _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv)

    assert code == 2
    assert "voice-enable needs these first:" in _out(capsys)
    assert fake.confirmed() == [] and _written(folder) == project  # only the scan's reads ran


def test_the_scan_of_a_key_with_no_ava_named_says_it_is_missing_and_writes_nothing(
    monkeypatch, tmp_path, folder, root, capsys
):
    project = _bare().with_ava("orders", AVA_NAME)
    fake = _fake(folder)

    code = _cli(monkeypatch, tmp_path, folder, root, project, fake, *COMMANDS["voice-enable"])

    assert code == 1
    assert "missing: an AVA to call for orders in test" in _out(capsys)
    assert fake.confirmed() == [] and _written(folder) == project


# --- no cap -------------------------------------------------------------------------------------


def test_a_voice_test_without_a_cap_is_refused_before_the_org_is_reached(
    monkeypatch, tmp_path, folder, root, capsys
):
    said = _refused(
        monkeypatch, tmp_path, folder, root, _voice_project(), ("voice-test", *ON), capsys,
        org=_Unreached(),
    )  # fmt: skip

    assert "voice-test needs --max-usd: the most you agree to spend on this run" in said
    assert not (folder / "voice").exists()


def test_a_judging_without_a_cap_is_refused_before_the_org_is_reached(
    monkeypatch, tmp_path, folder, root, capsys
):
    # Arrange: a round that left a call unjudged, as a voice test recorded it.
    fake = _run_fake(folder)
    project = _voice_project()
    assert _cli(monkeypatch, tmp_path, folder, root, project, fake, *COMMANDS["voice-test"]) == 0
    done = _written(folder)
    round_dir = folder / "voice" / ".ava-lifecycle" / "orders" / "voice-uat" / "rounds" / "R01"
    (round_dir / "judge" / "UAT-01-A1.json").unlink()
    capsys.readouterr()
    calls = len(fake.calls)

    # Act
    judge = ("voice-judge", *ON, "--round", "R01")
    code = _cli(monkeypatch, tmp_path, folder, root, None, fake, *judge, org=_Unreached())

    # Assert
    assert code == 2 and len(fake.calls) == calls
    assert "voice-judge needs --max-usd" in _out(capsys) and _written(folder) == done


# --- an AVA that changed since it was named -----------------------------------------------------


@pytest.mark.parametrize(
    ("org", "said"),
    [
        (Org_(live="4.0"), "version 3.0 then, version 4.0 now"),
        (Org_(tools=("Clock",)), "changed since it was named for orders"),
        (Org_(live=None), "no ProductionReady version now"),
    ],
)
def test_a_voice_test_of_an_ava_that_changed_is_refused_with_nothing_dialled(
    monkeypatch, tmp_path, folder, root, capsys, org, said
):
    printed = _refused(
        monkeypatch, tmp_path, folder, root, _voice_project(), COMMANDS["voice-test"], capsys,
        org=org,
    )  # fmt: skip

    assert said in printed and "Nothing was dialled." in printed
    assert "voice-target --ava orders --org test --agent-id" in printed
    assert org.calls and set(org.calls) <= {"get_ava", "get_latest_published_version"}  # reads


# --- one voice command at a time, and nobody's record lost --------------------------------------


def test_a_second_voice_command_is_refused_while_one_runs(
    monkeypatch, tmp_path, folder, root, capsys
):
    with voice_lock.held(folder / ".state", "voice-test --ava orders --org test", org_write=True):
        said = _refused(
            monkeypatch, tmp_path, folder, root, _voice_project(), COMMANDS["voice-test"], capsys,
            org=_Unreached(),
        )  # fmt: skip

    assert "`voice-test --ava orders --org test`" in said
    assert "is running on this project, so this command was refused and wrote nothing" in said


def test_the_estimate_runs_while_a_voice_command_holds_the_project(
    monkeypatch, tmp_path, folder, root, capsys
):
    fake = _fake(folder)
    with voice_lock.held(folder / ".state", "voice-test --ava orders --org test", org_write=True):
        code = _cli(
            monkeypatch, tmp_path, folder, root, _voice_project(), fake,
            *COMMANDS["voice-estimate"],
        )  # fmt: skip

    assert code == 0 and "Voice test plan for orders in test" in _out(capsys)


def test_a_record_another_command_wrote_meanwhile_is_kept_beside_the_voice_commands(
    monkeypatch, tmp_path, folder, root, capsys
):
    # Arrange: while the voice test runs, another command appends its own record to the file.
    project = _voice_project()

    def meanwhile(fake, args):
        path = folder / "project.json"
        path.write_text(json.dumps(_record(load(path), "Monitor watch", seen=3).to_dict()))
        return fake.round.answer("run-round", args)

    fake = _run_fake(folder, run_round=meanwhile)

    # Act
    code = _cli(monkeypatch, tmp_path, folder, root, project, fake, *COMMANDS["voice-test"])

    # Assert: both records are there, numbered in the order they reached the file.
    assert code == 0, _out(capsys)
    stages = [(record.seq, record.stage) for record in _written(folder).records]
    assert stages[-2:] == [
        (len(project.records) + 1, "Monitor watch"),
        (len(project.records) + 2, "Voice test"),
    ]


# --- the org's credentials ----------------------------------------------------------------------


def test_a_missing_credentials_file_is_a_refusal_that_names_no_secret(
    monkeypatch, tmp_path, folder, root, capsys
):
    project = _project()
    (folder / "project.json").write_text(json.dumps(project.to_dict()))
    monkeypatch.setattr(cli_voice, "ROOT", root)

    code = cli.main([str(folder / "project.json"), *COMMANDS["voice-enable"]])

    assert code == 2 and "no credentials file" in _out(capsys)
    assert _written(folder) == project
