"""FlowApi: the Architect flow listing, as a Protocol seam plus a live HTTP-backed implementation.

Endpoint:
  GET    /api/v2/flows?name=&type=&pageSize=&pageNumber=   list (pageCount pagination)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from testing_harness.org.genesys.client import GenesysClient


class FlowApi(Protocol):
    async def list_flows(self, params: dict) -> dict: ...


@dataclass
class LiveFlowApi:
    client: GenesysClient

    async def list_flows(self, params: dict) -> dict:
        return await self.client.request("GET", "/api/v2/flows", params=params)
