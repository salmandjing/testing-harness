"""ObservabilityApi: the read seam behind the observability tools. Read-only by construction:
each method is a query, and a POST goes only to an endpoint on READ_ONLY_POSTS; anything else is
refused before it is sent."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

import httpx

from testing_harness.org.genesys.client import GenesysApiError, GenesysClient
from testing_harness.org.genesys.ids import path_segment

AVA_AGGREGATES = "/api/v2/analytics/agenticvirtualagents/aggregates/query"
READ_ONLY_POSTS = frozenset({AVA_AGGREGATES})
BOT_FLOW_SESSIONS = "/api/v2/analytics/botflows/{flow}/sessions"
BOT_FLOW_TURNS = "/api/v2/analytics/botflows/{flow}/reportingturns"
_NAMESPACE = re.compile(r"^[a-z0-9_-]+(?:\.[a-z0-9_-]+)*$")


class ObservabilityApi(Protocol):
    async def ava_aggregates(self, body: dict) -> dict: ...
    async def bot_flow_sessions(self, flow_id: str, params: dict) -> dict: ...
    async def bot_flow_turns(self, flow_id: str, params: dict) -> dict: ...
    async def start_execution_job(self, instance_id: str) -> dict: ...
    async def execution_job(self, job_id: str) -> dict: ...
    async def download(self, uri: str) -> dict: ...
    async def execution_data_setting(self) -> dict: ...
    async def default_log_level(self) -> dict: ...
    async def flow_log_level(self, flow_id: str) -> dict: ...
    async def limits(self, namespace: str) -> dict: ...
    async def limit_defaults(self, namespace: str) -> dict: ...


@dataclass
class LiveObservabilityApi:
    client: GenesysClient
    http: httpx.AsyncClient | None = None  # plain: a presigned download takes no bearer token

    async def ava_aggregates(self, body: dict) -> dict:
        return await self._query(AVA_AGGREGATES, body)

    async def bot_flow_sessions(self, flow_id: str, params: dict) -> dict:
        path = BOT_FLOW_SESSIONS.format(flow=path_segment(flow_id, "bot flow id"))
        return await self.client.request("GET", path, params=params)

    async def bot_flow_turns(self, flow_id: str, params: dict) -> dict:
        path = BOT_FLOW_TURNS.format(flow=path_segment(flow_id, "bot flow id"))
        return await self.client.request("GET", path, params=params)

    async def start_execution_job(self, instance_id: str) -> dict:
        path = f"/api/v2/flows/instances/{path_segment(instance_id, 'instance id')}"
        return await self.client.request("GET", path, params={"expand": "bots,dataActions"})

    async def execution_job(self, job_id: str) -> dict:
        path = f"/api/v2/flows/instances/jobs/{path_segment(job_id, 'job id')}"
        return await self.client.request("GET", path)

    async def download(self, uri: str) -> dict:
        if self.http is None or not uri.startswith("https://"):
            raise ValueError(f"not a presigned https download: {uri[:60]}")
        response = await self.http.get(uri)
        if response.status_code >= 400:
            # Never the link itself: it is signed, and whoever holds it can read the file.
            raise GenesysApiError(
                response.status_code, "download-failed", "an execution file could not be read"
            )
        return response.json()

    async def execution_data_setting(self) -> dict:
        return await self.client.request("GET", "/api/v2/flows/instances/settings/executiondata")

    async def default_log_level(self) -> dict:
        return await self.client.request(
            "GET", "/api/v2/flows/instances/settings/loglevels/default"
        )

    async def flow_log_level(self, flow_id: str) -> dict:
        path = f"/api/v2/flows/{path_segment(flow_id, 'flow id')}/instances/settings/loglevels"
        return await self.client.request("GET", path)

    async def limits(self, namespace: str) -> dict:
        path = _limits_path(namespace)  # checked before anything is sent
        return await self.client.request("GET", path)

    async def limit_defaults(self, namespace: str) -> dict:
        path = f"{_limits_path(namespace)}/defaults"
        return await self.client.request("GET", path)

    async def _query(self, path: str, body: dict) -> dict:
        if path not in READ_ONLY_POSTS:
            raise ValueError(f"not a read-only query endpoint: {path}")
        return await self.client.request("POST", path, json=body, read=True)


def _limits_path(namespace: str) -> str:
    """A limits namespace's path, once the namespace is dotted words (agentic.virtual.agents)."""
    if not isinstance(namespace, str) or not _NAMESPACE.fullmatch(namespace):
        raise ValueError(f"not a limits namespace: {namespace!r}")
    return f"/api/v2/organizations/limits/namespaces/{namespace}"
