"""What voice tests have cost so far: from a project's Voice test records, the spend in all and
in the current calendar month, with the runs and the calls placed. Pure: it reads records and
nothing else, and reaches no org and no OpenAI. Not to be confused with voice_spend, the paid
part of one run.

- The figure is each record's `cost.actualUsd`: call seconds and token counts at list prices, each
  run rounded up to the cent when it was recorded. It is not the provider's bill, and every
  sentence here says so.
- Only Voice test records count (a setup or a cleanup places no call). A record with no usable
  figure is counted as a run with no recorded cost and named as such, never taken as zero. A
  judging-only record (voice-judge, `judgingOnly`) is a run that placed no call: its figure is its
  own judging, and the round's calls count once, in the record of the run that placed them.
- A run counts in the month of the local day it was recorded (days.local_day); "now" is a
  parameter, so the month is the caller's.
- Nothing is rounded here but in the sentences, to cents.
- Advisory only: the voice commands print it, and nothing else reads it."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from testing_harness.days import local_day
from testing_harness.line_parts import usd, whole
from testing_harness.project import Project, Record
from testing_harness.voice_ids import VOICE_TEST_STAGE

UNKNOWN = "unknown"  # who ran a test whose record names nobody
NOT_THE_BILL = "Computed at list prices, not the bill."
_HEAD = "Spent on voice tests in this project so far"
_SCOPE = " (every AVA and org)"


# No voice run costs this much: a larger figure in a record is not a cost (and summing several
# such could overflow), so it is counted as a run with no recorded cost.
BELIEVABLE_USD = 1_000_000.0


@dataclass(frozen=True)
class Run:
    """One Voice test record as the totals read it: who ran it, the local day it was recorded,
    its figure (None when it has no usable one), the calls it placed, and its AVA and org."""

    who: str
    day: str
    usd: float | None
    calls: int
    ava: str | None
    org: str | None


@dataclass(frozen=True)
class Tally:
    """Runs added up: the money of those with a figure, every run, the calls placed, and how many
    runs have no recorded cost."""

    usd: float = 0.0
    runs: int = 0
    calls: int = 0
    unpriced: int = 0


@dataclass(frozen=True)
class Spent:
    """The project's spend so far and in `month` (YYYY-MM)."""

    month: str
    so_far: Tally
    this_month: Tally


# --- the records --------------------------------------------------------------------------------


def runs(project: Project) -> tuple[Run, ...]:
    """Each Voice test record of the project, in the file's order."""
    return tuple(_run(r) for r in project.records if r.stage == VOICE_TEST_STAGE)


def _run(record: Record) -> Run:
    evidence = record.evidence if isinstance(record.evidence, dict) else {}
    cost, calls = evidence.get("cost"), evidence.get("calls")
    figure = usd(cost.get("actualUsd")) if isinstance(cost, dict) else None
    if figure is not None and figure > BELIEVABLE_USD:
        figure = None  # a hand-edited or corrupt figure: named as unpriced, never summed
    placed = whole(calls.get("placed")) if isinstance(calls, dict) else None
    if evidence.get("judgingOnly"):
        placed = 0  # voice-judge: the round's calls are the earlier run's, counted there
    return Run(_who(record), local_day(record.at), figure, placed or 0, record.ava, record.org)


def _who(record: Record) -> str:
    """The record's actor by name, else UNKNOWN."""
    return record.actor.name if record.actor is not None else UNKNOWN


# --- the totals ---------------------------------------------------------------------------------


def tally(found: Sequence[Run]) -> Tally:
    """The runs added up; money with fsum, unrounded."""
    priced = [run.usd for run in found if run.usd is not None]
    calls = sum(run.calls for run in found)
    return Tally(math.fsum(priced), len(found), calls, len(found) - len(priced))


def spent(found: Sequence[Run], today: date) -> Spent:
    """The runs' spend so far and in today's calendar month."""
    month = today.isoformat()[:7]
    return Spent(month, tally(found), tally(_in(found, month)))


def _in(found: Sequence[Run], month: str) -> list[Run]:
    return [run for run in found if run.day[:7] == month]


# --- the sentences ------------------------------------------------------------------------------


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def amount(held: Tally) -> str:
    """'2.43 USD in 3 runs (22 calls)', naming the runs with no recorded cost; 'none' when there
    is no run."""
    if not held.runs:
        return "none"
    counted = f"{_count(held.runs, 'run')} ({_count(held.calls, 'call')})"
    if held.unpriced == held.runs:
        return f"{counted} with no recorded cost"
    said = f"{held.usd:.2f} USD in {counted}"
    unpriced = _count(held.unpriced, "run")
    return f"{said}, {unpriced} with no recorded cost among them" if held.unpriced else said


def _month(held: Tally) -> str:
    if not held.runs:
        return "none this month"
    unpriced = f"{_count(held.unpriced, 'run')} with no recorded cost"
    if held.unpriced == held.runs:
        return f"{unpriced} this month"
    said = f"{held.usd:.2f} USD this month"
    return f"{said} ({unpriced})" if held.unpriced else said


def _sentence(so_far: Tally, this_month: Tally) -> str:
    return f"{amount(so_far)}; {_month(this_month)}. {NOT_THE_BILL}"


def project_line(project: Project, today: date, *, ava: str, org: str) -> str:
    """The project's spend in one line, for voice-estimate and voice-test: every AVA and org of
    the project, which it says when more than this AVA in this org could count."""
    found = runs(project)
    if not found:
        return f"{_HEAD}: nothing yet."
    wider = len(project.avas) > 1 or any((run.ava, run.org) != (ava, org) for run in found)
    total = spent(found, today)
    return f"{_HEAD}{_SCOPE if wider else ''}: {_sentence(total.so_far, total.this_month)}"
