"""The watch's heartbeat: `monitor --watch` writes, at each round, when it last tried and when
it last took a snapshot, so a watch that is failing or has stopped never looks like a healthy one.
Two failed rounds in a row raise a desktop notification; the page and the heartbeat's one line say
how the watch stands. The clock, the sleep and the notifier are injected, so no test waits and
none raises a real notification."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from test_monitor_watch import _Clock, _snapshots
from testing_harness import monitor_heartbeat, monitor_watch

START = datetime(2026, 12, 9, 14, 0, tzinfo=UTC)
# A harness message as one might come back: a token-shaped run (made up, built at run time so the
# tool's own secret check never matches it); the page and the notification never show it.
TOKEN = "".join(("tok", "Zq3xV9bT7pL2mN8kR4sW6yU1oI5eA0cD"))


class _Wall:
    """A wall clock that moves on with the fake monotonic one."""

    def __init__(self, clock):
        self.clock = clock

    def __call__(self):
        return START + timedelta(seconds=self.clock.at)


UNREAD = ValueError("the org could not be read: 429 too many requests")


def _taker(tmp_path, failing, error):
    """A `take` that writes each round's snapshot, or raises `error` on the rounds in `failing`."""
    take, done = _snapshots(tmp_path, {})

    def run():
        if len(done) + 1 in failing:
            done.append(len(done) + 1)
            raise error
        return take()

    return run, done


def _watch(tmp_path, rounds, failing=(), every="5", error=UNREAD, repaged=None):
    clock, told = _Clock(rounds=rounds), []
    take, done = _taker(tmp_path, failing, error)
    monitor_watch.watch(
        take,
        tmp_path,
        every,
        sleep=clock.sleep,
        clock=clock.tick,
        notify=lambda title, text: told.append((title, text)),
        wall=_Wall(clock),
        repage=(lambda: repaged.append(clock.at)) if repaged is not None else None,
    )
    return monitor_heartbeat.read(tmp_path), told, done


def test_each_round_writes_when_it_tried_and_when_it_last_took_a_snapshot(tmp_path):
    beat, told, done = _watch(tmp_path, rounds=2)
    assert done == [1, 2] and told == []
    assert beat["every"] == 5 and beat["startedAt"] == START.isoformat()
    second = (START + timedelta(minutes=5)).isoformat()
    assert beat["lastAttempt"] == second and beat["lastSuccess"] == second
    assert beat["failedInRow"] == 0 and beat["lastError"] is None
    # late once two of its periods pass with no round: two rounds of 5 minutes
    assert beat["dueBy"] == (START + timedelta(minutes=15)).isoformat()
    assert beat["stoppedAt"] == second  # Ctrl-C ended it


def test_one_failed_round_is_counted_and_notifies_nothing(tmp_path):
    beat, told, done = _watch(tmp_path, rounds=3, failing={3})
    assert done == [1, 2, 3] and told == []
    assert beat["failedInRow"] == 1
    assert beat["lastSuccess"] == (START + timedelta(minutes=5)).isoformat()
    assert beat["lastError"] == "Couldn't read the org: 429 too many requests"


def test_two_failed_rounds_in_a_row_notify_once_and_a_round_that_reads_again_says_so(tmp_path):
    beat, told, _ = _watch(tmp_path, rounds=5, failing={2, 3, 4})
    first = START.strftime("%-d %b %Y %H:%M UTC")
    back = (START + timedelta(minutes=20)).strftime("%-d %b %Y %H:%M UTC")
    assert told == [
        (
            "Monitor watch failing",
            "2 rounds in a row took no snapshot: Couldn't read the org: 429 too many requests. "
            f"The last snapshot is from {first}.",
        ),
        (
            "Monitor watch reading again",
            f"A snapshot was taken at {back} after 3 rounds that took none.",
        ),
    ]
    assert beat["failedInRow"] == 0 and beat["lastError"] is None


def test_a_watch_whose_first_rounds_fail_says_it_has_taken_no_snapshot_yet(tmp_path):
    _, told, _ = _watch(tmp_path, rounds=2, failing={1, 2})
    [(title, text)] = told
    assert title == "Monitor watch failing"
    assert text.endswith(
        f"No snapshot yet since it started at {START.strftime('%-d %b %Y %H:%M UTC')}."
    )


