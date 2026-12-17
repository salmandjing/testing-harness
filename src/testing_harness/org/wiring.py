"""Each org read as its caller names it: the tool's name, its arguments and what it returns.

A tool reads its configuration from the environment (config.load_config), builds its own httpx
client and API seam, runs the read (tools/) and closes the client. Every one of them only reads.
The `_run_*` functions take the configuration and the httpx client, so tests drive the same
wiring with httpx.MockTransport and no network.

`dispatch.TOOLS` lists the public functions of this module by name; a tool's parameters are its
arguments, as the caller spells them (agentId, botFlowId, ...).
"""

from __future__ import annotations

import httpx

from testing_harness.org.config import Config, load_config
from testing_harness.org.genesys.api import LiveAvaAdminApi
from testing_harness.org.genesys.auth import ClientCredentialsTokenProvider
from testing_harness.org.genesys.call_routes import LiveCallRouteApi
from testing_harness.org.genesys.client import GenesysClient
from testing_harness.org.genesys.data_actions import LiveDataActionApi
from testing_harness.org.genesys.flows import LiveFlowApi
from testing_harness.org.genesys.identity import LiveOrgApi
from testing_harness.org.genesys.observability import LiveObservabilityApi
from testing_harness.org.genesys.resources import LiveResourceReadApi
from testing_harness.org.genesys.speech import LiveSpeechApi
from testing_harness.org.permissions import grants, table, voice
from testing_harness.org.tools.call_routes import run_list_call_routes
from testing_harness.org.tools.calls import (
    STATUS_TIMEOUT_SECONDS,
    run_get_ava_window_metrics,
    run_get_genesys_status,
    run_list_bot_flow_calls,
)
from testing_harness.org.tools.flows import run_list_bot_flows, run_list_flows
from testing_harness.org.tools.observability import (
    run_get_ava_turn_peak,
    run_get_execution_settings,
    run_get_flow_execution,
    run_get_limits,
)
from testing_harness.org.tools.readiness import run_check_access
from testing_harness.org.tools.reads import (
    run_get_data_action_schema,
    run_get_latest_published_version,
    run_get_latest_saved_version,
)
from testing_harness.org.tools.resources import run_list_resources
from testing_harness.org.tools.speech import run_list_speech
from testing_harness.org.tools.whoami import run_whoami


def _build_client(cfg: Config, http: httpx.AsyncClient) -> GenesysClient:
    """Build the auth + API client from config and the injected httpx client (shared by tools)."""
    token_provider = ClientCredentialsTokenProvider(
        login_base=cfg.login_base,
        client_id=cfg.client_id,
        client_secret=cfg.client_secret,
        http=http,
    )
    return GenesysClient(api_base=cfg.api_base, token_provider=token_provider, http=http)


# --- who the credentials are, and what they may do ---------------------------------------------


async def _run_whoami(cfg: Config, http: httpx.AsyncClient) -> dict:
    """Resolve org identity via the live client. Injected http makes the wiring testable."""
    api = LiveOrgApi(client=_build_client(cfg, http))
    result = await run_whoami(api, habitat=cfg.habitat, api_base=cfg.api_base)
    return {
        "orgId": result.org_id,
        "orgName": result.org_name,
        "habitat": result.habitat,
        "apiBase": result.api_base,
    }


