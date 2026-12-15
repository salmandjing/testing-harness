"""voice-estimate and voice-test (voice_test, "The cap"): the estimate is free and reads only; a
test is refused without a dollar cap, is cut to whole scenarios whose worst case fits it before any
call, judges its calls in batches only while the spend so far plus the next batch's worst case still
fits, and records every outcome once money was spent, as an advisory Voice test record no gate
reads. The bundled CLI is the fake of fixtures/voice/voice_kit.py over a round on disk
(fixtures/voice/voice_round_kit.py); every id, key and secret is invented, and no printed line may
hold a secret or a word said on a call."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
import math
import os
import shutil
import signal
import time
from datetime import date
from pathlib import Path

import pytest
from voice_kit import (
    AT,
    VOICE_IDS,
    Org_,
    _cli,
    _clone,
    _launch,
    _out,
    _project_folder,
    _run_fake,
    _session,
    _voice_project,
    _written,
)
from voice_round_kit import Round

from test_voice_spent import _voice_run
from testing_harness import (
    cli,
    cli_voice,
    voice_cost,
    voice_lock,
    voice_plan,
    voice_report,
    voice_test,
    voice_unrecorded,
)
from testing_harness.voice_cli import MAIN, VoiceCliError, VoiceRefused

TODAY = date(2026, 12, 3)
PRICES, _ = voice_cost.prices(TODAY)
WORST_CALL = voice_cost.worst_call_usd([], PRICES)  # 180 s at 0.05 a minute + 1.5 x 0.094
TEST = ("voice-test", "--ava", "orders", "--org", "test")
CLIP = "the interruption clip made once for UAT-902"
ESTIMATE = ("voice-estimate", "--ava", "orders", "--org", "test")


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


def _voice(monkeypatch, tmp_path, folder, root, fake, *argv, project=None) -> int:
    project = _voice_project(folder) if project is None else project
    return _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv)


def _record(folder):
    return _written(folder).records[-1]


def _round_dir(folder, round_id="R01") -> Path:
    return voice_plan.voice_dir(folder / "voice", "orders") / "rounds" / round_id


def _arg(args, flag):
    return args[args.index(flag) + 1]


# --- refusals ---------------------------------------------------------------------------------

NO_CAP = (
    "voice-test needs --max-usd: the most you agree to spend on this run (voice-estimate prints "
    "the estimate)"
)


CAP_FORM = "--max-usd takes a plain amount in USD: digits, with a decimal point if needed"


@pytest.mark.parametrize(
    ("extra", "said"),
    [
        ((), NO_CAP),
        (("--max-usd", "0"), "an amount above zero"),
        (("--max-usd", "0.00"), "an amount above zero"),
        (("--max-usd=-1",), CAP_FORM),
        (("--max-usd", "nan"), CAP_FORM),
        (("--max-usd", "inf"), CAP_FORM),
        (("--max-usd", "1_0"), CAP_FORM),
        (("--max-usd", "1e9"), CAP_FORM),
        (("--max-usd", "0x10"), CAP_FORM),
        (("--max-usd", " 2 "), CAP_FORM),
        (("--max-usd", "1,50"), CAP_FORM),
        (("--max-usd", "0.20"), "does not cover one scenario's calls at their worst case"),
    ],
)
def test_a_missing_or_unusable_cap_is_refused_before_anything_runs(
    tmp_path, folder, root, monkeypatch, capsys, extra, said
):
    fake = _run_fake(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, *extra) == 2
    assert said in _out(capsys)
    assert fake.calls == []
    assert len(_written(folder).records) == len(_voice_project().records)
    assert not (folder / "voice").exists()


def test_the_cap_refusal_names_one_scenarios_worst_case(
    tmp_path, folder, root, monkeypatch, capsys
):
    argv = (*TEST, "--max-usd", "0.50", "--attempts", "2")
    assert _voice(monkeypatch, tmp_path, folder, root, _run_fake(folder), *argv) == 2
    said = _out(capsys)
    worst = math.ceil(2 * WORST_CALL * 100) / 100
    assert f"({worst:.2f} USD for 2 calls)" in said and "0.50 USD" in said


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ("not enabled", "voice testing is not on for orders in test: voice-enable --ava orders"),
        ("production", "org 'test' is a production org: voice testing runs in a test org only"),
        ("no key", "Voice testing needs your OpenAI key (openai.env missing)"),
    ],
)
def test_what_voice_testing_needs_missing_is_refused_before_anything_runs(
    tmp_path, folder, root, monkeypatch, capsys, change, said
):
    project = _voice_project(enabled=change != "not enabled", purpose="test")
    if change == "production":
        project = _voice_project(purpose="production")
    if change == "no key":
        (root / "openai.env").unlink()
    fake = _run_fake(folder)
    assert (
        _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3", project=project)
        == 2
    )
    assert said in _out(capsys)
    assert fake.calls == []
    assert len(_written(folder).records) == len(project.records)


@pytest.mark.parametrize(
    ("answers", "said"),
    [
        (
            {"suite_validate": {"ok": False, "errors": ["UAT-01: persona.voice is unknown"]}},
            "UAT-01: persona.voice is unknown",
        ),
        (
            {
                "gc_check": {
                    "ok": False,
                    "ready": False,
                    "checks": [{"item": "Call route", "severity": "error", "detail": "no DNIS"}],
                }
            },
            "the dial-in path in test is not healthy (gc-check: Call route: no DNIS)",
        ),
        (
            {"round_plan": {"ok": False, "error": {"message": "UAT-01 is not in suite.json."}}},
            "round-plan refused: UAT-01 is not in suite.json.",
        ),
    ],
)
def test_a_bundled_check_that_fails_before_the_calls_is_refused_and_records_nothing(
    tmp_path, folder, root, monkeypatch, capsys, answers, said
):
    fake = _run_fake(folder, **answers)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 2
    assert said in _out(capsys)
    assert (MAIN, "run-round") not in fake.commands()
    assert len(_written(folder).records) == len(_voice_project().records)


def test_a_hand_edit_that_raises_a_scenarios_call_limit_is_refused_before_any_call(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: a first run wrote the suite; then a scenario file is given its own longer limit.
    fake = _run_fake(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0
    path = voice_plan.voice_dir(folder / "voice", "orders") / "uats" / "UAT-02.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "max_call_seconds": 600}))
    _out(capsys)

    # Act
    again = _run_fake(folder)
    code = _cli(monkeypatch, tmp_path, folder, root, None, again, *TEST, "--max-usd", "3")

    # Assert
    assert code == 2
    said = _out(capsys)
    assert "Call UAT-02-A1 may run for 600 s, longer than the 180 s limit the cap" in said
    assert "remove max_call_seconds from uats/UAT-02.json or set it to 180 or less" in said
    assert (MAIN, "run-round") not in again.commands()


def test_a_brief_whose_call_limit_is_longer_is_refused_before_any_call(
    tmp_path, folder, root, monkeypatch, capsys
):
    # The runner hangs up at the brief's schedule.max_call_seconds (live-call-session.js).
    fake = _run_fake(folder, Round(brief_limit={"UAT-01-A1": 600}))
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 2
    assert "Call UAT-01-A1 may run for 600 s, longer than the 180 s limit" in _out(capsys)
    assert (MAIN, "run-round") not in fake.commands()
    assert len(_written(folder).records) == len(_voice_project().records)


def test_a_round_dialling_a_caller_the_price_file_does_not_price_is_refused(
    tmp_path, folder, root, monkeypatch, capsys
):
    fake = _run_fake(folder, Round(model="gpt-live-2.0"))
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 2
    assert "the price file has no price for gpt-live-2.0" in _out(capsys)
    assert (MAIN, "run-round") not in fake.commands()


# --- the estimate -------------------------------------------------------------------------------


def test_the_estimate_reads_only_and_needs_no_org_credentials(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: no credentials, no session, no bundled command may run.
    for name in ("GENESYS_CLIENT_ID", "GENESYS_CLIENT_SECRET", "AVA_HABITAT"):
        monkeypatch.delenv(name, raising=False)
    path = folder / "project.json"
    path.write_text(json.dumps(_voice_project().to_dict()))
    before = sorted((p, p.stat().st_mtime_ns) for p in folder.rglob("*"))
    monkeypatch.setattr(cli_voice, "ROOT", root)
    monkeypatch.setattr(cli_voice, "_session", lambda *a: pytest.fail("the org was reached"))
    monkeypatch.setattr(cli_voice, "_runner", lambda *a: pytest.fail("a bundled command ran"))

    # Act
    code = cli.main([str(path), *ESTIMATE])

    # Assert
    assert code == 0
    said = _out(capsys).splitlines()
    guess = voice_cost.estimate(list(VOICE_IDS), [], PRICES)
    assert said[0] == "Voice test plan for orders in test, version 3.0:"
    assert said[1] == "  UAT-01 (s-visit-time): Golden scenario s-visit-time"
    assert said[4] == "  UAT-901 (s-visit-time): Caller goes quiet (voice-only extra)"
    assert "5 scenarios x 1 attempt = 5 calls" in said
    for line in guess.lines:
        assert line in said
    assert said[-4] == voice_test.FIGURES
    assert said[-3] == "Spent on voice tests in this project so far: nothing yet."
    assert said[-2] == "voice-test --ava orders --org test --max-usd <cap>"
    assert said[-1] == (
        "--max-usd is the most you agree to spend on this run: the run is cut and its judging "
        "stopped to stay under it."
    )
    assert sorted((p, p.stat().st_mtime_ns) for p in folder.rglob("*")) == before


def test_the_estimates_command_carries_only_and_attempts_as_given(
    tmp_path, folder, root, monkeypatch, capsys
):
    argv = (*ESTIMATE, "--only", "UAT-02,s-visit-time", "--attempts", "3")
    assert _voice(monkeypatch, tmp_path, folder, root, _run_fake(folder), *argv) == 0
    said = _out(capsys).splitlines()
    assert "2 scenarios x 3 attempts = 6 calls" in said
    assert said[-2] == (
        "voice-test --ava orders --org test --max-usd <cap> --only UAT-02,s-visit-time --attempts 3"
    )


SPENT_SO_FAR = "Spent on voice tests in this project so far"
NOT_THE_BILL = "Computed at list prices, not the bill."


def test_the_estimate_says_the_org_s_byoc_cloud_minutes_are_in_no_figure_before_the_bill_line(
    tmp_path, folder, root, monkeypatch, capsys
):
    assert _voice(monkeypatch, tmp_path, folder, root, _run_fake(folder), *ESTIMATE) == 0
    said = _out(capsys).splitlines()
    byoc = voice_test.BYOC_MINUTES
    assert said.count(byoc) == 1 and said[said.index(voice_test.FIGURES) - 1] == byoc


def test_the_estimate_says_what_voice_tests_cost_in_this_project_right_after_its_figures(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: two earlier runs, one last month (the estimate is dated 2026-12-03)
    project = _voice_run(_voice_project(), 1.70, placed=16, at="2026-11-18T12:00:00Z")
    project = _voice_run(project, 0.73, placed=6, who="Ada", at="2026-12-01T12:00:00Z")

    # Act
    code = _voice(
        monkeypatch, tmp_path, folder, root, _run_fake(folder), *ESTIMATE, project=project
    )

    # Assert: after the line saying the figures are computed, before the command's template
    assert code == 0
    said = _out(capsys).splitlines()
    at = said.index(voice_test.FIGURES)
    assert said[at + 1] == (
        f"{SPENT_SO_FAR}: 2.43 USD in 2 runs (22 calls); 0.73 USD this month. {NOT_THE_BILL}"
    )
    assert said[at + 2].startswith("voice-test --ava orders --org test --max-usd <cap>")


def test_the_result_says_what_voice_tests_cost_in_this_project_after_its_cost_line(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: one earlier run this month
    project = _voice_run(_voice_project(), 0.50, placed=4, who="Ada", at="2026-12-01T12:00:00Z")
    fake = _run_fake(folder)

    # Act
    code = _voice(
        monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3", project=project
    )

    # Assert: the run just made is counted (0.72 USD, 5 calls), on the line after the cost line
    assert code == 0
    said = _out(capsys).splitlines()
    at = next(n for n, line in enumerate(said) if line.startswith("Estimate "))
    assert said[at + 1] == (
        f"{SPENT_SO_FAR}: 1.22 USD in 2 runs (9 calls); 0.50 USD this month. {NOT_THE_BILL}"
    )
    assert said[at + 2] == "Report: voice/reports/orders-R01.html"


def test_the_estimate_refuses_a_production_org(tmp_path, folder, root, monkeypatch, capsys):
    fake = _run_fake(folder)
    project = _voice_project(purpose="production")
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *ESTIMATE, project=project) == 2
    assert "voice testing runs in a test org only" in _out(capsys)


def test_a_second_runs_estimate_learns_from_the_first_runs_calls(
    tmp_path, folder, root, monkeypatch, capsys
):
    script = Round(seconds=dict.fromkeys(VOICE_IDS, 100), judge_usd=dict.fromkeys(VOICE_IDS, 0.12))
    fake = _run_fake(folder, script)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0
    _out(capsys)
    assert _cli(monkeypatch, tmp_path, folder, root, None, fake, *ESTIMATE) == 0
    said = _out(capsys)
    assert (
        "from 5 earlier calls of this project (median call length, mean judging cost of the 5 "
        "judged)"
    ) in said
    expected = 5 * (100 / 60 * 0.05 + 0.12)
    assert f"Expected {expected:.2f} USD" in said


# --- the cap before the calls -------------------------------------------------------------------


def test_a_cap_that_fits_two_of_five_scenarios_dials_only_those(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: a worst call is 0.291 USD, so 0.60 covers two.
    fake = _run_fake(folder)

    # Act
    code = _voice(
        monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "0.60", "--fit-to-cap"
    )

    # Assert
    assert code == 1
    [planned] = fake.args_of(MAIN, "round-plan")
    assert _arg(planned, "--only") == "UAT-01,UAT-02"
    assert _arg(planned, "--attempts") == "1"
    record = _record(folder)
    assert (record.stage, record.status) == ("Voice test", "fail")
    assert record.evidence["dropped"] == ["UAT-03", "UAT-901", "UAT-902"]
    statuses = [s["status"] for s in record.evidence["scenarios"]]
    assert statuses == ["pass", "pass", "not run", "not run", "not run"]
    assert "  dropped for the cap: UAT-03, UAT-901, UAT-902" in _out(capsys)


def test_the_cap_keeps_whole_scenarios_not_single_calls(tmp_path, folder, root, monkeypatch):
    # Arrange: with three attempts, 2.10 USD covers seven worst calls: two whole scenarios.
    assert 7 * WORST_CALL <= 2.10 < 8 * WORST_CALL
    fake = _run_fake(folder)
    argv = (*TEST, "--max-usd", "2.10", "--attempts", "3", "--fit-to-cap")

    # Act
    _voice(monkeypatch, tmp_path, folder, root, fake, *argv)

    # Assert
    [planned] = fake.args_of(MAIN, "round-plan")
    assert (_arg(planned, "--only"), _arg(planned, "--attempts")) == ("UAT-01,UAT-02", "3")
    assert len(fake.round.plan_at_run["slots"]) == 6
    evidence = _record(folder).evidence
    assert evidence["calls"]["planned"] == 15 and evidence["calls"]["placed"] == 6


def test_the_call_length_limit_is_in_the_suite_before_the_calls(
    tmp_path, folder, root, monkeypatch
):
    fake = _run_fake(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0
    assert fake.round.suite_at_run["defaults"]["max_call_seconds"] == PRICES["callSecondsLimit"]
    limits = {slot["max_call_seconds"] for slot in fake.round.plan_at_run["slots"]}
    assert limits == {PRICES["callSecondsLimit"]}


def test_run_round_waits_long_enough_for_the_kept_calls_at_four_at_a_time(
    tmp_path, folder, root, monkeypatch
):
    fake = _run_fake(folder)
    _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3", "--attempts", "2")
    [ran] = fake.args_of(MAIN, "run-round")
    # Ten calls in three waves of 182 s (the limit and the dial gap): 546 s is 10 minutes, plus 3.
    assert _arg(ran, "--max-wait-minutes") == "13"
    assert voice_test.wait_minutes(1, 180) == 7


def test_run_round_lets_live_calls_end_and_times_out_only_on_a_hang(
    tmp_path, folder, root, monkeypatch
):
    fake = _run_fake(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0
    limits = {command: (timeout, grace) for command, timeout, grace in fake.limits}
    # The runner's own wait (ten minutes for five calls) ends a slow round gracefully.
    assert limits["run-round"] == (10 * 60 + 180 + 60, 180 + 30)
    assert {grace for command, _, grace in fake.limits if command != "run-round"} == {10}


# --- outcomes -----------------------------------------------------------------------------------


def test_a_run_where_every_scenario_passes_records_a_pass(
    tmp_path, folder, root, monkeypatch, capsys
):
    fake = _run_fake(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0
    record = _record(folder)
    assert (record.stage, record.status, record.attempt) == ("Voice test", "pass", 1)
    assert record.evidence["summary"] == "5 of 5 calls passed; 0.72 USD of a 3.00 USD cap"
    said = _out(capsys).splitlines()
    assert said[0] == "Voice test pass: 5 of 5 calls passed; 0.72 USD of a 3.00 USD cap"
    guess = voice_cost.estimate(list(VOICE_IDS), [], PRICES).expected_usd
    assert (
        f"Estimate {guess:.2f} USD, cap 3.00 USD, actual 0.72 USD (300 s of calls, 0.47 USD "
        f"judging; prices as of 2026-12-03; not counted: {CLIP})"
    ) in said
    assert "Report: voice/reports/orders-R01.html" in said
    # the one report is this tool's own: the bundled CLI's report step never runs
    assert (folder / "voice/reports/orders-R01.html").read_text().startswith("<!doctype html>")
    assert not (folder / "voice" / "report.html").exists()
    assert fake.commands()[-3:] == [
        (MAIN, "judge-lint"),
        (MAIN, "score"),
        (MAIN, "round-persist"),
    ]
    assert (MAIN, "report") not in fake.commands()
    assert "--confirm-apply" in fake.args_of(MAIN, "round-persist")[0]
    # This round left no recording, so nothing names one.
    assert "recordings" not in record.evidence
    assert said[-2] == "Report: voice/reports/orders-R01.html"  # then the record's own line
    assert not any(line.startswith("Recordings") for line in said)


RECORDINGS = "voice/.ava-lifecycle/orders/voice-uat/rounds/R01/recordings"
VISIBLE = "voice/recordings/orders/R01"
KEPT = "kept on this machine, not deleted by voice-cleanup"


def test_each_calls_recording_is_copied_to_the_visible_folder_and_named_by_its_scenario(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: run-round saves each call's two-sided recording, as the real runner does; this
    # machine has no ffmpeg (the environment fixture), so each copy is the WAV.
    fake = _run_fake(folder, Round(recorded=True))

    # Act
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0

    # Assert: the record names the visible folder and each scenario its call's copy; the result
    # says where they are, how many, in what format and that they stay; the originals are kept.
    evidence = _record(folder).evidence
    assert evidence["recordings"] == VISIBLE
    assert [s["audio"] for s in evidence["scenarios"]] == [
        [f"{VISIBLE}/{voice_id}-A1.wav"] for voice_id in VOICE_IDS
    ]
    said = _out(capsys).splitlines()
    assert said[-3] == "Report: voice/reports/orders-R01.html"
    assert said[-2] == f"Recordings: {VISIBLE} (5 calls, wav; {KEPT})"
    assert said[-1].startswith("record ")
    assert len(list((folder / RECORDINGS).glob("*.live-stereo.wav"))) == 5
    copies = sorted(p.name for p in (folder / VISIBLE).iterdir())
    assert copies == sorted(f"{voice_id}-A1.wav" for voice_id in VOICE_IDS)
    original = (folder / RECORDINGS / "UAT-01-A1.live-stereo.wav").read_bytes()
    assert (folder / VISIBLE / "UAT-01-A1.wav").read_bytes() == original


def test_with_a_converter_each_recording_is_an_mp3_and_one_it_fails_stays_a_wav(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: a converter that makes every copy but UAT-02's.
    def convert(wav, mp3, seconds):
        assert 0 < seconds <= 45
        if wav.name.startswith("UAT-02"):
            return False
        mp3.write_bytes(b"ID3\x04\x00 mp3 of " + wav.name.encode())
        return True

    monkeypatch.setattr(voice_test.voice_audio, "converter", lambda: convert)
    fake = _run_fake(folder, Round(recorded=True))

    # Act
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0

    # Assert
    audio = {s["id"]: s["audio"] for s in _record(folder).evidence["scenarios"]}
    assert audio["UAT-01"] == [f"{VISIBLE}/UAT-01-A1.mp3"]
    assert audio["UAT-02"] == [f"{VISIBLE}/UAT-02-A1.wav"]
    assert f"Recordings: {VISIBLE} (5 calls, mp3 and wav; {KEPT})" in _out(capsys)
    assert not [p for p in (folder / VISIBLE).iterdir() if p.name.startswith(".")]


def test_a_copy_that_cannot_be_made_never_fails_the_run(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: the visible folder's place is taken by a file, so no copy can be made there.
    (folder / "voice").mkdir(exist_ok=True)
    (folder / "voice" / "recordings").write_text("not a folder")
    fake = _run_fake(folder, Round(recorded=True))

    # Act
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0

    # Assert: the run is recorded, naming the runner's own folder as before.
    evidence = _record(folder).evidence
    assert evidence["recordings"] == RECORDINGS
    assert all(s["audio"] == [] for s in evidence["scenarios"])
    assert f"Recordings: {RECORDINGS} (5 calls, wav; {KEPT})" in _out(capsys)


def test_a_converter_that_hangs_past_the_step_s_limit_still_lets_the_record_be_appended(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: the whole step may take 0.2 s here; the first conversion takes longer.
    calls = []

    def hangs(wav, mp3, seconds):
        calls.append(wav.name)
        time.sleep(0.3)
        mp3.write_bytes(b"ID3\x04\x00 slow")
        return True

    monkeypatch.setattr(voice_test.voice_audio, "STEP_S", 0.2)
    monkeypatch.setattr(voice_test.voice_audio, "converter", lambda: hangs)
    fake = _run_fake(folder, Round(recorded=True))

    # Act
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0

    # Assert: one conversion, then the quick WAV copies, and the record appended
    assert calls == ["UAT-01-A1.live-stereo.wav"]
    audio = [path for s in _record(folder).evidence["scenarios"] for path in s["audio"]]
    assert [path.rsplit(".", 1)[1] for path in audio] == ["mp3", "wav", "wav", "wav", "wav"]
    assert f"Recordings: {VISIBLE} (5 calls, mp3 and wav; {KEPT})" in _out(capsys)


def test_an_interrupt_while_copying_is_recorded_as_the_run_s_reason_and_never_loses_it(
    tmp_path, folder, root, monkeypatch, capsys
):
    def interrupted(wav, mp3, seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(voice_test.voice_audio, "converter", lambda: interrupted)
    fake = _run_fake(folder, Round(recorded=True))

    # Act: the interrupt is the run's reason, as one during the calls is; nothing is raised
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 1

    # Assert
    record = _record(folder)
    assert record.stage == "Voice test" and record.status == "fail"
    assert record.evidence["reason"] == "interrupted during copying the recordings"
    assert record.evidence["recordings"] == RECORDINGS
    assert all(s["audio"] == [] for s in record.evidence["scenarios"])
    said = _out(capsys)
    assert "  stopped early: interrupted during copying the recordings" in said
    assert (
        f"  recordings were not copied: the copy was interrupted; the originals are in {RECORDINGS}"
    ) in said


def test_any_other_failure_while_copying_is_said_and_the_run_keeps_its_pass(
    tmp_path, folder, root, monkeypatch, capsys
):
    def broken(wav, mp3, seconds):
        raise RuntimeError("a converter's own words, never printed")

    monkeypatch.setattr(voice_test.voice_audio, "converter", lambda: broken)
    fake = _run_fake(folder, Round(recorded=True))
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0
    assert "reason" not in _record(folder).evidence
    said = _out(capsys)
    assert (
        f"  recordings were not copied: copying stopped (RuntimeError); the originals are in "
        f"{RECORDINGS}"
    ) in said
    assert "own words" not in said


def test_an_ava_key_that_differs_from_another_only_in_case_gets_no_copies_and_says_so(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: the project has AVAs orders and Orders, one folder on a disk that ignores case.
    project = _voice_project()
    project = project.with_ava("Orders", "Acme Orders Too")
    fake = _run_fake(folder, Round(recorded=True))

    # Act
    code = _voice(
        monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3", project=project
    )

    # Assert: the run is recorded, naming the originals; nothing renamed, nothing copied
    assert code == 0
    assert _record(folder).evidence["recordings"] == RECORDINGS
    assert not (folder / "voice" / "recordings").exists()
    said = _out(capsys)
    assert said.count("recordings were not copied") == 1
    assert (
        "  recordings were not copied to voice/recordings: the AVA key orders cannot name a "
        "folder there (another AVA's key differs from it only in case); the originals are in "
        f"{RECORDINGS}"
    ) in said


def test_a_failed_must_assertion_records_a_fail(tmp_path, folder, root, monkeypatch, capsys):
    fake = _run_fake(folder, Round(verdicts={"UAT-02-A1": {"A1": "fail"}}))
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 1
    record = _record(folder)
    assert record.status == "fail" and "reason" not in record.evidence
    said = _out(capsys)
    assert "  UAT-02 (s-move-escalates): fail, 0 of 1 passed" in said
    assert "    A1 must: The call ends in a transfer to a person" in said


def test_a_second_voice_test_is_attempt_two(tmp_path, folder, root, monkeypatch, capsys):
    fake = _run_fake(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0
    assert _cli(monkeypatch, tmp_path, folder, root, None, fake, *TEST, "--max-usd", "3") == 0
    assert _record(folder).attempt == 2
    assert fake.args_of(MAIN, "run-round")[1][3] == "R02"


def test_calls_cut_short_by_a_refused_dial_are_judged_and_recorded(
    tmp_path, folder, root, monkeypatch, capsys
):
    script = Round(placed=["UAT-01-A1", "UAT-02-A1"], done="dial_refused")
    fake = _run_fake(folder, script)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 1
    assert fake.round.judged == [["UAT-01-A1"], ["UAT-02-A1"]]
    evidence = _record(folder).evidence
    assert (
        evidence["reason"] == "the calls did not all complete (run-round ended with dial_refused)"
    )
    assert evidence["calls"] == {"planned": 5, "placed": 2, "judged": 2, "passed": 2}
    assert [s["status"] for s in evidence["scenarios"]][2:] == ["not run"] * 3


def test_calls_that_never_connected_in_a_finished_round_are_named(
    tmp_path, folder, root, monkeypatch, capsys
):
    # round-runner.js ends with all_slots_done when every slot is done, a failed dial included.
    fake = _run_fake(folder, Round(placed=["UAT-01-A1", "UAT-02-A1", "UAT-03-A1", "UAT-901-A1"]))
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 1
    evidence = _record(folder).evidence
    assert evidence["reason"] == (
        "not every planned call was placed (run-round ended with all_slots_done)"
    )
    assert evidence["scenarios"][-1]["status"] == "not run"


def test_an_evidence_step_that_fails_stops_the_judging_and_is_recorded(
    tmp_path, folder, root, monkeypatch, capsys
):
    failed = {"ok": False, "error": {"message": "recordings were not ready"}}
    fake = _run_fake(folder, gc_latency_enrich=failed)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 1
    assert (MAIN, "round-judge") not in fake.commands()
    evidence = _record(folder).evidence
    assert evidence["reason"] == "gc-latency-enrich failed"
    assert evidence["unjudged"] == [f"{v}-A1" for v in VOICE_IDS]
    assert {s["status"] for s in evidence["scenarios"]} == {"not judged"}


def test_a_bundled_error_while_judging_is_recorded_not_raised(
    tmp_path, folder, root, monkeypatch, capsys
):
    crash = VoiceCliError(MAIN, "round-judge", "`aux-ava-voice-tests round-judge` did not answer")
    fake = _run_fake(folder, round_judge=crash)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 1
    evidence = _record(folder).evidence
    assert evidence["reason"] == "round-judge stopped (VoiceCliError)"
    assert len(evidence["unjudged"]) == 5
    assert (MAIN, "round-judge") in fake.commands()


def test_a_run_round_that_crashes_is_recorded_with_what_was_placed(
    tmp_path, folder, root, monkeypatch, capsys
):
    def crash(fake, args):
        fake.round.answer("run-round", args)  # the calls are on disk, then the runner dies
        return VoiceCliError(MAIN, "run-round", "ran past its limit of 600 s and was stopped")

    fake = _run_fake(folder, run_round=crash)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 1
    evidence = _record(folder).evidence
    assert evidence["reason"] == "run-round stopped part way (VoiceCliError)"
    assert evidence["calls"]["judged"] == 5


@pytest.mark.parametrize("step", ["run-round", "round-judge", "judge-lint"])
def test_an_interrupt_once_money_is_spent_is_recorded_and_starts_nothing_more(
    tmp_path, folder, root, monkeypatch, capsys, step
):
    # Arrange: Ctrl-C while the step runs. During run-round the runner had its grace to let the
    # live calls end and write their files, then stopped.
    def interrupted(fake, args):
        if step == "run-round":
            fake.round.answer("run-round", args)
        raise KeyboardInterrupt

    fake = _run_fake(folder, **{step.replace("-", "_"): interrupted})

    # Act
    code = _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3")

    # Assert
    assert code == 1
    record = _record(folder)
    assert (record.stage, record.status) == ("Voice test", "fail")
    assert record.evidence["reason"] == f"interrupted during {step}"
    assert fake.commands()[-1] == (MAIN, step)  # nothing started after it
    assert (MAIN, "round-stop") not in fake.commands()
    assert record.evidence["calls"]["placed"] == 5


def test_an_edited_scenario_file_is_played_as_it_is_and_the_record_says_so(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange
    fake = _run_fake(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0
    path = voice_plan.voice_dir(folder / "voice", "orders") / "uats" / "UAT-01.json"
    edited = {**json.loads(path.read_text()), "title": "Hand edited title"}
    path.write_text(json.dumps(edited, indent=2))

    # Act
    assert _cli(monkeypatch, tmp_path, folder, root, None, fake, *TEST, "--max-usd", "3") == 0

    # Assert
    evidence = _record(folder).evidence
    assert evidence["setEdited"] is True
    assert evidence["scenarios"][0]["title"] == "Hand edited title"
    assert json.loads(path.read_text()) == edited


def test_a_closing_step_that_fails_is_recorded_and_the_rest_still_runs(
    tmp_path, folder, root, monkeypatch, capsys
):
    rows = [
        {"slot_id": "UAT-01-A1", "ok": False, "errors": ["x"]},
        {"slot_id": "UAT-02-A1", "ok": True, "errors": []},
        {"slot_id": "UAT-03-A1", "ok": False, "errors": ["y"]},
    ]
    fake = _run_fake(folder, judge_lint={"ok": False, "results": rows})
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 1
    assert (MAIN, "score") in fake.commands() and (MAIN, "round-persist") in fake.commands()
    assert _record(folder).evidence["reason"] == "judge-lint failed for UAT-01-A1, UAT-03-A1"


def test_a_report_that_cannot_be_written_keeps_the_run_and_says_how_to_write_it(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: writing the report fails, after the paid run is recorded
    def broken(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(voice_report, "_written", broken)
    fake = _run_fake(folder)

    # Act
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0

    # Assert: the run is recorded as it was, naming no report; the failure is said, with the fix
    record = _record(folder)
    assert (record.stage, record.status) == ("Voice test", "pass")
    assert record.evidence["report"] is None
    said = _out(capsys)
    assert "No report was written." in said
    assert (
        "the report was not written (OSError: disk full); voice-report --ava orders --org test"
    ) in said
    assert not (folder / "voice/reports/orders-R01.html").exists()


def test_judging_that_failed_after_spending_counts_in_the_spend(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: judging UAT-03-A1 fails after spending 0.05 USD, leaving no judge file.
    script = Round(judge_errors={"UAT-03-A1": "judge_no_evaluation"}, judge_usd={"UAT-03": 0.05})
    fake = _run_fake(folder, script)

    # Act
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 1

    # Assert: four calls of 60 s judged at 0.094, and the failed judging's 0.05 still counted.
    evidence = _record(folder).evidence
    assert "reason" not in evidence  # one call's failed judging stops nothing
    assert evidence["unjudged"] == ["UAT-03-A1"]
    assert evidence["unjudgedWhy"] == {"UAT-03-A1": "judge_no_evaluation"}
    assert evidence["cost"]["judgeUsd"] == round(4 * 0.094 + 0.05, 2)
    assert evidence["cost"]["actualUsd"] == 0.68  # 0.676 up to the cent


EIGHT = [f"{v}-A{n}" for v in VOICE_IDS[:4] for n in (1, 2)]
FOUR_TWICE = ("--attempts", "2", "--only", ",".join(VOICE_IDS[:4]))


def test_a_call_whose_judging_failed_is_left_unjudged_with_its_code_and_the_rest_are_judged(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: eight calls; the first, judged alone, fails (its recording could not be read).
    script = Round(judge_errors={EIGHT[0]: "judge_no_audio_available"})
    fake = _run_fake(folder, script)

    # Act
    argv = (*TEST, "--max-usd", "3", *FOUR_TWICE)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *argv) == 1

    # Assert: judging goes on, one call alone until one is judged, then four at a time; every
    # call but the failed one has its verdict, and the closing steps ran on them.
    assert fake.round.judged == [EIGHT[:1], EIGHT[1:2], EIGHT[2:6], EIGHT[6:]]
    record = _record(folder)
    assert (record.stage, record.status) == ("Voice test", "fail")
    evidence = record.evidence
    assert "reason" not in evidence  # nothing stopped the run, judge-lint's gap included
    assert evidence["unjudged"] == EIGHT[:1]
    assert evidence["unjudgedWhy"] == {EIGHT[0]: "judge_no_audio_available"}
    assert evidence["calls"] == {"planned": 8, "placed": 8, "judged": 7, "passed": 7}
    statuses = [s["status"] for s in evidence["scenarios"]]
    assert statuses == ["not judged", "pass", "pass", "pass"]  # UAT-01, -02, -03 and -901
    assert evidence["report"] == "voice/reports/orders-R01.html"
    said = _out(capsys)
    assert (
        "  7 of 8 calls judged; not judged in round R01: UAT-01-A1 (judge_no_audio_available)"
        in said
    )
    assert "stopped early" not in said


def test_a_round_judge_answer_naming_no_call_stops_the_judging(
    tmp_path, folder, root, monkeypatch, capsys
):
    # A refusal of the command itself (no call named) would refuse every batch after it too.
    refused = {"ok": False, "error": {"code": "NO_PLAN", "message": "Round R01 has no slots."}}
    fake = _run_fake(folder, round_judge=refused)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 1
    assert fake.commands().count((MAIN, "round-judge")) == 1
    evidence = _record(folder).evidence
    assert evidence["reason"] == "round-judge failed"
    assert evidence["unjudged"] == [f"{v}-A1" for v in VOICE_IDS]
    assert set(evidence["unjudgedWhy"].values()) == {"round-judge failed"}


SAID = "Penguins recite the delivery number backwards at dawn."


@pytest.mark.parametrize(
    ("answers", "script", "reason", "why"),
    [
        (
            {"gc_evidence": {"ok": False, "error": {"message": SAID}}},
            None,
            "gc-evidence failed",
            "gc-evidence failed",
        ),
        (
            {"round_judge": VoiceCliError(MAIN, "round-judge", SAID)},
            None,
            "round-judge stopped (VoiceCliError)",
            "round-judge stopped (VoiceCliError)",
        ),
        ({}, Round(judge_errors={"UAT-01-A1": SAID}), None, "judging failed"),
        (
            {},
            Round(judge_errors={"UAT-01-A1": "judge_error_server_error:503"}),
            None,
            "judge_error_server_error:503",
        ),
    ],
)
def test_no_bundled_text_reaches_the_record_or_the_lines(
    tmp_path, folder, root, monkeypatch, capsys, answers, script, reason, why
):
    fake = _run_fake(folder, script, **answers)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 1
    evidence = _record(folder).evidence
    assert evidence.get("reason") == reason
    assert evidence["unjudgedWhy"]["UAT-01-A1"] == why
    assert SAID not in json.dumps(evidence)
    said = _out(capsys)
    assert SAID not in said
    assert f"UAT-01-A1 ({why})" in said


def test_an_edited_suites_raised_call_limit_is_lowered_and_the_run_says_so(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: suite.json's call length limit raised by hand after a run wrote it.
    fake = _run_fake(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0
    path = voice_plan.voice_dir(folder / "voice", "orders") / "suite.json"
    suite = json.loads(path.read_text())
    path.write_text(
        json.dumps({**suite, "defaults": {**suite["defaults"], "max_call_seconds": 600}})
    )
    _out(capsys)

    # Act
    assert _cli(monkeypatch, tmp_path, folder, root, None, fake, *TEST, "--max-usd", "3") == 0

    # Assert
    assert _record(folder).evidence["setEdited"] is True
    assert json.loads(path.read_text())["defaults"]["max_call_seconds"] == 180
    said = _out(capsys)
    assert "  suite.json's call length limit was 600 s: lowered to 180 s" in said


def test_the_run_refuses_a_production_org_itself(tmp_path, root):
    fake = _run_fake(tmp_path)
    with pytest.raises(VoiceRefused, match="is a production org"):
        voice_test.run(
            _voice_project(purpose="production"),
            "orders",
            _session(Org_(), tmp_path / "state"),
            fake,
            root=root,
            workspace=tmp_path / "voice",
            max_usd=3.0,
            only=None,
            attempts=1,
            at=AT,
            today=TODAY,
        )
    assert fake.calls == []


@pytest.mark.parametrize("sent", [signal.SIGTERM, signal.SIGHUP])
def test_a_terminate_or_a_hang_up_once_money_is_spent_is_recorded_as_an_interrupt(
    tmp_path, folder, root, monkeypatch, capsys, sent
):
    # Closing the terminal or stopping the background command would end the command with no
    # record while the runner called on. Either is taken as an interrupt: the runner gets its
    # grace to end the calls, and the run is recorded.
    def terminated(fake, args):
        fake.round.answer("run-round", args)  # the calls ended in the runner's grace
        os.kill(os.getpid(), sent)

    fake = _run_fake(folder, run_round=terminated)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 1
    record = _record(folder)
    assert record.evidence["reason"] == "interrupted during run-round"
    assert record.evidence["calls"]["placed"] == 5


def test_a_round_with_calls_and_no_record_is_named_by_the_estimate(
    tmp_path, folder, root, monkeypatch, capsys
):
    # A run killed outright (a SIGKILL) leaves its round's calls in no record, so in no spend
    # figure: the next estimate names it.
    fake = _run_fake(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0
    shutil.copytree(_round_dir(folder), _round_dir(folder, "R02"))  # calls, and no record
    capsys.readouterr()
    project = _written(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *ESTIMATE, project=project) == 0
    said = _out(capsys)
    unrecorded = "voice round R02 of orders: 5 calls placed and no Voice test record names it"
    assert unrecorded in said and "voice round R01" not in said


def test_the_round_a_voice_test_still_plays_is_not_named_as_unrecorded(
    tmp_path, folder, root, monkeypatch, capsys
):
    # While a voice test runs, its round is not one whose run ended with nothing recorded: its
    # record is written when it ends.
    fake = _run_fake(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0
    killed = _round_dir(folder, "R02")  # a run killed an hour ago: its calls, and no record
    shutil.copytree(_round_dir(folder), killed)
    hour_ago = time.time() - 3600
    os.utime(killed, (hour_ago, hour_ago))
    project, workspace = _written(folder), folder / "voice"
    holding = "voice-test --ava orders --org test"
    with voice_lock.held(folder / ".state", holding, org_write=True):
        playing = _round_dir(folder, "R03")  # the running test's round, its record not yet made
        shutil.copytree(_round_dir(folder), playing)
        os.utime(playing)
        said = voice_unrecorded.said(project, "orders", workspace)
    assert [line.split(":")[0] for line in said] == ["voice round R02 of orders"]
    # once that test no longer holds the project, a round it left with no record is named
    after = voice_unrecorded.said(project, "orders", workspace)
    assert [line.split(":")[0] for line in after] == [
        "voice round R02 of orders",
        "voice round R03 of orders",
    ]


def test_a_cap_the_fresh_worst_case_no_longer_fits_stops_before_any_call(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: 0.60 USD covers two of the five calls at their worst
    fake = _run_fake(folder)

    # Act
    code = _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "0.60")

    # Assert: refused, nothing planned or placed, the figure and what fits named
    assert code == 2
    assert fake.args_of(MAIN, "round-plan") == []
    said = _out(capsys)
    most = math.ceil(5 * WORST_CALL * 100) / 100
    assert f"the most these 5 calls can cost is now {most:.2f} USD" in said
    assert "nothing was placed" in said and "--only UAT-01,UAT-02 fits" in said


def test_cut_to_the_cap_a_critical_scenario_is_kept_first(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: UAT-03 is critical, played once here; 0.60 USD covers two calls
    project = _voice_project(folder, golden=_with_critical())
    fake = _run_fake(folder)
    argv = (*TEST, "--max-usd", "0.60", "--fit-to-cap", "--attempts", "1")

    # Act
    _voice(monkeypatch, tmp_path, folder, root, fake, *argv, project=project)

    # Assert
    [planned] = fake.args_of(MAIN, "round-plan")
    assert _arg(planned, "--only") == "UAT-01,UAT-03"
    assert _record(folder).evidence["dropped"] == ["UAT-02", "UAT-901", "UAT-902"]


def _with_critical() -> dict:
    """The kit's test set with its third scenario (UAT-03) critical."""
    from voice_kit import GOLDEN

    golden = json.loads(json.dumps(GOLDEN))
    golden["scenarios"][2]["critical"] = True
    return golden


