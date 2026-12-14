"""Open Messaging for an SMS test: the test texts an AVA through a real inbound message flow with
no carrier and no number (genesys/open_messaging.py has the endpoints).

An integration has no description, so its name is its mark: every write here runs only on an
integration whose name carries SMS_PREFIX (sms_names.py), and refuses before anything is sent
otherwise. Its webhook is https://example.com/testing-harness-sms-uat, a reserved domain that
never acts on what it gets: the replies are read by polling, so nothing needs the webhook. Its
signature secret is made for each integration and never returned, logged or kept.

A write needs confirm=true. The route may name a customer's own published inbound message flow:
routing reads that flow and never changes it. Which org these run in (a test org, never a
production one) is the command's check, made before any of them is called."""

from __future__ import annotations

import asyncio
import re
import secrets
import uuid
from datetime import UTC, datetime

import httpx

from testing_harness.org.genesys.client import GenesysApiError
from testing_harness.org.genesys.open_messaging import OpenMessagingApi
from testing_harness.org.sms_names import SMS_PREFIX, is_sms_named

WEBHOOK_URL = "https://example.com/testing-harness-sms-uat"
_SECRET_KEY = "outboundNotificationWebhookSignatureSecretToken"
_SECRET_BYTES = 24
_PAGE = 100
_INITIATED = "Initiated"
_CREATE_READS = 10  # reads of a new integration before it is reported as still Initiated
_DETAIL_READS = 6  # reads of a sent message's details before its conversation is given up on
_BULK = 100  # message ids per bulk read
_CUSTOMER_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MAX_TEXT = 2000
_OWNER_READS = 10  # message details read, at most, to find one the customer sent
_GONE = (404, 410)
_DISCONNECTED = "disconnected"
# What a call can fail with: an answer that is not 2xx, or no answer at all (a timeout, a drop).
_FAILED = (GenesysApiError, httpx.HTTPError)


class SmsBlocked(ValueError):
    """An SMS write refused before anything was sent, with why."""


def _why(exc: Exception) -> str:
    """The error as text; a timeout has none of its own, so its kind."""
    return str(exc) or type(exc).__name__


def _flow_ref(flow: dict | None) -> dict | None:
    return {"id": flow.get("id"), "name": flow.get("name")} if flow and flow.get("id") else None


def _name_problem(name: str | None, what: str) -> str | None:
    if not name:
        return f"{what} is empty"
    if not is_sms_named(name):
        return f"{what} {name!r} lacks the SMS test's prefix ({SMS_PREFIX!r})"
    return None


async def _pages(call, params: dict) -> list[dict]:
    items: list[dict] = []
    page = 1
    while True:
        body = await call({**params, "pageSize": _PAGE, "pageNumber": page})
        items += body.get("entities") or []
        if page >= int(body.get("pageCount") or 1):
            return items
        page += 1


async def _recipient_flow(api: OpenMessagingApi, integration_id: str, routes: dict) -> dict | None:
    """The flow an integration's recipient names: from the recipient listing, or read on its own
    when the listing does not hold it (None when it has none, or no recipient)."""
    if integration_id in routes:
        return _flow_ref(routes[integration_id].get("flow"))
    try:
        return _flow_ref((await api.get_recipient(integration_id)).get("flow"))
    except GenesysApiError as exc:
        if exc.status in _GONE:
            return None
        raise


async def run_list_open_messaging_integrations(api: OpenMessagingApi) -> dict:
    """Read-only. Every Open Messaging integration in the org: its status, whether its creation
    completed, the inbound message flow its recipient routes to, and whether an SMS test made it
    (`smsTestMade`: SMS_PREFIX on its name). No webhook and no secret is listed."""
    integrations = await _pages(api.list_integrations, {})
    routes = {r.get("id"): r for r in await _pages(api.list_recipients, {"messengerType": "open"})}
    found = []
    for item in integrations:
        found.append(
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "status": item.get("status"),
                "createStatus": item.get("createStatus"),
                "recipientFlow": await _recipient_flow(api, item.get("id"), routes),
                "smsTestMade": is_sms_named(item.get("name")),
            }
        )
    return {"integrations": found, "count": len(found)}


