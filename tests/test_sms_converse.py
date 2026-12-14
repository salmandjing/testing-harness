"""Tests for one customer text of an SMS conversation (sms_converse): a fresh customer id per
scenario and attempt, the text sent through send_open_message, the AVA's replies read by polling
get_message_conversation until it has answered and gone quiet, the conversation ended or was
handed off, or the turn timed out; the turn in the voice checks' shape; and
end_message_conversation for a conversation still open. A fake org answers on a fake clock."""

import re
from datetime import UTC, datetime, timedelta

from testing_harness import sms_converse
from testing_harness.harness.client import HarnessError
from testing_harness.sms_converse import Clock, end, interval, send_text

START = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds

    def wall(self) -> datetime:
        return START + timedelta(seconds=self.t)

    def clock(self) -> Clock:
        return Clock(now=self.now, sleep=self.sleep, wall=self.wall)


class FakeOrg:
    """An Open Messaging conversation. `answers[n]` is what the AVA sends after the n-th text: a
    list of (seconds after the text, words); `end_after` ends the conversation once that text's
    answers are all out; `hand_off_after` adds a queue participant instead."""

    def __init__(self, clock, answers, *, end_after=None, hand_off_after=None, fail_reads=0):
        self.clock, self.answers = clock, answers
        self.end_after, self.hand_off_after = end_after, hand_off_after
        self.fail_reads = fail_reads
        self.sent: list[dict] = []
        self.messages: list[tuple[float, dict]] = []
        self.ended: list[dict] = []
        self.closed = False
        self.fail_end: Exception | None = None

    def __call__(self, tool: str, args: dict) -> dict:
        return getattr(self, tool)(args)

    def send_open_message(self, args):
        n = len(self.sent)
        self.sent.append(args)
        at = self.clock.t
        self.messages.append((at, {"id": f"in{n}", "direction": "inbound", "text": args["text"]}))
        for k, (delay, words) in enumerate(self.answers[n] if n < len(self.answers) else []):
            self.messages.append(
                (at + delay, {"id": f"out{n}.{k}", "direction": "outbound", "text": words})
            )
        return {"messageId": f"in{n}", "conversationId": "conv-1", "sentAt": _iso(at)}

    def _out_by(self, n: int) -> float:
        due = [t for t, m in self.messages if m["id"].startswith(f"out{n}.")]
        return max(due, default=float("inf"))

    def get_message_conversation(self, args):
        if self.fail_reads:
            self.fail_reads -= 1
            raise HarnessError("HTTP 503 from Genesys")
        now = self.clock.t
        shown = [{**m, "at": _iso(t)} for t, m in sorted(self.messages, key=lambda p: p[0])
                 if t <= now]  # fmt: skip
        ended = self.closed or (self.end_after is not None and now >= self._out_by(self.end_after))
        handed = self.hand_off_after is not None and now >= self._out_by(self.hand_off_after)
        people = [{"purpose": "customer", "state": "disconnected" if ended else "connected"}]
        if handed:
            people.append({"purpose": "acd", "state": "connected"})
        return {"conversationId": "conv-1", "ended": ended, "participants": people,
                "messages": shown}  # fmt: skip

    def end_message_conversation(self, args):
        self.ended.append(args)
        if self.fail_end is not None:
            raise self.fail_end
        self.closed = True
        return {"ended": True, "already": False}


