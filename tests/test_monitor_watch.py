"""`monitor --watch MINUTES`: one process that takes a snapshot now and then every MINUTES until
Ctrl-C, prints each new alert and raises a desktop notification on macOS, the terminal bell
elsewhere. The clock, the sleep and the notifier are injected here, so no test waits and none
raises a real notification."""

import json
import subprocess
from datetime import timedelta

import pytest

from test_monitor_calls import _raw_call
from test_monitor_live import _bare, _project
from test_monitor_voice import _CLOCK, T1, _FakeOrg, _file, _setup
from testing_harness import cli, monitor, monitor_alert_log, monitor_watch
from testing_harness.monitor_lane import aware

NEW = {"severity": "act", "name": "Errors now", "said": "calls ended in error 1 of 3"}


class _Clock:
    """A clock that a fake sleep moves on; the sleep stops the watch (Ctrl-C) after `rounds`."""

    def __init__(self, rounds, before=None):
        self.at, self.slept, self.rounds, self.before = 0.0, [], rounds, before

    def tick(self):
        return self.at

    def sleep(self, seconds):
        self.slept.append(seconds)
        if len(self.slept) == self.rounds:
            raise KeyboardInterrupt
        self.at += seconds
        if self.before:
            self.before(len(self.slept) + 1)


def _snapshots(tmp_path, alerts_by_round, failing=()):
    """A `take` that writes each round's snapshot (with its new alerts), or fails its round."""
    done = []

    def take():
        number = len(done) + 1
        done.append(number)
        if number in failing:
            raise ValueError("the org could not be read: 429 too many requests")
        snap = {
            "version": 1,
            "lane": "test-line",
            "org": "test",
            "milestone": "on request",
            "takenAt": f"2026-11-26T12:0{number}:00+00:00",
            "status": {"word": "Watch", "why": "x"},
            "readings": {
                "outcome": {"kind": "contained", "value": 1},
                "response": {},
                "faults": {"calls": 0},
            },
            "alerts": {"rules": [], "fired": [], "new": alerts_by_round.get(number, [])},
        }
        monitor.write(tmp_path, snap)
        return 0

    return take, done


def test_the_watch_takes_three_rounds_goes_on_past_a_failed_one_and_tells_each_new_alert(
    tmp_path, capsys
):
    clock, told = _Clock(rounds=3), []
    take, done = _snapshots(tmp_path, {1: [NEW]}, failing={2})
    code = monitor_watch.watch(
        take,
        tmp_path,
        "15",
        sleep=clock.sleep,
        clock=clock.tick,
        notify=lambda title, text: told.append((title, text)),
    )
    assert code == 0 and done == [1, 2, 3]
    assert told == [("Monitor alert (act)", "Errors now: calls ended in error 1 of 3")]
    assert clock.slept == [900.0, 900.0, 900.0]
    out, err = capsys.readouterr()
    assert out.startswith("watching every 15 min: a snapshot now and then every 15 min")
    assert out.rstrip().endswith("stopped watching")
    assert "429 too many requests (the watch goes on: the next snapshot in 15 min)" in err


def _never(title, text):
    raise AssertionError("a notification without a new alert")


def test_a_round_that_takes_time_is_counted_against_the_wait(tmp_path):
    for spent, waits in ((100, [0.0, 0.0]), (15, [45.0, 45.0])):
        clock = _Clock(rounds=2)

        def take(spent=spent, clock=clock):
            clock.at += spent

        monitor_watch.watch(take, tmp_path, 1, sleep=clock.sleep, clock=clock.tick, notify=_never)
        assert clock.slept == waits


def test_ctrl_c_during_a_snapshot_ends_the_watch_cleanly(tmp_path, capsys):
    def interrupted():
        raise KeyboardInterrupt

    code = monitor_watch.watch(
        interrupted, tmp_path, 1, sleep=lambda s: None, clock=lambda: 0.0, notify=_never
    )
    assert code == 0 and "stopped watching" in capsys.readouterr().out


@pytest.mark.parametrize("given", ["0", "-5", "half", "1.5", ""])
def test_the_watch_takes_whole_minutes_of_at_least_one(tmp_path, given):
    with pytest.raises(ValueError, match="--watch takes whole minutes, at least 1"):
        monitor_watch.watch(
            lambda: 0, tmp_path, given, sleep=lambda s: None, clock=lambda: 0.0, notify=_never
        )


# ---- the desktop notification ----


def test_on_macos_the_text_goes_to_osascript_as_an_argument_never_into_the_script():
    ran = []
    text = 'Errors now: 1 of 3"; do shell script "touch /tmp/x'

    def run(argv, **options):
        ran.append((argv, options))
        return subprocess.CompletedProcess(argv, 0)

    assert monitor_watch.desktop_notify("Monitor alert (act)", text, run=run, platform="darwin")
    [(argv, options)] = ran
    assert argv[0] == "osascript" and argv[-2:] == ["Monitor alert (act)", text]
    assert all(text not in part for part in argv[:-1])
    assert "shell" not in options and options["check"] is True and options["timeout"] > 0


