"""Architect flow listings, read-only: every flow (list_flows), and the bot flows alone
(list_bot_flows), which is where the Monitor looks for the flows that call an AVA."""

from __future__ import annotations

from testing_harness.org.genesys.flows import FlowApi

_MAX_PAGE = 100
BOT_FLOW_TYPES = ("bot", "digitalbot")  # the Architect flow types that can call an AVA
MAX_BOT_FLOW_PAGES = 20  # per type: up to 2,000 flows, then `truncated` says the rest waits


def _summary(f: dict) -> dict:
    return {
        "id": f.get("id"),
        "name": f.get("name"),
        "type": f.get("type"),
        "description": f.get("description"),
        "division": (f.get("division") or {}).get("name"),
        "publishedVersion": (f.get("publishedVersion") or {}).get("id"),
        "checkedInVersion": (f.get("checkedInVersion") or {}).get("id"),
        "lockedBy": (f.get("lockedUser") or f.get("lockedClient") or {}).get("name"),
        "active": f.get("active"),
    }


def _name_filter(name: str) -> str:
    """The API's name filter for a substring: the text between wildcards, unless it has its own."""
    return f"*{name}*" if "*" not in name else name


async def run_list_flows(
    api: FlowApi,
    *,
    name: str | None = None,
    flow_type: str | None = None,
    page_size: int = 25,
    fetch_all: bool = False,
) -> dict:
    """List flows (read-only). `name` is a server-side substring/wildcard filter."""
    page_size = max(1, min(int(page_size), _MAX_PAGE))
    params: dict = {"pageSize": page_size, "pageNumber": 1}
    if name:
        params["name"] = _name_filter(name)
    if flow_type:
        params["type"] = flow_type.lower()
    items: list[dict] = []
    truncated = False
    total = None
    while True:
        resp = await api.list_flows(dict(params))
        total = resp.get("total", total)
        items.extend(_summary(f) for f in resp.get("entities") or [])
        if params["pageNumber"] >= (resp.get("pageCount") or 1):
            break
        if not fetch_all:
            truncated = True
            break
        params["pageNumber"] += 1
    return {"count": len(items), "total": total, "truncated": truncated, "items": items}


async def run_list_bot_flows(api: FlowApi, *, name: str | None = None) -> dict:
    """The org's bot flows (read-only): each flow of a type in BOT_FLOW_TYPES, one listing per
    type, every page up to MAX_BOT_FLOW_PAGES. `name` is the same server-side substring filter
    as list_flows. Returns {flows: [{id, name, type, publishedVersion}], truncated}: `type` is as
    Genesys names it, `publishedVersion` is None for a flow never published, and `truncated` is
    True when a type had more pages than were read."""
    flows: list[dict] = []
    seen: set[object] = set()
    truncated = False
    for flow_type in BOT_FLOW_TYPES:
        params: dict = {"type": flow_type, "pageSize": _MAX_PAGE, "pageNumber": 1}
        if name:
            params["name"] = _name_filter(name)
        while True:
            resp = await api.list_flows(dict(params))
            for found in resp.get("entities") or []:
                flow = _summary(found)
                if flow["id"] in seen:
                    continue
                seen.add(flow["id"])
                flows.append({key: flow[key] for key in ("id", "name", "type", "publishedVersion")})
            if params["pageNumber"] >= int(resp.get("pageCount") or 1):
                break
            if params["pageNumber"] >= MAX_BOT_FLOW_PAGES:
                truncated = True
                break
            params["pageNumber"] += 1
    return {"flows": flows, "truncated": truncated}