def _iso(seconds: float) -> str:
    return (START + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def _send(org, clock, text="hi", *, conversation_id=None, seen=frozenset()):
    return send_text(
        org, integration_id="int-1", customer_id="sms-s-move-a1-abc", text=text,
        conversation_id=conversation_id, seen=seen, clock=clock.clock(),
    )  # fmt: skip


def test_a_text_is_sent_and_every_reply_read():
    clock = FakeClock()
    org = FakeOrg(clock, [[(2, "Sure."), (3, "Which day suits?")]])
    sent = _send(org, clock, "I need to move my appointment")
    assert org.sent == [{"integrationId": "int-1", "customerId": "sms-s-move-a1-abc",
                         "text": "I need to move my appointment"}]  # fmt: skip
    assert sent.conversation_id == "conv-1" and sent.error is None and sent.over is None
    turn = sent.turn
    assert turn["user"] == "I need to move my appointment"
    assert turn["replies"] == ["Sure.", "Which day suits?"]
    assert turn["reply"] == "Sure. Which day suits?"
    assert turn["ms"] == 2000 and turn["next"] == "WaitForInput"
    assert turn["calls"] == [] and turn["results"] == []
    assert turn["messageIds"] == {"inbound": "in0", "outbound": ["out0.0", "out0.1"]}
    assert sent.note is None


def test_messages_seen_before_are_not_read_again():
    clock = FakeClock()
    org = FakeOrg(clock, [[(2, "Hello")], [(2, "Moved.")]])
    first = _send(org, clock)
    second = _send(org, clock, "Thursday", conversation_id="conv-1",
                   seen=frozenset(first.turn["messageIds"]["outbound"]))  # fmt: skip
    assert second.turn["replies"] == ["Moved."]


def test_a_reply_is_taken_once_the_ava_has_been_quiet():
    clock = FakeClock()
    org = FakeOrg(clock, [[(2, "One"), (2 + sms_converse.QUIET_SECONDS - 1, "Two")]])
    assert _send(org, clock).turn["replies"] == ["One", "Two"]


def test_the_end_of_the_conversation_is_said_and_marks_the_exit():
    clock = FakeClock()
    org = FakeOrg(clock, [[(2, "Thanks for texting. Goodbye.")]], end_after=0)
    sent = _send(org, clock)
    assert sent.over == sms_converse.ENDED
    assert sent.turn["next"] == "Exit"


def test_a_hand_off_to_a_queue_is_said():
    clock = FakeClock()
    org = FakeOrg(clock, [[(2, "Let me get you to someone.")]], hand_off_after=0)
    sent = _send(org, clock)
    assert sent.over == sms_converse.HANDED_OFF
    assert sent.turn["next"] == "Exit"


def test_a_slow_ava_is_a_note_not_a_raise():
    clock = FakeClock()
    org = FakeOrg(clock, [[(sms_converse.TURN_TIMEOUT_SECONDS + 30, "late")]])
    sent = _send(org, clock)
    assert sent.turn["replies"] == [] and sent.turn["reply"] == ""
    assert "sent nothing within" in sent.note and "text" in sent.note


def test_a_read_that_fails_for_a_while_is_retried():
    clock = FakeClock()
    org = FakeOrg(clock, [[(2, "Hello")]], fail_reads=2)
    assert _send(org, clock).turn["reply"] == "Hello"


def test_a_read_that_never_works_is_a_note():
    clock = FakeClock()
    org = FakeOrg(clock, [[(2, "Hello")]], fail_reads=10_000)
    sent = _send(org, clock)
    assert sent.turn["replies"] == []
    assert "could not be read" in sent.note and "HTTP 503" in sent.note


def test_a_send_that_fails_sends_nothing_and_says_why():
    clock = FakeClock()

    def refuse(tool, args):
        raise HarnessError("HTTP 400: bad integration")

    sent = _send(refuse, clock)
    assert sent.turn is None and sent.conversation_id is None
    assert "bad integration" in sent.error


def test_the_customer_id_is_fresh_per_scenario_and_attempt_and_well_formed():
    made = sms_converse.customer_id("s-move", 2, "abc123")
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", made)
    assert "s-move" in made and "a2" in made
    odd = sms_converse.customer_id("ü" * 100 + " x/y", 3, "f00d")
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", odd)


def test_end_ends_an_open_conversation_and_a_failure_is_a_note():
    clock = FakeClock()
    org = FakeOrg(clock, [])
    assert end(org, "int-1", "conv-1") is None
    assert org.ended == [{"integrationId": "int-1", "conversationId": "conv-1", "confirm": True}]
    org.fail_end = HarnessError("HTTP 403 from Genesys")
    assert (
        end(org, "int-1", "conv-1") == "the conversation could not be ended: HTTP 403 from Genesys"
    )


def test_the_interval_spans_the_conversations():
    files = [{"started": "2026-12-11T10:01:00Z", "ended": "2026-12-11T10:03:00Z"},
             {"started": "2026-12-11T10:00:00Z", "ended": "2026-12-11T10:02:00Z"},
             {"started": None, "ended": None}]  # fmt: skip
    assert interval(files) == ("2026-12-11T09:59:00Z", "2026-12-11T10:33:00Z")  # padded
