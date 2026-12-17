"""A recording with no sound is no recording (vendor/voice-uat/README.md, edit 16). Genesys can
report a call's recording ready and still send a file that holds only a header or a few hundred
bytes (seen 2026-12-16: six of 25 calls in one round), and the bundled CLI kept it: the judge got
an empty buffer (judge_error_input_audio_buffer_commit_empty) and the report played silence. Now
the download refuses one with under a second of audio, so the runner retries it, and the judge
passes over one kept before, as it does a missing file. Every recording here is a generated tone,
never a call; no test reaches OpenAI or an org."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))

import array
import json
import math
import subprocess
import wave

import pytest
from voice_kit import node_ready

LIB = (
    Path(__file__).resolve().parents[1]
    / "vendor"
    / "voice-uat"
    / "aux-ava-voice-tests"
    / "scripts"
    / "lib"
)
RATE = 8000  # Genesys's recordings: 8 kHz

needs_node = pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")


def _tone(path: Path, seconds: float, hz: float = 440.0, channels: int = 1) -> Path:
    """A 16-bit WAV of `seconds` of a tone, on every channel."""
    path.parent.mkdir(parents=True, exist_ok=True)
    count = int(RATE * seconds)
    one = [int(8000 * math.sin(2 * math.pi * hz * i / RATE)) for i in range(count)]
    frames = array.array("h", [s for s in one for _ in range(channels)])
    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(frames.tobytes())
    return path


def _node(script: str, *args: object) -> object:
    """Run `script` with the bundled lib folder as argv[1], then `args`; its printed JSON."""
    out = subprocess.run(
        ["node", "-e", script, str(LIB), *map(str, args)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert out.returncode == 0, (out.stderr.strip().splitlines() or ["(no stderr)"])[-1]
    return json.loads(out.stdout)


HAS_AUDIO = """
const fs = require('node:fs');
const { hasAudio } = require(process.argv[1] + '/wav-pcm.js');
console.log(JSON.stringify(process.argv.slice(2).map((p) => hasAudio(fs.readFileSync(p)))));
"""


@needs_node
def test_under_a_second_of_audio_or_no_wav_at_all_counts_as_no_audio(tmp_path):
    # Arrange
    header_only = _tone(tmp_path / "header-only.wav", 0)
    few_bytes = _tone(tmp_path / "few-bytes.wav", 0.05)  # 400 frames: a few hundred bytes
    second = _tone(tmp_path / "second.wav", 1.0)
    call = _tone(tmp_path / "call.wav", 3.0)
    not_wav = tmp_path / "not.wav"
    not_wav.write_bytes(b"<html>not a recording</html>" * 4)

    # Act
    found = _node(HAS_AUDIO, header_only, few_bytes, second, call, not_wav)

    # Assert
    assert found == [False, False, True, True, False]


SAVE_ONE = """
const fs = require('node:fs');
const { saveSlotRecording } = require(process.argv[1] + '/genesys-recording-download.js');
const buffer = fs.readFileSync(process.argv[2]);
const client = {
  fetchConversationRecordingWav: async () => ({ kind: 'binary', buffer }),
  sleep: async () => {},
};
saveSlotRecording({
  client, conversationId: 'c-1', recordingId: 'r-1', outFile: process.argv[3], slotId: 'UAT-01-A1',
}).then((r) => console.log(JSON.stringify({ ok: r.ok, written: fs.existsSync(process.argv[3]) })));
"""


@needs_node
def test_a_downloaded_recording_with_no_audio_is_refused_and_never_written(tmp_path):
    # Arrange: Genesys sends back a few hundred bytes, more than a bare header
    few_bytes = _tone(tmp_path / "sent.wav", 0.05)
    out = tmp_path / "audio" / "genesys" / "UAT-01-A1.wav"

    # Act
    saved = _node(SAVE_ONE, few_bytes, out)

    # Assert: not ok, so the runner retries it; nothing for the judge or the report to pick up
    assert saved == {"ok": False, "written": False}


@needs_node
def test_a_downloaded_recording_with_audio_is_written(tmp_path):
    sent = _tone(tmp_path / "sent.wav", 2.0)
    out = tmp_path / "audio" / "genesys" / "UAT-01-A1.wav"

    saved = _node(SAVE_ONE, sent, out)

    assert saved == {"ok": True, "written": True}
    assert out.read_bytes() == sent.read_bytes()


SAVE_LEGS = """
const fs = require('node:fs');
const { saveSlotRecordingLegs } = require(process.argv[1] + '/recording-dual-legs.js');
const legs = {
  'uri-0': fs.readFileSync(process.argv[2]),
  'uri-1': fs.readFileSync(process.argv[3]),
};
const client = { fetchBinaryAbsolute: async (uri) => legs[uri] };
const recordingBody = { mediaUris: { 0: { mediaUri: 'uri-0' }, 1: { mediaUri: 'uri-1' } } };
const outDir = process.argv[4];
saveSlotRecordingLegs({
  client, conversationId: 'c-1', recordingId: 'r-1', outDir, slotId: 'UAT-01-A1', recordingBody,
}).then((r) => console.log(JSON.stringify({
  ok: r.ok, files: fs.existsSync(outDir) ? fs.readdirSync(outDir).sort() : [],
})));
"""


@needs_node
def test_two_legs_with_no_audio_are_refused_and_no_leg_or_stereo_file_is_written(tmp_path):
    # Arrange: each side a few hundred bytes, unlike each other (so not one mix)
    caller = _tone(tmp_path / "sent0.wav", 0.05, hz=300)
    ava = _tone(tmp_path / "sent1.wav", 0.05, hz=900)
    out = tmp_path / "audio" / "genesys"

    # Act
    saved = _node(SAVE_LEGS, caller, ava, out)

    # Assert
    assert saved == {"ok": False, "files": []}


@needs_node
def test_two_legs_with_audio_make_the_stereo_recording(tmp_path):
    caller = _tone(tmp_path / "sent0.wav", 2.0, hz=300)
    ava = _tone(tmp_path / "sent1.wav", 2.0, hz=900)
    out = tmp_path / "audio" / "genesys"

    saved = _node(SAVE_LEGS, caller, ava, out)

    assert saved == {
        "ok": True,
        "files": ["UAT-01-A1.leg0.wav", "UAT-01-A1.leg1.wav", "UAT-01-A1.stereo.wav"],
    }


JUDGE = """
globalThis.fetch = async () => { throw new Error('no network in tests'); };
const { judgeSlot } = require(process.argv[1] + '/unified-audio-judge.js');
judgeSlot({
  roundDir: process.argv[2],
  slotId: 'UAT-01-A1',
  uat: { id: 'UAT-01' },
  call: { slot_id: 'UAT-01-A1' },
  config: {},
  writeFiles: false,
  genesysLatency: {},
  recordingTimeline: null,
  avaSpecText: '',
  apiKey: 'test-key-not-real',
  createSocket: () => { throw new Error('no network in tests'); },
  sleep: async () => {},
}).then((r) => console.log(JSON.stringify({ ok: r.ok, error: r.error || null })))
  .catch((e) => console.log(JSON.stringify({ ok: false, error: 'threw' })));
"""


@needs_node
def test_the_judge_passes_over_a_kept_recording_with_no_audio_as_if_it_were_missing(tmp_path):
    # Arrange: a round from before this edit, its Genesys recording kept with no audio in it
    round_dir = tmp_path / "rounds" / "R01"
    genesys = round_dir / "audio" / "genesys"
    _tone(genesys / "UAT-01-A1.stereo.wav", 0.05, channels=2)
    _tone(genesys / "UAT-01-A1.leg0.wav", 0.05, hz=300)
    _tone(genesys / "UAT-01-A1.leg1.wav", 0.05, hz=900)

    # Act
    judged = _node(JUDGE, round_dir)

    # Assert: nothing to hear, said before any judging is paid for
    assert judged == {"ok": False, "error": "judge_no_audio_available"}
