"""One voice command at a time on a project. A voice command reads the project file at its start
and appends its record at its end, minutes later for a test, so two that ran at once could place
calls for the same AVA twice, or lose a record. Every voice command that writes (the project
file, the voice folder or the org) holds this lock while it runs. A second one is refused at
once, naming the command that holds the lock and since when; it wrote nothing, so nothing is
lost. The commands that only read (voice-estimate, voice-golden's listing, voice-report, the scan
and the cleanup listing) never take it.

The lock is an advisory flock on a file in the project's state folder: the operating system
releases it when the holder's process ends, however it ends, so a killed command never leaves the
project locked. What the holder wrote into the file stays there when it was killed outright, so
voice-estimate can tell a voice test still running from one that was killed (voice_unrecorded)."""

from __future__ import annotations

import fcntl
import json
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

LOCK_FILE = "voice.lock"
_HOLDER_BYTES = 4096
# How long a refused command waits for a holder that took the lock a moment ago to name itself.
_HOLDER_READS = 5
_HOLDER_WAIT_SECONDS = 0.05


class VoiceBusy(RuntimeError):
    """Another voice command holds the project: this one wrote nothing."""


@contextmanager
def held(state_dir: Path, command: str, *, org_write: bool = False) -> Iterator[dict]:
    """Hold the project whose state folder is `state_dir` while the block runs; VoiceBusy at once
    when another voice command holds it. The holder writes what it is (`command`, its process,
    since when and whether it writes to an org) into the lock file, so the one refused can say
    who to wait for, and clears it as it ends: one killed outright leaves it there. Yields what
    the holder wrote."""
    state_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(state_dir / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise VoiceBusy(_busy(fd)) from None
        since = datetime.now(UTC).isoformat(timespec="seconds")
        mine = {"command": command, "pid": os.getpid(), "since": since, "orgWrite": org_write}
        _rewrite(fd, json.dumps(mine))
        try:
            yield mine
        finally:
            _rewrite(fd, "")
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def holder(state_dir: Path) -> dict:
    """What the lock file says now, read without taking the lock: the voice command holding the
    project, or one killed outright while it held it; {} when none."""
    try:
        fd = os.open(state_dir / LOCK_FILE, os.O_RDONLY)
    except FileNotFoundError:
        return {}
    try:
        return _holder(fd)
    finally:
        os.close(fd)


def running_now(state_dir: Path, *, alive: Callable[[object], bool] | None = None) -> dict:
    """The voice command holding the project now, as its lock names it: {} when none does, or
    when the one it names was killed outright."""
    found = holder(state_dir)
    return found if found.get("command") and (alive or _alive)(found.get("pid")) else {}


def _rewrite(fd: int, text: str) -> None:
    os.ftruncate(fd, 0)
    os.lseek(fd, 0, os.SEEK_SET)
    os.write(fd, text.encode())


def _busy(fd: int) -> str:
    """Why a command is refused: who holds the project, as its lock file says. A holder that
    took the lock a moment ago may not have written itself in yet: read again briefly, then call
    it "another voice command"."""
    found: dict = {}
    for _ in range(_HOLDER_READS):
        found = _holder(fd)
        if found:
            break
        time.sleep(_HOLDER_WAIT_SECONDS)
    command, since = found.get("command"), found.get("since")
    named = f"`{command}` (process {found.get('pid')}, " if command else "another voice command ("
    when = f"since {since}{_ago(since)}" if since else "just started"
    return (
        f"{named}{when}) is running on this project, so this command was refused and wrote "
        "nothing: run it again once that one ends. voice-estimate and voice-report work meanwhile"
    )


def _holder(fd: int) -> dict:
    os.lseek(fd, 0, os.SEEK_SET)
    try:
        found = json.loads(os.read(fd, _HOLDER_BYTES).decode() or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _ago(since: str) -> str:
    try:
        seconds = (datetime.now(UTC) - datetime.fromisoformat(since)).total_seconds()
    except (TypeError, ValueError):
        return ""
    if seconds < 0:
        return ""
    return f", {int(seconds)} s ago" if seconds < 120 else f", {int(seconds // 60)} min ago"


def _alive(pid: object) -> bool:
    """Whether a process `pid` runs now (another user's counts)."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
