"""What a voice test says while it runs (voice_progress): a line when each step starts, the calls
ended while they are placed and the calls judged while a batch is judged, each stamped with the time
since the run began, all on stderr. It only observes: stdout, the record and the exit code are what
they were without it, its own failure is noted once and the run goes on, an interrupt reaches the
paid part as before, and its watcher never outlives the step it watches. The bundled CLI is the fake
of fixtures/voice/voice_kit.py over a round on disk (fixtures/voice/voice_round_kit.py); no line may
hold a secret, a path, a conversation id or a word said on a call."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import re
import threading
from datetime import date
from pathlib import Path

import pytest
from voice_kit import (
    AT,
    Org_,
    _clone,
    _launch,
    _out,
    _project_folder,
    _run_fake,
    _session,
    _voice_project,
    _written,
)
from voice_kit import _cli as _cli_run
from voice_round_kit import Round

from testing_harness import (
    cli_voice,  # noqa: I001
    voice_plan,
    voice_progress,
    voice_test,
)
from testing_harness.voice_cli import VoiceRefused
from testing_harness.voice_progress import Teller

TODAY = date(2026, 12, 3)
TEST = ("voice-test", "--ava", "orders", "--org", "test", "--max-usd", "3")
STAMPED = re.compile(r"\[\d+:\d{2}\] ")
# All a progress line may carry: the stamp, then plain words, counts and punctuation. No slash (no
# path), and no hyphen but the one in "dial-in" (no conversation id, no slot id, no key).
PLAIN = re.compile(r"\[\d+:\d{2}\] (?:dial-in|[A-Za-z0-9 ,.:'()])+")
NOTE = "Progress lines stopped (OSError); the run goes on."


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    _launch(monkeypatch)
    monkeypatch.setattr(cli_voice, "_today", lambda: TODAY)


@pytest.fixture
def root(tmp_path) -> Path:
    return _clone(tmp_path)


@pytest.fixture(autouse=True)
def nothing_secret_or_spoken_printed(capsys):
    yield
    _out(capsys)


class Clock:
    """A clock the test moves by hand."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class Polls:
    """Stands in for the watcher's thread: holds each watch's poll while its step runs, so the
    test polls by hand, and counts the stops."""

    def __init__(self) -> None:
        self.live: list = []
        self.stopped = 0

    def __call__(self, poll):
        self.live.append(poll)

        def stop() -> bool:
            self.live.remove(poll)
            self.stopped += 1
            return True

        return stop

    def poll(self) -> None:
        for poll in list(self.live):
            poll()


def _watchers() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == voice_progress.THREAD_NAME]


def _round_dir(folder) -> Path:
    return voice_plan.voice_dir(folder / "voice", "orders") / "rounds" / "R01"


def _folder(base: Path) -> Path:
    """A project folder of its own under `base`, so two runs in one test share nothing."""
    base.mkdir(exist_ok=True)
    return _project_folder(base)


def _run(folder, root, fake, teller=None):
    """voice_test.run of the clinic AVA in `folder` through `fake`, with `teller` when given."""
    told = {} if teller is None else {"teller": teller}
    return voice_test.run(
        _voice_project(),
        "orders",
        _session(Org_(), folder / "state"),
        fake,
        root=root,
        workspace=folder / "voice",
        max_usd=3.0,
        only=None,
        attempts=1,
        at=AT,
        today=TODAY,
        **told,
    )


def _cli(monkeypatch, root, fake, folder) -> int:
    """voice-test through the command, its session state beside the project folder."""
    return _cli_run(monkeypatch, folder.parent, folder, root, _voice_project(), fake, *TEST)


# --- the teller alone ---------------------------------------------------------------------------


def test_each_line_is_stamped_with_the_minutes_and_seconds_since_the_run_began():
    # Arrange
    lines: list[str] = []
    clock = Clock(100.0)
    teller = Teller(lines.append, clock=clock)

    # Act
    teller.say("First.")
    clock.now = 225.9
    teller.say("Second.")
    clock.now = 3825.0
    teller.say("Third.")

    # Assert: whole seconds, rounded down, and minutes past an hour stay minutes
    assert lines == ["[0:00] First.", "[2:05] Second.", "[62:05] Third."]
    assert voice_progress.stamp(-3) == "[0:00]"


def test_a_count_is_said_when_it_changes_and_not_otherwise():
    # Arrange
    lines: list[str] = []
    counts = iter([0, 1, 1, 3, 3, 3])
    polls = Polls()
    teller = Teller(lines.append, clock=Clock(), start=polls)

    # Act
    with teller.watching(lambda: next(counts), 6, "ended"):
        for _ in range(5):
            polls.poll()

    # Assert: 0 is where it starts; the step's end polls once more and finds no change
    assert lines == ["[0:00] 1 of 6 calls ended.", "[0:00] 3 of 6 calls ended."]
    assert polls.stopped == 1 and polls.live == []