def test_the_reason_kept_is_in_plain_words_never_a_secret_shaped_run(tmp_path):
    error = ValueError(f"the org could not be read: upstream 502 for {TOKEN}")
    beat, told, _ = _watch(tmp_path, rounds=2, failing={1, 2}, error=error)
    held = (tmp_path / ".state" / "monitor-watch.json").read_text()
    assert TOKEN not in held and all(TOKEN not in text for _, text in told)
    assert beat["lastError"] == "Couldn't read the org: upstream 502 for [hidden]"
    assert "Couldn't read the org: upstream 502 for [hidden]" in told[0][1]


def test_a_failed_round_writes_the_page_again_and_a_round_that_reads_writes_it_itself(tmp_path):
    repaged = []
    _watch(tmp_path, rounds=4, failing={2}, repaged=repaged)
    # round 2 failed (page written after it), round 3 read again after a failure (written once
    # more, so it no longer says a round failed); rounds 1 and 4 wrote it through the snapshot
    assert repaged == [300.0, 600.0]


# ---- the heartbeat's state, as its one line and the page read it ----


def _beat(**fields):
    base = monitor_heartbeat.attempting(monitor_heartbeat.begun(5, START), START)
    return {**base, **fields}


def test_a_watch_is_late_when_two_of_its_periods_pass_with_no_round():
    beat = monitor_heartbeat.ended(_beat(), START + timedelta(seconds=20), None)
    assert monitor_heartbeat.state(beat, START + timedelta(minutes=9)) == "watching"
    assert monitor_heartbeat.state(beat, START + timedelta(minutes=10, seconds=1)) == "late"
    assert monitor_heartbeat.state({**beat, "failedInRow": 2}, START + timedelta(minutes=1)) == (
        "failing"
    )
    assert monitor_heartbeat.state(monitor_heartbeat.stopped(beat, START), START) == "stopped"


@pytest.mark.parametrize(("minutes", "late"), [(1, 5), (2, 5), (5, 10), (15, 30), (60, 120)])
def test_a_watch_is_late_after_two_periods_never_sooner_than_five_minutes(minutes, late):
    assert monitor_heartbeat.late_after(minutes) == timedelta(minutes=late)


def test_a_heartbeat_that_is_not_one_reads_as_none(tmp_path):
    held = tmp_path / ".state" / "monitor-watch.json"
    held.parent.mkdir()
    for text in ("{", "[]", json.dumps({"every": "five"}), json.dumps({"version": 1})):
        held.write_text(text)
        assert monitor_heartbeat.read(tmp_path) is None


def _said(tmp_path, now):
    """The heartbeat's one line at `now`, as a list (empty when it says nothing)."""
    line = monitor_heartbeat.status_line(monitor_heartbeat.read(tmp_path), now)
    return [line] if line else []


def test_the_line_says_how_the_watch_stands_and_nothing_once_it_was_stopped(tmp_path):
    beat = monitor_heartbeat.ended(_beat(), START + timedelta(seconds=20), None)
    monitor_heartbeat.write(tmp_path, beat)

    def said(now):
        return _said(tmp_path, now)

    assert said(START + timedelta(minutes=3)) == [
        "monitor --watch: a snapshot every 5 min, the last at 9 Dec 2026 14:00 UTC"
    ]
    assert said(START + timedelta(minutes=40)) == [
        "monitor --watch: no round since 9 Dec 2026 14:00 UTC, though it runs every 5 min: it "
        "has stopped or is stuck; start it again"
    ]
    failing = monitor_heartbeat.ended(
        _beat(), START + timedelta(seconds=20), "Couldn't read the org: 403 Forbidden"
    )
    monitor_heartbeat.write(tmp_path, {**failing, "failedInRow": 3, "lastSuccess": None})
    assert said(START + timedelta(minutes=3)) == [
        "monitor --watch: the last 3 rounds took no snapshot (the latest at 9 Dec 2026 14:00 "
        "UTC: Couldn't read the org: 403 Forbidden); it has taken none since it started at 9 Dec "
        "2026 14:00 UTC"
    ]
    monitor_heartbeat.write(tmp_path, monitor_heartbeat.stopped(beat, START))
    assert said(START + timedelta(minutes=40)) == []
    (tmp_path / ".state" / "monitor-watch.json").unlink()
    assert said(START) == []


