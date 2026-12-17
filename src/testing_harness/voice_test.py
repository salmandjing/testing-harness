"""voice-estimate and voice-test. The estimate is free: it reads the project and the voice
folder, and reaches neither the org nor OpenAI. A test places calls in the test org and spends
your OpenAI credit, so it is refused without a dollar cap, and everything before the calls (the
refusals, the cut to the cap, the suite on disk, suite-validate, gc-check, round-plan and the
check of the round it planned) costs nothing and records nothing. From run-round on money is spent,
and every outcome is recorded as an advisory Voice test record: a bundled command that fails or
crashes, and an interrupt (Ctrl-C), become the record's reason, never an escaped error
(voice_spend).

Why the spend stays under the cap:

- Before the calls, the plan is cut to the whole scenarios whose calls' worst case fits the cap
  (voice_cost.fit_to_cap): each call at the call length limit, judged at 1.5 times the dearest judge
  cost seen, taken as no less than the default, a call judged by both passes.
- A call cannot run past the call length limit: write_suite put that limit in suite.json before
  round-plan copied it into each slot, and before run-round dials, the round is checked where the
  runner reads it (each brief's schedule.max_call_seconds) as well as in plan.json, with the caller
  model the price file prices (a longer limit, another model, or a call the cut did not keep,
  refuses the run with nothing dialled). The runner hangs up each call at its limit, and when it
  is told to stop it lets its live calls end first (voice_spend gives it the limit to do so).
- A call is money from the moment the runner starts it: one with no recorded length (no call
  file, or no live seconds in it) is counted at the call length limit (voice_rounds).
- Judging has no hard limit. Calls are judged one at a time until the project has a judged call;
  then each batch takes as many calls, up to JUDGE_BATCH, as the cap still covers: what is left
  after the spend so far (a failed judging's cost included), over the worst judge cost of one call
  (1.5 times the dearest judge cost seen so far, this round's included, and never less than 1.5
  times a call judged by both passes). Calls the cap does not cover, and a call whose judging
  failed, are left unjudged and named in the record with why. Judge cost is
  mostly a fixed context plus a small part per second of audio, so 1.5 times the dearest seen is
  kept as the rule.

So, as long as no judged call costs more than 1.5 times the dearest judge cost seen before its
batch, the actual spend never exceeds the cap. The residual risk, stated plainly: one judged call
far dearer than any before could pass the cap by that one batch's excess; a call whose hang-up at
the limit fails, or that outlives the runner's grace when it is stopped, runs on until the AVA or
OpenAI ends it; and some OpenAI use is not in these figures at all (the interrupting caller's clip,
named in the record as not counted; judging of a call that crashed before round-judge answered).

A known limit: the voice lock (voice_lock) is held for the whole run, so another voice command
that writes is refused until the run ends.

Figures are call seconds and token counts at list prices, not the bill (the OpenAI dashboard has
it). This module holds the estimate, the steps before any money and the record; voice_spend holds
the paid part, and voice_rounds reads what a round placed and spent, split out for size. Modules
return lines; only cli_voice.py prints. While a run goes on, its progress is said through the
Teller cli_voice.py gives (voice_progress): an observer that changes nothing here, quiet when none
is given."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from testing_harness import (
    voice_audio,
    voice_cli,
    voice_cost,
    voice_experience,
    voice_extras,
    voice_plan,
    voice_progress,
    voice_record,
    voice_report,
    voice_results,
    voice_rounds,
    voice_spend,
    voice_spent,
    voice_state,
    voice_unrecorded,
)
from testing_harness.project import Project
from testing_harness.session import Session
from testing_harness.voice_answers import said
from testing_harness.voice_cli import MAIN, VoiceRefused, VoiceRunner
from testing_harness.voice_cost import PastCall
from testing_harness.voice_ids import VOICE_TEST_STAGE
from testing_harness.voice_plan import Planned
from testing_harness.voice_progress import QUIET, Teller
from testing_harness.voice_spend import JUDGE_BATCH, wait_minutes

__all__ = [
    "JUDGE_BATCH",
    "cap_from",
    "estimate_lines",
    "refuse_cap",
    "run",
    "same_org",
    "spent_so_far",
    "wait_minutes",
]

_ROUND_ID = re.compile(r"R\d{2,3}")
_PLAIN_AMOUNT = re.compile(r"\d+(\.\d+)?")
_MODEL = re.compile(r"[\w.:-]{1,60}")
NO_CAP = (
    "voice-test needs --max-usd: the most you agree to spend on this run (voice-estimate prints "
    "the estimate)"
)
CAP_FORM = (
    "--max-usd takes a plain amount in USD: digits, with a decimal point if needed (like 3 or 2.50)"
)
FIGURES = (
    "Figures are call seconds and token counts at list prices: the OpenAI dashboard has the bill."
)
# The org's side of a test call, in no figure here: said by the scan (cli_voice) and the estimate.
BYOC_MINUTES = (
    "Each test call's minutes run over this org's BYOC Cloud and may be billed by Genesys: no "
    "figure of a voice test's cost counts them. Check your agreement."
)
COPY_STEP = "copying the recordings"  # the step after the paid part, as an interrupt names it
CAP_MEANS = (
    "--max-usd is the most you agree to spend on this run: the run is cut and its judging stopped "
    "to stay under it."
)


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _up(usd: float) -> str:
    """An amount rounded up to the cent, so "at least" is enough."""
    return voice_cost.up_to_cent(usd)


# --- the estimate -------------------------------------------------------------------------------


def estimate_lines(
    project: Project,
    ava: str,
    org: str,
    *,
    workspace: Path,
    only: Sequence[str] | None,
    attempts: int | None,
    today: date,
    also: Sequence[str] | None = None,
) -> list[str]:
    """The plan and what it would cost, with the optional extras it leaves out, then what voice
    tests have cost in the project so far (voice_spent: every AVA and org), and each round of the
    AVA's with calls and no record, which no figure counts (voice_unrecorded). Reads only; no org,
    no OpenAI, no file written. It runs before voice-enable too: a plan needs the AVA named
    (voice-target) and its test set, not the test line, so the cost is known before anything is
    made in the org."""
    plan = voice_plan.planned(
        project, ava, org, workspace=workspace, only=only, attempts=attempts, also=also,
        need_line=False,
    )  # fmt: skip
    line_off = voice_state.enabled(project, ava, org) is None
    prices, stale = voice_cost.prices(today)
    guess = voice_cost.estimate(list(plan.calls), voice_plan.history(workspace, ava), prices)
    lines = [f"Voice test plan for {ava} in {org}, version {plan.version}:"]
    lines += [_planned_line(scenario) for scenario in plan.scenarios]
    if plan.edited:
        lines.append("  edited by hand: the voice files on disk are played as they are")
    lines.append(_calls_line(plan))
    lines += _offered_lines(plan)
    lines += [*guess.lines, *([stale] if stale else []), BYOC_MINUTES, FIGURES]
    lines.append(voice_spent.project_line(project, today, ava=ava, org=org))
    lines += voice_unrecorded.said(project, ava, workspace)
    fewer = _fewer_line(plan, voice_plan.goldens(ava, workspace))
    lines += [fewer] if fewer else []
    if line_off:
        lines.append(
            f"Voice testing is not on for {ava} in {org} yet: voice-enable --ava {ava} --org {org} "
            "scans what it needs, and with --confirm-apply turns it on. Nothing here needs it."
        )
    command = f"voice-test --ava {ava} --org {org} --max-usd <cap>"
    command += f" --only {','.join(only)}" if only else ""
    command += f" --also {','.join(also)}" if also else ""
    command += f" --attempts {attempts}" if attempts is not None else ""
    return [*lines, command, CAP_MEANS]


def _offered_lines(plan: Planned) -> list[str]:
    """The optional extras the suite offers and this run leaves out, one line each, and how to add
    one; nothing when there are none."""
    if not plan.offered:
        return []
    ids = ",".join(str(scenario.get("id")) for scenario in plan.offered)
    head = (
        "Optional extras, left out unless named: each is one more call per attempt (add with "
        f"--also, as in --also {ids}):"
    )
    return [head, *(f"  {voice_extras.listed(scenario)}" for scenario in plan.offered)]


def _planned_line(scenario: dict) -> str:
    source = scenario.get("source") if isinstance(scenario.get("source"), dict) else {}
    named = f"{scenario.get('id')} ({source['ref']})" if source.get("ref") else scenario.get("id")
    extra = " (voice-only extra)" if source.get("extra") else ""
    return f"  {named}: {scenario.get('title')}{extra}"


# --- before any money: refusals and the cut -----------------------------------------------------


def cap_from(text: str | None) -> float:
    """--max-usd as typed: a plain decimal amount above zero (digits, an optional decimal part),
    else VoiceRefused saying the form expected. No upper limit."""
    if text is None:
        raise VoiceRefused(NO_CAP)
    if not _PLAIN_AMOUNT.fullmatch(text):
        raise VoiceRefused(f"{CAP_FORM}, not {text!r}")
    cap = float(text)
    refuse_cap(cap)
    return cap


def refuse_cap(max_usd: object) -> None:
    """VoiceRefused unless --max-usd is an amount above zero."""
    if max_usd is None:
        raise VoiceRefused(NO_CAP)
    is_number = isinstance(max_usd, int | float) and not isinstance(max_usd, bool)
    if not (is_number and math.isfinite(max_usd) and max_usd > 0):
        raise VoiceRefused(
            f"--max-usd is the most you agree to spend on this run: an amount above zero in USD, "
            f"not {max_usd!r}"
        )


def same_org(project: Project, ava: str, session: Session) -> None:
    """Refuse when voice testing was set up in another org than the credentials reach."""
    setup = voice_state.enabled(project, ava, session.org)
    recorded = setup.evidence.get("orgId") if setup is not None else None
    if recorded and recorded != session.org_id:
        raise VoiceRefused(
            f"voice testing for {ava} was set up in org {recorded}, and the credentials reach "
            f"{session.org_id}: voice-cleanup there and voice-enable again"
        )


def _fit(
    plan: Planned,
    cap: float,
    past: list[PastCall],
    prices: dict,
    critical: Sequence[str] = (),
    *,
    to_cap: bool = False,
) -> tuple[list, list]:
    """(kept, dropped) scenario ids. When the plan's worst case fits the cap, every scenario.
    When it does not (a quote given before an earlier run moved the worst case of a call), the
    run stops before any call and says so: the most it can cost now, and what fits the cap as an
    --only, the critical scenarios (`critical`) kept first. Only with `to_cap` (--fit-to-cap, the
    person's say-so) are scenarios dropped to fit, whole ones, the critical ones last. Refused
    when not one scenario fits."""
    every = [scenario["id"] for scenario in plan.scenarios]
    kept_calls, _ = voice_cost.fit_to_cap(list(plan.calls), cap, past, prices)
    if len(kept_calls) == len(plan.calls):
        return every, []
    worst = voice_cost.worst_call_usd(past, prices)
    held = set(critical)
    first = [sid for sid in every if sid in held] + [sid for sid in every if sid not in held]
    chosen = set(_fitting(first, plan, len(kept_calls)))
    if not chosen:
        calls = plan.count_of(first[0])
        one = calls * worst
        raise VoiceRefused(
            f"--max-usd {cap:.2f} USD does not cover one scenario's calls at their worst case "
            f"({_up(one)} USD for {_count(calls, 'call')}): raise it to at least "
            f"{_up(one)} USD (voice-estimate shows the figures)"
        )
    kept = [sid for sid in every if sid in chosen]
    if to_cap:
        return kept, [sid for sid in every if sid not in chosen]
    most = len(plan.calls) * worst
    raise VoiceRefused(
        f"the most these {_count(len(plan.calls), 'call')} can cost is now {_up(most)} USD "
        f"({_up(worst)} USD a call at its worst, from the calls on file), over your {cap:.2f} USD "
        f"cap: nothing was placed. Raise --max-usd to {_up(most)}, or play fewer: under this cap "
        f"--only {','.join(kept)} fits"
        + (" (critical scenarios kept first)" if held & set(every) else "")
        + ", and --fit-to-cap plays that cut"
    )


def _calls_line(plan: Planned) -> str:
    """How many calls the plan places: scenarios x attempts, or, when a critical scenario gets
    more than the rest, which ones and how many."""
    scenarios, calls = _count(len(plan.scenarios), "scenario"), _count(len(plan.calls), "call")
    more = [sid for sid in (s["id"] for s in plan.scenarios) if plan.count_of(sid) != plan.attempts]
    if not more:
        return f"{scenarios} x {_count(plan.attempts, 'attempt')} = {calls}"
    times = plan.count_of(more[0])
    return (
        f"{scenarios} = {calls}: each once, and the critical scenario{'s' if len(more) > 1 else ''}"
        f" {', '.join(more)} {times} times, as a critical scenario passes only when {times} of "
        f"{times} calls pass (--attempts N plays every scenario N times)"
    )


def _fewer_line(plan: Planned, goldens: dict) -> str | None:
    """The line saying a critical scenario is played fewer times than it needs, if one is."""
    critical = voice_experience.critical_ids(plan.scenarios, goldens)
    fewest = min((plan.count_of(sid) for sid in critical), default=plan.attempts)
    return voice_experience.fewer_attempts_line(plan.scenarios, goldens, fewest)


def _fitting(first: list[str], plan: Planned, calls: int) -> list[str]:
    """The longest run of `first` (the scenarios in the order they are kept) whose calls, each
    scenario's whole, add up to no more than `calls`."""
    kept, used = [], 0
    for sid in first:
        used += plan.count_of(sid)
        if used > calls:
            break
        kept.append(sid)
    return kept


def _validated(cli: VoiceRunner, ava: str) -> None:
    answer = cli.run(MAIN, "suite-validate", "--slug", ava)
    if answer.get("ok") is not True:
        errors = [str(e) for e in answer.get("errors") or []] or [said(answer)]
        raise VoiceRefused(f"the voice files do not validate (suite-validate): {'; '.join(errors)}")


def _healthy(cli: VoiceRunner, ava: str, org: str) -> None:
    answer = cli.run(MAIN, "gc-check", "--slug", ava)
    if answer.get("ready") is True:
        return
    failing = [
        f"{check.get('item')}: {check.get('detail')}"
        for check in answer.get("checks") or []
        if isinstance(check, dict) and check.get("severity") == "error"
    ]
    raise VoiceRefused(
        f"the dial-in path in {org} is not healthy (gc-check: {'; '.join(failing) or said(answer)})"
        f": voice-enable --ava {ava} --org {org} without --confirm-apply (the scan, free) shows "
        "why; nothing was dialled"
    )


def _round_planned(cli, ava: str, plan: Planned, kept: list[str], folder: Path, prices) -> str:
    """round-plan of the kept scenarios; its round id, once the round holds only kept calls, each
    within the call length limit, dialling the caller the price file prices."""
    answer = cli.run(
        MAIN, "round-plan", "--slug", ava, "--ava-version", plan.version, "--purpose",
        "iteration", "--only", ",".join(kept), "--attempts", str(plan.most),
    )  # fmt: skip
    round_id = answer.get("round")
    if answer.get("ok") is not True or not isinstance(round_id, str):
        raise VoiceRefused(f"round-plan refused: {said(answer)}")
    if not _ROUND_ID.fullmatch(round_id):
        raise VoiceRefused(f"round-plan named round {round_id!r}, not one like R01")
    round_dir = folder / voice_plan.ROUNDS / round_id
    _check_slots(round_dir, kept, plan)
    _check_round(round_dir, prices["callSecondsLimit"], prices["callerModel"])
    return round_id


def _check_slots(round_dir: Path, kept: list[str], plan: Planned) -> None:
    """Refuse a round that plans no call, or a call the cut to the cap did not keep."""
    covered = {f"{sid}-A{n}" for sid in kept for n in range(1, plan.count_of(sid) + 1)}
    slots = [s["slot_id"] for s in voice_rounds.round_slots(round_dir)]
    if not slots:
        raise VoiceRefused("round-plan planned no call, so nothing was dialled.")
    extra = [slot for slot in slots if slot not in covered]
    if extra:
        raise VoiceRefused(
            f"round-plan planned {', '.join(extra)}, which the cap does not cover, so nothing was "
            "dialled. Run voice-test again; if it happens again, report it with the voice folder."
        )


def _check_round(round_dir: Path, limit: int, model: str) -> None:
    """Refuse a round whose calls could run past the call length limit, or dial a caller the price
    file does not price, where the runner reads them: plan.json and each call's brief."""
    plan = voice_rounds.read(round_dir / voice_rounds.PLAN) or {}
    models = [voice_rounds.obj(plan.get("tester")).get("model")]
    for slot in voice_rounds.round_slots(round_dir):
        brief = voice_rounds.read(round_dir / "briefs" / f"{slot['slot_id']}.json") or {}
        schedule = voice_rounds.obj(brief.get("schedule")).get("max_call_seconds")
        for allowed in (slot.get("max_call_seconds"), schedule):
            _check_limit(slot, allowed, limit)
        models.append(voice_rounds.obj(brief.get("session")).get("model"))
    for found in models:
        if found != model:
            shown = found if isinstance(found, str) and _MODEL.fullmatch(found) else "another model"
            raise VoiceRefused(
                f"the price file has no price for {shown}, the caller this round would dial, so "
                f"nothing was dialled. Voice tests are priced for {model} only."
            )


def _check_limit(slot: dict, allowed: object, limit: int) -> None:
    number = isinstance(allowed, int | float) and not isinstance(allowed, bool)
    if number and 0 < allowed <= limit:
        return
    shown = f"{allowed:g} s" if number else "no set time"
    raise VoiceRefused(
        f"Call {slot['slot_id']} may run for {shown}, longer than the {limit} s limit the cap is "
        f"worked out from, so nothing was dialled: remove max_call_seconds from "
        f"uats/{slot.get('uat_id')}.json or set it to {limit} or less."
    )


# --- the run ------------------------------------------------------------------------------------


def _prepared(
    project, ava, session, *, root, workspace, max_usd, only, attempts, today, also, to_cap=False
):
    """Steps 1 to 3, none of which costs money or records anything: the refusals, the cut to the
    cap and the suite on disk. (plan, kept and dropped scenario ids, prices, earlier calls, and
    a line for each change made to an edited suite)"""
    refuse_cap(max_usd)
    plan = voice_plan.planned(
        project, ava, session.org, workspace=workspace, only=only, attempts=attempts, also=also
    )
    same_org(project, ava, session)
    voice_cli.openai_key(root)
    prices, _ = voice_cost.prices(today)
    past = voice_plan.history(workspace, ava)
    critical = voice_experience.critical_ids(plan.scenarios, voice_plan.goldens(ava, workspace))
    kept, dropped = _fit(plan, max_usd, past, prices, critical, to_cap=to_cap)
    limit = prices["callSecondsLimit"]
    notes = voice_plan.write_suite(plan, ava, workspace=workspace, max_call_seconds=limit)
    return plan, kept, dropped, prices, past, notes


def run(
    project: Project,
    ava: str,
    session: Session,
    cli: VoiceRunner,
    *,
    root: Path,
    workspace: Path,
    max_usd: float | None,
    only: Sequence[str] | None,
    attempts: int | None,
    at: str,
    today: date,
    teller: Teller = QUIET,
    also: Sequence[str] | None = None,
    fit_to_cap: bool = False,
) -> tuple[Project, list[str]]:
    """One voice test under a dollar cap, and its record; `teller` says its progress as it runs.
    `also` adds optional extras to what `only` (or the default) plays."""
    voice_state.refuse_production(project, session.org)
    plan, kept, dropped, prices, past, notes = _prepared(
        project, ava, session, root=root, workspace=workspace, max_usd=max_usd, only=only,
        attempts=attempts, today=today, also=also, to_cap=fit_to_cap,
    )  # fmt: skip
    folder = voice_plan.voice_dir(workspace, ava)
    teller.say(voice_progress.CHECKING)
    _validated(cli, ava)
    _healthy(cli, ava, session.org)
    round_id = _round_planned(cli, ava, plan, kept, folder, prices)
    goldens = voice_plan.goldens(ava, workspace)
    # From here money is spent, and every outcome is recorded.
    this = voice_spend.Round(
        cli, ava, folder, round_id, float(max_usd), prices, tuple(past), teller
    )
    spent = voice_spend.spend(this, sum(plan.count_of(sid) for sid in kept))
    kept_calls = [scenario for scenario in plan.calls if scenario in kept]
    # The calls are judged: each recording gets a copy the report plays, and nothing in that step
    # can keep this paid run's record from being appended.
    copied = _listenable(this, project, workspace.parent, spent.reason)
    audio, reason, unmade = copied
    read_records(session, this.dir, teller)
    recorded = voice_results.recordings(this.dir, workspace.parent, audio) or (None, 0)
    evidence, passed = voice_results.evidence(
        this.dir,
        plan,
        estimate=voice_cost.estimate(kept_calls, past, prices),
        cap_usd=float(max_usd),
        prices=prices,
        unjudged=_unjudged(this.dir),
        dropped=dropped,
        report=voice_report.planned(ava, round_id),
        reason=reason,
        extra_judge_usd=spent.lost_usd,
        recordings=recorded[0],
        audio=audio,
        why=spent.unjudged,
        goldens=goldens,
    )
    line = voice_state.line_speech(project, ava, session.org)  # the report says how it spoke
    evidence = {
        **evidence,
        "testSet": voice_plan.test_set(workspace, ava),
        **({"lineSpeech": line} if line else {}),
    }
    teller.say(voice_progress.REPORTING)
    ref, made = voice_report.before_record(
        project, ava, session.org, evidence, workspace=workspace, at=at,
        status="pass" if passed else "fail",
    )  # fmt: skip
    evidence = {**evidence, "report": ref}
    after, _ = voice_state.append(
        project, ava, session, at=at, stage=VOICE_TEST_STAGE, passed=passed, evidence=evidence
    )
    spent = spent_so_far(after, today, ava, session.org, notes)  # this run included
    result, *rest = voice_results.lines(evidence, "pass" if passed else "fail", recorded[1], spent)
    unsaid = [f"  recordings were not copied{unmade}; the originals are in {recorded[0]}"]
    fewer = _fewer_line(plan, goldens)
    return after, [
        result,
        *[f"  {note}" for note in notes],
        *rest,
        *(unsaid * bool(unmade)),
        *made,
        *([fewer] if fewer else []),
    ]


def read_records(session: Session, round_dir: Path, teller: Teller = QUIET) -> None:
    """Each placed call's record in Genesys, read and kept in the round folder (voice_record), so
    code decides its checks (voice_checks). Never raises: a paid run is always recorded."""
    slots = voice_results.placed(round_dir)
    if not slots:
        return
    teller.say(voice_progress.RECORDS.format(calls=_count(len(slots), "call")))
    voice_record.read_round(session.invoke, round_dir, slots)


def spent_so_far(after, today, ava: str, org: str, notes: list[str]) -> str | None:
    """The project's voice spend line, or None with a note saying it could not be made. The paid
    run is already recorded when this runs, and an informational line must never lose it."""
    try:
        return voice_spent.project_line(after, today, ava=ava, org=org)
    except Exception as error:  # noqa: BLE001 - whatever it is, the record comes first
        notes.append(
            f"this project's voice spend so far could not be totalled ({type(error).__name__})"
        )
        return None


def _listenable(
    run: voice_spend.Round, project: Project, folder: Path, reason
) -> tuple[dict[str, str], str | None, str | None]:
    """Each recorded call's copy in the project's visible recordings folder (voice_audio), by
    slot; the run's reason, an interrupt here added to it as voice_spend adds its own (and never
    raised again); and why no copy was made, when it is known. Whatever is raised here (an
    interrupt included) stops only the copies: the paid run is recorded all the same."""
    why = voice_audio.refusal(run.ava, project.avas)
    if why is not None:
        return {}, reason, f" to voice/recordings: {why}"
    try:
        run.teller.say(voice_progress.COPYING)  # inside, so an interrupt here is this step's
        made = voice_audio.publish(run.dir, folder, run.ava, run.round_id, voice_audio.converter())
    except KeyboardInterrupt:
        stopped = f"interrupted during {COPY_STEP}"
        return {}, f"{reason}; then {stopped}" if reason else stopped, ": the copy was interrupted"
    except BaseException as exc:  # a paid run's record outlives any failure here
        return {}, reason, f": copying stopped ({type(exc).__name__})"
    return made, reason, None


def _unjudged(round_dir: Path) -> list[str]:
    """The placed calls with no judge file, in the round's order."""
    judged = set(voice_results.judged(round_dir))
    return [slot for slot in voice_results.placed(round_dir) if slot not in judged]
