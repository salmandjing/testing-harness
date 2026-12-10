"""The Architect flow listings: list_flows, and list_bot_flows (the org's bot flows, where the
Monitor looks for the flows that call an AVA). Against an in-memory fake, then the live seam
and the wiring over httpx.MockTransport."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import httpx
import pytest

from testing_harness.org import dispatch
from testing_harness.org.config import load_config
from testing_harness.org.genesys.flows import LiveFlowApi
from testing_harness.org.tools import flows as tf
from testing_harness.org.wiring import _run_list_bot_flows, _run_list_flows

BOT = "1b2c3d4e-5f60-4718-9a0b-1c2d3e4f5a6b"
DIGITAL = "2b2c3d4e-5f60-4718-9a0b-1c2d3e4f5a6b"
DRAFT = "3b2c3d4e-5f60-4718-9a0b-1c2d3e4f5a6b"
INBOUND = "4b2c3d4e-5f60-4718-9a0b-1c2d3e4f5a6b"


def _run(c):
    return asyncio.run(c)


def _flow(flow_id: str, name: str, kind: str, version: str | None = "3.0") -> dict:
    """A flow as Genesys lists it: more keys than any listing keeps."""
    flow = {
        "id": flow_id,
        "name": name,
        "type": kind,
        "description": "says what the flow is for",
        "division": {"id": "d-1", "name": "Home"},
        "active": True,
        "selfUri": f"/api/v2/flows/{flow_id}",
    }
    if version is not None:
        flow["publishedVersion"] = {"id": version, "name": version}
        flow["checkedInVersion"] = {"id": version}
    return flow


ORG_FLOWS = [
    _flow(BOT, "Deliveries - Bot", "BOT"),
    _flow(DIGITAL, "Deliveries chat", "DIGITALBOT", "7.0"),
    _flow(DRAFT, "Returns - Bot", "BOT", None),
    _flow(INBOUND, "Main line", "INBOUNDCALL", "12.0"),
]


@dataclass
class FakeFlowApi:
    """The org's flows, listed a page at a time as Genesys does: `type` keeps one flow type,
    `name` is a wildcard match, and pageCount says how many pages there are."""

    flows: list = field(default_factory=lambda: list(ORG_FLOWS))
    calls: list = field(default_factory=list)

    async def list_flows(self, params):
        self.calls.append(dict(params))
        name = (params.get("name") or "").strip("*").lower()
        found = [f for f in self.flows if name in f["name"].lower()]
        if params.get("type"):
            found = [f for f in found if f["type"].lower() == params["type"]]
        size, page = params["pageSize"], params["pageNumber"]
        return {
            "entities": found[(page - 1) * size : page * size],
            "pageCount": max(1, -(-len(found) // size)),
            "total": len(found),
        }


# --- list_flows ---------------------------------------------------------------------------------


def test_list_flows_filters_by_name_and_type():
    api = FakeFlowApi()
    r = _run(tf.run_list_flows(api, name="Deliveries", flow_type="BOT"))
    assert r["count"] == 1 and r["items"][0]["id"] == BOT
    assert r["items"][0]["publishedVersion"] == "3.0" and r["items"][0]["division"] == "Home"
    assert api.calls[0]["name"] == "*Deliveries*" and api.calls[0]["type"] == "bot"


def test_list_flows_returns_the_first_page_and_says_truncated_unless_it_fetches_all():
    first = _run(tf.run_list_flows(FakeFlowApi(), page_size=3))
    assert (first["count"], first["total"], first["truncated"]) == (3, 4, True)
    api = FakeFlowApi()
    every = _run(tf.run_list_flows(api, page_size=3, fetch_all=True))
    assert (every["count"], every["truncated"]) == (4, False)
    assert [c["pageNumber"] for c in api.calls] == [1, 2]


def test_list_flows_keeps_a_wildcard_the_caller_wrote_and_clamps_the_page_size():
    api = FakeFlowApi()
    _run(tf.run_list_flows(api, name="Deliveries*", page_size=9999))
    assert api.calls[0]["name"] == "Deliveries*" and api.calls[0]["pageSize"] == 100


# --- list_bot_flows -----------------------------------------------------------------------------


def test_the_bot_flows_are_the_flows_of_the_two_bot_types_and_no_other():
    api = FakeFlowApi()
    out = _run(tf.run_list_bot_flows(api))
    assert out == {
        "flows": [
            {"id": BOT, "name": "Deliveries - Bot", "type": "BOT", "publishedVersion": "3.0"},
            {"id": DRAFT, "name": "Returns - Bot", "type": "BOT", "publishedVersion": None},
            {
                "id": DIGITAL,
                "name": "Deliveries chat",
                "type": "DIGITALBOT",
                "publishedVersion": "7.0",
            },
        ],
        "truncated": False,
    }
    # one listing per type, each with the type filter, a page of 100 at a time
    assert [(c["type"], c["pageSize"], c["pageNumber"]) for c in api.calls] == [
        ("bot", 100, 1),
        ("digitalbot", 100, 1),
    ]
    assert all("name" not in c for c in api.calls)


def test_a_flow_keeps_only_its_id_name_type_and_published_version():
    out = _run(tf.run_list_bot_flows(FakeFlowApi()))
    assert all(set(f) == {"id", "name", "type", "publishedVersion"} for f in out["flows"])


def test_a_name_narrows_the_bot_flows_to_the_ones_that_hold_it():
    api = FakeFlowApi()
    out = _run(tf.run_list_bot_flows(api, name="deliveries"))
    assert [f["id"] for f in out["flows"]] == [BOT, DIGITAL]
    assert [c["name"] for c in api.calls] == ["*deliveries*", "*deliveries*"]


def test_an_org_with_no_bot_flow_has_none():
    out = _run(tf.run_list_bot_flows(FakeFlowApi(flows=[ORG_FLOWS[3]])))
    assert out == {"flows": [], "truncated": False}


def _many(count: int) -> list:
    return [_flow(f"00000000-0000-4000-8000-{n:012d}", f"Bot {n}", "BOT") for n in range(count)]


def test_every_page_of_a_type_is_read():
    api = FakeFlowApi(flows=_many(250))
    out = _run(tf.run_list_bot_flows(api))
    assert len(out["flows"]) == 250 and out["truncated"] is False
    assert [c["pageNumber"] for c in api.calls if c["type"] == "bot"] == [1, 2, 3]


def test_more_pages_than_are_read_says_truncated(monkeypatch):
    monkeypatch.setattr(tf, "MAX_BOT_FLOW_PAGES", 2)
    api = FakeFlowApi(flows=_many(250))
    out = _run(tf.run_list_bot_flows(api))
    assert len(out["flows"]) == 200 and out["truncated"] is True
    assert [c["pageNumber"] for c in api.calls if c["type"] == "bot"] == [1, 2]
    # the other type is still read: a cut in one does not hide the other
    assert [c["pageNumber"] for c in api.calls if c["type"] == "digitalbot"] == [1]


def test_exactly_the_most_pages_read_is_not_truncated(monkeypatch):
    monkeypatch.setattr(tf, "MAX_BOT_FLOW_PAGES", 2)
    out = _run(tf.run_list_bot_flows(FakeFlowApi(flows=_many(200))))
    assert len(out["flows"]) == 200 and out["truncated"] is False


def test_a_flow_genesys_lists_twice_is_kept_once():
    twice = FakeFlowApi(flows=[ORG_FLOWS[0], ORG_FLOWS[0], ORG_FLOWS[1]])
    out = _run(tf.run_list_bot_flows(twice))
    assert [f["id"] for f in out["flows"]] == [BOT, DIGITAL]


def test_a_page_with_no_entities_reads_as_empty():
    class Odd:
        async def list_flows(self, params):
            return {"entities": None}

    assert _run(tf.run_list_bot_flows(Odd())) == {"flows": [], "truncated": False}


# --- the live seam and the wiring, over a fake transport ----------------------------------------


def _transport(record: list):
    """A fake org over HTTP: GET /api/v2/flows answers by its type and name filters."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        record.append((request.method, path, dict(request.url.params)))
        if path != "/api/v2/flows":
            return httpx.Response(404, json={"message": f"unexpected {path}"})
        params = request.url.params
        name = (params.get("name") or "").strip("*").lower()
        found = [
            f
            for f in ORG_FLOWS
            if name in f["name"].lower() and f["type"].lower() == params.get("type", "")
        ]
        return httpx.Response(200, json={"entities": found, "pageCount": 1, "total": len(found)})

    return handler


