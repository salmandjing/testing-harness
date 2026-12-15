"""One customer text of an SMS conversation: sent through the AVA's Open Messaging integration,
and the AVA's replies read by polling (replies take a few seconds, and are stored
`delivery-failed` because the reserved webhook refuses them; the conversation goes on regardless).
sms-turn sends one text a customer session wrote; sms-play sends a script's lines, one call each.

Each conversation has a customer id of its own (customer_id: the scenario, the attempt and a fresh
token), so no two share a Genesys conversation. One text (send_text): send_open_message, then
get_message_conversation every POLL_SECONDS until an AVA message arrived and no other followed for
QUIET_SECONDS (the AVA may send several), the conversation ended or was handed to a queue, or
TURN_TIMEOUT_SECONDS passed. A conversation still open when the customer stops is ended with
end_message_conversation (end), so the bot flow session closes and the read-back finds it whole,
and nothing waits in a queue; an end that fails is a note, never a raise.

The turn is the voice checks' turn shape (user, reply, next, calls, results, ms), with each
message's own text in `replies` and the message ids in `messageIds`; sms_readback adds the tools
and the exit from Architect's history. A turn marked OPENER is the tool's own first text, never
the customer's (sms_play): by_customer leaves it out. Nothing here raises for a slow AVA or a
failed org call (HarnessError): each is a note, or the send's error. The clock is injectable."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from testing_harness.harness.client import HarnessError, ToolInvoker

POLL_SECONDS = 1.0
QUIET_SECONDS = 5.0  # no further AVA message for this long: its answer is whole
TURN_TIMEOUT_SECONDS = 60.0  # from the text sent to an answer taken
_ID_HEAD = 40  # characters of the scenario id in a customer id
_UNSAFE = re.compile(r"[^A-Za-z0-9_-]+")
_HANDED_TO = frozenset({"acd", "agent"})
_EXIT, _WAITING = "Exit", "WaitForInput"

# How the AVA's side left a conversation (send_text's `over`), and why a script stopped early.
ENDED = "ended"
HANDED_OFF = "handed off"
NO_ANSWER = "no answer"
SEND_FAILED = "send failed"

# The tool's own first text through a voice bot flow (sms_play), and the key marking its turn.
OPENER_TEXT = "Hi"
OPENER = "opener"


def by_customer(turns: Sequence[Mapping]) -> list[Mapping]:
    """The turns the customer texted: all but the tool's own opener."""
    return [t for t in turns if not (isinstance(t, Mapping) and t.get(OPENER) is True)]


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Clock:
    """How a conversation tells and passes time: a monotonic clock, a sleep, and the wall clock
    the read-back's interval is taken from."""

    now: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    wall: Callable[[], datetime] = _utc_now


@dataclass(frozen=True)
class _Waited:
    replies: tuple[Mapping, ...] = ()
    over: str | None = None  # ENDED or HANDED_OFF
    error: str | None = None  # the last failed read, when no read worked
    inbound_at: str | None = None


def customer_id(scenario_id: str, attempt: int, token: str) -> str:
    """`sms-<scenario>-a<attempt>-<token>`, of letters, digits, _ and - only, at most 64 long."""
    head = _UNSAFE.sub("-", scenario_id).strip("-")[:_ID_HEAD] or "scenario"
    made = _UNSAFE.sub("-", f"sms-{head}-a{attempt}-{token}")
    return made[:64]


@dataclass(frozen=True)
class Sent:
    """One text's outcome: the turn (None when the text was not sent), the conversation it is in,
    how the AVA's side left it (ENDED, HANDED_OFF or None), a note when nothing answered or the
    replies could not be read, and the send's error when nothing was sent."""

    turn: dict | None
    conversation_id: str | None
    over: str | None = None
    note: str | None = None
    error: str | None = None


def send_text(
    invoke: ToolInvoker,
    *,
    integration_id: str,
    customer_id: str,
    conversation_id: str | None,
    text: str,
    seen: frozenset[str] = frozenset(),
    clock: Clock | None = None,
    number: int = 1,
) -> Sent:
    """Sends `text` as `customer_id` and reads the AVA's replies not in `seen` (the message ids
    taken before); `number` is the text's place in the conversation, for the notes. Never raises
    for the AVA or the org."""
    clock = clock or Clock()
    started = clock.now()
    asked = {"integrationId": integration_id, "customerId": customer_id, "text": text}
    try:
        sent = invoke("send_open_message", asked)
    except HarnessError as exc:
        return Sent(None, conversation_id, error=f"text {number} could not be sent: {exc}")
    held = conversation_id or sent.get("conversationId")
    waited = _wait(invoke, held, seen, clock, started)
    turn = _turn(text, sent, waited, clock.now() - started)
    note = None
    if waited.error is not None and not waited.replies:
        note = f"the replies to text {number} could not be read: {waited.error}"
    elif not waited.replies and waited.over is None:
        note = f"the AVA sent nothing within {TURN_TIMEOUT_SECONDS:.0f} s of text {number}"
    other = sent.get("conversationId")
    if conversation_id and other not in (None, conversation_id):
        note = f"text {number} opened another conversation ({other})" + (
            f"; {note}" if note else ""
        )
    return Sent(turn, held, waited.over, note)


