"""The life of the Monitor page's server: `view` starts one per project in the background when
none is alive and opens the page from it; `.state/serve.json` holds its port, process and start
time, never its token; it stops after 8 hours, on `view --stop` or at a restart, and `view`
starts it again when it is gone. When it cannot start, `view` opens the page from its file
(NotServed says why).

`view` opens the page through a one-time key (serve.py: the tab's session cookie). The server
hands keys over in `.state/serve-key`, a file only your user can read (0600, like serve.json and
serve.log): a reader takes the key by renaming the file away, so no two readers get the same
one, and the server writes a new key within a moment. A file and not a socket: a Unix socket's
path is capped at 104 bytes on macOS, which a project's folder can pass, and your own user can
read the org's credentials file beside it anyway. The key works once, and the server forgets
every key when it stops.

A process is stopped only when its command line shows it is this project's server: a record left
by a server that died never gets another process killed. Starting holds a lock in the state
folder, so two `view`s at once start one server. Run as `python -m testing_harness.serve_process
<project.json>`, it is the server: it binds, writes the record, serves until its 8 hours are up
or it is stopped, then removes the record it wrote.
"""

from __future__ import annotations

import contextlib
import fcntl
import http.client
import itertools
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from testing_harness import serve, serve_refresh
from testing_harness.project import STATE_DIR

RECORD = "serve.json"
LOG = "serve.log"  # the server's stderr: why it stopped as it started
LOCK = "serve.lock"
KEY = "serve-key"  # the one-time key a reader takes (claim_key)
PORT = "serve-port"  # the last port, kept after a stop: a restarted server tries it first
KEY_WAIT_S = 2.0
MODULE = "testing_harness.serve_process"
START_WAIT_S = 10.0
STOP_WAIT_S = 3.0
NONE_RUNNING = "No page server is running for this project."
_CHILDREN: dict[int, subprocess.Popen] = {}  # servers this process started, reaped when stopped


class NotServed(Exception):
    """Why the page server is not serving: `view` opens the page from its file instead."""


@dataclass(frozen=True)
class Record:
    port: int
    pid: int
    started_at: str

    def to_dict(self) -> dict:
        return {"port": self.port, "pid": self.pid, "startedAt": self.started_at}


def address(port: int) -> str:
    return f"http://127.0.0.1:{port}/{serve.PAGE}"


def link(path: Path, record: Record) -> str | None:
    """An address that opens a tab on the server, with a one-time key; None when no key came."""
    key = claim_key(Path(path).resolve().parent)
    return f"http://127.0.0.1:{record.port}/?k={key}" if key else None


def claim_key(folder: Path, wait: float = KEY_WAIT_S) -> str | None:
    """Take the server's current one-time key: renamed away first, so it is this reader's alone;
    the server writes the next. None when no key comes within `wait` seconds."""
    keyfile = Path(folder) / STATE_DIR / KEY
    deadline = time.monotonic() + wait
    for attempt in itertools.count():
        taken = keyfile.with_name(f".{KEY}.{os.getpid()}.{attempt}")
        try:
            os.rename(keyfile, taken)
        except FileNotFoundError:
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.05)
            continue
        try:
            return taken.read_text().strip() or None
        finally:
            taken.unlink(missing_ok=True)
    return None


