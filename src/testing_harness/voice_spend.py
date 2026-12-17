"""The paid part of a voice test (voice_test.run): from run-round on, money is spent. The calls, the
evidence judging needs, the judging under the dollar cap, and the closing steps (judge-lint, score,
round-persist, report). Why the spend stays under the cap, and the residual risk, are set out in
voice_test's docstring; the admission rule is _room here. voice-judge's paid part is the same
judging and closing steps alone (judge_again), on the calls a round left unjudged, under its own
cap, after Genesys's recordings are downloaded again when one of those calls has a silent one
(_fetch_again, free).

- Every failure becomes the run's reason, and nothing is raised: a bundled command that fails, an
  exception it raises, and an interrupt (Ctrl-C), which stops the paid part where it is (no
  command is started after it) and is recorded as "interrupted during <step>".
- A reason is in our own words, with the bundled command's name and, for an exception, its class
  name: never text the bundled code wrote, which can quote a call. A judge's error is copied only
  when it is a code (judge_timeout, judge_error_server_error:503).
- run-round gets the call length limit plus CALL_END_SECONDS between SIGTERM and SIGKILL (on a
  timeout or an interrupt): the runner stops dialling at once and lets its live calls end, each
  bounded by the limit, so none is left running without a hang-up and every call has its file.
- Judging: while the project has no judged call, calls are judged one at a time (calibration: a
  call whose judging failed left no judge cost to learn from); after that each batch takes as many
  calls, up to JUDGE_BATCH, as the cap still covers at 1.5 times the dearest judge cost seen so
  far (never less than a call judged by both passes: a call that passes is judged once, one that
  fails twice). Judge cost is mostly a fixed context (the instructions, the scenario, the
  telemetry) plus a small part per second of audio, so 1.5 times the dearest seen is kept as the
  rule rather than scaling it with call length.
- A call whose judging failed (round-judge answered, naming it) is left unjudged with its error
  code, what that judging cost counted as lost spend, and judging goes on with the calls left.
  Judging stops only at the cap, when round-judge crashes (what that batch spent is not known, so
  the cap could no longer be kept) or when it refuses without naming a call (the next batch would
  be refused too). Every call left unjudged is named with why (Spent.unjudged).
- Progress: each step is said as it starts, and the calls ended and judged are counted while
  run-round and each round-judge run, through the round's Teller (voice_progress), an observer
  only: it decides nothing, raises nothing but an interrupt, and is quiet unless voice-test gives
  one."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from testing_harness import voice_audio, voice_cost, voice_plan, voice_progress, voice_rounds
from testing_harness.voice_cli import MAIN, VoiceRefused, VoiceRunner
from testing_harness.voice_cost import CAP_TOLERANCE_USD, PastCall
from testing_harness.voice_progress import QUIET, Teller

JUDGE_BATCH = 4
# run-round's wait: the kept calls in waves of LANES (round-runner.js dials four at a time,
# tester-config.js DIAL_IN_LANES), each wave as long as the call length limit plus the gap the
# runner leaves between two dials on a lane (round-runner.js dialGapSeconds, 2 s), then
# WAIT_MARGIN_MINUTES for the runner to start and finish. The runner's wait only stops new dials,
# so it ends a slow round gracefully; the process timeout is a further limit plus HANG_SECONDS,
# for a runner that hangs.
LANES = 4
DIAL_GAP_SECONDS = 2
WAIT_MARGIN_MINUTES = 3
HANG_SECONDS = 60
# Told to stop, the runner finishes each live call (bounded by the limit), closes its sessions and
# writes the calls' files (round-runner.js runDialIn, finally): this long more than the limit.
CALL_END_SECONDS = 30
# gc-latency-enrich polls each call's recording for up to 5 minutes, six calls at a time
# (gc-latency-enrich.js: recording-poll-ms 300000, DEFAULT_CONCURRENCY 6), then retries the second
# leg for up to 4 minutes (leg-retry-ms 240000).
ENRICH_BATCH, ENRICH_POLL_SECONDS, ENRICH_RETRY_SECONDS = 6, 300, 240
STEP_SECONDS = 600  # any other bundled step (voice_cli's own default)
JUDGE_SECONDS = 1200  # one batch: four calls judged at once, each a pass and maybe a second
# What a bundled call can raise, each recorded as the run's reason by its class name:
# VoiceCliError (a RuntimeError: no JSON, a timeout), VoiceRefused, the runner's own RuntimeError
# (a credential folder it could not remove) and an OSError starting the child.
_BUNDLED_ERRORS = (RuntimeError, OSError, VoiceRefused)
STOPPED_AT_CAP = "judging stopped at the cap"
JUDGING_FAILED = "judging failed"  # a call's judging failed with no error code we can show
MISSING_JUDGE = "missing_judge"  # judge-lint's finding for a placed call with no judge file
_CODE = re.compile(r"[a-z_]+(:[\w.-]{1,30})?")  # a reason or error the bundled code gives as a code
_SLOT_ID = re.compile(r"[\w.-]{1,40}")
_ENDED = re.compile(r"^DONE\b.*\breason=(\S+)")


@dataclass(frozen=True)
class Round:
    """One round being run: the runner, the AVA, its voice folder, the round, the cap, the prices,
    the calls of earlier rounds, what says the run's progress (an observer only), and the round's
    spend on file before this run (voice-judge's round already holds an earlier run's calls and
    judging, which this run's cap does not cover)."""

    cli: VoiceRunner
    ava: str
    folder: Path
    round_id: str
    cap: float
    prices: dict
    history: tuple[PastCall, ...]
    teller: Teller = QUIET
    before: float = 0.0

    @property
    def dir(self) -> Path:
        return self.folder / voice_plan.ROUNDS / self.round_id


@dataclass
class _Progress:
    """What the paid part has done so far, kept up to date step by step so that an interrupt
    arriving between any two lines still leaves what to record: the bundled command running (or
    last run), the first reason the run stopped early, judging spent on calls that left no judge
    file, and why each call left unjudged was. Mutable for that reason."""

    step: str = "run-round"
    reason: str | None = None
    lost_usd: float = 0.0
    unjudged: dict[str, str] = field(default_factory=dict)

    def stop(self, why: str | None) -> None:
        """Keep the first cause only."""
        if why is not None and self.reason is None:
            self.reason = why

    def leave(self, slots: list[str], why: str, own: dict[str, str] | None = None) -> None:
        """Name why each of these calls is left unjudged (its `own` why, else `why`), keeping a
        why already named."""
        for slot in slots:
            self.unjudged.setdefault(slot, (own or {}).get(slot, why))


@dataclass(frozen=True)
class Spent:
    """What the paid part of a run left: why it stopped early (or None), judging spent on calls
    that got no judge file, and why each call it left unjudged was, by slot (an error code or
    our own words). The report is this tool's own (voice_report), written once the run is
    recorded; the bundled CLI's report step is never run."""

    reason: str | None
    lost_usd: float
    unjudged: dict[str, str] = field(default_factory=dict)


def _ask(run: Round, progress: _Progress, command: str, *extra: str, **limits) -> dict:
    """One command of the round, the progress naming it first."""
    progress.step = command
    return run.cli.run(MAIN, command, "--slug", run.ava, "--round", run.round_id, *extra, **limits)


def wait_minutes(calls: int, limit: float) -> int:
    """run-round's --max-wait-minutes for `calls` calls of at most `limit` seconds."""
    waves = math.ceil(calls / LANES)
    return math.ceil(waves * (limit + DIAL_GAP_SECONDS) / 60) + WAIT_MARGIN_MINUTES


# --- the calls and their evidence ---------------------------------------------------------------


def _ended(lines: list) -> str:
    """How run-round's DONE line says the round ended, when it says so as a code."""
    found = [m.group(1) for m in (_ENDED.match(str(line)) for line in lines) if m]
    return found[-1] if found and _CODE.fullmatch(found[-1]) else "an unknown reason"


def _call(run: Round, calls: int, progress: _Progress) -> str | None:
    """run-round: None when every planned call was placed, else why not."""
    limit = run.prices["callSecondsLimit"]
    minutes = wait_minutes(calls, limit)
    limits = {"timeout": minutes * 60 + limit + HANG_SECONDS, "grace": limit + CALL_END_SECONDS}
    run.teller.say(voice_progress.calling(calls, LANES, limit))
    try:
        with run.teller.calls_ended(run.dir, calls):
            answer = _ask(run, progress, "run-round", "--max-wait-minutes", str(minutes), **limits)
    except _BUNDLED_ERRORS as exc:
        return f"run-round stopped part way ({type(exc).__name__})"
    ended = f"run-round ended with {_ended(answer.get('lines') or [])}"
    if not answer.get("ok"):
        return f"the calls did not all complete ({ended})"
    # all_slots_done also ends a round whose failed dials are done for good (round-runner.js).
    # How many were placed is in the record's calls: the reason carries no count.
    if len(voice_rounds.placed(run.dir)) < len(voice_rounds.round_slots(run.dir)):
        return f"not every planned call was placed ({ended})"
    return None


def _gather(run: Round, progress: _Progress) -> str | None:
    """The evidence judging needs, from the org and the recordings: None, or the step that
    failed (then nothing is judged: judging without evidence wastes money)."""
    placed = len(voice_rounds.placed(run.dir))
    run.teller.say(voice_progress.fetching(placed))
    steps = (
        ("gc-evidence", (), STEP_SECONDS),
        ("gc-latency-enrich", ("--download-recordings",), _enrich_seconds(placed)),
        ("evidence-pack", (), STEP_SECONDS),
    )
    for command, extra, timeout in steps:
        try:
            answer = _ask(run, progress, command, *extra, timeout=timeout)
        except _BUNDLED_ERRORS as exc:
            return f"{command} stopped ({type(exc).__name__})"
        if answer.get("ok") is not True:
            return f"{command} failed"
    return None


def _enrich_seconds(placed: int) -> int:
    """gc-latency-enrich's limit for a round of `placed` calls."""
    polls = math.ceil(placed / ENRICH_BATCH) * ENRICH_POLL_SECONDS
    return polls + ENRICH_RETRY_SECONDS + STEP_SECONDS


def _fetch_again(run: Round, progress: _Progress) -> None:
    """voice-judge's first step: Genesys's recordings downloaded again, and the evidence packed
    again from them, when Genesys's recording of a call left unjudged holds no sound
    (voice_audio.silent). A round kept such a file before vendor edit 16, when Genesys reported a
    recording ready and sent a few hundred bytes (2026-12-16, 6 of 25 calls): the judge got an
    empty buffer. Free: the org is only read. A download that fails is said and stops nothing: the
    judge then passes over the silent file for the caller's own recording."""
    placed = voice_rounds.placed(run.dir)
    judged = set(voice_rounds.judged(run.dir))
    silent = [s for s in placed if s not in judged and voice_audio.silent(run.dir, s)]
    if not silent:
        return
    run.teller.say(voice_progress.silent_again(len(silent)))
    for command, extra, timeout in (
        ("gc-latency-enrich", ("--download-recordings",), _enrich_seconds(len(placed))),
        ("evidence-pack", (), STEP_SECONDS),
    ):
        try:
            answer = _ask(run, progress, command, *extra, timeout=timeout)
        except _BUNDLED_ERRORS:
            answer = {}
        if answer.get("ok") is not True:
            run.teller.say(voice_progress.not_again(len(silent)))
            return


# --- judging under the cap ----------------------------------------------------------------------


def _room(run: Round, lost: float) -> int:
    """How many more calls the cap covers: what is left of it after this run's spend so far (every
    call at its recorded seconds, or the limit when not known; every judge cost on file; judging
    that left no file; less what the round held before this run), over the worst judge cost of
    one call (1.5 times the dearest seen, this round's included)."""
    worst = _worst(run)
    spent = voice_rounds.spent_usd(run.dir, run.prices, lost) - run.before
    left = run.cap + CAP_TOLERANCE_USD - spent
    if left < 0:
        return 0
    return JUDGE_BATCH if worst <= 0 else math.floor(left / worst)


def _worst(run: Round) -> float:
    """The worst judge cost of one call: 1.5 times the dearest seen, this round's included."""
    seen = [PastCall("", 0, cost) for cost in voice_rounds.judge_costs(run.dir)]
    return voice_cost.worst_judge_usd([*run.history, *seen], run.prices)


def _cost(result: dict) -> float:
    value = result.get("cost_usd")
    usable = isinstance(value, int | float) and not isinstance(value, bool)
    return float(value) if usable and math.isfinite(value) and value >= 0 else 0.0


def _failed_calls(answer: dict) -> dict[str, str]:
    """The calls round-judge says it failed to judge, each with its error when that is a code
    (judge_timeout, judge_error_server_error:503), else JUDGING_FAILED: never its words."""
    failed = {}
    for error in answer.get("errors") or []:
        slot, said = voice_rounds.obj(error).get("slot_id"), voice_rounds.obj(error).get("error")
        if isinstance(slot, str) and _SLOT_ID.fullmatch(slot):
            coded = isinstance(said, str) and _CODE.fullmatch(said)
            failed[slot] = said if coded else JUDGING_FAILED
    return failed


def _judged_file(run: Round, slot: object) -> bool:
    return (run.dir / voice_rounds.JUDGE / f"{slot}.json").is_file()


def _judge_batch(run: Round, batch: list[str], progress: _Progress) -> str | None:
    """round-judge of exactly these calls: None when it answered for them, each one it did not
    judge named in the progress with why; else why judging must stop. What judging of a call that
    got no judge file cost (its answer says) is added to the progress. Never an empty --slots:
    that judges every call of the round."""
    if not batch:
        raise ValueError("round-judge is never run without the calls to judge")
    try:
        with run.teller.calls_judged(run.dir, batch):
            answer = _ask(
                run, progress, "round-judge", "--slots", ",".join(batch), timeout=JUDGE_SECONDS
            )
    except _BUNDLED_ERRORS as exc:  # what this batch spent is not known: no batch may follow
        return f"round-judge stopped ({type(exc).__name__})"
    results = [result for result in answer.get("results") or [] if isinstance(result, dict)]
    failed = _failed_calls(answer)
    if answer.get("ok") is not True and not failed and not results:
        return "round-judge failed"  # refused as a command, naming no call
    left = [slot for slot in batch if not _judged_file(run, slot)]
    progress.lost_usd += _lost(run, left, results)
    progress.leave(left, JUDGING_FAILED, failed)
    return None


def _lost(run: Round, left: list[str], results: list[dict]) -> float:
    """What judging the calls `left` with no judge file cost: each at the cost round-judge's
    answer gives it, and one it gives none (the judge reports 0 for a call that broke after its
    paid passes ran) at one call's worst case, so the cap never admits a batch on spend it could
    not see."""
    said = {result.get("slot_id"): _cost(result) for result in results}
    worst = _worst(run)
    return math.fsum(said.get(slot) or worst for slot in left)


def _judge(run: Round, progress: _Progress, only: frozenset[str] | None = None) -> str | None:
    """The placed calls with no judge file yet, judged in the round's order: one at a time while
    the project has no judged call, then as many at a time as the cap covers, up to JUDGE_BATCH.
    A call whose judging failed is left unjudged and judging goes on. None, or why judging
    stopped, each call it left then named with that why."""
    done = set(voice_rounds.judged(run.dir))
    slots = [slot for slot in voice_rounds.placed(run.dir) if slot not in done]
    if only is not None:  # voice-calibrate: the calls its set names, none other
        slots = [slot for slot in slots if slot in only]
    start = batches = 0
    while start < len(slots):
        count = min(_size(run), len(slots) - start, _room(run, progress.lost_usd))
        why = STOPPED_AT_CAP if count <= 0 else None
        if why is None:
            batches += 1
            run.teller.say(voice_progress.judging(count, batches))
            why = _judge_batch(run, slots[start : start + count], progress)
        if why is not None:
            progress.leave([slot for slot in slots[start:] if not _judged_file(run, slot)], why)
            return why
        start += count
    return None


def _size(run: Round) -> int:
    """One call while neither the project's earlier rounds nor this one has a judged call, so
    the first judge cost is learnt before a batch is admitted on it; else JUDGE_BATCH."""
    calibrated = any(call.judge_usd is not None for call in run.history)
    return JUDGE_BATCH if calibrated or voice_rounds.judged(run.dir) else 1


# --- the closing steps --------------------------------------------------------------------------


def _only_unjudged(row: dict) -> bool:
    """Whether judge-lint's only finding on a call is that it has no judge file: such a call is
    the record's unjudged, named there with why, so it is no failure of judge-lint's."""
    errors = row.get("errors")
    return isinstance(errors, list) and bool(errors) and set(errors) == {MISSING_JUDGE}


def _lint_failure(answer: dict) -> str | None:
    rows = [row for row in answer.get("results") or [] if isinstance(row, dict)]
    failed = [row for row in rows if row.get("ok") is False]
    if failed and all(_only_unjudged(row) for row in failed):
        return None
    slots = [
        row["slot_id"]
        for row in failed
        if not _only_unjudged(row)
        and isinstance(row.get("slot_id"), str)
        and _SLOT_ID.fullmatch(row["slot_id"])
    ]
    return f"judge-lint failed for {', '.join(slots)}" if slots else "judge-lint failed"


def _closing(run: Round, progress: _Progress, command: str, *extra: str) -> str | None:
    progress.step = command
    try:
        answer = run.cli.run(MAIN, command, "--slug", run.ava, "--round", run.round_id, *extra)
    except _BUNDLED_ERRORS as exc:
        return f"{command} stopped ({type(exc).__name__})"
    if answer.get("ok") is True:
        return None
    return _lint_failure(answer) if command == "judge-lint" else f"{command} failed"


def _close(run: Round, progress: _Progress) -> None:
    """judge-lint, score and round-persist (each call's scores saved on its conversation), each
    run whatever the one before said (none of them spends money, and the record needs the
    scorecard). The bundled CLI's own report is not made: this tool's report (voice_report) is
    the one report a run writes."""
    run.teller.say(voice_progress.CLOSING)
    for command, extra in (
        ("judge-lint", ()),
        ("score", ()),
        ("round-persist", ("--confirm-apply",)),
    ):
        progress.stop(_closing(run, progress, command, *extra))


# --- the paid part ------------------------------------------------------------------------------


def _paid(run: Round, calls: int, progress: _Progress) -> None:
    progress.stop(_call(run, calls, progress))
    if not voice_rounds.placed(run.dir):
        return
    gathered = _gather(run, progress)
    if gathered is not None:
        progress.stop(gathered)
        progress.leave(voice_rounds.placed(run.dir), gathered)
        return
    progress.stop(_judge(run, progress))
    if voice_rounds.judged(run.dir):
        _close(run, progress)


def _judged_again(run: Round, progress: _Progress) -> None:
    """The round's calls with no judge file judged under the cap, then, once one of them was, the
    closing steps (the scorecard, the scores saved and the report hold every judged call)."""
    before = set(voice_rounds.judged(run.dir))
    _fetch_again(run, progress)
    progress.step = "round-judge"
    progress.stop(_judge(run, progress))
    if set(voice_rounds.judged(run.dir)) - before:
        _close(run, progress)


def spend(run: Round, calls: int) -> Spent:
    """The calls, the evidence, the judging and the closing steps. Each step runs whatever an
    earlier one said, unless it needs what that one failed to make. Nothing is raised: an
    interrupt stops the paid part where it is, and becomes its reason (the calls it left
    unjudged are named with no why of their own: nothing that reads a file runs after it)."""
    progress = _Progress()
    try:
        _paid(run, calls, progress)
    except KeyboardInterrupt:
        _interrupted(progress)
    return _spent(progress)


def judge_again(run: Round) -> Spent:
    """voice-judge's paid part: the calls the round left unjudged, judged under this run's cap,
    and the closing steps; no call is placed. Evidence is gathered again only when Genesys's
    recording of one of those calls holds no sound (_fetch_again). As spend, nothing is raised."""
    progress = _Progress(step="round-judge")
    try:
        _judged_again(run, progress)
    except KeyboardInterrupt:
        _interrupted(progress)
    return _spent(progress)


def judge_only(run: Round, only: frozenset[str] | None = None) -> Spent:
    """voice-calibrate's paid part: the round's calls with no judge file (those `only` names,
    when it names some) judged under the cap,
    then judge-lint and score, which spend nothing and write only the round folder. Never
    round-persist, which saves each call's scores on its conversation in the org: a calibration
    copy's calls were judged before, and are judged again only to be compared. As spend, nothing
    is raised."""
    progress = _Progress(step="round-judge")
    try:
        before = set(voice_rounds.judged(run.dir))
        progress.stop(_judge(run, progress, only))
        if set(voice_rounds.judged(run.dir)) - before:
            run.teller.say(voice_progress.CLOSING)
            for command in ("judge-lint", "score"):
                progress.stop(_closing(run, progress, command))
    except KeyboardInterrupt:
        _interrupted(progress)
    return _spent(progress)


def _interrupted(progress: _Progress) -> None:
    """An interrupt as the run's reason, after the reason it already had."""
    why = f"interrupted during {progress.step}"
    progress.reason = f"{progress.reason}; then {why}" if progress.reason else why


def _spent(progress: _Progress) -> Spent:
    return Spent(progress.reason, progress.lost_usd, dict(progress.unjudged))
