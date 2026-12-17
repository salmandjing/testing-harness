"""What a voice test is doing, said while it runs.
Each bundled command answers only when it ends, and the calls, the recordings and the judging take
minutes, so a Teller says each step as it starts and, while the calls are placed and while a batch
is judged, how many have ended or been judged, each line stamped with the time since the run began:
"[2:05] 3 of 6 calls ended."

It only observes. It never touches a bundled command's child, its arguments, its limits or its
output: it counts files in the round folder, which the runner writes as it goes, each file whole
(suite.js writeJson writes a temporary file, then renames it):

- calls/<slot>.json: a call that connected has ended and been saved (round-runner.js dialSlot,
  just before its call_end log line). It is what the record counts as placed, so the count and
  the result agree. A dial that never connected leaves failed/<slot>.json instead and is not
  counted as ended: the result names the calls not placed.
- judge/<slot>.json: that call is judged (unified-audio-judge.js judgeSlot, one file per call as
  its judging ends; a batch's calls are judged at once).

Its words carry counts, step names and the time only: never a conversation id, a word said on a
call, a path or a credential. Its own failure (a write that fails, a folder it cannot read, a
thread that cannot start) is caught, noted once through `warn`, and turns it off: the run goes on
exactly as it would without it. An interrupt (KeyboardInterrupt) is never caught here, so it
reaches the paid part as it always did. The watcher is a daemon thread that polls every
POLL_SECONDS, started around one blocking command and stopped on every way out of it (joined for
at most JOIN_SECONDS; as a daemon it never keeps the process alive). Nothing here prints: cli.py
gives the Teller its `write`."""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from testing_harness.voice_rounds import CALLS, JUDGE

POLL_SECONDS = 3.0
JOIN_SECONDS = 2.0
THREAD_NAME = "voice-progress"
CHECKING = "Checking the voice files and the dial-in path."
CLOSING = "Scoring the calls."
COPYING = "Copying the recordings."
RECORDS = "Reading each call's record in Genesys: {calls}."
REPORTING = "Writing the report."
_NOTE = "Progress lines stopped ({}); the run goes on."
_WORDS = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight"}

Write = Callable[[str], None]
Stop = Callable[[], bool]
Start = Callable[[Callable[[], None]], Stop]


# --- the words ----------------------------------------------------------------------------------


def stamp(seconds: float) -> str:
    """The time since the run began as [minutes:seconds], whole seconds rounded down."""
    whole = max(0, int(seconds))
    return f"[{whole // 60}:{whole % 60:02d}]"


def _calls(n: int) -> str:
    return f"{n} call" if n == 1 else f"{n} calls"