def _scrub(text: str, secret: str) -> str:
    return text.replace(secret, "<secret>")


async def _create_problems(api: OpenMessagingApi, name: str) -> list[str]:
    problems = [p for p in (_name_problem(name, "integration name"),) if p]
    if name:
        want = name.casefold()
        listed = await _pages(api.list_integrations, {})
        clash = next((i for i in listed if (i.get("name") or "").casefold() == want), None)
        if clash:
            problems.append(f"an integration named {name!r} already exists ({clash.get('id')})")
    return problems


async def run_create_open_messaging_integration(
    api: OpenMessagingApi, *, name: str, confirm: bool = False, poll_seconds: float = 1.0
) -> dict:
    """An Open Messaging integration named `name`, its webhook the reserved example URL and its
    signature secret made here and dropped, read until its creation is no longer Initiated."""
    if not confirm:
        raise ValueError(
            "create_open_messaging_integration makes a text entry point in the org: "
            "call again with confirm=true"
        )
    problems = await _create_problems(api, name)
    if problems:
        raise SmsBlocked("; ".join(problems) + "; nothing created")

    secret = secrets.token_urlsafe(_SECRET_BYTES)
    body = {"name": name, "outboundNotificationWebhookUrl": WEBHOOK_URL, _SECRET_KEY: secret}
    try:
        created = await api.create_integration(body)
    except GenesysApiError as exc:
        # Not chained: an error that quoted the body would carry the secret on.
        raise RuntimeError(f"nothing was created: {_scrub(_why(exc), secret)}") from None
    except httpx.HTTPError as exc:
        raise RuntimeError(
            f"the org did not answer ({_why(exc)}): look for {name!r} with "
            "list_open_messaging_integrations"
        ) from None
    return await _settled(api, created, name, poll_seconds)


async def _settled(api: OpenMessagingApi, created: dict, name: str, poll_seconds: float) -> dict:
    """The new integration once its creation is no longer Initiated (or reads ran out)."""
    integration_id = created.get("id")
    status, create_status = created.get("status"), created.get("createStatus")
    error = created.get("createError")
    recipient_id = (created.get("recipient") or {}).get("id") or integration_id
    for _ in range(_CREATE_READS):
        if create_status != _INITIATED:
            break
        await asyncio.sleep(poll_seconds)
        try:
            live = await api.get_integration(integration_id)
        except _FAILED:
            break  # it exists: report it, with the note below
        status, create_status = live.get("status"), live.get("createStatus")
        error = live.get("createError")
    out = {
        "created": True,
        "id": integration_id,
        "name": name,
        "status": status,
        "createStatus": create_status,
        "recipientId": recipient_id,
    }
    if create_status == "Error":
        why = (error or {}).get("message") if isinstance(error, dict) else error
        out["note"] = (
            f"its creation failed ({why or 'no reason given'}): delete it with "
            "delete_open_messaging_integration"
        )
    elif create_status != "Completed":
        out["note"] = (
            f"its creation reads {create_status}: read it again with "
            "list_open_messaging_integrations before routing it"
        )
    return out


async def _ours(api: OpenMessagingApi, integration_id: str, problems: list[str]) -> dict | None:
    """The integration, read live; a problem is added when it is gone or not an SMS test's."""
    try:
        integration = await api.get_integration(integration_id)
    except GenesysApiError as exc:
        if exc.status not in _GONE:
            raise
        problems.append(f"there is no integration {integration_id}")
        return None
    named = _name_problem(integration.get("name"), "integration")
    if named:
        problems.append(f"{named}: not one an SMS test made")
    return integration


async def _flow_problems(api: OpenMessagingApi, flow_id: str, problems: list[str]) -> dict | None:
    """The flow a route names, read; a problem is added unless it is a published inbound message
    flow. It is never changed."""
    try:
        flow = await api.get_flow(flow_id)
    except GenesysApiError as exc:
        if exc.status not in _GONE:
            raise
        problems.append(f"flow {flow_id!r} could not be read ({exc.status})")
        return None
    if str(flow.get("type")).upper() != "INBOUNDSHORTMESSAGE":
        problems.append(
            f"flow {flow.get('name')!r} is {flow.get('type')}, not an inbound message flow"
        )
    if not flow.get("publishedVersion"):
        problems.append(f"flow {flow.get('name')!r} has no published version")
    return flow


