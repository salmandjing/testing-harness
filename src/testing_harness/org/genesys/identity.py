"""The org behind the credentials, and what its OAuth client may do there.

Endpoints:
  GET /api/v2/organizations/me -> {id, name, ...}
  GET /api/v2/tokens/me        -> the token's granted scopes and its organization

What the client itself may do (check_access; each of these needs no permission):
  GET /api/v2/authorization/subjects/me                  its roles, each with its division
  GET /api/v2/authorization/divisions                    the org's divisions, one of them home
  GET /api/v2/authorization/divisionspermitted/paged/me  the divisions it holds one permission in
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from testing_harness.org.genesys.client import GenesysClient


class OrgApi(Protocol):
    async def get_organization(self) -> dict: ...
    async def get_token_info(self) -> dict: ...


@dataclass
class LiveOrgApi:
    client: GenesysClient

    async def get_organization(self) -> dict:
        return await self.client.request("GET", "/api/v2/organizations/me")

    async def get_token_info(self) -> dict:
        # /tokens/me returns authorizedScope (granted scopes) + organization; needs only
        # user-basic-info scope, so check_access works even on a minimally-scoped client.
        return await self.client.request("GET", "/api/v2/tokens/me")

    async def get_subject(self) -> dict:
        return await self.client.request("GET", "/api/v2/authorization/subjects/me")

    async def list_divisions(self, page: int) -> dict:
        return await self.client.request(
            "GET", "/api/v2/authorization/divisions", params={"pageSize": 100, "pageNumber": page}
        )

    async def divisions_permitted(self, permission: str, page: int) -> dict:
        return await self.client.request(
            "GET",
            "/api/v2/authorization/divisionspermitted/paged/me",
            params={"permission": permission, "pageSize": 100, "pageNumber": page},
        )
