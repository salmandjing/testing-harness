"""Where an SMS test keeps its rounds: what the customers and the AVA wrote lives in files under
the project's folder, never in project.json:

    sms/<ava>/<round>/plan.json                     what sms-round opened
    sms/<ava>/<round>/<scenario>-a<attempt>.json    one conversation
    sms/<ava>/<round>/brief-<scenario>-a<n>.md      a played conversation's customer brief
    sms/<ava>/<round>/judge-<scenario>-a<n>.md      its judge brief (sms-read)
    sms/<ava>/<round>/answer-<scenario>-a<n>.json   where the judge writes its answer

A conversation file holds the conversation as played and read back (its turns with the AVA's tools
and exit), its code checks, and its verdict once judged (None until then). Each is written whole
(durable.write_whole: a temporary file, then a rename) after every step, and the commands that
write one hold its own lock (conversation_lock), never the project's: several conversations of a
round can be played at once. A round is a folder R01, R02, ...: one per sms-round. The projects/
folder is gitignored, so nothing here reaches git."""

from __future__ import annotations

import fcntl
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from testing_harness.durable import write_whole
from testing_harness.project import Project, Record
from testing_harness.sms_ids import SMS_TEST_STAGE
from testing_harness.sms_state import SmsRefused

FOLDER = "sms"
PLAN = "plan.json"
ROUND = re.compile(r"R\d{2,3}")
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def ava_dir(folder: Path, ava: str) -> Path:
    return Path(folder) / FOLDER / ava


def round_dir(folder: Path, ava: str, round_id: str) -> Path:
    return ava_dir(folder, ava) / round_id


def rounds(folder: Path, ava: str) -> list[str]:
    """The AVA's round folders on disk, in order."""
    held = ava_dir(folder, ava)
    if not held.is_dir():
        return []
    return sorted(p.name for p in held.iterdir() if p.is_dir() and ROUND.fullmatch(p.name))


def next_round(folder: Path, ava: str) -> str:
    """The next round's id (R01 for the first), its folder made."""
    taken = [int(name[1:]) for name in rounds(folder, ava)]
    round_id = f"R{max(taken, default=0) + 1:02d}"
    round_dir(folder, ava, round_id).mkdir(parents=True)
    return round_id


def _name(scenario: str, attempt: int) -> str:
    return f"{_UNSAFE.sub('-', scenario).strip('-') or 'scenario'}-a{attempt}"


def file_of(folder: Path, ava: str, round_id: str, scenario: str, attempt: int) -> Path:
    return round_dir(folder, ava, round_id) / f"{_name(scenario, attempt)}.json"


def brief_of(folder: Path, ava: str, round_id: str, scenario: str, attempt: int) -> Path:
    return round_dir(folder, ava, round_id) / f"brief-{_name(scenario, attempt)}.md"


def judge_brief_of(folder: Path, ava: str, round_id: str, scenario: str, attempt: int) -> Path:
    return round_dir(folder, ava, round_id) / f"judge-{_name(scenario, attempt)}.md"


def answer_of(folder: Path, ava: str, round_id: str, scenario: str, attempt: int) -> Path:
    return round_dir(folder, ava, round_id) / f"answer-{_name(scenario, attempt)}.json"


def relative(folder: Path, path: Path) -> str:
    """The file's path from the project folder, as the plan and the record name it."""
    return path.relative_to(Path(folder)).as_posix()


def save(path: Path, data: dict) -> None:
    write_whole(path, json.dumps(data, indent=1) + "\n")


def load(path: Path) -> dict | None:
    """A conversation file, or None when it is gone or not one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def load_plan(folder: Path, ava: str, round_id: str) -> dict:
    """The round's plan, or SmsRefused naming the rounds there are."""
    if not ROUND.fullmatch(round_id):
        raise SmsRefused(f"--round names a round like R01, not {round_id!r}")
    plan = load(round_dir(folder, ava, round_id) / PLAN)
    if plan is None:
        known = [r for r in rounds(folder, ava) if (round_dir(folder, ava, r) / PLAN).is_file()]
        raise SmsRefused(
            f"no SMS round {round_id} of {ava} here: its rounds are {', '.join(known) or 'none'} "
            "(sms-round opens one)"
        )
    return plan


@contextmanager
def conversation_lock(path: Path) -> Iterator[None]:
    """Held while one command writes the conversation file `path`: a second command on the same
    conversation at once is refused (SmsRefused), and other conversations stay free."""
    held = path.with_name(f".{path.stem}.lock")
    held.parent.mkdir(parents=True, exist_ok=True)
    with held.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise SmsRefused(
                f"another command is working on {path.name} at once: wait for it, then run this "
                "again"
            ) from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def record_of(project: Project, ava: str, org: str, round_id: str) -> Record | None:
    """The latest SMS test record of the AVA's lane in `org` that names the round."""
    found = [
        r
        for r in project.lane_records(ava, org)
        if r.stage == SMS_TEST_STAGE and r.evidence.get("round") == round_id
    ]
    return found[-1] if found else None
