"""list_speech: the org's text-to-speech and speech-to-text engines, and the voices of the one a
test line is asked to speak with, over an in-memory fake org. Every engine and voice is invented."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from testing_harness.org.tools import speech

ENGINE_ID = "e-2"


def _run(c):
    return asyncio.run(c)


@dataclass
class FakeSpeech:
    tts: list = field(
        default_factory=lambda: [
            {"id": "e-1", "name": "Northwind TTS", "isDefault": True, "languages": ["en-US"]},
            {"id": ENGINE_ID, "name": "Contoso Voices ", "isDefault": False},  # as one org has it
        ]
    )
    stt: list = field(
        default_factory=lambda: [
            {"id": "s-1", "name": "Northwind STT", "replacedBy": {"id": "s-2", "name": "Flux"}},
            {"id": "s-2", "name": "Flux"},
        ]
    )
    # the second engine's voices, across two pages
    voices: list = field(
        default_factory=lambda: [
            [
                {
                    "name": "Ada - Calm",
                    "displayName": "Ada",
                    "language": "fr-CA",
                    "gender": "female",
                    "isDefault": True,
                }
            ],  # fmt: skip
            [{"name": "Ben", "language": "en-US", "gender": "male"}],
        ]
    )
    asked: list = field(default_factory=list)

    async def list_tts_engines(self, params):
        self.asked.append(("tts", dict(params)))
        return {"entities": self.tts, "pageCount": 1}

    async def list_tts_voices(self, engine_id, params):
        self.asked.append(("voices", engine_id, dict(params)))
        page = int(params["pageNumber"])
        return {"entities": self.voices[page - 1], "pageCount": len(self.voices)}

    async def list_stt_engines(self, params):
        self.asked.append(("stt", dict(params)))
        return {"entities": self.stt, "pageCount": 1}


def test_the_engines_are_listed_with_the_default_and_what_replaced_a_retired_one():
    # Act
    found = _run(speech.run_list_speech(FakeSpeech()))

    # Assert
    assert found == {
        "ttsEngines": [
            {"name": "Northwind TTS", "isDefault": True},
            {"name": "Contoso Voices", "isDefault": False},
        ],
        "sttEngines": [
            {"name": "Northwind STT", "replacedBy": "Flux"},
            {"name": "Flux", "replacedBy": None},
        ],
        "voices": None,  # no engine named: none read
    }


def test_the_named_engine_s_voices_are_read_on_every_page_its_name_matched_in_any_case():
    api = FakeSpeech()

    found = _run(speech.run_list_speech(api, tts_engine="  contoso VOICES "))

    assert found["voices"] == [
        {
            "name": "Ada - Calm",
            "displayName": "Ada",
            "language": "fr-CA",
            "gender": "female",
            "isDefault": True,
        },  # fmt: skip
        {
            "name": "Ben",
            "displayName": None,
            "language": "en-US",
            "gender": "male",
            "isDefault": False,
        },  # fmt: skip
    ]
    assert [a[1] for a in api.asked if a[0] == "voices"] == [ENGINE_ID, ENGINE_ID]


def test_an_engine_the_org_does_not_hold_reads_no_voices():
    api = FakeSpeech()

    found = _run(speech.run_list_speech(api, tts_engine="Fabrikam Speech"))

    assert found["voices"] is None
    assert not [a for a in api.asked if a[0] == "voices"]
