"""AvaAdminApi: the Platform reads of an AVA and its versions, as a Protocol seam plus a live
HTTP-backed implementation. Tools depend on the Protocol, so tests inject a fake.

Endpoints:
  GET    /api/v2/agentic/virtualagents/{id}                    -> AVA entity
  GET    /api/v2/agentic/virtualagents/{id}/versions/{ver}     -> a version (definition + status)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from testing_harness.org.genesys.client import GenesysClient
from testing_harness.org.genesys.ids import path_id, path_version

_AVAS = "/api/v2/agentic/virtualagents"


def _ava(agent_id: str) -> str:
    """The AVA's path, once its id is a UUID (genesys.ids)."""
    return f"{_AVAS}/{path_id(agent_id, 'agentId')}"


def _version(agent_id: str, version: str) -> str:
    return f"{_ava(agent_id)}/versions/{path_version(version)}"


class AvaAdminApi(Protocol):
    async def get_ava(self, agent_id: str) -> dict: ...
    async def get_version(self, agent_id: str, version: str) -> dict: ...


@dataclass
class LiveAvaAdminApi:
    client: GenesysClient

    async def get_ava(self, agent_id: str) -> dict:
        return await self.client.request("GET", _ava(agent_id))

    async def get_version(self, agent_id: str, version: str) -> dict:
        return await self.client.request("GET", _version(agent_id, version))
