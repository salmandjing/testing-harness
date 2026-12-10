"""The org's call routes, read-only: which numbers point at which flow.

GET    /api/v2/architect/ivrs                                     call routes (each one's dnis)
"""

from __future__ import annotations

import re

from testing_harness.org.genesys.call_routes import CallRouteApi

_PAGE = 100
# The marker a route's description carries when a tool, not a person, made it.
FLOW_MARKER = "[ava-harness]"


async def _pages(call, params: dict) -> list[dict]:
    items: list[dict] = []
    page = 1
    while True:
        body = await call({**params, "pageSize": _PAGE, "pageNumber": page})
        items += body.get("entities") or []
        if page >= int(body.get("pageCount") or 1):
            return items
        page += 1


def _digits(number: str) -> str:
    """A number as + and digits, so "+1 (317) 555-0101" and "+13175550101" compare equal."""
    return re.sub(r"[^\d+]", "", number or "")


async def _routes(api: CallRouteApi) -> list[dict]:
    return await _pages(api.list_ivrs, {})


def _flow_ref(ref: dict | None) -> dict | None:
    """A route's flow as {id, name}, or None where the route names none."""
    if not ref or not ref.get("id"):
        return None
    return {"id": ref.get("id"), "name": ref.get("name")}


def _route_row(route: dict) -> dict:
    return {
        "id": route.get("id"),
        "name": route.get("name"),
        "numbers": list(route.get("dnis") or []),
        "division": (route.get("division") or {}).get("name"),
        "flows": {
            "open": _flow_ref(route.get("openHoursFlow")),
            "closed": _flow_ref(route.get("closedHoursFlow")),
            "holiday": _flow_ref(route.get("holidayHoursFlow")),
        },
        "harness": FLOW_MARKER in (route.get("description") or ""),
    }


async def run_list_call_routes(
    api: CallRouteApi, *, number: str | None = None, flow_id: str | None = None
) -> dict:
    """Read-only. Every call route of the org: the numbers on it and the flows it opens (in
    open hours, closed hours and on holidays), so a reader can say which number reaches which
    flow. `number` keeps the route that holds it; `flow_id` the routes that open that flow.
    It runs in any org the credentials reach."""
    rows = [_route_row(route) for route in await _routes(api)]
    if number:
        want = _digits(number)
        rows = [row for row in rows if want in {_digits(n) for n in row["numbers"]}]
    if flow_id:
        rows = [
            row
            for row in rows
            if any(flow and flow["id"] == flow_id for flow in row["flows"].values())
        ]
    rows.sort(key=lambda row: str(row["name"] or "").lower())
    return {
        "routes": rows,
        "count": len(rows),
        "numbers": sum(len(row["numbers"]) for row in rows),
    }
