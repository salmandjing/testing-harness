"""`monitor --watch MINUTES`: one process that takes a snapshot now and then every MINUTES until
Ctrl-C (connect, read, write, sleep), printing each round's line. Each new alert is printed by the
snapshot itself and raised here as a desktop notification on macOS, with the terminal bell
elsewhere or when that fails. A round that cannot read the org says why and the watch goes on.
Each round writes the watch's heartbeat (monitor_heartbeat): two rounds in a row that take no
snapshot raise one notification, a round that takes one again says so, and a failed round writes
the page again, so the page shows how the watch stands. Nothing is sent to a network address: no
email, no webhook. The clocks, the sleep, the notifier and the page's writer are parameters, so a
test runs instantly and never raises a notification."""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from testing_harness import monitor, monitor_heartbeat

NOTIFY_TIMEOUT_SECONDS = 10
# The AppleScript takes the title and the text as arguments (argv), so neither is ever part of
# the script: a quote or a command in an alert's words stays words.
SCRIPT = (
    "on run argv",
    "display notification (item 2 of argv) with title (item 1 of argv)",
    "end run",
)


def pause(seconds: float) -> None:
    time.sleep(seconds)


def tick() -> float:
    return time.monotonic()


def wall_now() -> datetime:
    return datetime.now(UTC)


def ring() -> None:
    """The terminal bell: the fallback when no desktop notification can be raised."""
    sys.stdout.write("\a")
    sys.stdout.flush()


def desktop_notify(
    title: str,
    text: str,
    *,
    run: Callable | None = None,
    platform: str | None = None,
    bell: Callable[[], None] | None = None,
) -> bool:
    """Raise a desktop notification on macOS (osascript, the words passed as arguments, never
    built into a shell string or the script); elsewhere, or when it fails, ring the terminal bell.
    True when the notification was raised."""
    if (platform or sys.platform) == "darwin":
        argv = ["osascript", *(part for step in SCRIPT for part in ("-e", step)), title, text]
        try:
            (run or subprocess.run)(
                argv, check=True, capture_output=True, timeout=NOTIFY_TIMEOUT_SECONDS
            )
            return True
        except (OSError, subprocess.SubprocessError):
            pass
    (bell or ring)()
    return False


def minutes_of(given: object) -> int:
    """MINUTES as a whole number of at least 1, else why not, in plain words."""
    try:
        minutes = int(str(given).strip())
    except ValueError:
        minutes = 0
    if minutes < 1:
        raise ValueError(f"--watch takes whole minutes, at least 1: got {given!r}")
    return minutes


def watch(
    take: Callable[[], object],
    folder: Path,
    every: object,
    *,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
    notify: Callable[[str, str], object] | None = None,
    wall: Callable[[], datetime] | None = None,
    repage: Callable[[], object] | None = None,
) -> int:
    """Take a snapshot (`take`, the `monitor` command's own path) now and then every `every`
    minutes, the wait counted from each round's start, until Ctrl-C ends it (exit 0). After each
    round, its new alerts (the snapshot it wrote in `folder`) are raised with `notify`, and the
    heartbeat says how the round went (`wall` its clock); a round that failed, or the first to
    take a snapshot after one that failed, writes the page again (`repage`): a snapshot writes it
    itself."""
    minutes = minutes_of(every)
    period = 60.0 * minutes
    rest, now, at = sleep or pause, clock or tick, wall or wall_now
    tell = notify or desktop_notify
    print(
        f"watching every {minutes} min: a snapshot now and then every {minutes} min; Ctrl-C ends it"
    )
    beat = monitor_heartbeat.begun(minutes, at())
    try:
        while True:
            started = now()
            beat = _beaten(take, folder, beat, at, tell, repage)
            rest(max(0.0, period - (now() - started)))
    except KeyboardInterrupt:
        _keep(folder, monitor_heartbeat.stopped(beat, at()))
        print("stopped watching")
        return 0


def _keep(folder: Path, beat: Mapping) -> None:
    """Write the heartbeat; one that cannot be written says why on stderr and the watch goes on,
    as a round whose snapshot could not be written does."""
    try:
        monitor_heartbeat.write(folder, beat)
    except OSError as exc:
        print(f"monitor: the watch's heartbeat was not written ({exc})", file=sys.stderr)


def _beaten(
    take: Callable[[], object],
    folder: Path,
    beat: Mapping,
    at: Callable[[], datetime],
    tell: Callable[[str, str], object],
    repage: Callable[[], object] | None,
) -> dict:
    """One round with its heartbeat: written as it begins (so the page the snapshot writes says
    when the next is due) and as it ends; its alerts told, or its failures once two in a row."""
    before = monitor_heartbeat.attempting(beat, at())
    _keep(folder, before)
    error = _round(take, before["every"])
    after = monitor_heartbeat.ended(before, at(), error)
    _keep(folder, after)
    if error is None:
        _tell(folder, tell)
    _tell_watch(before, after, tell)
    if repage is not None and (error is not None or before["failedInRow"]):
        repage()
    return after


def _tell_watch(before: Mapping, after: Mapping, tell: Callable[[str, str], object]) -> None:
    """Rounds in a row that took no snapshot are told once, at the FAILS_TO_TELL'th; the round
    that takes one after them is told too."""
    if after["failedInRow"] == monitor_heartbeat.FAILS_TO_TELL:
        tell("Monitor watch failing", monitor_heartbeat.failing_note(after))
    elif not after["failedInRow"] and before["failedInRow"] >= monitor_heartbeat.FAILS_TO_TELL:
        tell(
            "Monitor watch reading again", monitor_heartbeat.back_note(after, before["failedInRow"])
        )


def _round(take: Callable[[], object], minutes: int) -> str | None:
    """One snapshot; a round that fails (the org could not be read, a file could not be written)
    says why on stderr and the watch goes on. None when the snapshot was taken, else why not in
    the page's words (monitor_heartbeat.reason)."""
    try:
        take()
    except (OSError, ValueError, RuntimeError) as exc:
        print(
            f"monitor: {exc} (the watch goes on: the next snapshot in {minutes} min)",
            file=sys.stderr,
        )
        return monitor_heartbeat.reason(exc)
    return None


def _tell(folder: Path, notify: Callable[[str, str], object]) -> None:
    snap = monitor.read(folder) or {}
    alerts = snap.get("alerts") if isinstance(snap.get("alerts"), Mapping) else {}
    for alert in alerts.get("new") or []:
        notify(
            f"Monitor alert ({alert.get('severity')})", f"{alert.get('name')}: {alert.get('said')}"
        )
