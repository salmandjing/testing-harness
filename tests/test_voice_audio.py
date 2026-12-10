"""A voice test's recordings made listenable (voice_audio): each recorded call gets a copy at
voice/recordings/<ava>/<round>/<slot>.mp3 when ffmpeg makes one, else the WAV copied; the originals
stay; nothing raises; and only ids that may name a file ever do. The converter is injected, so only
the one test that runs ffmpeg needs it. Every recording here is a generated tone or a few marker
bytes, never a call."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import array
import json
import math
import shutil
import subprocess
import wave

import pytest

from testing_harness import voice_audio, voice_results

SLOTS = ("UAT-01-A1", "UAT-01-A2", "UAT-02-A1")
MARKER = b"RIFF\x24\x00\x00\x00WAVEfmt marker"


def _round(tmp_path, slots=SLOTS, recorded=SLOTS, round_id="R01"):
    """A project folder and a round in its voice dot-folder whose plan lists `slots`, each of
    `recorded` with the runner's two-sided WAV."""
    project = tmp_path / "ACME-2026-01"
    round_dir = project / "voice" / ".ava-lifecycle" / "orders" / "voice-uat" / "rounds" / round_id
    (round_dir / "recordings").mkdir(parents=True)
    plan = {"slots": [{"slot_id": slot, "uat_id": slot.rsplit("-", 1)[0]} for slot in slots]}
    (round_dir / "plan.json").write_text(json.dumps(plan))
    for slot in recorded:
        (round_dir / "recordings" / f"{slot}.live-stereo.wav").write_bytes(MARKER + slot.encode())
    return project, round_dir


def _mp3(wav, mp3, seconds):
    mp3.write_bytes(b"ID3\x04\x00 made from " + wav.name.encode())
    return True


def test_each_recorded_call_gets_an_mp3_in_the_visible_folder_in_the_round_s_order(tmp_path):
    project, round_dir = _round(tmp_path)
    made = voice_audio.publish(round_dir, project, "orders", "R01", _mp3)
    folder = "voice/recordings/orders/R01"
    assert made == {slot: f"{folder}/{slot}.mp3" for slot in SLOTS}
    assert list(made) == list(SLOTS)
    assert sorted(p.name for p in (project / folder).iterdir()) == [f"{s}.mp3" for s in SLOTS]
    # the originals are never touched
    for slot in SLOTS:
        original = round_dir / "recordings" / f"{slot}.live-stereo.wav"
        assert original.read_bytes() == MARKER + slot.encode()


@pytest.mark.parametrize(
    "convert",
    [None, lambda wav, mp3, s: False, lambda wav, mp3, s: mp3.write_bytes(b"") == 0],
    ids=["no ffmpeg", "ffmpeg failed", "an empty mp3"],
)
def test_the_wav_is_copied_when_no_mp3_can_be_made(tmp_path, convert):
    project, round_dir = _round(tmp_path, slots=SLOTS[:1], recorded=SLOTS[:1])
    made = voice_audio.publish(round_dir, project, "orders", "R01", convert)
    assert made == {"UAT-01-A1": "voice/recordings/orders/R01/UAT-01-A1.wav"}
    copy = project / "voice" / "recordings" / "orders" / "R01" / "UAT-01-A1.wav"
    assert copy.read_bytes() == MARKER + b"UAT-01-A1"
    # no half-made file is left behind, hidden or not
    assert [p.name for p in copy.parent.iterdir()] == ["UAT-01-A1.wav"]


def test_a_call_with_no_recording_or_a_linked_one_has_no_entry(tmp_path):
    project, round_dir = _round(tmp_path, recorded=SLOTS[:1])
    elsewhere = tmp_path / "elsewhere.wav"
    elsewhere.write_bytes(MARKER)
    (round_dir / "recordings" / "UAT-02-A1.live-stereo.wav").symlink_to(elsewhere)
    made = voice_audio.publish(round_dir, project, "orders", "R01", None)
    assert list(made) == ["UAT-01-A1"]


def test_a_copy_neither_way_leaves_the_call_out_and_raises_nothing(tmp_path, monkeypatch):
    project, round_dir = _round(tmp_path)

    def refused(*args, **kwargs):
        raise PermissionError("read-only disk")

    monkeypatch.setattr(voice_audio.shutil, "copyfile", refused)
    refused = voice_audio.publish(round_dir, project, "orders", "R01", lambda w, m, s: False)
    assert refused == {}


@pytest.mark.parametrize(
    ("ava", "round_id", "slot"),
    [
        ("../orders", "R01", "UAT-01-A1"),
        ("orders", "../../x", "UAT-01-A1"),
        ("or ders", "R01", "UAT-01-A1"),
        ("orders", "R01", "../../../escaped"),
        ("orders", "R01", "UAT-01-A1.wav"),
    ],
    ids=["ava", "round", "space", "slot", "dotted slot"],
)
def test_an_id_that_may_not_name_a_file_names_none(tmp_path, ava, round_id, slot):
    project, round_dir = _round(tmp_path, slots=(slot,), recorded=())
    (round_dir / "recordings" / "UAT-01-A1.live-stereo.wav").write_bytes(MARKER)
    made = voice_audio.publish(round_dir, project, ava, round_id, _mp3)
    assert made == {}
    copies = [p for p in tmp_path.rglob("*") if p.suffix in (".mp3", ".wav")]
    assert [p for p in copies if "rounds" not in p.parts] == []


def test_a_visible_folder_that_leads_out_of_the_project_folder_is_refused(tmp_path):
    project, round_dir = _round(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / "voice" / "recordings").symlink_to(outside, target_is_directory=True)
    assert voice_audio.publish(round_dir, project, "orders", "R01", _mp3) == {}
    assert not [p for p in outside.rglob("*") if p.is_file()]


