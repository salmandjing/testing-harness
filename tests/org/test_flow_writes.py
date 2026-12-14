"""The flows an SMS test reads, publishes and deletes, against a fake org: a flow is published
only under SMS_PREFIX and a free name, deleted only when its live name carries the prefix and is
the one confirmed, and one already gone is reported gone."""

from __future__ import annotations

import asyncio
import json

import pytest

from testing_harness.org.genesys.client import GenesysApiError
from testing_harness.org.sms_names import SMS_PREFIX
from testing_harness.org.tools import flow_writes as fw
from testing_harness.org.tools.open_messaging import SmsBlocked

FLOW = "77777777-7777-4777-8777-777777777777"
NAME = f"{SMS_PREFIX}EXAMPLE-01 bookings messages"
YAML = f"""inboundShortMessage:
  name: '{NAME}'
  description: An SMS test's entry
  states: []
"""


class FakeFlows:
    def __init__(self, existing: list[dict] | None = None) -> None:
        self.existing = existing or []
        self.flows = {FLOW: {"id": FLOW, "name": NAME, "type": "inboundshortmessage"}}
        self.calls: list[tuple] = []

    async def list_flows(self, params):
        self.calls.append(("list", params))
        return {"entities": self.existing, "pageCount": 1}

    async def get_flow(self, flow_id):
        if flow_id not in self.flows:
            raise GenesysApiError(404, "not.found", "no flow")
        return {**self.flows[flow_id], "publishedVersion": {"id": "1.0"}}

    async def delete_flow(self, flow_id):
        self.calls.append(("delete", flow_id))

    async def publish_yaml(self, yaml_text, *, timeout, interval):
        self.calls.append(("publish", yaml_text))
        return {"id": "job-1", "status": "Success", "flow": {"id": FLOW}}

    async def get_configuration(self, flow_id, version=None):
        return {"flowId": flow_id, "version": version}


def run(coro):
    return asyncio.run(coro)


def test_the_flow_type_and_name_are_read_from_block_yaml_and_from_json():
    assert fw.flow_of(YAML) == ("inboundShortMessage", NAME)
    as_json = json.dumps({"inboundShortMessage": {"name": NAME}})
    assert fw.flow_of(as_json) == ("inboundShortMessage", NAME)
    with pytest.raises(ValueError, match="no flow type"):
        fw.flow_of("somethingElse:\n  name: x\n")


def test_create_publishes_a_free_prefixed_name_and_returns_the_flow():
    api = FakeFlows()
    out = run(fw.run_create_flow(api, yaml_text=YAML))
    assert out["created"] is True and out["id"] == FLOW and out["publishedVersion"] == "1.0"
    assert ("publish", YAML) in api.calls
    listed = next(c[1] for c in api.calls if c[0] == "list")
    assert listed["type"] == "inboundshortmessage" and listed["name"] == NAME


def test_create_refuses_a_name_a_flow_of_that_type_already_has():
    api = FakeFlows(existing=[{"id": "x-1", "name": NAME.lower()}])
    with pytest.raises(SmsBlocked, match="already exists.*nothing created"):
        run(fw.run_create_flow(api, yaml_text=YAML))
    assert not [c for c in api.calls if c[0] == "publish"]


def test_create_refuses_a_name_without_the_prefix():
    api = FakeFlows()
    with pytest.raises(SmsBlocked, match="lacks the SMS test's prefix"):
        run(fw.run_create_flow(api, yaml_text="inboundShortMessage:\n  name: Bookings\n"))
    assert not [c for c in api.calls if c[0] == "publish"]


def test_the_division_is_filled_in_only_when_the_yaml_names_none():
    filled = fw.with_division(YAML, "Testing")
    assert filled.splitlines()[1] == '  division: "Testing"'
    assert fw.flow_of(filled) == ("inboundShortMessage", NAME)
    assert fw.with_division(filled, "Other") == filled
    assert (
        json.loads(fw.with_division(json.dumps({"inboundShortMessage": {"name": NAME}}), "D"))[
            "inboundShortMessage"
        ]["division"]
        == "D"
    )


def test_delete_refuses_a_confirm_name_other_than_the_live_one():
    api = FakeFlows()
    with pytest.raises(SmsBlocked, match="confirmName.*nothing deleted"):
        run(fw.run_delete_flow(api, flow_id=FLOW, confirm_name="other"))
    assert api.calls == []


def test_delete_refuses_a_flow_without_the_prefix():
    api = FakeFlows()
    api.flows[FLOW]["name"] = "Bookings messages"
    with pytest.raises(SmsBlocked, match="lacks the SMS test's prefix"):
        run(fw.run_delete_flow(api, flow_id=FLOW, confirm_name="Bookings messages"))
    assert api.calls == []


def test_delete_deletes_the_named_flow_and_reports_one_already_gone():
    api = FakeFlows()
    assert run(fw.run_delete_flow(api, flow_id=FLOW, confirm_name=NAME))["gone"] is False
    assert api.calls == [("delete", FLOW)]
    gone = run(
        fw.run_delete_flow(api, flow_id="88888888-8888-4888-8888-888888888888", confirm_name=NAME)
    )
    assert gone["gone"] is True and gone["deleted"] is True


def test_get_flow_gives_the_published_version_as_its_id():
    out = run(fw.run_get_flow(FakeFlows(), flow_id=FLOW))
    assert out["publishedVersion"] == "1.0" and out["name"] == NAME


def test_the_configuration_of_one_version_is_read():
    out = run(fw.run_get_flow_configuration(FakeFlows(), flow_id=FLOW, version="1.0"))
    assert out == {
        "id": FLOW,
        "version": "1.0",
        "configuration": {"flowId": FLOW, "version": "1.0"},
    }
