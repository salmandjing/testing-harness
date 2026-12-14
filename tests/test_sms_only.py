"""The AVA an SMS test texts (sms_only): one already in a test org, named by its id (sms-target,
reads only), its golden test set handed in (sms-golden: voice_golden's format, no keys), then the
bot flow you name with --bot-flow (read only, checked to call the target), the plan from the test
set, and a round. The org is a fake; every id and name is invented."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from sms_fakes import AT, BOT, BOT_NAME, PROJECT_ID, SMS_PREFIX, TARGET, FakeSmsOrg, bare, session
from testing_harness import sms_files, sms_only, sms_plan, sms_round, sms_setup
from testing_harness.sms_state import SmsRefused

COMMANDS = sms_round.Commands(project=PROJECT_ID)

GOLDEN = {
    "company": "Contoso Hotels",
    "about": "Answers guests' questions about their stay",
    "scenarios": [
        {
            "id": "late-checkout",
            "title": "Late checkout",
            "caller": ["Can I check out at 2pm tomorrow?"],
            "expect": ["It says whether late checkout is possible", {"says": "Goodbye"}],
        }
    ],
}


def _named(org, tmp_path):
    return sms_only.name(bare(), "concierge", session(org, tmp_path), TARGET, at=AT)


def _golden(tmp_path, data=GOLDEN):
    held = tmp_path / "golden" / "concierge.json"
    held.parent.mkdir(exist_ok=True)
    held.write_text(json.dumps(data))
    return held


def test_the_target_is_named_by_its_id_from_the_org_and_nothing_is_written(tmp_path):
    org = FakeSmsOrg()
    after, lines = _named(org, tmp_path)
    record = after.records[-1]
    assert record.stage == sms_only.SMS_TARGET_STAGE and record.status == "pass"
    assert record.evidence["agentId"] == TARGET and record.evidence["version"] == "3.0"
    assert record.evidence["tools"] == ["lookup"]
    assert org.writes() == []
    assert sms_only.applies(after, "concierge")
    assert "Northwind Concierge" in lines[0]


def test_an_ava_with_no_production_ready_version_is_refused(tmp_path):
    org = FakeSmsOrg()
    org.agents[TARGET] = {"id": TARGET, "name": "Northwind Concierge"}
    with pytest.raises(SmsRefused, match="no ProductionReady version"):
        _named(org, tmp_path)


def test_a_target_that_changed_since_it_was_named_is_refused(tmp_path):
    org = FakeSmsOrg()
    after, _ = _named(org, tmp_path)
    org.published = {"version": "4.0", "definition": {"tools": [{"name": "lookup"}]}}
    with pytest.raises(SmsRefused, match="changed since it was named"):
        sms_only.check_current(after, "concierge", session(org, tmp_path))


def test_no_golden_test_set_says_how_to_keep_one(tmp_path):
    with pytest.raises(SmsRefused, match="sms-golden --ava concierge --from"):
        sms_only.golden(tmp_path, "concierge", ["lookup"])


def test_a_golden_set_that_presses_keys_is_refused_for_sms(tmp_path):
    keyed = {**GOLDEN, "scenarios": [{**GOLDEN["scenarios"][0], "caller": ["Hi", {"keys": "1"}]}]}
    with pytest.raises(SmsRefused, match="an SMS test only texts"):
        sms_only.golden(tmp_path, "concierge", ["lookup"], _golden(tmp_path, keyed))


def test_a_golden_set_naming_a_tool_the_ava_lacks_is_refused(tmp_path):
    tooled = {**GOLDEN, "scenarios": [{**GOLDEN["scenarios"][0], "expect": [{"tool": "nope"}]}]}
    with pytest.raises(SmsRefused, match="a tool the AVA does not hold"):
        sms_only.golden(tmp_path, "concierge", ["lookup"], _golden(tmp_path, tooled))


def test_the_listing_reads_back_each_scenario(tmp_path):
    found = sms_only.golden(tmp_path, "concierge", ["lookup"], _golden(tmp_path))
    text = "\n".join(sms_only.listing(found))
    assert 'customer: "Can I check out at 2pm tomorrow?"' in text
    assert "judged from the conversation: It says whether late checkout is possible" in text
    assert 'checked: The agent says: "Goodbye"' in text


def test_an_ava_is_set_up_through_the_bot_flow_named_and_a_round_opened(tmp_path):
    org = FakeSmsOrg()
    named, _ = _named(org, tmp_path)
    _golden(tmp_path)
    on_org = session(org, tmp_path)
    with pytest.raises(SmsRefused, match="--bot-flow"):
        sms_setup.enable(named, "concierge", on_org, at=AT)
    on, _ = sms_setup.enable(named, "concierge", on_org, at=AT, bot_flow=BOT_NAME.lower())
    held = on.records[-1].evidence
    assert held["botFlow"] == {"id": BOT, "name": BOT_NAME, "kind": "bot"}
    assert held["botFlowNamed"] is True
    assert held["integration"]["name"] == f"{SMS_PREFIX}{PROJECT_ID} test concierge - SMS UAT"
    plan = sms_plan.planned(on, "concierge", "test", folder=tmp_path)
    assert plan.standalone and plan.items[0].sentences == (
        "It says whether late checkout is possible",
    )
    sms_round.open_round(
        on, "concierge", on_org, folder=tmp_path, commands=COMMANDS, only=None, attempts=1,
        scripted=False,
    )  # fmt: skip
    plan = sms_files.load_plan(tmp_path, "concierge", "R01")
    assert plan["botFlowId"] == BOT and plan["standalone"] is True


def test_a_named_bot_flow_that_stops_calling_the_target_refuses_the_round(tmp_path):
    org = FakeSmsOrg()
    named, _ = _named(org, tmp_path)
    _golden(tmp_path)
    on_org = session(org, tmp_path)
    on, _ = sms_setup.enable(named, "concierge", on_org, at=AT, bot_flow=BOT)
    org.calls_ava[BOT] = [{"id": "someone", "name": "Someone Else"}]
    sent = len(org.writes())
    with pytest.raises(SmsRefused, match="no longer carries this test"):
        sms_round.open_round(
            on, "concierge", on_org, folder=tmp_path, commands=COMMANDS, only=None, attempts=1,
            scripted=False,
        )  # fmt: skip
    assert len(org.writes()) == sent


def test_the_targets_escalation_message_is_what_its_hand_off_check_reads(tmp_path):
    """A standalone AVA's escalation message comes from the version a bot flow reaches: sms-target
    keeps it and the plan's escalates checks read the hand-off by it (without it, every hand-off
    failed its Tools check on a live round of the FDE-Harness POC line, 2026-12-14)."""
    # Arrange: the version a bot flow reaches, with its Escalation event's message
    org = FakeSmsOrg()
    handed = "Let me connect you with someone who can help."
    org.published = {
        "version": "3.0",
        "definition": {
            "tools": [{"name": "lookup"}],
            "events": [{"type": "Escalation", "message": handed}],
        },
    }

    # Act
    named, _ = _named(org, tmp_path)
    _golden(tmp_path)
    plan = sms_plan.planned(named, "concierge", "test", folder=tmp_path)

    # Assert
    assert named.records[-1].evidence["escalation"] == handed
    assert plan.escalation == handed


def test_a_target_named_before_the_message_was_kept_plans_with_none(tmp_path):
    # Arrange: its version holds no Escalation event
    org = FakeSmsOrg()
    named, _ = _named(org, tmp_path)
    _golden(tmp_path)

    # Act
    plan = sms_plan.planned(named, "concierge", "test", folder=tmp_path)

    # Assert
    assert plan.escalation == ""
