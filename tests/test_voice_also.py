"""The optional extras on the command line: voice-estimate lists the ones a run leaves out and how
to add one; --also adds them to voice-estimate and voice-test, after the other scenarios and in id
order; an added extra is cut to the cap and recorded like any other scenario; anything but an
optional extra of the AVA is refused before anything runs. The project is the clinic of
tests/test_voice_plan.py that offers all four; the bundled CLI is the fake of
fixtures/voice/voice_kit.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from datetime import date
from pathlib import Path

import pytest
from voice_kit import (
    VOICE_IDS,
    _cli,
    _clone,
    _launch,
    _out,
    _project_folder,
    _run_fake,
    _voice_project,
    _written,
)

from test_voice_plan import EVERY_EXTRA, OPTIONAL
from test_voice_scenarios import MOVE_SCENARIO
from testing_harness import (
    cli_voice,  # noqa: I001
    voice_cost,
    voice_plan,
)
from testing_harness.voice_cli import MAIN

TODAY = date(2026, 12, 3)
PRICES, _ = voice_cost.prices(TODAY)
WORST_CALL = voice_cost.worst_call_usd([], PRICES)
ESTIMATE = ("voice-estimate", "--ava", "orders", "--org", "test")
TEST = ("voice-test", "--ava", "orders", "--org", "test")
LISTED = {
    "UAT-903": "  UAT-903: Caller hesitates before the value (checks the agent waits and uses the "
    "answer)",
    "UAT-904": "  UAT-904: Caller corrects themselves (checks the agent acts on the corrected "
    "value)",
    "UAT-905": "  UAT-905: Caller spells the value out (checks the agent gets the spelled value "
    "right)",
    "UAT-906": "  UAT-906: Two requests in one breath (checks the agent answers or acknowledges "
    "both)",
}
REFUSED = (
    "--also names UAT-901, not an optional extra of AVA orders: it offers UAT-903, UAT-904, "
    "UAT-905, UAT-906"
)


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


@pytest.fixture(autouse=True)
def nothing_secret_or_spoken_printed(capsys):
    yield
    _out(capsys)


def _voice(monkeypatch, tmp_path, folder, root, fake, *argv, scenarios=EVERY_EXTRA) -> int:
    project = _voice_project(folder, scenarios=scenarios)
    return _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv)


def _header(ids) -> str:
    return (
        "Optional extras, left out unless named: each is one more call per attempt (add with "
        f"--also, as in --also {','.join(ids)}):"
    )


def _arg(args, flag):
    return args[args.index(flag) + 1]


# --- the estimate -------------------------------------------------------------------------------


def test_the_estimate_lists_the_optional_extras_it_leaves_out_and_how_to_add_one(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Act
    code = _voice(monkeypatch, tmp_path, folder, root, _run_fake(folder), *ESTIMATE)

    # Assert: right after the call count; the figures are the default run's alone
    assert code == 0
    said = _out(capsys).splitlines()
    at = said.index("5 scenarios x 1 attempt = 5 calls")
    assert said[at + 1 : at + 6] == [_header(OPTIONAL), *LISTED.values()]
    for line in voice_cost.estimate(list(VOICE_IDS), [], PRICES).lines:
        assert line in said
    assert said[-2] == "voice-test --ava orders --org test --max-usd <cap>"


def test_the_estimate_with_also_plays_the_extra_and_lists_only_the_others(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Act
    argv = (*ESTIMATE, "--also", "UAT-905", "--attempts", "2")
    code = _voice(monkeypatch, tmp_path, folder, root, _run_fake(folder), *argv)

    # Assert
    assert code == 0
    said = _out(capsys).splitlines()
    assert said[6] == "  UAT-905 (s-visit-said): Caller spells the value out (voice-only extra)"
    at = said.index("6 scenarios x 2 attempts = 12 calls")
    rest = ("UAT-903", "UAT-904", "UAT-906")
    assert said[at + 1 : at + 5] == [_header(rest), *(LISTED[uat_id] for uat_id in rest)]
    calls = [uat_id for uat_id in (*VOICE_IDS, "UAT-905") for _ in range(2)]
    for line in voice_cost.estimate(calls, [], PRICES).lines:
        assert line in said
    assert said[-2] == (
        "voice-test --ava orders --org test --max-usd <cap> --also UAT-905 --attempts 2"
    )


def test_the_estimate_carries_only_and_also_together(tmp_path, folder, root, monkeypatch, capsys):
    argv = (*ESTIMATE, "--only", "UAT-02", "--also", "UAT-906,UAT-903")
    assert _voice(monkeypatch, tmp_path, folder, root, _run_fake(folder), *argv) == 0
    said = _out(capsys).splitlines()
    assert said[1:4] == [
        "  UAT-02 (s-move-escalates): Golden scenario s-move-escalates",
        "  UAT-903 (s-visit-said): Caller hesitates before the value (voice-only extra)",
        "  UAT-906 (s-visit-said): Two requests in one breath (voice-only extra)",
    ]
    assert said[-2] == (
        "voice-test --ava orders --org test --max-usd <cap> --only UAT-02 --also UAT-906,UAT-903"
    )


def test_the_estimate_lists_no_optional_extra_when_the_ava_offers_none(
    tmp_path, folder, root, monkeypatch, capsys
):
    fake = _run_fake(folder)
    code = _voice(monkeypatch, tmp_path, folder, root, fake, *ESTIMATE, scenarios=(MOVE_SCENARIO,))
    assert code == 0
    said = _out(capsys)
    assert "Optional extras" not in said and "--also" not in said


def test_the_estimate_lists_none_once_every_optional_extra_is_added(
    tmp_path, folder, root, monkeypatch, capsys
):
    argv = (*ESTIMATE, "--also", ",".join(OPTIONAL))
    assert _voice(monkeypatch, tmp_path, folder, root, _run_fake(folder), *argv) == 0
    said = _out(capsys)
    assert "Optional extras" not in said
    assert "9 scenarios x 1 attempt = 9 calls" in said


# --- refusals -----------------------------------------------------------------------------------


@pytest.mark.parametrize("command", [ESTIMATE, (*TEST, "--max-usd", "3")])
def test_also_naming_what_is_not_an_optional_extra_is_refused_before_anything_runs(
    tmp_path, folder, root, monkeypatch, capsys, command
):
    fake = _run_fake(folder)
    code = _voice(monkeypatch, tmp_path, folder, root, fake, *command, "--also", "UAT-901")
    assert code == 2
    assert REFUSED in _out(capsys)
    assert fake.calls == []
    assert not (folder / "voice").exists()


def test_an_also_that_names_no_id_is_refused(tmp_path, folder, root, monkeypatch, capsys):
    fake = _run_fake(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *ESTIMATE, "--also", " , ") == 2
    assert "--also names optional extra ids (UAT-903), comma separated" in _out(capsys)


# --- the run ------------------------------------------------------------------------------------


def test_a_voice_test_with_also_dials_the_extra_and_records_it_like_the_other_extras(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange
    fake = _run_fake(folder)

    # Act
    argv = (*TEST, "--max-usd", "3", "--also", "UAT-903")
    code = _voice(monkeypatch, tmp_path, folder, root, fake, *argv)

    # Assert: the selection reaches round-plan as its --only; the whole suite is on disk
    assert code == 0
    [planned] = fake.args_of(MAIN, "round-plan")
    assert _arg(planned, "--only") == ",".join([*VOICE_IDS, "UAT-903"])
    suite = fake.round.suite_at_run
    assert suite["uats"] == [*VOICE_IDS, *OPTIONAL]
    evidence = _written(folder).records[-1].evidence
    assert evidence["calls"]["planned"] == 6 and evidence["calls"]["placed"] == 6
    added = evidence["scenarios"][-1]
    assert (added["id"], added["golden"], added["extra"], added["status"]) == (
        "UAT-903",
        "s-visit-said",
        True,
        "pass",
    )
    assert set(added) == set(evidence["scenarios"][3])  # the record's shape is unchanged
    assert "  UAT-903 (s-visit-said), voice-only extra: pass, 1 of 1 passed" in _out(capsys)


def test_the_cut_to_the_cap_treats_an_added_extra_like_any_other_scenario(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: 1.50 USD covers five worst calls, not six.
    assert 5 * WORST_CALL <= 1.50 < 6 * WORST_CALL
    fake = _run_fake(folder)

    # Act
    argv = (*TEST, "--max-usd", "1.50", "--also", "UAT-904", "--fit-to-cap")
    code = _voice(monkeypatch, tmp_path, folder, root, fake, *argv)

    # Assert
    assert code == 1
    [planned] = fake.args_of(MAIN, "round-plan")
    assert _arg(planned, "--only") == ",".join(VOICE_IDS)
    evidence = _written(folder).records[-1].evidence
    assert evidence["dropped"] == ["UAT-904"]
    assert evidence["scenarios"][-1]["status"] == "not run"
    assert "  dropped for the cap: UAT-904" in _out(capsys)


def test_a_voice_test_without_also_dials_what_it_dialled_before(
    tmp_path, folder, root, monkeypatch
):
    fake = _run_fake(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0
    [planned] = fake.args_of(MAIN, "round-plan")
    assert _arg(planned, "--only") == ",".join(VOICE_IDS)
    folder_on_disk = voice_plan.voice_dir(folder / "voice", "orders")
    assert {p.stem for p in (folder_on_disk / "uats").glob("*.json")} >= set(OPTIONAL)
