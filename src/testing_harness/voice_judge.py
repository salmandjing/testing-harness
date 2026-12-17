"""voice-judge: the calls a voice test placed in one round and left unjudged, judged under a
dollar cap you type, with no call placed. It spends OpenAI credit on judging only, then closes the
round as voice-test does (judge-lint, score, round-persist, which saves each call's scores on its
conversation in the test org, and the report) and appends a Voice test record of the round. That
record is marked `judgingOnly` and its cost is this run's judging alone: the round's calls are the
earlier run's, so what voice tests have cost (voice_spent) counts no call, call second or judging
twice.

Refused, with nothing run and nothing recorded (VoiceRefused, a ValueError): a production org
(cli_voice.py refuses it first), voice testing not on for the AVA in that org, a round id not like
R01, a round with no plan in the AVA's voice folder, one no Voice test record of this AVA in this
org names (rounds are per AVA, not per org: the record says in which org its calls were placed), one
with no call left to judge, calls whose evidence was never gathered (the run stopped before judging,
and judging without it wastes money), a missing or unusable cap, or one below a call's judging at
its worst case, and no usable OpenAI key.

Judging is voice_spend's (judge_again): the calls with no judge file, in the round's order, each
batch admitted while what is left of this run's cap covers its worst case, a call whose judging
failed left unjudged with its code. Never a call with a judge file: round-judge with --slots
judges a named call again. When Genesys's recording of a call left unjudged holds no sound (a
round kept such a file before vendor edit 16), the recordings are downloaded and the evidence
packed again first, for free; a failure there is said and the judge hears the caller's own
recording. Modules return lines; only cli_voice.py prints."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from testing_harness import (
    voice_audio,
    voice_cli,
    voice_cost,
    voice_plan,
    voice_progress,
    voice_report,
    voice_results,
    voice_rounds,
    voice_spend,
    voice_state,
    voice_test,
)
from testing_harness.project import Project, Record
from testing_harness.session import Session
from testing_harness.voice_cli import VoiceRefused, VoiceRunner
from testing_harness.voice_cost import CAP_TOLERANCE_USD, PastCall
from testing_harness.voice_ids import VOICE_TEST_STAGE
from testing_harness.voice_plan import Planned
from testing_harness.voice_progress import QUIET, Teller
from testing_harness.voice_spend import Spent
from testing_harness.voice_unrecorded import record_of

ROUND_ID = re.compile(r"R\d{2,3}")  # as round-plan names a round (voice_test checks the same)
WORST = "1.5 times the dearest judge cost seen"  # a call's judging at its worst case


@dataclass(frozen=True)
class Left:
    """A round voice-judge may judge: its folder, the latest Voice test record of the AVA in the
    org that names it, and the calls it left unjudged, in the round's order."""

    dir: Path
    record: Record
    slots: tuple[str, ...]


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _up(usd: float) -> str:
    """An amount rounded up to the cent, so "at least" is enough."""
    return voice_cost.up_to_cent(usd)


def left(project: Project, ava: str, org: str, *, workspace: Path, round_id: str) -> Left:
    """The round voice-judge would judge, or VoiceRefused saying why there is none. Reads the
    project and the voice folder only."""
    if voice_state.enabled(project, ava, org) is None:
        raise VoiceRefused(f"voice testing is not on for {ava} in {org}: voice-enable turns it on")
    if not ROUND_ID.fullmatch(round_id):
        raise VoiceRefused(f"--round names a round like R01, not {round_id!r}")
    rounds = voice_plan.voice_dir(workspace, ava) / voice_plan.ROUNDS
    round_dir = rounds / round_id
    if not voice_rounds.round_slots(round_dir):
        known = sorted(p.name for p in rounds.glob("R*") if voice_rounds.round_slots(p))
        raise VoiceRefused(
            f"no round {round_id} of {ava} in the voice folder: its rounds are "
            f"{', '.join(known) or 'none'}"
        )
    record = record_of(project, ava, org, round_id)
    if record is None:
        raise VoiceRefused(
            f"no Voice test record of {ava} in {org} names round {round_id}: voice-judge judges "
            "only a round whose calls a voice test placed in that org"
        )
    return Left(round_dir, record, tuple(_unjudged(round_dir, round_id, ava)))


