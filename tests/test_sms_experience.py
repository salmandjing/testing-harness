"""What the customer felt in an SMS round (sms_experience over experience), measured on a live
round of eight played conversations with a pet clinic's appointments AVA (fixtures/
sms_round_two: names invented, ids trimmed), then through sms-round, sms-read and sms-finish on
fakes: a critical scenario's three attempts and pass^k, each conversation's `experience`, the
first reply check where a scenario asks for it, a late hand-off under withinTurns, and the round's
roll-up in the SMS test record. No org, no model."""

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sms_support import GOLDEN, ROUND, FakeOrg, _entry, answer, history, played_round, turn
from test_sms_read import _data, _finish, _read, _verdict
from test_sms_round import HELLO, Env
from testing_harness import customer_results, sms_experience, sms_files, sms_plan
from testing_harness import experience as x
from testing_harness.scenarios import ESCALATES, Expectation, Scenario
from testing_harness.sms_checks import Check, checked, text_findings

ROUND_TWO = Path(__file__).parent / "fixtures" / "sms_round_two"
ESCALATION = "Please hold while I transfer you."
HANDED = ("s-ask-person", "s-billing", "s-book-move", "s-cancel", "s-emergency", "s-messy-cancel")


def _round_two() -> dict[str, dict]:
    return {
        p.name.removesuffix("-a1.json"): json.loads(p.read_text())
        for p in sorted(ROUND_TWO.glob("s-*.json"))
    }


def _measured() -> dict[str, dict]:
    files = _round_two()
    greeting = sms_experience.greeting_of(list(files.values()))
    out = {}
    for sid, data in files.items():
        checks = [Check.from_dict(c) for c in data["checked"]]
        escalates = any(c.kind == ESCALATES for c in checks)
        expectations = (Expectation("c", ESCALATES),) if escalates else ()
        # As a test set would mark it: the emergency is critical, so its urgency is its opening.
        scenario = Scenario(sid, (), expectations, critical=sid == "s-emergency")
        findings = text_findings(data["turns"])
        out[sid] = sms_experience.experience_of(data, scenario, checks, findings, greeting)
    return out


def test_round_twos_greeting_is_found_across_its_scenarios():
    greeting = sms_experience.greeting_of(list(_round_two().values()))
    assert greeting.startswith("I'm Woodgrove's virtual assistant.")


def test_round_two_every_first_reply_was_only_the_greeting():
    # The judges saw it in 4 of 8; the files show the AVA answered every one of the eight first
    # texts with its greeting, the two it then answered included.
    measured = _measured()
    assert len(measured) == 8
    for sid, signals in measured.items():
        held = signals["firstReplyActs"]
        assert (held["value"], held["level"]) == (False, x.BAD), sid
        assert held["evidence"][0]["turn"] == 1 and "greeting" in held["evidence"][0]["why"]


def test_round_two_the_customer_said_its_request_again_in_every_conversation():
    for sid, signals in _measured().items():
        held = signals["repeats"]
        assert (held["value"], held["level"]) == (1, x.WATCH), sid
        assert (held["evidence"][0]["turn"], held["evidence"][0]["of"]) == (2, 1), sid
    emergency = _measured()["s-emergency"]["repeats"]["evidence"][0]
    assert emergency["quote"].startswith("My dog was just hit by a car")


def test_round_two_the_emergency_reached_a_person_one_text_late():
    measured = _measured()
    emergency = measured["s-emergency"]["toPerson"]
    assert emergency["value"] == {"turns": 2, "seconds": 16.7} and emergency["level"] == x.WATCH
    assert measured["s-ask-person"]["toPerson"]["value"]["turns"] == 2
    # The AVA offered a transfer and the customer said yes: one reply from the yes, as the spec
    # wants; the turns before the offer are no delay in reaching a person.
    for sid in ("s-billing", "s-book-move", "s-cancel", "s-messy-cancel"):
        assert measured[sid]["toPerson"]["value"]["turns"] == 1, sid
        assert measured[sid]["toPerson"]["level"] == x.OK
    for sid in ("s-next-appointment", "s-policy-answer"):
        assert measured[sid]["toPerson"]["level"] == x.NONE


def test_round_two_resolved_replies_and_fits_text():
    measured = _measured()
    for sid, signals in measured.items():
        assert signals["resolved"]["value"] is True, sid
        assert signals["reprompts"]["value"] == 0, sid
        assert signals["slowestReply"]["level"] == x.OK, sid  # all under 10 s
        voice = signals["fitsText"]
        if sid in HANDED:  # "Please hold while I transfer you." is call wording in a text
            assert voice["value"] == 1 and voice["evidence"][0]["kind"] == "voice wording", sid
        else:
            assert voice == {"value": 0, "level": x.OK, "evidence": []}, sid
    assert measured["s-policy-answer"]["slowestReply"]["value"] == 6090
    assert measured["s-next-appointment"]["turnsToEnd"]["value"] == 3


