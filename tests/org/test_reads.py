"""The version reads (latest saved / published) and the data-action schema read; live paths
and the wiring."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from testing_harness.org.config import load_config
from testing_harness.org.genesys.api import LiveAvaAdminApi
from testing_harness.org.genesys.client import GenesysClient
from testing_harness.org.genesys.data_actions import LiveDataActionApi
from testing_harness.org.tools.reads import (
    VersionNotFound,
    run_get_latest_published_version,
    run_get_latest_saved_version,
)
from testing_harness.org.wiring import (
    _run_get_ava,
    _run_get_data_action_schema,
    _run_get_latest_published_version,
    _run_get_latest_saved_version,
)

AID = "a0a00000-0000-4000-8000-000000000001"
ACTION = "custom_-_abc00000-0000-4000-8000-000000000abc"


def _run(coro):
    return asyncio.run(coro)


class _TokenProvider:
    async def get_token(self, *, force_refresh: bool = False) -> str:
        return "t"


# --- version-pointer orchestration ---


def test_latest_saved_resolves_pointer_then_reads_version(make_api):
    api = make_api(
        ava={"latestSavedVersion": {"version": "2.0"}},
        version={"version": "2.0", "status": "Draft"},
    )
    out = _run(run_get_latest_saved_version(api, agent_id=AID))
    assert out["version"] == "2.0"
    assert f"get_version:{AID}:2.0" in api.calls


def test_latest_saved_accepts_bare_string_pointer(make_api):
    api = make_api(ava={"latestSavedVersion": "3.0"}, version={"version": "3.0"})
    out = _run(run_get_latest_saved_version(api, agent_id=AID))
    assert out["version"] == "3.0"


def test_latest_saved_missing_pointer_raises(make_api):
    api = make_api(ava={})
    with pytest.raises(VersionNotFound):
        _run(run_get_latest_saved_version(api, agent_id=AID))
    assert not any(c.startswith("get_version") for c in api.calls)


def test_latest_published_resolves_and_missing_raises(make_api):
    ok = make_api(
        ava={"latestProductionReadyVersion": {"version": "1.0"}}, version={"version": "1.0"}
    )
    assert _run(run_get_latest_published_version(ok, agent_id=AID))["version"] == "1.0"
    missing = make_api(ava={"latestSavedVersion": {"version": "1.0"}})  # saved but never published
    with pytest.raises(VersionNotFound):
        _run(run_get_latest_published_version(missing, agent_id=AID))


# --- live paths over MockTransport ---


def _ava_api(handler) -> LiveAvaAdminApi:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LiveAvaAdminApi(
        client=GenesysClient(
            api_base="https://api.example", token_provider=_TokenProvider(), http=http
        )
    )


def test_live_get_version_path():
    seen: dict = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"version": "2.0", "status": "TestReady"})

    out = _run(_ava_api(handler).get_version(AID, "2.0"))
    assert out["status"] == "TestReady"
    assert seen["url"].endswith(f"/api/v2/agentic/virtualagents/{AID}/versions/2.0")


def test_live_data_action_schema_three_gets_and_404_file():
    seen: list = []

    def handler(request):
        path = request.url.path
        seen.append(path)
        if path.endswith("/schemas/inputschema.json"):
            return httpx.Response(200, json={"type": "object", "properties": {"q": {}}})
        if path.endswith("/schemas/successschema.json"):
            return httpx.Response(404, json={"message": "no success schema"})  # -> {}
        return httpx.Response(200, json={"name": "My Action"})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    api = LiveDataActionApi(
        client=GenesysClient(
            api_base="https://api.example", token_provider=_TokenProvider(), http=http
        )
    )
    out = _run(api.get_data_action_schema(ACTION))
    assert out == {
        "dataActionId": ACTION,
        "name": "My Action",
        "inputSchema": {"type": "object", "properties": {"q": {}}},
        "outputSchema": {},  # 404 success-schema file maps to {}
    }
    assert any(p.endswith(f"/integrations/actions/{ACTION}") for p in seen)


# --- the wiring ---


def _router(record: list | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if record is not None:
            record.append((request.method, path))
        if path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        if path == f"/api/v2/agentic/virtualagents/{AID}":
            return httpx.Response(
                200,
                json={"id": AID, "name": "Example AVA", "latestSavedVersion": {"version": "2.0"}},
            )
        if path == f"/api/v2/agentic/virtualagents/{AID}/versions/2.0":
            return httpx.Response(200, json={"version": "2.0", "status": "TestReady"})
        if path.startswith(f"/api/v2/integrations/actions/{ACTION}/schemas/"):
            return httpx.Response(200, json={"type": "object"})
        if path == f"/api/v2/integrations/actions/{ACTION}":
            return httpx.Response(200, json={"name": "A"})
        return httpx.Response(404, json={"message": f"unexpected {path}"})

    return handler


def _cfg():
    return load_config(env={"GENESYS_CLIENT_ID": "c", "GENESYS_CLIENT_SECRET": "s"})


def test_wiring_get_ava_and_versions_and_schema():
    http = httpx.AsyncClient(transport=httpx.MockTransport(_router()))
    cfg = _cfg()
    assert _run(_run_get_ava(cfg, http, agent_id=AID))["name"] == "Example AVA"
    assert _run(_run_get_latest_saved_version(cfg, http, agent_id=AID))["version"] == "2.0"
    schema = _run(_run_get_data_action_schema(cfg, http, action_id=ACTION))
    assert schema["dataActionId"] == ACTION
    with pytest.raises(VersionNotFound):
        _run(
            _run_get_latest_published_version(cfg, http, agent_id=AID)
        )  # saved only, not published
