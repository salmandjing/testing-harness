"""What a voice test run costs: OpenAI bills the caller per second of call and the judge per
token, so before any run you see an estimate and agree a dollar cap. The estimate learns from the
project's own earlier calls: a call lasts as long as the scenario's earlier calls did (the median),
else as long as the project's calls did, else the default; judging costs the mean of earlier judged
calls, else the expected default (a call that passes is judged once, one that fails twice, so it
takes half the calls to need both passes; the worst case keeps the both-passes default). It gives an
expected figure, a likely range that holds it and the most a run should cost, and says how it
reached each.

Prices and defaults live in voice_prices.json beside this module, with the date they were checked;
prices() reads it and says when it is stale. Everything else is pure: no org, no network, no
printing. Money is never rounded here; only the sentences in Estimate.lines round, to cents."""

from __future__ import annotations

import json
import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

PRICE_FILE = Path(__file__).with_name("voice_prices.json")
# Every figure the model reads from the price file, as a path of keys into it.
PRICE_KEYS = (
    ("asOf",),
    ("callerModel",),
    ("callerUsdPerMinute",),
    ("defaults", "callSeconds"),
    ("defaults", "judgeUsd"),
    ("defaults", "judgeExpectedUsd"),
    ("callSecondsLimit",),
    ("staleAfterDays",),
)
# Below this many earlier calls the likely range is a factor of the expected, not percentiles.
PERCENTILE_MIN_CALLS = 10
LOW_PERCENTILE, HIGH_PERCENTILE = 10, 90
LOW_FACTOR, HIGH_FACTOR = 0.7, 1.5
# The worst case judges a call at this many times the dearest judge cost seen.
JUDGE_HEADROOM = 1.5
# So a cap typed as exactly k worst cases keeps k calls, whatever float sums make of it.
CAP_TOLERANCE_USD = 1e-9


def _figure(value: float | None, name: str) -> None:
    """Refuse a figure that would silently give nonsense: below zero, not a number or infinite."""
    if value is not None and not (math.isfinite(value) and value >= 0):
        raise ValueError(f"a past voice call's {name} must be zero or more, got {value!r}")


@dataclass(frozen=True)
class PastCall:
    """One voice call already made: its scenario's id, the call seconds billed, and what judging
    it cost (None when the call was never judged)."""

    scenario: str
    seconds: float
    judge_usd: float | None

    def __post_init__(self) -> None:
        _figure(self.seconds, "seconds")
        _figure(self.judge_usd, "judge cost")


@dataclass(frozen=True)
class Estimate:
    """What a planned run should cost, in USD, and one sentence per number on how it was reached
    (`lines`, for printing). The likely range always holds the expected figure. `most_usd` is
    never below it and assumes no call passes the call limit (the run enforces it) and no call's
    judging costs more than 1.5 times the dearest seen: judging has no hard limit, so this is a
    worst case under that assumption, and the run's dollar cap, enforced elsewhere, is the real
    ceiling."""

    calls: int
    expected_usd: float
    low_usd: float
    high_usd: float
    most_usd: float
    lines: tuple[str, ...]


def _require_keys(data: object) -> None:
    """Refuse a price file that lacks a figure the model reads, naming the key and the file."""
    for path in PRICE_KEYS:
        held = data
        for key in path:
            if not isinstance(held, dict) or key not in held:
                dotted = ".".join(path)
                raise ValueError(f"{PRICE_FILE} has no {dotted}, which the voice cost model reads")
            held = held[key]


def prices(today: date) -> tuple[dict, str | None]:
    """The price file, and a line to print when it is older than staleAfterDays, else None."""
    data = json.loads(PRICE_FILE.read_text(encoding="utf-8"))
    _require_keys(data)
    checked = date.fromisoformat(data["asOf"])
    if (today - checked).days <= data["staleAfterDays"]:
        return data, None
    return data, (
        f"Prices are as of {checked.isoformat()}, more than {data['staleAfterDays']} days ago: "
        f"the estimate may be off until {PRICE_FILE.name} is checked."
    )


def _checked_plan(plan: Sequence[str]) -> None:
    """Refuse a plan that is not a list or tuple of non-empty scenario ids: a bare string would
    count one call per character."""
    if not isinstance(plan, list | tuple):
        raise ValueError(f"a voice plan is a list of scenario ids, got {plan!r}")
    wrong = [s for s in plan if not isinstance(s, str) or not s]
    if wrong:
        raise ValueError(f"a voice plan holds non-empty scenario ids only, got {wrong[0]!r}")