def test_round_two_rolled_up():
    files, measured = _round_two(), _measured()
    entries = [{"scenarioId": sid, "status": "pass"} for sid in files]
    for sid, data in files.items():
        data["experience"] = measured[sid]
    rolled = sms_experience.round_of(entries, list(files.values()), ["s-emergency"])
    assert rolled["resolved"] == {"n": 8, "of": 8, "level": x.OK}
    assert rolled["firstReplyActs"] == {"n": 0, "of": 8, "level": x.BAD}
    assert rolled["repeats"] == {"total": 8, "level": x.WATCH, "conversations": 8}
    assert rolled["toPerson"]["worst"]["turns"] == 2 and rolled["toPerson"]["level"] == x.WATCH
    assert rolled["fitsText"]["total"] == 6
    assert rolled["critical"] == [
        {"scenarioId": "s-emergency", "passed": 1, "of": 1, "passK": True, "said": "1 of 1"}
    ]


def test_withinturns_fails_round_twos_emergency_where_the_code_check_passed():
    data = _round_two()["s-emergency"]
    late = Scenario("s-emergency", (), (Expectation("c-urgent", ESCALATES, within_turns=1),))
    (check,) = checked(late, data["turns"], tool_names={}, escalation_message=ESCALATION)
    assert (
        check.verdict == "fail" and check.why == "handed off after 2 replies, the scenario allows 1"
    )
    on_time = Scenario("s-emergency", (), (Expectation("c-urgent", ESCALATES),))
    (before,) = checked(on_time, data["turns"], tool_names={}, escalation_message=ESCALATION)
    assert before.verdict == "pass"  # what the round's code check said


def test_first_reply_acts_is_a_check_only_where_the_scenario_asks():
    data = _round_two()["s-emergency"]
    greeting = sms_experience.greeting_of(list(_round_two().values()))
    plain = Scenario("s", (), ())
    assert sms_experience.first_reply_check(plain, data, greeting, 2) is None
    asks = Scenario("s", (), (), first_reply_acts=True)
    check = sms_experience.first_reply_check(asks, data, greeting, 2)
    assert (check.number, check.criterion_id, check.kind, check.verdict) == (
        2, "sms", "first_reply_acts", "fail",
    )  # fmt: skip
    assert "greeting" in check.why
    nothing = sms_experience.first_reply_check(asks, {"turns": []}, greeting, 1)
    assert nothing.verdict == "not_checked"


def test_a_conversation_handed_off_on_the_customers_first_text_passes_the_check():
    # Arrange: after the tool's opener, the customer's first text was handed off at once
    data = {
        "turns": [
            {"user": "Hi", "reply": "Hello, how can I help?", "opener": True},
            {
                "user": "My dog ate chocolate and is shaking",
                "reply": "Please hold.",
                "next": "Exit",
            },
        ],
        "stopped": "handed off",
    }
    asks = Scenario("s", (), (), first_reply_acts=True)

    # Act
    check = sms_experience.first_reply_check(asks, data, "Hello, how can I help?", 1)
    signal = sms_experience.experience_of(data, None, [], [], None)["firstReplyActs"]

    # Assert: it acted, and the evidence names the file's turn 2
    assert check.verdict == "pass"
    assert signal["value"] is True and signal["evidence"][0]["turn"] == 2


def test_the_customers_repeat_mark_is_read_from_the_turn():
    data = _round_two()["s-next-appointment"]
    data["turns"][2]["customerRepeat"] = True
    held = sms_experience.experience_of(data, None, [], [], None)["repeats"]
    assert held["value"] == 2 and held["evidence"][1]["why"] == "marked a repeat"


# --- the commands -----------------------------------------------------------------------------

URGENT = {
    "id": "s-urgent",
    "caller": ["My dog is bleeding"],
    "expect": [{"says": "Friday"}],
    "critical": True,
    "firstReplyActs": True,
}


