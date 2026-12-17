"""voice-judge (voice_judge): the calls a voice test placed and left unjudged in one round, judged
under a dollar cap you type, with no call placed; refused, with nothing run or recorded, for a round
it does not know, one with nothing left to judge, calls whose evidence was never gathered, and a
missing or too small cap; and recorded as a Voice test record of that round that counts only its own
judging, so what voice tests have cost counts no call twice. The bundled CLI is the fake of
fixtures/voice/voice_kit.py over a round on disk (fixtures/voice/voice_round_kit.py); every id, key
and secret is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import array
import json
import wave
from datetime import date
from pathlib import Path

import pytest
from voice_kit import (
    VOICE_IDS,
    _cli,
    _clone,
    _launch,
    _out,
    _project,
    _project_folder,
    _run_fake,
    _set_up,
    _voice_project,
    _written,
)
from voice_round_kit import Round

from testing_harness import (
    cli_voice,  # noqa: I001
    voice_cli,
    voice_cost,
    voice_lines,
    voice_plan,
    voice_spent,
)
from testing_harness.voice_cli import MAIN

TODAY = date(2026, 12, 3)
PRICES, _ = voice_cost.prices(TODAY)
TEST = ("voice-test", "--ava", "orders", "--org", "test")
JUDGE = ("voice-judge", "--ava", "orders", "--org", "test", "--round", "R01")
FIVE = [f"{v}-A1" for v in VOICE_IDS]
# What only placing calls or gathering their evidence runs: voice-judge runs none of them.
CALLING = {"suite-validate", "gc-check", "round-plan", "run-round", "gc-evidence",
           "gc-latency-enrich", "evidence-pack"}  # fmt: skip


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
    """Whatever a test leaves printed holds no secret, no key and no word said on a call."""
    yield
    _out(capsys)


def _tested(monkeypatch, tmp_path, folder, root, script, *argv, project=None) -> int:
    """A first voice test, as voice-test runs it, its judging as `script` says."""
    project = _voice_project() if project is None else project
    fake = _run_fake(folder, script)
    return _cli(monkeypatch, tmp_path, folder, root, project, fake, *TEST, *argv)


def _judged(monkeypatch, tmp_path, folder, root, *argv, script=None, **answers):
    """voice-judge of round R01 on the project file as it stands: (its exit code, the fake)."""
    fake = _run_fake(folder, script, **answers)
    code = _cli(monkeypatch, tmp_path, folder, root, None, fake, *JUDGE, *argv)
    return code, fake


def _records(folder):
    return _written(folder).records


# --- judging what a round left ------------------------------------------------------------------


def test_voice_judge_judges_only_the_calls_a_round_left_and_places_no_call(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: a voice test whose judging of UAT-03-A1 failed; the other four were judged.
    failed = Round(judge_errors={"UAT-03-A1": "judge_no_audio_available"})
    assert _tested(monkeypatch, tmp_path, folder, root, failed, "--max-usd", "3") == 1
    first = _records(folder)[-1].evidence
    assert first["unjudged"] == ["UAT-03-A1"] and first["round"] == "R01"
    _out(capsys)

    # Act
    code, fake = _judged(monkeypatch, tmp_path, folder, root, "--max-usd", "0.50")

    # Assert: one judging of that one call, the round closed again, and nothing else ran.
    assert code == 0
    assert fake.round.judged == [["UAT-03-A1"]]
    ran = {command for _, command in fake.commands()}
    assert not ran & CALLING
    assert fake.commands()[-3:] == [
        (MAIN, "judge-lint"),
        (MAIN, "score"),
        (MAIN, "round-persist"),
    ]
    assert (MAIN, "report") not in fake.commands()  # this tool's report is the only one
    record = _records(folder)[-1]
    assert (record.stage, record.status, record.attempt) == ("Voice test", "pass", 2)
    evidence = record.evidence
    assert evidence["round"] == "R01"
    assert evidence["judgingOnly"] == ["UAT-03-A1"]
    assert evidence["unjudged"] == [] and "unjudgedWhy" not in evidence
    assert evidence["calls"] == {"planned": 5, "placed": 5, "judged": 5, "passed": 5}
    assert [s["status"] for s in evidence["scenarios"]] == ["pass"] * 5
    # This run's own spend: one call judged at 0.094, no call and no call second.
    cost = evidence["cost"]
    assert (cost["callSeconds"], cost["judgeUsd"], cost["actualUsd"]) == (0, 0.09, 0.10)
    assert cost["capUsd"] == 0.50 and "notCounted" not in cost
    said = _out(capsys).splitlines()
    assert said[0] == "Voice test pass: 5 of 5 calls passed; 0.10 USD of a 0.50 USD cap"
    assert said[1] == (
        "  judging only: 1 of the 1 call round R01 had left unjudged judged now; no call placed"
    )


def _silent_recording(folder: Path, slot: str) -> None:
    """Genesys's recording of a call as a round kept it before edit 16 (vendor/voice-uat): two
    channels and a few hundred bytes, no sound (seen 2026-12-16 on 6 of 25 calls)."""
    rounds = voice_plan.voice_dir(folder / voice_cli.WORKSPACE, "orders") / voice_plan.ROUNDS
    path = rounds / "R01" / "audio" / "genesys" / f"{slot}.stereo.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(array.array("h", [0] * 800).tobytes())


def test_a_call_left_unjudged_with_a_silent_recording_has_it_downloaded_again_first(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: the judge got an empty buffer for UAT-03-A1; Genesys's copy of it holds no sound
    failed = Round(judge_errors={"UAT-03-A1": "judge_error_input_audio_buffer_commit_empty"})
    assert _tested(monkeypatch, tmp_path, folder, root, failed, "--max-usd", "3") == 1
    _silent_recording(folder, "UAT-03-A1")
    _out(capsys)

    # Act
    code, fake = _judged(monkeypatch, tmp_path, folder, root, "--max-usd", "0.50")

    # Assert: the recordings downloaded and the evidence packed again (free), then the judging
    assert code == 0
    ran = [command for _, command in fake.commands()]
    assert ran.index("gc-latency-enrich") < ran.index("evidence-pack") < ran.index("round-judge")
    assert "--download-recordings" in fake.args_of(MAIN, "gc-latency-enrich")[0]
    assert not {"run-round", "gc-evidence"} & set(ran)  # still no call placed
    assert fake.round.judged == [["UAT-03-A1"]]
    assert _records(folder)[-1].evidence["cost"]["callSeconds"] == 0


def test_a_failed_download_again_is_said_and_the_judging_goes_on(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange
    failed = Round(judge_errors={"UAT-03-A1": "judge_error_input_audio_buffer_commit_empty"})
    _tested(monkeypatch, tmp_path, folder, root, failed, "--max-usd", "3")
    _silent_recording(folder, "UAT-03-A1")
    _out(capsys)

    # Act
    code, fake = _judged(
        monkeypatch, tmp_path, folder, root, "--max-usd", "0.50", gc_latency_enrich={"ok": False}
    )

    # Assert: no evidence packed from a download that failed; the judge hears the caller's own
    assert code == 0
    ran = [command for _, command in fake.commands()]
    assert "evidence-pack" not in ran and fake.round.judged == [["UAT-03-A1"]]
    said = capsys.readouterr().err
    assert "Genesys's recording of 1 call held no sound: downloading it again." in said
    assert "It could not be downloaded again: the judge hears the caller's own recording." in said


def test_both_runs_records_carry_how_the_test_line_spoke_for_the_report(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: the setup kept how the template line speaks (voice_speech.line_speech)
    line = {"language": "en-US", "voice": None, "defaultEngine": "Example TTS",
            "sttEngine": None, "bargeIn": False, "greeting": False, "checked": True}  # fmt: skip
    project = _set_up(_project(), lineSpeech=line)
    failed = Round(judge_errors={"UAT-03-A1": "judge_no_audio_available"})

    # Act
    _tested(monkeypatch, tmp_path, folder, root, failed, "--max-usd", "3", project=project)
    _judged(monkeypatch, tmp_path, folder, root, "--max-usd", "0.50")

    # Assert
    tested, judged = _records(folder)[-2:]
    assert tested.evidence["lineSpeech"] == line and judged.evidence["lineSpeech"] == line


def test_the_record_line_says_a_run_only_judged(tmp_path, folder, root, monkeypatch, capsys):
    failed = Round(judge_errors={"UAT-03-A1": "judge_no_audio_available"})
    _tested(monkeypatch, tmp_path, folder, root, failed, "--max-usd", "3")
    _judged(monkeypatch, tmp_path, folder, root, "--max-usd", "0.50")
    first, again = _records(folder)[-2:]
    assert not voice_lines.voice_said(first.evidence, first.status).startswith("judging only")
    assert voice_lines.voice_said(again.evidence, again.status) == (
        "judging only: 5 of 5 calls passed, 0.10 USD of a 0.50 USD cap"
    )


def test_what_voice_tests_have_cost_counts_a_judging_run_and_no_call_twice(
    tmp_path, folder, root, monkeypatch, capsys
):
    failed = Round(judge_errors={"UAT-03-A1": "judge_no_audio_available"})
    _tested(monkeypatch, tmp_path, folder, root, failed, "--max-usd", "3")
    first = _records(folder)[-1].evidence["cost"]["actualUsd"]
    _judged(monkeypatch, tmp_path, folder, root, "--max-usd", "0.50")
    project = _written(folder)
    total = voice_spent.tally(voice_spent.runs(project))
    assert (total.runs, total.calls) == (2, 5)
    assert total.usd == pytest.approx(first + 0.10)
    line = voice_spent.project_line(project, TODAY, ava="orders", org="test")
    assert f"{first + 0.10:.2f} USD in 2 runs (5 calls)" in line


def test_judging_again_stays_under_its_own_cap_and_names_what_it_left(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: a voice test that judged only UAT-01-A1 (the others' judging failed).
    failing = dict.fromkeys(FIVE[1:], "judge_error_server_error:503")
    _tested(monkeypatch, tmp_path, folder, root, Round(judge_errors=failing), "--max-usd", "3")
    _out(capsys)

    # Act: a cap of 0.30 covers two calls at their worst case (1.5 x 0.094 = 0.141 each).
    code, fake = _judged(monkeypatch, tmp_path, folder, root, "--max-usd", "0.30")

    # Assert: the cap counts this run's judging only, never the round's calls
    assert code == 1
    assert fake.round.judged == [FIVE[1:3]]
    evidence = _records(folder)[-1].evidence
    assert evidence["judgingOnly"] == FIVE[1:]
    assert evidence["unjudged"] == FIVE[3:]
    assert evidence["unjudgedWhy"] == dict.fromkeys(FIVE[3:], "judging stopped at the cap")
    assert evidence["reason"] == "judging stopped at the cap"
    assert evidence["cost"]["actualUsd"] == 0.19 <= evidence["cost"]["capUsd"] == 0.30
    said = _out(capsys)
    assert "  judging only: 2 of the 4 calls round R01 had left unjudged judged now" in said
    assert (
        "  3 of 5 calls judged; not judged in round R01: UAT-901-A1 (judging stopped at the cap)"
        in said
    )


def test_a_call_whose_judging_fails_again_is_named_with_its_code(
    tmp_path, folder, root, monkeypatch, capsys
):
    failed = Round(judge_errors={"UAT-03-A1": "judge_no_audio_available"})
    _tested(monkeypatch, tmp_path, folder, root, failed, "--max-usd", "3")
    code, _ = _judged(monkeypatch, tmp_path, folder, root, "--max-usd", "0.50", script=failed)
    assert code == 1
    evidence = _records(folder)[-1].evidence
    assert evidence["unjudgedWhy"] == {"UAT-03-A1": "judge_no_audio_available"}
    assert "reason" not in evidence
    assert evidence["cost"]["actualUsd"] == 0.10  # its failed judging still cost money


def test_a_judging_run_never_passes_a_round_whose_scenarios_were_dropped_for_the_cap(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: a cap of 0.60 keeps two scenarios; UAT-02-A1's judging failed.
    failed = Round(judge_errors={"UAT-02-A1": "judge_no_evaluation"})
    _tested(monkeypatch, tmp_path, folder, root, failed, "--max-usd", "0.60", "--fit-to-cap")

    # Act
    code, fake = _judged(monkeypatch, tmp_path, folder, root, "--max-usd", "0.50")

    # Assert
    assert code == 1 and fake.round.judged == [["UAT-02-A1"]]
    evidence = _records(folder)[-1].evidence
    assert evidence["dropped"] == ["UAT-03", "UAT-901", "UAT-902"]
    assert [s["status"] for s in evidence["scenarios"]] == ["pass", "pass"]
    assert _records(folder)[-1].status == "fail"


# --- refusals: nothing runs, nothing is recorded --------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "said"),
    [
        (("--round", "9", "--max-usd", "0.50"), "--round names a round like R01, not '9'"),
        (
            ("--round", "R07", "--max-usd", "0.50"),
            "no round R07 of orders in the voice folder: its rounds are R01",
        ),
        (("--round", "R01"), "voice-judge needs --max-usd"),
        (
            ("--round", "R01", "--max-usd", "0.10"),
            "--max-usd 0.10 USD does not cover judging one call at its worst case (0.15 USD, 1.5 "
            "times the dearest judge cost seen): raise it to at least 0.15 USD",
        ),
        (("--round", "R01", "--max-usd", "nan"), "--max-usd takes a plain amount in USD"),
    ],
)
def test_a_round_it_does_not_know_or_an_unusable_cap_is_refused_before_anything_runs(
    tmp_path, folder, root, monkeypatch, capsys, argv, said
):
    failed = Round(judge_errors={"UAT-03-A1": "judge_no_audio_available"})
    _tested(monkeypatch, tmp_path, folder, root, failed, "--max-usd", "3")
    before = len(_records(folder))
    _out(capsys)
    fake = _run_fake(folder)
    command = ("voice-judge", "--ava", "orders", "--org", "test", *argv)
    assert _cli(monkeypatch, tmp_path, folder, root, None, fake, *command) == 2
    assert said in _out(capsys)
    assert fake.calls == []
    assert len(_records(folder)) == before


def test_without_a_cap_it_names_the_calls_left_and_the_most_judging_them_can_cost(
    tmp_path, folder, root, monkeypatch, capsys
):
    failing = dict.fromkeys(FIVE[2:4], "judge_no_audio_available")
    _tested(monkeypatch, tmp_path, folder, root, Round(judge_errors=failing), "--max-usd", "3")
    _out(capsys)
    code, fake = _judged(monkeypatch, tmp_path, folder, root)
    assert code == 2 and fake.calls == []
    assert (
        "voice-judge needs --max-usd: the most you agree to spend judging the 2 calls round R01 "
        "left unjudged (UAT-03-A1, UAT-901-A1), at most 0.29 USD at their worst case"
    ) in _out(capsys)


def test_a_round_with_no_call_left_to_judge_is_refused(tmp_path, folder, root, monkeypatch, capsys):
    assert _tested(monkeypatch, tmp_path, folder, root, None, "--max-usd", "3") == 0
    _out(capsys)
    code, fake = _judged(monkeypatch, tmp_path, folder, root, "--max-usd", "0.50")
    assert code == 2 and fake.calls == []
    assert (
        "round R01 of orders has no call left to judge: each of its 5 placed calls has a verdict"
    ) in _out(capsys)


def test_calls_whose_evidence_was_never_gathered_are_refused(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: the first run's gc-latency-enrich failed, so nothing was judged or packed.
    fake = _run_fake(folder, gc_latency_enrich={"ok": False})
    _cli(monkeypatch, tmp_path, folder, root, _voice_project(), fake, *TEST, "--max-usd", "3")
    before = len(_records(folder))
    _out(capsys)

    # Act
    code, again = _judged(monkeypatch, tmp_path, folder, root, "--max-usd", "0.50")

    # Assert
    assert code == 2 and again.calls == []
    assert "round R01's evidence was never gathered" in _out(capsys)
    assert len(_records(folder)) == before


def test_a_round_no_voice_test_record_of_this_org_names_is_refused(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: the round is on disk, but the project file holds no Voice test record of it.
    failed = Round(judge_errors={"UAT-03-A1": "judge_no_audio_available"})
    _tested(monkeypatch, tmp_path, folder, root, failed, "--max-usd", "3")
    path = folder / "project.json"
    path.write_text(json.dumps(_voice_project().to_dict()))
    _out(capsys)

    # Act
    code, fake = _judged(monkeypatch, tmp_path, folder, root, "--max-usd", "0.50")

    # Assert
    assert code == 2 and fake.calls == []
    assert "no Voice test record of orders in test names round R01" in _out(capsys)


def test_a_production_org_is_refused(tmp_path, folder, root, monkeypatch, capsys):
    fake = _run_fake(folder)
    project = _voice_project(purpose="production")
    code = _cli(monkeypatch, tmp_path, folder, root, project, fake, *JUDGE, "--max-usd", "0.50")
    assert code == 2 and fake.calls == []
    assert "voice testing runs in a test org only" in _out(capsys)
