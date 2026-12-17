"""A fake Genesys org over HTTP for the tests that run every tool: `answers` is an
httpx.MockTransport handler that answers each read the org tools make with a small, valid body.
Nothing here is a real org's data."""

from __future__ import annotations

import httpx

AVA = "50074ad1-5b66-4295-9e6d-f08618541246"
ACTION = "custom_-_ea6b7faa-194b-4410-9999-f5a9581085b9"
FLOW = "03737821-d123-4eaf-b52c-e769b296e54c"
INSTANCE = "7a1c2e3f-0000-4000-8000-0000000000aa"
SINCE, UNTIL = "2026-11-25T10:00:00Z", "2026-11-25T12:00:00Z"
LIMIT = "agentic.virtual.agents/session.turn.requests.per.minute"
FILES_HOST = "files.example"
STATUS_HOST = "status.mypurecloud.com"

# Every tool with arguments that make it send each request it can send (list_resources once
# per resource type).
CALLS: list[tuple[str, dict]] = [
    ("whoami", {}),
    ("check_access", {"tools": ["*"]}),
    ("check_voice_access", {}),
    ("list_required_permissions", {"tools": ["*"]}),
    ("get_ava", {"agentId": AVA}),
    ("get_latest_saved_version", {"agentId": AVA}),
    ("get_latest_published_version", {"agentId": AVA}),
    ("get_data_action_schema", {"dataActionId": ACTION}),
    ("list_resources", {"resourceType": "ava"}),
    ("list_resources", {"resourceType": "data_action"}),
    ("list_resources", {"resourceType": "knowledge_base"}),
    ("list_resources", {"resourceType": "knowledge_setting"}),
    ("list_resources", {"resourceType": "knowledge_source"}),
    ("list_flows", {}),
    ("list_bot_flows", {}),
    ("list_call_routes", {}),
    ("list_speech", {"ttsEngine": "Example TTS"}),
    ("get_flow_execution", {"instanceId": INSTANCE}),
    ("get_execution_settings", {"flowIds": [FLOW]}),
    ("get_limits", {"limits": [LIMIT]}),
    ("get_ava_turn_peak", {}),
    ("list_bot_flow_calls", {"botFlowId": FLOW, "since": SINCE, "until": UNTIL}),
    ("get_ava_window_metrics", {"agentIds": [AVA], "since": SINCE, "until": UNTIL}),
    ("get_genesys_status", {"region": "us-east-1"}),
]

_DAY = "2026-11-24T00:00:00.000Z/2026-11-25T00:00:00.000Z"
_TURNS = {"metric": "nAgenticVirtualAgentTurns", "stats": {"count": 3}}
_PAGE = {"entities": [], "pageCount": 1}
_STATUS = {
    "components": [
        {"id": "g-1", "name": "Self Service & Automation", "group": True},
        {"id": "c-1", "name": "Americas (US East)", "group_id": "g-1", "status": "operational"},
    ]
}
_ANSWERS = {
    "/api/v2/organizations/me": {"id": "org-1", "name": "Example Org"},
    "/api/v2/tokens/me": {"authorizedScope": [], "organization": {"id": "org-1"}},
    "/api/v2/authorization/subjects/me": {"grants": []},
    "/api/v2/authorization/divisions": {
        "entities": [{"name": "Home", "homeDivision": True}],
        "pageCount": 1,
    },
    "/api/v2/authorization/divisionspermitted/paged/me": {
        "entities": [{"name": "Home"}],
        "pageCount": 1,
    },
    f"/api/v2/agentic/virtualagents/{AVA}": {
        "id": AVA,
        "name": "Example AVA",
        "latestSavedVersion": {"version": "2.0"},
        "latestProductionReadyVersion": {"version": "1.0"},
    },
    f"/api/v2/agentic/virtualagents/{AVA}/versions/1.0": {"version": "1.0"},
    f"/api/v2/agentic/virtualagents/{AVA}/versions/2.0": {"version": "2.0"},
    "/api/v2/agentic/virtualagents": _PAGE,
    "/api/v2/integrations/actions": _PAGE,
    "/api/v2/knowledge/knowledgebases": {"entities": []},
    "/api/v2/knowledge/settings": {"entities": []},
    "/api/v2/knowledge/sources": {"entities": []},
    f"/api/v2/integrations/actions/{ACTION}": {"name": "Order status"},
    f"/api/v2/integrations/actions/{ACTION}/schemas/inputschema.json": {"type": "object"},
    f"/api/v2/integrations/actions/{ACTION}/schemas/successschema.json": {"type": "object"},
    "/api/v2/flows": _PAGE,
    "/api/v2/architect/ivrs": _PAGE,
    "/api/v2/integrations/speech/tts/engines": {
        "entities": [{"id": "tts-1", "name": "Example TTS", "isDefault": True}],
        "pageCount": 1,
    },
    "/api/v2/integrations/speech/tts/engines/tts-1/voices": _PAGE,
    "/api/v2/integrations/speech/stt/engines": _PAGE,
    f"/api/v2/flows/instances/{INSTANCE}": {"id": "job-1", "jobState": "Running"},
    "/api/v2/flows/instances/jobs/job-1": {
        "id": "job-1",
        "jobState": "Success",
        "entities": [{"id": "f-1", "downloadUri": f"https://{FILES_HOST}/f-1"}],
    },
    "/api/v2/flows/instances/settings/executiondata": {"enabled": True},
    "/api/v2/flows/instances/settings/loglevels/default": {
        "logLevelCharacteristics": {"level": "Base"}
    },
    f"/api/v2/flows/{FLOW}/instances/settings/loglevels": {
        "logLevelCharacteristics": {"level": "All"}
    },
    "/api/v2/organizations/limits/namespaces/agentic.virtual.agents": {"entities": []},
    "/api/v2/organizations/limits/namespaces/agentic.virtual.agents/defaults": {"entities": []},
    "/api/v2/analytics/agenticvirtualagents/aggregates/query": {
        "results": [{"group": {}, "data": [{"interval": _DAY, "metrics": [_TURNS]}]}]
    },
    f"/api/v2/analytics/botflows/{FLOW}/sessions": {"entities": []},
    f"/api/v2/analytics/botflows/{FLOW}/reportingturns": {"entities": []},
}


def answers(request: httpx.Request) -> httpx.Response:
    if request.url.host == FILES_HOST:
        return httpx.Response(200, json={"flow": {"flowType": "bot", "execution": []}})
    if request.url.host == STATUS_HOST:
        return httpx.Response(200, json=_STATUS)
    found = _ANSWERS.get(request.url.path)
    if found is None:
        return httpx.Response(404, json={"message": f"unexpected {request.url.path}"})
    return httpx.Response(200, json=found)
