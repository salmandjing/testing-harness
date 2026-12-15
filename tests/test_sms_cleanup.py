"""sms-cleanup (sms_teardown): the listing that writes nothing, then with --confirm-delete what
sms-enable created, from its records only, each by id after a live read: the conversations the
tests name ended first, the integration (its route taken off by the tool), then the message flow
it made, never the customer's own. A 404 is gone, not an error; a refused delete is tried once and
left. Over a fake org; every id and name is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from sms_fakes import (
    ACTOR,
    AT,
    INTEGRATION,
    MESSAGE_FLOW,
    SMS_PREFIX,
    THEIRS,
    TOOLS,
    FakeSmsOrg,
    bare,
    named,
    org_set_up,
    session,
    set_up,
)
from testing_harness import sms_ids, sms_state, sms_teardown
from testing_harness.voice_stops import Stopped


def _project():
    return named(bare())


def _tested(project, *conversation_ids):
    held = [{"scenarioId": "s", "attempt": 1, "conversationId": c} for c in conversation_ids]
    after, _ = project.append(
        ava="orders",
        org="test",
        stage=sms_ids.SMS_TEST_STAGE,
        passed=True,
        evidence={"conversations": held},
        at=AT,
        actor=ACTOR,
        tools=TOOLS,
    )
    return after


def _clean(project, org, tmp_path, **kw):
    return sms_teardown.cleanup(project, session(org, tmp_path), at=AT, **kw)


def test_the_listing_names_what_would_go_and_writes_nothing(tmp_path):
    org = FakeSmsOrg()
    org_set_up(org)
    project = _tested(set_up(_project()), "conv-9")
    lines = sms_teardown.listing(project, session(org, tmp_path))
    text = "\n".join(lines)
    assert f"would delete: Open Messaging integration {INTEGRATION} (int-1)" in text
    assert f"would delete: inbound message flow {MESSAGE_FLOW} (msg-1)" in text
    assert "1 conversation" in text
    assert "--confirm-delete" in text
    assert org.writes() == []


def test_the_listing_keeps_the_customers_own_flow_and_says_what_is_gone(tmp_path):
    org = FakeSmsOrg()
    project = set_up(
        _project(), flow_created=False, flow={"id": THEIRS, "name": "Keyword classifier"}
    )
    text = "\n".join(sms_teardown.listing(project, session(org, tmp_path)))
    assert f"already gone: Open Messaging integration {INTEGRATION} (int-1)" in text
    assert f"kept, the org's own: inbound message flow Keyword classifier ({THEIRS})" in text


def test_nothing_set_up_is_said_and_recorded_nowhere(tmp_path):
    org = FakeSmsOrg()
    project = _project()
    assert "nothing to remove" in sms_teardown.listing(project, session(org, tmp_path))[0]
    after, lines = _clean(project, org, tmp_path)
    assert after is project and "nothing to remove" in lines[0]


def test_cleanup_ends_the_conversations_then_deletes_by_id_and_records_it(tmp_path):
    org = FakeSmsOrg()
    org_set_up(org)
    org.conversations["conv-9"] = {"messages": [], "ended": False}
    project = _tested(set_up(_project()), "conv-9")
    after, lines = _clean(project, org, tmp_path)
    assert org.writes() == [
        "end_message_conversation",
        "delete_open_messaging_integration",
        "delete_flow",
    ]
    ended = org.calls[org.tools().index("end_message_conversation")][1]
    assert ended == {"integrationId": "int-1", "conversationId": "conv-9", "confirm": True}
    deleted = org.calls[org.tools().index("delete_open_messaging_integration")][1]
    assert deleted == {"integrationId": "int-1", "confirmName": INTEGRATION, "confirm": True}
    record = after.records[-1]
    assert (record.stage, record.status) == (sms_ids.SMS_CLEANUP_STAGE, "pass")
    assert record.evidence["deletedIds"] == ["int-1", "msg-1"]
    assert record.evidence["ended"] == ["conv-9"]
    assert record.evidence["left"] == []
    assert not sms_state.remains(after, "test")
    assert sms_state.enabled(after, "orders", "test") is None
    assert org.integrations == {} and "msg-1" not in org.flows


def test_the_customers_own_flow_is_never_deleted(tmp_path):
    org = FakeSmsOrg()
    org.integrations["int-1"] = {"id": "int-1", "name": INTEGRATION, "flow": None}
    project = set_up(
        _project(), flow_created=False, flow={"id": THEIRS, "name": "Keyword classifier"}
    )
    after, _ = _clean(project, org, tmp_path)
    assert "delete_flow" not in org.writes()
    assert THEIRS in org.flows
    assert after.records[-1].status == "pass"


def test_objects_already_gone_are_gone_not_errors(tmp_path):
    org = FakeSmsOrg()
    after, _ = _clean(set_up(_project()), org, tmp_path)
    assert "delete_flow" not in org.writes()
    record = after.records[-1]
    assert record.status == "pass"
    assert sorted(record.evidence["deletedIds"]) == ["int-1", "msg-1"]
    assert [g["id"] for g in record.evidence["gone"]] == ["int-1", "msg-1"]


def test_a_refused_delete_is_tried_once_and_left_with_why(tmp_path):
    org = FakeSmsOrg(fail={"delete_flow"})
    org_set_up(org)
    after, lines = _clean(set_up(_project()), org, tmp_path)
    assert org.writes().count("delete_flow") == 1
    record = after.records[-1]
    assert record.status == "fail"
    assert record.evidence["deletedIds"] == ["int-1"]
    [left] = record.evidence["left"]
    assert left["id"] == "msg-1" and "refused" in left["why"]
    assert sms_state.remains(after, "test")  # a failed cleanup clears nothing: it can run again
    again, _ = _clean(after, FakeSmsOrg(), tmp_path)
    assert again.records[-1].status == "pass"


def test_a_renamed_integration_is_left_never_deleted(tmp_path):
    org = FakeSmsOrg()
    org_set_up(org)
    org.integrations["int-1"]["name"] = f"{SMS_PREFIX}someone else"
    after, _ = _clean(set_up(_project()), org, tmp_path)
    assert "delete_open_messaging_integration" not in org.writes()
    assert "renamed" in after.records[-1].evidence["left"][0]["why"]


def test_only_the_ava_named_is_cleaned(tmp_path):
    org = FakeSmsOrg()
    org_set_up(org)
    project = set_up(_project())
    after, lines = _clean(project, org, tmp_path, ava="returns")
    assert after is project and org.writes() == []


def test_an_interrupt_is_recorded_then_stops(tmp_path):
    org = FakeSmsOrg(interrupt_on="delete_flow")
    org_set_up(org)
    with pytest.raises(Stopped) as stopped:
        _clean(set_up(_project()), org, tmp_path)
    record = stopped.value.project.records[-1]
    assert record.status == "fail" and record.evidence["deletedIds"] == ["int-1"]
    assert record.evidence["reason"].startswith("interrupted")


def test_an_org_that_cannot_be_read_leaves_everything_and_deletes_nothing(tmp_path):
    org = FakeSmsOrg(fail={"list_open_messaging_integrations", "get_flow"})
    org_set_up(org)
    after, lines = _clean(set_up(_project()), org, tmp_path)
    record = after.records[-1]
    assert record.status == "fail" and record.evidence["deletedIds"] == []
    assert [i["kind"] for i in record.evidence["left"]] == ["integration", "flow"]
    assert all("could not be read" in i["why"] for i in record.evidence["left"])
    assert org.writes() == []


def test_the_listing_says_when_it_would_end_only_the_latest_of_the_conversations(tmp_path):
    org = FakeSmsOrg()
    org_set_up(org)
    project = _tested(set_up(_project()), *[f"conv-{n}" for n in range(30)])
    text = "\n".join(sms_teardown.listing(project, session(org, tmp_path)))
    latest = sms_teardown.MAX_ENDED
    assert f"any still open of the latest {latest} of the 30 conversations" in text
    assert f"(the {30 - latest} before them are not read: a round ends each conversation" in text
