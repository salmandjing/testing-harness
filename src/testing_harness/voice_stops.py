"""How a voice command that writes to the org stops when it is cut short.

A terminate and a hang-up are taken as Ctrl-C. With the operating system's default, SIGTERM and
SIGHUP end the process on the spot: closing the terminal or stopping a background command would
leave the org changed and nothing recorded, and a voice runner calling on. While such a command
runs (as_interrupts), both raise Terminated, a KeyboardInterrupt, so every path that records an
interrupt records these too, and the voice runner is told to stop as on Ctrl-C. A SIGKILL cannot
be caught: the lock file still names the command (voice_lock).

A command that stopped after it wrote to the org raises Stopped, carrying the project with the
record of what it did, so the command line writes that record before it exits."""

from __future__ import annotations

import signal
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from testing_harness.project import Project

# The signals taken as an interrupt: a terminate (a stopped background command) and a hang-up
# (the terminal closed).
TAKEN = tuple(
    sig for sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGHUP", None)) if sig
)


class Terminated(KeyboardInterrupt):
    """SIGTERM or SIGHUP, raised as an interrupt; its words name the signal."""


def _raise_terminated(signum: int, _frame: object) -> None:
    raise Terminated(signal.Signals(signum).name)


@contextmanager
def as_interrupts() -> Iterator[None]:
    """While the block runs, a terminate or a hang-up raises Terminated where the command is;
    the handlers it found are put back after. Outside the main thread, where Python takes no
    signal handler, the block runs as it is."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = {sig: signal.getsignal(sig) for sig in TAKEN}
    for sig in TAKEN:
        signal.signal(sig, _raise_terminated)
    try:
        yield
    finally:
        for sig, handler in previous.items():
            # None: a handler not set from Python, which the default stands for
            signal.signal(sig, signal.SIG_DFL if handler is None else handler)


class Stopped(RuntimeError):
    """A command stopped after it wrote to the org, its stop recorded: the command line writes
    `project` (None when not even the record could be made: the report alone says what it did),
    prints `report` and exits 2. What stops it after its write (an interrupt, a terminate or a
    hang-up, a fault) is the cause."""

    def __init__(self, message: str, project: Project | None, report: list[str]) -> None:
        super().__init__(message)
        self.project = project
        self.report = report


def stopped_reason(exc: BaseException, doing: str) -> str:
    """Why a run stopped by `exc` while `doing` (its words follow), as its record says it:
    "interrupted (...)" for an interrupt (Ctrl-C, or a terminate or hang-up taken as one),
    "stopped (...)" for a fault, naming the exception and its words."""
    said = type(exc).__name__ + (f": {exc}" if str(exc) else "")
    return f"{stopped_verb(exc)} ({said}) {doing}"


def stopped_verb(exc: BaseException) -> str:
    """ "interrupted" for an interrupt, "stopped" for a fault, as stopped_reason says it."""
    return "stopped" if isinstance(exc, Exception) else "interrupted"


def stop_said(what: str, exc: BaseException, then: str) -> str:
    """What a command stopped by `exc` after it asked the org for `what` says as it ends (the
    Stopped's message, exit 2), and what to do `then`."""
    verb = stopped_verb(exc)
    return f"the {what} was {verb} after it asked the org for it, and recorded so: {then}"