async def whoami() -> dict:
    """Return the Genesys org and habitat these credentials resolve to: {orgId, orgName, habitat,
    apiBase}. Read-only. Use it to confirm which org and region you are pointed at before
    anything else is read."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=30.0) as http:
        return await _run_whoami(cfg, http)


async def _run_check_access(
    cfg: Config, http: httpx.AsyncClient, *, tools: list[str] | None = None
) -> dict:
    api = LiveOrgApi(client=_build_client(cfg, http))
    result = await run_check_access(api, tools=tools, division=cfg.flow_division)
    out = {
        "orgId": result.org_id,
        "orgName": result.org_name,
        "scopeModel": result.scope_model,
        "ready": result.ready,
        "grantedScopes": result.granted,
        "requiredScopes": result.required,
        "missingScopes": result.missing,
        "extraScopes": result.extra,
        "note": result.note,
    }
    if result.permissions is not None:
        out["permissions"] = result.permissions
    return out


async def check_access(tools: list[str] | None = None) -> dict:
    """What the current credentials may do, against what the tools need (read-only). Without
    `tools`: the token's OAuth scopes ({orgId, orgName, scopeModel, ready, grantedScopes,
    requiredScopes, missingScopes, extraScopes, note}; scopeModel is "role-based" when the
    client's permissions come from roles, as a client-credentials client's do, and scope
    analysis then does not apply). With `tools` (tool names, or ["*"] for every tool): also
    `permissions`, what the client's roles lack for those tools, asked of Genesys itself:
    {needed, missing, elsewhere, division, divisionSet, divisionKnown, suggestedDivisions,
    divisions, perDivision, roles, unstated, ready}. `missing` is each permission (or "any one
    of" several) held in no division, with the tools that need it. `elsewhere` is held, but not
    in `division` (the configured flow division, or the org's home division).
    `suggestedDivisions` names the division(s) that hold every per-division permission when
    none is configured and home does not. `ready` is false when a scope or a permission is
    missing. Advisory only; it never stops a tool."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=60.0) as http:
        return await _run_check_access(cfg, http, tools=tools)


async def check_voice_access() -> dict:
    """What the current credentials lack for voice testing (read-only): setting a test line up,
    a voice test, turning it off, each judged as check_access judges a tool, against the
    requests the bundled voice CLI sends (org/permissions/voice.py). Returns {permissions:
    {needed, missing, elsewhere, division, ..., unstated, ready}}: `elsewhere` is held, but not
    in the division the test line's flows go in, which hides that division's call routes."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=60.0) as http:
        api = LiveOrgApi(client=_build_client(cfg, http))
        found = await grants.check(
            api, table.load(voice.FILE), list(voice.PARTS), cfg.flow_division
        )
    return {"permissions": found}


async def list_required_permissions(tools: list[str]) -> dict:
    """What an OAuth client must be allowed to do for these tools, offline: no org, no
    credentials. `tools` is tool names, or ["*"] for every tool. Each tool's Genesys operations
    and each operation's permissions (from Genesys's public API description, read on
    `descriptionRead`) come from the stored table. Returns {tools, needed, unstated,
    descriptionRead}: `needed` is [{permissions, tools}], one permission each, or several of
    which any one is enough; `unstated` is the operations no source states a permission for.
    Use it for the list to send before a client exists; check_access(tools) then checks one."""
    return grants.required(table.load(), tools)


# --- AVAs, their versions and what they call ---------------------------------------------------


async def _run_get_ava(cfg: Config, http: httpx.AsyncClient, *, agent_id: str) -> dict:
    api = LiveAvaAdminApi(client=_build_client(cfg, http))
    return await api.get_ava(agent_id)


async def _run_get_latest_saved_version(
    cfg: Config, http: httpx.AsyncClient, *, agent_id: str
) -> dict:
    api = LiveAvaAdminApi(client=_build_client(cfg, http))
    return await run_get_latest_saved_version(api, agent_id=agent_id)


async def _run_get_latest_published_version(
    cfg: Config, http: httpx.AsyncClient, *, agent_id: str
) -> dict:
    api = LiveAvaAdminApi(client=_build_client(cfg, http))
    return await run_get_latest_published_version(api, agent_id=agent_id)


async def _run_get_data_action_schema(
    cfg: Config, http: httpx.AsyncClient, *, action_id: str
) -> dict:
    api = LiveDataActionApi(client=_build_client(cfg, http))
    return await run_get_data_action_schema(api, action_id=action_id)


async def _run_list_resources(
    cfg: Config,
    http: httpx.AsyncClient,
    *,
    resource_type: str,
    name: str | None,
    page_size: int,
    fetch_all: bool,
) -> dict:
    api = LiveResourceReadApi(client=_build_client(cfg, http))
    return await run_list_resources(
        api, resource_type=resource_type, name=name, page_size=page_size, fetch_all=fetch_all
    )


async def get_ava(agentId: str) -> dict:
    """Read a virtual agent (AVA) by id: name, status, and the latestSavedVersion /
    latestProductionReadyVersion pointers. Read-only. Returns the raw AVA object."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=30.0) as http:
        return await _run_get_ava(cfg, http, agent_id=agentId)


async def get_latest_saved_version(agentId: str) -> dict:
    """Read the AVA's latest SAVED version (its definition + status). Resolves the
    latestSavedVersion pointer then reads that version. Read-only. Errors if the AVA has no saved
    version. (There is no version-list endpoint; latest-saved + latest-published are the only
    readable version pointers.)"""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=30.0) as http:
        return await _run_get_latest_saved_version(cfg, http, agent_id=agentId)


