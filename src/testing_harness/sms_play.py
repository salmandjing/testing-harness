"""The conversations of an SMS round: sms-turn (one text a customer session wrote), sms-close (the
stop it chose) and sms-play (a script's lines, word for word). Each writes to the org (the texts,
and end_message_conversation) and to its own conversation file only, under that conversation's
lock (sms_files.conversation_lock), never the project's: a round's conversations can be played at
once.

A conversation file's `state`:

- `open`: texting may go on (a file not written yet is open too);
- `ended`: the conversation closed (send_text saw it): the AVA ended it, or a transfer no queue
  picked up did (no queue or person ever joined, so only the read-back's Escalation exit tells
  it was a hand-off): no more texts, nothing open in Genesys;
- `handed off`: a queue or a person took it: no more texts, and still open in Genesys until
  sms-close ends it, so nothing waits in a queue;
- `closed`: sms-close (or sms-play's end) recorded the stop.

Through a voice bot flow, sms-play sends the tool's own OPENER_TEXT before a script's first line,
its turn marked OPENER (_opened): the AVA answers whatever text opens such a conversation with its
greeting alone, and never acts on that text later. Seen in an SMS experiment through one,
2026-12-15: a full request as the first text got the greeting, and a neutral second text ("Did you
get my message?") got the greeting again with no tool called, while "Hi." first and then the same
request got the lookup. Sent as the script's first line, it would be lost, and every line after it
one behind. A played customer needs no opener: it says its request again after a greeting alone
(sms_caller).

Refused with nothing sent (SmsRefused): a round or conversation not in the plan, the wrong mode,
a conversation that takes no more texts, past the turn limit, and a text that may not be sent
(sms_caller.text_problem: empty, over 320 characters, a real-looking card number or IBAN, never
named). A text the org would not take is NotSent, kept as a note."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from datetime import UTC
from pathlib import Path

from testing_harness import sms_files, sms_round
from testing_harness.session import Session
from testing_harness.sms_caller import STOPS, TURN_LIMIT, text_problem
from testing_harness.sms_converse import (
    ENDED,
    HANDED_OFF,
    NO_ANSWER,
    OPENER,
    OPENER_TEXT,
    SEND_FAILED,
    Clock,
    customer_id,
    end,
    send_text,
)
from testing_harness.sms_flows import VOICE_BOT
from testing_harness.sms_state import SmsRefused

OPEN, CLOSED = "open", "closed"
SCRIPT_DONE = "script done"
_Token = Callable[[], str]


class NotSent(RuntimeError):
    """A text the org would not take: nothing was sent, and the conversation file says why."""


def _token() -> str:
    return secrets.token_hex(6)


def _iso(clock: Clock) -> str:
    return clock.wall().astimezone(UTC).isoformat().replace("+00:00", "Z")


def fresh(plan: dict, scenario: str, attempt: int) -> dict:
    """A conversation file before its first text."""
    return {
        "scenarioId": scenario,
        "attempt": attempt,
        "round": plan["round"],
        "mode": plan["mode"],
        "customerId": None,
        "conversationId": None,
        "started": None,
        "ended": None,
        "state": OPEN,
        "stopped": None,
        "customerStop": None,
        "why": None,
        "ending": None,
        "turns": [],
        "notes": [],
        "readBack": None,
        "checked": None,
        "textFindings": None,
        "sentences": None,
        "verdict": None,
        "judgedBy": None,
    }


def _held(folder: Path, ava: str, session: Session, round_id: str, scenario: str, attempt: int):
    """(the plan, the conversation file's path, its data) for one conversation of the round."""
    plan = sms_files.load_plan(folder, ava, round_id)
    sms_round.same_org(plan, ava, session)
    sms_round.conversation(plan, scenario, attempt)
    path = sms_files.file_of(folder, ava, round_id, scenario, attempt)
    return plan, path, sms_files.load(path) or fresh(plan, scenario, attempt)


def _named(data: dict) -> str:
    return f"{data['scenarioId']}, attempt {data['attempt']}"


def _close_line(plan: dict, data: dict, stop: str) -> str:
    at = sms_round.flags(plan["ava"], plan["org"], plan["round"], data["scenarioId"],
                         data["attempt"])  # fmt: skip
    return f"sms-close {' '.join(at)} --stop {stop}"


def _send(
    session: Session, plan: dict, data: dict, text: str, clock: Clock, token: _Token, path: Path
):
    """One text of the conversation `data`, its turn and state kept in `data`; the Sent. The
    customer id is saved before the first text goes, so a text an interrupt cut short is followed
    by one from the same customer, in the same conversation."""
    if data["customerId"] is None:
        data["customerId"] = customer_id(data["scenarioId"], data["attempt"], token())
        data["started"] = _iso(clock)
        sms_files.save(path, data)
    seen = frozenset(
        str(i) for t in data["turns"] for i in (t.get("messageIds") or {}).get("outbound") or []
    )
    sent = send_text(
        session.invoke, integration_id=plan["integrationId"], customer_id=data["customerId"],
        conversation_id=data["conversationId"], text=text, seen=seen, clock=clock,
        number=len(data["turns"]) + 1,
    )  # fmt: skip
    if sent.error is not None:
        data["notes"].append(sent.error)
        return sent
    data["conversationId"] = sent.conversation_id
    data["turns"].append(sent.turn)
    if sent.note:
        data["notes"].append(sent.note)
    if sent.over is not None:
        data["state"] = sent.over
        data["stopped"] = sent.over
        data["ended"] = _iso(clock) if sent.over == ENDED else data["ended"]
    return sent


# --- sms-turn ----------------------------------------------------------------------------------


def turn(
    ava: str,
    session: Session,
    *,
    folder: Path,
    round_id: str,
    scenario: str,
    attempt: int,
    text: str,
    clock: Clock | None = None,
    token: _Token = _token,
    repeat: bool = False,
) -> dict:
    """One customer text of a played round, and what sms-turn prints of it. `repeat`: the
    customer marked the text as saying again what it already said; its turn records
    `customerRepeat`."""
    clock = clock or Clock()
    plan, path, _ = _held(folder, ava, session, round_id, scenario, attempt)
    if plan["mode"] != sms_round.PLAYED:
        raise SmsRefused(
            f"round {round_id} is scripted: sms-play sends its lines; sms-turn is for a played "
            "round"
        )
    with sms_files.conversation_lock(path):
        data = sms_files.load(path) or fresh(plan, scenario, attempt)
        _refuse_turn(plan, data)
        problem = text_problem(text)
        if problem is not None:
            raise SmsRefused(f"{problem}. Nothing was sent.")
        sent = _send(session, plan, data, text, clock, token, path)
        if repeat and sent.error is None:
            data["turns"][-1] = {**data["turns"][-1], "customerRepeat": True}
        sms_files.save(path, data)
    if sent.error is not None:
        raise NotSent(f"{sent.error}. Nothing was sent; try once more, or close with gave-up.")
    count = len(data["turns"])
    return {
        "turn": count,
        "replies": list(sent.turn["replies"]),
        "ended": data["state"] == ENDED,
        "handedOff": data["state"] == HANDED_OFF,
        "turnsLeft": max(0, int(plan.get("turnLimit") or TURN_LIMIT) - count),
    }


def _refuse_turn(plan: dict, data: dict) -> None:
    state = data["state"]
    limit = int(plan.get("turnLimit") or TURN_LIMIT)
    if state == CLOSED:
        raise SmsRefused(
            f"conversation {_named(data)} is closed (stop {data.get('customerStop')}): nothing "
            "was sent"
        )
    if state in (ENDED, HANDED_OFF):
        said = "it is over" if state == ENDED else "a queue or a person took it"
        raise SmsRefused(
            f"conversation {_named(data)} takes no more texts: {said}. Close it: "
            f"{_close_line(plan, data, 'done')}"
        )
    if len(data["turns"]) >= limit:
        raise SmsRefused(
            f"conversation {_named(data)} has had its {limit} texts: close it: "
            f"{_close_line(plan, data, 'turn-limit')}"
        )


# --- sms-close ---------------------------------------------------------------------------------


def close(
    ava: str,
    session: Session,
    *,
    folder: Path,
    round_id: str,
    scenario: str,
    attempt: int,
    stop: str,
    why: str | None,
    clock: Clock | None = None,
) -> list[str]:
    """The conversation ended in Genesys when still open there, and the stop recorded."""
    if stop not in STOPS:
        raise SmsRefused(f"--stop is one of {', '.join(STOPS)}, not {stop!r}")
    clock = clock or Clock()
    plan, path, _ = _held(folder, ava, session, round_id, scenario, attempt)
    with sms_files.conversation_lock(path):
        data = sms_files.load(path) or fresh(plan, scenario, attempt)
        if data["state"] == CLOSED:
            raise SmsRefused(
                f"conversation {_named(data)} is already closed (stop {data.get('customerStop')})"
            )
        note = _closed(session, plan, data, clock)
        data["customerStop"], data["why"] = stop, (why or "").strip() or None
        data["stopped"] = data["stopped"] if data["stopped"] in (ENDED, HANDED_OFF) else stop
        data["ending"] = _ending(data)
        sms_files.save(path, data)
    said = f"closed {_named(data)} of round {round_id}: {stop}"
    said += f" ({data['why']})" if data["why"] else ""
    return [said, *([f"  {note}"] if note else [])]


def _closed(session: Session, plan: dict, data: dict, clock: Clock) -> str | None:
    """Ends the conversation in Genesys when it is still open there; the note when that failed
    or when no text was ever taken. The file's state is CLOSED after."""
    note = None
    if data["conversationId"] is None:
        note = "no text was taken: nothing to end"
    elif data["state"] in (OPEN, HANDED_OFF):
        note = end(session.invoke, plan["integrationId"], data["conversationId"])
    if note:
        data["notes"].append(note)
    data["state"] = CLOSED
    data["ended"] = data["ended"] or (_iso(clock) if data["conversationId"] else None)
    return note


def _ending(data: dict) -> str:
    """How the conversation ended, in words."""
    if data["stopped"] == ENDED:
        return "the AVA ended the conversation"
    if data["stopped"] == HANDED_OFF:
        return "the conversation was handed to a queue or a person"
    if data["stopped"] == SCRIPT_DONE:
        return "every line of the script was sent"
    if data["stopped"] in (NO_ANSWER, SEND_FAILED):
        return f"the script stopped: {data['stopped']}"
    said = f"the customer stopped: {data['customerStop'] or data['stopped']}"
    return said + (f" ({data['why']})" if data.get("why") else "")


# --- sms-play ----------------------------------------------------------------------------------


def play(
    ava: str,
    session: Session,
    *,
    folder: Path,
    round_id: str,
    scenario: str | None = None,
    attempt: int | None = None,
    clock: Clock | None = None,
    token: _Token = _token,
) -> tuple[list[str], bool]:
    """A scripted round's conversations (all, or the one named) played word for word: (the lines
    to print, whether every text was taken)."""
    clock = clock or Clock()
    plan = sms_files.load_plan(folder, ava, round_id)
    sms_round.same_org(plan, ava, session)
    if plan["mode"] != sms_round.SCRIPTED:
        raise SmsRefused(
            f"round {round_id} is played: a customer session plays each conversation with "
            "sms-turn and sms-close; sms-play is for a scripted round"
        )
    chosen = [
        c
        for c in plan["conversations"]
        if (scenario is None or c["scenarioId"] == scenario)
        and (attempt is None or c["attempt"] == attempt)
    ]
    if not chosen:
        sms_round.conversation(plan, scenario or "", attempt or 1)
    lines, taken = [], True
    for held in chosen:
        said, ok = _play_one(session, plan, folder, held, clock, token)
        lines.append(said)
        taken = taken and ok
    return lines, taken


def _play_one(session, plan, folder, held, clock, token) -> tuple[str, bool]:
    sid, attempt = held["scenarioId"], held["attempt"]
    path = sms_files.file_of(folder, plan["ava"], plan["round"], sid, attempt)
    with sms_files.conversation_lock(path):
        data = sms_files.load(path) or fresh(plan, sid, attempt)
        if data["customerId"] is not None or data["state"] != OPEN:
            return f"  {_named(data)}: played already ({data['state']})", True
        lines = list(held.get("lines") or [])
        stopped, number = _opened(session, plan, data, clock, token, path), 0
        while stopped == SCRIPT_DONE and number < len(lines):
            sent = _send(session, plan, data, lines[number], clock, token, path)
            sms_files.save(path, data)
            number += 1 if sent.error is None else 0
            stopped = _stopped(sent)
        left = len(lines) - number
        if left and stopped != SCRIPT_DONE:
            data["notes"].append(f"{left} line{'' if left == 1 else 's'} not sent")
        _closed(session, plan, data, clock)
        data["stopped"] = stopped
        data["ending"] = _ending(data)
        sms_files.save(path, data)
    count = len(data["turns"])
    replies = sum(len(t.get("replies") or []) for t in data["turns"])
    opener = ", the first the tool's opener" if count and data["turns"][0].get(OPENER) else ""
    said = (
        f"  {_named(data)}: {count} text{'' if count == 1 else 's'} sent{opener}, {replies} "
        f"repl{'y' if replies == 1 else 'ies'}; {stopped}"
    )
    return said, stopped != SEND_FAILED


def _stopped(sent) -> str:
    """Why a script stops after this text, or SCRIPT_DONE when it may go on."""
    if sent.error is not None:
        return SEND_FAILED
    if sent.over is not None:
        return sent.over
    return SCRIPT_DONE if sent.turn["replies"] else NO_ANSWER


def _opened(session, plan, data, clock, token, path) -> str:
    """Through a voice bot flow (the plan's botFlowKind), the tool's own OPENER_TEXT sent before
    the script, its turn marked OPENER (the module's docstring says why); then why the script
    stops, or SCRIPT_DONE when it may go on. Nothing is sent for another flow, or for a plan
    written before plans named the bot flow's kind."""
    if plan.get("botFlowKind") != VOICE_BOT:
        return SCRIPT_DONE
    sent = _send(session, plan, data, OPENER_TEXT, clock, token, path)
    if sent.error is None:
        data["turns"][-1] = {**data["turns"][-1], OPENER: True}
    sms_files.save(path, data)
    return _stopped(sent)