def test_the_end_of_a_step_says_a_count_that_changed_since_the_last_poll():
    lines: list[str] = []
    counts = iter([2, 4])
    teller = Teller(lines.append, clock=Clock(), start=Polls())
    with teller.watching(lambda: next(counts), 4, "judged") as watch:
        watch.poll()
    assert lines == ["[0:00] 2 of 4 calls judged.", "[0:00] 4 of 4 calls judged."]


def test_a_step_that_raises_is_counted_once_more_and_what_it_raised_goes_on():
    # Arrange: the calls in progress end after the interrupt, before the runner stops
    lines: list[str] = []
    polls = Polls()
    teller = Teller(lines.append, clock=Clock(), start=polls)

    # Act / Assert: neither an error nor an interrupt is caught, and the watch is stopped first
    for raised in (RuntimeError("bundled"), KeyboardInterrupt()):
        with pytest.raises(type(raised)), teller.watching(lambda: 5, 6, "ended"):
            raise raised
    assert lines == ["[0:00] 5 of 6 calls ended.", "[0:00] 5 of 6 calls ended."]
    assert polls.stopped == 2


def test_a_write_that_fails_is_noted_once_and_nothing_more_is_written():
    # Arrange
    tried: list[str] = []
    notes: list[str] = []

    def write(line: str) -> None:
        tried.append(line)
        raise OSError("stderr closed")

    teller = Teller(write, warn=notes.append, clock=Clock(), start=Polls())

    # Act
    teller.say("First.")
    teller.say("Second.")
    with teller.watching(lambda: 3, 3, "ended"):
        pass

    # Assert
    assert tried == ["[0:00] First."]
    assert notes == [NOTE]
    assert not teller.on


def test_a_count_that_fails_is_noted_once_and_stops_the_lines():
    lines: list[str] = []
    notes: list[str] = []
    polls = Polls()
    teller = Teller(lines.append, warn=notes.append, clock=Clock(), start=polls)

    def count() -> int:
        raise OSError("folder gone")

    with teller.watching(count, 4, "judged"):
        polls.poll()
        polls.poll()
    teller.say("Later.")
    assert lines == [] and notes == [NOTE]


def test_a_watcher_that_cannot_start_is_noted_and_the_step_still_runs():
    notes: list[str] = []
    ran: list[bool] = []

    def start(poll):
        raise RuntimeError("can't start new thread")

    teller = Teller([].append, warn=notes.append, clock=Clock(), start=start)
    with teller.watching(lambda: 1, 1, "ended"):
        ran.append(True)
    assert ran == [True]
    assert notes == ["Progress lines stopped (RuntimeError); the run goes on."]


def test_an_interrupt_while_writing_is_never_caught():
    def write(line: str) -> None:
        raise KeyboardInterrupt

    notes: list[str] = []
    teller = Teller(write, warn=notes.append, clock=Clock())
    with pytest.raises(KeyboardInterrupt):
        teller.say("Calling.")
    assert notes == []


def test_quiet_says_nothing_and_starts_no_watcher():
    with voice_progress.QUIET.watching(lambda: 1 / 0, 3, "ended"):
        voice_progress.QUIET.say("Nothing.")
        assert _watchers() == []
    assert not voice_progress.QUIET.on


def test_the_watcher_thread_polls_until_stopped_and_never_outlives_its_step():
    # Arrange: a thread that polls without waiting between polls, so the test never sleeps
    polled = threading.Event()
    seen: list[int] = []

    def poll() -> None:
        seen.append(1)
        if len(seen) >= 3:
            polled.set()

    # Act
    stop = voice_progress.poll_thread(poll, seconds=0)
    assert polled.wait(5)
    alive = [thread.daemon for thread in _watchers()]
    ended = stop()

    # Assert
    assert alive == [True]  # a daemon: it never keeps the process alive
    assert ended is True and _watchers() == []


def test_a_watcher_stopped_at_once_ends_without_waiting_a_poll():
    stop = voice_progress.poll_thread(lambda: None)
    assert stop() is True and _watchers() == []


def test_the_steps_are_named_in_plain_words_with_their_counts():
    assert voice_progress.calling(6, 4, 180) == (
        "Calling: 6 calls, four at a time, each 3 minutes at most."
    )
    assert voice_progress.calling(3, 4, 180) == "Calling: 3 calls at once, each 3 minutes at most."
    assert voice_progress.calling(1, 4, 60) == "Calling: 1 call, 1 minute at most."
    assert voice_progress.calling(9, 4, 150) == (
        "Calling: 9 calls, four at a time, each 150 s at most."
    )
    assert voice_progress.fetching(1) == "Fetching each call's evidence and recording: 1 call."
    assert voice_progress.judging(4, 2) == "Judging 4 calls (batch 2)."


