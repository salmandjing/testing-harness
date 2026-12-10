"""LiveAvaAdminApi tests over httpx.MockTransport: the endpoint paths of the two AVA reads."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from testing_harness.org.genesys.api import LiveAvaAdminApi
from testing_harness.org.genesys.client import GenesysClient

AID = "a1000000-0000-4000-8000-0000000000a1"  # an AVA id is a UUID (genesys.ids)


class _TokenProvider:
    async def get_token(self, *, force_refresh: bool = False) -> str:
        return "t"


async def _no_sleep(_seconds) -> None:
    return None


def _api(handler) -> LiveAvaAdminApi:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LiveAvaAdminApi(
        client=GenesysClient(
            api_base="https://api.example",
            token_provider=_TokenProvider(),
            http=http,
            sleep=_no_sleep,  # a GET's transport error is retried: no real waits
        )
    )


def test_get_ava_hits_expected_path():
    seen: dict = {}

    def handler(request):
        seen["method"], seen["url"] = request.method, str(request.url)
        return httpx.Response(200, json={"id": AID, "name": "Example AVA"})

    out = asyncio.run(_api(handler).get_ava(AID))
    assert out["name"] == "Example AVA"
    assert seen["method"] == "GET"
    assert seen["url"].endswith(f"/api/v2/agentic/virtualagents/{AID}")


def test_get_version_hits_expected_path():
    seen: dict = {}

    def handler(request):
        seen["method"], seen["url"] = request.method, str(request.url)
        return httpx.Response(200, json={"version": "3.0", "status": "ProductionReady"})

    out = asyncio.run(_api(handler).get_version(AID, "3.0"))
    assert out["version"] == "3.0"
    assert seen["method"] == "GET"
    assert seen["url"].endswith(f"/api/v2/agentic/virtualagents/{AID}/versions/3.0")


@pytest.mark.parametrize("bad", ["../users", "not-a-uuid", f"{AID}/jobs", ""])
def test_an_agent_id_that_is_no_uuid_sends_nothing(bad):
    sent: list = []

    def handler(request):
        sent.append(request)
        return httpx.Response(200, json={})

    api = _api(handler)
    with pytest.raises(ValueError):
        asyncio.run(api.get_ava(bad))
    with pytest.raises(ValueError):
        asyncio.run(api.get_version(bad, "1.0"))
    with pytest.raises(ValueError):
        asyncio.run(api.get_version(AID, "1.0/../.."))
    assert sent == []


def test_the_api_holds_no_write():
    # Only the two reads: nothing on the class creates, changes or deletes an AVA.
    public = {name for name in vars(LiveAvaAdminApi) if not name.startswith("_")}
    assert public == {"get_ava", "get_version"}
