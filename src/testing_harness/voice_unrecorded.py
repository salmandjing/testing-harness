"""Which Voice test record holds a round, and the rounds no record holds. A voice test killed
outright (a SIGKILL, the machine stopping) leaves its round's calls on disk and no record, so
they are in no spend figure: voice-estimate names each such round, with the calls it placed, but
never the round of a voice test still running (the voice lock names it: its record comes as it
ends). It reads the project, the lock file and the voice folder only."""

from __future__ import annotations

import shlex
from datetime import datetime
from pathlib import Path, PurePosixPath

from testing_harness import voice_audio, voice_lock, voice_plan, voice_rounds
from testing_harness.project import STATE_DIR, Project, Record
from testing_harness.voice_ids import VOICE_TEST_STAGE


def names_round(found: dict, round_id: str) -> bool:
    """Whether a Voice test record is one of this round: it says so (`round`), or its recordings
    folder is the round's (voice/recordings/<ava>/<round>, or the round's own
    rounds/<round>/recordings)."""
    if found.get("round") == round_id:
        return True
    held = found.get("recordings")
    parts = PurePosixPath(held).parts if isinstance(held, str) else ()
    return parts[-1:] == (round_id,) or parts[-2:] == (round_id, voice_audio.RECORDINGS)


def record_of(project: Project, ava: str, org: str, round_id: str) -> Record | None:
    """The latest Voice test record of the AVA's lane in `org` that holds the round."""
    found = [
        record
        for record in project.lane_records(ava, org)
        if record.stage == VOICE_TEST_STAGE
        and isinstance(record.evidence, dict)
        and names_round(record.evidence, round_id)
    ]
    return found[-1] if found else None


def unrecorded(project: Project, ava: str, workspace: Path) -> list[tuple[str, int]]:
    """The AVA's rounds with calls placed and no Voice test record holding them, in any of the
    project's orgs (its voice folder serves one org at a time), each with its calls placed. The
    round a voice test running now plays is left out (playing_since): its record comes as it
    ends."""
    rounds = voice_plan.voice_dir(workspace, ava) / voice_plan.ROUNDS
    if not rounds.is_dir():
        return []
    since = playing_since(workspace.parent / STATE_DIR, ava)
    found = []
    for round_dir in sorted(path for path in rounds.glob("R*") if path.is_dir()):
        placed = voice_rounds.placed(round_dir)
        held = any(record_of(project, ava, org, round_dir.name) for org in project.orgs)
        playing = since is not None and round_dir.stat().st_mtime >= since.timestamp()
        if placed and not held and not playing:
            found.append((round_dir.name, len(placed)))
    return found


def playing_since(state_dir: Path, ava: str) -> datetime | None:
    """When the voice test of `ava` that holds the project now began (voice_lock.running_now),
    or None when none does. A round whose folder changed since then is
    that test's: an earlier run never touches it again. The voice folder sits in the project's
    folder, beside its state folder `state_dir`."""
    holder = voice_lock.running_now(state_dir)
    if not _voice_test_of(str(holder.get("command") or ""), ava):
        return None
    try:
        since = datetime.fromisoformat(str(holder.get("since")))
    except ValueError:
        return None
    return since if since.tzinfo is not None else None


def _voice_test_of(command: str, ava: str) -> bool:
    """Whether the lock's command is a voice test of `ava` (cli_voice names it so)."""
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    if words[:1] != ["voice-test"] or "--ava" not in words:
        return False
    at = words.index("--ava") + 1
    return words[at : at + 1] == [ava]


def said(project: Project, ava: str, workspace: Path) -> list[str]:
    """One line for each round no record holds (unrecorded), as voice-estimate says it."""
    return [
        f"voice round {round_id} of {ava}: {placed} call{'' if placed == 1 else 's'} placed and "
        "no Voice test record names it (its run ended with nothing recorded): they are in no "
        "spend figure"
        for round_id, placed in unrecorded(project, ava, workspace)
    ]