# --- a run --------------------------------------------------------------------------------------


def _taking(clock: Clock, seconds: float, command: str):
    """A fake answer: the command takes `seconds` on the clock, then answers from the round."""

    def answer(fake, args):
        clock.now += seconds
        return fake.round.answer(command, args)

    return answer


def test_a_run_says_each_step_in_order_with_the_time_since_it_began(tmp_path, root):
    # Arrange: five calls, the project's first judging one call alone, then four
    clock = Clock()
    lines: list[str] = []
    timed = {"gc-check": 5, "run-round": 120, "gc-evidence": 10, "gc-latency-enrich": 40}
    timed |= {"evidence-pack": 5, "round-judge": 20}
    answers = {c.replace("-", "_"): _taking(clock, s, c) for c, s in timed.items()}
    folder = _project_folder(tmp_path)
    fake = _run_fake(folder, Round(recorded=True), **answers)
    teller = Teller(lines.append, clock=clock, start=Polls())

    # Act
    _run(folder, root, fake, teller)

    # Assert
    assert lines == [
        "[0:00] Checking the voice files and the dial-in path.",
        "[0:05] Calling: 5 calls, four at a time, each 3 minutes at most.",
        "[2:05] 5 of 5 calls ended.",
        "[2:05] Fetching each call's evidence and recording: 5 calls.",
        "[3:00] Judging 1 call (batch 1).",
        "[3:20] 1 of 1 call judged.",
        "[3:20] Judging 4 calls (batch 2).",
        "[3:40] 4 of 4 calls judged.",
        "[3:40] Scoring the calls.",
        "[3:40] Copying the recordings.",
        "[3:40] Reading each call's record in Genesys: 5 calls.",
        "[3:40] Writing the report.",
    ]
    assert all(PLAIN.fullmatch(line) for line in lines), lines


def test_the_calls_ended_are_said_as_their_files_appear_and_only_when_the_count_changes(
    tmp_path, root
):
    # Arrange: the runner writes each call's file as the call ends; the test polls twice after
    # each change, and once when nothing changed
    lines: list[str] = []
    polls = Polls()
    folder = _project_folder(tmp_path)

    def run_round(fake, args):
        answer = fake.round.answer("run-round", args)
        files = sorted((_round_dir(folder) / "calls").glob("*.json"))
        held = {path: path.read_bytes() for path in files}
        for path in files:
            path.unlink()
        for ending in ([0], [1, 2], [], [3, 4]):
            for index in ending:
                files[index].write_bytes(held[files[index]])
            polls.poll()
            polls.poll()
        return answer

    fake = _run_fake(folder, run_round=run_round)

    # Act
    after, _ = _run(folder, root, fake, Teller(lines.append, clock=Clock(), start=polls))

    # Assert
    assert [line for line in lines if line.endswith("ended.")] == [
        "[0:00] 1 of 5 calls ended.",
        "[0:00] 3 of 5 calls ended.",
        "[0:00] 5 of 5 calls ended.",
    ]
    assert after.records[-1].evidence["calls"]["placed"] == 5


def test_a_teller_whose_lines_fail_leaves_the_record_and_the_result_as_they_were(tmp_path, root):
    # Arrange
    plain, told = _folder(tmp_path / "plain"), _folder(tmp_path / "told")
    notes: list[str] = []

    def write(line: str) -> None:
        raise OSError("stderr closed")

    teller = Teller(write, warn=notes.append, clock=Clock(), start=Polls())

    # Act
    without, said = _run(plain, root, _run_fake(plain))
    with_failing, said_failing = _run(told, root, _run_fake(told), teller)

    # Assert
    assert with_failing.records[-1].to_dict() == without.records[-1].to_dict()
    assert said_failing == said
    assert notes == [NOTE]


# --- through the command ------------------------------------------------------------------------


