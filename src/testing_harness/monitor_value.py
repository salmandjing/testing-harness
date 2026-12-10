"""Value: two figures you record (`facts`). From the cost of a call a person handles and the cost
of a call the AVA handles, for a window's calls: saved = the calls the AVA finished at a person's
cost, less every call at an AVA's, and what each 1 spent on the AVA would have cost with a
person. Only the finished calls count as saved: a hang-up saved nothing that can be shown. It is
an estimate, worked in exact decimals rounded once, half up, and only from RATE_MIN_CALLS calls:
under it, how many calls it has of the 20 it needs. No currency is said unless one is recorded; a
figure that is missing is named with the command that records it; a figure no estimate can use is
said so, never echoed, never raised."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal

from testing_harness.monitor_status import RATE_MIN_CALLS
from testing_harness.project import COST_AMOUNT, COST_CURRENCY, COST_FACTS, CURRENCY

PERSON, AVA = COST_FACTS
CENTS, TENTHS = Decimal("0.01"), Decimal("0.1")
UNUSABLE = "the cost figures cannot be used"
# the `facts` option that records each figure
FACT_OPTIONS = {PERSON: "--cost-per-person-call", AVA: "--cost-per-ava-call"}


def value(kpis: Mapping, account: Mapping[str, str]) -> dict:
    """The value of a window's calls (`kpis`, monitor_analytics.kpis) from the project's cost
    facts (`account`): the figures, the finished calls and every call, `saved` (cents, its sign
    kept) and `perUnit` (tenths, None when the AVA's calls cost nothing), as exact decimal text,
    with the formula said in numbers, or in plain words when the AVA's calls cost more than they
    saved. With a figure missing: which, and how to record it; one that cannot be used:
    `unusable`; under RATE_MIN_CALLS calls: `tooFew`, and no estimate."""
    missing = [key for key in COST_FACTS if account.get(key) is None]
    if missing:
        return {"missing": missing, "how": _how(missing)}
    bad = [key for key in (*COST_FACTS, COST_CURRENCY) if not _usable(key, account.get(key))]
    if bad:
        return _unusable(bad)
    figures = {
        "personCost": account[PERSON],
        "avaCost": account[AVA],
        "currency": account.get(COST_CURRENCY) or None,
    }
    calls = kpis["calls"]
    if calls < RATE_MIN_CALLS:
        said = f"too few calls for an estimate ({calls} of {RATE_MIN_CALLS})"
        few = {"calls": calls, "of": RATE_MIN_CALLS}
        return {**figures, "calls": calls, "tooFew": few, "said": said}
    try:
        out = {**figures, **_worked(kpis["finished"]["count"], calls, account)}
    except ArithmeticError:  # a figure the exact decimals cannot hold: said, never a crash
        return _unusable([])
    return {**out, "formula": _formula(out)}


def _worked(finished: int, calls: int, account: Mapping[str, str]) -> dict:
    """The estimate in exact decimals, rounded once, half up: ArithmeticError when they cannot
    hold it."""
    worth = finished * Decimal(account[PERSON])
    spent = calls * Decimal(account[AVA])
    saved = (worth - spent).quantize(CENTS, rounding=ROUND_HALF_UP)
    per = (worth / spent).quantize(TENTHS, rounding=ROUND_HALF_UP) if spent else None
    return {
        "finished": finished,
        "calls": calls,
        "saved": str(saved),
        "perUnit": None if per is None else str(per),
    }


def _usable(key: str, text: object) -> bool:
    """Whether a recorded fact is one the estimate can use, by the rule it was recorded under
    (project: a figure of at most 9 digits before the point and 4 after, a currency code): a file
    edited by hand is not trusted. A currency not recorded is usable (none is said)."""
    if key == COST_CURRENCY:
        return text is None or (isinstance(text, str) and bool(CURRENCY.fullmatch(text)))
    return isinstance(text, str) and bool(COST_AMOUNT.fullmatch(text))


def _unusable(keys: list[str]) -> dict:
    """The estimate refused: which facts cannot be used (none named when the arithmetic itself
    failed) and how to record them again. The facts' text is never repeated."""
    out = {"unusable": keys, "said": UNUSABLE}
    figures = [key for key in keys if key in COST_FACTS]
    return {**out, "how": _how(figures)} if figures else out


def _how(keys: list[str]) -> str:
    return "facts " + " ".join(f"{FACT_OPTIONS[key]} <number>" for key in keys)


def _formula(out: Mapping) -> str:
    """The sentence with the numbers in it, each amount followed by the currency when one is
    recorded, never a sign. When the AVA's calls cost more than the calls it finished would have
    cost a person, it says so in plain words, never "Saved = -3.60"."""
    cur = f" {out['currency']}" if out["currency"] else ""
    finished, every = _calls(out["finished"]), _calls(out["calls"])
    if out["saved"].startswith("-"):
        said = (
            f"The AVA's calls cost {out['saved'][1:]}{cur} more than the calls it finished would "
            f"have cost a person ({every} x {out['avaCost']}{cur} an AVA's call, against "
            f"{finished} the AVA finished x {out['personCost']}{cur} a person's call)."
        )
    else:
        said = (
            f"Saved = {finished} the AVA finished x {out['personCost']}{cur} a person's call - "
            f"{every} x {out['avaCost']}{cur} an AVA's call = {out['saved']}{cur}."
        )
    if out["perUnit"] is None:
        return said
    return (
        f"{said} For each 1{cur} spent on the AVA, the calls it finished would have cost "
        f"{out['perUnit']}{cur} with a person."
    )


def _calls(n: int) -> str:
    return f"{n} call" if n == 1 else f"{n} calls"
