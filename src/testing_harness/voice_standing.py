"""An AVA's voice result per version and test set, not per run: each scenario's latest verdict
across the Voice test records of the AVA's latest tested version and test set, in the same org.

A short rerun (one scenario, three calls) then adds to what earlier rounds found instead of
hiding it: a run that replays UAT-16 alone updates UAT-16 and leaves every other scenario's last
result as it was, with the round it came from. A scenario a later run did not play keeps the
verdict it last had; a voice-judge record of a round supersedes that round's earlier record.

The test set is named by its fingerprint (`testSet`, the golden file's hash, kept in each record
since 2026-12-15); a record from before that has none, and records with none count as one test
set. A change of version or test set starts a new result: the old verdicts were on something
else.

Pure: the project's records in, the merged view out."""

from __future__ import annotations

from collections.abc import Mapping

from testing_harness.project import Project, Record
from testing_harness.voice_ids import VOICE_TEST_STAGE

NOT_RUN = "not run"


def _same(record: Record, last: Record) -> bool:
    held, latest = record.evidence, last.evidence
    return (
        record.org == last.org
        and held.get("version") == latest.get("version")
        and held.get("testSet") == latest.get("testSet")
    )


def standing(project: Project, key: str) -> dict | None:
    """{"last": the latest record, "version", "testSet", "scenarios": [(scenario, its record)],
    "runs": the records a verdict comes from, in order}; None with no Voice test record."""
    found = [r for r in project.records if r.stage == VOICE_TEST_STAGE and r.ava == key]
    if not found:
        return None
    last = found[-1]
    order: list[str] = []
    latest: dict[str, tuple[dict, Record]] = {}
    for record in (r for r in found if _same(r, last)):
        for scenario in record.evidence.get("scenarios") or []:
            if not isinstance(scenario, Mapping) or not scenario.get("id"):
                continue
            sid = str(scenario["id"])
            if sid not in latest:
                order.append(sid)
            if scenario.get("status") != NOT_RUN or sid not in latest:
                latest[sid] = (dict(scenario), record)
    merged = [latest[sid] for sid in order]
    runs = list({id(r): r for _, r in merged}.values())
    return {
        "last": last,
        "version": last.evidence.get("version"),
        "testSet": last.evidence.get("testSet"),
        "scenarios": merged,
        "runs": runs,
    }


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