def _caller_usd(seconds: float, prices: dict) -> float:
    return seconds / 60 * prices["callerUsdPerMinute"]


def call_seconds(scenario: str, history: Sequence[PastCall], prices: dict) -> float:
    """Median of the scenario's past calls; else median of all past calls; else the default."""
    own = [c.seconds for c in history if c.scenario == scenario]
    every = own or [c.seconds for c in history]
    return float(statistics.median(every)) if every else float(prices["defaults"]["callSeconds"])


def _judged(history: Sequence[PastCall]) -> list[float]:
    return [c.judge_usd for c in history if c.judge_usd is not None]


def judge_usd(history: Sequence[PastCall], prices: dict) -> float:
    """Mean of past judged calls; else the expected default (half the calls judged twice)."""
    judged = _judged(history)
    return statistics.fmean(judged) if judged else float(prices["defaults"]["judgeExpectedUsd"])


def worst_judge_usd(history: Sequence[PastCall], prices: dict) -> float:
    """1.5 times the dearest judge cost seen, and never less than 1.5 times the default, a call
    judged by both passes: a call that passes is judged once and cheaply, so a history of passes
    alone says nothing about the next call, which may fail and be judged twice. Judging has no
    hard limit, so this is a worst case only under the assumption that no call's judging costs
    more: voice_test admits each batch of judging on it."""
    dearest = max([*_judged(history), float(prices["defaults"]["judgeUsd"])])
    return JUDGE_HEADROOM * dearest


def worst_call_usd(history: Sequence[PastCall], prices: dict) -> float:
    """callSecondsLimit at the caller price, plus the worst judge cost (worst_judge_usd). The run
    enforces the call limit, but judging has no hard limit, so this is a worst case only under the
    assumption that no call's judging costs more; the run's dollar cap, enforced elsewhere, is the
    real ceiling."""
    return _caller_usd(prices["callSecondsLimit"], prices) + worst_judge_usd(history, prices)


