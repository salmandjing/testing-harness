"""The one command the Monitor page's server runs on `POST /refresh`: the project's `monitor`
snapshot, as you run it in a terminal (`th <project> monitor`). It is started the way the `th`
command starts (the package's `main`, imported), so a refusal reads as it does there.

The command is built from the project's own files and the server's start alone: the runner takes
no argument, so nothing from a request can reach its command line. It runs as a subprocess in its
own process group with a timeout (everything it started is stopped with it), in an environment
without any credential: the server never holds one, and the snapshot reads the org's credentials
file itself, as it always does. The runner keeps the snapshot while it runs, so the server stops
it, and all it started, on every way out. What stopped it is said in plain words: never a
traceback, never the raw stderr beyond its last plain line, never the path of a credentials
file, and a string shaped like a secret is hidden.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from testing_harness import page
from testing_harness.page import MONITOR_FILE
from testing_harness.serve import Outcome

__all__ = [
    "Outcome",
    "Refresh",
    "child_env",
    "command",
    "plain",
    "run",
    "runner",
    "without_credentials",
]

ROOT = Path(__file__).resolve().parents[2]  # the checkout: where `th` is run from
SOURCES = Path(__file__).resolve().parents[1]  # where this package is: the snapshot runs the same
TIMEOUT_S = 300  # an org read over ten days of calls takes a minute or two
STOP_WAIT_S = 5  # how long a stopped snapshot gets to end before it is killed
SAID_MAX = 300  # the longest answer the page shows
_ORG_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")  # a key the project file may hold
_HELD_PREFIXES = ("GENESYS_", "AVA_V2_", "AVA_HABITAT")
_HELD_WORDS = ("SECRET", "TOKEN", "API_KEY", "APIKEY", "PASSWORD", "PASSWD", "CREDENTIAL")
_PREFIXES = ("refused: ", "error: ")
_SECRETISH = re.compile(r"[A-Za-z0-9_\-+=/.]{32,}")
_ENV_FILE = re.compile(r"\S*\.env\b\S*", re.IGNORECASE)  # a credentials file, by any path
_ESCAPES = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
STOPPED = "The page server stopped while the snapshot ran."
NOT_WRITTEN = "The snapshot was taken, but the page could not be written again."
IN_TERMINAL = "run the monitor command in a terminal to see it"
# what `th` runs: the command line's entry point, with the arguments that follow it
ENTRY = "import sys; from testing_harness.cli import main; sys.exit(main(sys.argv[1:]))"


class Refused(ValueError):
    """The project's files name something the command will not run with."""


def command(path: Path, python: str = sys.executable) -> list[str]:
    """The snapshot's command line for the project at `path`: `monitor`, for the org the page's
    snapshot read when the project still has it (so a project with several orgs refreshes the
    one on the page), else with no org named."""
    snapshot = [python, "-c", ENTRY, str(path), "monitor"]
    org = _org_on_page(Path(path))
    return [*snapshot, "--org", org] if org else snapshot


