"""SMS testing turned on (sms_scan, sms_setup): the scan reads the org and writes nothing, naming
each thing missing (a bot flow not named, one that calls another AVA, a message flow that is not
the org's, a name already taken); enabling creates the integration, the inbound message flow and
the route, records every id as soon as the org answers, and leaves a failed record naming what
was made when the org refuses a step or an interrupt stops it. A production org is refused with no
override. The org is a fake; every id and name is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from sms_fakes import (
    AT,
    BOT,
    BOT_NAME,
    INTEGRATION,
    MESSAGE_FLOW,
    ORG_ID,
    TARGET_NAME,
    THEIRS,
    FakeSmsOrg,
    bare,
    named,
    org_set_up,
    session,
    set_up,
)
from testing_harness import sms_ids, sms_scan, sms_setup, sms_state
from testing_harness.sms_state import SmsRefused
from testing_harness.voice_stops import Stopped


def _scan(project, org, tmp_path, *, bot_flow=BOT_NAME, **kw):
    return sms_scan.scan(project, "orders", session(org, tmp_path), bot_flow=bot_flow, **kw)


def _enable(project, org, tmp_path, *, bot_flow=BOT_NAME, **kw):
    return sms_setup.enable(
        project, "orders", session(org, tmp_path), at=AT, bot_flow=bot_flow, **kw
    )


# --- the scan ------------------------------------------------------------------------------


def test_the_scan_of_a_named_ava_is_ready_and_writes_nothing(tmp_path):
    org = FakeSmsOrg()
    ready, lines, facts = _scan(named(bare()), org, tmp_path)
    text = "\n".join(lines)
    assert ready, text
    assert "OpenAI" not in text and "openai" not in text
    assert f"ok: the bot flow {BOT_NAME} ({BOT}) is published and calls {TARGET_NAME}" in text
    assert "Enabling would create in test (Example Test Org):" in text
    assert INTEGRATION in text and MESSAGE_FLOW in text
    assert facts["botFlow"] == {"id": BOT, "name": BOT_NAME, "kind": "bot"}
    assert org.writes() == []
    assert not any(line.startswith("missing:") for line in lines)


def test_an_ava_not_named_or_no_bot_flow_named_is_missing(tmp_path):
    org = FakeSmsOrg()
    ready, lines, _ = _scan(named(bare()), org, tmp_path, bot_flow=None)
    assert not ready
    assert any("missing: the bot flow" in line and "--bot-flow" in line for line in lines)
    ready, lines, _ = _scan(bare().with_ava("orders", "Northwind"), org, tmp_path)
    assert not ready
    assert any("missing: an AVA to text" in line and "sms-target" in line for line in lines)


def test_a_bot_flow_that_calls_another_ava_is_refused(tmp_path):
    org = FakeSmsOrg()
    org.calls_ava[BOT] = [{"id": "agent-other", "name": "Someone Else"}]
    ready, lines, _ = _scan(named(bare()), org, tmp_path, bot_flow=BOT)
    assert not ready
    assert any("Someone Else" in line and line.startswith("missing:") for line in lines)


def test_the_customers_own_message_flow_is_used_as_it_is(tmp_path):
    org = FakeSmsOrg()
    ready, lines, facts = _scan(named(bare()), org, tmp_path, inbound_flow="keyword classifier")
    text = "\n".join(lines)
    assert ready, text
    assert f"ok: inbound message flow Keyword classifier ({THEIRS})" in text
    assert "Used as it is, never changed, published or deleted:" in text
    assert MESSAGE_FLOW not in text
    assert facts["inboundFlow"] == {"id": THEIRS, "name": "Keyword classifier"}


@pytest.mark.parametrize("wanted", ["nothing-like-it", BOT_NAME])
def test_an_inbound_flow_that_is_not_a_message_flow_of_the_org_is_missing(tmp_path, wanted):
    ready, lines, _ = _scan(named(bare()), FakeSmsOrg(), tmp_path, inbound_flow=wanted)
    assert not ready
    assert any(line.startswith("missing: inbound message flow") for line in lines)


def test_a_name_already_taken_in_the_org_is_missing(tmp_path):
    org = FakeSmsOrg()
    org.integrations["x"] = {"id": "x", "name": INTEGRATION, "flow": None}
    ready, lines, _ = _scan(named(bare()), org, tmp_path)
    assert not ready
    assert any("already" in line and INTEGRATION in line for line in lines)


# --- enabling ------------------------------------------------------------------------------


def test_enable_creates_the_chain_and_records_every_id(tmp_path):
    org = FakeSmsOrg()
    after, lines = _enable(named(bare()), org, tmp_path)
    assert org.writes() == [
        "create_open_messaging_integration",
        "create_flow",
        "route_message_recipient",
    ]
    made = org.calls[org.tools().index("create_flow")][1]["yaml"]
    assert "inputText:\n            exp: Message.Message.body" in made
    assert f'botFlow:\n            "{BOT_NAME}":' in made
    record = after.records[-1]
    assert (record.stage, record.status) == (sms_ids.SMS_SETUP_STAGE, "pass")
    held = record.evidence
    assert held["integration"] == {"id": "int-1", "name": INTEGRATION}
    assert held["flow"] == {"id": "msg-1", "name": MESSAGE_FLOW}
    assert held["flowCreated"] is True and held["routed"] is True
    assert held["created"] == ["integration", "flow"]
    assert held["botFlow"] == {"id": BOT, "name": BOT_NAME, "kind": "bot"}
    assert held["orgId"] == ORG_ID and held["reason"] is None
    assert org.integrations["int-1"]["flow"] == {"id": "msg-1", "name": MESSAGE_FLOW}
    assert sms_state.enabled(after, "orders", "test") is record
    assert any("SMS testing is on for orders in test" in line for line in lines)


def test_enable_through_the_customers_message_flow_creates_no_flow(tmp_path):
    org = FakeSmsOrg()
    after, _ = _enable(named(bare()), org, tmp_path, inbound_flow=THEIRS)
    assert "create_flow" not in org.writes()
    held = after.records[-1].evidence
    assert held["flow"] == {"id": THEIRS, "name": "Keyword classifier"}
    assert held["flowCreated"] is False and held["created"] == ["integration"]


def test_enable_again_says_so_and_writes_nothing(tmp_path):
    org = FakeSmsOrg()
    project = set_up(named(bare()))
    org_set_up(org)
    after, lines = _enable(project, org, tmp_path)
    assert after is project
    assert org.writes() == []
    assert "already on" in lines[0]


def test_a_route_the_org_refuses_is_a_failed_record_naming_what_was_made(tmp_path):
    org = FakeSmsOrg(fail={"route_message_recipient"})
    after, lines = _enable(named(bare()), org, tmp_path)
    record = after.records[-1]
    assert record.status == "fail"
    assert record.evidence["integration"]["id"] == "int-1"
    assert record.evidence["created"] == ["integration", "flow"]
    assert record.evidence["routed"] is False
    assert "route_message_recipient: refused" in record.evidence["reason"]
    assert sms_state.enabled(after, "orders", "test") is None
    assert sms_state.remains(after, "test")
    assert any("sms-cleanup" in line for line in lines)


def test_an_interrupt_after_a_write_is_recorded_then_stops(tmp_path):
    org = FakeSmsOrg(interrupt_on="create_flow")
    with pytest.raises(Stopped) as stopped:
        _enable(named(bare()), org, tmp_path)
    record = stopped.value.project.records[-1]
    assert record.status == "fail"
    assert record.evidence["created"] == ["integration"]
    assert record.evidence["reason"].startswith("interrupted")


def test_a_set_up_that_left_objects_is_cleaned_up_before_another(tmp_path):
    org = FakeSmsOrg()
    project = set_up(named(bare()), status="fail", reason="the route was refused")
    with pytest.raises(SmsRefused, match="sms-cleanup"):
        _enable(project, org, tmp_path)
    assert org.writes() == []


def test_a_production_org_is_refused_with_no_override():
    with pytest.raises(SmsRefused, match="production org"):
        sms_state.refuse_production(named(bare("production")), "test")
    sms_state.refuse_production(named(bare()), "test")


def test_enable_is_refused_while_the_scan_finds_something_missing(tmp_path):
    org = FakeSmsOrg()
    with pytest.raises(SmsRefused, match="missing: the bot flow"):
        _enable(named(bare()), org, tmp_path, bot_flow=None)
    assert org.writes() == []


# --- a digital bot flow --------------------------------------------------------------------

DIGITAL = "dddddddd-0000-4000-8000-0000000000d1"
DIGITAL_NAME = "Northwind Texting Bot"


def _with_digital(org):
    org.flows[DIGITAL] = {
        "id": DIGITAL,
        "name": DIGITAL_NAME,
        "type": "digitalbot",
        "publishedVersion": "3.0",
    }
    org.calls_ava[DIGITAL] = list(org.calls_ava[BOT])
    return org


def test_a_digital_bot_flow_is_found_and_called_with_its_start_values(tmp_path):
    org = _with_digital(FakeSmsOrg())
    inputs = {"first_name": '"Camille"', "language_switched": "false"}

    after, _ = _enable(
        named(bare()), org, tmp_path, bot_flow=DIGITAL_NAME, inputs=inputs, language="fr-ca"
    )

    made = org.calls[org.tools().index("create_flow")][1]["yaml"]
    assert "callDigitalBotFlow:" in made and "callBotFlow:" not in made
    assert f'digitalBotFlow:\n            "{DIGITAL_NAME}":' in made
    assert 'Flow.first_name:\n                    exp: "\\"Camille\\""' in made
    assert 'Flow.language_switched:\n                    exp: "false"' in made
    assert "defaultLanguage: fr-ca" in made and "    fr-ca:\n" in made
    held = after.records[-1].evidence
    assert held["botFlow"] == {"id": DIGITAL, "name": DIGITAL_NAME, "kind": "digitalbot"}
    assert held["inputs"] == inputs and held["language"] == "fr-ca"


def test_a_voice_bot_flow_is_still_called_with_call_bot_flow_in_english(tmp_path):
    org = FakeSmsOrg()
    _enable(named(bare()), org, tmp_path)
    made = org.calls[org.tools().index("create_flow")][1]["yaml"]
    assert "callBotFlow:" in made and "callDigitalBotFlow" not in made
    assert "defaultLanguage: en-us" in made


@pytest.mark.parametrize(
    ("inputs", "language"),
    [({"first name": '"x"'}, "en-us"), ({"Flow.x": '"x"'}, "en-us"), ({}, "french")],
)
def test_a_bad_input_name_or_language_is_refused_before_any_flow(inputs, language):
    from testing_harness import sms_flows

    with pytest.raises(ValueError):
        sms_flows.message_flow("n", "b", "digitalbot", inputs, language)


@pytest.mark.parametrize(
    ("inputs", "language", "why"),
    [
        ({"first name": '"x"'}, None, "--input names a bot flow input"),
        ({}, "french", "--language takes an Architect language tag"),
    ],
)
def test_a_bad_input_or_language_is_refused_before_anything_is_written(
    tmp_path, inputs, language, why
):
    # Arrange
    org = _with_digital(FakeSmsOrg())

    # Act
    with pytest.raises(SmsRefused) as refused:
        _enable(named(bare()), org, tmp_path, bot_flow=DIGITAL_NAME, inputs=inputs,
                language=language)  # fmt: skip

    # Assert
    assert why in str(refused.value) and org.writes() == []


def test_start_values_for_a_voice_bot_flow_are_refused_before_anything_is_written(tmp_path):
    # Arrange
    org = FakeSmsOrg()

    # Act
    with pytest.raises(SmsRefused) as refused:
        _enable(named(bare()), org, tmp_path, inputs={"first_name": '"Camille"'})

    # Assert
    assert "voice bot flow" in str(refused.value) and org.writes() == []


@pytest.mark.parametrize(
    ("inputs", "language"), [({"first_name": '"Camille"'}, None), ({}, "fr-ca")]
)
def test_input_or_language_with_your_own_inbound_flow_is_refused(inputs, language):
    from testing_harness import sms_flows

    # Act
    why = sms_flows.refused(None, inputs, language, inbound_flow=True)

    # Assert
    assert why is not None and "--inbound-flow" in why
