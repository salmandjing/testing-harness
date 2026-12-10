"""ResourceReadApi: the thin read seam behind list_resources. One GET per page; the orchestrator
(tools/resources.py) owns pagination and dispatch.

Endpoints:
  GET /api/v2/agentic/virtualagents      -> AVAs            (pageNumber/pageSize, pageCount)
  GET /api/v2/integrations/actions       -> DataActions     (pageNumber/pageSize, pageCount)
  GET /api/v2/knowledge/knowledgebases   -> KnowledgeBases  (pageSize, nextUri cursor)
  GET /api/v2/knowledge/settings         -> KnowledgeSettings (pageSize, nextUri cursor)
  GET /api/v2/knowledge/sources          -> KnowledgeSources  (pageSize, nextUri cursor)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from testing_harness.org.genesys.client import GenesysClient


class ResourceReadApi(Protocol):
    async def list_page(self, path: str, params: dict) -> dict: ...
    async def follow(self, uri: str) -> dict: ...


@dataclass
class LiveResourceReadApi:
    client: GenesysClient

    async def list_page(self, path: str, params: dict) -> dict:
        return await self.client.request("GET", path, params=params)

    async def follow(self, uri: str) -> dict:
        # nextUri is a ready-to-call path (with its own query string).
        return await self.client.request("GET", uri)