async def run_route_message_recipient(
    api: OpenMessagingApi, *, integration_id: str, flow_id: str | None, confirm: bool = False
) -> dict:
    """Point the recipient of an integration an SMS test made at a published inbound message flow
    (`flow_id`), or take its flow off (`flow_id` None). The recipient is read and put back whole,
    with only its flow changed. The flow is read, never changed: it may be the customer's own."""
    if not confirm:
        raise ValueError(
            "route_message_recipient decides which flow answers the integration's texts: "
            "call again with confirm=true"
        )
    problems: list[str] = []
    integration = await _ours(api, integration_id, problems)
    flow = await _flow_problems(api, flow_id, problems) if flow_id is not None else None
    if problems:
        raise SmsBlocked("; ".join(problems) + "; nothing routed")

    recipient_id = (integration.get("recipient") or {}).get("id") or integration_id
    recipient = await api.get_recipient(recipient_id)
    body = {k: v for k, v in recipient.items() if k != "flow"}
    if flow_id is not None:
        body["flow"] = {"id": flow_id}
    answer = await api.put_recipient(recipient_id, body)
    routed = None
    if flow_id is not None:
        said = _flow_ref(answer.get("flow")) or {"id": flow_id}
        routed = {"id": said["id"], "name": said.get("name") or (flow or {}).get("name")}
    return {
        "routed": True,
        "recipientId": recipient_id,
        "integrationId": integration_id,
        "flow": routed,
    }


async def _unroute(api: OpenMessagingApi, recipient_id: str) -> bool:
    """Take the flow off a recipient; True when it had one. A recipient that is gone has none."""
    try:
        recipient = await api.get_recipient(recipient_id)
    except GenesysApiError as exc:
        if exc.status in _GONE:
            return False
        raise
    if not recipient.get("flow"):
        return False
    await api.put_recipient(recipient_id, {k: v for k, v in recipient.items() if k != "flow"})
    return True


async def run_delete_open_messaging_integration(
    api: OpenMessagingApi, *, integration_id: str, confirm_name: str, confirm: bool = False
) -> dict:
    """Delete an integration an SMS test made, by its id, after taking the flow off its recipient
    (the org refuses to delete an integration whose recipient names a flow). An integration that
    is already gone is reported gone, with nothing sent."""
    if not confirm:
        raise ValueError(
            "delete_open_messaging_integration removes a text entry point: "
            "call again with confirm=true"
        )
    try:
        integration = await api.get_integration(integration_id)
    except GenesysApiError as exc:
        if exc.status not in _GONE:
            raise
        return {"deleted": False, "gone": True, "unrouted": False, "integrationId": integration_id}
    live = integration.get("name") or ""
    problems = [p for p in (_name_problem(live, "integration name"),) if p]
    if not live or confirm_name != live:
        problems.append(f"confirmName {confirm_name!r} != live name {live!r}")
    if problems:
        raise SmsBlocked("; ".join(problems) + "; nothing deleted")

    recipient_id = (integration.get("recipient") or {}).get("id") or integration_id
    unrouted = await _unroute(api, recipient_id)
    out = {"integrationId": integration_id, "name": live}
    try:
        await api.delete_integration(integration_id)
    except GenesysApiError as exc:
        if exc.status not in _GONE:
            said = "its flow was taken off its recipient first; " if unrouted else ""
            raise RuntimeError(f"{said}the integration was not deleted: {exc}") from exc
        return {"deleted": False, "gone": True, "unrouted": unrouted, **out}
    return {"deleted": True, "gone": False, "unrouted": unrouted, **out}


