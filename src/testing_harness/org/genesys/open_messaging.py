"""OpenMessagingApi: Open Messaging, the text entry point of an SMS test, as a Protocol seam plus
a live HTTP-backed implementation. Unlike the rest of this package it writes: an SMS test makes
its own integration, routes it, texts through it and ends its conversations
(tools/open_messaging.py guards each write).

Endpoints:
  GET    /api/v2/conversations/messaging/integrations/open                   the integrations
  GET    /api/v2/conversations/messaging/integrations/open/{id}
  POST   /api/v2/conversations/messaging/integrations/open {name, webhook}   an integration
  DELETE /api/v2/conversations/messaging/integrations/open/{id}
  GET    /api/v2/routing/message/recipients?messengerType=open               their recipients
  GET    /api/v2/routing/message/recipients/{id}                             (the integration's id)
  PUT    /api/v2/routing/message/recipients/{id} {..., flow: {id}}           its route to a flow
  GET    /api/v2/flows/{id}                                                  the flow routed to
  POST   /api/v2/conversations/messages/{integrationId}/inbound/open/message  a customer's text
  GET    /api/v2/conversations/messages/{messageId}/details                  its conversationId
  GET    /api/v2/conversations/messages/{conversationId}                     the participants
  POST   /api/v2/conversations/messages/{conversationId}/messages/bulk [ids] their texts
  PATCH  /api/v2/conversations/messages/{conversationId} {state: disconnected} its end
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from testing_harness.org.genesys.client import GenesysClient
from testing_harness.org.genesys.ids import path_id, path_segment

OPEN = "/api/v2/conversations/messaging/integrations/open"
RECIPIENTS = "/api/v2/routing/message/recipients"
MESSAGES = "/api/v2/conversations/messages"


class OpenMessagingApi(Protocol):
    async def get_flow(self, flow_id: str) -> dict: ...
    async def list_integrations(self, params: dict) -> dict: ...
    async def get_integration(self, integration_id: str) -> dict: ...
    async def create_integration(self, body: dict) -> dict: ...
    async def delete_integration(self, integration_id: str) -> dict: ...
    async def list_recipients(self, params: dict) -> dict: ...
    async def get_recipient(self, recipient_id: str) -> dict: ...
    async def put_recipient(self, recipient_id: str, body: dict) -> dict: ...
    async def send_inbound_message(self, integration_id: str, body: dict) -> dict: ...
    async def get_message_details(self, message_id: str) -> dict: ...
    async def get_conversation(self, conversation_id: str) -> dict: ...
    async def get_messages_bulk(self, conversation_id: str, message_ids: list[str]) -> object: ...
    async def patch_conversation(self, conversation_id: str, body: dict) -> dict: ...


@dataclass
class LiveOpenMessagingApi:
    client: GenesysClient

    async def get_flow(self, flow_id: str) -> dict:
        return await self.client.request("GET", f"/api/v2/flows/{path_id(flow_id, 'flow id')}")

    async def list_integrations(self, params: dict) -> dict:
        return await self.client.request("GET", OPEN, params=params)

    async def get_integration(self, integration_id: str) -> dict:
        return await self.client.request(
            "GET", f"{OPEN}/{path_id(integration_id, 'integration id')}"
        )

    async def create_integration(self, body: dict) -> dict:
        return await self.client.request("POST", OPEN, json=body)

    async def delete_integration(self, integration_id: str) -> dict:
        return await self.client.request(
            "DELETE", f"{OPEN}/{path_id(integration_id, 'integration id')}"
        )

    async def list_recipients(self, params: dict) -> dict:
        return await self.client.request("GET", RECIPIENTS, params=params)

    async def get_recipient(self, recipient_id: str) -> dict:
        return await self.client.request(
            "GET", f"{RECIPIENTS}/{path_id(recipient_id, 'recipient id')}"
        )

    async def put_recipient(self, recipient_id: str, body: dict) -> dict:
        rid = path_id(recipient_id, "recipient id")
        return await self.client.request("PUT", f"{RECIPIENTS}/{rid}", json=body)

    async def send_inbound_message(self, integration_id: str, body: dict) -> dict:
        iid = path_id(integration_id, "integration id")
        return await self.client.request(
            "POST", f"{MESSAGES}/{iid}/inbound/open/message", json=body
        )

    async def get_message_details(self, message_id: str) -> dict:
        mid = path_segment(message_id, "message id")
        return await self.client.request("GET", f"{MESSAGES}/{mid}/details")

    async def get_conversation(self, conversation_id: str) -> dict:
        return await self.client.request(
            "GET", f"{MESSAGES}/{path_id(conversation_id, 'conversation id')}"
        )

    async def get_messages_bulk(self, conversation_id: str, message_ids: list[str]) -> object:
        cid = path_id(conversation_id, "conversation id")
        ids = [path_segment(m, "message id") for m in message_ids]
        # A read sent as a POST (its body is the list of ids): safe to send again.
        return await self.client.request_any(
            "POST", f"{MESSAGES}/{cid}/messages/bulk", json=ids, read=True
        )

    async def patch_conversation(self, conversation_id: str, body: dict) -> dict:
        cid = path_id(conversation_id, "conversation id")
        return await self.client.request("PATCH", f"{MESSAGES}/{cid}", json=body)