def test_elsewhere_or_when_osascript_fails_the_terminal_bell_rings():
    rang = []

    def broken(argv, **options):
        raise subprocess.CalledProcessError(1, argv)

    def missing(argv, **options):
        raise FileNotFoundError("osascript")

    def never(argv, **options):
        raise AssertionError("osascript ran off macOS")

    for run, platform in ((never, "linux"), (broken, "darwin"), (missing, "darwin")):
        rung = monitor_watch.desktop_notify(
            "t", "x", run=run, platform=platform, bell=lambda: rang.append(1)
        )
        assert rung is False
    assert rang == [1, 1, 1]


# ---- end to end: alerts, then monitor and monitor --watch with the fake org ----


def _recent_call(session="s-1", minutes_ago=30):
    start = aware(T1) - timedelta(minutes=minutes_ago)
    end = start + timedelta(minutes=1)
    return {
        **_raw_call(session=session, conversation="c-" + session),
        "started": start.isoformat().replace("+00:00", "Z"),
        "ended": end.isoformat().replace("+00:00", "Z"),
    }


def test_monitor_judges_the_rules_writes_the_history_and_names_each_new_alert(
    tmp_path, monkeypatch, capsys
):
    _setup(monkeypatch, _FakeOrg([_recent_call()]))
    path = _file(tmp_path, _project())
    assert (
        cli.main(
            [str(path), "alerts", "--add", "calls >= 1", "--window", "1h", "--severity", "act"]
        )
        == 0
    )
    assert cli.main([str(path), "alerts", "--add", "errors > 0", "--window", "24h"]) == 0
    capsys.readouterr()
    assert cli.main([str(path), "monitor"]) == 0
    out = capsys.readouterr().out
    assert "ALERT (act): calls at least 1: 1 call" in out
    assert "errors" not in out.split("ALERT")[1]
    snap = json.loads((tmp_path / "monitor.json").read_text())
    assert [(r["id"], r["state"]) for r in snap["alerts"]["rules"]] == [
        ("r1", "firing"),
        ("r2", "ok"),
    ]
    assert [f["rule"] for f in snap["alerts"]["new"]] == ["r1"]
    assert [f["rule"] for f in monitor_alert_log.read(tmp_path)] == ["r1"]
    assert snap["status"]["word"] in ("Healthy", "Watch")
    assert cli.main([str(path), "alerts"]) == 0
    listed = capsys.readouterr().out
    assert "r1  calls at least 1 over the last hour" in listed and ": firing, 1 call" in listed
    assert "act  calls at least 1: 1 call" in listed


def test_monitor_watch_runs_rounds_through_the_command_and_notifies_once(
    tmp_path, monkeypatch, capsys
):
    org = _FakeOrg([_recent_call()])
    _setup(monkeypatch, org)
    path = _file(tmp_path, _project())
    assert cli.main([str(path), "alerts", "--add", "calls >= 1", "--window", "1h"]) == 0

    def before(number):  # the clock moves a minute a round; the second round's read fails
        _CLOCK["now"] = (aware(T1) + timedelta(minutes=number - 1)).isoformat()
        org.fails = "429 too many requests" if number == 2 else None

    clock, told = _Clock(rounds=3, before=before), []
    monkeypatch.setattr(monitor_watch, "pause", clock.sleep)
    monkeypatch.setattr(monitor_watch, "tick", clock.tick)
    monkeypatch.setattr(
        monitor_watch, "desktop_notify", lambda title, text: told.append((title, text))
    )
    assert cli.main([str(path), "monitor", "--watch", "1"]) == 0
    assert told == [("Monitor alert (watch)", "calls at least 1: 1 call")]
    out, err = capsys.readouterr()
    assert out.count("ALERT (watch): calls at least 1: 1 call") == 1
    assert "the org could not be read" in err and "the watch goes on" in err
    snap = json.loads((tmp_path / "monitor.json").read_text())
    assert snap["takenAt"] == (aware(T1) + timedelta(minutes=2)).isoformat()
    assert snap["alerts"]["rules"][0]["state"] == "firing" and snap["alerts"]["new"] == []
    assert snap["recount"]["differs"] == [] and out.count("counted twice: ") == 2  # two rounds


def test_monitor_watch_refuses_a_wrong_minute_and_takes_its_first_snapshot_at_once(
    tmp_path, monkeypatch, capsys
):
    _setup(monkeypatch, _FakeOrg([_recent_call()]))
    path = _file(tmp_path, _project())
    assert cli.main([str(path), "monitor", "--watch", "0"]) == 2
    assert "--watch takes whole minutes, at least 1" in capsys.readouterr().err
    assert not (tmp_path / "monitor.json").exists()

    def stop(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(monitor_watch, "pause", stop)
    monkeypatch.setattr(monitor_watch, "desktop_notify", _never)
    assert cli.main([str(path), "monitor", "--watch", "5"]) == 0
    assert (tmp_path / "monitor.json").exists()


def test_monitor_watch_with_no_target_is_refused_before_its_first_round(
    tmp_path, monkeypatch, capsys
):
    _setup(monkeypatch, _FakeOrg([]))
    path = _file(tmp_path, _bare())
    assert cli.main([str(path), "monitor", "--watch", "5"]) == 2
    assert "no Monitor target in org test" in capsys.readouterr().err
    assert not (tmp_path / ".state" / "monitor-watch.json").exists()