def _length(seconds: float) -> str:
    if seconds % 60:
        return f"{seconds:g} s"
    minutes = int(seconds // 60)
    return "1 minute" if minutes == 1 else f"{minutes} minutes"


def calling(calls: int, lanes: int, limit_seconds: float) -> str:
    """run-round's step: how many calls, how many at once, and how long each may run."""
    limit = _length(limit_seconds)
    if calls == 1:
        return f"Calling: 1 call, {limit} at most."
    if calls <= lanes:
        return f"Calling: {calls} calls at once, each {limit} at most."
    return f"Calling: {calls} calls, {_WORDS.get(lanes, lanes)} at a time, each {limit} at most."


def fetching(calls: int) -> str:
    """The evidence steps: gc-evidence, gc-latency-enrich (the recordings), evidence-pack."""
    return f"Fetching each call's evidence and recording: {_calls(calls)}."


def silent_again(calls: int) -> str:
    """voice-judge's first step when Genesys's recording of a call left unjudged held no sound."""
    if calls == 1:
        return "Genesys's recording of 1 call held no sound: downloading it again."
    return f"Genesys's recordings of {calls} calls held no sound: downloading them again."


def not_again(calls: int) -> str:
    if calls == 1:
        return "It could not be downloaded again: the judge hears the caller's own recording."
    return "They could not be downloaded again: the judge hears the caller's own recordings."


def judging(calls: int, batch: int) -> str:
    return f"Judging {_calls(calls)} (batch {batch})."


# --- what is counted ----------------------------------------------------------------------------


def _files(folder: Path) -> set[str]:
    """The stems of the JSON files in `folder`; none while it is not there."""
    return {path.stem for path in folder.glob("*.json")}


def call_files(round_dir: Path) -> Callable[[], int]:
    """The calls of the round that ended and were saved."""
    folder = round_dir / CALLS
    return lambda: len(_files(folder))


def judge_files(round_dir: Path, slots: Sequence[str]) -> Callable[[], int]:
    """Of these calls, those judged."""
    folder, wanted = round_dir / JUDGE, frozenset(slots)
    return lambda: len(_files(folder) & wanted)


# --- the watcher --------------------------------------------------------------------------------


def poll_thread(poll: Callable[[], None], seconds: float = POLL_SECONDS) -> Stop:
    """Calls `poll` every `seconds` on a daemon thread until the returned stop is called. The stop
    wakes it at once, waits at most JOIN_SECONDS for it, and says whether it ended."""
    stopped = threading.Event()

    def loop() -> None:
        while not stopped.wait(seconds):
            poll()

    thread = threading.Thread(target=loop, name=THREAD_NAME, daemon=True)
    thread.start()

    def stop() -> bool:
        stopped.set()
        thread.join(JOIN_SECONDS)
        return not thread.is_alive()

    return stop


class Teller:
    """Says a voice test's progress through `write`, each line stamped by `clock`. Without a
    `write` it says nothing and watches nothing (QUIET). Its own failure is noted once through
    `warn` (else `write`) and turns it off; it never raises but an interrupt."""

    def __init__(
        self,
        write: Write | None = None,
        *,
        warn: Write | None = None,
        clock: Callable[[], float] = time.monotonic,
        start: Start = poll_thread,
    ) -> None:
        self._write = write
        self._warn = warn if warn is not None else write
        self._clock = clock
        self._start = start
        self._lock = threading.Lock()
        self._on = write is not None
        self._began = 0.0
        if self._on:
            try:
                self._began = clock()
            except Exception as exc:  # the observer's own failure never reaches the run
                self.failed(exc)

    @property
    def on(self) -> bool:
        return self._on

    def say(self, text: str) -> None:
        """One line, stamped."""
        if not self._on:
            return
        try:
            line = f"{stamp(self._clock() - self._began)} {text}"
            with self._lock:
                if self._on:
                    self._write(line)
        except Exception as exc:  # the observer's own failure never reaches the run
            self.failed(exc)

    def watching(self, count: Callable[[], int], total: int, verb: str) -> _Watch:
        """Around one blocking step: "<n> of <total> calls <verb>." each time `count` changes."""
        return _Watch(self, count, total, verb)

    def calls_ended(self, round_dir: Path, calls: int) -> _Watch:
        return self.watching(call_files(round_dir), calls, "ended")

    def calls_judged(self, round_dir: Path, slots: Sequence[str]) -> _Watch:
        return self.watching(judge_files(round_dir, slots), len(slots), "judged")

    def start(self, poll: Callable[[], None]) -> Stop:
        return self._start(poll)

    def failed(self, exc: Exception) -> None:
        """Turns the teller off, noting why once (the class only: a message may hold a path)."""
        with self._lock:
            if not self._on:
                return
            self._on = False
        with contextlib.suppress(Exception):  # nothing is left to note the note's own failure
            self._warn(_NOTE.format(type(exc).__name__))


class _Watch:
    """While the step it is entered around runs, says the count each time it changes, from 0, and
    once more as the step ends, however it ends: after an interrupt the runner lets its live calls
    end before it stops, so the last count says how many did. Its exit never raises but an
    interrupt, and never swallows what the step raised."""

    def __init__(self, teller: Teller, count: Callable[[], int], total: int, verb: str) -> None:
        self._teller = teller
        self._count = count
        self._total = total
        self._verb = verb
        self._last = 0
        self._stop: Stop | None = None

    def poll(self) -> None:
        if not self._teller.on:
            return
        try:
            now = self._count()
        except Exception as exc:  # the observer's own failure never reaches the run
            self._teller.failed(exc)
            return
        if now != self._last:
            self._last = now
            self._teller.say(f"{now} of {_calls(self._total)} {self._verb}.")

    def __enter__(self) -> _Watch:
        if self._teller.on:
            try:
                self._stop = self._teller.start(self.poll)
            except Exception as exc:  # no thread: the step runs unwatched
                self._teller.failed(exc)
        return self

    def __exit__(self, kind, value, trace) -> bool:
        ended = True
        if self._stop is not None:
            try:
                ended = self._stop()
            except Exception as exc:
                self._teller.failed(exc)
                ended = False
        if ended:  # only once the thread is gone, so two polls never race
            self.poll()
        return False


QUIET = Teller()
