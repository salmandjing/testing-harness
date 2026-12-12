"""How a template test line speaks, copied from your production flow: what it plays before the
AVA (voice-enable --greeting), the voice it speaks with (--tts-engine with --tts-voice) and the
speech recognition it hears callers with (--stt-engine, the production bot flow's engine).

Without them the line plays nothing before the AVA and speaks with the platform's default voice.
An AVA whose instructions say "the call has just played our greeting" then never introduces itself
on the test line, and one that writes voice tags for its production voice (ElevenLabs'
"[professional]") has them read aloud: both are the line, not the AVA (seen 2026-12-12).

The engine and the voice are the names your production flow's Architect settings show for the
line's language (a flow export writes them as `textToSpeech: <engine>: voice: <voice>`), such as
"ElevenLabs V4 TTS" and "Alexandra - Conversational and Natural": an engine is an integration of
the org, named by whoever set it up. They are passed as given; a name the org does not hold stops
the test line's publish, and the setup says why. A line through your own flow (--inbound-flow)
takes neither: that flow's own apply. Pure: text in, text and dicts out."""

from __future__ import annotations

import unicodedata

from testing_harness import voice_language
from testing_harness.voice_cli import VoiceRefused

GREETING_MAX = 400  # characters: a production greeting or notice, not a script
NAME_MAX = 120
_Check = tuple[bool, str, dict]


def _clean(text: str | None, flag: str, limit: int) -> str | None:
    if text is None:
        return None
    said = " ".join(str(text).split())
    if not said:
        raise VoiceRefused(
            f"{flag} is empty: give the text your production flow has, or leave it out"
        )
    if len(said) > limit:
        raise VoiceRefused(f"{flag} is {len(said)} characters: {limit} at most")
    if any(unicodedata.category(c) in ("Cc", "Cf") for c in said) or '"' in said:
        raise VoiceRefused(
            f"{flag} holds a double quote or a control character, which the flow's text cannot "
            "carry: leave them out"
        )
    return said


def parsed(
    greeting: str | None, engine: str | None, voice: str | None, stt: str | None = None
) -> dict:
    """The options as the scan's facts hold them; {} when none is given. --tts-engine and
    --tts-voice go together; --stt-engine names the speech recognition the production bot flow
    uses (its `speechToText` engine, such as Deepgram Flux)."""
    said = _clean(greeting, "--greeting", GREETING_MAX)
    heard = _clean(stt, "--stt-engine", NAME_MAX)
    engine, voice = _clean(engine, "--tts-engine", NAME_MAX), _clean(voice, "--tts-voice", NAME_MAX)
    if (engine is None) != (voice is None):
        raise VoiceRefused(
            "--tts-engine and --tts-voice go together: the engine and the voice your production "
            "flow names for the line's language"
        )
    return {
        **({"greeting": said} if said else {}),
        **({"ttsEngine": engine, "ttsVoice": voice} if engine else {}),
        **({"sttEngine": heard} if heard else {}),
    }


def check(target: dict, speech: dict) -> _Check:
    """The scan's line on how the template line speaks, in the target's language."""
    tag = voice_language.held(target)
    name = voice_language.name(tag)
    parts = []
    if speech.get("greeting"):
        parts.append(f'plays "{speech["greeting"]}" before the AVA')
    if speech.get("ttsEngine"):
        parts.append(
            f"speaks with {speech['ttsEngine']}, voice {speech['ttsVoice']} (as named: one the org "
            "does not hold stops the line's publish, and the setup says why)"
        )
    if speech.get("sttEngine"):
        parts.append(f"hears callers with {speech['sttEngine']}")
    if not parts:
        said = (
            f"ok: the test line plays nothing before the AVA and speaks with the platform's "
            f"default voice for {name}. When your production flow plays a greeting or notice "
            "first, or speaks with another voice, give them with --greeting, and --tts-engine "
            "with --tts-voice"
        )
    else:
        said = "ok: the test line " + " and ".join(parts)
    sorry = voice_language.apologies(tag)
    if not voice_language.is_english(tag):
        said += (
            f"; its re-prompt apologies are in {name}"
            if sorry
            else f"; its re-prompt apologies stay English (none written for {name} yet)"
        )
    return True, said, {"speech": dict(speech)}
