"""Three guards of the Monitor: no error text is kept, printed to a file or shown (a failed read
is said in fixed words, its own message goes to the terminal alone); and one snapshot of a project
at a time, under a lock of its own."""

import fcntl
import os
import sys
import threading
from pathlib import Path

import pytest

from test_monitor_calls import _raw_call
from test_monitor_live import _project
from test_monitor_voice import _FakeOrg, _file, _setup
from testing_harness import cli, monitor, monitor_calls, monitor_heartbeat, monitor_watch
from testing_harness.harness.client import HarnessError
from testing_harness.project import STATE_DIR


class HarnessToolError(HarnessError):
    """A read that failed, as the org's reads raise it: it names the tool and keeps the
    underlying message."""

    def __init__(self, tool: str, message: str) -> None:
        self.tool = tool
        super().__init__(f"{tool}: {message}")


# A read error's message as one might come back: a card-shaped number, a token (made up, built
# at run time so no secret check matches it) and a caller's words.
CARD = "4111111111111111"
TOKEN = "".join(("tok", "Zq3xV9bT7pL2mN8kR4sW6yU1oI5eA0cD"))
WORDS = "caller said hello"
TOLD = f"upstream 502 for card {CARD} with {TOKEN}: {WORDS}"
FAILED = "the {} read failed (HarnessToolError)"
UNREAD_ORG = "the org could not be read: "
LAMP_OF = {
    "get_limits": ("org-limits", "unavailable: " + FAILED.format("get_limits")),
    "get_ava_turn_peak": ("org-limits", "unavailable: " + FAILED.format("get_ava_turn_peak")),
    "get_genesys_status": ("genesys-status", "unavailable: " + FAILED.format("get_genesys_status")),
    "get_ava_window_metrics": (
        "error-exits",
        "the window metrics were not read (unavailable: "
        + FAILED.format("get_ava_window_metrics")
        + ")",
    ),
}


class _Broken(_FakeOrg):
    """The fake org, each read named in `breaks` failing as the org's reads fail: a
    HarnessToolError carrying the read's own message, TOLD."""

    def __init__(self, *breaks: str):
        super().__init__([_raw_call()])
        self.breaks = set(breaks)

    def __call__(self, tool, args):
        if tool in self.breaks:
            self.asked.append(tool)
            raise HarnessToolError(tool, TOLD)
        return super().__call__(tool, args)


def _in_region():
    """A project whose org has its region recorded, so the Genesys status is read."""
    return _project(region="prod")


def _kept_and_shown(folder: Path) -> dict[str, str]:
    """Every file a snapshot keeps or shows: monitor.json, which the page draws, and the
    Monitor's own files under .state/ (the kept calls, the read state, the alerts)."""
    names = ["monitor.json"]
    state = folder / STATE_DIR
    names += [str(p.relative_to(folder)) for p in state.glob("monitor-*")]
    return {name: (folder / name).read_text() for name in names if (folder / name).is_file()}


def _told(*texts: str) -> list[str]:
    """Which parts of the read's own message any of `texts` holds."""
    return [part for part in (CARD, TOKEN, WORDS) for text in texts if part in text]


def _lamp(folder: Path, key: str) -> dict:
    return next(x for x in monitor.read(folder)["lamps"] if x["key"] == key)


# ---- no error text is kept, printed or shown by the Monitor ----


@pytest.mark.parametrize("tool", sorted(LAMP_OF))
def test_a_lamp_read_that_fails_keeps_and_shows_fixed_words_never_the_reads_message(
    tool, tmp_path, monkeypatch, capsys
):
    _setup(monkeypatch, _Broken(tool))
    path = _file(tmp_path, _in_region())
    assert cli.main([str(path), "monitor"]) == 0
    out, err = capsys.readouterr()
    key, words = LAMP_OF[tool]
    lamp = _lamp(tmp_path, key)
    assert (lamp["state"], lamp["why"]) == ("unread", words)
    held = _kept_and_shown(tmp_path)
    assert {"monitor.json", ".state/monitor-calls.jsonl"} <= set(held)
    assert ".state/monitor-reads.json" in held
    assert _told(out, *held.values()) == []
    assert err.count(WORDS) == 1  # the read's own message, once, for you at the terminal


