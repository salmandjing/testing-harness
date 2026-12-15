"""Tests for the voice test cost model: an estimate from the
project's own past calls, with the price file's defaults when there are none, a likely range, a
worst case, a plan cut to a dollar cap, and the actual cost of calls made. P is the price file's
content, so the model's tests do not move when the file's prices do; the tests of prices() read
the file, or a copy with a figure left out."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
import math
import re
from datetime import date

import pytest

from testing_harness import voice_cost
from testing_harness.voice_cost import (
    PastCall,
    actual_usd,
    call_seconds,
    estimate,
    fit_to_cap,
    judge_usd,
    prices,
    worst_call_usd,
    worst_judge_usd,
)

P = {
    "asOf": "2026-12-03",
    "source": ("the bundled CLI's price table (vendors.js) and 12 calls measured on 2026-12-03"),
    "callerUsdPerMinute": 0.05,
    "defaults": {"callSeconds": 60, "judgeUsd": 0.094, "judgeExpectedUsd": 0.053},
    "callSecondsLimit": 180,
    "staleAfterDays": 60,
}
# The worst case of one call with no history: 180 s at 0.05 a minute, plus 1.5 times 0.094.
WORST_AT_DEFAULTS = 180 / 60 * 0.05 + 1.5 * 0.094


def _calls(scenario: str, seconds: list[float], judge: float | None = 0.1) -> list[PastCall]:
    return [PastCall(scenario=scenario, seconds=s, judge_usd=judge) for s in seconds]


def _cost(seconds: float, judge: float) -> float:
    return seconds / 60 * 0.05 + judge


def _without(data: dict, dotted: str) -> dict:
    """A copy of `data` without the key at the dotted path."""
    head, _, rest = dotted.partition(".")
    if not rest:
        return {k: v for k, v in data.items() if k != head}
    return {**data, head: _without(data[head], rest)}


def test_with_no_history_a_call_is_priced_at_the_defaults():
    # Act
    result = estimate(["a"], [], P)

    # Assert
    assert result.calls == 1
    assert result.expected_usd == pytest.approx(60 / 60 * 0.05 + 0.053)
    assert call_seconds("a", [], P) == 60


def test_a_scenarios_own_past_calls_set_its_seconds():
    # Arrange
    history = [*_calls("a", [30, 40, 50]), *_calls("b", [200])]

    # Act
    seconds = call_seconds("a", history, P)

    # Assert
    assert seconds == 40


def test_a_new_scenario_takes_the_median_of_all_past_calls():
    # Arrange: a's median is 40 and b's 105; all five calls' median is 50.
    history = [*_calls("a", [30, 40, 50]), *_calls("b", [100, 110])]

    # Act
    seconds = call_seconds("c", history, P)

    # Assert
    assert seconds == 50


def test_the_judge_cost_is_the_mean_of_judged_calls_and_skips_unjudged():
    # Arrange
    history = [*_calls("a", [30], 0.08), *_calls("a", [40], 0.10), *_calls("b", [50], None)]
    never_judged = _calls("a", [30, 40], None)

    # Act / Assert
    assert judge_usd(history, P) == pytest.approx(0.09)
    # With no judged call: the expected default, not the both-passes figure the worst case uses.
    assert judge_usd(never_judged, P) == pytest.approx(0.053)
    assert judge_usd([], P) == pytest.approx(0.053)


def test_the_range_is_a_factor_of_expected_under_ten_past_calls():
    # Arrange: exactly nine calls, one short of the percentiles.
    history = _calls("a", [10 * k for k in range(1, 10)])

    # Act
    result = estimate(["a", "a", "b"], history, P)

    # Assert
    assert result.low_usd == pytest.approx(0.7 * result.expected_usd)
    assert result.high_usd == pytest.approx(1.5 * result.expected_usd)


def test_the_range_is_percentiles_from_ten_past_calls():
    # Arrange: exactly ten calls. Nine judged 60 s calls, judging from 0.04 to 0.30 (mean 0.10),
    # and one 120 s call never judged, which counts at that mean: 0.10 + 0.10 = 0.20, the 9th
    # cheapest. At the default 0.094, at nothing or at the dearest it would move the 90th.
    judges = [0.04, 0.05, 0.06, 0.07, 0.08, 0.09, 0.10, 0.11, 0.30]
    history = [
        *(PastCall(scenario="a", seconds=60, judge_usd=j) for j in judges),
        PastCall(scenario="a", seconds=120, judge_usd=None),
    ]

    # Act
    result = estimate(["a", "a"], history, P)

    # Assert: nearest rank on ten calls takes the 1st and the 9th cheapest.
    assert result.low_usd == pytest.approx(2 * _cost(60, 0.04))
    assert result.high_usd == pytest.approx(2 * _cost(120, 0.10))


def test_the_range_always_holds_the_expected_figure():
    # Arrange: nine short calls of a and one long call of b; b's own median prices it above the
    # 90th percentile of all ten.
    history = [*_calls("a", [10] * 9), *_calls("b", [170])]

    # Act
    result = estimate(["b"], history, P)

    # Assert
    assert result.low_usd <= result.expected_usd <= result.high_usd
    assert result.high_usd == pytest.approx(_cost(170, 0.1))
    assert "widened to hold the expected" in result.lines[1]


def test_a_range_that_prints_as_one_figure_reads_about():
    # Arrange
    history = _calls("a", [60] * 10)

    # Act
    result = estimate(["a"], history, P)

    # Assert
    assert result.lines[1].startswith("Likely about 0.15 USD: ")


def test_most_is_every_call_at_the_limit_with_the_dearest_judge():
    # Arrange
    history = _calls("a", [40], 0.12)

    # Act
    result = estimate(["a", "b"], history, P)

    # Assert
    assert result.most_usd == pytest.approx(2 * (180 / 60 * 0.05 + 0.18))
    assert worst_call_usd([], P) == pytest.approx(WORST_AT_DEFAULTS)


def test_most_takes_the_dearest_judge_seen_not_the_mean():
    # Arrange
    history = [*_calls("a", [40], 0.08), *_calls("a", [50], 0.12)]

    # Act
    result = estimate(["a", "b"], history, P)

    # Assert
    assert result.most_usd == pytest.approx(2 * (180 / 60 * 0.05 + 1.5 * 0.12))


def test_most_is_never_below_expected_when_earlier_calls_ran_past_the_limit():
    # Arrange
    history = _calls("a", [400, 420])

    # Act
    result = estimate(["a", "a"], history, P)

    # Assert
    assert result.most_usd == pytest.approx(result.expected_usd)
    assert result.most_usd > 2 * worst_call_usd(history, P)
    assert "ran past the 180 s limit" in result.lines[2]


def test_the_worst_judge_cost_is_one_and_a_half_times_the_dearest_judged_call():
    # Arrange: an unjudged call says nothing about judging.
    history = [*_calls("a", [40], 0.08), *_calls("b", [50], 0.12), *_calls("c", [60], None)]

    # Act / Assert
    assert worst_judge_usd(history, P) == pytest.approx(1.5 * 0.12)


def test_with_no_judged_call_the_worst_judge_cost_is_one_and_a_half_times_the_default():
    # Act / Assert
    assert worst_judge_usd([], P) == pytest.approx(1.5 * 0.094)
    assert worst_judge_usd(_calls("a", [60], None), P) == pytest.approx(1.5 * 0.094)


def test_the_worst_judge_cost_never_falls_below_a_call_judged_by_both_passes():
    # Arrange: six calls that passed and were judged once each, as on any good day since a
    # passing call stopped being judged twice. The next call may fail and be judged twice.
    cheap = _calls("a", [60] * 6, 0.012)

    # Act / Assert: the both-passes default is the floor, however cheap the history.
    assert worst_judge_usd(cheap, P) == pytest.approx(1.5 * 0.094)
    assert worst_judge_usd(_calls("a", [60], 0.02), P) == pytest.approx(1.5 * 0.094)
    assert worst_call_usd(cheap, P) == pytest.approx(WORST_AT_DEFAULTS)


def test_the_most_line_names_the_both_passes_floor_when_every_judged_call_was_cheaper():
    # Act
    said = estimate(["a"], _calls("a", [60] * 6, 0.012), P).lines

    # Assert
    most = next(line for line in said if line.startswith("Most "))
    assert "0.09 USD, a call judged by both passes, as none seen cost more" in most


def test_the_worst_call_is_the_limit_at_the_caller_price_plus_the_worst_judge_cost():
    # Arrange
    for history in ([], _calls("a", [60], 0.2), _calls("a", [60], None)):
        # Act / Assert
        expected = 180 / 60 * 0.05 + worst_judge_usd(history, P)
        assert worst_call_usd(history, P) == pytest.approx(expected)


def test_a_plan_is_cut_to_the_calls_whose_worst_case_fits_the_cap():
    # Act: the worst call is 0.15 + 0.141 = 0.291, so two fit in 0.60 and a third does not.
    kept, dropped = fit_to_cap(["a", "b", "c"], 0.60, [], P)

    # Assert
    assert kept == ["a", "b"]
    assert dropped == ["c"]


def test_a_cap_of_exactly_k_worst_cases_keeps_k_calls():
    # Arrange
    plan = ["a", "b", "c"]

    # Act / Assert: 0.873 is three worst calls of 0.291, which float sums put a hair above.
    assert fit_to_cap(plan, 2 * worst_call_usd([], P), [], P) == (["a", "b"], ["c"])
    assert fit_to_cap(plan, 0.873, [], P) == (plan, [])


def test_a_cap_below_one_call_keeps_nothing():
    # Act
    kept, dropped = fit_to_cap(["a", "b"], 0.20, [], P)

    # Assert
    assert kept == []
    assert dropped == ["a", "b"]


@pytest.mark.parametrize("cap", [0, -1, math.nan, math.inf])
def test_a_cap_that_is_not_an_amount_above_zero_is_refused(cap):
    # Act / Assert
    with pytest.raises(ValueError, match="amount above zero"):
        fit_to_cap(["a"], cap, [], P)


@pytest.mark.parametrize("plan", ["abc", ["a", 3], ["a", ""]])
def test_a_plan_that_is_not_a_list_of_scenario_ids_is_refused(plan):
    # Act / Assert: a bare string would otherwise count one call per character.
    with pytest.raises(ValueError, match="scenario ids"):
        estimate(plan, [], P)
    with pytest.raises(ValueError, match="scenario ids"):
        fit_to_cap(plan, 1.0, [], P)


def test_actual_is_seconds_at_the_price_plus_judging():
    # Arrange
    calls = [
        PastCall(scenario="a", seconds=120, judge_usd=0.1),
        PastCall(scenario="b", seconds=60, judge_usd=None),
    ]

    # Act
    spent = actual_usd(calls, P)

    # Assert
    assert spent == pytest.approx(120 / 60 * 0.05 + 0.1 + 60 / 60 * 0.05)


@pytest.mark.parametrize(
    ("today", "is_stale"),
    [
        (date(2026, 12, 4), False),
        (date(2027, 2, 1), False),
        (date(2027, 2, 2), True),
        (date(2027, 3, 1), True),
    ],
)
def test_a_price_file_older_than_its_limit_says_so(today, is_stale):
    # Act: 2027-02-01 is 60 days after 2026-12-03, the last day the prices count as fresh.
    _, line = prices(today)

    # Assert
    assert (line is not None) == is_stale
    assert line is None or "2026-12-03" in line


@pytest.mark.parametrize(
    "missing",
    ["callSecondsLimit", "defaults.judgeUsd", "defaults.judgeExpectedUsd", "asOf", "callerModel"],
)
def test_a_price_file_without_a_figure_the_model_reads_is_refused(missing, tmp_path, monkeypatch):
    # Arrange
    path = tmp_path / "voice_prices.json"
    path.write_text(json.dumps(_without({**P, "callerModel": "m"}, missing)), encoding="utf-8")
    monkeypatch.setattr(voice_cost, "PRICE_FILE", path)

    # Act / Assert
    with pytest.raises(ValueError, match=re.escape(missing)) as refused:
        prices(date(2026, 12, 3))
    assert str(path) in str(refused.value)


def test_the_estimate_says_how_each_number_was_reached():
    # Arrange
    history = [*_calls("a", [50, 55, 60, 65, 70, 75]), *_calls("b", [40, 45, 50, 55, 60, 65])]

    # Act
    fresh = estimate(["a", "b", "c"], [], P)
    known = estimate(["a", "b", "c"], history, P)

    # Assert
    assert len(fresh.lines) == len(known.lines) == 4
    assert fresh.lines[0].startswith(f"Expected {fresh.expected_usd:.2f} USD: 3 calls")
    assert "no earlier calls" in fresh.lines[0]
    assert "defaults (60 s a call, 0.05 USD judging, taking half the calls" in fresh.lines[0]
    assert "from 12 earlier calls of this project" in known.lines[0]
    assert "median call length" in known.lines[0]
    assert "mean judging cost of the 12 judged" in known.lines[0]
    assert "0.7 and 1.5 times" in fresh.lines[1]
    assert "10th and 90th percentile (nearest rank)" in known.lines[1]
    assert fresh.lines[2].startswith(f"Most {voice_cost.up_to_cent(fresh.most_usd)} USD, if no")
    for line in (fresh.lines[2], known.lines[2]):
        assert "if no call passes the 180 s limit (the run enforces it)" in line
        assert "judging a call costs no more than 1.5 times the dearest seen" in line
    assert "(0.09 USD, the default, as no call was judged yet)" in fresh.lines[2]
    assert "(0.10 USD)" in known.lines[2]
    assert fresh.lines[-1] == known.lines[-1] == "Prices as of 2026-12-03."
    assert not any("\N{EM DASH}" in line for line in (*fresh.lines, *known.lines))


def test_a_past_call_with_a_negative_figure_is_refused():
    # Act / Assert
    with pytest.raises(ValueError, match="seconds"):
        PastCall(scenario="a", seconds=-1, judge_usd=None)
    with pytest.raises(ValueError, match="judge"):
        PastCall(scenario="a", seconds=30, judge_usd=-0.01)


def test_the_price_file_holds_every_figure_the_model_reads():
    # Act
    data, _ = prices(date(2026, 12, 3))

    # Assert
    date.fromisoformat(data["asOf"])
    for figure in (
        data["callerUsdPerMinute"],
        data["defaults"]["callSeconds"],
        data["defaults"]["judgeUsd"],
        data["defaults"]["judgeExpectedUsd"],
        data["callSecondsLimit"],
        data["staleAfterDays"],
    ):
        assert isinstance(figure, int | float) and figure > 0
    # The caller model the caller price is for: a round dialling another is refused.
    assert data["callerModel"] == "gpt-live-1.1"


def test_an_empty_plan_costs_nothing():
    # Arrange
    history = _calls("a", [10 * k for k in range(1, 13)])

    # Act
    results = [estimate([], [], P), estimate([], history, P)]

    # Assert
    for result in results:
        assert result.calls == 0
        assert (result.expected_usd, result.low_usd, result.high_usd, result.most_usd) == (
            0.0,
            0.0,
            0.0,
            0.0,
        )


def test_a_cap_of_the_most_the_estimate_shows_covers_the_run():
    # Arrange: a worst case of 3.6918 USD; shown as 3.69, a cap of it kept 5 calls of 6
    history = _calls("a", [61.0, 75.0, 93.0], judge=0.3102)
    shown = estimate(["a"] * 6, history, P)

    # Act
    printed = float(re.search(r"Most (\d+\.\d\d) USD", shown.lines[2]).group(1))
    kept, dropped = voice_cost.fit_to_cap(["a"] * 6, printed, history, P)

    # Assert: rounded up, never down, so voice-test takes that cap whole
    assert printed >= shown.most_usd and printed - shown.most_usd < 0.01
    assert (len(kept), dropped) == (6, [])
    assert voice_cost.up_to_cent(2.0834) == "2.09" and voice_cost.up_to_cent(2.08) == "2.08"
