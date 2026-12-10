"""The watch's heartbeat: `.state/monitor-watch.json`, written by `monitor --watch` alone, beside
the Monitor's other settings. It says how often the watch takes a snapshot, when its latest round
began, when it last took a snapshot, how many rounds in a row took none and why (in plain words,
never the org read's own message), and by when the next round is due. So a watch that fails, or
has stopped (a closed laptop, a closed terminal, a crash), never looks like a healthy one: the
page says how it stands. Times only; nothing of a call."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path

from testing_harness.monitor_lane import aware, moment
from testing_harness.org_readiness import DETAIL
from testing_harness.project import STATE_DIR

FILE = "monitor-watch.json"
VERSION = 1
FAILS_TO_TELL = 2  # rounds in a row that took no snapshot before a desktop notification
LATE_PERIODS = 2  # a watch with no round in two of its periods has stopped or is stuck
LATE_FLOOR = timedelta(minutes=5)  # never sooner: a slow read is not a stopped watch
STOPPED, LATE, FAILING, WATCHING = "stopped", "late", "failing", "watching"
# what the page is given of a running watch
SHOWN = ("every", "startedAt", "lastAttempt", "lastSuccess", "failedInRow", "lastError", "dueBy")
SAID_MAX = 300  # the longest reason the heartbeat keeps
ORG_UNREAD = "the org could not be read: "  # how a snapshot says an org read stopped it
_SECRETISH = re.compile(r"[A-Za-z0-9_\-+=/.]{32,}")
_ESCAPES = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def path(folder: Path) -> Path:
    return folder / STATE_DIR / FILE


def late_after(minutes: int) -> timedelta:
    """How long a watch of `minutes` may go without starting a round before it is late."""
    return max(LATE_PERIODS * timedelta(minutes=minutes), LATE_FLOOR)


def plain(said: str) -> str:
    """What stopped a snapshot, in plain words: its last plain line, an unread org said as
    "Couldn't read the org: ...", never a line with the org read's own message
    (org_readiness.DETAIL, the terminal's alone), a run shaped like a secret hidden, cut at
    SAID_MAX."""
    lines = [_ESCAPES.sub("", line).strip() for line in said.splitlines()]
    lines = [line for line in lines if line and not line.startswith(DETAIL)]
    if not lines:
        return "The snapshot stopped without saying why."
    last = "".join(c for c in lines[-1] if c.isprintable())
    if last.startswith(ORG_UNREAD):
        last = "Couldn't read the org: " + last[len(ORG_UNREAD) :]
    last = _hidden(last[:1].upper() + last[1:])
    return last if len(last) <= SAID_MAX else last[: SAID_MAX - 1] + "…"


def _hidden(text: str) -> str:
    """Any run of 32 or more key characters (letters, digits and _ - + = / .) that mixes letters
    and digits is hidden: a client secret, a hex key or a base64 token. An org id or a long path
    is hidden too: the terminal shows the full line."""

    def judged(match: re.Match[str]) -> str:
        run = match.group(0)
        mixed = any(c.isalpha() for c in run) and any(c.isdigit() for c in run)
        return "[hidden]" if mixed else run

    return _SECRETISH.sub(judged, text)


def reason(exc: BaseException) -> str:
    """Why a round took no snapshot, in plain words (plain): an unread org said so, a
    secret-shaped run hidden, cut short."""
    return plain(str(exc) or type(exc).__name__)


def begun(minutes: int, now: datetime) -> dict:
    """A watch that starts now, before its first round."""
    return {
        "version": VERSION,
        "every": minutes,
        "startedAt": now.isoformat(),
        "lastAttempt": None,
        "lastSuccess": None,
        "failedInRow": 0,
        "lastError": None,
        "dueBy": (now + late_after(minutes)).isoformat(),
        "stoppedAt": None,
    }


def attempting(beat: Mapping, now: datetime) -> dict:
    """The heartbeat as a round begins: when it began, and by when the next one is due."""
    due = now + late_after(beat["every"])
    return {**beat, "lastAttempt": now.isoformat(), "dueBy": due.isoformat()}


def ended(beat: Mapping, now: datetime, error: str | None) -> dict:
    """The heartbeat after a round: a snapshot taken (`error` None) clears the failures; one that
    was not counts one more, with why."""
    if error is None:
        return {**beat, "lastSuccess": now.isoformat(), "failedInRow": 0, "lastError": None}
    return {**beat, "failedInRow": beat["failedInRow"] + 1, "lastError": error}


def stopped(beat: Mapping, now: datetime) -> dict:
    """The heartbeat of a watch ended by Ctrl-C: you stopped it, so it is never said late."""
    return {**beat, "stoppedAt": now.isoformat()}


def state(beat: Mapping, now: datetime) -> str:
    """How the watch stands at `now`: stopped (Ctrl-C), late (no round by when one was due),
    failing (its latest round took no snapshot), else watching."""
    if beat.get("stoppedAt"):
        return STOPPED
    due = aware(beat.get("dueBy"))
    if due is not None and now > due:
        return LATE
    return FAILING if beat["failedInRow"] else WATCHING


def read(folder: Path) -> dict | None:
    """The heartbeat, or None when there is none or the file is not one."""
    try:
        held = json.loads(path(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return held if _is_beat(held) else None


def write(folder: Path, beat: Mapping) -> None:
    """Write the heartbeat whole, through a temp file of its own, so no reader sees half of one."""
    target = path(folder)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{FILE}.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(beat), indent=2) + "\n")
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def shown(folder: Path) -> dict | None:
    """What the page is given of a running watch (none once it was stopped): the heartbeat's
    times and failures, and `lateAfterMs`, how old a snapshot may be before the page says its
    age. The page says late itself once its own clock passes `dueBy`."""
    beat = read(folder)
    if beat is None or beat.get("stoppedAt"):
        return None
    late = late_after(beat["every"])
    return {
        **{key: beat.get(key) for key in SHOWN},
        "lateAfterMs": int(late.total_seconds() * 1000),
    }


def status_line(beat: Mapping | None, now: datetime) -> str | None:
    """One line on how the watch stands, or None when there is none or it was stopped."""
    if beat is None:
        return None
    standing = state(beat, now)
    if standing == STOPPED:
        return None
    every = f"every {beat['every']} min"
    if standing == LATE:
        since = moment(beat.get("lastAttempt") or beat["startedAt"])
        return (
            f"monitor --watch: no round since {since}, though it runs {every}: it has stopped or "
            "is stuck; start it again"
        )
    if standing == FAILING:
        return f"monitor --watch: {_failing(beat)}"
    if not beat.get("lastSuccess"):  # its first round, before any snapshot
        started = moment(beat["startedAt"])
        return (
            f"monitor --watch: started at {started} to take a snapshot {every}, and has taken "
            "none yet"
        )
    return f"monitor --watch: a snapshot {every}, the last at {moment(beat['lastSuccess'])}"


def failing_note(beat: Mapping) -> str:
    """The desktop notification's text when rounds in a row took no snapshot."""
    n = beat["failedInRow"]
    last = beat.get("lastSuccess")
    then = (
        f"The last snapshot is from {moment(last)}."
        if last
        else f"No snapshot yet since it started at {moment(beat['startedAt'])}."
    )
    return f"{n} rounds in a row took no snapshot: {beat['lastError']}. {then}"


def back_note(beat: Mapping, failed: int) -> str:
    """The desktop notification's text when a round took a snapshot after rounds that took none."""
    taken = moment(beat["lastSuccess"])
    return f"A snapshot was taken at {taken} after {failed} rounds that took none."


def _failing(beat: Mapping) -> str:
    n = beat["failedInRow"]
    rounds = "the last round" if n == 1 else f"the last {n} rounds"
    latest = f"the latest at {moment(beat['lastAttempt'])}: {beat['lastError']}"
    last = beat.get("lastSuccess")
    then = (
        f"the last snapshot it took was at {moment(last)}"
        if last
        else f"it has taken none since it started at {moment(beat['startedAt'])}"
    )
    return f"{rounds} took no snapshot ({latest}); {then}"


def _is_beat(value: object) -> bool:
    """A heartbeat this version wrote: whole minutes, a start, and a count of failures."""
    if not isinstance(value, Mapping) or value.get("version") != VERSION:
        return False
    every, failed = value.get("every"), value.get("failedInRow")
    return (
        isinstance(every, int)
        and every >= 1
        and isinstance(failed, int)
        and isinstance(value.get("startedAt"), str)
        and aware(value.get("startedAt")) is not None
    )
