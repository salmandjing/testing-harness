"""whoami tests: the LiveOrgApi seam over MockTransport, run_whoami mapping, and the wiring."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from testing_harness.org.config import load_config
from testing_harness.org.genesys.client import GenesysApiError, GenesysClient
from testing_harness.org.genesys.identity import LiveOrgApi
from testing_harness.org.tools.whoami import WhoAmIResult, run_whoami
from testing_harness.org.wiring import _run_whoami


class _TokenProvider:
    async def get_token(self, *, force_refresh: bool = False) -> str:
        return "t"


def _org_api(handler) -> LiveOrgApi:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LiveOrgApi(
        client=GenesysClient(
            api_base="https://api.example", token_provider=_TokenProvider(), http=http
        )
    )


class _FakeOrgApi:
    def __init__(self, org: dict) -> None:
        self._org = org

    async def get_organization(self) -> dict:
        return self._org


def test_live_org_api_hits_organizations_me():
    seen: dict = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"id": "org-1", "name": "Example Co"})

    org = asyncio.run(_org_api(handler).get_organization())
    assert org["id"] == "org-1"
    assert seen["url"].endswith("/api/v2/organizations/me")


def test_live_org_api_error_propagates():
    # whoami surfaces a resolution error to the caller: it is how a wrong client is found.
    with pytest.raises(GenesysApiError):
        asyncio.run(
            _org_api(lambda r: httpx.Response(403, json={"message": "no scope"})).get_organization()
        )


def test_run_whoami_maps_fields():
    api = _FakeOrgApi({"id": "org-1", "name": "Example Co"})
    result = asyncio.run(run_whoami(api, habitat="prod", api_base="https://api.mypurecloud.com"))
    assert result == WhoAmIResult(
        org_id="org-1",
        org_name="Example Co",
        habitat="prod",
        api_base="https://api.mypurecloud.com",
    )


def test_run_whoami_tolerates_missing_name():
    result = asyncio.run(run_whoami(_FakeOrgApi({"id": "org-x"}), habitat="prod", api_base="b"))
    assert result.org_id == "org-x"
    assert result.org_name is None


def test_whoami_wiring_returns_identity_dict():
    def handler(request):
        path = request.url.path
        if path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        if path.endswith("/organizations/me"):
            return httpx.Response(200, json={"id": "org-1", "name": "Example Co"})
        return httpx.Response(404, json={"message": "unexpected"})

    cfg = load_config(
        env={"GENESYS_CLIENT_ID": "c", "GENESYS_CLIENT_SECRET": "s", "AVA_HABITAT": "prod"}
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = asyncio.run(_run_whoami(cfg, http))
    assert out == {
        "orgId": "org-1",
        "orgName": "Example Co",
        "habitat": "prod",
        "apiBase": "https://api.mypurecloud.com",
    }