def _cfg():
    return load_config(env={"GENESYS_CLIENT_ID": "c", "GENESYS_CLIENT_SECRET": "s"})


def test_the_live_seam_lists_flows_with_a_get():
    record: list = []
    http = httpx.AsyncClient(transport=httpx.MockTransport(_transport(record)))
    from testing_harness.org.wiring import _build_client

    api = LiveFlowApi(client=_build_client(_cfg(), http))
    out = _run(api.list_flows({"type": "bot", "pageSize": 100, "pageNumber": 1}))
    assert [f["id"] for f in out["entities"]] == [BOT, DRAFT]
    assert record == [
        ("GET", "/api/v2/flows", {"type": "bot", "pageSize": "100", "pageNumber": "1"})
    ]


def test_wiring_list_bot_flows_over_transport():
    record: list = []
    http = httpx.AsyncClient(transport=httpx.MockTransport(_transport(record)))
    out = _run(_run_list_bot_flows(_cfg(), http, name="Deliveries"))
    assert out == {
        "flows": [
            {"id": BOT, "name": "Deliveries - Bot", "type": "BOT", "publishedVersion": "3.0"},
            {
                "id": DIGITAL,
                "name": "Deliveries chat",
                "type": "DIGITALBOT",
                "publishedVersion": "7.0",
            },
        ],
        "truncated": False,
    }
    assert record == [
        (
            "GET",
            "/api/v2/flows",
            {"type": "bot", "pageSize": "100", "pageNumber": "1", "name": "*Deliveries*"},
        ),
        (
            "GET",
            "/api/v2/flows",
            {"type": "digitalbot", "pageSize": "100", "pageNumber": "1", "name": "*Deliveries*"},
        ),
    ]