def _unjudged(round_dir: Path, round_id: str, ava: str) -> list[str]:
    """The placed calls with no judge file, refused when there are none or when their evidence
    was never gathered."""
    placed = voice_rounds.placed(round_dir)
    done = set(voice_rounds.judged(round_dir))
    slots = [slot for slot in placed if slot not in done]
    if not slots:
        each = f"each of its {len(placed)} placed calls has a verdict" if placed else "none placed"
        raise VoiceRefused(f"round {round_id} of {ava} has no call left to judge: {each}")
    evidence = round_dir / voice_rounds.EVIDENCE
    if any(not (evidence / f"{slot}.md").is_file() for slot in slots):
        raise VoiceRefused(
            f"round {round_id}'s evidence was never gathered (its run stopped before judging), "
            "and judging without it wastes money: voice-judge judges only calls whose evidence "
            "was gathered"
        )
    return slots


# --- the cap ------------------------------------------------------------------------------------


def _worst(history: list[PastCall], prices: dict) -> float:
    return voice_cost.worst_judge_usd(history, prices)


def _covers(cap: float, history: list[PastCall], prices: dict) -> None:
    """Refuse a cap below one call's judging at its worst case: nothing could be judged."""
    worst = _worst(history, prices)
    if cap + CAP_TOLERANCE_USD < worst:
        raise VoiceRefused(
            f"--max-usd {cap:.2f} USD does not cover judging one call at its worst case "
            f"({_up(worst)} USD, {WORST}): raise it to at least {_up(worst)} USD"
        )


def cap_from(
    project: Project,
    ava: str,
    org: str,
    *,
    workspace: Path,
    round_id: str,
    typed: str | None,
    today: date,
) -> float:
    """--max-usd as typed, once the round is one voice-judge may judge and the cap covers one
    call's judging at its worst case. Without it, refused naming the calls left and the most
    judging them can cost, so you can choose a cap: free, it reaches no org and no OpenAI."""
    held = left(project, ava, org, workspace=workspace, round_id=round_id)
    prices, _ = voice_cost.prices(today)
    history = voice_plan.history(workspace, ava)
    if typed is None:
        calls = len(held.slots)
        most = calls * _worst(history, prices)
        raise VoiceRefused(
            f"voice-judge needs --max-usd: the most you agree to spend judging the "
            f"{_count(calls, 'call')} round {round_id} left unjudged "
            f"({', '.join(held.slots)}), at most {_up(most)} USD at their worst case (each at "
            f"{WORST})"
        )
    cap = voice_test.cap_from(typed)
    _covers(cap, history, prices)
    return cap


# --- the run ------------------------------------------------------------------------------------


def _scenario(folder: Path, uat_id: str) -> dict:
    """A voice scenario as round-judge reads it from the voice folder; its id alone when the file
    is gone or holds another (round-judge then names the call uat_unknown)."""
    found = voice_rounds.read(folder / voice_plan.UATS / f"{uat_id}.json")
    return found if found is not None and found.get("id") == uat_id else {"id": uat_id}


def _played(held: Left, folder: Path) -> Planned:
    """What the round played, as a plan: its scenarios in the round's order, each slot a call,
    and the version, attempts and edited set its record says (the round plan's version, else)."""
    slots = voice_rounds.round_slots(held.dir)
    ids = list(dict.fromkeys(str(s.get("uat_id")) for s in slots if s.get("uat_id")))
    found = held.record.evidence
    attempts = found.get("attempts")
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 1:
        numbers = [s.get("attempt") for s in slots if isinstance(s.get("attempt"), int)]
        attempts = max(numbers, default=1)
    plan = voice_rounds.read(held.dir / voice_rounds.PLAN) or {}
    version = voice_rounds.text(found.get("version")) or voice_rounds.text(plan.get("ava_version"))
    calls = tuple(str(s.get("uat_id")) for s in slots)
    return Planned(
        scenarios=tuple(_scenario(folder, uat_id) for uat_id in ids),
        calls=calls,
        attempts=attempts,
        edited=found.get("setEdited") is True,
        version=version or "",
        counts=dict(Counter(calls)),  # each scenario's calls as the round placed them
    )


def _estimate(calls: int, history: list[PastCall], prices: dict) -> voice_cost.Estimate:
    """What judging `calls` calls should cost (each at the mean judge cost seen, else the
    expected default), and at most (each at its worst case)."""
    expected = calls * voice_cost.judge_usd(history, prices)
    most = max(expected, calls * _worst(history, prices))
    return voice_cost.Estimate(calls, expected, expected, most, most, ())