def test_progress_goes_to_stderr_and_stdout_keeps_only_the_result(
    tmp_path, root, monkeypatch, capsys
):
    # Arrange: the same run twice, the second with nothing said while it runs
    told, quiet = _folder(tmp_path / "told"), _folder(tmp_path / "quiet")

    # Act
    code = _cli(monkeypatch, root, _run_fake(told), told)
    said = capsys.readouterr()
    monkeypatch.setattr(cli_voice, "_teller", lambda: voice_progress.QUIET)
    quiet_code = _cli(monkeypatch, root, _run_fake(quiet), quiet)
    unsaid = capsys.readouterr()

    # Assert
    assert code == quiet_code == 0
    assert said.out == unsaid.out and unsaid.err == ""
    assert not any(STAMPED.match(line) for line in said.out.splitlines())
    progress = said.err.splitlines()
    assert [STAMPED.sub("", line) for line in progress] == [
        "Checking the voice files and the dial-in path.",
        "Calling: 5 calls, four at a time, each 3 minutes at most.",
        "5 of 5 calls ended.",
        "Fetching each call's evidence and recording: 5 calls.",
        "Judging 1 call (batch 1).",
        "1 of 1 call judged.",
        "Judging 4 calls (batch 2).",
        "4 of 4 calls judged.",
        "Scoring the calls.",
        "Copying the recordings.",
        "Reading each call's record in Genesys: 5 calls.",
        "Writing the report.",
    ]
    assert all(PLAIN.fullmatch(line) for line in progress), progress
    assert _written(told).records[-1].to_dict() == _written(quiet).records[-1].to_dict()
    assert _watchers() == []


def test_a_watcher_that_fails_changes_neither_the_record_nor_the_exit_code(
    tmp_path, root, monkeypatch, capsys
):
    # Arrange: a plain run, then one whose watcher cannot read the round folder
    plain, failing = _folder(tmp_path / "plain"), _folder(tmp_path / "failing")
    plain_code = _cli(monkeypatch, root, _run_fake(plain), plain)
    plain_out = capsys.readouterr().out

    def unreadable(folder):
        raise OSError("round folder unreadable")

    monkeypatch.setattr(voice_progress, "_files", unreadable)

    # Act
    code = _cli(monkeypatch, root, _run_fake(failing), failing)

    # Assert: the steps before the watcher failed were said, then the note, then nothing more
    said = capsys.readouterr()
    assert code == plain_code == 0
    assert said.out == plain_out
    assert said.err.count(NOTE) == 1
    assert said.err.splitlines()[-1] == NOTE
    assert _written(failing).records[-1].to_dict() == _written(plain).records[-1].to_dict()
    assert _watchers() == []


@pytest.mark.parametrize("step", ["run-round", "round-judge"])
def test_the_watcher_runs_during_the_step_and_is_stopped_after_an_interrupt(
    tmp_path, root, monkeypatch, capsys, step
):
    # Arrange: Ctrl-C while the step runs (during run-round, after the live calls ended)
    watching: list[bool] = []

    def interrupted(fake, args):
        watching.append(bool(_watchers()))
        if step == "run-round":
            fake.round.answer("run-round", args)
        raise KeyboardInterrupt

    folder = _project_folder(tmp_path)
    fake = _run_fake(folder, **{step.replace("-", "_"): interrupted})

    # Act
    code = _cli(monkeypatch, root, fake, folder)

    # Assert: recorded as before, the watcher gone, and the calls that ended counted last
    assert code == 1
    assert _written(folder).records[-1].evidence["reason"] == f"interrupted during {step}"
    assert watching == [True]
    assert _watchers() == []
    said = capsys.readouterr()
    assert not any(STAMPED.match(line) for line in said.out.splitlines())
    # During run-round, said by the count taken as the interrupted step ended
    counted = [STAMPED.sub("", line) for line in said.err.splitlines() if "of 5 calls" in line]
    assert counted == ["5 of 5 calls ended."]


def test_the_watcher_is_stopped_after_a_refusal_during_the_calls(
    tmp_path, root, monkeypatch, capsys
):
    # Arrange: the bundled run-round refuses once the watcher is running
    watching: list[bool] = []

    def refused(fake, args):
        watching.append(bool(_watchers()))
        return VoiceRefused("OPENAI key missing")

    folder = _project_folder(tmp_path)

    # Act
    code = _cli(monkeypatch, root, _run_fake(folder, run_round=refused), folder)

    # Assert
    assert code == 1
    assert _written(folder).records[-1].evidence["reason"] == (
        "run-round stopped part way (VoiceRefused)"
    )
    assert watching == [True] and _watchers() == []


def test_a_refusal_before_the_calls_starts_no_watcher_and_says_no_count(
    tmp_path, root, monkeypatch, capsys
):
    # Arrange: the dial-in path is not healthy, so nothing is dialled
    folder = _project_folder(tmp_path)
    unhealthy = {"ok": True, "ready": False, "checks": []}

    # Act
    code = _cli(monkeypatch, root, _run_fake(folder, gc_check=unhealthy), folder)

    # Assert
    said = capsys.readouterr()
    assert code == 2
    assert said.out == ""
    assert [STAMPED.sub("", line) for line in said.err.splitlines() if STAMPED.match(line)] == [
        "Checking the voice files and the dial-in path."
    ]
    assert "nothing was dialled" in said.err
    assert _watchers() == []