def read(folder: Path) -> Record | None:
    """The project's server record, or None when there is none or it cannot be read."""
    try:
        data = json.loads((Path(folder) / STATE_DIR / RECORD).read_text())
        return Record(int(data["port"]), int(data["pid"]), str(data["startedAt"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def ensure(path: Path, now: Callable[[], float] = time.time) -> Record:
    """The project's live server, started now when none is serving (one that died, stopped
    answering or passed 8 hours is stopped first). Raises NotServed."""
    path = Path(path).resolve()
    state = path.parent / STATE_DIR
    try:
        state.mkdir(parents=True, exist_ok=True)
        with _locked(state / LOCK):
            record = read(path.parent)
            if record is not None:
                if _serving(record, path, now()):
                    return record
                _end(record, path)
            return _start(path)
    except OSError as exc:
        raise NotServed(exc.strerror or type(exc).__name__) from None


def stop(path: Path) -> str:
    """Stop the project's server (`view --stop`), in the words `view` prints."""
    path = Path(path).resolve()
    state = path.parent / STATE_DIR
    if not state.is_dir():
        return NONE_RUNNING
    with _locked(state / LOCK):
        record = read(path.parent)
        if record is None:
            return NONE_RUNNING
        if _end(record, path):
            return f"Stopped the page server (port {record.port})."
        return "The page server had already stopped."


def _serving(record: Record, path: Path, now: float) -> bool:
    try:
        started = datetime.fromisoformat(record.started_at).timestamp()
    except ValueError:
        return False
    young = 0 <= now - started < serve.LIFETIME_S
    return young and _ours(record.pid, path) and _answers(record.port)


def _ours(pid: int, path: Path) -> bool:
    """Whether `pid` is this project's server: its command line ends `-m <this module> <this
    project's file>` exactly, so a reused pid that is another project's server (whose path may
    hold this one) is never taken for it."""
    if pid <= 0 or not _alive(pid):
        return False
    try:
        shown = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return shown.strip().endswith(f" -m {MODULE} {path}")


def _alive(pid: int) -> bool:
    child = _CHILDREN.get(pid)
    if child is not None and child.poll() is not None:
        _CHILDREN.pop(pid, None)
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _answers(port: int) -> bool:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request("HEAD", "/" + serve.PAGE, headers={"Host": f"127.0.0.1:{port}"})
        answer = conn.getresponse()
        answer.read()
        return answer.getheader("Server") == serve.SERVER_NAME
    except OSError:
        return False
    finally:
        conn.close()


def _end(record: Record, path: Path) -> bool:
    """Stop the recorded server when it is ours, and forget the record either way. SIGTERM lets it
    stop its running snapshot itself; one that does not end is killed, and the snapshots it
    started (each in its own process group) with it."""
    ours = _ours(record.pid, path)
    if ours:
        with contextlib.suppress(ProcessLookupError):
            os.kill(record.pid, signal.SIGTERM)
        if not _ended(record.pid) and _ours(record.pid, path):
            started = _children(record.pid)
            with contextlib.suppress(ProcessLookupError):
                os.kill(record.pid, signal.SIGKILL)
            for child in started:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    if os.getpgid(child) == child:
                        os.killpg(child, signal.SIGKILL)
            _ended(record.pid)
    _forget(path.parent, record.pid)
    return ours


def _ended(pid: int) -> bool:
    deadline = time.monotonic() + STOP_WAIT_S
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not _alive(pid)


def _children(pid: int) -> list[int]:
    """The processes `pid` started that still run (a snapshot under way)."""
    try:
        shown = subprocess.run(
            ["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True, timeout=5, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    pairs = [line.split() for line in shown.splitlines()]
    return [int(p[0]) for p in pairs if len(p) == 2 and p[1] == str(pid) and p[0].isdigit()]


def _start(path: Path) -> Record:
    state = path.parent / STATE_DIR
    with os.fdopen(_private(state / LOG), "w") as log:
        proc = subprocess.Popen(
            _command(path),
            cwd=serve_refresh.ROOT if serve_refresh.ROOT.is_dir() else path.parent,
            env=serve_refresh.child_env(os.environ),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=log,
            start_new_session=True,
        )
    _CHILDREN[proc.pid] = proc
    deadline = time.monotonic() + START_WAIT_S
    while time.monotonic() < deadline:
        record = read(path.parent)
        if record is not None and record.pid == proc.pid:
            return record
        if proc.poll() is not None:
            _CHILDREN.pop(proc.pid, None)
            raise NotServed(f"it stopped as it started, exit {proc.returncode}{_said(state)}")
        time.sleep(0.05)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)
    raise NotServed(f"it did not start within {START_WAIT_S:g} seconds")


def _command(path: Path) -> list[str]:
    return [sys.executable, "-m", MODULE, str(path)]


def _said(state: Path) -> str:
    """The last line the server wrote as it stopped, for `view` to show you."""
    try:
        lines = [line.strip() for line in (state / LOG).read_text().splitlines() if line.strip()]
    except OSError:
        return ""
    return f": {lines[-1][:200]}" if lines else ""


def _last_port(folder: Path) -> int:
    """The port the project's last server had (0 when none is known): its page's address, under
    which the page keeps its timed-refresh switch."""
    try:
        return int((Path(folder) / STATE_DIR / PORT).read_text().strip())
    except (OSError, ValueError):
        return 0


def _forget(folder: Path, pid: int) -> None:
    """Remove the record when it still names `pid` (a newer server's record stays)."""
    record = read(folder)
    if record is not None and record.pid == pid:
        with contextlib.suppress(FileNotFoundError):
            (Path(folder) / STATE_DIR / RECORD).unlink()


def _write(folder: Path, record: Record) -> None:
    _replace(Path(folder) / STATE_DIR / RECORD, json.dumps(record.to_dict(), indent=2))


def _replace(target: Path, text: str) -> None:
    """Write `target` whole, readable by your user only (0600)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f".{target.name}.{os.getpid()}.part")
    partial.unlink(missing_ok=True)
    with os.fdopen(_private(partial), "w") as out:
        out.write(text)
    os.replace(partial, target)


def _private(file: Path) -> int:
    """A file descriptor for writing `file` from empty, made 0600 even when it existed."""
    fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    return fd


class _KeyKeeper:
    """Keeps an unspent one-time key in the key file: a new one once a reader took it (or it was
    spent without being taken)."""

    def __init__(self, server: serve.MonitorServer, folder: Path):
        self.server = server
        self.file = Path(folder) / STATE_DIR / KEY
        self.key: str | None = None

    def __call__(self) -> None:
        if self.key is not None and self.file.is_file() and self.server.unspent(self.key):
            return
        self.key = self.server.issue_key()
        _replace(self.file, self.key)

    def close(self) -> None:
        self.file.unlink(missing_ok=True)


@contextlib.contextmanager
def _locked(lock: Path) -> Iterator[None]:
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _stopped(signum: int, frame: object) -> None:
    raise SystemExit(0)


def main(argv: list[str] | None = None) -> int:
    """Serve the project whose project.json is the one argument, for 8 hours at most."""
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(f"usage: python -m {MODULE} <project.json>", file=sys.stderr)
        return 2
    path = Path(args[0]).resolve()
    return serve_project(path, serve_refresh.runner(path))


def serve_project(path: Path, runner: serve.Runner, lifetime: float = serve.LIFETIME_S) -> int:
    """Be the project's server: hand out a key, write the record, serve until `lifetime` is up
    or SIGTERM; then forget the record and the key."""
    signal.signal(signal.SIGTERM, _stopped)
    server = serve.make(path.parent, runner, port=_last_port(path.parent))
    keeper = _KeyKeeper(server, path.parent)
    started = time.time()
    when = datetime.fromtimestamp(started, UTC).isoformat(timespec="seconds")
    try:
        keeper()
        _replace(path.parent / STATE_DIR / PORT, str(server.server_port))
        _write(path.parent, Record(server.server_port, os.getpid(), when))
        serve.serve_until(server, started + lifetime, tend=keeper)
    finally:
        server.server_close()
        keeper.close()
        _forget(path.parent, os.getpid())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
