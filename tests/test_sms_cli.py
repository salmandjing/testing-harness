"""The SMS commands through the command line (cli_sms): a whole scripted test on fakes, from
sms-target to sms-cleanup; a played conversation's turn and close; the refusals every command
makes first (a production org, with no override; an AVA not named); the scan that writes
nothing; and the exit codes. The org and the clock are fakes; every id and name is invented."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from sms_fakes import (
    AT,
    BOT_NAME,
    REPLY,
    TARGET,
    FakeSmsOrg,
    bare,
    keep_golden,
    named,
    org_set_up,
    session,
    set_up,
    write_golden,
)
from testing_harness import cli, cli_sms
from testing_harness.project import load

ON = ["--ava", "orders", "--org", "test"]
ROUND = [*ON, "--round", "R01"]
ONE = [*ROUND, "--scenario", "when", "--attempt", "1"]
# Every SMS command, as it is run on AVA orders in org test.
COMMANDS = {
    "sms-target": ["sms-target", *ON, "--agent-id", TARGET],
    "sms-golden": ["sms-golden", *ON],
    "sms-enable": ["sms-enable", *ON, "--bot-flow", BOT_NAME],
    "sms-enable --confirm-apply": ["sms-enable", *ON, "--bot-flow", BOT_NAME, "--confirm-apply"],
    "sms-round": ["sms-round", *ON, "--scripted"],
    "sms-play": ["sms-play", *ROUND],
    "sms-turn": ["sms-turn", *ONE, "--text", "hi"],
    "sms-close": ["sms-close", *ONE, "--stop", "done"],
    "sms-read": ["sms-read", *ROUND],
    "sms-verdict": ["sms-verdict", *ONE, "--from", "answer.json"],
    "sms-finish": ["sms-finish", *ROUND],
    "sms-report": ["sms-report", *ON],
    "sms-cleanup": ["sms-cleanup", "--org", "test"],
    "sms-cleanup --confirm-delete": ["sms-cleanup", "--org", "test", "--confirm-delete"],
}


@pytest.fixture
def folder(tmp_path) -> Path:
    made = tmp_path / "NORTHWIND-SMS-01"
    made.mkdir()
    return made


def _cli(monkeypatch, tmp_path, folder, project, org, *argv) -> int:
    """One command line run on the project in `folder`, the org and the clock faked."""
    path = folder / "project.json"
    if project is not None:
        path.write_text(json.dumps(project.to_dict()))
    monkeypatch.setattr(cli_sms, "_session", lambda ctx, key: session(org, tmp_path))
    monkeypatch.setattr(cli_sms, "_clock", org.clock.clock)
    monkeypatch.setattr(cli, "now", lambda: AT)
    return cli.main([str(path), *argv])


def _answer(sentences: int = 1, verdict: str = "pass") -> dict:
    """A judge's well-formed answer: each sentence passed on the AVA's reply, each of the three
    results given `verdict`, quoting that reply at turn 1."""
    from testing_harness import sms_judge

    return {
        "sentences": [
            {"id": f"S{n}", "verdict": "pass", "quote": REPLY, "why": "said"}
            for n in range(1, sentences + 1)
        ],
        "results": {
            r: {"verdict": verdict, "turn": 1, "quote": REPLY, "why": "fine"}
            for r in sms_judge.RESULTS
        },
        "summary": "answered as asked",
    }


def test_the_feature_brings_the_sms_commands_each_with_its_org():
    top, table = cli.parser()

    assert set(cli_sms.COMMANDS) == {
        "sms-target",
        "sms-golden",
        "sms-enable",
        "sms-round",
        "sms-play",
        "sms-turn",
        "sms-close",
        "sms-read",
        "sms-verdict",
        "sms-finish",
        "sms-report",
        "sms-cleanup",
    }
    for name, argv in COMMANDS.items():
        args = top.parse_args(["P", *argv])
        assert table[args.command] is cli_sms.COMMANDS[args.command], name
        assert args.org == "test"


def test_a_scripted_test_from_target_to_cleanup(monkeypatch, tmp_path, folder, capsys):
    org = FakeSmsOrg()

    def run(*argv, project=None) -> tuple[int, str]:
        code = _cli(monkeypatch, tmp_path, folder, project, org, *argv)
        said = capsys.readouterr()
        return code, said.out + said.err

    code, out = run("sms-target", *ON, "--agent-id", TARGET, project=bare())
    assert code == 0, out
    assert "Northwind Concierge" in out and "version 3.0" in out and org.writes() == []
    handed = write_golden(folder)
    code, out = run("sms-golden", *ON, "--from", str(handed))
    assert code == 0, out
    assert (folder / "golden" / "orders.json").is_file() and "Hi, when is my visit?" in out
    code, out = run("sms-enable", *ON, "--bot-flow", BOT_NAME)
    assert code == 0, out
    assert "Enabling would create" in out and org.writes() == []
    assert "A voice bot flow:" in out and 'sends the tool\'s own "Hi" first' in out
    code, out = run("sms-enable", *ON, "--bot-flow", BOT_NAME, "--confirm-apply")
    assert code == 0, out
    assert org.writes() == [
        "create_open_messaging_integration",
        "create_flow",
        "route_message_recipient",
    ]
    assert load(folder / "project.json").records[-1].stage == "SMS setup"
    records = len(load(folder / "project.json").records)
    code, out = run("sms-round", *ON, "--scripted")
    assert code == 0, out
    assert "SMS round R01 of orders in test: scripted, 1 conversation" in out
    assert "uv run th" in out and len(load(folder / "project.json").records) == records
    code, out = run("sms-play", *ROUND)
    assert code == 0, out
    sent = [a["text"] for t, a in org.calls if t == "send_open_message"]
    # Through a voice bot flow the tool texts its own opener first (sms_play), then the script
    assert sent == ["Hi", "Hi, when is my visit?", "It is visit V-7. Thanks, bye now"]
    assert "3 texts sent, the first the tool's opener" in out
    code, out = run("sms-read", *ROUND)
    assert code == 0, out
    answer = tmp_path / "answer.json"
    answer.write_text(json.dumps(_answer()))
    code, out = run("sms-verdict", *ONE, "--from", str(answer), "--judged-by", "sonnet")
    assert code == 0, out
    code, out = run("sms-finish", *ROUND)
    assert code == 0, out
    record = load(folder / "project.json").records[-1]
    assert (record.stage, record.status) == ("SMS test", "pass")
    code, out = run("sms-report", *ON)
    assert code == 0, out
    assert list((folder / "sms").rglob("*.html"))
    code, out = run("sms-cleanup", "--org", "test")
    assert code == 0, out
    assert org.integrations and "delete" in out
    code, out = run("sms-cleanup", "--org", "test", "--confirm-delete")
    assert code == 0, out
    assert org.integrations == {}
    assert not [f for f in org.flows if f.startswith("msg-")]
    assert load(folder / "project.json").records[-1].stage == "SMS cleanup"


def test_a_played_conversation_takes_a_turn_and_a_close(monkeypatch, tmp_path, folder, capsys):
    org = FakeSmsOrg()
    org_set_up(org)
    keep_golden(folder)
    project = set_up(named(bare()))
    code = _cli(monkeypatch, tmp_path, folder, project, org, "sms-round", *ON)
    assert code == 0, capsys.readouterr()
    assert "brief-when-a1.md" in capsys.readouterr().out
    code = _cli(monkeypatch, tmp_path, folder, None, org, "sms-turn", *ONE, "--text", "Hi there")
    shown = json.loads(capsys.readouterr().out)
    assert code == 0 and shown["replies"] == [REPLY] and shown["turn"] == 1
    code = _cli(monkeypatch, tmp_path, folder, None, org, "sms-turn", *ONE, "--text", "")
    assert code == 2 and "empty" in capsys.readouterr().err
    code = _cli(monkeypatch, tmp_path, folder, None, org, "sms-close", *ONE, "--stop", "done")
    assert code == 0 and "closed when, attempt 1 of round R01: done" in capsys.readouterr().out


def test_a_text_the_org_refuses_exits_1(monkeypatch, tmp_path, folder, capsys):
    org = FakeSmsOrg(fail={"send_open_message"})
    org_set_up(org)
    keep_golden(folder)
    project = set_up(named(bare()))
    assert _cli(monkeypatch, tmp_path, folder, project, org, "sms-round", *ON) == 0
    capsys.readouterr()
    code = _cli(monkeypatch, tmp_path, folder, None, org, "sms-turn", *ONE, "--text", "hi")
    assert code == 1 and "could not be sent" in capsys.readouterr().err
    code = _cli(monkeypatch, tmp_path, folder, None, org, "sms-play", *ROUND)
    assert code == 2 and "played" in capsys.readouterr().err


@pytest.mark.parametrize("name", sorted(COMMANDS))
def test_every_sms_command_is_refused_in_a_production_org(
    monkeypatch, tmp_path, folder, capsys, name
):
    org = FakeSmsOrg()
    project = set_up(named(bare("production")))
    before = json.dumps(project.to_dict())
    code = _cli(monkeypatch, tmp_path, folder, project, org, *COMMANDS[name])
    err = capsys.readouterr().err
    assert code == 2 and "production org" in err, err
    assert org.calls == []
    assert json.dumps(load(folder / "project.json").to_dict()) == before


def test_an_ava_not_named_is_refused_before_the_org(monkeypatch, tmp_path, folder, capsys):
    org = FakeSmsOrg()
    code = _cli(monkeypatch, tmp_path, folder, bare(), org, "sms-enable", *ON)
    assert code == 2 and "sms-target --ava orders" in capsys.readouterr().err
    assert org.calls == []


def test_a_key_that_is_no_plain_name_is_refused(monkeypatch, tmp_path, folder, capsys):
    org = FakeSmsOrg()
    argv = ["sms-target", "--ava", "../x", "--org", "test", "--agent-id", TARGET]
    code = _cli(monkeypatch, tmp_path, folder, bare(), org, *argv)
    assert code == 2 and "plain name" in capsys.readouterr().err
    assert org.calls == []


def test_the_scan_writes_nothing_and_exits_1_when_the_bot_flow_is_missing(
    monkeypatch, tmp_path, folder, capsys
):
    org = FakeSmsOrg()
    keep_golden(folder)
    code = _cli(monkeypatch, tmp_path, folder, named(bare()), org, "sms-enable", *ON)
    out = capsys.readouterr().out
    assert code == 1 and "missing: the bot flow" in out and "--bot-flow" in out
    assert org.writes() == []
    assert len(load(folder / "project.json").records) == 1


def test_enable_without_its_scan_ready_writes_nothing(monkeypatch, tmp_path, folder, capsys):
    org = FakeSmsOrg()
    org.calls_ava = {}
    argv = ["sms-enable", *ON, "--bot-flow", BOT_NAME, "--confirm-apply"]
    code = _cli(monkeypatch, tmp_path, folder, named(bare()), org, *argv)
    assert code == 2 and "calls no AVA" in capsys.readouterr().err
    assert org.writes() == []


def test_a_played_round_from_turn_to_finish(monkeypatch, tmp_path, folder, capsys):
    org = FakeSmsOrg()
    org_set_up(org)
    keep_golden(folder)
    assert _cli(monkeypatch, tmp_path, folder, set_up(named(bare())), org, "sms-round", *ON) == 0
    for argv in (
        ["sms-turn", *ONE, "--text", "Hi, when is my visit?"],
        ["sms-turn", *ONE, "--text", "Hi, when is my visit?", "--repeat"],
        ["sms-close", *ONE, "--stop", "done", "--why", "got my answer"],
    ):
        assert _cli(monkeypatch, tmp_path, folder, None, org, *argv) == 0, capsys.readouterr()
    held = json.loads((folder / "sms" / "orders" / "R01" / "when-a1.json").read_text())
    assert [t.get("customerRepeat") for t in held["turns"]] == [None, True]
    assert _cli(monkeypatch, tmp_path, folder, None, org, "sms-read", *ROUND) == 0
    answer = tmp_path / "answer.json"
    answer.write_text(json.dumps(_answer()))
    argv = ["sms-verdict", *ONE, "--from", str(answer), "--judged-by", "sonnet"]
    assert _cli(monkeypatch, tmp_path, folder, None, org, *argv) == 0
    capsys.readouterr()
    assert _cli(monkeypatch, tmp_path, folder, None, org, "sms-finish", *ROUND) == 0
    record = load(folder / "project.json").records[-1]
    assert (record.stage, record.status, record.evidence["mode"]) == ("SMS test", "pass", "played")


def test_a_scripted_round_with_no_verdict_records_a_failed_test_and_exits_1(
    monkeypatch, tmp_path, folder, capsys
):
    org = FakeSmsOrg()
    org_set_up(org)
    keep_golden(folder)
    project = set_up(named(bare()))
    assert _cli(monkeypatch, tmp_path, folder, project, org, "sms-round", *ON, "--scripted") == 0
    assert _cli(monkeypatch, tmp_path, folder, None, org, "sms-play", *ROUND) == 0
    assert _cli(monkeypatch, tmp_path, folder, None, org, "sms-read", *ROUND) == 0
    assert _cli(monkeypatch, tmp_path, folder, None, org, "sms-finish", *ROUND) == 1
    record = load(folder / "project.json").records[-1]
    assert record.status == "fail" and record.evidence["notJudged"] == 1


def test_the_scan_refuses_start_values_with_your_own_inbound_flow_before_reading_the_org(
    monkeypatch, tmp_path, folder, capsys
):
    # Arrange
    org = FakeSmsOrg()
    keep_golden(folder)
    argv = ["sms-enable", *ON, "--inbound-flow", "My flow", "--input", 'first_name="Camille"']

    # Act
    code = _cli(monkeypatch, tmp_path, folder, named(bare()), org, *argv)

    # Assert
    assert code == 2 and "--inbound-flow" in capsys.readouterr().err
    assert org.calls == []
