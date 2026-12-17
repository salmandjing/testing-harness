"""The org's speech engines, read-only: what a test line can speak and hear callers with, so a
name given to voice-enable is checked before anything is written (voice_speech).

GET    /api/v2/integrations/speech/tts/engines                     text-to-speech engines
GET    /api/v2/integrations/speech/tts/engines/{engineId}/voices   the named engine's voices
GET    /api/v2/integrations/speech/stt/engines                     speech-to-text engines
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from testing_harness.org.genesys.speech import SpeechApi

_PAGE = 100


async def _pages(call: Callable[[dict], Awaitable[dict]]) -> list[dict]:
    items: list[dict] = []
    page = 1
    while True:
        body = await call({"pageSize": _PAGE, "pageNumber": page})
        items += [item for item in body.get("entities") or [] if isinstance(item, dict)]
        if page >= int(body.get("pageCount") or 1):
            return items
        page += 1


def _folded(name: object) -> str:
    return " ".join(str(name or "").split()).casefold()


def _name(value: object) -> str | None:
    """A name as the org gives it, its spacing tidied (one org's engine ends in a space)."""
    return " ".join(str(value).split()) or None if value is not None else None


def _voice(voice: dict) -> dict:
    return {
        "name": _name(voice.get("name")),
        "displayName": _name(voice.get("displayName")),
        "language": voice.get("language"),
        "gender": voice.get("gender"),
        "isDefault": voice.get("isDefault") is True,
    }


async def run_list_speech(api: SpeechApi, *, tts_engine: str | None = None) -> dict:
    """{ttsEngines: [{name, isDefault}], sttEngines: [{name, replacedBy}], voices}. replacedBy
    is the name of the engine Genesys replaced a retired one with, else None. `voices` is the
    voices of the text-to-speech engine named `tts_engine` (its name matched in any case and
    spacing), each {name, displayName, language, gender, isDefault}; None when none is named or
    the org holds no engine by that name."""
    tts = await _pages(api.list_tts_engines)
    stt = await _pages(api.list_stt_engines)
    named = next(
        (e for e in tts if tts_engine and _folded(e.get("name")) == _folded(tts_engine)), None
    )
    voices = None
    if named is not None and named.get("id"):
        voices = [
            _voice(v) for v in await _pages(lambda params: api.list_tts_voices(named["id"], params))
        ]
    return {
        "ttsEngines": [
            {"name": _name(e.get("name")), "isDefault": e.get("isDefault") is True} for e in tts
        ],
        "sttEngines": [
            {
                "name": _name(e.get("name")),
                "replacedBy": _name((e.get("replacedBy") or {}).get("name")),
            }
            for e in stt
        ],
        "voices": voices,
    }
