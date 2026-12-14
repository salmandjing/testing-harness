"""An SMS test round on fakes (sms_round, sms_play): sms-round opens the round (its plan and, in
played mode, a customer brief per conversation) and writes no org object; sms-turn sends one text
a customer session wrote and says what came back; sms-close ends the conversation and records the
stop; sms-play sends a script's lines word for word. Each refuses before anything is sent what it
must. No org, no model: a fake org and a fake clock; every id and name is invented."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from sms_fakes import (
    BOT,
    END_ON,
    HAND_OFF_ON,
    REPLY,
    TARGET,
    FakeSmsOrg,
    bare,
    keep_golden,
    named,
    org_set_up,
    session,
    set_up,
)
from testing_harness import sms_caller, sms_files, sms_flows, sms_play, sms_round
from testing_harness.sms_state import SmsRefused

SAYS = {"says": "Friday"}
HELLO = {"id": "s-hello", "caller": ["Hi, what are your hours?"], "expect": [SAYS]}
HOURS = {
    "id": "s-hours",
    "caller": ["When do you open on Saturday?", "And on Sunday?"],
    "expect": [SAYS],
}


def _golden(*scenarios) -> dict:
    return {
        "company": "Northwind Clinics",
        "about": "Answers questions about clinic hours by text.",
        "scenarios": list(scenarios),
    }


class Env:
    """One project folder, its fake org and the round commands on them."""

    def __init__(self, tmp_path, scenarios=(HELLO, HOURS), org=None, project=None) -> None:
        self.tmp_path = tmp_path
        self.project = project or set_up(named(bare()))
        self.org = org or FakeSmsOrg()
        org_set_up(self.org)
        self.folder = tmp_path / "NORTHWIND-SMS-01"
        self.folder.mkdir(parents=True, exist_ok=True)
        keep_golden(self.folder, data=_golden(*scenarios))
        self.commands = sms_round.Commands(project="NORTHWIND-SMS-01", root=Path("/tool"))
        self.tokens = iter(f"t{n}" for n in range(100))

    def session(self):
        return session(self.org, self.tmp_path)

    def open(self, **kw):
        args = {"only": None, "attempts": 1, "scripted": False, **kw}
        return sms_round.open_round(
            self.project, "orders", self.session(), folder=self.folder, commands=self.commands,
            **args,
        )  # fmt: skip

    def turn(self, text, scenario="s-hello", attempt=1, round_id="R01"):
        return sms_play.turn(
            "orders", self.session(), folder=self.folder, round_id=round_id, scenario=scenario,
            attempt=attempt, text=text, clock=self.org.clock.clock(),
            token=lambda: next(self.tokens),
        )  # fmt: skip

    def close(self, stop="done", scenario="s-hello", attempt=1, why=None, round_id="R01"):
        return sms_play.close(
            "orders", self.session(), folder=self.folder, round_id=round_id, scenario=scenario,
            attempt=attempt, stop=stop, why=why, clock=self.org.clock.clock(),
        )  # fmt: skip

    def play(self, scenario=None, attempt=None, round_id="R01"):
        return sms_play.play(
            "orders", self.session(), folder=self.folder, round_id=round_id, scenario=scenario,
            attempt=attempt, clock=self.org.clock.clock(), token=lambda: next(self.tokens),
        )  # fmt: skip

    def file(self, scenario="s-hello", attempt=1, round_id="R01") -> dict:
        path = sms_files.file_of(self.folder, "orders", round_id, scenario, attempt)
        return json.loads(path.read_text())

    def plan(self, round_id="R01") -> dict:
        return sms_files.load_plan(self.folder, "orders", round_id)


# --- sms-round ---------------------------------------------------------------------------------


def test_a_played_round_writes_its_plan_and_a_brief_per_conversation_and_no_org_object(tmp_path):
    env = Env(tmp_path)
    lines = env.open(attempts=2)
    assert env.org.writes() == []
    plan = env.plan()
    assert (plan["round"], plan["mode"], plan["attempts"]) == ("R01", "played", 2)
    assert (plan["ava"], plan["org"], plan["version"]) == ("orders", "test", "3.0")
    assert (plan["integrationId"], plan["flowId"], plan["botFlowId"]) == ("int-1", "msg-1", BOT)
    assert plan["turnLimit"] == sms_caller.TURN_LIMIT
    held = [(c["scenarioId"], c["attempt"]) for c in plan["conversations"]]
    assert held == [("s-hello", 1), ("s-hello", 2), ("s-hours", 1), ("s-hours", 2)]
    first = plan["conversations"][0]
    assert first["file"] == "sms/orders/R01/s-hello-a1.json"
    brief = (env.folder / first["brief"]).read_text()
    assert first["brief"] == "sms/orders/R01/brief-s-hello-a1.md"
    assert "1. Hi, what are your hours?" in brief
    turn = ("sms-turn --ava orders --org test --round R01 --scenario s-hello --attempt 1 "
            "--text='TEXT'")  # fmt: skip
    assert turn in brief
    assert "sms-close --ava orders --org test --round R01 --scenario s-hello --attempt 1 " in brief
    assert "cd /tool && uv run th NORTHWIND-SMS-01 sms-turn" in brief
    text = "\n".join(lines)
    assert "SMS round R01 of orders in test: played, 4 conversations" in text
    assert str(env.folder / first["brief"]) in text
    assert not sms_files.file_of(env.folder, "orders", "R01", "s-hello", 1).exists()


def test_a_scripted_round_writes_no_brief_and_names_sms_play(tmp_path):
    env = Env(tmp_path)
    lines = env.open(scripted=True)
    plan = env.plan()
    assert plan["mode"] == "scripted"
    assert all(c["brief"] is None for c in plan["conversations"])
    assert plan["conversations"][1]["lines"] == ["When do you open on Saturday?", "And on Sunday?"]
    assert not list((env.folder / "sms" / "orders" / "R01").glob("*.md"))
    text = "\n".join(lines)
    assert "scripted, 2 conversations" in text and "sms-play --ava orders --org test" in text


def test_only_chooses_the_scenarios_and_a_second_round_is_the_next(tmp_path):
    env = Env(tmp_path)
    env.open(only=["s-hours"])
    assert [c["scenarioId"] for c in env.plan()["conversations"]] == ["s-hours"]
    env.open()
    assert sms_files.rounds(env.folder, "orders") == ["R01", "R02"]
    with pytest.raises(SmsRefused, match="no scenario s-nope"):
        env.open(only=["s-nope"])


def test_a_round_is_refused_when_sms_testing_is_not_on(tmp_path):
    env = Env(tmp_path, project=named(bare()))
    with pytest.raises(ValueError, match="sms-enable"):
        env.open()
    assert sms_files.rounds(env.folder, "orders") == []
    assert env.org.writes() == []


def test_a_round_is_refused_when_the_ava_changed_since_it_was_named(tmp_path):
    env = Env(tmp_path)
    env.org.published = {"version": "4.0", "definition": {"tools": [{"name": "lookup"}]}}
    with pytest.raises(ValueError, match="changed since it was named"):
        env.open()
    assert sms_files.rounds(env.folder, "orders") == []


def test_a_round_is_refused_when_the_bot_flow_no_longer_calls_the_ava(tmp_path):
    env = Env(tmp_path)
    env.org.calls_ava = {}
    with pytest.raises(ValueError, match="no longer carries this test"):
        env.open()
    assert sms_files.rounds(env.folder, "orders") == []


# --- sms-turn ----------------------------------------------------------------------------------


def test_the_first_text_opens_the_conversation_and_says_what_came_back(tmp_path):
    env = Env(tmp_path)
    env.open()
    shown = env.turn("Hi, when are you open?")
    assert shown == {"turn": 1, "replies": [REPLY], "ended": False, "handedOff": False,
                     "turnsLeft": sms_caller.TURN_LIMIT - 1}  # fmt: skip
    sent = [args for tool, args in env.org.calls if tool == "send_open_message"]
    assert sent[0]["integrationId"] == "int-1" and sent[0]["text"] == "Hi, when are you open?"
    held = env.file()
    assert held["customerId"] == sent[0]["customerId"]
    assert "s-hello" in held["customerId"] and "a1" in held["customerId"]
    assert held["conversationId"] == "conv-1" and held["state"] == "open"
    assert held["turns"][0]["replies"] == [REPLY] and held["started"]
    shown = env.turn("And Saturday?")
    assert shown["turn"] == 2 and shown["replies"] == [REPLY] and shown["turnsLeft"] == 10
    assert len({args["customerId"] for tool, args in env.org.calls
                if tool == "send_open_message"}) == 1  # fmt: skip


def test_an_ava_that_ends_or_hands_off_says_so(tmp_path):
    env = Env(tmp_path)
    env.open()
    assert env.turn(f"ok {END_ON}")["ended"] is True
    assert env.file()["state"] == "ended"
    assert env.turn(f"I want {HAND_OFF_ON}", scenario="s-hours")["handedOff"] is True
    assert env.file("s-hours")["state"] == "handed off"


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("", "empty"),
        ("x" * 321, "320"),
        ("my card is 4111 1111 1111 1111", "payment card number"),
    ],
)
def test_a_text_that_may_not_be_sent_is_refused_and_nothing_is_sent(tmp_path, text, said):
    env = Env(tmp_path)
    env.open()
    with pytest.raises(SmsRefused, match=said) as refused:
        env.turn(text)
    assert "1111" not in str(refused.value)
    assert env.org.writes() == []


def test_a_turn_is_refused_past_the_limit_on_a_closed_conversation_and_in_a_scripted_round(
    tmp_path,
):
    env = Env(tmp_path)
    env.open()
    for n in range(sms_caller.TURN_LIMIT):
        shown = env.turn(f"text {n}")
    assert shown["turnsLeft"] == 0
    sent = len(env.org.writes())
    with pytest.raises(SmsRefused, match="turn-limit"):
        env.turn("one more")
    env.close("turn-limit")
    with pytest.raises(SmsRefused, match="closed"):
        env.turn("hello?")
    assert len(env.org.writes()) == sent + 1  # the end only
    env.open(scripted=True)
    with pytest.raises(SmsRefused, match="scripted"):
        env.turn("hi", round_id="R02")


def test_an_ended_conversation_takes_no_more_texts(tmp_path):
    env = Env(tmp_path)
    env.open()
    env.turn(f"ok {END_ON}")
    with pytest.raises(SmsRefused, match="sms-close"):
        env.turn("still there?")


def test_an_unknown_round_or_conversation_is_refused(tmp_path):
    env = Env(tmp_path)
    env.open()
    with pytest.raises(SmsRefused, match="R07"):
        env.turn("hi", round_id="R07")
    with pytest.raises(SmsRefused, match="s-hello, attempt 1"):
        env.turn("hi", scenario="s-nope")
    with pytest.raises(SmsRefused, match="attempt"):
        env.turn("hi", attempt=2)


def test_a_text_that_could_not_be_sent_is_a_note_and_no_turn(tmp_path):
    env = Env(tmp_path, org=FakeSmsOrg(fail={"send_open_message"}))
    env.open()
    with pytest.raises(sms_play.NotSent, match="could not be sent"):
        env.turn("hi")
    held = env.file()
    assert held["turns"] == [] and "could not be sent" in held["notes"][0]


def test_a_second_turn_of_the_same_conversation_at_once_is_refused(tmp_path):
    env = Env(tmp_path)
    env.open()
    path = sms_files.file_of(env.folder, "orders", "R01", "s-hello", 1)
    with sms_files.conversation_lock(path), pytest.raises(SmsRefused, match="at once"):
        env.turn("hi")
    with sms_files.conversation_lock(sms_files.file_of(env.folder, "orders", "R01", "s-hours", 1)):
        assert env.turn("hi")["turn"] == 1  # another conversation is free


# --- sms-close ---------------------------------------------------------------------------------


def test_close_ends_an_open_conversation_and_records_the_stop(tmp_path):
    env = Env(tmp_path)
    env.open()
    env.turn("hi")
    lines = env.close("gave-up", why="it went in circles")
    ended = [args for tool, args in env.org.calls if tool == "end_message_conversation"]
    assert ended == [{"integrationId": "int-1", "conversationId": "conv-1", "confirm": True}]
    held = env.file()
    assert (held["state"], held["stopped"], held["customerStop"]) == (
        "closed",
        "gave-up",
        "gave-up",
    )
    assert held["why"] == "it went in circles" and held["ended"]
    assert "s-hello, attempt 1" in lines[0] and "gave-up" in lines[0]
    with pytest.raises(SmsRefused, match="already closed"):
        env.close()


def test_close_after_the_ava_ended_sends_nothing_and_keeps_the_avas_end(tmp_path):
    env = Env(tmp_path)
    env.open()
    env.turn(f"ok {END_ON}")
    env.close("done")
    assert "end_message_conversation" not in env.org.tools()
    held = env.file()
    assert (held["state"], held["stopped"], held["customerStop"]) == ("closed", "ended", "done")


def test_close_after_a_hand_off_ends_it_so_nothing_waits_in_a_queue(tmp_path):
    env = Env(tmp_path)
    env.open()
    env.turn(f"I want {HAND_OFF_ON}")
    env.close("done")
    assert env.org.tools().count("end_message_conversation") == 1
    assert env.file()["stopped"] == "handed off"


def test_close_of_a_conversation_never_texted_reaches_no_org(tmp_path):
    env = Env(tmp_path)
    env.open()
    env.org.calls.clear()
    env.close("gave-up", scenario="s-hours")
    assert env.org.calls == []
    held = env.file("s-hours")
    assert held["state"] == "closed" and held["conversationId"] is None
    with pytest.raises(SmsRefused, match="--stop"):
        env.close("maybe")


def test_an_end_that_fails_is_a_note(tmp_path):
    env = Env(tmp_path, org=FakeSmsOrg(fail={"end_message_conversation"}))
    env.open()
    env.turn("hi")
    lines = env.close()
    assert env.file()["state"] == "closed"
    assert "could not be ended" in env.file()["notes"][-1] and any("could not" in x for x in lines)


# --- sms-play ----------------------------------------------------------------------------------


def test_play_sends_each_line_word_for_word_then_ends_the_conversation(tmp_path):
    env = Env(tmp_path)
    env.open(scripted=True)
    lines, sent_all = env.play()
    assert sent_all is True
    sent = [args["text"] for tool, args in env.org.calls if tool == "send_open_message"]
    assert sent == ["Hi, what are your hours?", "When do you open on Saturday?", "And on Sunday?"]
    assert env.org.tools().count("end_message_conversation") == 2
    held = env.file("s-hours")
    assert (held["state"], held["stopped"]) == ("closed", "script done")
    assert [t["replies"] for t in held["turns"]] == [[REPLY], [REPLY]]
    assert held["mode"] == "scripted"
    assert any("s-hours, attempt 1: 2 texts sent" in line for line in lines)


def test_play_of_one_scenario_then_the_rest_skips_what_was_played(tmp_path):
    env = Env(tmp_path)
    env.open(scripted=True)
    env.play(scenario="s-hello")
    assert env.org.tools().count("send_open_message") == 1
    lines, _ = env.play()
    assert env.org.tools().count("send_open_message") == 3
    assert any("s-hello, attempt 1: played already" in line for line in lines)


def test_a_script_stops_where_the_ava_ended(tmp_path):
    ending = {"id": "s-end", "caller": [f"ok {END_ON}", "are you there?"], "expect": [SAYS]}
    env = Env(tmp_path, scenarios=(ending,))
    env.open(scripted=True)
    env.play()
    held = env.file("s-end")
    assert len(held["turns"]) == 1 and held["stopped"] == "ended"
    assert "end_message_conversation" not in env.org.tools()
    assert any("1 line not sent" in note for note in held["notes"])


def test_play_is_refused_in_a_played_round_and_a_send_failure_exits_as_not_all_sent(tmp_path):
    env = Env(tmp_path)
    env.open()
    with pytest.raises(SmsRefused, match="played"):
        env.play()
    failing = Env(tmp_path / "b", org=FakeSmsOrg(fail={"send_open_message"}))
    failing.open(scripted=True)
    lines, sent_all = failing.play()
    assert sent_all is False
    assert failing.file()["stopped"] == "send failed"


def test_a_text_an_interrupt_cut_short_is_followed_by_the_same_customer(tmp_path):
    org = FakeSmsOrg()
    env = Env(tmp_path, org=org)
    env.open()
    org.interrupt_on = "get_message_conversation"
    with pytest.raises(KeyboardInterrupt):
        env.turn("hi")
    first = env.file()["customerId"]
    assert first is not None and env.file()["turns"] == []
    org.interrupt_on = None
    env.turn("hello again")
    sent = [args["customerId"] for tool, args in org.calls if tool == "send_open_message"]
    assert sent == [first, first] and env.file()["conversationId"] == "conv-1"


def test_a_card_number_in_the_golden_test_set_is_refused_without_naming_it(tmp_path):
    card = {"id": "s-card", "caller": ["My card is 4111 1111 1111 1111"], "expect": [SAYS]}
    env = Env(tmp_path, scenarios=(HELLO, card))
    with pytest.raises(ValueError) as refused:
        env.open()
    assert "1111" not in str(refused.value)
    assert sms_files.rounds(env.folder, "orders") == []


# --- which AVA version the bot flow calls -------------------------------------------------------


def _pinned(env, version):
    env.org.calls_ava[BOT] = [{**a, "version": version} for a in env.org.calls_ava[BOT]]


def _lines(env, kind, latest="3.0"):
    setup = {"botFlow": {"id": BOT, "name": "Northwind Concierge Bot", "kind": kind}}
    return sms_flows.version_lines(env.session(), setup, (TARGET, "Northwind Concierge"), latest)


def test_a_digital_bot_flow_that_calls_an_older_version_is_warned_of_before_any_text(tmp_path):
    # Arrange: the AVA's latest ProductionReady version is 3.0; the digital bot flow names 2.0
    env = Env(tmp_path)
    _pinned(env, "2.0")

    # Act
    lines, calls = _lines(env, "digitalbot")

    # Assert
    assert lines == [
        "  warning: the bot flow Northwind Concierge Bot (published 2.0) calls Northwind "
        "Concierge version 2.0, not 3.0, its latest ProductionReady version: these texts test "
        "2.0. To test 3.0, the bot flow's owner republishes it with its Call Agentic Virtual "
        "Agent actions on 3.0."
    ]
    assert calls == ["2.0"]


def test_a_voice_bot_flow_naming_an_older_version_is_noted_never_warned(tmp_path):
    # Arrange: on a voice bot flow the version named may be a label only (calls run the latest)
    env = Env(tmp_path)
    _pinned(env, "2.0")

    # Act
    text = "\n".join(env.open())

    # Assert
    assert "warning:" not in text
    assert (
        "note: the bot flow Northwind Concierge Bot (published 2.0) names Northwind Concierge "
        "version 2.0, not 3.0; on a voice bot flow that may be a label only (calls run the latest "
        "version), so the read-back says which version the texts reached"
    ) in text
    assert env.plan()["botFlowCalls"] == ["2.0"]
    assert env.org.writes() == []


def test_a_pin_that_is_no_version_number_is_never_warned_of(tmp_path):
    # Arrange
    env = Env(tmp_path)
    _pinned(env, "latest")

    # Act
    lines, _ = _lines(env, "digitalbot")

    # Assert
    assert lines == [
        "  the bot flow Northwind Concierge Bot (published 2.0) names Northwind Concierge version "
        "latest; the read-back says which version the texts reached"
    ]


def test_a_bot_flow_that_calls_the_latest_version_says_so(tmp_path):
    # Arrange
    env = Env(tmp_path)
    _pinned(env, "3")  # written another way, the same version

    # Act
    text = "\n".join(env.open())

    # Assert
    assert "calls Northwind Concierge version 3, its latest ProductionReady version" in text
    assert "warning:" not in text


def test_a_bot_flow_whose_version_cannot_be_read_is_said_and_never_assumed(tmp_path):
    # Arrange
    env = Env(tmp_path)
    env.org.configuration_error = "configuration unavailable"
    setup = {"botFlow": {"id": BOT, "name": "Northwind Concierge Bot"}}

    # Act
    lines, calls = sms_flows.version_lines(
        env.session(), setup, (TARGET, "Northwind Concierge"), "3.0"
    )

    # Assert
    assert calls == []
    assert (
        "which version of Northwind Concierge the bot flow Northwind Concierge Bot calls "
        "could not be read" in lines[0]
    )
    assert "the read-back says which version the texts reached" in lines[0]
