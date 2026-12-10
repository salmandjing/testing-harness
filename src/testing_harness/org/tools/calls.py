"""The Monitor's org reads, read-only and numbers and ids only: a bot flow's calls (its sessions
joined to its reporting turns, the words dropped here so they never leave this module), the AVA
aggregates by session for a window (each call's exits and guardrails), and Genesys's public
status page for a region."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import httpx

from testing_harness.org.genesys.client import GenesysApiError
from testing_harness.org.genesys.observability import ObservabilityApi
from testing_harness.org.tools.observability import _ENDINGS, _STAMP, _rows, _utc

PAGE_SIZE = 50  # sessions or turns per page
MAX_PAGES = 20  # per read: up to 1,000 sessions or turns, then `truncated` says the rest waits
NO_INPUT = "NoInputCollection"  # a turn where the caller said nothing: no latency


def window_interval(since: str, until: str) -> str:
    """An analytics interval from two ISO times, in UTC."""
    return f"{_utc(since).strftime(_STAMP)}/{_utc(until).strftime(_STAMP)}"


def _dict(value: object) -> dict:
    """The value when it is an object, else an empty one: a nested object Genesys sent as
    something else is read as absent."""
    return value if isinstance(value, dict) else {}


def _scalar(value: object) -> object:
    """The value when it is a plain string, number or boolean, else None: nothing Genesys sends
    in an unexpected shape (an object that may hold words) passes through."""
    return value if isinstance(value, str | int | float | bool) else None


async def _pages(fetch: Callable[[dict], Awaitable[dict]], params: dict) -> tuple[list, bool]:
    """Every entity of a paged read, following each page's `nextUri` cursor, up to MAX_PAGES;
    True when it stopped there with more to read. An odd page (entities not a list of objects,
    a `nextUri` with no cursor, a cursor seen before) raises instead of reading as complete."""
    entities: list = []
    seen: set[str] = set()
    cursor: str | None = None
    for _ in range(MAX_PAGES):
        page = _dict(await fetch({**params, **({"after": cursor} if cursor else {})}))
        found = page.get("entities")
        if found is None:
            found = []
        if not isinstance(found, list) or not all(isinstance(e, dict) for e in found):
            raise GenesysApiError(200, "unexpected", "unexpected response shape: entities")
        entities += found
        cursor = _after(page.get("nextUri"))
        if not cursor:
            return entities, False
        if cursor in seen:
            raise GenesysApiError(200, "unexpected", f"the cursor repeated ({cursor!r})")
        seen.add(cursor)
    return entities, True


def _after(next_uri: object) -> str | None:
    """The `after` cursor of a page's `nextUri`; None when there is no next page."""
    if next_uri is None or next_uri == "":
        return None
    found = parse_qs(urlsplit(next_uri).query).get("after") if isinstance(next_uri, str) else None
    if not found or not found[0]:
        raise GenesysApiError(200, "unexpected", "nextUri carries no after cursor")
    return found[0]


def _ms(start: object, end: object) -> int | None:
    """Whole milliseconds from start to end; None when either does not parse or end is first."""
    try:
        span = round((_utc(str(end)) - _utc(str(start))).total_seconds() * 1000)
    except ValueError:
        return None
    return span if span >= 0 else None


def _when(stamp: object) -> datetime | None:
    try:
        return _utc(str(stamp)) if stamp else None
    except ValueError:
        return None


def _tool(raw: dict) -> dict:
    """A tool call as the Monitor keeps it: its name, type, status and latency. The tool may be a
    nested object or flat keys, so both are read; `errorText` is never read: it can hold what a
    caller said."""
    nested = _dict(raw.get("tool"))
    return {
        "name": _scalar(nested.get("name") or raw.get("toolName") or raw.get("name")),
        "type": _scalar(nested.get("type") or raw.get("toolType") or raw.get("type")),
        "status": _scalar(raw.get("status")),
        "latencyMs": _scalar(raw.get("latencyMs")),
    }


