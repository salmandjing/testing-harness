"""How a template test line speaks (voice_speech): the production flow's greeting and voice, given
to voice-enable, and the re-prompt apologies in the line's language (vendor edit 11)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from voice_kit import _session

from test_voice_only import _facts, _init_config, _org
from testing_harness import voice_language, voice_only, voice_speech
from testing_harness.voice_cli import VoiceRefused

ENGINE, VOICE = "ElevenLabs V4 TTS", "Alexandra - Conversational and Natural"
GREETING = "Bonjour, ici l'agent virtuel de iA Groupe financier."


# --- the options --------------------------------------------------------------------------------


def test_no_option_gives_nothing_and_each_is_kept_as_given_with_its_spaces_folded():
    assert voice_speech.parsed(None, None, None) == {}
    assert voice_speech.parsed(f"  {GREETING}\n", ENGINE, f" {VOICE} ") == {
        "greeting": GREETING,
        "ttsEngine": ENGINE,
        "ttsVoice": VOICE,
    }


@pytest.mark.parametrize(("engine", "voice"), [(ENGINE, None), (None, VOICE)])
def test_an_engine_and_a_voice_go_together(engine, voice):
    with pytest.raises(VoiceRefused, match="--tts-engine and --tts-voice go together"):
        voice_speech.parsed(None, engine, voice)


@pytest.mark.parametrize(
    ("greeting", "said"),
    [
        ("   ", "is empty"),
        ("x" * (voice_speech.GREETING_MAX + 1), "characters"),
        ('Say "hello"', "double quote"),
        ("Hello​ there", "control character"),
    ],
)
def test_a_greeting_the_flow_cannot_carry_is_refused(greeting, said):
    with pytest.raises(VoiceRefused, match=said):
        voice_speech.parsed(greeting, None, None)


# --- the scan's line ----------------------------------------------------------------------------


def test_the_scan_says_the_default_line_and_how_to_copy_the_production_one():
    ok, line, facts = voice_speech.check({"language": "en-US"}, {})

    assert ok and facts == {"speech": {}}
    assert "plays nothing before the AVA" in line and "--greeting" in line
    assert "apologies" not in line  # English keeps the template's own


def test_the_scan_names_the_greeting_the_voice_and_the_apologies_language():
    speech = voice_speech.parsed(GREETING, ENGINE, VOICE)

    _, line, facts = voice_speech.check({"language": "fr-CA"}, speech)

    assert f'plays "{GREETING}" before the AVA' in line
    assert f"speaks with {ENGINE}, voice {VOICE}" in line
    assert "its re-prompt apologies are in French (fr-CA)" in line
    assert facts == {"speech": speech}


def test_a_language_with_no_apologies_written_says_they_stay_english():
    _, line, _ = voice_speech.check({"language": "ko-KR"}, {})

    assert "its re-prompt apologies stay English (none written for Korean (ko-KR) yet)" in line


# --- the line's config --------------------------------------------------------------------------


def _config(tmp_path, language: str, speech: dict) -> dict:
    facts = _facts()
    facts["target"] = {**facts["target"], "language": language}
    facts["speech"] = speech
    return voice_only.config(_init_config(), facts, _session(_org(), tmp_path))["genesys"]


def test_the_template_line_carries_the_greeting_the_voice_and_the_apologies(tmp_path):
    genesys = _config(tmp_path, "fr-CA", voice_speech.parsed(GREETING, ENGINE, VOICE))

    assert genesys["outbound_greeting"] == GREETING  # render.js plays it before the bot flow
    assert genesys["tts"]["engine"] == ENGINE and genesys["tts"]["voice"] == VOICE
    assert genesys["bot_settings"]["apologies"] == voice_language.APOLOGIES["fr"]


def test_an_english_line_without_options_is_the_template_as_it_was(tmp_path):
    genesys = _config(tmp_path, "en-US", {})

    assert genesys["outbound_greeting"] is None
    assert genesys["tts"]["engine"] is None and genesys["tts"]["voice"] is None
    assert genesys["bot_settings"]["apologies"] is None


def test_every_language_with_apologies_has_all_five():
    keys = set(voice_language.APOLOGIES["fr"])
    assert len(keys) == 5
    assert all(set(held) == keys for held in voice_language.APOLOGIES.values())
    assert all(code in voice_language.SPOKEN for code in voice_language.APOLOGIES)


def test_the_speech_recognition_engine_reaches_the_line_and_the_scan(tmp_path):
    speech = voice_speech.parsed(None, None, None, "Deepgram Flux")

    _, line, _ = voice_speech.check({"language": "fr-CA"}, speech)
    genesys = _config(tmp_path, "fr-CA", speech)

    assert speech == {"sttEngine": "Deepgram Flux"}
    assert "hears callers with Deepgram Flux" in line
    assert genesys["stt"] == {"engine": "Deepgram Flux"}
