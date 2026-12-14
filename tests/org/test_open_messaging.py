"""Open Messaging for an SMS test, against a fake org: each write refused unless confirmed and
only on an integration an SMS test named, the webhook's secret never returned, the route put back
whole with only its flow changed, and a conversation's texts read in time order."""

from __future__ import annotations

import asyncio

import pytest

from testing_harness.org.genesys.client import GenesysApiError
from testing_harness.org.sms_names import SMS_PREFIX
from testing_harness.org.tools import open_messaging as om
from testing_harness.org.tools.open_messaging import SmsBlocked

OURS = "11111111-1111-4111-8111-111111111111"
THEIRS = "22222222-2222-4222-8222-222222222222"
FLOW = "33333333-3333-4333-8333-333333333333"
TALK = "44444444-4444-4444-8444-444444444444"
NAME = f"{SMS_PREFIX}EXAMPLE-01 bookings"


class FakeApi:
    """An org with two integrations: one an SMS test named, one of the org's own."""

    def __init__(self) -> None:
        self.integrations = {
            OURS: {"id": OURS, "name": NAME, "createStatus": "Completed"},
            THEIRS: {"id": THEIRS, "name": "Web chat", "createStatus": "Completed"},
        }
        self.recipients = {OURS: {"id": OURS, "name": NAME, "messengerType": "open"}}
        self.flows = {
            FLOW: {
                "id": FLOW,
                "name": "Example messages",
                "type": "INBOUNDSHORTMESSAGE",
                "publishedVersion": {"id": "2.0"},
            }
        }
        self.calls: list[tuple] = []
        self.conversation: dict = {}
        self.details: dict[str, dict] = {}
        self.bulk: object = []

    async def get_flow(self, flow_id):
        if flow_id not in self.flows:
            raise GenesysApiError(404, "not.found", "no flow")
        return self.flows[flow_id]

    async def list_integrations(self, params):
        return {"entities": list(self.integrations.values()), "pageCount": 1}

    async def get_integration(self, integration_id):
        if integration_id not in self.integrations:
            raise GenesysApiError(404, "not.found", "no integration")
        return self.integrations[integration_id]

    async def create_integration(self, body):
        self.calls.append(("create", body))
        return {"id": "55555555-5555-4555-8555-555555555555", "createStatus": "Completed"}

    async def delete_integration(self, integration_id):
        self.calls.append(("delete", integration_id))
        self.integrations.pop(integration_id, None)
        return {}

    async def list_recipients(self, params):
        return {"entities": list(self.recipients.values()), "pageCount": 1}

    async def get_recipient(self, recipient_id):
        if recipient_id not in self.recipients:
            raise GenesysApiError(404, "not.found", "no recipient")
        return dict(self.recipients[recipient_id])

    async def put_recipient(self, recipient_id, body):
        self.calls.append(("put", recipient_id, body))
        self.recipients[recipient_id] = body
        return body

    async def send_inbound_message(self, integration_id, body):
        self.calls.append(("send", integration_id, body))
        return {"id": "m-1"}

    async def get_message_details(self, message_id):
        return self.details.get(message_id, {"conversationId": TALK})

    async def get_conversation(self, conversation_id):
        return self.conversation

    async def get_messages_bulk(self, conversation_id, message_ids):
        return self.bulk

    async def patch_conversation(self, conversation_id, body):
        self.calls.append(("patch", conversation_id, body))
        return {}


def run(coro):
    return asyncio.run(coro)


def test_create_needs_confirm_and_sends_nothing_without_it():
    api = FakeApi()
    with pytest.raises(ValueError, match="confirm=true"):
        run(om.run_create_open_messaging_integration(api, name=f"{SMS_PREFIX}new"))
    assert api.calls == []


def test_create_refuses_a_name_without_the_prefix():
    api = FakeApi()
    with pytest.raises(SmsBlocked, match="lacks the SMS test's prefix.*nothing created"):
        run(om.run_create_open_messaging_integration(api, name="Bookings", confirm=True))
    assert api.calls == []


