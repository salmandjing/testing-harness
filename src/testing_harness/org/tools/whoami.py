"""whoami: the Genesys org and habitat the credentials reach. Read-only.

Its use: confirm which org and region the credentials resolve to before anything else is read.
A resolution failure (e.g. a client that may not read the organization) surfaces as a
GenesysApiError to the caller.
"""

from __future__ import annotations

from dataclasses import dataclass

from testing_harness.org.genesys.identity import OrgApi


@dataclass(frozen=True)
class WhoAmIResult:
    org_id: str | None
    org_name: str | None
    habitat: str
    api_base: str


async def run_whoami(api: OrgApi, *, habitat: str, api_base: str) -> WhoAmIResult:
    org = await api.get_organization()
    return WhoAmIResult(
        org_id=org.get("id"),
        org_name=org.get("name"),
        habitat=habitat,
        api_base=api_base,
    )
