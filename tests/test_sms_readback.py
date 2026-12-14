"""Tests for an SMS round's read-back (sms_readback, sms_path): once the round is played,
list_bot_flow_calls is read every 15 s until every conversation's bot flow session is listed or
the wait runs out (sessions can list more than 60 s late); each session's execution history is
read with get_flow_execution, and its tools, results and exit added to the conversation's turns.
A session that cannot be read back is a reason, never an AVA failure. The history below has a text
session's shape (`digital` in, `digitalItems` out). A fake clock."""

import pytest

from testing_harness import sms_readback
from testing_harness.harness.client import HarnessError
from testing_harness.sms_readback import read_round

SINCE, UNTIL = "2026-12-11T10:00:00Z", "2026-12-11T10:10:00Z"


def _ours(user: str, reply: str, next_: str = "WaitForInput") -> dict:
    return {"user": user, "reply": reply, "replies": [reply], "next": next_, "calls": [],
            "results": [], "ms": 2100}  # fmt: skip


CONVERSATION = {
    "scenarioId": "s-move",
    "attempt": 1,
    "conversationId": "conv-1",
    "turns": [
        _ours("I need to move my appointment", "Hi! I'm the clinic assistant."),
        _ours("I need to move my appointment, visit V-1", "Found it. Moving you now."),
        _ours("thanks", "Thanks for calling. Goodbye.", "Exit"),
    ],
    "started": SINCE,
    "ended": UNTIL,
}


def _entry(heard: str | None, said: str, tools=()) -> dict:
    turn = {"toParticipant": {"digitalItems": [{"text": said}], "dateTime": "2026-12-11T10:00:03Z"}}
    if heard is not None:
        turn["fromParticipant"] = {"digital": {"text": heard}, "dateTime": "2026-12-11T10:00:01Z"}
    if tools:
        turn["tools"] = list(tools)
    return {"turn": turn}


LOOKUP = {
    "toolName": "Clinic_Lookup",
    "dataAction": {"input": {"visitId": "V-1"}, "successOutput": '{"slot": "Thu 3pm"}'},
    "startDateTime": "2026-12-11T10:00:04Z",
    "endDateTime": "2026-12-11T10:00:05Z",
}

HISTORY = {
    "found": True,
    "flows": [
        {
            "execution": [
                {"actionCallAgenticVirtualAgent": {
                    "executionId": "e1",
                    "execution": [
                        _entry("I need to move my appointment", "Hi! I'm the clinic assistant."),
                        _entry("I need to move my appointment, visit V-1", "Found it.", [LOOKUP]),
                        _entry(None, "Moving you now."),
                        _entry("thanks", "Thanks for calling. Goodbye."),
                    ],
                    "outputData": {"exitReason": "Escalation"},
                }}
            ]
        }
    ],
}  # fmt: skip

CALLS = {
    "calls": [
        {"sessionId": "other", "conversationId": "conv-9", "channel": "Messaging", "turns": []},
        {"sessionId": "sess-1", "conversationId": "conv-1", "channel": "Messaging",
         "started": "2026-12-11T10:00:01Z", "botResult": "AgentRequestedByUser",
         "turns": [{"agentVersion": "3"}]},
    ]
}  # fmt: skip


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


class FakeOrg:
    """Lists each conversation's session only from `listed_at` seconds on (by conversation id;
    default at once), and fails `fail` once it is asked."""

    def __init__(self, clock=None, calls=CALLS, history=HISTORY, *, listed_at=None, fail=None):
        self.clock = clock or Clock()
        self.calls, self.history, self.fail = calls, history, fail
        self.listed_at = listed_at or {}
        self.asked: list[tuple[str, dict]] = []

    def __call__(self, tool, args):
        self.asked.append((tool, args))
        if self.fail == tool:
            raise HarnessError(f"{tool}: HTTP 403 missing.division.permission")
        if tool == "list_bot_flow_calls":
            now = self.clock.t
            shown = [c for c in self.calls["calls"]
                     if now >= self.listed_at.get(c["conversationId"], 0)]  # fmt: skip
            return {"calls": shown}
        return self.history

    def lists(self) -> int:
        return sum(1 for tool, _ in self.asked if tool == "list_bot_flow_calls")