def test_create_refuses_a_name_already_taken_whatever_its_case():
    api = FakeApi()
    with pytest.raises(SmsBlocked, match="already exists"):
        run(om.run_create_open_messaging_integration(api, name=NAME.upper(), confirm=True))
    assert api.calls == []


def test_create_makes_a_secret_sends_it_once_and_never_returns_it():
    api = FakeApi()
    out = run(om.run_create_open_messaging_integration(api, name=f"{SMS_PREFIX}new", confirm=True))
    (_, body), *_ = api.calls
    secret = body["outboundNotificationWebhookSignatureSecretToken"]
    assert len(secret) > 20 and body["outboundNotificationWebhookUrl"] == om.WEBHOOK_URL
    assert secret not in repr(out) and out["created"] is True and "note" not in out


def test_create_scrubs_the_secret_from_an_error_the_org_echoes():
    class Echoing(FakeApi):
        async def create_integration(self, body):
            token = body["outboundNotificationWebhookSignatureSecretToken"]
            raise GenesysApiError(400, "bad.request", f"rejected {token}")

    with pytest.raises(RuntimeError) as caught:
        run(
            om.run_create_open_messaging_integration(Echoing(), name=f"{SMS_PREFIX}n", confirm=True)
        )
    assert "<secret>" in str(caught.value) and caught.value.__cause__ is None


def test_route_puts_the_recipient_back_whole_with_only_its_flow_changed():
    api = FakeApi()
    out = run(om.run_route_message_recipient(api, integration_id=OURS, flow_id=FLOW, confirm=True))
    (kind, rid, body), *_ = api.calls
    assert (kind, rid) == ("put", OURS)
    assert body == {"id": OURS, "name": NAME, "messengerType": "open", "flow": {"id": FLOW}}
    assert out["flow"] == {"id": FLOW, "name": "Example messages"}


def test_route_refuses_an_integration_an_sms_test_did_not_name():
    api = FakeApi()
    with pytest.raises(SmsBlocked, match="not one an SMS test made.*nothing routed"):
        run(om.run_route_message_recipient(api, integration_id=THEIRS, flow_id=FLOW, confirm=True))
    assert api.calls == []


def test_route_refuses_a_flow_that_is_not_a_published_message_flow():
    api = FakeApi()
    api.flows[FLOW] = {"id": FLOW, "name": "A bot", "type": "BOT", "publishedVersion": None}
    with pytest.raises(SmsBlocked, match="not an inbound message flow.*no published version"):
        run(om.run_route_message_recipient(api, integration_id=OURS, flow_id=FLOW, confirm=True))


def test_send_refuses_an_integration_an_sms_test_did_not_name():
    api = FakeApi()
    with pytest.raises(SmsBlocked, match="nothing sent"):
        run(om.run_send_open_message(api, integration_id=THEIRS, customer_id="c-1", text="Hi"))
    assert api.calls == []


def test_send_refuses_an_empty_text_and_a_bad_customer_id():
    api = FakeApi()
    with pytest.raises(SmsBlocked, match="customerId.*text is empty"):
        run(om.run_send_open_message(api, integration_id=OURS, customer_id="a b", text=" "))


def test_send_texts_as_the_customer_and_finds_its_conversation():
    api = FakeApi()
    out = run(om.run_send_open_message(api, integration_id=OURS, customer_id="c-1", text="Hi"))
    (_, iid, body), *_ = api.calls
    assert iid == OURS and body["text"] == "Hi" and body["channel"]["from"]["id"] == "c-1"
    assert out["conversationId"] == TALK and out["messageId"] == "m-1"


