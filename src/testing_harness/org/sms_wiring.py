"""The SMS test's org tools as their caller names them: Open Messaging (list, create, route,
send, read, end, delete an integration and its conversations) and the Architect flows an SMS
test reads, publishes and deletes. Unlike wiring.py's tools, several of these write: each write
is refused unless confirmed, and runs only on an object whose name carries SMS_PREFIX
(sms_names.py). Which org they run in (a test org, never a production one) is the command's
check, made before any of them is called.

As in wiring.py, each tool reads its configuration from the environment, builds its own httpx
client and API seam, runs and closes the client; the `_run_*` functions take the configuration
and the client, so tests drive the same wiring with httpx.MockTransport and no network.
`dispatch.SMS_TOOLS` lists the public functions of this module by name."""

from __future__ import annotations

import httpx

from testing_harness.org.config import Config, load_config
from testing_harness.org.genesys.flow_writes import LiveFlowWriteApi
from testing_harness.org.genesys.open_messaging import LiveOpenMessagingApi
from testing_harness.org.tools import flow_writes as fw
from testing_harness.org.tools import open_messaging as om
from testing_harness.org.wiring import _build_client

_TIMEOUT = 60.0


def _messaging(cfg: Config, http: httpx.AsyncClient) -> LiveOpenMessagingApi:
    return LiveOpenMessagingApi(client=_build_client(cfg, http))


def _flows(cfg: Config, http: httpx.AsyncClient) -> LiveFlowWriteApi:
    return LiveFlowWriteApi(client=_build_client(cfg, http))


async def _run_open_messaging(cfg: Config, http: httpx.AsyncClient, op: str, **kw) -> dict:
    api = _messaging(cfg, http)
    runs = {
        "list": om.run_list_open_messaging_integrations,
        "create": om.run_create_open_messaging_integration,
        "route": om.run_route_message_recipient,
        "delete": om.run_delete_open_messaging_integration,
        "send": om.run_send_open_message,
        "conversation": om.run_get_message_conversation,
        "end": om.run_end_message_conversation,
    }
    return await runs[op](api, **kw)


async def _open_messaging(op: str, **kw) -> dict:
    cfg = load_config()
    async with httpx.AsyncClient(timeout=_TIMEOUT) as http:
        return await _run_open_messaging(cfg, http, op, **kw)


async def _run_flow(cfg: Config, http: httpx.AsyncClient, op: str, **kw) -> dict:
    api = _flows(cfg, http)
    if op == "get":
        return await fw.run_get_flow(api, **kw)
    if op == "configuration":
        return await fw.run_get_flow_configuration(api, **kw)
    if op == "create":
        return await fw.run_create_flow(api, division=cfg.flow_division, **kw)
    if op == "delete":
        return await fw.run_delete_flow(api, **kw)
    raise ValueError(op)


async def _flow(op: str, **kw) -> dict:
    cfg = load_config()
    async with httpx.AsyncClient(timeout=_TIMEOUT) as http:
        return await _run_flow(cfg, http, op, **kw)


async def list_open_messaging_integrations() -> dict:
    """The org's Open Messaging integrations, read-only: each one's status, whether its creation
    completed, the inbound message flow its recipient routes to, and whether an SMS test made it
    (SMS_PREFIX on its name). No webhook or secret is listed. Returns {integrations: [{id, name,
    status, createStatus, recipientFlow ({id, name} or null), smsTestMade}], count}."""
    return await _open_messaging("list")


async def create_open_messaging_integration(name: str, confirm: bool = False) -> dict:
    """An Open Messaging integration for an SMS test: a text entry point with no carrier and no
    number. Its webhook is a reserved example.com address (replies are read by polling); its
    signature secret is made for it and never returned or kept. Needs confirm=true, SMS_PREFIX on
    the name and no integration of that name. Returns {created, id, name, status, createStatus,
    recipientId, note}."""
    return await _open_messaging("create", name=name, confirm=confirm)


async def route_message_recipient(
    integrationId: str, flowId: str | None, confirm: bool = False
) -> dict:
    """Point the recipient of an integration an SMS test made at a published inbound message
    flow (flowId null takes its flow off). The recipient is put back whole with only its flow
    changed; the flow is read, never changed. Needs confirm=true. Returns {routed, recipientId,
    integrationId, flow ({id, name} or null)}."""
    return await _open_messaging(
        "route", integration_id=integrationId, flow_id=flowId, confirm=confirm
    )


async def delete_open_messaging_integration(
    integrationId: str, confirmName: str, confirm: bool = False
) -> dict:
    """Delete an integration an SMS test made, by its id, after taking the flow off its
    recipient. Needs confirm=true and confirmName equal to its live name, which carries
    SMS_PREFIX. One already gone answers {deleted: false, gone: true}. Returns {deleted, gone,
    unrouted, integrationId, name}."""
    return await _open_messaging(
        "delete", integration_id=integrationId, confirm_name=confirmName, confirm=confirm
    )


async def send_open_message(integrationId: str, customerId: str, text: str) -> dict:
    """Send one customer text into an integration an SMS test made, as the customer customerId
    (a new id starts a new conversation): the flow it routes to runs, and with it the AVA.
    Returns {messageId, conversationId, sentAt, integrationId, note}: conversationId is null,
    with a note, when it could not be found yet; the text was sent, so do not send it again."""
    return await _open_messaging(
        "send", integration_id=integrationId, customer_id=customerId, text=text
    )


async def get_message_conversation(conversationId: str) -> dict:
    """A messaging conversation's texts in time order and each participant's state, read-only.
    Returns {conversationId, ended, participants: [{purpose, state}], messages: [{id, direction
    (inbound or outbound), text, at, status}]}."""
    return await _open_messaging("conversation", conversation_id=conversationId)


async def end_message_conversation(
    integrationId: str, conversationId: str, confirm: bool = False
) -> dict:
    """End a conversation an SMS test started through its integration: every participant
    disconnected. One already ended answers {ended: true, already: true} with nothing sent.
    Needs confirm=true. Returns {ended, already, conversationId, integrationId}."""
    return await _open_messaging(
        "end", integration_id=integrationId, conversation_id=conversationId, confirm=confirm
    )


async def get_flow(flowId: str) -> dict:
    """One Architect flow, read-only: {id, name, type, description, division, publishedVersion,
    checkedInVersion, lockedBy, active}."""
    return await _flow("get", flow_id=flowId)


async def get_flow_configuration(flowId: str, version: str | None = None) -> dict:
    """A flow's JSON configuration, read-only: the latest, or one version (e.g. "3.0"). Returns
    {id, version, configuration}."""
    return await _flow("configuration", flow_id=flowId, version=version)


async def create_flow(yaml: str) -> dict:
    """Publish an Architect flow from Archy YAML (the jobs API; no archy binary), in the
    credentials file's flow division when the YAML names none. Its name must carry SMS_PREFIX
    and be free in the org for its type. Returns {created, jobId, id, name, type, ...}."""
    return await _flow("create", yaml_text=yaml)


async def delete_flow(flowId: str, confirmName: str) -> dict:
    """Delete an Architect flow an SMS test made: its live name carries SMS_PREFIX and equals
    confirmName. One already gone answers {deleted: true, gone: true}. Returns {deleted, gone,
    id, name}."""
    return await _flow("delete", flow_id=flowId, confirm_name=confirmName)