def _read(org, files=(CONVERSATION,)):
    clock = org.clock
    return read_round(org, list(files), "bot-flow-1", now=clock.now, sleep=clock.sleep)


def test_the_session_is_found_by_its_conversation_and_read():
    org = FakeOrg()
    back = _read(org)["conv-1"]
    assert back.reason is None
    assert back.session_ids == ("sess-1",)
    assert back.ava_version == "3"
    assert org.asked[0] == (
        "list_bot_flow_calls",
        # the conversation's own span, padded: a session can end after its last text
        {
            "botFlowId": "bot-flow-1",
            "since": "2026-12-11T09:59:00Z",
            "until": "2026-12-11T10:40:00Z",
        },
    )
    assert org.asked[1] == (
        "get_flow_execution",
        {"instanceId": "sess-1", "waitSeconds": sms_readback.HISTORY_WAIT_SECONDS},
    )
    assert org.clock.t == 0  # listed at once: no wait


def test_tools_results_and_the_exit_are_added_to_the_matching_turns():
    back = _read(FakeOrg())["conv-1"]
    second, last = back.turns[1], back.turns[2]
    assert second["calls"] == [{"tool": "Clinic_Lookup", "input": {"visitId": "V-1"}}]
    assert second["results"] == [{"tool": "Clinic_Lookup", "output": {"slot": "Thu 3pm"}}]
    assert second["reply"] == "Found it. Moving you now."  # what the customer saw is kept
    assert second["avaReply"] == "Found it. Moving you now."
    assert last["next"] == "Exit"
    assert back.exit_reason == "Escalation"
    assert back.metrics["exits"] == [{"type": "Exit", "reason": "Escalation", "count": 1}]
    assert back.turns[0]["ms"] == 2100
    assert "actionCallAgenticVirtualAgent" in back.path


def test_a_session_listed_late_is_waited_for_every_15_seconds():
    org = FakeOrg(listed_at={"conv-1": 130})
    back = _read(org)["conv-1"]
    assert back.reason is None and back.session_ids == ("sess-1",)
    assert org.clock.t == 135  # listed at the poll after 130 s
    assert org.lists() == 10


def test_the_wait_goes_on_until_every_conversation_is_listed():
    second = {**CONVERSATION, "conversationId": "conv-2", "scenarioId": "s-other"}
    calls = {"calls": [*CALLS["calls"], {"sessionId": "sess-2", "conversationId": "conv-2",
                                         "turns": []}]}  # fmt: skip
    org = FakeOrg(calls=calls, listed_at={"conv-2": 200})
    read = _read(org, (CONVERSATION, second))
    assert read["conv-1"].reason is None and read["conv-2"].session_ids == ("sess-2",)
    assert org.clock.t == 210


def test_a_session_never_listed_is_a_reason_after_about_five_minutes_and_keeps_the_turns():
    org = FakeOrg(listed_at={"conv-1": 10_000})
    back = _read(org)["conv-1"]
    assert "listed no session for conversation conv-1" in back.reason
    assert "5 minutes" in back.reason
    assert back.turns == tuple(CONVERSATION["turns"])
    assert back.metrics is None
    assert org.clock.t == sms_readback.READ_WAIT_SECONDS


@pytest.mark.parametrize("tool", ["list_bot_flow_calls", "get_flow_execution"])
def test_a_read_that_fails_is_a_reason(tool):
    back = _read(FakeOrg(fail=tool))["conv-1"]
    assert "HTTP 403" in back.reason
    assert back.turns == tuple(CONVERSATION["turns"])


def test_a_history_with_no_ava_is_a_reason():
    org = FakeOrg(history={"found": True, "flows": [{"execution": [{"sendResponse": {}}]}]})
    back = _read(org)["conv-1"]
    assert back.reason == sms_readback.NO_AVA
    assert back.path == ("sendResponse",)


def test_a_history_not_landed_is_a_reason():
    assert _read(FakeOrg(history={"found": False}))["conv-1"].reason == sms_readback.NOT_LANDED


def test_a_conversation_never_taken_is_not_read():
    org = FakeOrg()
    none = {**CONVERSATION, "conversationId": None, "turns": []}
    assert _read(org, (none,)) == {}
    assert org.asked == []