def test_the_page_is_given_the_heartbeat_of_a_running_watch_only(tmp_path):
    beat = monitor_heartbeat.ended(_beat(), START + timedelta(seconds=20), None)
    monitor_heartbeat.write(tmp_path, beat)
    shown = monitor_heartbeat.shown(tmp_path)
    assert shown == {
        "every": 5,
        "startedAt": START.isoformat(),
        "lastAttempt": START.isoformat(),
        "lastSuccess": (START + timedelta(seconds=20)).isoformat(),
        "failedInRow": 0,
        "lastError": None,
        "dueBy": (START + timedelta(minutes=10)).isoformat(),
        "lateAfterMs": 600_000,
    }
    monitor_heartbeat.write(tmp_path, monitor_heartbeat.stopped(beat, START))
    assert monitor_heartbeat.shown(tmp_path) is None


# ---- through the command: the heartbeat reaches the page's data ----


def test_a_failed_round_through_the_command_puts_the_heartbeat_on_the_page(
    tmp_path, monkeypatch, capsys
):
    from test_monitor_live import _project
    from test_monitor_voice import _CLOCK, T1, _FakeOrg, _file, _setup
    from test_monitor_watch import _recent_call
    from testing_harness import cli, cli_monitor
    from testing_harness.monitor_lane import aware

    org = _FakeOrg([_recent_call()])
    _setup(monkeypatch, org)
    repaged = []
    monkeypatch.setattr(cli_monitor, "_repage", lambda folder: repaged.append(folder))
    path = _file(tmp_path, _project())

    def before(number):  # a minute a round; the second round's read fails
        _CLOCK["now"] = (aware(T1) + timedelta(minutes=number - 1)).isoformat()
        org.fails = "429 too many requests" if number == 2 else None

    clock = _Clock(rounds=2, before=before)
    monkeypatch.setattr(monitor_watch, "pause", clock.sleep)
    monkeypatch.setattr(monitor_watch, "tick", clock.tick)
    monkeypatch.setattr(monitor_watch, "desktop_notify", lambda title, text: None)
    assert cli.main([str(path), "monitor", "--watch", "1"]) == 0
    capsys.readouterr()
    beat = monitor_heartbeat.read(tmp_path)
    second = (aware(T1) + timedelta(minutes=1)).isoformat()
    assert beat["lastAttempt"] == second and beat["lastSuccess"] == aware(T1).isoformat()
    assert beat["failedInRow"] == 1 and beat["lastError"].startswith("Couldn't read the org")
    assert beat["stoppedAt"] == second
    # the page was written by the first round's snapshot, then again after the failed round
    assert repaged == [tmp_path, tmp_path]
    monitor_heartbeat.write(tmp_path, {**beat, "stoppedAt": None})  # as while it still ran
    shown = monitor_heartbeat.shown(tmp_path)
    assert (shown["failedInRow"], shown["lateAfterMs"]) == (1, 300_000)


def test_a_heartbeat_that_cannot_be_written_says_why_and_the_watch_goes_on(
    tmp_path, monkeypatch, capsys
):
    def full(folder, beat):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(monitor_heartbeat, "write", full)
    _, told, done = _watch(tmp_path, rounds=2)
    assert done == [1, 2] and told == []
    err = capsys.readouterr().err
    assert "the watch's heartbeat was not written ([Errno 28] No space left on device)" in err


def test_the_line_says_a_watch_in_its_first_round_has_started_and_taken_no_snapshot_yet(tmp_path):
    def said(now):
        return _said(tmp_path, now)

    started = (
        "monitor --watch: started at 9 Dec 2026 14:00 UTC to take a snapshot every 5 min, and has "
        "taken none yet"
    )
    monitor_heartbeat.write(tmp_path, monitor_heartbeat.begun(5, START))
    assert said(START + timedelta(seconds=5)) == [started]
    monitor_heartbeat.write(tmp_path, _beat())  # its first round under way
    assert said(START + timedelta(minutes=1)) == [started]