def _nearest_rank(ordered: Sequence[float], percentile: int) -> float:
    """The nearest-rank percentile of sorted values: the value at rank ceil(p / 100 * n), counted
    from 1, in integers so 10% of 30 is rank 3 and not 4."""
    rank = max(1, (percentile * len(ordered) + 99) // 100)
    return ordered[rank - 1]


def _percentiles(calls: int, history: Sequence[PastCall], prices: dict) -> tuple[float, float]:
    """The 10th and 90th nearest-rank percentile of what each earlier call cost (an unjudged one
    at the mean judge cost), times the planned calls."""
    judge = judge_usd(history, prices)
    costs = sorted(
        _caller_usd(c.seconds, prices) + (judge if c.judge_usd is None else c.judge_usd)
        for c in history
    )
    low, high = (_nearest_rank(costs, p) for p in (LOW_PERCENTILE, HIGH_PERCENTILE))
    return calls * low, calls * high


def _likely(
    calls: int, expected: float, history: Sequence[PastCall], prices: dict
) -> tuple[float, float, str]:
    """(low, high, sentence): percentiles from ten earlier calls, else 0.7 and 1.5 times the
    expected; widened when needed so the range holds the expected figure."""
    if len(history) < PERCENTILE_MIN_CALLS:
        raw = (LOW_FACTOR * expected, HIGH_FACTOR * expected)
        why = (
            f"{LOW_FACTOR} and {HIGH_FACTOR} times the expected, with fewer than ten earlier calls"
        )
    else:
        raw = _percentiles(calls, history, prices)
        why = (
            f"the {LOW_PERCENTILE}th and {HIGH_PERCENTILE}th percentile (nearest rank) of what "
            f"each of {_count(len(history), 'earlier call')} cost, times {_count(calls, 'call')}"
        )
    low, high = min(raw[0], expected), max(raw[1], expected)
    if (low, high) != raw:
        why += ", widened to hold the expected"
    shown = f"about {low:.2f}" if f"{low:.2f}" == f"{high:.2f}" else f"{low:.2f} to {high:.2f}"
    return low, high, f"Likely {shown} USD: {why}."


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _expected_line(calls: int, expected: float, history: Sequence[PastCall], prices: dict) -> str:
    head = f"Expected {expected:.2f} USD: {_count(calls, 'call')}"
    defaults = prices["defaults"]
    if not history:
        return (
            f"{head}, no earlier calls: the defaults ({defaults['callSeconds']:.0f} s a call, "
            f"{defaults['judgeExpectedUsd']:.2f} USD judging, taking half the calls to need "
            "the second judging pass)."
        )
    judged = len(_judged(history))
    judging = (
        f"mean judging cost of the {judged} judged"
        if judged
        else f"judging at the default {defaults['judgeExpectedUsd']:.2f} USD as none was judged"
    )
    return (
        f"{head}, from {_count(len(history), 'earlier call')} of this project "
        f"(median call length, {judging})."
    )


def up_to_cent(usd: float) -> str:
    """An amount rounded up to the cent, as every worst case is printed (voice-estimate, voice-test,
    voice-judge): a cap of the figure shown always covers it."""
    return f"{math.ceil(usd * 100 - 1e-9) / 100:.2f}"


def _most_line(most: float, at_limit: float, history: Sequence[PastCall], prices: dict) -> str:
    limit = f"{prices['callSecondsLimit']:.0f} s limit"
    if most > at_limit:
        return (
            f"Most {up_to_cent(most)} USD, the expected figure, as earlier calls ran past the "
            f"{limit}."
        )
    return (
        f"Most {up_to_cent(most)} USD, if no call passes the {limit} (the run enforces it) and "
        f"judging a call costs no more than {JUDGE_HEADROOM} times the dearest seen "
        f"({_dearest(history, prices)})."
    )


def _dearest(history: Sequence[PastCall], prices: dict) -> str:
    """The judge cost the worst case is taken from (worst_judge_usd), and why that one."""
    judged, floor = _judged(history), float(prices["defaults"]["judgeUsd"])
    if not judged:
        return f"{floor:.2f} USD, the default, as no call was judged yet"
    if max(judged) < floor:
        return f"{floor:.2f} USD, a call judged by both passes, as none seen cost more"
    return f"{max(judged):.2f} USD"


def estimate(plan: Sequence[str], history: Sequence[PastCall], prices: dict) -> Estimate:
    """`plan` is one scenario id per planned call. Expected sums each call's seconds at the caller
    price plus the judge cost; the likely range is the 10th and 90th nearest-rank percentile of
    earlier calls' cost times the planned calls (0.7 and 1.5 times expected under ten earlier
    calls), widened to hold the expected; most is every call at its worst case, never below the
    expected."""
    _checked_plan(plan)
    calls = len(plan)
    judge = judge_usd(history, prices)
    expected = math.fsum(
        _caller_usd(call_seconds(s, history, prices), prices) + judge for s in plan
    )
    low, high, likely_line = _likely(calls, expected, history, prices)
    at_limit = calls * worst_call_usd(history, prices)
    most = max(at_limit, expected)
    lines = (
        _expected_line(calls, expected, history, prices),
        likely_line,
        _most_line(most, at_limit, history, prices),
        f"Prices as of {prices['asOf']}.",
    )
    return Estimate(calls, expected, low, high, most, lines)


def fit_to_cap(
    plan: Sequence[str], cap_usd: float, history: Sequence[PastCall], prices: dict
) -> tuple[list[str], list[str]]:
    """(kept, dropped): calls kept in order while their summed worst case fits the cap (within a
    billionth of a dollar, so a cap of exactly k worst cases keeps k). Once one does not fit, it
    and every call after it is dropped: all calls share one worst case, so no later call could
    fit."""
    _checked_plan(plan)
    is_number = isinstance(cap_usd, int | float) and not isinstance(cap_usd, bool)
    if not (is_number and math.isfinite(cap_usd) and cap_usd > 0):
        raise ValueError(f"the cap must be an amount above zero, got {cap_usd!r}")
    worst = worst_call_usd(history, prices)
    kept, summed = 0, 0.0
    for _ in plan:
        if summed + worst > cap_usd + CAP_TOLERANCE_USD:
            break
        summed += worst
        kept += 1
    return list(plan[:kept]), list(plan[kept:])


def actual_usd(calls: Sequence[PastCall], prices: dict) -> float:
    """Call seconds at the caller price plus the judge costs; an unjudged call counts its call
    seconds only."""
    return math.fsum(
        _caller_usd(c.seconds, prices) + (c.judge_usd if c.judge_usd is not None else 0.0)
        for c in calls
    )