def _turn(raw: dict) -> dict:
    """One reporting turn, numbers and ids only. `callerSpoke`: the caller said something (the
    words themselves are not kept); a greeting or a no-input turn did not."""
    action = _dict(raw.get("askAction"))
    agent = _dict(action.get("agentDetails"))
    result = raw.get("askActionResult")
    end = _dict(raw.get("sessionEndDetails"))
    return {
        "at": _scalar(raw.get("dateCreated")),
        "ms": _ms(raw.get("dateCreated"), raw.get("dateCompleted")),
        "callerSpoke": bool(str(raw.get("userInput") or "").strip()) and result != NO_INPUT,
        "result": _scalar(result),
        "actionType": _scalar(action.get("actionType")),
        "agentId": _scalar(agent.get("agentId")),
        "agentVersion": _scalar(agent.get("agentVersion")),
        "tools": [_tool(t) for t in raw.get("toolCalls") or [] if isinstance(t, dict)],
        "guardrails": len(raw.get("guardrailEvents") or []),
        "end": {"type": _scalar(end.get("type")), "reason": _scalar(end.get("reason"))}
        if end
        else None,
    }


def _by_time(turn: dict) -> tuple[bool, datetime]:
    """Sort key: parsed time, with a missing or unparseable time last."""
    at = _when(turn["at"])
    return (at is None, at or datetime.max.replace(tzinfo=UTC))


def _call(
    session: dict, turns: list[dict], *, turns_complete: bool, since: datetime, until: datetime
) -> dict:
    """One call. `turnsComplete` is False when the turns read was cut, the call began before the
    window (its early turns may lie outside it) or ended at or after its end (its late turns may:
    the Monitor reads a busy window in shorter spans whose end is in the past), so a keep-once
    merge can wait for more."""
    conversation = _dict(session.get("conversation"))
    channel = _dict(session.get("channel"))
    began = _when(session.get("dateCreated"))
    finished = _when(session.get("dateCompleted"))
    return {
        "sessionId": _scalar(session.get("id")),
        "conversationId": _scalar(conversation.get("id")),
        "channel": _scalar(channel.get("name")),
        "botResult": _scalar(session.get("botResult")),
        "botResultCategory": _scalar(session.get("botResultCategory")),
        "started": _scalar(session.get("dateCreated")),
        "ended": _scalar(session.get("dateCompleted")),
        "turnsComplete": turns_complete
        and began is not None
        and began >= since
        and (finished is None or finished < until),
        "turns": sorted(turns, key=_by_time),
    }


async def run_list_bot_flow_calls(
    api: ObservabilityApi, *, bot_flow_id: str, since: str, until: str
) -> dict:
    """The bot flow's sessions in the window, each with its reporting turns. A text session (one
    played to the flow with no phone call) has no conversation id. `unmatchedTurns` counts turns
    whose session was not read."""
    params = {"interval": window_interval(since, until), "pageSize": PAGE_SIZE}
    sessions, cut_sessions = await _pages(lambda p: api.bot_flow_sessions(bot_flow_id, p), params)
    turns, cut_turns = await _pages(lambda p: api.bot_flow_turns(bot_flow_id, p), params)
    by_session: dict[object, list[dict]] = {}
    for raw in turns:
        by_session.setdefault(raw.get("sessionId"), []).append(_turn(raw))
    known = {s.get("id") for s in sessions}
    # the interval's end as Genesys reads it: whole seconds (window_interval)
    window_start, window_end = _utc(since), _utc(until).replace(microsecond=0)
    return {
        "botFlowId": bot_flow_id,
        "interval": params["interval"],
        "truncated": cut_sessions or cut_turns,
        "unmatchedTurns": sum(len(t) for sid, t in by_session.items() if sid not in known),
        "calls": [
            _call(
                s,
                by_session.get(s.get("id"), []),
                turns_complete=not cut_turns,
                since=window_start,
                until=window_end,
            )
            for s in sessions
        ],
    }


TURNS_METRIC = "nAgenticVirtualAgentTurns"