def test_a_default_run_plays_a_critical_scenario_three_times_and_the_rest_once(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange
    project = _voice_project(folder, golden=_with_critical())
    fake = _run_fake(folder)

    # Act
    code = _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3.00",
                  project=project)  # fmt: skip

    # Assert: UAT-03's file carries its three calls; round-plan takes the most any scenario gets
    assert code in (0, 1), _out(capsys)
    [planned] = fake.args_of(MAIN, "round-plan")
    assert _arg(planned, "--attempts") == "3"
    uats = voice_plan.voice_dir(folder / "voice", "orders") / "uats"
    assert json.loads((uats / "UAT-03.json").read_text())["attempts"] == 3
    assert "attempts" not in json.loads((uats / "UAT-01.json").read_text())
    played = {s["id"]: s["attempts"] for s in _record(folder).evidence["scenarios"]}
    assert (played["UAT-03"], played["UAT-01"]) == (3, 1)
    assert "certifies at 3" not in _out(capsys)


def test_attempts_given_play_every_scenario_that_many_times_a_critical_one_too(
    tmp_path, folder, root, monkeypatch, capsys
):
    project = _voice_project(folder, golden=_with_critical())
    fake = _run_fake(folder)
    argv = (*TEST, "--max-usd", "3.00", "--attempts", "1")
    _voice(monkeypatch, tmp_path, folder, root, fake, *argv, project=project)
    [planned] = fake.args_of(MAIN, "round-plan")
    assert _arg(planned, "--attempts") == "1"
    played = {s["id"]: s["attempts"] for s in _record(folder).evidence["scenarios"]}
    assert played["UAT-03"] == 1
    assert "a critical scenario certifies at 3 attempts" in _out(capsys)


def test_the_estimate_says_which_scenario_plays_three_times_and_why(
    tmp_path, folder, root, monkeypatch, capsys
):
    project = _voice_project(folder, golden=_with_critical())
    code = _voice(monkeypatch, tmp_path, folder, root, _run_fake(folder), *ESTIMATE,
                  project=project)  # fmt: skip
    assert code == 0
    said = _out(capsys)
    assert (
        "5 scenarios = 7 calls: each once, and the critical scenario UAT-03 3 times, as a "
        "critical scenario passes only when 3 of 3 calls pass (--attempts N plays every scenario "
        "N times)"
    ) in said


def test_the_estimate_runs_before_voice_enable_and_says_the_line_is_not_on(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: the AVA is named, its test set kept, voice testing not on
    project = _voice_project(folder, enabled=False)

    # Act
    code = _voice(monkeypatch, tmp_path, folder, root, _run_fake(folder), *ESTIMATE,
                  project=project)  # fmt: skip

    # Assert
    assert code == 0
    said = _out(capsys)
    assert "Voice test plan for orders in test" in said
    assert "Voice testing is not on for orders in test yet" in said