def _copies(home: Path, ava: str, round_dir: Path, keys) -> dict[str, str]:
    """Each call's listenable copy the voice test already made (voice_audio.publish), by slot:
    none is made again, and the record names only one that is there."""
    folder = voice_audio.visible_folder(ava, round_dir.name)
    if folder is None or voice_audio.refusal(ava, keys) is not None:
        return {}
    found = {}
    for slot in voice_rounds.placed(round_dir):
        for suffix in (voice_audio.MP3, voice_audio.WAV):
            path = f"{folder}/{slot}{suffix}"
            held = home / path
            if voice_audio.AUDIO_PATH.fullmatch(path) and held.is_file() and not held.is_symlink():
                found[slot] = path
                break
    return found


def run(
    project: Project,
    ava: str,
    session: Session,
    cli: VoiceRunner,
    *,
    root: Path,
    workspace: Path,
    round_id: str,
    max_usd: float,
    at: str,
    today: date,
    teller: Teller = QUIET,
) -> tuple[Project, list[str]]:
    """The calls round `round_id` left unjudged, judged under `max_usd`, and the round's record;
    `teller` says its progress as it runs."""
    voice_state.refuse_production(project, session.org)
    voice_test.refuse_cap(max_usd)
    held = left(project, ava, session.org, workspace=workspace, round_id=round_id)
    voice_test.same_org(project, ava, session)
    voice_cli.openai_key(root)
    prices, _ = voice_cost.prices(today)
    history = voice_plan.history(workspace, ava)
    _covers(float(max_usd), history, prices)
    folder = voice_plan.voice_dir(workspace, ava)
    # From here money is spent, and every outcome is recorded.
    before = voice_rounds.spent_usd(held.dir, prices)
    this = voice_spend.Round(
        cli, ava, folder, round_id, float(max_usd), prices, tuple(history), teller, before=before
    )
    spent = voice_spend.judge_again(this)
    return _recorded(project, session, this, held, spent, workspace=workspace, at=at, today=today)


def _recorded(
    project: Project,
    session: Session,
    this: voice_spend.Round,
    held: Left,
    spent: Spent,
    *,
    workspace: Path,
    at: str,
    today: date,
) -> tuple[Project, list[str]]:
    """The round's Voice test record of this judging, appended, and the lines to print."""
    home = workspace.parent
    voice_test.read_records(session, held.dir, this.teller)
    audio = _copies(home, this.ava, held.dir, project.avas)
    recorded = voice_results.recordings(held.dir, home, audio) or (None, 0)
    done = set(voice_rounds.judged(held.dir))
    unjudged = [slot for slot in voice_rounds.placed(held.dir) if slot not in done]
    evidence, passed = voice_results.evidence(
        held.dir,
        _played(held, this.folder),
        estimate=_estimate(len(held.slots), list(this.history), this.prices),
        cap_usd=this.cap,
        prices=this.prices,
        unjudged=unjudged,
        dropped=_dropped(held.record),
        report=voice_report.planned(this.ava, held.dir.name),
        reason=spent.reason,
        extra_judge_usd=spent.lost_usd,
        recordings=recorded[0],
        audio=audio,
        why=spent.unjudged,
        judging_only=list(held.slots),
        goldens=voice_plan.goldens(this.ava, workspace),
    )
    # the test set the round was played against, not the file as it is now
    played = held.record.evidence.get("testSet") if held.record is not None else None
    evidence = {**evidence, "testSet": played or voice_plan.test_set(workspace, this.ava)}
    # the line the round's calls were placed on, as that run kept it, else the line now
    spoke = held.record.evidence.get("lineSpeech") if held.record is not None else None
    spoke = spoke or voice_state.line_speech(project, this.ava, session.org)
    evidence = {**evidence, **({"lineSpeech": dict(spoke)} if spoke else {})}
    this.teller.say(voice_progress.REPORTING)
    ref, made = voice_report.before_record(
        project, this.ava, session.org, evidence, workspace=workspace, at=at,
        status="pass" if passed else "fail",
    )  # fmt: skip
    evidence = {**evidence, "report": ref}
    after, _ = voice_state.append(
        project, this.ava, session, at=at, stage=VOICE_TEST_STAGE, passed=passed,
        evidence=evidence,
    )  # fmt: skip
    notes: list[str] = []
    line = voice_test.spent_so_far(after, today, this.ava, session.org, notes)
    result, *rest = voice_results.lines(evidence, "pass" if passed else "fail", recorded[1], line)
    return after, [result, *[f"  {note}" for note in notes], *rest, *made]


def _dropped(record: Record) -> list[str]:
    """The scenarios the round's voice test dropped for the cap: a round never reads as passed
    by a judging run when the run that placed its calls left scenarios out."""
    held = record.evidence.get("dropped")
    return [item for item in held if isinstance(item, str)] if isinstance(held, list) else []