async def run_get_ava_window_metrics(
    api: ObservabilityApi, *, agent_ids: list[str], since: str, until: str
) -> dict:
    """The AVA aggregates for the AVAs in the window, by session (its botSessionId, the bot flow
    session's id): how each ended (Exit or Disconnect, with the reason) and the guardrails that
    blocked a reply. Two queries for the whole window, not one per call."""
    interval = window_interval(since, until)
    if not agent_ids:
        return {"interval": interval, "sessions": {}}
    agents = {
        "type": "or",
        "predicates": [{"dimension": "agentId", "value": agent} for agent in agent_ids],
    }

    def body(group_by: list[str]) -> dict:
        return {
            "interval": interval,
            "metrics": [TURNS_METRIC],
            "groupBy": group_by,
            "filter": agents,
        }

    ends = await api.ava_aggregates(body(["botSessionId", "nextActionType", "nextActionReason"]))
    guards = await api.ava_aggregates(body(["botSessionId", "guardrailViolationCategory"]))
    sessions: dict[str, dict] = {}
    for group, metric, stats in _rows(ends):
        session, count = group.get("botSessionId"), int(stats.get("count", 0))
        if metric != TURNS_METRIC or not session or not count:
            continue
        held = sessions.setdefault(session, {"turns": 0, "exits": [], "guardrails": []})
        held["turns"] += count
        if group.get("nextActionType") in _ENDINGS:
            held["exits"].append(
                {
                    "type": group["nextActionType"],
                    "reason": group.get("nextActionReason"),
                    "count": count,
                }
            )
    for group, metric, stats in _rows(guards):
        session, category = group.get("botSessionId"), group.get("guardrailViolationCategory")
        count = int(stats.get("count", 0))
        if metric == TURNS_METRIC and session in sessions and category and count:
            sessions[session]["guardrails"].append({"category": category, "count": count})
    return {"interval": interval, "sessions": sessions}


STATUS_URL = "https://status.mypurecloud.com/api/v2/components.json"  # public: no credentials
STATUS_GROUP = "Self Service & Automation"  # the AVAs' group on the status page
STATUS_TIMEOUT_SECONDS = 10.0
# Each Genesys Cloud region (its AWS region) and its component under STATUS_GROUP, as the status
# page names them. A region not here is not read, never guessed.
REGION_COMPONENTS = {
    "us-east-1": "Americas (US East)",
    "us-east-2": "FedRAMP",
    "us-west-2": "Americas (US West)",
    "ca-central-1": "Americas (Canada)",
    "sa-east-1": "Americas (Sao Paulo)",
    "eu-west-1": "EMEA (Dublin)",
    "eu-west-2": "EMEA (London)",
    "eu-central-1": "EMEA (Frankfurt)",
    "eu-central-2": "EMEA (Zurich)",
    "me-central-1": "EMEA (UAE)",
    "ap-south-1": "Asia Pacific (Mumbai)",
    "ap-southeast-2": "Asia Pacific (Sydney)",
    "ap-northeast-1": "Asia Pacific (Tokyo)",
    "ap-northeast-2": "Asia Pacific (Seoul)",
    "ap-northeast-3": "Asia Pacific (Osaka)",
}


INCIDENT_STATUSES = frozenset({"degraded_performance", "partial_outage", "major_outage"})


def _unread(region: str, why: str) -> dict:
    return {"region": region, "unread": why}


async def run_get_genesys_status(http: httpx.AsyncClient, *, region: str) -> dict:
    """The region's AVA component on Genesys's status page: its status, and whether it is an
    incident (degraded or an outage; planned maintenance shows its status but is not one).
    `unread`, with why, on any answer that is not as expected: an unmapped region, an HTTP or
    transport error, a body that is not a JSON object, a missing group, component or status."""
    region = str(region).strip().lower()
    name = REGION_COMPONENTS.get(region)
    if name is None:
        return _unread(region, f"no status component is mapped for region {region!r}")
    try:
        response = await http.get(STATUS_URL, timeout=STATUS_TIMEOUT_SECONDS)
        response.raise_for_status()
        page = response.json()
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        return _unread(region, f"the status page could not be read (HTTP {code})")
    except (httpx.HTTPError, ValueError) as exc:
        return _unread(region, f"the status page could not be read ({type(exc).__name__})")
    if not isinstance(page, dict):
        return _unread(region, "the status page is not an object")
    components = [c for c in page.get("components") or [] if isinstance(c, dict)]
    group = next((c for c in components if c.get("group") and c.get("name") == STATUS_GROUP), None)
    found = next(
        (
            c
            for c in components
            if group is not None and c.get("group_id") == group.get("id") and c.get("name") == name
        ),
        None,
    )
    if found is None:
        return _unread(region, f"the status page has no {name!r} under {STATUS_GROUP!r}")
    status = found.get("status")
    if not isinstance(status, str) or not status:
        return _unread(region, "the component has no status")
    return {
        "region": region,
        "component": name,
        "status": status,
        "incident": status in INCIDENT_STATUSES,
    }
