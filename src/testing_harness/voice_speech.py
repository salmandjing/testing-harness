"""How a template test line speaks, copied from your production flow: what it plays before the
AVA (voice-enable --greeting), the voice it speaks with (--tts-engine with --tts-voice), the
speech recognition it hears callers with (--stt-engine, the production bot flow's engine) and
whether callers can talk over the AVA (--barge-in on|off, the production bot flow's setting).

Without them the line plays nothing before the AVA, speaks with the org's default voice, hears
callers with the platform's default engine and lets them talk over the AVA. An AVA whose
instructions say "the call has just played our greeting" then never introduces itself on the
test line, and one that writes voice tags for its production voice (ElevenLabs'
"[professional]") has them read aloud: both are the line, not the AVA (seen 2026-12-12). A line
that hears only one language, or that keeps only the end of what a caller said over the AVA,
loses requests a production line set otherwise may hear (seen 2026-12-16): so the scan says
what the line speaks and hears with, and voice-enable keeps it for the report (`lineSpeech`).

The engine and the voice are the names your production flow's Architect settings show for the
line's language (a flow export writes them as `textToSpeech: <engine>: voice: <voice>`), such as
"ElevenLabs V4 TTS" and "Alexandra - Conversational and Natural": an engine is an integration of
the org, named by whoever set it up. The scan checks each name against the org's own list
(list_speech, read with integrations:integration:view) before anything is written: one the org
does not hold, a voice in another language, or a retired speech engine is refused, naming what
the org has. When the org could not be asked, the names pass as given and the scan says so. A
line through your own flow (--inbound-flow) takes none of them: that flow's own apply. Pure:
text in, text and dicts out."""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping

from testing_harness import voice_language
from testing_harness.voice_cli import VoiceRefused

GREETING_MAX = 400  # characters: a production greeting or notice, not a script
NAME_MAX = 120
LISTED = 20  # the most names a refusal lists
BARGE_IN = {"on": True, "off": False}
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
    greeting: str | None,
    engine: str | None,
    voice: str | None,
    stt: str | None = None,
    barge_in: str | None = None,
) -> dict:
    """The options as the scan's facts hold them; {} when none is given. --tts-engine and
    --tts-voice go together; --stt-engine names the speech recognition the production bot flow
    uses (its `speechToText` engine, such as Deepgram Flux); --barge-in is on or off."""
    said = _clean(greeting, "--greeting", GREETING_MAX)
    heard = _clean(stt, "--stt-engine", NAME_MAX)
    engine, voice = _clean(engine, "--tts-engine", NAME_MAX), _clean(voice, "--tts-voice", NAME_MAX)
    if (engine is None) != (voice is None):
        raise VoiceRefused(
            "--tts-engine and --tts-voice go together: the engine and the voice your production "
            "flow names for the line's language"
        )
    if barge_in is not None and barge_in not in BARGE_IN:
        raise VoiceRefused(f"--barge-in is on or off, not {barge_in!r}")
    return {
        **({"greeting": said} if said else {}),
        **({"ttsEngine": engine, "ttsVoice": voice} if engine else {}),
        **({"sttEngine": heard} if heard else {}),
        **({"bargeIn": BARGE_IN[barge_in]} if barge_in is not None else {}),
    }


# --- the names, checked against the org ---------------------------------------------------------


def _folded(name: object) -> str:
    return " ".join(str(name or "").split()).casefold()


def _listed(names: list) -> str:
    shown = [str(n) for n in names if n][:LISTED]
    more = len([n for n in names if n]) - len(shown)
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "") if shown else "none"


def _same_language(voice: object, tag: str) -> bool:
    """Whether a voice's language is the line's: the whole tag, or the language alone when either
    names no region."""
    if not voice:
        return True  # a voice that names none is not refused for it
    held, want = str(voice).casefold(), tag.casefold()
    if "-" in held and "-" in want:
        return held == want
    return held.split("-")[0] == want.split("-")[0]


def _voice_problem(speech: Mapping, voices: list, tag: str) -> str | None:
    wanted = _folded(speech["ttsVoice"])
    found = next(
        (v for v in voices if wanted in (_folded(v.get("name")), _folded(v.get("displayName")))),
        None,
    )
    if found is None:
        own = [v.get("name") for v in voices if _same_language(v.get("language"), tag)]
        return (
            f'{speech["ttsEngine"]} has no voice "{speech["ttsVoice"]}" (its voices for {tag}: '
            f"{_listed(own)})"
        )
    if not _same_language(found.get("language"), tag):
        return f'the voice "{speech["ttsVoice"]}" speaks {found["language"]}, not {tag}'
    return None


