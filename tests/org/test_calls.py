"""The Monitor's org reads: bot flow calls with no words, the AVA aggregates by session for a
window, and Genesys's status page. All read-only."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field

import httpx
import pytest

from testing_harness.org.config import load_config
from testing_harness.org.genesys.client import GenesysApiError
from testing_harness.org.genesys.observability import LiveObservabilityApi
from testing_harness.org.tools.calls import (
    MAX_PAGES,
    STATUS_URL,
    run_get_ava_window_metrics,
    run_get_genesys_status,
    run_list_bot_flow_calls,
)
from testing_harness.org.wiring import _build_client

FLOW = "03737821-d123-4eaf-b52c-e769b296e54c"


def _run(coro):
    return asyncio.run(coro)


def _live(handler) -> LiveObservabilityApi:
    cfg = load_config(env={"GENESYS_CLIENT_ID": "c", "GENESYS_CLIENT_SECRET": "s"})

    def wrapped(request):
        if request.url.path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        return handler(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
    return LiveObservabilityApi(client=_build_client(cfg, http))


def test_the_seam_reads_a_bot_flows_sessions_and_turns_with_a_get():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        return httpx.Response(200, json={"entities": []})

    api = _live(handler)
    _run(api.bot_flow_sessions(FLOW, {"interval": "a/b", "pageSize": 50}))
    _run(api.bot_flow_turns(FLOW, {"interval": "a/b", "pageSize": 50, "after": "c1"}))
    assert seen == [
        (
            "GET",
            f"/api/v2/analytics/botflows/{FLOW}/sessions",
            {"interval": "a/b", "pageSize": "50"},
        ),
        (
            "GET",
            f"/api/v2/analytics/botflows/{FLOW}/reportingturns",
            {"interval": "a/b", "pageSize": "50", "after": "c1"},
        ),
    ]


@pytest.mark.parametrize("bad", ["../flows", "a/b", "", None])
def test_the_seam_refuses_a_flow_id_that_is_no_plain_id(bad):
    api = _live(lambda request: httpx.Response(500))
    with pytest.raises(ValueError, match="not a plain id"):
        _run(api.bot_flow_sessions(bad, {}))
    with pytest.raises(ValueError, match="not a plain id"):
        _run(api.bot_flow_turns(bad, {}))


SINCE, UNTIL = "2026-11-25T10:00:00Z", "2026-11-25T12:00:00Z"
SESSION = {
    "id": "s-voice",
    "flow": {"id": FLOW},
    "conversation": {"id": "c-voice", "selfUri": "/api/v2/conversations/c-voice"},
    "channel": {"name": "Call", "inputModes": ["Voice"], "outputModes": ["Voice"]},
    "language": "en-us",
    "botResult": "ExitRequestedByBot",
    "botResultCategory": "BotExit",
    "dateCreated": "2026-11-25T10:00:00.000Z",
    "dateCompleted": "2026-11-25T10:01:30.000Z",
    "ani": "+15551230001",
    "dnis": "+15551230002",
    "transcript": "parcel",
}
TEXT_SESSION = {**SESSION, "id": "s-text", "conversation": None, "channel": {"name": "Messaging"}}


def _turn(session, created, completed, said="", result="SuccessCollection", tools=(), end=None):
    return {
        "userInput": said,
        "botPrompts": ["Your parcel arrives Tuesday."],
        "sessionId": session,
        "ani": "+15551230001",
        "dnis": "+15551230002",
        "transcript": "parcel",
        "conversation": {"id": "c-voice"},
        "askAction": {
            "actionId": "a-1",
            "actionName": "Call AVA",
            "actionNumber": 2,
            "actionType": "CallAgenticVirtualAgentAction",
            "agentDetails": {
                "agentId": "agent-1",
                "agentName": "Deliveries",
                "agentVersion": "4.0",
            },
        },
        "dateCreated": created,
        "dateCompleted": completed,
        "toolCalls": list(tools),
        "guardrailEvents": [],
        "askActionResult": result,
        "sessionEndDetails": end,
    }


TOOL = {
    "tool": {"id": "t-1", "name": "Order status", "type": "DataAction"},
    "status": "Success",
    "errorText": "card 4111 1111 1111 1111 declined",
    "dateInvoked": "2026-11-25T10:00:20.600Z",
    "latencyMs": 68,
}
_ORDERED_TURNS = [
    _turn("s-voice", "2026-11-25T10:00:01.000Z", "2026-11-25T10:00:03.200Z"),  # the greeting
    _turn(
        "s-voice",
        "2026-11-25T10:00:20.000Z",
        "2026-11-25T10:00:21.330Z",
        said="where is my parcel 4111",
        tools=[TOOL],
    ),
    _turn(
        "s-voice",
        "2026-11-25T10:00:40.000Z",
        "2026-11-25T10:00:55.000Z",
        said="uh",
        result="NoInputCollection",
    ),
    _turn(
        "s-voice",
        "2026-11-25T10:01:00.000Z",
        "2026-11-25T10:01:00.900Z",
        said="thanks bye",
        end={"type": "Exit", "reason": "TriggeredByUser"},
    ),
]
TURNS = [_ORDERED_TURNS[i] for i in (3, 0, 2, 1)]  # out of order: the tool sorts them


@dataclass
class _FakeCallsApi:
    sessions: list = field(default_factory=lambda: [{"entities": [SESSION, TEXT_SESSION]}])
    turns: list = field(default_factory=lambda: [{"entities": TURNS}])
    asked: list = field(default_factory=list)

    async def bot_flow_sessions(self, flow_id, params):
        self.asked.append(("sessions", flow_id, dict(params)))
        return self.sessions[len([a for a in self.asked if a[0] == "sessions"]) - 1]

    async def bot_flow_turns(self, flow_id, params):
        self.asked.append(("turns", flow_id, dict(params)))
        return self.turns[len([a for a in self.asked if a[0] == "turns"]) - 1]


def _calls(api=None):
    api = api or _FakeCallsApi()
    return _run(run_list_bot_flow_calls(api, bot_flow_id=FLOW, since=SINCE, until=UNTIL)), api


def test_each_call_comes_back_with_its_turns_timed_from_recognition_to_the_answer_sent():
    out, _ = _calls()
    assert out["botFlowId"] == FLOW and out["truncated"] is False
    assert out["interval"] == "2026-11-25T10:00:00.000Z/2026-11-25T12:00:00.000Z"
    voice = next(c for c in out["calls"] if c["sessionId"] == "s-voice")
    assert (voice["conversationId"], voice["channel"], voice["botResultCategory"]) == (
        "c-voice",
        "Call",
        "BotExit",
    )
    assert [t["ms"] for t in voice["turns"]] == [2200, 1330, 15000, 900]
    assert [t["callerSpoke"] for t in voice["turns"]] == [False, True, False, True]
    assert voice["turns"][1]["tools"] == [
        {"name": "Order status", "type": "DataAction", "status": "Success", "latencyMs": 68}
    ]
    assert voice["turns"][1]["agentId"] == "agent-1"
    assert voice["turns"][1]["agentVersion"] == "4.0"
    assert voice["turns"][3]["end"] == {"type": "Exit", "reason": "TriggeredByUser"}


def test_no_word_the_caller_or_the_ava_said_and_no_error_text_leaves_the_tool():
    out, _ = _calls()
    said = json.dumps(out)
    for word in ("parcel", "4111", "Tuesday", "thanks", "declined"):
        assert word not in said
    for key in ("userInput", "botPrompts", "errorText", "ani", "dnis", "transcript"):
        assert f'"{key}"' not in said
    assert "+1555" not in said


def test_a_text_session_has_no_conversation():
    out, _ = _calls()
    text = next(c for c in out["calls"] if c["sessionId"] == "s-text")
    assert text["conversationId"] is None and text["turns"] == []


def _page(n, *, after=None, entities=None):
    page = {"entities": [SESSION] if entities is None else entities}
    if after is not None:
        page["nextUri"] = f"/api/v2/analytics/botflows/{FLOW}/sessions?after={after}"
    return page


def test_each_page_asks_for_the_previous_pages_cursor_and_a_cut_says_truncated():
    pages = [_page(n, after=f"c{n + 2}") for n in range(MAX_PAGES + 1)]
    out, api = _calls(_FakeCallsApi(sessions=pages))
    asked = [a[2] for a in api.asked if a[0] == "sessions"]
    assert len(asked) == MAX_PAGES and out["truncated"] is True
    assert "after" not in asked[0]
    assert [a["after"] for a in asked[1:]] == [f"c{n + 2}" for n in range(MAX_PAGES - 1)]


def test_several_pages_that_end_on_their_own_are_not_truncated():
    pages = [_page(0, after="c2"), _page(1, after="c3"), _page(2)]
    out, api = _calls(_FakeCallsApi(sessions=pages))
    assert out["truncated"] is False and len(out["calls"]) == 3
    assert len([a for a in api.asked if a[0] == "sessions"]) == 3


def test_a_cut_turns_read_is_truncated_and_leaves_each_calls_turns_incomplete():
    turns = [
        {"entities": TURNS, "nextUri": f"/x/reportingturns?after=t{n}"}
        for n in range(MAX_PAGES + 1)
    ]
    out, _ = _calls(_FakeCallsApi(turns=turns))
    assert out["truncated"] is True
    assert all(c["turnsComplete"] is False for c in out["calls"])


def test_a_next_uri_with_no_cursor_fails_loudly_not_as_complete():
    api = _FakeCallsApi(sessions=[{"entities": [SESSION], "nextUri": "/api/v2/x?pageSize=50"}])
    with pytest.raises(GenesysApiError, match="nextUri carries no after cursor"):
        _calls(api)


def test_a_repeated_cursor_fails_loudly():
    pages = [_page(0, after="c2"), _page(1, after="c3"), _page(2, after="c2")]
    with pytest.raises(GenesysApiError, match="the cursor repeated"):
        _calls(_FakeCallsApi(sessions=pages))


@pytest.mark.parametrize("entities", ["oops", {"a": 1}, [SESSION, "text"], [None]])
def test_a_page_whose_entities_are_not_a_list_of_objects_fails_loudly(entities):
    api = _FakeCallsApi(sessions=[{"entities": entities}])
    with pytest.raises(GenesysApiError, match="unexpected response shape"):
        _calls(api)


def test_nested_objects_that_are_not_objects_are_read_as_empty():
    odd = {**SESSION, "conversation": "x", "channel": ["Call"]}
    turn = {**TURNS[0], "askAction": "a", "toolCalls": ["x"], "sessionEndDetails": "e"}
    api = _FakeCallsApi(sessions=[{"entities": [odd]}], turns=[{"entities": [turn]}])
    out, _ = _calls(api)
    call = out["calls"][0]
    assert call["conversationId"] is None and call["channel"] is None
    assert call["turns"][0]["agentId"] is None and call["turns"][0]["end"] is None


def test_a_value_that_is_a_container_comes_out_none():
    odd = {**TURNS[1], "askActionResult": {"x": "parcel"}}
    api = _FakeCallsApi(
        sessions=[{"entities": [{**SESSION, "botResult": ["parcel"]}]}], turns=[{"entities": [odd]}]
    )
    out, _ = _calls(api)
    call = out["calls"][0]
    assert call["botResult"] is None and call["turns"][0]["result"] is None
    assert "parcel" not in json.dumps(out)


def test_turns_that_match_no_session_are_counted():
    ghost = _turn("s-ghost", "2026-11-25T10:00:01.000Z", "2026-11-25T10:00:02.000Z")
    out, _ = _calls(_FakeCallsApi(turns=[{"entities": [*TURNS, ghost, ghost]}]))
    assert out["unmatchedTurns"] == 2
    assert _calls()[0]["unmatchedTurns"] == 0


def test_a_call_that_began_before_the_window_has_incomplete_turns():
    early = {**SESSION, "dateCreated": "2026-11-25T09:59:00.000Z"}
    out, _ = _calls(_FakeCallsApi(sessions=[{"entities": [early, TEXT_SESSION]}]))
    by_id = {c["sessionId"]: c for c in out["calls"]}
    assert by_id["s-voice"]["turnsComplete"] is False
    assert by_id["s-text"]["turnsComplete"] is True
    assert _calls()[0]["calls"][0]["turnsComplete"] is True


def test_a_call_that_ended_after_the_window_has_incomplete_turns():
    """The Monitor reads a busy window in shorter spans: a span's end is then in the past, and
    a call that ran past it has turns the span did not hold, so it is not read whole there."""
    late = {**SESSION, "dateCompleted": "2026-11-25T12:00:30.000Z"}
    out, _ = _calls(_FakeCallsApi(sessions=[{"entities": [late, TEXT_SESSION]}]))
    by_id = {c["sessionId"]: c for c in out["calls"]}
    assert by_id["s-voice"]["turnsComplete"] is False
    assert by_id["s-text"]["turnsComplete"] is True


def test_turns_with_no_parseable_time_sort_last():
    bad = _turn("s-voice", "garbage", "garbage")
    missing = {**_turn("s-voice", "x", "y"), "dateCreated": None}
    out, _ = _calls(_FakeCallsApi(turns=[{"entities": [bad, *TURNS, missing]}]))
    turns = out["calls"][0]["turns"]
    assert [t["ms"] for t in turns[:4]] == [2200, 1330, 15000, 900]
    assert all(t["ms"] is None for t in turns[4:])


def test_a_negative_span_has_no_response_time():
    backwards = _turn("s-voice", "2026-11-25T10:00:09.000Z", "2026-11-25T10:00:03.000Z", said="x")
    out, _ = _calls(_FakeCallsApi(turns=[{"entities": [backwards]}]))
    assert out["calls"][0]["turns"][0]["ms"] is None


def test_a_flat_tool_call_is_read_too():
    flat = {
        "toolName": "Order status",
        "toolType": "DataAction",
        "status": "Timeout",
        "latencyMs": 60001,
    }
    api = _FakeCallsApi(
        turns=[{"entities": [_turn("s-voice", SINCE, UNTIL, said="x", tools=[flat])]}]
    )
    out, _ = _calls(api)
    tools = next(c for c in out["calls"] if c["sessionId"] == "s-voice")["turns"][0]["tools"]
    assert tools == [
        {"name": "Order status", "type": "DataAction", "status": "Timeout", "latencyMs": 60001}
    ]


def _group(group: dict, count: int) -> dict:
    stats = [{"metric": "nAgenticVirtualAgentTurns", "stats": {"count": count}}]
    return {"group": group, "data": [{"interval": "x", "metrics": stats}]}


@dataclass
class _FakeAggregates:
    bodies: list = field(default_factory=list)

    async def ava_aggregates(self, body):
        self.bodies.append(body)
        if body["groupBy"][1] == "nextActionType":
            return {
                "results": [
                    _group({"botSessionId": "s-1", "nextActionType": "WaitForInput"}, 3),
                    _group(
                        {
                            "botSessionId": "s-1",
                            "nextActionType": "Exit",
                            "nextActionReason": "Escalation",
                        },
                        1,
                    ),
                    _group({"botSessionId": "s-2", "nextActionType": "Disconnect"}, 1),
                ]
            }
        return {
            "results": [_group({"botSessionId": "s-1", "guardrailViolationCategory": "Custom"}, 1)]
        }


def test_each_sessions_exits_and_guardrails_come_back_for_the_window():
    api = _FakeAggregates()
    out = _run(run_get_ava_window_metrics(api, agent_ids=["agent-1"], since=SINCE, until=UNTIL))
    assert out["sessions"] == {
        "s-1": {
            "turns": 4,
            "exits": [{"type": "Exit", "reason": "Escalation", "count": 1}],
            "guardrails": [{"category": "Custom", "count": 1}],
        },
        "s-2": {
            "turns": 1,
            "exits": [{"type": "Disconnect", "reason": None, "count": 1}],
            "guardrails": [],
        },
    }
    predicates = api.bodies[0]["filter"]["predicates"]
    assert predicates == [{"dimension": "agentId", "value": "agent-1"}]
    assert api.bodies[0]["interval"] == "2026-11-25T10:00:00.000Z/2026-11-25T12:00:00.000Z"


def test_no_agent_reads_nothing():
    api = _FakeAggregates()
    out = _run(run_get_ava_window_metrics(api, agent_ids=[], since=SINCE, until=UNTIL))
    assert out["sessions"] == {} and api.bodies == []


PAGE = {
    "components": [
        {"id": "g-1", "name": "Self Service & Automation", "group": True, "components": ["c-east"]},
        {"id": "c-east", "name": "Americas (US East)", "group_id": "g-1", "status": "operational"},
        {
            "id": "c-other",
            "name": "Americas (US East)",
            "group_id": "g-2",
            "status": "major_outage",
        },
    ]
}


def _status(page=PAGE, code=200, region="us-east-1", content=None):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        assert str(request.url) == STATUS_URL
        return (
            httpx.Response(code, json=page)
            if content is None
            else httpx.Response(code, content=content)
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = _run(run_get_genesys_status(http, region=region))
    out["_requests"] = len(seen)
    return out


def _with(component_changes=None, drop=None):
    comps = [dict(c) for c in PAGE["components"]]
    if component_changes is not None:
        comps[1] = {**comps[1], **component_changes}
    return {"components": [c for i, c in enumerate(comps) if i != drop]}


def test_the_regions_ava_component_is_read_from_the_status_page():
    out = _status()
    out.pop("_requests")
    assert out == {
        "region": "us-east-1",
        "component": "Americas (US East)",
        "status": "operational",
        "incident": False,
    }


def test_the_region_is_normalized():
    assert _status(region="  US-East-1 ")["status"] == "operational"


@pytest.mark.parametrize("status", ["degraded_performance", "partial_outage", "major_outage"])
def test_an_outage_is_an_incident(status):
    assert _status(_with({"status": status}))["incident"] is True


def test_planned_maintenance_is_shown_but_is_not_an_incident():
    out = _status(_with({"status": "under_maintenance"}))
    assert out["status"] == "under_maintenance" and out["incident"] is False


def test_an_unmapped_region_is_not_read_and_sends_no_request():
    out = _status(region="xx-north-9")
    assert "no status component is mapped" in out["unread"] and out["_requests"] == 0


def test_an_http_error_names_its_status_code():
    assert "HTTP 503" in _status(code=503)["unread"]


def test_a_transport_error_is_unread():
    def handler(request):
        raise httpx.ConnectTimeout("slow", request=request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = _run(run_get_genesys_status(http, region="us-east-1"))
    assert "could not be read" in out["unread"] and "ConnectTimeout" in out["unread"]


def test_a_body_that_is_not_json_is_unread():
    assert "could not be read" in _status(content=b"<html>down</html>")["unread"]


def test_a_page_that_is_not_an_object_is_unread():
    assert "the status page is not an object" in _status(page=["x"])["unread"]


def test_a_missing_group_or_component_is_unread():
    assert "has no" in _status(_with(drop=0))["unread"]
    assert "has no" in _status(_with(drop=1))["unread"]


@pytest.mark.parametrize("status", [None, "", 3, {"a": 1}])
def test_a_component_with_no_usable_status_is_unread(status):
    assert "the component has no status" in _status(_with({"status": status}))["unread"]


def test_the_three_tools_are_registered():
    from testing_harness.org import dispatch

    assert {"list_bot_flow_calls", "get_ava_window_metrics", "get_genesys_status"} <= set(
        dispatch.TOOLS
    )


def _org_answers(request):
    """A fake org holding the call above: its session, and its turns with every word."""
    path = request.url.path
    if path == f"/api/v2/analytics/botflows/{FLOW}/sessions":
        return httpx.Response(200, json={"entities": [SESSION, TEXT_SESSION]})
    if path == f"/api/v2/analytics/botflows/{FLOW}/reportingturns":
        return httpx.Response(200, json={"entities": TURNS})
    return httpx.Response(404, json={"message": f"unexpected {path}"})


def test_no_word_leaves_the_tool_when_it_is_called_by_name(fake_org):
    # The whole path a command takes: dispatch.call, the wiring, the client, the read.
    from testing_harness.org import dispatch

    requests = fake_org(_org_answers)
    out = dispatch.call("list_bot_flow_calls", {"botFlowId": FLOW, "since": SINCE, "until": UNTIL})
    assert [c["sessionId"] for c in out["calls"]] == ["s-voice", "s-text"]
    assert {r.method for r in requests if "/oauth/" not in r.url.path} == {"GET"}
    said = json.dumps(out)
    for word in ("parcel", "4111", "Tuesday", "thanks", "declined", "+1555"):
        assert word not in said
    for key in ("userInput", "botPrompts", "errorText", "ani", "dnis", "transcript"):
        assert f'"{key}"' not in said