def test_wiring_list_flows_over_transport():
    record: list = []
    http = httpx.AsyncClient(transport=httpx.MockTransport(_transport(record)))
    out = _run(_run_list_flows(_cfg(), http, flow_type="inboundcall", fetch_all=True))
    assert (out["count"], out["truncated"]) == (1, False)
    assert out["items"][0]["id"] == INBOUND and out["items"][0]["type"] == "INBOUNDCALL"


def test_list_bot_flows_called_by_name_reads_and_only_reads(fake_org):
    record: list = []
    requests = fake_org(_transport(record))
    out = dispatch.call("list_bot_flows", {})
    assert [f["id"] for f in out["flows"]] == [BOT, DRAFT, DIGITAL]
    assert dispatch.call("list_bot_flows", {"name": "chat"})["flows"] == [
        {"id": DIGITAL, "name": "Deliveries chat", "type": "DIGITALBOT", "publishedVersion": "7.0"}
    ]
    assert {r.method for r in requests if "/oauth/" not in r.url.path} == {"GET"}


def test_list_bot_flows_takes_a_name_and_nothing_else():
    with pytest.raises(dispatch.HarnessToolError, match="flowType"):
        dispatch.call("list_bot_flows", {"flowType": "bot"})
    with pytest.raises(dispatch.HarnessToolError, match="name must be text"):
        dispatch.call("list_bot_flows", {"name": 3})


def test_the_flow_listings_are_registered():
    assert {"list_flows", "list_bot_flows"} <= set(dispatch.TOOLS)