def test_a_conversation_is_read_in_time_order_from_its_normalized_text():
    api = FakeApi()
    api.conversation = {
        "participants": [
            {"purpose": "customer", "state": "connected", "messages": [{"messageId": "a"}]},
            {"purpose": "agent", "state": "connected", "messages": [{"messageId": "b"}]},
        ]
    }
    api.bulk = {
        "entities": [
            {
                "id": "b",
                "direction": "Outbound",
                "normalizedMessage": {"text": "Hello, how can I help?"},
                "timestamp": "2026-01-01T10:00:05Z",
                "status": "delivery-failed",
            },
            {
                "id": "a",
                "direction": "Inbound",
                "textBody": "Hi",
                "timestamp": "2026-01-01T10:00:00Z",
            },
        ]
    }
    out = run(om.run_get_message_conversation(api, conversation_id=TALK))
    assert [(m["direction"], m["text"]) for m in out["messages"]] == [
        ("inbound", "Hi"),
        ("outbound", "Hello, how can I help?"),
    ]
    assert out["ended"] is False


def _talk(api: FakeApi, through: str) -> None:
    api.conversation = {
        "participants": [
            {"purpose": "customer", "state": "connected", "messages": [{"messageId": "a"}]}
        ]
    }
    api.details["a"] = {
        "direction": "inbound",
        "normalizedMessage": {"channel": {"to": {"id": through}}},
    }


def test_end_refuses_a_conversation_that_came_in_through_another_integration():
    api = FakeApi()
    _talk(api, THEIRS)
    with pytest.raises(SmsBlocked, match="another integration.*nothing ended"):
        run(
            om.run_end_message_conversation(
                api, integration_id=OURS, conversation_id=TALK, confirm=True
            )
        )
    assert api.calls == []


def test_end_disconnects_a_conversation_of_its_own_integration():
    api = FakeApi()
    _talk(api, OURS)
    out = run(
        om.run_end_message_conversation(
            api, integration_id=OURS, conversation_id=TALK, confirm=True
        )
    )
    assert out == {"ended": True, "already": False, "conversationId": TALK, "integrationId": OURS}
    assert api.calls == [("patch", TALK, {"state": "disconnected"})]


def test_delete_takes_the_flow_off_the_recipient_first_then_deletes():
    api = FakeApi()
    api.recipients[OURS]["flow"] = {"id": FLOW}
    out = run(
        om.run_delete_open_messaging_integration(
            api, integration_id=OURS, confirm_name=NAME, confirm=True
        )
    )
    assert [c[0] for c in api.calls] == ["put", "delete"]
    assert "flow" not in api.calls[0][2]
    assert out["deleted"] is True and out["unrouted"] is True


def test_delete_of_an_integration_already_gone_reports_it_gone_and_sends_nothing():
    api = FakeApi()
    out = run(
        om.run_delete_open_messaging_integration(
            api,
            integration_id="66666666-6666-4666-8666-666666666666",
            confirm_name=NAME,
            confirm=True,
        )
    )
    assert out["gone"] is True and out["deleted"] is False and api.calls == []


def test_delete_refuses_a_confirm_name_other_than_the_live_one():
    api = FakeApi()
    with pytest.raises(SmsBlocked, match="confirmName.*nothing deleted"):
        run(
            om.run_delete_open_messaging_integration(
                api, integration_id=OURS, confirm_name="other", confirm=True
            )
        )
    assert api.calls == []


def test_delete_refuses_an_integration_an_sms_test_did_not_name():
    api = FakeApi()
    with pytest.raises(SmsBlocked, match="lacks the SMS test's prefix"):
        run(
            om.run_delete_open_messaging_integration(
                api, integration_id=THEIRS, confirm_name="Web chat", confirm=True
            )
        )
    assert api.calls == []


def test_the_listing_marks_what_an_sms_test_made_and_names_its_route():
    api = FakeApi()
    api.recipients[OURS]["flow"] = {"id": FLOW, "name": "Example messages"}
    out = run(om.run_list_open_messaging_integrations(api))
    held = {i["id"]: i for i in out["integrations"]}
    assert held[OURS]["smsTestMade"] is True and held[THEIRS]["smsTestMade"] is False
    assert held[OURS]["recipientFlow"] == {"id": FLOW, "name": "Example messages"}
    assert held[THEIRS]["recipientFlow"] is None
