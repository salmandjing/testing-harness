"""The tool's own opener through a voice bot flow (sms_play): a scripted conversation texts "Hi"
first, marked as the tool's, because the AVA behind a voice bot flow answers whatever text opens a
conversation with its greeting alone (an SMS experiment, 2026-12-15). Every reader tells the opener
from the customer's texts. Names and numbers are made up."""

from sms_fakes import BOT, BOT_NAME, FakeSmsOrg, bare, named, set_up
from test_sms_round import Env
from testing_harness import (
    customer_sms,
    sms_experience,
    sms_finish,
    sms_gate,
    sms_judge_prompt,
    sms_report,
)
from testing_harness.scenarios import ESCALATES, Expectation
from testing_harness.sms_converse import OPENER

GREETING = "I'm Northwind's assistant. How can I help?"
OPENED = {"user": "Hi", "reply": GREETING, "replies": [GREETING], "next": "WaitForInput",
          "calls": [], "results": [], OPENER: True}  # fmt: skip
ASKED = {"user": "When is visit V-7?", "reply": "Rex's visit is on Friday.",
         "replies": ["Rex's visit is on Friday."], "next": "WaitForInput",
         "calls": [{"tool": "lookup", "input": {"visit": "V-7"}}], "results": []}  # fmt: skip
TRANSFER = "Please hold while I transfer you."


def _through(kind: str):
    return set_up(named(bare()), botFlow={"id": BOT, "name": BOT_NAME, "kind": kind})


def _sent(env: Env) -> list[str]:
    return [args["text"] for tool, args in env.org.calls if tool == "send_open_message"]


def test_through_a_voice_bot_flow_a_script_opens_with_the_tools_hi_marked_as_its_own(tmp_path):
    # Arrange
    env = Env(tmp_path, project=_through("bot"))
    opened = env.open(scripted=True)

    # Act
    lines, sent_all = env.play()

    # Assert: each conversation texts the opener, then its script word for word
    assert sent_all is True and env.plan()["botFlowKind"] == "bot"
    assert _sent(env) == [
        "Hi", "Hi, what are your hours?", "Hi", "When do you open on Saturday?", "And on Sunday?",
    ]  # fmt: skip
    assert [t.get(OPENER) for t in env.file("s-hours")["turns"]] == [True, None, None]
    assert any("s-hours, attempt 1: 3 texts sent, the first the tool's opener" in x for x in lines)
    assert any('2 lines, sent word for word after the tool\'s own "Hi"' in x for x in opened)


def test_a_digital_bot_flow_or_a_setup_that_names_no_kind_sends_the_script_alone(tmp_path):
    for number, project in enumerate((_through("digitalbot"), set_up(named(bare())))):
        env = Env(tmp_path / str(number), project=project)
        env.open(scripted=True)
        env.play()
        assert _sent(env)[0] == "Hi, what are your hours?"
        assert not any(t.get(OPENER) for t in env.file()["turns"])


def test_an_opener_the_org_would_not_take_sends_no_line_and_says_so(tmp_path):
    env = Env(tmp_path, project=_through("bot"), org=FakeSmsOrg(fail={"send_open_message"}))
    env.open(scripted=True)
    _, sent_all = env.play(scenario="s-hours")
    held = env.file("s-hours")
    assert sent_all is False and held["stopped"] == "send failed" and held["turns"] == []
    assert "2 lines not sent" in held["notes"]


def test_the_signals_read_the_customers_turns_and_name_the_files_turns():
    # Arrange: the opener got the greeting; the customer's first text got the lookup
    data = {"scenarioId": "s-visit", "turns": [OPENED, ASKED], "stopped": "script done"}

    # Act
    made = sms_experience.experience_of(data, None, [], [], GREETING)

    # Assert: the first reply is the one to the customer's first text, at the file's turn 2
    first = made["firstReplyActs"]
    assert first["value"] is True and first["evidence"][0]["turn"] == 2
    assert made["turnsToEnd"]["value"] == 1


def test_the_rounds_greeting_is_the_avas_answer_to_the_opener():
    files = [{"scenarioId": sid, "turns": [OPENED, ASKED]} for sid in ("s-visit", "s-hours")]
    assert sms_experience.greeting_of(files) == GREETING


def test_a_late_hand_off_is_counted_from_the_customers_first_text():
    # Arrange: an urgent first text handed off at once; the opener's greeting came before it
    urgent = {"user": "My dog ate chocolate and is shaking", "reply": TRANSFER, "next": "Exit"}
    expectation = Expectation("s-urgent.1", ESCALATES, within_turns=1)

    # Act
    why = sms_gate.judge(expectation, [OPENED, urgent], {}, TRANSFER)

    # Assert
    assert why == ""


def test_the_judge_is_told_the_opener_is_the_tools_and_why():
    shown = sms_judge_prompt.shown([OPENED, ASKED])
    assert "Turn 1: the test tool's own opener, not a customer text" in shown
    assert "Test tool: Hi" in shown and "Turn 2\nCustomer: When is visit V-7?" in shown


def test_the_reports_name_the_tool_as_the_openers_sender():
    thread = sms_report._thread([OPENED, ASKED], 1)
    assert thread.count(sms_report.OPENER_WHO) == 1 and thread.count(">customer<") == 1
    assert customer_sms.texts([OPENED, ASKED]) == [
        {"caller": "Hi", "ava": GREETING, OPENER: True},
        {"caller": "When is visit V-7?", "ava": "Rex's visit is on Friday."},
    ]


def test_a_fail_code_forced_is_printed_on_its_checks_never_beside_the_judges_quote():
    # Arrange: two checks forced Answer; the judge quoted turn 1 for the second of them
    forced = {
        "result": "answer", "verdict": "fail", "turn": 1, "quote": GREETING, "why": "both failed",
        "forcedBy": ["no reply said 'Goodbye from Northwind'", "the first reply did not act"],
    }  # fmt: skip
    judged = {"result": "answer", "verdict": "fail", "turn": 2, "quote": "Friday", "why": "wrong"}

    # Act / Assert
    assert sms_finish._why(forced) == (
        "no reply said 'Goodbye from Northwind'; the first reply did not act"
    )
    assert sms_finish._why(judged) == 'wrong (turn 2: "Friday")'
