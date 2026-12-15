"""voice-test's judging under the dollar cap (voice_spend, and the design's
"The cap"): the first call of a project judged alone, then each batch as many calls as the cap
still covers at 1.5 times the dearest judge cost seen, this round's included; a call with no
recorded length counted at the limit; and, over a grid of caps, call lengths and judge costs within
that rule, the recorded spend never past the cap. Each test fails against the wrong rule it names
(the mean judge cost, this round's calls ignored, a call with no length free, a loose tolerance).
The bundled CLI is the fake of fixtures/voice/voice_kit.py over a round on disk
(fixtures/voice/voice_round_kit.py)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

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

from testing_harness import (
    cli_voice,  # noqa: I001
    voice_cost,
    voice_plan,
    voice_results,
    voice_test,
)
from testing_harness.voice_cli import VoiceRefused

TODAY = date(2026, 12, 3)
PRICES, _ = voice_cost.prices(TODAY)
WORST_CALL = voice_cost.worst_call_usd([], PRICES)  # 180 s at 0.05 a minute + 1.5 x 0.094
TEST = ("voice-test", "--ava", "orders", "--org", "test")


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


def _voice(monkeypatch, tmp_path, folder, root, fake, *argv) -> int:
    return _cli(monkeypatch, tmp_path, folder, root, _voice_project(), fake, *argv)


def _record(folder):
    return _written(folder).records[-1]


def _round_dir(folder, round_id="R01") -> Path:
    return voice_plan.voice_dir(folder / "voice", "orders") / "rounds" / round_id


# --- the cap while judging ----------------------------------------------------------------------


EIGHT = [f"{v}-A{n}" for v in VOICE_IDS[:4] for n in (1, 2)]
FOUR_TWICE = ("--attempts", "2", "--only", ",".join(VOICE_IDS[:4]))


def _judged(folder, root, monkeypatch, tmp_path, script, cap, *argv):
    """A voice test of `script` under `cap`: (each round-judge's slots, the record's evidence)."""
    fake = _run_fake(folder, script)
    _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", cap, *argv)
    return fake.round.judged, _record(folder).evidence


def test_judging_stops_before_the_batch_that_could_pass_the_cap(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: 8 calls at the 180 s limit cost 1.20 USD. The first call is judged alone (no
    # judged call yet in this project), at 0.14; each later call's worst case is 1.5 x 0.14 =
    # 0.21: four fit (spend 1.90), then two (2.18), then none of the 0.15 left.
    script = Round(seconds=dict.fromkeys(EIGHT, 180), judge_usd=dict.fromkeys(EIGHT, 0.14))

    # Act
    judged, evidence = _judged(folder, root, monkeypatch, tmp_path, script, "2.33", *FOUR_TWICE)

    # Assert
    assert judged == [EIGHT[:1], EIGHT[1:5], EIGHT[5:7]]
    assert evidence["unjudged"] == EIGHT[7:]
    assert evidence["reason"] == "judging stopped at the cap"  # unjudged names the calls
    assert evidence["cost"]["actualUsd"] == 2.18 <= evidence["cost"]["capUsd"] == 2.33
    assert _record(folder).status == "fail"
    said = _out(capsys)
    # The estimate: 8 calls at the defaults, 60 s (0.05) and 0.053 judging each.
    assert "Estimate 0.82 USD, cap 2.33 USD, actual 2.18 USD (" in said


def test_the_first_judging_of_a_project_is_one_call_and_later_ones_are_batches(
    tmp_path, folder, root, monkeypatch, capsys
):
    fake = _run_fake(folder)
    assert _voice(monkeypatch, tmp_path, folder, root, fake, *TEST, "--max-usd", "3") == 0
    slots = [f"{v}-A1" for v in VOICE_IDS]
    assert fake.round.judged == [slots[:1], slots[1:]]
    # With judged calls in the project's history, a run judges four at a time from the start.
    assert _cli(monkeypatch, tmp_path, folder, root, None, fake, *TEST, "--max-usd", "3") == 0
    assert fake.round.judged[2:] == [slots[:4], slots[4:]]


def test_admission_takes_the_dearest_judge_cost_seen_not_the_mean(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: 8 calls of 180 s (1.20 USD) judged at 0.094, then 0.141 x 4, then 0.21 each, each
    # within 1.5 times the dearest before it. Before the third batch the spend is 1.858; the worst
    # case of a call is 1.5 x 0.141 = 0.2115, so two of the 0.602 left fit. The mean (0.1316)
    # would let three in, and the third would pass the cap.
    costs = {EIGHT[0]: 0.094, **dict.fromkeys(EIGHT[1:5], 0.141), **dict.fromkeys(EIGHT[5:], 0.21)}
    script = Round(seconds=dict.fromkeys(EIGHT, 180), judge_usd=costs)

    # Act
    judged, evidence = _judged(folder, root, monkeypatch, tmp_path, script, "2.46", *FOUR_TWICE)

    # Assert
    assert judged == [EIGHT[:1], EIGHT[1:5], EIGHT[5:7]]
    assert evidence["unjudged"] == EIGHT[7:]
    assert evidence["cost"]["actualUsd"] == 2.28 <= evidence["cost"]["capUsd"]


def test_a_cap_that_fits_exactly_is_spent_to_the_cent(tmp_path, folder, root, monkeypatch, capsys):
    # Arrange: six calls of 180 s (0.90 USD), judged at 0.094, 0.141 x 4 and 0.21; the last
    # call's worst case (0.2115) is exactly what is left of 1.7695.
    six = EIGHT[:6]
    costs = {six[0]: 0.094, **dict.fromkeys(six[1:5], 0.141), six[5]: 0.21}
    script = Round(seconds=dict.fromkeys(six, 180), judge_usd=costs)
    argv = ("--attempts", "2", "--only", ",".join(VOICE_IDS[:3]))

    # Act
    judged, evidence = _judged(folder, root, monkeypatch, tmp_path, script, "1.7695", *argv)

    # Assert
    assert judged == [six[:1], six[1:5], six[5:]]
    assert evidence["unjudged"] == []
    assert evidence["cost"]["actualUsd"] == evidence["cost"]["capUsd"] == 1.77


def test_admission_counts_this_rounds_judged_calls(tmp_path, folder, root, monkeypatch, capsys):
    # Arrange: five calls of 180 s (0.75 USD) judged at 0.14 each: after the first, a call's worst
    # case is 0.21, not the default's 0.141, so two fit, then one, then none.
    slots = [f"{v}-A1" for v in VOICE_IDS]
    script = Round(seconds=dict.fromkeys(slots, 180), judge_usd=dict.fromkeys(slots, 0.14))

    # Act
    judged, evidence = _judged(folder, root, monkeypatch, tmp_path, script, "1.455")

    # Assert
    assert judged == [slots[:1], slots[1:3], slots[3:4]]
    assert evidence["unjudged"] == slots[4:]


def test_a_call_with_no_recorded_length_is_charged_at_the_limit(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: five calls of 180 s, one of whose files holds `usage: null`: charged at the limit,
    # the spend before judging is 0.75, not 0.60, so judging stops one call earlier.
    slots = [f"{v}-A1" for v in VOICE_IDS]
    script = Round(
        seconds=dict.fromkeys(slots, 180),
        judge_usd=dict.fromkeys(slots, 0.141),
        no_usage=["UAT-02-A1"],
    )

    # Act
    judged, evidence = _judged(folder, root, monkeypatch, tmp_path, script, "1.455")

    # Assert
    assert judged == [slots[:1], slots[1:3], slots[3:4]]
    assert evidence["cost"]["assumedCalls"] == 1
    assert evidence["cost"]["actualUsd"] == 1.32 <= evidence["cost"]["capUsd"]
    assert "  1 call with no recorded length counted at the 180 s limit" in _out(capsys)


def test_a_failed_judgings_cost_counts_against_the_cap_for_the_batches_after_it(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: 8 calls of 180 s (1.20 USD), judged at 0.14; judging EIGHT[1] fails after
    # spending 0.20 (no judge file). After the second batch the spend is 1.96 with that 0.20
    # counted: one call's worst case (0.21) fits the 0.37 left, then one more, then none. Left
    # uncounted, two would be admitted at once.
    costs = {**dict.fromkeys(EIGHT, 0.14), EIGHT[1]: 0.20}
    script = Round(
        seconds=dict.fromkeys(EIGHT, 180),
        judge_usd=costs,
        judge_errors={EIGHT[1]: "judge_no_evaluation"},
    )

    # Act
    judged, evidence = _judged(folder, root, monkeypatch, tmp_path, script, "2.33", *FOUR_TWICE)

    # Assert: judging went on past the failure, and stopped at the cap.
    assert judged == [EIGHT[:1], EIGHT[1:5], EIGHT[5:6], EIGHT[6:7]]
    assert evidence["unjudged"] == [EIGHT[1], EIGHT[7]]
    assert evidence["unjudgedWhy"] == {
        EIGHT[1]: "judge_no_evaluation",
        EIGHT[7]: "judging stopped at the cap",
    }
    assert evidence["reason"] == "judging stopped at the cap"
    assert evidence["cost"]["judgeUsd"] == 1.04  # six judged at 0.14, and the failed 0.20
    assert evidence["cost"]["actualUsd"] == 2.24 <= evidence["cost"]["capUsd"] == 2.33
    said = _out(capsys)
    assert (
        "  6 of 8 calls judged; not judged in round R01: UAT-01-A2 (judge_no_evaluation), "
        "UAT-901-A2 (judging stopped at the cap)"
    ) in said


def test_a_failed_judging_that_reports_no_cost_counts_at_one_calls_worst_case(
    tmp_path, folder, root, monkeypatch
):
    # Arrange: 8 calls of 180 s (1.20 USD), judged at 0.14; judging EIGHT[1] fails and the judge
    # reports 0 for it (it broke after its paid passes ran). Counted at the worst case of one
    # call (1.5 x 0.14 = 0.21), the spend after the second batch is 1.97: one call fits the 0.36
    # left, then one more, then none. Counted as free, two would be admitted, then the eighth.
    costs = {**dict.fromkeys(EIGHT, 0.14), EIGHT[1]: 0.0}
    script = Round(
        seconds=dict.fromkeys(EIGHT, 180),
        judge_usd=costs,
        judge_errors={EIGHT[1]: "judge_no_evaluation"},
    )

    # Act
    judged, evidence = _judged(folder, root, monkeypatch, tmp_path, script, "2.33", *FOUR_TWICE)

    # Assert
    assert judged == [EIGHT[:1], EIGHT[1:5], EIGHT[5:6], EIGHT[6:7]]
    assert evidence["unjudged"] == [EIGHT[1], EIGHT[7]]
    assert evidence["cost"]["judgeUsd"] == 1.05  # six judged at 0.14, and the failed one's 0.21
    assert evidence["cost"]["actualUsd"] == 2.25 <= evidence["cost"]["capUsd"] == 2.33


def test_a_cap_one_cent_short_of_a_batch_stops_it(tmp_path, folder, root, monkeypatch, capsys):
    # Arrange: two calls of 180 s (0.30 USD); the first judged at 0.1168 leaves 0.1652 of 0.582,
    # one cent short of the next call's worst case (1.5 x 0.1168 = 0.1752).
    slots = ["UAT-01-A1", "UAT-02-A1"]
    script = Round(seconds=dict.fromkeys(slots, 180), judge_usd={"UAT-01-A1": 0.1168})
    argv = ("--only", "UAT-01,UAT-02")

    # Act
    judged, evidence = _judged(folder, root, monkeypatch, tmp_path, script, "0.582", *argv)

    # Assert
    assert judged == [slots[:1]]
    assert evidence["unjudged"] == slots[1:]


def _judge_costs(pattern, slots) -> dict:
    return {slot: pattern[i % len(pattern)] for i, slot in enumerate(slots)}


# Each judge cost at most 1.5 times the first one seen and 1.5 times the default (0.094): the
# assumption under which the run never spends past its cap.
PATTERNS = (
    (0.141,),
    (0.04, 0.06),
    (0.094,),
    (0.08, 0.10, 0.12, 0.12, 0.09),
)


# Each judged call costing that many times the dearest judge cost seen before its batch (the
# default before any): the steepest rise the assumption allows is 1.5 a batch.
RISES = (1.0, 1.25, 1.5)
LENGTHS = ((20, 180, 95, 150, 60), (180,), (5, 170))


def _judging(case, slots) -> dict:
    if isinstance(case, float):
        return {"judge_rise": case}
    assert all(cost <= 1.5 * min(case[0], 0.094) + 1e-12 for cost in case)
    return {"judge_usd": _judge_costs(case, slots)}


@pytest.mark.parametrize("attempts", [1, 2])
@pytest.mark.parametrize("judging", [*PATTERNS, *RISES])
@pytest.mark.parametrize("lengths", LENGTHS)
def test_the_recorded_spend_never_passes_the_cap(tmp_path, root, attempts, judging, lengths):
    slots = [f"{v}-A{n}" for v in VOICE_IDS for n in range(1, attempts + 1)]
    seconds = {slot: lengths[i % len(lengths)] for i, slot in enumerate(slots)}
    for case, cap in enumerate((0.3, 0.75, 1.2, 1.9, 3.0, 4.5)):
        folder = tmp_path / f"case-{case}"
        folder.mkdir()
        script = Round(seconds=seconds, **_judging(judging, slots))
        fake = _run_fake(folder, script)
        try:
            after, _ = voice_test.run(
                _voice_project(folder),
                "orders",
                _session(Org_(), folder / "state"),
                fake,
                root=root,
                workspace=folder / "voice",
                max_usd=cap,
                only=None,
                attempts=attempts,
                at=AT,
                today=TODAY,
                fit_to_cap=True,  # the cap cuts the plan here: the person agreed
            )
        except VoiceRefused:
            assert cap < attempts * WORST_CALL  # not one scenario fits: nothing ran
            assert fake.calls == []
            continue
        cost = after.records[-1].evidence["cost"]
        assert cost["actualUsd"] <= cost["capUsd"]
        assert voice_results.spent_usd(_round_dir(folder), PRICES) <= cap + 1e-9


@pytest.mark.parametrize("judging", [PATTERNS[0], PATTERNS[3], RISES[-1]])
@pytest.mark.parametrize("lengths", LENGTHS)
def test_the_recorded_spend_never_passes_the_cap_while_some_judgings_fail(
    tmp_path, root, judging, lengths
):
    # Every third call's judging fails at its judge cost: spent, with no judge file to show it.
    slots = [f"{v}-A{n}" for v in VOICE_IDS for n in (1, 2)]
    seconds = {slot: lengths[i % len(lengths)] for i, slot in enumerate(slots)}
    failing = dict.fromkeys(slots[::3], "judge_no_evaluation")
    for case, cap in enumerate((0.75, 1.2, 1.9, 3.0, 4.5)):
        folder = tmp_path / f"case-{case}"
        folder.mkdir()
        script = Round(seconds=seconds, judge_errors=failing, **_judging(judging, slots))
        fake = _run_fake(folder, script)
        after, _ = voice_test.run(
            _voice_project(folder),
            "orders",
            _session(Org_(), folder / "state"),
            fake,
            root=root,
            workspace=folder / "voice",
            max_usd=cap,
            only=None,
            attempts=2,
            at=AT,
            today=TODAY,
            fit_to_cap=True,  # the cap cuts the plan here: the person agreed
        )
        evidence = after.records[-1].evidence
        assert evidence["cost"]["actualUsd"] <= evidence["cost"]["capUsd"]
        for slot in evidence["unjudged"]:  # each left by its own failure or by the cap
            failed = {failing[slot]} if slot in failing else set()
            assert evidence["unjudgedWhy"][slot] in {*failed, "judging stopped at the cap"}


def test_a_spend_total_that_cannot_be_made_never_loses_a_paid_runs_record(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: the project's spend line, an informational extra computed after the paid run is
    # recorded, fails.
    def cannot(*_args, **_kwargs):
        raise OverflowError("a cost too large to add")

    monkeypatch.setattr("testing_harness.voice_spent.project_line", cannot)
    script = Round(seconds=dict.fromkeys(EIGHT, 180), judge_usd=dict.fromkeys(EIGHT, 0.14))

    # Act
    judged, evidence = _judged(folder, root, monkeypatch, tmp_path, script, "2.33", *FOUR_TWICE)

    # Assert: the run is recorded with its cost, and the output says the total was not made.
    assert judged == [EIGHT[:1], EIGHT[1:5], EIGHT[5:7]]
    assert evidence["cost"]["actualUsd"] == 2.18
    said = _out(capsys)
    assert "Estimate 0.82 USD, cap 2.33 USD, actual 2.18 USD (" in said
    assert "this project's voice spend so far could not be totalled (OverflowError)" in said
