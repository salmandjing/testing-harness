"""list_call_routes: which numbers open which flow, over an in-memory fake org and the wiring."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import httpx

from testing_harness.org import dispatch
from testing_harness.org.config import load_config
from testing_harness.org.tools import call_routes
from testing_harness.org.wiring import _run_list_call_routes

MADE = "0a0b0c0d-1111-4222-8333-444455556666"  # an inbound call flow a tool made


def _run(c):
    return asyncio.run(c)


@dataclass
class FakeRoutes:
    routes: dict = field(
        default_factory=lambda: {
            "r-1": {
                "id": "r-1",
                "name": "Main line",
                "description": "",
                "dnis": ["+13175550102"],
            }
        }
    )
    asked: list = field(default_factory=list)

    async def list_ivrs(self, params):
        self.asked.append(dict(params))
        return {"entities": list(self.routes.values()), "pageCount": 1}


def _routed() -> FakeRoutes:
    """The main line with its flows, and a route whose description carries the marker."""
    api = FakeRoutes()
    api.routes["r-1"].update(
        division={"id": "d-1", "name": "Home"},
        openHoursFlow={"id": "theirs", "name": "Customer main", "selfUri": "/x"},
        closedHoursFlow={"id": "f-closed", "name": "After hours"},
    )
    api.routes["r-2"] = {
        "id": "r-2",
        "name": "test line",
        "description": f"{call_routes.FLOW_MARKER} a number for a test.",
        "dnis": [],
        "openHoursFlow": {"id": MADE, "name": "test line - Inbound Call"},
    }
    return api


def test_call_routes_say_which_numbers_open_which_flow():
    out = _run(call_routes.run_list_call_routes(_routed()))

    assert (out["count"], out["numbers"]) == (2, 1)
    assert out["routes"] == [
        {
            "id": "r-1",
            "name": "Main line",
            "numbers": ["+13175550102"],
            "division": "Home",
            "flows": {
                "open": {"id": "theirs", "name": "Customer main"},
                "closed": {"id": "f-closed", "name": "After hours"},
                "holiday": None,
            },
            "harness": False,
        },
        {
            "id": "r-2",
            "name": "test line",
            "numbers": [],
            "division": None,
            "flows": {
                "open": {"id": MADE, "name": "test line - Inbound Call"},
                "closed": None,
                "holiday": None,
            },
            "harness": True,
        },
    ]


def test_call_routes_can_be_narrowed_to_a_number_or_to_a_flow():
    by_number = _run(call_routes.run_list_call_routes(_routed(), number="+1 (317) 555-0102"))
    by_flow = _run(call_routes.run_list_call_routes(_routed(), flow_id="f-closed"))
    neither = _run(call_routes.run_list_call_routes(_routed(), number="+13175559999"))

    assert [r["id"] for r in by_number["routes"]] == ["r-1"]
    assert [r["id"] for r in by_flow["routes"]] == ["r-1"]
    assert (neither["count"], neither["routes"]) == (0, [])


def test_every_page_of_routes_is_read():
    class Paged:
        def __init__(self) -> None:
            self.pages: list = []

        async def list_ivrs(self, params):
            self.pages.append(params["pageNumber"])
            route = {"id": f"r-{params['pageNumber']}", "name": f"Line {params['pageNumber']}"}
            return {"entities": [route], "pageCount": 3}

    api = Paged()
    out = _run(call_routes.run_list_call_routes(api))
    assert api.pages == [1, 2, 3] and out["count"] == 3


def test_wiring_list_call_routes_over_transport():
    seen: list = []

    def handler(request):
        path = request.url.path
        if path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        seen.append((request.method, path, dict(request.url.params)))
        if path == "/api/v2/architect/ivrs":
            return httpx.Response(
                200, json={"entities": list(_routed().routes.values()), "pageCount": 1}
            )
        return httpx.Response(404, json={"message": f"unexpected {path}"})

    cfg = load_config(env={"GENESYS_CLIENT_ID": "c", "GENESYS_CLIENT_SECRET": "s"})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = _run(_run_list_call_routes(cfg, http, flow_id=MADE))
    assert [r["id"] for r in out["routes"]] == ["r-2"]
    assert seen == [("GET", "/api/v2/architect/ivrs", {"pageSize": "100", "pageNumber": "1"})]


def test_listing_the_call_routes_is_a_registered_tool():
    assert "list_call_routes" in dispatch.TOOLS