@pytest.mark.parametrize("tool", ["whoami", "list_bot_flow_calls"])
def test_a_calls_read_or_whoami_that_fails_ends_on_fixed_words_and_the_page_gets_only_those(
    tool, tmp_path, monkeypatch, capsys
):
    _setup(monkeypatch, _Broken(tool))
    path = _file(tmp_path, _in_region())
    assert cli.main([str(path), "monitor"]) == 2
    out, err = capsys.readouterr()
    last = err.strip().splitlines()[-1]
    kind = "WrongOrgError" if tool == "whoami" else "HarnessToolError"
    fixed = f"the {tool} read failed ({kind})"
    assert last == f"refused: {UNREAD_ORG}{fixed}"
    # what the watch's heartbeat, and so the page, keeps of a snapshot that stopped
    said = monitor_heartbeat.plain(last.removeprefix("refused: "))
    assert said == "Couldn't read the org: " + fixed
    assert _told(out, last, said) == [] and err.count(WORDS) == 1
    assert not (tmp_path / "monitor.json").exists() and monitor_calls.read(tmp_path) == []
    assert not monitor_calls.state_path(tmp_path).exists()
    # the read's own message is never what the page gets, even as the last line left
    (detail,) = [line for line in err.splitlines() if WORDS in line]
    assert monitor_heartbeat.plain(detail + "\n") == "The snapshot stopped without saying why."


def test_a_watch_round_whose_read_fails_says_fixed_words_and_the_watch_goes_on(
    tmp_path, monkeypatch, capsys
):
    _setup(monkeypatch, _Broken("list_bot_flow_calls"))
    path = _file(tmp_path, _project())

    def stop(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(monitor_watch, "pause", stop)
    monkeypatch.setattr(monitor_watch, "desktop_notify", lambda title, text: None)
    assert cli.main([str(path), "monitor", "--watch", "5"]) == 0
    out, err = capsys.readouterr()
    (round_line,) = [line for line in err.splitlines() if "the watch goes on" in line]
    assert round_line.startswith(f"monitor: {UNREAD_ORG}{FAILED.format('list_bot_flow_calls')}")
    assert _told(out, round_line) == [] and err.count(WORDS) == 1
    beat = (tmp_path / STATE_DIR / "monitor-watch.json").read_text()
    assert _told(beat) == [] and "Couldn't read the org: " in beat


class _Meanwhile(_FakeOrg):
    """The fake org, running `during` inside its first calls read: what another command does while
    the read takes its minute or two."""

    def __init__(self, during):
        super().__init__([_raw_call()])
        self.during = during

    def __call__(self, tool, args):
        if tool == "list_bot_flow_calls" and self.during is not None:
            during, self.during = self.during, None
            during()
        return super().__call__(tool, args)


# ---- one snapshot of a project at a time ----


def _free(lock: Path) -> bool:
    """Whether another holder could take `lock` now, without waiting."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(fd)


def test_one_snapshot_at_a_time_holds_its_lock_through_the_read(tmp_path, monkeypatch):
    path = _file(tmp_path, _project())
    lock = tmp_path / monitor_calls.SNAPSHOT_LOCK
    during = []
    _setup(monkeypatch, _Meanwhile(lambda: during.append(_free(lock))))
    assert cli.main([str(path), "monitor"]) == 0
    # a second snapshot (a watch's round, a Refresh) waits meanwhile
    assert during == [False]
    assert _free(lock)  # and the next goes once this one has written its snapshot


class _Releasing:
    """stderr that lets the held lock go once the snapshot says it waits for it: a second snapshot
    that waits, with no clock in the test. Should the snapshot wait without saying so, a timer
    lets the lock go after STUCK_S, so the test fails rather than hangs."""

    STUCK_S = 30

    def __init__(self, inner, fd: int):
        self.inner, self.fd, self.said, self.how = inner, fd, [], None
        self.guard = threading.Lock()
        self.timer = threading.Timer(self.STUCK_S, self.let_go, args=("timer",))
        self.timer.start()

    def let_go(self, how: str) -> None:
        with self.guard:
            if self.how is None:
                self.how = how
                os.close(self.fd)  # closing it lets the lock go

    def write(self, text):
        self.said.append(text)
        if "waits" in text:
            self.let_go("said")
        return self.inner.write(text)

    def flush(self):
        self.inner.flush()


def test_a_second_snapshot_waits_for_the_first_and_says_so(tmp_path, monkeypatch):
    path = _file(tmp_path, _project())
    _setup(monkeypatch, _FakeOrg([_raw_call()]))
    lock = tmp_path / monitor_calls.SNAPSHOT_LOCK
    lock.parent.mkdir(parents=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)  # the first snapshot, still running
    err = _Releasing(sys.stderr, fd)
    monkeypatch.setattr(sys, "stderr", err)
    try:
        assert cli.main([str(path), "monitor"]) == 0
    finally:
        err.timer.cancel()
        err.let_go("test")
    assert err.how == "said"  # the snapshot said it waits, and went on once the first ended
    assert any("another snapshot of this project is running" in text for text in err.said)
    assert monitor.read(tmp_path)["lane"] == "test-line"
