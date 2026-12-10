"""CallRouteApi: the org's call routes (which numbers open which flow), as a Protocol seam plus
a live HTTP-backed implementation.

Endpoint:
  GET    /api/v2/architect/ivrs?pageSize=&pageNumber=      call routes (each one's dnis)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from testing_harness.org.genesys.client import GenesysClient

_IVRS = "/api/v2/architect/ivrs"


class CallRouteApi(Protocol):
    async def list_ivrs(self, params: dict) -> dict: ...


@dataclass
class LiveCallRouteApi:
    client: GenesysClient

    async def list_ivrs(self, params: dict) -> dict:
        return await self.client.request("GET", _IVRS, params=params)
