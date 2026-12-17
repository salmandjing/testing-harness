"""SpeechApi: the org's speech engines (which voices a flow can speak with, and which engines can
hear callers), as a Protocol seam plus a live HTTP-backed implementation.

Endpoints:
  GET    /api/v2/integrations/speech/tts/engines?pageSize=&pageNumber=              TTS engines
  GET    /api/v2/integrations/speech/tts/engines/{engineId}/voices?pageSize=&pageNumber=  voices
  GET    /api/v2/integrations/speech/stt/engines?pageSize=&pageNumber=              STT engines
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from urllib.parse import quote

from testing_harness.org.genesys.client import GenesysClient

_TTS = "/api/v2/integrations/speech/tts/engines"
_STT = "/api/v2/integrations/speech/stt/engines"


class SpeechApi(Protocol):
    async def list_tts_engines(self, params: dict) -> dict: ...

    async def list_tts_voices(self, engine_id: str, params: dict) -> dict: ...

    async def list_stt_engines(self, params: dict) -> dict: ...


@dataclass
class LiveSpeechApi:
    client: GenesysClient

    async def list_tts_engines(self, params: dict) -> dict:
        return await self.client.request("GET", _TTS, params=params)

    async def list_tts_voices(self, engine_id: str, params: dict) -> dict:
        path = f"{_TTS}/{quote(engine_id, safe='')}/voices"
        return await self.client.request("GET", path, params=params)

    async def list_stt_engines(self, params: dict) -> dict:
        return await self.client.request("GET", _STT, params=params)
