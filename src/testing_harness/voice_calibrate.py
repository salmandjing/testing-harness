"""A calibration set for the voice judge: recorded calls whose right answers are known, judged
again (judge only: no call is placed, nothing is written to the org) and compared with those
answers. Run it on every change to the judge's prompts, the scenarios' wording or the models: the
agreement says whether the change made the judging better or worse.

The set is `calibration/<ava>.json` in the project folder, which git ignores with the project:

    {"calls": [
      {"round": "R02", "slot": "UAT-15-A1", "expect": "pass"},
      {"round": "R01", "slot": "UAT-901-A1", "expect": "fail", "assertions": {"A1": "fail"},
       "note": "the tool got a misheard last name"},
      {"round": "R01", "slot": "UAT-902-A1", "expect": null}
    ]}

`expect` is the call's right result, pass or fail (null leaves the call unlabelled: judged and
shown, never counted); `assertions` the right verdict of named assertions, pass or fail.

A run copies the AVA's voice folder to `<ava>-calibration` beside it: its config.json, the suite
written now from the golden test set (a change of wording is what is judged) and each named
round's files, the named calls' judge files and each round's scorecard left out. It reads each
named call's record in Genesys where the round has none (read only, voice_record), judges the
named calls under the cap, scores them (judge-lint and score, never round-persist, which writes to
the org: voice_spend.judge_only), and compares each labelled call with its right answers. The
project's own rounds are never touched. The copy is made anew on each run, and each run's result is
kept as calibration/<ava>-<stamp>.json."""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from testing_harness import (
    voice_cli,
    voice_cost,
    voice_judge,
    voice_plan,
    voice_record,
    voice_results,
    voice_rounds,
    voice_spend,
    voice_test,
)
from testing_harness.project import Project
from testing_harness.session import Session
from testing_harness.voice_cli import VoiceRunner
from testing_harness.voice_progress import QUIET, Teller

FOLDER = "calibration"
SUFFIX = "-calibration"
_ROUND = re.compile(r"R\d{2,4}")
_SLOT = re.compile(r"UAT-\d{2,3}-A\d{1,2}")
_AID = re.compile(r"A\d{1,3}")
VERDICTS = ("pass", "fail")
NOT_JUDGED = "not judged"
_LEFT_OUT = ("scorecard.json", "scorecard.md")


@dataclass(frozen=True)
class Label:
    """One call of the set: where it is, its right result (None: unlabelled), the right verdict
    of named assertions, and a note."""

    round: str
    slot: str
    expect: str | None
    assertions: dict[str, str] = field(default_factory=dict)
    note: str = ""


def path(project_dir: Path, ava: str) -> Path:
    return project_dir / FOLDER / f"{ava}.json"


