"""The line's own speech before the AVA (vendor edits 12 and 13): Genesys logs only what the AVA's
bot flow says and hears, so a greeting or notice the calling flow plays first is no reporting
turn. The timeline gives it a row the caller heard, with its words and time, and the judge counts
it toward what the caller is told, never toward the AVA's own words or actions."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))

import json
import subprocess

import pytest
from voice_kit import node_ready

MAIN = Path(__file__).resolve().parents[1] / "vendor" / "voice-uat" / "aux-ava-voice-tests"
LIB = MAIN / "scripts" / "lib" / "genesys-authoritative-timeline.js"
GREETING = "Bonjour ! Je suis l'agent virtuel de Groupe Exemple."
HEARD_GREETING = "Bonjour, je suis l'agent virtuel de Groupe Exemple"  # as the caller heard it

BUILD = """
const { buildAuthoritativeTimeline, timelineMarkdown } = require(process.argv[1]);
const timeline = buildAuthoritativeTimeline(JSON.parse(process.argv[2]));
console.log(JSON.stringify({ timeline, markdown: timelineMarkdown(timeline).join('\\n') }));
"""

TURNS = [
    {"turn_index": 1, "bot_prompts": "Puis-je parler à Camille?", "ava_processing_start_ms": 6500,
     "turn_complete_ms": 6900},
    {"turn_index": 2, "user_input": "Oui, c'est moi.", "input_started_ms": 10500,
     "ava_processing_start_ms": 11000, "turn_complete_ms": 12200,
     "bot_prompts": "[professional] Merci, Camille. Avez-vous deux minutes?"},
]  # fmt: skip
HEARD = [
    {"speaker": "tester", "start": 2900, "text": "Allô ?"},
    {"speaker": "tester", "start": 4300, "text": "Bonjour."},
    {"speaker": "agent", "start": 4500, "text": HEARD_GREETING},
    {"speaker": "tester", "start": 7100, "text": "Oui."},
    {"speaker": "agent", "start": 9700, "text": "Puis-je parler à Camille"},
    {"speaker": "tester", "start": 10900, "text": "Oui, c'est moi."},
    {"speaker": "agent", "start": 12500, "text": "Merci, Camille. Avez-vous deux minutes"},
]  # fmt: skip
# The AVA leg's recorded speech: the line's greeting, then the AVA's two prompts.
AVA_LEG = [
    {"start_ms": 1700, "end_ms": 3000},
    {"start_ms": 3400, "end_ms": 5200},
    {"start_ms": 7300, "end_ms": 8800},
    {"start_ms": 12500, "end_ms": 19600},
]


def _timeline(**given) -> dict:
    args = {"reportingTurns": TURNS, "recordingOffsetMs": 0, "vadAvaRegions": AVA_LEG,
            "xaiTranscript": HEARD, **given}  # fmt: skip
    out = subprocess.run(
        ["node", "-e", BUILD, str(LIB), json.dumps(args)],
        capture_output=True, text=True, timeout=60, check=False,
    )  # fmt: skip
    assert out.returncode == 0, out.stderr[-400:]
    return json.loads(out.stdout)


pytestmark = pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")


def test_a_greeting_the_line_was_given_is_turn_zero_with_its_words_and_time():
    built = _timeline(flowGreeting=GREETING, flowGreetingNote="placeholder")

    first = built["timeline"]["sequence"][0]
    assert first["who"] == "flow" and first["text"] == GREETING
    # the AVA leg's speech before the AVA's first prompt at 7.3 s
    assert (first["audio_start_ms"], first["audio_end_ms"]) == (1700, 5200)
    assert first["source"] == "line_greeting"
    assert "placeholder" not in built["markdown"]
    assert "Who = `flow` is the phone line's own speech before the AVA" in built["markdown"]


def test_without_a_greeting_given_the_row_is_what_the_caller_heard_before_the_ava():
    built = _timeline()  # a line through the customer's own flow: its greeting is not ours to know

    first = built["timeline"]["sequence"][0]
    assert first["who"] == "flow" and first["source"] == "caller_heard"
    assert first["text"] == HEARD_GREETING
    assert [row["who"] for row in built["timeline"]["sequence"][1:]] == ["ava", "caller", "ava"]


def test_a_line_that_plays_nothing_before_the_ava_has_no_line_row():
    quiet = [row for row in HEARD if row["start"] != 4500]

    built = _timeline(xaiTranscript=quiet)

    assert built["timeline"]["sequence"][0]["who"] == "ava"
    assert "Who = `flow`" not in built["markdown"]


def test_caller_speech_over_the_greeting_is_not_a_mismatch_but_speech_after_it_still_is():
    calm = _timeline(flowGreeting=GREETING)
    extra = [{"speaker": "tester", "start": 13000 + i, "text": f"Et {i}?"} for i in range(3)]
    noisy = _timeline(flowGreeting=GREETING, xaiTranscript=HEARD + extra)

    assert calm["timeline"]["timeline_unreliable"] is False
    assert noisy["timeline"]["timeline_unreliable"] is True


def test_both_judges_judge_the_phone_call_as_the_caller_heard_it_greeting_included():
    briefs = (MAIN / "scripts" / "lib" / "briefs.js").read_text()
    template = (MAIN / "templates" / "judge-prompt.md").read_text()
    only = "Never fail an assertion only because the line, not the AVA, said it."

    for prompt in (briefs, template):
        assert only in prompt and "as the caller heard it" in prompt
    assert "4a. **Judge the phone call as the caller heard it**" in briefs


def test_both_judges_write_a_failure_as_one_sentence_and_never_a_fix():
    briefs = (MAIN / "scripts" / "lib" / "briefs.js").read_text()
    template = (MAIN / "templates" / "judge-prompt.md").read_text()

    assert "`evidence` is ONE short sentence saying what went wrong on the call" in briefs
    assert "never suggest a fix in it" in briefs
    assert "ONE short sentence saying what went wrong on the call, never a fix." in template


def test_both_judges_judge_a_does_not_assertion_once_its_situation_comes_up():
    briefs = (MAIN / "scripts" / "lib" / "briefs.js").read_text()
    template = (MAIN / "templates" / "judge-prompt.md").read_text()
    exercised = "is exercised as soon as the call reaches the situation it names: `pass` when"

    assert exercised in briefs and exercised in template