def end(invoke: ToolInvoker, integration_id: str, conversation_id: str) -> str | None:
    """Ends a conversation still open; a note when that fails, else None (an interrupt still
    reaches the caller)."""
    asked = {"integrationId": integration_id, "conversationId": conversation_id, "confirm": True}
    try:
        invoke("end_message_conversation", asked)
    except Exception as exc:  # noqa: BLE001 - the conversation was played; its end is a note
        return f"the conversation could not be ended: {exc}"
    return None


def _wait(
    invoke: ToolInvoker,
    conversation_id: str | None,
    seen: frozenset[str],
    clock: Clock,
    sent: float,
) -> _Waited:
    """The AVA messages not yet seen, read until it went quiet, the conversation was over, or the
    turn timed out."""
    replies: list[Mapping] = []
    last_new: float | None = None
    error: str | None = None
    inbound_at = None
    while True:
        try:
            state = invoke("get_message_conversation", {"conversationId": conversation_id})
        except HarnessError as exc:
            error, state = str(exc), None
        if state is not None:
            error = None
            inbound_at = inbound_at or _inbound_at(state)
            taken = seen | {str(m.get("id")) for m in replies}
            new = [m for m in _outbound(state) if str(m.get("id")) not in taken]
            if new:
                replies, last_new = [*replies, *new], clock.now()
            over = _over(state)
            if over is not None:
                return _Waited(tuple(replies), over, None, inbound_at)
        now = clock.now()
        quiet = last_new is not None and now - last_new >= QUIET_SECONDS
        if quiet or now - sent >= TURN_TIMEOUT_SECONDS:
            return _Waited(tuple(replies), None, error, inbound_at)
        clock.sleep(POLL_SECONDS)


def _outbound(state: Mapping) -> list[Mapping]:
    return [
        m
        for m in state.get("messages") or []
        if isinstance(m, Mapping) and m.get("direction") == "outbound" and m.get("id")
    ]


def _inbound_at(state: Mapping) -> str | None:
    inbound = [m for m in state.get("messages") or [] if isinstance(m, Mapping)]
    found = [m.get("at") for m in inbound if m.get("direction") == "inbound"]
    return found[-1] if found else None


def _over(state: Mapping) -> str | None:
    """ENDED when Genesys says the conversation ended, HANDED_OFF when a queue or an agent joined
    it, else None."""
    if state.get("ended"):
        return ENDED
    people = [p for p in state.get("participants") or [] if isinstance(p, Mapping)]
    joined = [p for p in people if p.get("purpose") in _HANDED_TO]
    if any(p.get("state") != "disconnected" for p in joined):
        return HANDED_OFF
    return None


def _turn(text: str, sent: Mapping, waited: _Waited, elapsed: float) -> dict:
    words = [str(m.get("text") or "") for m in waited.replies]
    first = waited.replies[0].get("at") if waited.replies else None
    begun = sent.get("sentAt") or waited.inbound_at
    ms = _ms(begun, first)
    return {
        "user": text,
        "reply": " ".join(w for w in words if w),
        "replies": words,
        "next": _EXIT if waited.over else _WAITING,
        "calls": [],
        "results": [],
        "ms": ms if ms is not None else (round(elapsed * 1000) if waited.replies else None),
        "at": begun,
        "messageIds": {
            "inbound": sent.get("messageId"),
            "outbound": [m.get("id") for m in waited.replies],
        },
    }


def _stamp(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _ms(start: object, end: object) -> int | None:
    begun, done = _stamp(start), _stamp(end)
    if begun is None or done is None:
        return None
    return max(0, round((done - begun).total_seconds() * 1000))


def _iso(at: datetime) -> str:
    return at.astimezone(UTC).isoformat().replace("+00:00", "Z")


# A bot session's turns are listed by when they happened, its session by the session's own span,
# which can run past the last text (a digital bot flow's session stays open until the AVA's idle
# end). The read-back lists over a window this much wider, or the session's turns come back
# unmatched (seen 2026-12-14: none matched in the texts' own 25 s, all in a window 12 min wider).
BEFORE_SECONDS, AFTER_SECONDS = 60, 30 * 60


def interval(conversations: Sequence[Mapping]) -> tuple[str, str]:
    """The (since, until) a read-back of these conversation files lists the bot flow's calls over:
    BEFORE_SECONDS before the first start to AFTER_SECONDS after the last end (or start) among
    those that ran, whole seconds."""
    starts = [_moment(str(c["started"])) for c in conversations if c.get("started")]
    ends = [_moment(str(c.get("ended") or c["started"])) for c in conversations if c.get("started")]
    since = min(starts).timestamp() - BEFORE_SECONDS
    until = max(ends).timestamp() + AFTER_SECONDS
    return _utc(since), _utc(until)


def _moment(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _utc(seconds: float) -> str:
    return datetime.fromtimestamp(int(seconds), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