def _now() -> str:
    """The time as Open Messaging takes it: ISO 8601 in UTC, to the millisecond, with a Z."""
    now = datetime.now(UTC)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _text_problems(customer_id: str, text: str) -> list[str]:
    problems = []
    if not isinstance(customer_id, str) or not _CUSTOMER_ID.fullmatch(customer_id):
        problems.append(f"customerId {customer_id!r} must be 1 to 64 letters, digits, - or _")
    if not isinstance(text, str) or not text.strip():
        problems.append("text is empty")
    elif len(text) > _MAX_TEXT:
        problems.append(f"text is {len(text)} characters: at most {_MAX_TEXT}")
    return problems


async def _conversation_of(api: OpenMessagingApi, message_id: str, poll_seconds: float):
    for attempt in range(_DETAIL_READS):
        if attempt:
            await asyncio.sleep(poll_seconds)
        try:
            found = (await api.get_message_details(message_id)).get("conversationId")
        except _FAILED:
            continue  # not there yet, or a bad moment: read again
        if found:
            return found
    return None


def _inbound(customer_id: str, text: str, sent_at: str) -> dict:
    return {
        "channel": {
            "messageId": str(uuid.uuid4()),
            "from": {
                "nickname": customer_id,
                "id": customer_id,
                "idType": "Opaque",
                "firstName": "SMS",
                "lastName": "UAT",
            },
            "time": sent_at,
        },
        "text": text,
    }


async def run_send_open_message(
    api: OpenMessagingApi,
    *,
    integration_id: str,
    customer_id: str,
    text: str,
    poll_seconds: float = 0.5,
) -> dict:
    """One customer text into an integration an SMS test made, as the customer `customer_id` (a
    new id starts a new conversation), and the conversation it landed in. The flow the
    integration routes to runs, and with it the AVA."""
    problems = _text_problems(customer_id, text)
    if problems:
        raise SmsBlocked("; ".join(problems) + "; nothing sent")
    await _ours(api, integration_id, problems)
    if problems:
        raise SmsBlocked("; ".join(problems) + "; nothing sent")

    sent_at = _now()
    sent = await api.send_inbound_message(integration_id, _inbound(customer_id, text, sent_at))
    message_id = sent.get("id")
    conversation_id = await _conversation_of(api, message_id, poll_seconds) if message_id else None
    out = {
        "messageId": message_id,
        "conversationId": conversation_id,
        "sentAt": sent_at,
        "integrationId": integration_id,
    }
    if conversation_id is None:
        out["note"] = (
            "the text was sent but its conversation could not be found yet: do not send it "
            "again; read the message's details later, or find the conversation by its customer id"
        )
    return out


def _text(entity: dict) -> str | None:
    """A bulk read's message text. An open message carries it in `normalizedMessage.text`, with
    no `textBody` (seen live in both directions); `textBody` is read when it is the only one."""
    normalized = entity.get("normalizedMessage")
    if isinstance(normalized, dict) and isinstance(normalized.get("text"), str):
        return normalized["text"]
    return entity.get("textBody")


def _message_ids(conversation: dict) -> list[str]:
    """Every message id the participants list, each once, in the order first seen."""
    seen: dict[str, None] = {}
    for participant in conversation.get("participants") or []:
        for message in participant.get("messages") or []:
            mid = message.get("messageId") or message.get("id")
            if mid:
                seen.setdefault(mid, None)
    return list(seen)


def _at(message: dict) -> tuple:
    stamp = message.get("at")
    try:
        return (0, datetime.fromisoformat(str(stamp).replace("Z", "+00:00")))
    except ValueError:
        return (1, str(stamp))


async def _entities(api: OpenMessagingApi, conversation_id: str, ids: list[str]) -> list[dict]:
    entities: list[dict] = []
    for start in range(0, len(ids), _BULK):
        reply = await api.get_messages_bulk(conversation_id, ids[start : start + _BULK])
        if isinstance(reply, dict):
            entities += reply.get("entities") or []
        else:
            entities += reply or []
    return entities