def test_no_folder_is_made_through_a_linked_voice_folder_that_leads_outside(tmp_path):
    project, round_dir = _round(tmp_path)
    voice = project / "voice"
    outside = tmp_path / "outside"
    voice.rename(outside)  # the round now lives outside, reached through the link
    voice.symlink_to(outside, target_is_directory=True)
    before = sorted(outside.rglob("*"))
    assert (
        voice_audio.publish(outside / round_dir.relative_to(voice), project, "orders", "R01", _mp3)
        == {}
    )
    assert sorted(outside.rglob("*")) == before  # not even an empty folder


class _Clock:
    """A clock the test moves: a conversion that hangs moves it on."""

    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_the_whole_step_stops_converting_at_its_limit_and_copies_quick_wavs_after(
    tmp_path, monkeypatch
):
    # Arrange: the first conversion hangs past the step's 45 seconds.
    project, round_dir = _round(tmp_path)
    clock, given = _Clock(), []

    def hangs(wav, mp3, seconds):
        given.append(seconds)
        clock.now += 60
        return False  # ffmpeg's own timeout ended it

    # Act
    made = voice_audio.publish(round_dir, project, "orders", "R01", hangs, clock=clock)

    # Assert: one conversion, given no more than the step; every call still has its WAV
    assert given == [45]
    assert [path.rsplit(".", 1)[1] for path in made.values()] == ["wav", "wav", "wav"]
    monkeypatch.setattr(voice_audio, "QUICK_BYTES", 4)  # past the limit, a WAV too big to be quick
    clock.now = 0.0
    later, later_round = _round(tmp_path / "later")
    made = voice_audio.publish(later_round, later, "orders", "R01", hangs, clock=clock)
    # the hung one is copied all the same; the two that would start past the limit are skipped
    assert made == {"UAT-01-A1": "voice/recordings/orders/R01/UAT-01-A1.wav"}


def test_an_interrupt_in_a_conversion_passes_through_and_leaves_no_half_file(tmp_path):
    project, round_dir = _round(tmp_path)

    def interrupted(wav, mp3, seconds):
        mp3.write_bytes(b"ID3 half")
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        voice_audio.publish(round_dir, project, "orders", "R01", interrupted)
    assert list((project / "voice" / "recordings" / "orders" / "R01").iterdir()) == []


@pytest.mark.parametrize(
    ("ava", "keys", "said"),
    [
        ("a.b", ["a.b"], "the AVA key a.b cannot name a folder there"),
        ("café", ["café"], "the AVA key café cannot name a folder there"),
        ("a/b", ["a/b"], "the AVA key a/b cannot name a folder there"),
        (
            "Orders",
            ["orders", "Orders"],
            "the AVA key Orders cannot name a folder there (another AVA's key differs from it "
            "only in case)",
        ),
        ("orders", ["orders", "billing"], None),
    ],
    ids=["dot", "non-ASCII", "slash", "case", "fine"],
)
def test_an_ava_key_that_cannot_name_its_own_folder_is_refused_never_renamed(ava, keys, said):
    assert voice_audio.refusal(ava, keys) == said


def test_the_evidence_keeps_only_paths_in_the_visible_folder(tmp_path):
    for path in (
        "voice/recordings/orders/R01/UAT-01-A1.mp3",
        "voice/recordings/orders/R01/UAT-01-A1.wav",
    ):
        assert voice_audio.AUDIO_PATH.fullmatch(path), path
    for path in (
        "javascript:alert(1)",
        "../../etc/passwd",
        "https://example.com/x.mp3",
        "voice/recordings/orders/R01/<img src=x>.mp3",
        "voice/recordings/R01/UAT-01-A1.mp3",
        "voice/recordings/orders/R01/UAT-01-A1.mp3.exe",
        "/voice/recordings/orders/R01/UAT-01-A1.mp3",
        "voice/recordings/orders/../R01/UAT-01-A1.mp3",
    ):
        assert not voice_audio.AUDIO_PATH.fullmatch(path), path
    held = voice_results.recordings(tmp_path, tmp_path, {"UAT-01-A1": "javascript:alert(1)"})
    assert held is None


# --- the one real run of ffmpeg ------------------------------------------------------------------

RATE = 24000  # the runner's recordings: 24 kHz, 16-bit, two channels


def _tone(path, seconds=1.0):
    """A two-channel WAV: a 440 Hz tone on the left, silence on the right."""
    frames = array.array("h")
    for n in range(int(RATE * seconds)):
        frames.extend((int(12000 * math.sin(2 * math.pi * 440 * n / RATE)), 0))
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(frames.tobytes())


def _energy(mp3) -> tuple[float, float]:
    """The mean absolute sample of each channel once the mp3 is decoded back."""
    raw = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(mp3), "-f", "s16le", "-"],
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    samples = array.array("h", raw[: len(raw) - len(raw) % 4])
    left, right = samples[0::2], samples[1::2]
    return sum(map(abs, left)) / len(left), sum(map(abs, right)) / len(right)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="no ffmpeg on this machine")
def test_ffmpeg_makes_a_two_channel_mp3_that_keeps_left_and_right_apart(tmp_path):
    project, round_dir = _round(tmp_path, slots=SLOTS[:1], recorded=())
    _tone(round_dir / "recordings" / "UAT-01-A1.live-stereo.wav")
    made = voice_audio.publish(round_dir, project, "orders", "R01", voice_audio.converter())
    assert made == {"UAT-01-A1": "voice/recordings/orders/R01/UAT-01-A1.mp3"}
    mp3 = project / made["UAT-01-A1"]
    assert mp3.read_bytes()[:3] == b"ID3"  # an mp3, not the WAV copied
    left, right = _energy(mp3)
    assert left > 1000 and right < left / 50
