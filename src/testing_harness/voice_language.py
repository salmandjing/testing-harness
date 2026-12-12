"""The language a voice test is in: the one callers speak to the AVA. It sets three things at once:
the test line's flows (their language, so the platform's speech recognition and voice for it),
the simulated caller's language, and the language the judge expects the agent to answer in.

The AVA itself names no language (its definition has none): the calling flow sets it. So the
language is yours to give, once, with voice-target --language, as a language and a region
(fr-CA, ja-JP). en-US when none is given.

One language a line: a bilingual AVA is tested one language at a time, the way a production flow
sets one before it hands the call over. A caller changing language mid-call restarts the AVA
today (native language switching is on the 2027 roadmap), so a mixed-language call would test a
known product gap, not the AVA.

A language is checked against the 57 the bundled caller model speaks (SPOKEN mirrors the bundled
CLI's languages.js OPENAI_SUPPORTED; a test keeps the two equal). Only PROVEN has been through a
passing voice test on this harness; any other is marked unproven where it is named.

Pure: it returns text and touches no file, process or network."""

from __future__ import annotations

import re

DEFAULT = "en-US"
# The languages a voice test on this harness has passed in, end to end.
PROVEN = frozenset({"en-US"})
# The bundled caller model's 57 spoken languages, by base code (languages.js OPENAI_SUPPORTED).
SPOKEN = {
    "af": "Afrikaans",
    "ar": "Arabic",
    "hy": "Armenian",
    "az": "Azerbaijani",
    "be": "Belarusian",
    "bs": "Bosnian",
    "bg": "Bulgarian",
    "ca": "Catalan",
    "zh": "Chinese",
    "hr": "Croatian",
    "cs": "Czech",
    "da": "Danish",
    "nl": "Dutch",
    "en": "English",
    "et": "Estonian",
    "fi": "Finnish",
    "fr": "French",
    "gl": "Galician",
    "de": "German",
    "el": "Greek",
    "he": "Hebrew",
    "hi": "Hindi",
    "hu": "Hungarian",
    "is": "Icelandic",
    "id": "Indonesian",
    "it": "Italian",
    "ja": "Japanese",
    "kn": "Kannada",
    "kk": "Kazakh",
    "ko": "Korean",
    "lv": "Latvian",
    "lt": "Lithuanian",
    "mk": "Macedonian",
    "ms": "Malay",
    "mr": "Marathi",
    "mi": "Maori",
    "ne": "Nepali",
    "no": "Norwegian",
    "fa": "Persian",
    "pl": "Polish",
    "pt": "Portuguese",
    "ro": "Romanian",
    "ru": "Russian",
    "sr": "Serbian",
    "sk": "Slovak",
    "sl": "Slovenian",
    "es": "Spanish",
    "sw": "Swahili",
    "sv": "Swedish",
    "tl": "Tagalog",
    "ta": "Tamil",
    "th": "Thai",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "ur": "Urdu",
    "vi": "Vietnamese",
    "cy": "Welsh",
}
# A language and a region, as a Genesys flow takes it: fr-CA, ja-JP (an underscore is read as -).
_TAG = re.compile(r"^([A-Za-z]{2})[-_]([A-Za-z]{2})$")


class LanguageRefused(ValueError):
    """A language a voice test cannot be in, with what to give instead."""


def parse(raw: str) -> str:
    """`raw` as a tag, its language in lower case and its region in upper case ("fr-ca" gives
    "fr-CA"). Refused when it is not a language and a region, or the caller model does not speak
    the language."""
    text = str(raw or "").strip()
    found = _TAG.match(text)
    if found is None:
        raise LanguageRefused(
            f"{text or 'an empty language'} is not a language and a region: give it as a test "
            "line's flow sets it, as fr-CA, ja-JP or en-GB"
        )
    base, region = found.group(1).lower(), found.group(2).upper()
    if base not in SPOKEN:
        raise LanguageRefused(
            f"{base}-{region}: the caller model that phones the AVA does not speak this language, "
            "so a voice test cannot be run in it"
        )
    return f"{base}-{region}"


def held(evidence: dict | None) -> str:
    """The language a Voice target record holds: DEFAULT for one named before languages were."""
    found = (evidence or {}).get("language")
    return str(found) if found else DEFAULT


def line(tag: str) -> str:
    """The tag as a Genesys flow's language: lower case ("fr-CA" gives "fr-ca")."""
    return tag.lower()


def name(tag: str) -> str:
    """The language's name and the tag: "French (fr-CA)"."""
    return f"{SPOKEN.get(tag.split('-')[0].lower(), tag)} ({tag})"


def is_english(tag: str) -> bool:
    return tag.split("-")[0].lower() == "en"


def unproven(tag: str) -> str | None:
    """What to say of a language no voice test on this harness has passed in yet; None for one
    that has."""
    if tag in PROVEN:
        return None
    return (
        f"{name(tag)} is unproven here: no voice test in it has passed on this harness yet, so "
        "a failure may be the line's speech settings for it (the platform's default voice and "
        "speech recognition), not the AVA"
    )
