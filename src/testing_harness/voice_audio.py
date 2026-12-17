"""A voice test's recordings made listenable.
After a run's calls are judged, each recorded call gets a copy the results file can play:
<project>/voice/recordings/<ava>/<round>/<slot>.mp3, made by ffmpeg when it is installed (both
channels kept, the AVA left and the caller right), else the WAV copied as <slot>.wav. It is made
from Genesys's own recording of the call when the round holds it as two 16-bit channels
(rounds/<round>/audio/genesys/<slot>.stereo.wav, the caller on channel 0, which the runner
downloads for its timings and the judge), since that is the call as the line carried it: the
caller's own recording (recordings/<slot>.live-stereo.wav, OpenAI's) keeps one side at a time and
can put a cut-in after the AVA's answer that Genesys heard over it (WOODGROVE R02, 2026-12-13).
Else from the caller's own. A copy made from Genesys's has a mark beside it (.<slot>.genesys), so
the report names the recording it plays (from_genesys). The originals are never touched, and
nothing deletes the copies, voice-cleanup included.

Nothing here fails a run: a call whose copy cannot be made has no audio entry, and the run goes
on. The whole step takes STEP_S at most: no conversion starts after it, and a WAV is then copied
only while it is QUICK_BYTES or less. Each path is built from the AVA key, the round id and the
slot ids alone, each checked against SAFE_ID before it names a folder or a file (an AVA key that
cannot, or that differs from another AVA's only in case, gets no folder: refusal); nothing a
bundled file says in words goes into a path, and no folder is made through a link that leads out
of the project folder. Nothing is printed here; voice_test and voice_results say what was done."""

from __future__ import annotations

import array
import contextlib
import os
import re
import shutil
import stat
import subprocess
import time
import wave
from collections.abc import Callable, Iterable
from pathlib import Path

from testing_harness.voice_rounds import round_slots

# An id that may name a folder or a file: the AVA key, the round id, a slot id.
SAFE_ID = re.compile(r"[A-Za-z0-9_-]+")
# What a record's audio entry may be, here and in the results file: a copy in the visible folder.
AUDIO_PATH = re.compile(
    r"voice/recordings/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+\.(?:mp3|wav)"
)
FOLDER = ("voice", "recordings")
RECORDINGS = "recordings"  # the round's own folder of WAVs, as the runner names it
ORIGINAL = ".live-stereo.wav"  # live-call-session.js: recordings/<slot>.live-stereo.wav
GENESYS = ("audio", "genesys")  # gc-latency-enrich.js: audio/genesys/<slot>.stereo.wav
GENESYS_STEREO = ".stereo.wav"  # recording-dual-legs.js: channel 0 the caller, 1 the AVA
GENESYS_BYTES = 256 * 1024 * 1024  # a larger one is passed over for the caller's
# Under this much audio a recording holds no sound: Genesys can report a call's recording ready
# and send a few hundred bytes (2026-12-16, 6 of 25 calls). As wav-pcm.js hasAudio (vendor edit 16).
SOUND_S = 1
MARK = ".genesys"  # beside a copy made from Genesys's recording: .<slot>.genesys
MP3, WAV = ".mp3", ".wav"
TIMEOUT_S = 60  # per file: a three-minute call converts in a second or two
STEP_S = 45  # the whole step: no conversion starts after it, so the record is never kept waiting
QUICK_BYTES = 64 * 1024 * 1024  # past STEP_S a WAV this size or less is still copied
# The converter ffmpeg runs: no prompt, quiet, overwrite, both channels kept as left and right.
FFMPEG = (
    "-nostdin", "-loglevel", "error", "-y", "-i", "{wav}", "-codec:a", "libmp3lame",
    "-b:a", "64k", "-ac", "2", "-joint_stereo", "0", "-f", "mp3", "{mp3}",
)  # fmt: skip