def _org_on_page(path: Path) -> str | None:
    """The org key the snapshot beside the project names, when the project file holds that key;
    None when there is no snapshot, or it names none. Refused when the key is not a plain name."""
    try:
        project = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise Refused(f"the project file could not be read ({exc.strerror or 'no file'})") from exc
    except ValueError as exc:
        raise Refused("the project file is not valid JSON") from exc
    try:
        snapshot = json.loads((path.parent / MONITOR_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    org = snapshot.get("org") if isinstance(snapshot, dict) else None
    orgs = project.get("orgs") if isinstance(project, dict) else None
    if not isinstance(org, str) or not isinstance(orgs, dict) or org not in orgs:
        return None
    if not _ORG_KEY.fullmatch(org):
        raise Refused(f"the org key is not a plain name: {IN_TERMINAL}")
    return org


def runner(path: Path, timeout: int = TIMEOUT_S) -> Refresh:
    """The server's runner for the project at `path`: its files are read at each refresh, so a
    change made since the server started is seen. After a snapshot the page is written again
    from it, so the reload that follows shows it."""
    path = Path(path)
    cwd = ROOT if ROOT.is_dir() else path.parent
    return Refresh(lambda: command(path), cwd, timeout, after=lambda: page.render(path.parent))


class Refresh:
    """A runner that builds the command at each refresh and holds the snapshot while it runs:
    `stop` (the server's every way out) stops it and its process group, and refuses any after."""

    def __init__(
        self,
        argv: Callable[[], list[str]],
        cwd: Path,
        timeout: int = TIMEOUT_S,
        after: Callable[[], object] | None = None,
    ):
        self._argv = argv
        self._cwd = Path(cwd)
        self._timeout = timeout
        self._after = after
        self._lock = threading.Lock()
        self._running: subprocess.Popen | None = None
        self._stopped = False

    def __call__(self) -> Outcome:
        if self._stopped:
            return Outcome(False, STOPPED)
        try:
            argv = self._argv()
        except Refused as exc:
            return Outcome(False, _cut(_hidden(f"The snapshot was not run: {exc}")))
        outcome = run(argv, self._cwd, self._timeout, keep=self._keep)
        if self._stopped:
            return Outcome(False, STOPPED)
        if outcome.ok and self._after is not None:
            try:
                self._after()
            except (OSError, ValueError):
                return Outcome(False, NOT_WRITTEN)
        return outcome

    def _keep(self, proc: subprocess.Popen | None) -> bool:
        """Hold the running snapshot (None once it ended); False when the server has stopped."""
        with self._lock:
            if proc is not None and self._stopped:
                return False
            self._running = proc
            return True

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            proc = self._running
        if proc is not None:
            _end_group(proc)


def run(
    argv: list[str],
    cwd: Path,
    timeout: int = TIMEOUT_S,
    keep: Callable[[subprocess.Popen | None], bool] | None = None,
) -> Outcome:
    """Run the snapshot: ok with the time it ended, or what stopped it in plain words. `keep` is
    told the running snapshot and its end; when it refuses the snapshot, the snapshot is stopped."""
    try:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            env=child_env(os.environ),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
    except OSError as exc:
        return Outcome(False, f"The snapshot could not start: {exc.strerror or 'no such command'}")
    if keep is not None and not keep(proc):
        _stop(proc)
        return Outcome(False, STOPPED)
    try:
        _, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop(proc)
        return Outcome(False, f"The snapshot took over {_took(timeout)} and was stopped.")
    finally:
        if keep is not None:
            keep(None)
    if proc.returncode == 0:
        return Outcome(True, datetime.now(UTC).isoformat(timespec="seconds"))
    return Outcome(False, plain(err or "", proc.returncode))


def plain(stderr: str, code: int) -> str:
    """What stopped the snapshot, from its stderr: the last plain line, its prefix dropped; a
    traceback only as the exit code. Never the path of a credentials file, never a string shaped
    like a secret, never more than SAID_MAX characters."""
    if "Traceback (most recent call last)" in stderr:
        return f"The snapshot stopped on an unexpected error (exit {code}): {IN_TERMINAL}."
    lines = [_ESCAPES.sub("", line).strip() for line in stderr.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return f"The snapshot stopped (exit {code}) without saying why."
    last = "".join(c for c in lines[-1] if c.isprintable())
    for prefix in _PREFIXES:
        last = last.removeprefix(prefix)
    return _cut(_hidden("Couldn't take the snapshot: " + last))


def without_credentials(env: Mapping[str, str]) -> dict[str, str]:
    """A copy of `env` with no credential and no org setting: the snapshot's command sets what
    it needs from the org's credentials file, and the server holds none of it."""
    return {name: value for name, value in env.items() if not _held(name)}


def child_env(env: Mapping[str, str]) -> dict[str, str]:
    """The snapshot's environment: no credential (without_credentials), and this package on its
    path, so the snapshot runs the code the server runs."""
    held = without_credentials(env)
    known = [part for part in held.get("PYTHONPATH", "").split(os.pathsep) if part]
    return {**held, "PYTHONPATH": os.pathsep.join([str(SOURCES), *known])}


def _held(name: str) -> bool:
    upper = name.upper()
    return upper.startswith(_HELD_PREFIXES) or any(word in upper for word in _HELD_WORDS)


def _hidden(text: str) -> str:
    """`text` with no credentials file's path (said as "the credentials file") and no run of 32
    or more key characters (letters, digits and _ - + = / .) that mixes letters and digits: a
    client secret, a hex key or a base64 token, cut by / or . or not. An org id or a long path
    is hidden too: the terminal shows the full line when you run the snapshot there."""

    def judged(match: re.Match[str]) -> str:
        found = match.group(0)
        mixed = any(c.isalpha() for c in found) and any(c.isdigit() for c in found)
        return "[hidden]" if mixed else found

    return _SECRETISH.sub(judged, _ENV_FILE.sub("the credentials file", text))


def _cut(text: str) -> str:
    return text if len(text) <= SAID_MAX else text[: SAID_MAX - 1] + "…"


def _took(seconds: int) -> str:
    return f"{seconds} seconds" if seconds < 120 else f"{seconds // 60} minutes"


def _end_group(proc: subprocess.Popen) -> None:
    """Stop the snapshot's process group from another thread than the one waiting on it: SIGTERM,
    a moment to end, then SIGKILL for whatever is left (a grandchild deaf to SIGTERM too)."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + STOP_WAIT_S
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _stop(proc: subprocess.Popen) -> None:
    """Stop the snapshot and everything it started (its own process group)."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        try:
            proc.communicate(timeout=STOP_WAIT_S)
            return
        except subprocess.TimeoutExpired:
            continue