def load(file: Path) -> list[Label]:
    """The set's calls, each checked; refused (ValueError) naming what is wrong."""
    try:
        held = json.loads(file.read_text("utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(
            f"no calibration set at {file}: write one (voice_calibrate says how)"
        ) from exc
    calls = held.get("calls") if isinstance(held, dict) else None
    if not isinstance(calls, list) or not calls:
        raise ValueError(f'{file}: a calibration set is {{"calls": [...]}} with one call or more')
    return [_label(file, n, call) for n, call in enumerate(calls, 1)]


def _label(file: Path, n: int, call: object) -> Label:
    where = f"{file.name}, call {n}"
    if not isinstance(call, dict):
        raise ValueError(f"{where}: each call is an object")
    rid, slot, expect = call.get("round"), call.get("slot"), call.get("expect")
    if not isinstance(rid, str) or not _ROUND.fullmatch(rid):
        raise ValueError(f"{where}: round is a round id such as R01, not {rid!r}")
    if not isinstance(slot, str) or not _SLOT.fullmatch(slot):
        raise ValueError(f"{where}: slot is a call such as UAT-01-A1, not {slot!r}")
    if expect is not None and expect not in VERDICTS:
        raise ValueError(f"{where}: expect is pass, fail or null, not {expect!r}")
    named = call.get("assertions") or {}
    bad = (
        {k: v for k, v in named.items() if not _AID.fullmatch(str(k)) or v not in VERDICTS}
        if isinstance(named, dict)
        else named
    )
    if bad:
        raise ValueError(f"{where}: assertions maps an id (A1) to pass or fail, not {bad!r}")
    return Label(rid, slot, expect, dict(named), str(call.get("note") or ""))


# --- the copy -----------------------------------------------------------------------------------


def _copy(source: Path, copy: Path, labels: Sequence[Label]) -> None:
    """A fresh copy of the voice folder: config.json and each named round, the named calls'
    judge files and each round's scorecard left out; the suite is written after."""
    named: dict[str, set[str]] = {}
    for label in labels:
        named.setdefault(label.round, set()).add(label.slot)
    for rid, slots in named.items():
        held = source / voice_plan.ROUNDS / rid
        if not held.is_dir():
            raise ValueError(f"the calibration set names round {rid}, which is not on file")
        for slot in slots:
            if not (held / voice_rounds.CALLS / f"{slot}.json").is_file():
                raise ValueError(f"the calibration set names {rid} {slot}, which was not placed")
    if copy.exists():
        shutil.rmtree(copy)
    copy.mkdir(parents=True)
    if (source / "config.json").is_file():
        shutil.copy2(source / "config.json", copy / "config.json")
    for rid, slots in named.items():
        held = source / voice_plan.ROUNDS / rid
        shutil.copytree(
            held, copy / voice_plan.ROUNDS / rid, ignore=shutil.ignore_patterns(*_LEFT_OUT)
        )
        for slot in slots:
            (copy / voice_plan.ROUNDS / rid / voice_rounds.JUDGE / f"{slot}.json").unlink(
                missing_ok=True
            )


# --- the run ------------------------------------------------------------------------------------


def run(
    project: Project,
    ava: str,
    session: Session,
    cli: VoiceRunner,
    *,
    root: Path,
    workspace: Path,
    max_usd: float,
    stamp: str,
    today: date,
    teller: Teller = QUIET,
) -> list[str]:
    """The set judged again under `max_usd` and compared with its right answers; the lines to
    print. Writes only the copy and the result file; no call is placed, nothing reaches the org
    but the read of each named call's record."""
    voice_test.refuse_cap(max_usd)
    project_dir = workspace.parent
    labels = load(path(project_dir, ava))
    voice_cli.openai_key(root)
    prices, _ = voice_cost.prices(today)
    history = voice_plan.history(workspace, ava)
    voice_judge._covers(float(max_usd), history, prices)
    slug = ava + SUFFIX
    copy = voice_plan.voice_dir(workspace, slug)
    _copy(voice_plan.voice_dir(workspace, ava), copy, labels)
    plan = voice_plan.planned(
        project, ava, session.org, workspace=workspace, only=None, attempts=1, need_line=False
    )
    voice_plan.write_suite(
        plan, slug, workspace=workspace, max_call_seconds=prices["callSecondsLimit"]
    )
    spent, why = _judged(cli, slug, copy, labels, float(max_usd), prices, history, session, teller)
    goldens = voice_plan.goldens(ava, workspace)
    found = _found(copy, labels, goldens, prices)
    results = [_compared(label, found.get((label.round, label.slot))) for label in labels]
    file = path(project_dir, ava).with_name(f"{ava}-{stamp}.json")
    file.write_text(json.dumps({"at": stamp, "spentUsd": spent, "calls": results}, indent=1))
    return _lines(results, spent, float(max_usd), why, file)


def _judged(
    cli, slug, copy, labels, cap, prices, history, session, teller
) -> tuple[float, str | None]:
    """Each named round's calls judged under what is left of the cap, after each call's record
    is read; (what judging spent, why it stopped early or None)."""
    left, spent = cap, 0.0
    for rid in dict.fromkeys(label.round for label in labels):
        round_dir = copy / voice_plan.ROUNDS / rid
        slots = [label.slot for label in labels if label.round == rid]
        voice_record.read_round(session.invoke, round_dir, slots)
        before = voice_rounds.spent_usd(round_dir, prices)
        one = voice_spend.Round(
            cli, slug, copy, rid, left, prices, tuple(history), teller, before=before
        )
        done = voice_spend.judge_only(one, frozenset(slots))
        cost = max(voice_rounds.spent_usd(round_dir, prices, done.lost_usd) - before, 0.0)
        spent, left = spent + cost, max(left - cost, 0.0)
        if done.reason is not None:
            return spent, f"{rid}: {done.reason}"
    return spent, None


def _found(copy: Path, labels: Sequence[Label], goldens, prices) -> dict:
    """Each named call's result as this tool decides it now: {(round, slot): {"result",
    "failed", "model"}}."""
    out: dict = {}
    for rid in dict.fromkeys(label.round for label in labels):
        round_dir = copy / voice_plan.ROUNDS / rid
        slots = voice_rounds.round_slots(round_dir)
        ids = list(dict.fromkeys(str(s.get("uat_id")) for s in slots))
        scenarios = tuple(voice_judge._scenario(copy, uat) for uat in ids)
        plan = voice_plan.Planned(
            scenarios, tuple(str(s.get("uat_id")) for s in slots), 1, False, ""
        )
        estimate = voice_cost.estimate(list(plan.calls), [], prices)
        evidence, _ = voice_results.evidence(
            round_dir, plan, estimate=estimate, cap_usd=0.0, prices=prices, unjudged=[],
            dropped=[], report=None, reason=None, goldens=goldens,
        )  # fmt: skip
        by_attempt = _attempts(slots)
        for scenario in evidence["scenarios"]:
            judges = {j["attempt"]: j.get("model") for j in scenario.get("judgedBy") or []}
            for one in scenario.get("outcomes") or []:
                slot = by_attempt.get((scenario["id"], one["attempt"]))
                if slot is None:
                    continue
                judged = (round_dir / voice_rounds.JUDGE / f"{slot}.json").is_file()
                result = one["result"] if judged else NOT_JUDGED
                out[(rid, slot)] = {**one, "result": result, "model": judges.get(one["attempt"])}
    return out


def _attempts(slots: Sequence[dict]) -> dict[tuple[str, int], str]:
    """Each slot by (scenario, attempt number), numbered as voice_results numbers a scenario's
    calls: the round plan's attempt, else its place among its scenario's slots."""
    out: dict[tuple[str, int], str] = {}
    seen: dict[str, int] = {}
    for slot in slots:
        uat = str(slot.get("uat_id"))
        seen[uat] = seen.get(uat, 0) + 1
        n = slot.get("attempt")
        number = n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else seen[uat]
        out[(uat, number)] = slot["slot_id"]
    return out


def _compared(label: Label, found: dict | None) -> dict:
    """One call: its right answers, what was found, and whether each labelled one matched; a
    call the judge could not judge this time is not judged, never a wrong answer."""
    if found is None or found.get("result") == NOT_JUDGED:
        return {"round": label.round, "slot": label.slot, "expect": label.expect, "found": None}
    failed = set(found.get("failed") or [])
    said = {aid: ("fail" if aid in failed else "pass") for aid in label.assertions}
    return {
        "round": label.round,
        "slot": label.slot,
        "expect": label.expect,
        "found": found["result"],
        "model": found.get("model"),
        "right": None if label.expect is None else found["result"] == label.expect,
        "assertions": {
            aid: {"expect": want, "found": said[aid], "right": said[aid] == want}
            for aid, want in label.assertions.items()
        },
        **({"note": label.note} if label.note else {}),
    }


def _lines(results: list[dict], spent: float, cap: float, why: str | None, file: Path) -> list[str]:
    labelled = [r for r in results if r.get("right") is not None]
    named = [(r, a) for r in results for a in (r.get("assertions") or {}).values()]
    right = sum(r["right"] for r in labelled)
    held = sum(a["right"] for _, a in named)
    out = [
        f"Calibration: {right} of {len(labelled)} calls right"
        + (f", {held} of {len(named)} named assertions right" if named else "")
        + f"; {spent:.2f} USD of a {cap:.2f} USD cap"
    ]
    if why:
        out.append(f"  stopped early: {why}")
    for r in results:
        misses = [aid for aid, a in (r.get("assertions") or {}).items() if not a["right"]]
        if r.get("found") is None:
            out.append(f"  {r['round']} {r['slot']}: not judged")
        elif r.get("right") is False or misses:
            want = r["expect"] or "unlabelled"
            said = f"  {r['round']} {r['slot']}: {r['found']}, right answer {want}"
            said += f"; assertions wrong: {', '.join(misses)}" if misses else ""
            out.append(said + (f" ({r['note']})" if r.get("note") else ""))
        elif r.get("expect") is None:
            out.append(f"  {r['round']} {r['slot']}: {r['found']} (unlabelled)")
    out.append(f"Result kept: {file}")
    return out
