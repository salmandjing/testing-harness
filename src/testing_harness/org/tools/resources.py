"""list_resources: enumerate one of the five AVA resource types and return a normalized
{resourceType, count, truncated, items:[{id, name, attributes}]}.

Two pagination styles (see genesys/resources.py): pageNumber/pageSize with a pageCount (ava,
data_action) and a nextUri cursor (knowledge base/setting/source). Default returns the first page
and sets `truncated` when more exist; fetch_all walks every page. Read-only.
"""

from __future__ import annotations

from testing_harness.org.genesys.resources import ResourceReadApi

_DEFAULT_PAGE_SIZE = 25
_MAX_PAGE_SIZE = 100

# resource_type -> (path, pagination style, attribute keys surfaced per item)
_RESOURCES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "ava": ("/api/v2/agentic/virtualagents", "page", ("status",)),
    "data_action": ("/api/v2/integrations/actions", "page", ("category",)),
    "knowledge_base": ("/api/v2/knowledge/knowledgebases", "cursor", ("coreLanguage", "published")),
    "knowledge_setting": ("/api/v2/knowledge/settings", "cursor", ()),
    "knowledge_source": ("/api/v2/knowledge/sources", "cursor", ()),
}

RESOURCE_TYPES = tuple(_RESOURCES)


def _normalize(entities: list, attr_keys: tuple[str, ...]) -> list[dict]:
    return [
        {"id": e.get("id"), "name": e.get("name"), "attributes": {k: e.get(k) for k in attr_keys}}
        for e in entities
    ]


async def _list_paged(api, path, name, resource_type, page_size, fetch_all):
    # ava filters by nameContains; data_action by name.
    name_param = "nameContains" if resource_type == "ava" else "name"
    entities: list = []
    page = 1
    truncated = False
    while True:
        params: dict = {"pageSize": page_size, "pageNumber": page}
        if name:
            params[name_param] = name
        resp = await api.list_page(path, params)
        entities.extend(resp.get("entities") or [])
        page_count = resp.get("pageCount") or 1
        if page >= page_count:
            break
        if not fetch_all:
            truncated = True
            break
        page += 1
    return entities, truncated


async def _list_cursor(api, path, name, resource_type, page_size, fetch_all):
    params: dict = {"pageSize": page_size}
    # knowledge_source has no server-side name filter; filtered client-side below.
    if name and resource_type != "knowledge_source":
        params["name"] = name
    resp = await api.list_page(path, params)
    entities: list = list(resp.get("entities") or [])
    next_uri = resp.get("nextUri")
    truncated = False
    if fetch_all:
        while next_uri:
            resp = await api.follow(next_uri)
            entities.extend(resp.get("entities") or [])
            next_uri = resp.get("nextUri")
    else:
        truncated = bool(next_uri)
    if resource_type == "knowledge_source" and name:
        entities = [e for e in entities if e.get("name") == name]
    return entities, truncated


async def run_list_resources(
    api: ResourceReadApi,
    *,
    resource_type: str,
    name: str | None = None,
    page_size: int = _DEFAULT_PAGE_SIZE,
    fetch_all: bool = False,
) -> dict:
    """List one resource type, optionally filtered by name. Returns a normalized envelope."""
    if resource_type not in _RESOURCES:
        raise ValueError(
            f"unknown resource_type {resource_type!r}; valid: {', '.join(RESOURCE_TYPES)}"
        )
    path, style, attr_keys = _RESOURCES[resource_type]
    page_size = max(1, min(int(page_size), _MAX_PAGE_SIZE))

    lister = _list_paged if style == "page" else _list_cursor
    entities, truncated = await lister(api, path, name, resource_type, page_size, fetch_all)

    items = _normalize(entities, attr_keys)
    return {
        "resourceType": resource_type,
        "count": len(items),
        "truncated": truncated,
        "items": items,
    }