async def run_get_message_conversation(api: OpenMessagingApi, *, conversation_id: str) -> dict:
    """Read-only. A messaging conversation's texts in time order, each with its direction and
    status, and each participant's purpose and state; `ended` when every participant is
    disconnected. A reply's status reads delivery-failed when the webhook refused it, which is
    how an SMS test's integration works: the text was still said and is listed."""
    conversation = await api.get_conversation(conversation_id)
    participants = [
        {"purpose": p.get("purpose"), "state": p.get("state")}
        for p in conversation.get("participants") or []
    ]
    entities = await _entities(api, conversation_id, _message_ids(conversation))
    messages = sorted(
        (
            {
                "id": e.get("id"),
                "direction": str(e.get("direction") or "").lower(),
                "text": _text(e),
                "at": e.get("timestamp"),
                "status": e.get("status"),
            }
            for e in entities
        ),
        key=_at,
    )
    return {
        "conversationId": conversation_id,
        "ended": bool(participants)
        and all(str(p["state"]).lower() == _DISCONNECTED for p in participants),
        "participants": participants,
        "messages": messages,
    }


def _states(conversation: dict) -> list[str]:
    return [str(p.get("state")).lower() for p in conversation.get("participants") or []]


def _integration_ids(details: dict) -> set[str]:
    """Every place a message's details may name the integration it came in through: the
    normalized message's channel (its `to`), the channel, and `toAddress`."""
    found: set[str] = set()
    for holder in (details.get("normalizedMessage"), details):
        channel = holder.get("channel") if isinstance(holder, dict) else None
        if isinstance(channel, dict):
            to = channel.get("to")
            if isinstance(to, dict) and to.get("id"):
                found.add(str(to["id"]))
    if details.get("toAddress"):
        found.add(str(details["toAddress"]))
    return found


async def _came_through(api: OpenMessagingApi, conversation: dict) -> set[str] | None:
    """The integration ids the first inbound text of the conversation's customer names (read
    from that message's details), or None when no inbound text naming one could be read."""
    customer = [p for p in conversation.get("participants") or [] if p.get("purpose") == "customer"]
    ids = _message_ids({"participants": customer or conversation.get("participants") or []})
    for message_id in ids[:_OWNER_READS]:
        try:
            details = await api.get_message_details(message_id)
        except _FAILED:
            continue
        if str(details.get("direction") or "").lower() != "inbound":
            continue
        named = _integration_ids(details)
        if named:
            return named
    return None


async def _conversation(api: OpenMessagingApi, conversation_id: str) -> dict:
    try:
        return await api.get_conversation(conversation_id)
    except GenesysApiError as exc:
        if exc.status not in _GONE:
            raise
        raise SmsBlocked(f"there is no conversation {conversation_id}; nothing ended") from exc


async def run_end_message_conversation(
    api: OpenMessagingApi, *, integration_id: str, conversation_id: str, confirm: bool = False
) -> dict:
    """Disconnect every participant of a conversation that came in through an integration an SMS
    test made, so the flow and the bot flow session behind it end. The conversation is read
    first: one already ended is reported so, with nothing sent. The integration is proven by the
    details of one of the customer's own texts, never assumed."""
    if not confirm:
        raise ValueError(
            "end_message_conversation disconnects a conversation in the org: "
            "call again with confirm=true"
        )
    problems: list[str] = []
    await _ours(api, integration_id, problems)
    if problems:
        raise SmsBlocked("; ".join(problems) + "; nothing ended")
    conversation = await _conversation(api, conversation_id)
    out = {"conversationId": conversation_id, "integrationId": integration_id}
    states = _states(conversation)
    if states and all(state == _DISCONNECTED for state in states):
        return {"ended": True, "already": True, **out}
    named = await _came_through(api, conversation)
    if named is None:
        raise SmsBlocked(
            f"conversation {conversation_id} could not be shown to be integration "
            f"{integration_id}'s (no text of its customer named the integration); nothing ended"
        )
    if integration_id not in named:
        raise SmsBlocked(
            f"conversation {conversation_id} came in through another integration "
            f"({', '.join(sorted(named))}); nothing ended"
        )
    await api.patch_conversation(conversation_id, {"state": _DISCONNECTED})
    return {"ended": True, "already": False, **out}