async def get_latest_published_version(agentId: str) -> dict:
    """Read the AVA's latest PRODUCTION-READY (published) version. Resolves the
    latestProductionReadyVersion pointer then reads that version. Read-only. Errors if the AVA was
    never published."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=30.0) as http:
        return await _run_get_latest_published_version(cfg, http, agent_id=agentId)


async def get_data_action_schema(dataActionId: str) -> dict:
    """Read a DataAction's input + output JSON Schemas (and name). Pass the full `custom_-_<uuid>`
    id (stripping the prefix 404s). Read-only. Returns {dataActionId, name, inputSchema,
    outputSchema}; a missing schema file is {}."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=30.0) as http:
        return await _run_get_data_action_schema(cfg, http, action_id=dataActionId)


async def list_resources(
    resourceType: str,
    name: str | None = None,
    pageSize: int = 25,
    fetchAll: bool = False,
) -> dict:
    """List resources of one type. Read-only. resourceType is one of:
    ava / data_action / knowledge_base / knowledge_setting / knowledge_source. `name` filters
    (substring for ava/data_action/knowledge_base, exact for sources); pageSize is clamped to
    1..100; fetchAll walks every page (otherwise the first page is returned with truncated=true when
    more exist). Returns {resourceType, count, truncated, items:[{id, name, attributes}]}."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=30.0) as http:
        return await _run_list_resources(
            cfg,
            http,
            resource_type=resourceType,
            name=name,
            page_size=pageSize,
            fetch_all=fetchAll,
        )


# --- Architect flows and call routes -----------------------------------------------------------


async def _run_list_flows(
    cfg: Config,
    http: httpx.AsyncClient,
    *,
    name: str | None = None,
    flow_type: str | None = None,
    page_size: int = 25,
    fetch_all: bool = False,
) -> dict:
    api = LiveFlowApi(client=_build_client(cfg, http))
    return await run_list_flows(
        api, name=name, flow_type=flow_type, page_size=page_size, fetch_all=fetch_all
    )


async def list_flows(
    name: str | None = None, flowType: str | None = None, pageSize: int = 25, fetchAll: bool = False
) -> dict:
    """List Architect flows. Read-only. `name` is a substring filter; flowType is an API flow type
    (inboundcall, bot, digitalbot, workflow, inboundchat, ...). Returns {count, total, truncated,
    items:[{id, name, type, division, publishedVersion, lockedBy, ...}]}."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=60.0) as http:
        return await _run_list_flows(
            cfg, http, name=name, flow_type=flowType, page_size=pageSize, fetch_all=fetchAll
        )


async def _run_list_bot_flows(
    cfg: Config, http: httpx.AsyncClient, *, name: str | None = None
) -> dict:
    api = LiveFlowApi(client=_build_client(cfg, http))
    return await run_list_bot_flows(api, name=name)


