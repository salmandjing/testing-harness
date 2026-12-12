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


# The template bot flow's five re-prompt apologies (vendor edit 11) in a line's language, by base
# code: this tool's own wording, unproven like the languages; a language not here keeps the
# template's English. Keys as render.js apologyBlocks reads them.
APOLOGIES = {
    "fr": {
        "no_match": "Pardon.",
        "no_input": "Pardon, je n'ai pas entendu.",
        "no_to_confirmation": "Toutes mes excuses.",
        "confirmation_no_match": "Pardon, répondez par oui ou par non.",
        "confirmation_no_input": "Pardon, je n'ai pas entendu. Répondez par oui ou par non.",
    },
    "es": {
        "no_match": "Perdón.",
        "no_input": "Perdón, no le escuché.",
        "no_to_confirmation": "Disculpe, me equivoqué.",
        "confirmation_no_match": "Perdón, responda sí o no.",
        "confirmation_no_input": "Perdón, no le escuché. Responda sí o no.",
    },
    "de": {
        "no_match": "Entschuldigung.",
        "no_input": "Entschuldigung, ich habe Sie nicht gehört.",
        "no_to_confirmation": "Mein Fehler.",
        "confirmation_no_match": "Entschuldigung, bitte antworten Sie mit Ja oder Nein.",
        "confirmation_no_input": (
            "Entschuldigung, ich habe Sie nicht gehört. Bitte antworten Sie mit Ja oder Nein."
        ),
    },
    "it": {
        "no_match": "Mi scusi.",
        "no_input": "Mi scusi, non l'ho sentita.",
        "no_to_confirmation": "Errore mio.",
        "confirmation_no_match": "Mi scusi, risponda sì o no.",
        "confirmation_no_input": "Mi scusi, non l'ho sentita. Risponda sì o no.",
    },
    "pt": {
        "no_match": "Desculpe.",
        "no_input": "Desculpe, não ouvi.",
        "no_to_confirmation": "Erro meu.",
        "confirmation_no_match": "Desculpe, responda sim ou não.",
        "confirmation_no_input": "Desculpe, não ouvi. Responda sim ou não.",
    },
    "nl": {
        "no_match": "Sorry.",
        "no_input": "Sorry, ik heb u niet gehoord.",
        "no_to_confirmation": "Mijn fout.",
        "confirmation_no_match": "Sorry, antwoord met ja of nee.",
        "confirmation_no_input": "Sorry, ik heb u niet gehoord. Antwoord met ja of nee.",
    },
    "ja": {
        "no_match": "すみません。",
        "no_input": "すみません、聞き取れませんでした。",
        "no_to_confirmation": "失礼しました。",
        "confirmation_no_match": "すみません、はいかいいえでお答えください。",
        "confirmation_no_input": "すみません、聞き取れませんでした。はいかいいえでお答えください。",
    },
}


def apologies(tag: str) -> dict | None:
    """The line's re-prompt apologies in its language; None for English (the template's own) and
    for a language with none written here (the template's English stays)."""
    if is_english(tag):
        return None
    held = APOLOGIES.get(tag.split("-")[0].lower())
    return dict(held) if held else None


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