def _problems(speech: Mapping, org: Mapping, tag: str) -> list[str]:
    """What in `speech` the org does not hold, in words; [] when all of it is there."""
    out = []
    engines = [e for e in org.get("ttsEngines") or [] if isinstance(e, Mapping)]
    if speech.get("ttsEngine"):
        held = any(_folded(e.get("name")) == _folded(speech["ttsEngine"]) for e in engines)
        if not held:
            out.append(
                f'the org has no text-to-speech engine "{speech["ttsEngine"]}" (it has: '
                f"{_listed([e.get('name') for e in engines])})"
            )
        else:
            voices = [v for v in org.get("voices") or [] if isinstance(v, Mapping)]
            problem = _voice_problem(speech, voices, tag)
            out += [problem] if problem else []
    if speech.get("sttEngine"):
        stt = [e for e in org.get("sttEngines") or [] if isinstance(e, Mapping)]
        wanted = _folded(speech["sttEngine"])
        named = next((e for e in stt if _folded(e.get("name")) == wanted), None)
        if named is None:
            out.append(
                f'the org has no speech engine "{speech["sttEngine"]}" (it has: '
                f"{_listed([e.get('name') for e in stt])})"
            )
        elif named.get("replacedBy"):
            out.append(
                f'the speech engine "{speech["sttEngine"]}" is retired: Genesys replaced it with '
                f'{named["replacedBy"]} (give --stt-engine "{named["replacedBy"]}" if your '
                "production flow uses it)"
            )
    return out


def _default_engine(org: Mapping | None) -> str | None:
    engines = [e for e in (org or {}).get("ttsEngines") or [] if isinstance(e, Mapping)]
    return next((e.get("name") for e in engines if e.get("isDefault") is True), None)


# --- what the line speaks with ------------------------------------------------------------------


def line_speech(target: dict, speech: Mapping, org: Mapping | None) -> dict:
    """What the template line speaks and hears with, as voice-enable keeps it (`lineSpeech`):
    its language, the voice given (or None: the org's default, `defaultEngine` when read), the
    speech engine given (None: the platform's default), barge-in, whether a greeting plays first,
    and whether the names were checked against the org."""
    read = org is not None and "unread" not in org
    return {
        "language": voice_language.held(target),
        "voice": (
            f"{speech['ttsEngine']}, {speech['ttsVoice']}" if speech.get("ttsEngine") else None
        ),
        "defaultEngine": _default_engine(org) if read else None,
        "sttEngine": speech.get("sttEngine"),
        "bargeIn": speech.get("bargeIn", True),
        "greeting": bool(speech.get("greeting")),
        "checked": read,
    }


def said(line: Mapping) -> str:
    """A line's speech in words, for the scan, voice-enable and the report: "hears callers in
    French (fr-CA) only, with Deepgram Flux; speaks with ...; callers can talk over the AVA
    (barge-in on)"."""
    tag = str(line.get("language") or voice_language.DEFAULT)
    stt = line.get("sttEngine")
    hears = f"hears callers in {voice_language.name(tag)} only, with " + (
        str(stt) if stt else "the platform's default speech engine"
    )
    if line.get("voice"):
        speaks = f"speaks with {line['voice']}"
    elif line.get("defaultEngine"):
        speaks = f"speaks with the org's default voice (engine {line['defaultEngine']})"
    else:
        speaks = "speaks with the org's default voice"
    barge = (
        "callers can talk over the AVA (barge-in on)"
        if line.get("bargeIn", True)
        else "callers cannot talk over the AVA (barge-in off)"
    )
    return f"{hears}; {speaks}; {barge}"


def check(target: dict, speech: dict, org: Mapping | None = None) -> _Check:
    """The scan's line on how the template line speaks, in the target's language, with each name
    given checked against `org` (list_speech's answer; {"unread": why} when the org could not be
    asked; None when it was not)."""
    tag = voice_language.held(target)
    name = voice_language.name(tag)
    read = org is not None and "unread" not in org
    problems = _problems(speech, org, tag) if read else []
    found = {"speech": dict(speech), "lineSpeech": line_speech(target, speech, org)}
    if problems:
        fix = (
            "give the names your production flow's Architect settings show for the line's "
            "language, or leave them out for the org's defaults"
        )
        return False, f"missing: {'; '.join(problems)} ({fix})", found
    parts = [said(found["lineSpeech"])]
    if speech.get("greeting"):
        parts.insert(0, f'plays "{speech["greeting"]}" before the AVA')
    else:
        parts.insert(0, "plays nothing before the AVA")
    line = "ok: the test line " + "; ".join(parts)
    if speech.get("bargeIn") is None:
        line = line.replace(
            "(barge-in on)", "(barge-in on, the template's default: --barge-in off if yours is)"
        )
    names = [speech.get(k) for k in ("ttsEngine", "sttEngine") if speech.get(k)]
    if names and not read:
        why = (org or {}).get("unread") or "it was not read"
        line += (
            f". The names are not checked against the org ({why}): one it does not hold stops "
            "the line's publish, and the setup says why"
        )
    if not (speech.get("greeting") or speech.get("ttsEngine")):
        line += (
            ". When your production flow plays a greeting or notice first, or speaks with another "
            "voice, give them with --greeting, and --tts-engine with --tts-voice"
        )
    sorry = voice_language.apologies(tag)
    if not voice_language.is_english(tag):
        line += (
            f"; its re-prompt apologies are in {name}"
            if sorry
            else f"; its re-prompt apologies stay English (none written for {name} yet)"
        )
    return True, line, found
