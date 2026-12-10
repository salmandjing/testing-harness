"""list_resources: paged + cursor pagination, dispatch, normalization, and the wiring."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import httpx
import pytest

from testing_harness.org.config import load_config
from testing_harness.org.tools.resources import run_list_resources
from testing_harness.org.wiring import _run_list_resources


def _run(coro):
    return asyncio.run(coro)


@dataclass
class _FakeResourceApi:
    """Returns queued page responses; records the (path, params) of each list_page / follow call."""

    pages: list[dict] = field(default_factory=list)
    calls: list = field(default_factory=list)
    _idx: int = 0

    async def list_page(self, path: str, params: dict) -> dict:
        self.calls.append(("list", path, dict(params)))
        return self._next()

    async def follow(self, uri: str) -> dict:
        self.calls.append(("follow", uri, {}))
        return self._next()

    def _next(self) -> dict:
        page = self.pages[min(self._idx, len(self.pages) - 1)]
        self._idx += 1
        return page


# --- paged types (ava, data_action) ---


def test_paged_single_page_not_truncated():
    api = _FakeResourceApi(
        pages=[{"entities": [{"id": "a", "name": "Billing", "status": "Draft"}], "pageCount": 1}]
    )
    out = _run(run_list_resources(api, resource_type="ava", name="Billing"))
    assert out == {
        "resourceType": "ava",
        "count": 1,
        "truncated": False,
        "items": [{"id": "a", "name": "Billing", "attributes": {"status": "Draft"}}],
    }
    # ava filters via nameContains, page1 with pageSize
    assert api.calls[0][2] == {"pageSize": 25, "pageNumber": 1, "nameContains": "Billing"}


def test_paged_truncated_when_more_pages_and_not_fetch_all():
    api = _FakeResourceApi(pages=[{"entities": [{"id": "a", "name": "n"}], "pageCount": 3}])
    out = _run(run_list_resources(api, resource_type="data_action"))
    assert out["truncated"] is True
    assert out["count"] == 1
    assert api.calls[0][2]["pageNumber"] == 1  # only the first page fetched


def test_paged_fetch_all_walks_pages():
    api = _FakeResourceApi(
        pages=[
            {"entities": [{"id": "1", "name": "a", "category": "C"}], "pageCount": 2},
            {"entities": [{"id": "2", "name": "b", "category": "C"}], "pageCount": 2},
        ]
    )
    out = _run(run_list_resources(api, resource_type="data_action", fetch_all=True))
    assert out["count"] == 2
    assert out["truncated"] is False
    assert [c[2]["pageNumber"] for c in api.calls] == [1, 2]
    assert out["items"][0]["attributes"] == {"category": "C"}


# --- cursor types (knowledge_base/setting/source) ---


def test_cursor_truncated_when_next_uri_present():
    api = _FakeResourceApi(
        pages=[
            {
                "entities": [{"id": "k", "name": "KB", "coreLanguage": "en-US", "published": True}],
                "nextUri": "/next?x=1",
            }
        ]
    )
    out = _run(run_list_resources(api, resource_type="knowledge_base"))
    assert out["truncated"] is True
    assert out["items"][0]["attributes"] == {"coreLanguage": "en-US", "published": True}


def test_cursor_fetch_all_follows_next_uri():
    api = _FakeResourceApi(
        pages=[
            {"entities": [{"id": "1", "name": "a"}], "nextUri": "/next"},
            {"entities": [{"id": "2", "name": "b"}], "nextUri": None},
        ]
    )
    out = _run(run_list_resources(api, resource_type="knowledge_setting", fetch_all=True))
    assert out["count"] == 2
    assert api.calls[1][0] == "follow"


def test_knowledge_source_name_filtered_client_side():
    api = _FakeResourceApi(
        pages=[
            {
                "entities": [{"id": "1", "name": "Keep"}, {"id": "2", "name": "Drop"}],
                "nextUri": None,
            }
        ]
    )
    out = _run(run_list_resources(api, resource_type="knowledge_source", name="Keep"))
    assert [i["name"] for i in out["items"]] == ["Keep"]
    # no server-side name param for sources
    assert "name" not in api.calls[0][2]


# --- validation + clamping ---


def test_unknown_resource_type_raises():
    with pytest.raises(ValueError, match="unknown resource_type"):
        _run(run_list_resources(_FakeResourceApi(pages=[{}]), resource_type="widget"))


def test_page_size_clamped():
    api = _FakeResourceApi(pages=[{"entities": [], "pageCount": 1}])
    _run(run_list_resources(api, resource_type="ava", page_size=9999))
    assert api.calls[0][2]["pageSize"] == 100


# --- the wiring ---


def test_wiring_list_resources_over_transport():
    def handler(request):
        path = request.url.path
        if path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        if path == "/api/v2/agentic/virtualagents":
            return httpx.Response(
                200,
                json={
                    "entities": [{"id": "a", "name": "Billing", "status": "Draft"}],
                    "pageCount": 1,
                },
            )
        return httpx.Response(404, json={"message": f"unexpected {path}"})

    cfg = load_config(env={"GENESYS_CLIENT_ID": "c", "GENESYS_CLIENT_SECRET": "s"})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = _run(
        _run_list_resources(
            cfg, http, resource_type="ava", name=None, page_size=25, fetch_all=False
        )
    )
    assert out["resourceType"] == "ava"
    assert out["items"][0]["id"] == "a"


def test_a_next_uri_that_names_another_host_is_refused_before_the_token_goes_there():
    hosts: list = []

    def handler(request):
        hosts.append(request.url.host)
        if request.url.path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        return httpx.Response(
            200, json={"entities": [{"id": "k", "name": "KB"}], "nextUri": "@other.example/x"}
        )

    cfg = load_config(env={"GENESYS_CLIENT_ID": "c", "GENESYS_CLIENT_SECRET": "s"})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with pytest.raises(ValueError, match="not an API path"):
        _run(
            _run_list_resources(
                cfg, http, resource_type="knowledge_base", name=None, page_size=25, fetch_all=True
            )
        )
    assert "other.example" not in hosts and set(hosts) <= {
        "login.mypurecloud.com",
        "api.mypurecloud.com",
    }
