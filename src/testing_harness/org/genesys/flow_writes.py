"""FlowWriteApi: what an SMS test needs of Architect beyond the Monitor's flow listing, as a
Protocol seam plus a live HTTP-backed implementation. Unlike the rest of this package it writes:
it publishes the test's inbound message flow from Archy YAML and deletes it at cleanup
(tools/flow_writes.py guards both). The Monitor's own seam (flows.py) stays read-only.

Endpoints:
  GET    /api/v2/flows?name=&type=&pageSize=&pageNumber=   list (pageCount pagination)
  GET    /api/v2/flows/{id}                                 read
  DELETE /api/v2/flows/{id}                                 delete (published flows too)
  POST   /api/v2/flows/jobs                 -> {id, presignedUrl, headers}; PUT YAML to the URL
  GET    /api/v2/flows/jobs/{id}?expand=messages  Registered -> ... -> Success|Failure, flow.id
  GET    /api/v2/flows/{id}/latestconfiguration             JSON configuration (latest)
  GET    /api/v2/flows/{id}/versions/{version}/configuration JSON configuration (one version)

Archy YAML is published server-side through the Architect jobs API, which is what the `archy`
CLI uses under the hood: no `archy` binary, and the presigned upload URL never gets the token.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Protocol

from testing_harness.org.genesys.client import GenesysApiError, GenesysClient
from testing_harness.org.genesys.ids import path_id, path_segment, path_version

_PENDING = {"Registered", "Created", "Started", "Pending", "Running", "InProgress"}


class FlowJobFailed(RuntimeError):
    """An Architect publish job ended in Failure (or timed out). Carries its messages."""

    def __init__(self, job: dict, message: str = "") -> None:
        self.job = job
        raw = job.get("messages") or []
        errs = [m for m in raw if str(m.get("type", "")).lower() == "error"] or raw
        # Archy's useful lines are validation issues; skip its session/exit-code boilerplate.
        msgs = [
            (m.get("text") or str(m)).split(" -- [")[0].strip()
            for m in errs
            if "exit code" not in (m.get("text") or "")
            and "session startup" not in (m.get("text") or "")
        ][:5]
        detail = message or f"job {job.get('id')} ended with status {job.get('status')!r}"
        super().__init__(detail + (": " + " | ".join(msgs) if msgs else ""))


class FlowWriteApi(Protocol):
    async def list_flows(self, params: dict) -> dict: ...
    async def get_flow(self, flow_id: str) -> dict: ...
    async def delete_flow(self, flow_id: str) -> None: ...
    async def publish_yaml(self, yaml_text: str, *, timeout: float, interval: float) -> dict: ...
    async def get_configuration(self, flow_id: str, version: str | None = None) -> dict: ...


@dataclass
class LiveFlowWriteApi:
    client: GenesysClient

    async def list_flows(self, params: dict) -> dict:
        return await self.client.request("GET", "/api/v2/flows", params=params)

    async def get_flow(self, flow_id: str) -> dict:
        return await self.client.request("GET", f"/api/v2/flows/{path_id(flow_id, 'flow id')}")

    async def delete_flow(self, flow_id: str) -> None:
        await self.client.request("DELETE", f"/api/v2/flows/{path_id(flow_id, 'flow id')}")

    async def get_configuration(self, flow_id: str, version: str | None = None) -> dict:
        flow = path_id(flow_id, "flow id")
        if version:
            path = f"/api/v2/flows/{flow}/versions/{path_version(version)}/configuration"
        else:
            path = f"/api/v2/flows/{flow}/latestconfiguration"
        return await self.client.request("GET", path)

    async def _poll(self, path: str, *, timeout: float, interval: float) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            job = await self.client.request("GET", path, params={"expand": "messages"})
            if job.get("status") not in _PENDING:
                return job
            if time.monotonic() >= deadline:
                raise FlowJobFailed(job, f"job still {job.get('status')!r} after {timeout}s")
            await asyncio.sleep(interval)

    async def publish_yaml(self, yaml_text: str, *, timeout: float, interval: float) -> dict:
        """Register an Architect job, upload the YAML to its presigned URL, wait for the
        server-side import and publish. Returns the finished job ({status: Success, flow: {id}})."""
        reg = await self.client.request("POST", "/api/v2/flows/jobs")
        url, job_id = reg.get("presignedUrl"), reg.get("id")
        if not url or not job_id:
            raise GenesysApiError(200, "unexpected-response-shape", "flows/jobs: no presignedUrl")
        # The presigned URL must NOT get the bearer token; send only the headers it signed.
        up = await self.client.http.put(
            url, content=yaml_text.encode("utf-8"), headers=reg.get("headers") or {}
        )
        if up.status_code >= 300:
            raise GenesysApiError(up.status_code, "upload-failed", "YAML upload was refused")
        job = await self._poll(
            f"/api/v2/flows/jobs/{path_segment(job_id, 'job id')}",
            timeout=timeout,
            interval=interval,
        )
        if job.get("status") != "Success":
            raise FlowJobFailed(job)
        return job
