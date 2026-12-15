"""Every snapshot counted twice. `monitor`, each `monitor --watch` round and the page's Refresh
hand their snapshot here once its alerts are judged and before it is written: the second count
(monitor_recount, which shares no code with the first) goes under its `recount` key, and the
command prints one line on it. A count that differs is said, never hidden, and changes no reading
or status word: like the rest of the Monitor it is advisory."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from testing_harness import monitor_calls
from testing_harness.monitor import FILE
from testing_harness.monitor_live import PRODUCTION, TEST_LINE
from testing_harness.monitor_recount import RULES, recount

NAMED = 2  # the numbers that differ the printed line names; it counts them all
SHORT = 60  # a value longer than this is cut on the printed line (monitor.json keeps it whole)


def counted(folder: Path, snap: Mapping, own: frozenset[str] = frozenset()) -> dict:
    """The snapshot with its second count beside it, from the lane's kept calls and from the
    snapshot monitor.json still holds (called before the new one is written over it, inside the
    snapshot's lock: the `previous` the first count took its changes from). `own` are the
    conversation ids of the tool's own test traffic (monitor_own.own_ids), left out of both
    counts. A snapshot of no lane these rules count carries none: never one left from before, so
    the page says it was not counted twice."""
    if snap.get("lane") not in (TEST_LINE, PRODUCTION) or snap.get("rules") != RULES:
        return {key: value for key, value in snap.items() if key != "recount"}
    kept, before = monitor_calls.read(folder), _before(folder)
    return {**snap, "recount": recount(snap, kept, before, own)}


def _before(folder: Path) -> object:
    """monitor.json as it is, read as JSON and nothing more: the second count judges for itself
    whether it is a snapshot it can compare with. None when there is none or it does not read."""
    try:
        return json.loads((folder / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def line(snap: Mapping) -> str | None:
    """The command's line on the second count: how many numbers agree, or that it differs, on how
    many, naming the first two with both values. None when the snapshot has no second count."""
    told = snap.get("recount")
    if not isinstance(told, Mapping):
        return None
    differs = [d for d in told.get("differs") or [] if isinstance(d, Mapping)]
    if not differs:
        return f"  counted twice: {told.get('agreed')} numbers agree"
    n = len(differs)
    named = "; ".join(_said(d) for d in differs[:NAMED])
    return f"  SECOND COUNT DIFFERS on {n} number{'' if n == 1 else 's'}: {named}"


def _said(row: Mapping) -> str:
    page, mine = _short(row.get("page")), _short(row.get("recount"))
    return f"{row.get('where')} (page {page}, second count {mine})"


def _short(value: object) -> str:
    said = value if isinstance(value, str) else json.dumps(value)
    return said if len(said) <= SHORT else f"{said[: SHORT - 3]}..."