# (the WAV, the mp3 to write, the seconds it may take): whether it wrote the mp3
Converter = Callable[[Path, Path, float], bool]


def converter() -> Converter | None:
    """The mp3 converter: ffmpeg when it is on the path, else None (the WAV is copied)."""
    found = shutil.which("ffmpeg")
    return None if found is None else _ffmpeg(found)


def _ffmpeg(program: str) -> Converter:
    def convert(wav: Path, mp3: Path, seconds: float) -> bool:
        # absolute paths, so neither can be read as an option
        args = [part.format(wav=wav.absolute(), mp3=mp3.absolute()) for part in FFMPEG]
        try:
            done = subprocess.run(
                [program, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=seconds,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return done.returncode == 0

    return convert


def refusal(ava: str, keys: Iterable[str]) -> str | None:
    """Why the AVA's recordings can have no folder of their own under voice/recordings, or None:
    its key holds a character no folder name here may (SAFE_ID), or another AVA's key differs
    from it only in case (one folder, on a disk that ignores case). Never slugged or renamed."""
    if not SAFE_ID.fullmatch(ava):
        return f"the AVA key {ava} cannot name a folder there"
    if any(key != ava and key.casefold() == ava.casefold() for key in keys):
        return (
            f"the AVA key {ava} cannot name a folder there (another AVA's key differs from it "
            "only in case)"
        )
    return None


def visible_folder(ava: str, round_id: str) -> str | None:
    """The round's visible folder from the project folder (voice/recordings/<ava>/<round>), or
    None when either id may not name a folder."""
    if not (SAFE_ID.fullmatch(ava) and SAFE_ID.fullmatch(round_id)):
        return None
    return "/".join((*FOLDER, ava, round_id))


def publish(
    round_dir: Path,
    project: Path,
    ava: str,
    round_id: str,
    convert: Converter | None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, str]:
    """A listenable copy of each recorded call of the round: {slot: its path from the project
    folder}, in the round's order, for the copies that exist, all within STEP_S by `clock`. An
    error is no copy; only an interrupt (or the like) passes through, for voice_test to record."""
    deadline = clock() + STEP_S
    folder = visible_folder(ava, round_id)
    try:
        slots = [s["slot_id"] for s in round_slots(round_dir)]
        target = _target(project, folder) if folder else None
    except (OSError, ValueError):
        return {}
    if target is None:
        return {}
    made = {}
    for slot in _safe(slots):
        name = _from_genesys(round_dir, target, slot, convert, deadline - clock())
        _mark(target, slot, name is not None)
        if name is None:
            wav = round_dir / RECORDINGS / f"{slot}{ORIGINAL}"
            name = _copy(wav, target, slot, convert, deadline - clock())
        if name is not None:
            made[slot] = f"{folder}/{name}"
    return made


def from_genesys(copy: Path) -> bool:
    """Whether a call's copy was made from Genesys's recording: its mark is beside it, a regular
    file, never a link."""
    slot = copy.name.rsplit(".", 1)[0]
    return bool(SAFE_ID.fullmatch(slot)) and _regular(copy.parent / f".{slot}{MARK}")


def _from_genesys(
    round_dir: Path, target: Path, slot: str, convert: Converter | None, left: float
) -> str | None:
    """The copy made from Genesys's recording of the call, the AVA turned to the left; None when
    the round holds none in two 16-bit channels or no copy could be made from it."""
    source = round_dir.joinpath(*GENESYS, f"{slot}{GENESYS_STEREO}")
    turned = target / f".{slot}.ava-left.wav"
    try:
        if not _regular(source) or source.lstat().st_size > GENESYS_BYTES:
            return None
        if not _turned(source, turned):
            return None
        return _copy(turned, target, slot, convert, left)
    except OSError:
        return None
    finally:
        with contextlib.suppress(OSError):
            turned.unlink(missing_ok=True)


def _turned(source: Path, out: Path) -> bool:
    """Write `source`, a two-channel 16-bit WAV, to `out` with its channels swapped."""
    try:
        with wave.open(str(source), "rb") as read:
            if read.getnchannels() != 2 or read.getsampwidth() != 2 or _soundless(read):
                return False
            rate, frames = read.getframerate(), array.array("h", read.readframes(read.getnframes()))
        frames[0::2], frames[1::2] = frames[1::2], frames[0::2]
        with wave.open(str(out), "wb") as write:
            write.setnchannels(2)
            write.setsampwidth(2)
            write.setframerate(rate)
            write.writeframes(frames.tobytes())
    except (OSError, EOFError, wave.Error):
        return False
    return True


def _soundless(read: wave.Wave_read) -> bool:
    return read.getnframes() < read.getframerate() * SOUND_S


def silent(round_dir: Path, slot: str) -> bool:
    """Whether the round holds Genesys's recording of the call with no sound in it: under SOUND_S
    of audio, or bytes no WAV reader reads. False when it holds none, or for an id that may not
    name a file (SAFE_ID)."""
    source = round_dir.joinpath(*GENESYS, f"{slot}{GENESYS_STEREO}")
    if not SAFE_ID.fullmatch(slot) or not _regular(source):
        return False
    try:
        with wave.open(str(source), "rb") as read:
            return _soundless(read)
    except (OSError, EOFError, wave.Error):
        return True


def _mark(target: Path, slot: str, on: bool) -> None:
    mark = target / f".{slot}{MARK}"
    with contextlib.suppress(OSError):
        if on:
            mark.touch()
        else:
            mark.unlink(missing_ok=True)


def _safe(slots: Iterable[str]) -> list[str]:
    return [slot for slot in slots if isinstance(slot, str) and SAFE_ID.fullmatch(slot)]


def _target(project: Path, folder: str) -> Path | None:
    """The visible folder, made only once the deepest part of it already there (a link
    included, and followed) resolves inside the project folder, so nothing is ever made through
    a link that leads out of it; checked again once made."""
    root = project.resolve()
    target = root.joinpath(*folder.split("/"))
    there = target
    while there != root and not os.path.lexists(there):
        there = there.parent
    if not there.resolve().is_relative_to(root):
        return None
    target.mkdir(parents=True, exist_ok=True)
    return target if target.resolve().is_relative_to(root) else None


def _copy(wav: Path, target: Path, slot: str, convert: Converter | None, left: float) -> str | None:
    """The copy's file name once it is made: the mp3 when the converter made one in the `left`
    seconds of the step, else the WAV copied (past the step only a quick one); None when the call
    has no recording or no copy could be made."""
    if not _regular(wav):
        return None
    if left > 0 and convert is not None:
        seconds = min(TIMEOUT_S, left)
        if _made(target, slot, MP3, lambda part: convert(wav, part, seconds)):
            return f"{slot}{MP3}"
    elif left <= 0 and not _quick(wav):
        return None
    return f"{slot}{WAV}" if _made(target, slot, WAV, lambda part: _copied(wav, part)) else None


def _quick(wav: Path) -> bool:
    try:
        return wav.lstat().st_size <= QUICK_BYTES
    except OSError:
        return False


def _made(target: Path, slot: str, suffix: str, make: Callable[[Path], bool]) -> bool:
    """Write the copy under a hidden name first, then move it in place, so a failed, killed or
    interrupted conversion never leaves a broken file a report would offer."""
    part = target / f".{slot}{suffix}"
    try:
        if make(part) and _regular(part) and part.stat().st_size > 0:
            os.replace(part, target / f"{slot}{suffix}")
            return True
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
    return False


def _copied(wav: Path, part: Path) -> bool:
    try:
        shutil.copyfile(wav, part, follow_symlinks=False)
    except OSError:
        return False
    return True


def _regular(path: Path) -> bool:
    """A regular file itself, never through a link."""
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False