async def list_bot_flows(name: str | None = None) -> dict:
    """The org's bot flows (Architect flow types bot and digitalbot), the flows that can call
    an AVA. Read-only. `name` is a substring filter. Returns {flows: [{id, name, type,
    publishedVersion}], truncated}: publishedVersion is None for a flow never published;
    truncated is true when the org holds more bot flows than were read."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=60.0) as http:
        return await _run_list_bot_flows(cfg, http, name=name)


async def _run_list_call_routes(
    cfg: Config, http: httpx.AsyncClient, *, number: str | None = None, flow_id: str | None = None
) -> dict:
    api = LiveCallRouteApi(client=_build_client(cfg, http))
    return await run_list_call_routes(api, number=number, flow_id=flow_id)


async def list_call_routes(number: str | None = None, flowId: str | None = None) -> dict:
    """Every call route of the org: which numbers point at which flow. Read-only, in any org the
    credentials reach. `number` keeps the route that holds that number; `flowId` the routes
    that open that flow. Returns {routes: [{id, name, numbers, division, flows: {open, closed,
    holiday} (each {id, name} or null), harness}], count, numbers}: `harness` is true for a
    route whose description carries the [ava-harness] marker (a tool made it, not a person);
    `numbers` counts the numbers on the routes listed."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=60.0) as http:
        return await _run_list_call_routes(cfg, http, number=number, flow_id=flowId)


async def _run_list_speech(
    cfg: Config, http: httpx.AsyncClient, *, tts_engine: str | None = None
) -> dict:
    api = LiveSpeechApi(client=_build_client(cfg, http))
    return await run_list_speech(api, tts_engine=tts_engine)


async def list_speech(ttsEngine: str | None = None) -> dict:
    """The org's speech engines: what a flow can speak with and hear callers with. Read-only.
    Returns {ttsEngines: [{name, isDefault}], sttEngines: [{name, replacedBy}], voices}:
    replacedBy names the engine Genesys replaced a retired one with; `voices` is the voices of
    the text-to-speech engine named `ttsEngine` (any case), each {name, displayName, language,
    gender, isDefault}, or null when none is named or the org has no engine by that name."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=60.0) as http:
        return await _run_list_speech(cfg, http, tts_engine=ttsEngine)


# --- what Genesys recorded: executions, limits, calls ------------------------------------------


async def _run_get_flow_execution(
    cfg: Config, http: httpx.AsyncClient, *, instance_id: str, wait_seconds: float = 0
) -> dict:
    api = LiveObservabilityApi(client=_build_client(cfg, http), http=http)
    return await run_get_flow_execution(api, instance_id=instance_id, wait_seconds=wait_seconds)


async def get_flow_execution(instanceId: str, waitSeconds: int = 0) -> dict:
    """A flow execution's history, read-only: the data Architect's replay is built from (each
    step the flow ran; for an AVA call action, the AVA's turns with what was heard and said, each
    tool's input, output and times, and how it ended). A text session's id is its bot flow
    execution's id. waitSeconds (at most 60) waits for an execution that has not landed yet.
    Returns {instanceId, found, jobState, flows: [{flowType, flowVersion, logLevel, isTruncated,
    execution}]}. It holds what callers said: keep it out of the repo."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=60.0) as http:
        return await _run_get_flow_execution(
            cfg, http, instance_id=instanceId, wait_seconds=min(max(waitSeconds, 0), 60)
        )


async def _run_get_execution_settings(
    cfg: Config, http: httpx.AsyncClient, *, flow_ids: list[str]
) -> dict:
    api = LiveObservabilityApi(client=_build_client(cfg, http))
    return await run_get_execution_settings(api, flow_ids=flow_ids)


async def get_execution_settings(flowIds: list[str] | None = None) -> dict:
    """Whether Architect records execution data in this org, its default log level, and each
    given flow's own level (None: the default applies). Read-only. Returns {enabled,
    defaultLevel, flows}."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=30.0) as http:
        return await _run_get_execution_settings(cfg, http, flow_ids=flowIds or [])


async def _run_get_limits(cfg: Config, http: httpx.AsyncClient, *, names: list[str]) -> dict:
    api = LiveObservabilityApi(client=_build_client(cfg, http))
    return await run_get_limits(api, names=names)


async def get_limits(limits: list[str]) -> dict:
    """The org's limits, read-only: each named "<namespace>/<key>" (for example
    agentic.virtual.agents/session.turn.requests.per.minute), as the org has it and as Genesys
    ships it. Returns {limits: [{namespace, key, value, default}]}; value and default are None
    for a key the namespace does not list."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=30.0) as http:
        return await _run_get_limits(cfg, http, names=limits)