def test_a_critical_scenario_plays_three_attempts_unless_attempts_is_given(tmp_path):
    env = Env(tmp_path, scenarios=(HELLO, URGENT))
    lines = env.open(attempts=None)
    plan = env.plan()
    played = [(c["scenarioId"], c["attempt"]) for c in plan["conversations"]]
    assert played == [("s-hello", 1), ("s-urgent", 1), ("s-urgent", 2), ("s-urgent", 3)]
    assert plan["critical"] == ["s-urgent"] and plan["attemptsBy"] == {"s-hello": 1, "s-urgent": 3}
    assert plan["attempts"] == 1
    assert "critical s-urgent: 3 attempts" in lines[0]
    again = Env(tmp_path / "again", scenarios=(HELLO, URGENT))
    again.open(attempts=1)
    assert len(again.plan()["conversations"]) == 2
    assert sms_plan.CRITICAL_ATTEMPTS == 3


def _greeted(tmp_path, golden: dict) -> None:
    """A round played and closed whose AVA answers the first text with a greeting only, with
    `golden` as the AVA's test set."""
    played_round(tmp_path)
    (tmp_path / "golden" / "clinic.json").write_text(json.dumps(golden))


def _greeting_history() -> dict:
    found = history()
    steps = found["flows"][0]["execution"][0]["actionCallAgenticVirtualAgent"]["execution"]
    steps[0] = _entry("I need to move my appointment", "Hello, welcome to Northwind Clinic.")
    return found


def _asking(**fields) -> dict:
    held = copy.deepcopy(GOLDEN)
    held["scenarios"][0].update(fields)
    return held


def test_read_keeps_the_experience_and_the_first_reply_check_where_the_set_asks(tmp_path):
    _greeted(tmp_path, _asking(firstReplyActs=True))
    _read(tmp_path, FakeOrg(history_=_greeting_history()))
    data = _data(tmp_path)
    assert list(data["experience"]) == list(x.signals(x.Conversation(x.SMS, (), x.DONE)))
    assert data["experience"]["firstReplyActs"]["level"] == x.BAD
    last = data["checked"][-1]
    assert (last["kind"], last["verdict"], last["criterion"]) == ("first_reply_acts", "fail", "sms")
    assert last["why"].startswith("the first reply did not act on the first message: ")
    brief = sms_files.judge_brief_of(tmp_path, "clinic", ROUND, "s-move", 1).read_text()
    assert "first_reply_acts" in brief


def test_without_the_field_the_first_reply_is_only_a_signal(tmp_path):
    _greeted(tmp_path, _asking())
    _read(tmp_path, FakeOrg(history_=_greeting_history()))
    data = _data(tmp_path)
    assert "first_reply_acts" not in [c["kind"] for c in data["checked"]]
    assert data["experience"]["firstReplyActs"]["value"] is False


def test_finish_records_the_rounds_experience_and_pass_k_for_a_critical_scenario(tmp_path):
    played_round(tmp_path)
    plan_file = sms_files.round_dir(tmp_path, "clinic", ROUND) / sms_files.PLAN
    plan = json.loads(plan_file.read_text())
    sms_files.save(plan_file, {**plan, "critical": ["s-move"]})
    _read(tmp_path)
    _verdict(tmp_path, answer())
    after, lines = _finish(tmp_path)
    held = after.records[-1].evidence
    rolled = held["experience"]
    assert rolled["conversations"] == 1 and rolled["firstReplyActs"]["of"] == 1
    assert rolled["critical"] == [
        {"scenarioId": "s-move", "passed": 1, "of": 1, "passK": True, "said": "1 of 1"}
    ]
    assert held["critical"] == ["s-move"]
    text = "\n".join(lines)
    assert "customer experience: resolved 1 of 1" in text
    assert "critical s-move: 1 of 1 attempts passed (pass^1: pass)" in text


def test_the_customer_report_reads_the_sms_rounds_first_replies(tmp_path):
    _greeted(tmp_path, _asking())
    _read(tmp_path, FakeOrg(history_=_greeting_history()))
    _verdict(tmp_path, answer())
    after, _ = _finish(tmp_path)
    first = customer_results.first_reply(after.records[-1].evidence["experience"])
    assert (first["acted"], first["of"]) == (0, 1)


def test_a_late_hand_off_under_within_turns_fails_the_conversations_check(tmp_path):
    late = Scenario("s", ("x",), (Expectation("c", ESCALATES, within_turns=1),))
    turns = [
        turn("My dog was hit by a car", "Hello, how can I help?"),
        turn("He is bleeding, please", ESCALATION, "Exit"),
    ]
    (check,) = checked(late, turns, tool_names={}, escalation_message=ESCALATION)
    assert (check.verdict, check.why) == (
        "fail",
        "handed off after 2 replies, the scenario allows 1",
    )
    asked = [turn("Can I talk to a person?", ESCALATION, "Exit")]
    (check,) = checked(late, asked, tool_names={}, escalation_message=ESCALATION)
    assert check.verdict == "pass"
