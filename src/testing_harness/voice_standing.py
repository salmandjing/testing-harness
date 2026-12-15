"""An AVA's voice result per version and test set, not per run: each scenario's latest verdict
across the Voice test records of the AVA's latest tested version and test set, in the same org.

A short rerun (one scenario, three calls) then adds to what earlier rounds found instead of
hiding it: a run that replays UAT-16 alone updates UAT-16 and leaves every other scenario's last
result as it was, with the round it came from. Records are taken in round order (a voice-judge
record of an old round stands after that round's own, never after a later round's); a scenario
keeps its latest decided verdict, a later undecided one never hiding an earlier fail.

The test set is named by its fingerprint (`testSet`, the golden file's hash, kept in each record
since 2026-12-15); a record from before that has none, and records with none count as one test
set. A change of version or test set starts a new result: the old verdicts were on something
else.

The customer report's SMS part merges SMS test records the same way (merged, with each
scenario's conversations in one run as its unit: customer_sms).

Pure: the project's records in, the merged view out."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from testing_harness.project import Project, Record
from testing_harness.voice_ids import VOICE_TEST_STAGE

NOT_RUN = "not run"


_DECIDED = frozenset({"pass", "fail"})


def _same(record: Record, last: Record) -> bool:
    held, latest = record.evidence, last.evidence
    return (
        record.org == last.org
        and held.get("version") == latest.get("version")
        and held.get("testSet") == latest.get("testSet")
    )


def _order(record: Record) -> tuple[int, int]:
    """Where a record stands: its round's number, then when it was appended. A voice-judge
    record of an old round comes after that round's own record, never after a later round."""
    held = str(record.evidence.get("round") or "")
    digits = "".join(ch for ch in held if ch.isdigit())
    return (int(digits) if digits else -1, record.seq)


def standing(project: Project, key: str) -> dict | None:
    """{"last": the latest record (by round), "version", "testSet", "scenarios": [(scenario, its
    record)], "runs": the records a verdict comes from, in order}; None with no Voice test
    record. A scenario keeps its latest decided verdict (pass or fail): a later run that left it
    undecided (incomplete, not judged) replaces only an undecided one, and one that did not play
    it (not run) replaces nothing."""
    found = [r for r in project.records if r.stage == VOICE_TEST_STAGE and r.ava == key]
    return merged(found, lambda record: record.evidence.get("scenarios") or [])


def merged(found: Sequence[Record], units: Callable[[Record], Sequence[Mapping]]) -> dict | None:
    """standing's view over `found`, one kind of test record, each read as its scenario units
    ({"id", "status", ...}: `units`); None when `found` is empty."""
    if not found:
        return None
    ordered = sorted(found, key=_order)
    last = ordered[-1]
    order: list[str] = []
    latest: dict[str, tuple[dict, Record]] = {}
    for record in (r for r in ordered if _same(r, last)):
        for scenario in units(record):
            if not isinstance(scenario, Mapping) or not scenario.get("id"):
                continue
            sid = str(scenario["id"])
            if sid not in latest:
                order.append(sid)
            if _replaces(scenario, latest.get(sid)):
                latest[sid] = (dict(scenario), record)
    held = [latest[sid] for sid in order]
    runs = sorted({id(r): r for _, r in held}.values(), key=_order)
    return {
        "last": last,
        "version": last.evidence.get("version"),
        "testSet": last.evidence.get("testSet"),
        "scenarios": held,
        "runs": runs,
    }


def _replaces(scenario: Mapping, held: tuple[dict, Record] | None) -> bool:
    if held is None:
        return True
    status, before = scenario.get("status"), held[0].get("status")
    if status == NOT_RUN:
        return False
    return status in _DECIDED or before not in _DECIDED


def span_note(runs: list, days: list[str], run: int, of: int) -> str | None:
    """One line saying the result spans several test runs (on `days`, in order), and how much of
    the test set it covers; None for a result from one run that played every scenario."""
    if not runs or (len(runs) == 1 and run == of):
        return None
    when = list(dict.fromkeys(d for d in days if d))
    on = (
        f" ({', '.join(when[:-1])} and {when[-1]})"
        if len(when) > 1
        else (f" ({when[0]})" if when else "")
    )
    many = f"{len(runs)} test runs" if len(runs) > 1 else "one test run"
    return (
        f"Each scenario's latest result on this version, from {many}{on}: "
        f"{run} of {of} scenarios have one."
    )