async def _run_get_ava_turn_peak(cfg: Config, http: httpx.AsyncClient) -> dict:
    api = LiveObservabilityApi(client=_build_client(cfg, http))
    return await run_get_ava_turn_peak(api)


async def get_ava_turn_peak() -> dict:
    """The org's busiest minute of AVA turns in the last 7 days, read-only, from the AVA
    aggregates (preview and live turns together): the busiest day, then its busiest minute.
    Returns {interval, busiestDay: {interval, turns}, busiestMinute: {interval, turns}}, each None
    when no AVA took a turn."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=30.0) as http:
        return await _run_get_ava_turn_peak(cfg, http)


async def _run_list_bot_flow_calls(
    cfg: Config, http: httpx.AsyncClient, *, bot_flow_id: str, since: str, until: str
) -> dict:
    api = LiveObservabilityApi(client=_build_client(cfg, http))
    return await run_list_bot_flow_calls(api, bot_flow_id=bot_flow_id, since=since, until=until)


async def list_bot_flow_calls(botFlowId: str, since: str, until: str) -> dict:
    """A bot flow's calls between two ISO times, read-only: each session with its reporting turns,
    numbers and ids only (each turn's time from the caller's words recognized to the answer sent,
    whether the caller spoke, the AVA and version that answered, each tool's status and latency).
    No caller's or AVA's words and no error text leave this tool. A text session (one played to
    the flow with no phone call) has no conversationId. Returns {botFlowId, interval, truncated,
    unmatchedTurns, calls}."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=30.0) as http:
        return await _run_list_bot_flow_calls(
            cfg, http, bot_flow_id=botFlowId, since=since, until=until
        )


async def _run_get_ava_window_metrics(
    cfg: Config, http: httpx.AsyncClient, *, agent_ids: list[str], since: str, until: str
) -> dict:
    api = LiveObservabilityApi(client=_build_client(cfg, http))
    return await run_get_ava_window_metrics(api, agent_ids=agent_ids, since=since, until=until)


async def get_ava_window_metrics(agentIds: list[str], since: str, until: str) -> dict:
    """The AVA aggregates for these AVAs between two ISO times, read-only, by session: how each
    ended (Exit or Disconnect, with the reason: Escalation, Error, TriggeredByUser, Guardrails)
    and its guardrail categories. Returns {interval, sessions: {sessionId: {turns, exits,
    guardrails}}}."""
    cfg = load_config()
    async with httpx.AsyncClient(timeout=30.0) as http:
        return await _run_get_ava_window_metrics(
            cfg, http, agent_ids=agentIds, since=since, until=until
        )


async def get_genesys_status(region: str) -> dict:
    """Genesys's public status page for the AVAs in a region (its AWS region, us-east-1), read
    with no credentials: {region, component, status, incident}, or {region, unread} with why."""
    async with httpx.AsyncClient(timeout=STATUS_TIMEOUT_SECONDS) as http:
        return await run_get_genesys_status(http, region=region)
