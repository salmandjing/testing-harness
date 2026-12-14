"""Architect flows for an SMS test: read one flow (get_flow) or its configuration
(get_flow_configuration), publish the test's inbound message flow from Archy YAML (create_flow)
and delete it (delete_flow).

A flow an SMS test creates is named with SMS_PREFIX (sms_names.py): create_flow refuses a name
without it, or one a flow of the same type already has (Architect names are case-insensitive:
a publish onto an existing name would overwrite that flow). delete_flow deletes only a flow whose
live name carries the prefix and equals `confirm_name`; a flow already gone is reported gone.

The YAML is read without a YAML library: it is either JSON (a YAML document too) or block YAML
whose first line is the flow type and whose `name:` sits one level in, as Archy writes it."""

from __future__ import annotations

import json
import re

from testing_harness.org.genesys.client import GenesysApiError
from testing_harness.org.genesys.flow_writes import FlowWriteApi
from testing_harness.org.sms_names import SMS_PREFIX, is_sms_named
from testing_harness.org.tools.open_messaging import SmsBlocked

_MAX_PAGE = 100
_GONE = (404, 410)
JOB_TIMEOUT = 180.0  # seconds a publish job may take
JOB_INTERVAL = 2.0  # seconds between reads of it
# Archy's flow-type keys, to the API's flow types.
ARCHY_TYPES = {
    "botFlow": "bot",
    "digitalBot": "digitalbot",
    "inboundCall": "inboundcall",
    "inboundChat": "inboundchat",
    "inboundShortMessage": "inboundshortmessage",
    "workflow": "workflow",
}
_TOP = re.compile(r"^([A-Za-z]+):\s*$")
_NAME = re.compile(r"^ {2}name:\s*(.+?)\s*$")
_DIVISION = re.compile(r"^ {2}division:")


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


def _unquoted(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return json.loads(value) if value[0] == '"' else value[1:-1].replace("''", "'")
    return value


def flow_of(text: str) -> tuple[str, str]:
    """(Archy flow-type key, flow name) of a flow document. ValueError when either is missing or
    the type is not one an SMS test publishes."""
    key = name = None
    try:
        doc = json.loads(text)
    except ValueError:
        doc = None
    if isinstance(doc, dict) and len(doc) == 1:
        key, body = next(iter(doc.items()))
        name = body.get("name") if isinstance(body, dict) else None
    elif doc is None:
        lines = text.splitlines()
        top = _TOP.match(lines[0]) if lines else None
        key = top.group(1) if top else None
        found = next((m for line in lines[1:] if (m := _NAME.match(line))), None)
        name = _unquoted(found.group(1)) if found else None
    if key not in ARCHY_TYPES:
        raise ValueError(f"the YAML names no flow type this tool publishes ({sorted(ARCHY_TYPES)})")
    if not isinstance(name, str) or not name:
        raise ValueError(f"the YAML's {key}.name is missing")
    return key, name


def with_division(text: str, division: str | None) -> str:
    """The document with `division` filled in when it names none (Archy resolves the name)."""
    if not division:
        return text
    try:
        doc = json.loads(text)
    except ValueError:
        lines = text.splitlines()
        if any(_DIVISION.match(line) for line in lines):
            return text
        return "\n".join([lines[0], f"  division: {json.dumps(division)}", *lines[1:]]) + "\n"
    key, body = next(iter(doc.items()))
    if body.get("division"):
        return text
    return json.dumps({key: {**body, "division": division}})


async def _existing_by_name(api: FlowWriteApi, name: str, flow_type: str) -> list[dict]:
    """Every flow of the type whose name equals `name`, case-insensitively, across every page
    (the name filter is a substring match, so a common name can fill more than one page)."""
    found: list[dict] = []
    page = 1
    while True:
        resp = await api.list_flows(
            {"name": name, "type": flow_type, "pageSize": _MAX_PAGE, "pageNumber": page}
        )
        found += [
            f
            for f in resp.get("entities") or []
            if (f.get("name") or "").casefold() == name.casefold()
        ]
        if page >= int(resp.get("pageCount") or 1):
            return found
        page += 1


async def run_get_flow(api: FlowWriteApi, *, flow_id: str) -> dict:
    """Read-only. One flow's summary: its name, type, division and published version."""
    return _summary(await api.get_flow(flow_id))


async def run_get_flow_configuration(
    api: FlowWriteApi, *, flow_id: str, version: str | None = None
) -> dict:
    """Read-only. A flow's JSON configuration: the latest, or one version (e.g. "3.0")."""
    config = await api.get_configuration(flow_id, version)
    return {"id": flow_id, "version": version or "latest", "configuration": config}


async def run_create_flow(
    api: FlowWriteApi,
    *,
    yaml_text: str,
    division: str | None = None,
    timeout: float = JOB_TIMEOUT,
    interval: float = JOB_INTERVAL,
) -> dict:
    """Publish a flow from Archy YAML, its name carrying SMS_PREFIX and free in the org."""
    key, name = flow_of(yaml_text)
    problems = []
    if not is_sms_named(name):
        problems.append(f"flow name {name!r} lacks the SMS test's prefix ({SMS_PREFIX!r})")
    flow_type = ARCHY_TYPES[key]
    clash = await _existing_by_name(api, name, flow_type)
    if clash:
        problems.append(f"a flow named {name!r} already exists ({clash[0].get('id')})")
    if problems:
        raise SmsBlocked("; ".join(problems) + "; nothing created")
    text = with_division(yaml_text, division)
    job = await api.publish_yaml(text, timeout=timeout, interval=interval)
    flow_id = (job.get("flow") or {}).get("id")
    flow = await api.get_flow(flow_id) if flow_id else {}
    return {"created": True, "jobId": job.get("id"), **_summary(flow)}


async def run_delete_flow(api: FlowWriteApi, *, flow_id: str, confirm_name: str) -> dict:
    """Delete a flow an SMS test made, by its id. A flow whose read answers 404 or 410 is gone:
    {deleted: true, gone: true}, and nothing is sent."""
    try:
        flow = await api.get_flow(flow_id)
    except GenesysApiError as exc:
        if exc.status not in _GONE:
            raise
        return {"deleted": True, "gone": True, "id": flow_id, "name": confirm_name}
    live = flow.get("name") or ""
    problems = []
    if not is_sms_named(live):
        problems.append(f"flow {live!r} lacks the SMS test's prefix ({SMS_PREFIX!r})")
    if confirm_name != live:
        problems.append(f"confirmName {confirm_name!r} != live name {live!r}")
    if problems:
        raise SmsBlocked("; ".join(problems) + "; nothing deleted")
    await api.delete_flow(flow_id)
    return {"deleted": True, "gone": False, "id": flow_id, "name": live}
