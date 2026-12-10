"""What each field of a kept call can be: a code is Genesys's own value, from the list Genesys
gives for that field, never a shape that words, a name or a number could also take. A value off
its list is kept as None and counted (`unknownCodes`), so a new Genesys value shows up as a number
instead of passing through. The one home of these rules: a call is kept by them
(monitor_calls.call_lines) and read again by them (monitor_conversations.voice_conversations), so
a line edited by hand is cleaned when read.

The lists come from Genesys's API (the Architect OpenAPI: BotFlowSession botResult and
botResultCategory, BotChannel name, ReportingTurn askActionResult, SessionEndDetails type,
ReportingTurnToolCall toolType and status, ReportingTurnGuardrailEvent type), the values seen in
the AVA aggregates (nextActionType, nextActionReason, guardrailViolationCategory) and in real
calls (sessionEndDetails reasons TriggeredByFlow and AgentRequestedByUser, which the API leaves
open)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from testing_harness import evidence
from testing_harness.monitor_lane import aware

CHANNELS = frozenset({"Call", "Chat", "Messaging"})
BOT_RESULTS = frozenset(
    {
        "Unknown",
        "ExitRequestedByUser",
        "ExitRequestedByBot",
        "ExitError",
        "ExitRecognitionFailure",
        "DisconnectRequestedByUser",
        "DisconnectRequestedByBot",
        "DisconnectSessionExpired",
        "DisconnectError",
        "DisconnectRecognitionFailure",
        "TransferToACD",
        "TransferToUser",
        "TransferToGroup",
        "TransferToNumber",
        "TransferToUserVoicemail",
        "TransferToGroupVoicemail",
        "TransferToACDVoicemail",
    }
)
BOT_RESULT_CATEGORIES = frozenset(
    {
        "Unknown",
        "UserExit",
        "BotExit",
        "Error",
        "RecognitionFailure",
        "UserDisconnect",
        "BotDisconnect",
        "SessionExpired",
        "Transfer",
    }
)
TURN_RESULTS = frozenset(
    {
        "SuccessCollection",
        "SuccessConfirmationYes",
        "SuccessConfirmationNo",
        "SkippedCollection",
        "PartialCollection",
        "GuardrailsViolation",
        "NoMatchCollection",
        "NoMatchConfirmation",
        "AgentRequestedByUser",
        "ConfirmationRequired",
        "Error",
        "ExpressionError",
        "NoInputCollection",
        "NoInputConfirmation",
        "DisambiguationRequired",
        "SuccessDisambiguation",
        "SuccessDisambiguationNone",
        "NoMatchDisambiguation",
        "NoInputDisambiguation",
    }
)
ENDING_TYPES = frozenset({"Exit", "Disconnect"})  # a turn's session end, an aggregate's exit
EXIT_REASONS = frozenset({"Escalation", "TriggeredByUser", "Guardrails", "Error"})
END_REASONS = EXIT_REASONS | {"TriggeredByFlow", "AgentRequestedByUser"}
TOOL_TYPES = frozenset(
    {"KnowledgeSetting", "KnowledgeBase", "DataAction", "ExternalA2AServer", "MCP", "Unknown"}
)
TOOL_STATUSES = frozenset({"Success", "Failure", "Timeout", "Unknown"})
GUARDRAIL_CATEGORIES = frozenset({"Custom", "Jailbreak", "Harmful", "Inappropriate", "Unknown"})
# an AVA's version: a number, or a number and a minor one ("4", "1.0"), never a phone number
VERSION = re.compile(r"\d{1,4}(\.\d{1,4})?")
# a time as Genesys writes it: an ISO date and time, never a bare run of digits
TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,9})?(Z|[+-]\d{2}:\d{2})?")
TOOL_NAME_MAX = 256  # the longest name Genesys's API takes for a named object (maxLength 256)
# a session's or conversation's id as Genesys gives it (a UUID): letters, digits and hyphens, at
# most 64 characters, so no word, name or path reaches a kept line through an id
ID = re.compile(r"[A-Za-z0-9-]{1,64}")


def code(allowed: frozenset[str], value: object) -> str | None:
    """`value` when it is on its field's list, else None."""
    return value if isinstance(value, str) and value in allowed else None


def version(value: object) -> str | None:
    """An AVA version as kept, from the text or whole number Genesys sent (VERSION), else None."""
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    return value if isinstance(value, str) and VERSION.fullmatch(value) else None


def time(value: object) -> str | None:
    """A time as kept: the text when it is an ISO time that reads as one (TIME), else None."""
    ok = isinstance(value, str) and TIME.fullmatch(value) and aware(value) is not None
    return value if ok else None


def amount(value: object) -> int | float | None:
    """A time or latency in ms: a finite number of zero or more (evidence.is_timed), else None."""
    return value if evidence.is_timed(value) and value >= 0 else None


def count(value: object) -> int | None:
    """A count: a whole number of zero or more, never a bool, else None."""
    ok = isinstance(value, int) and not isinstance(value, bool) and value >= 0
    return value if ok else None


def ident(value: object) -> str | None:
    """A session's or conversation's id as kept: the text when it looks like one (ID), else None."""
    return value if isinstance(value, str) and ID.fullmatch(value) else None


def tool_name(value: object) -> str | None:
    """A tool's name, the one free text kept (the tool's configured name): one printable line of
    1 to TOOL_NAME_MAX characters, else None."""
    ok = isinstance(value, str) and 0 < len(value) <= TOOL_NAME_MAX and value.isprintable()
    return value if ok else None


def refused(raw: Mapping, kept: Mapping) -> int:
    """How many values of `raw` were sent and not kept (`kept` holds None for them)."""
    return sum(1 for key, value in raw.items() if value is not None and kept.get(key) is None)


def tool(raw: Mapping) -> tuple[dict, int]:
    """A tool call as kept: its name, type, status and latency, and how many were refused."""
    sent = {k: raw.get(k) for k in ("name", "type", "status", "latencyMs")}
    held = {
        "name": tool_name(sent["name"]),
        "type": code(TOOL_TYPES, sent["type"]),
        "status": code(TOOL_STATUSES, sent["status"]),
        "latencyMs": amount(sent["latencyMs"]),
    }
    return held, refused(sent, held)


def end(raw: object) -> tuple[dict | None, int]:
    """How a session ended on a turn: its type and reason only, or None when none was sent."""
    if raw is None:
        return None, 0
    if not isinstance(raw, Mapping):
        return {"type": None, "reason": None}, 1
    sent = {"type": raw.get("type"), "reason": raw.get("reason")}
    held = {"type": code(ENDING_TYPES, sent["type"]), "reason": code(END_REASONS, sent["reason"])}
    return held, refused(sent, held)


def exits(raw: object) -> tuple[list[dict], int]:
    """The AVA aggregates' exits of a call: each one's type, reason and count only."""
    held, n = [], 0
    for one in raw if isinstance(raw, list) else []:
        sent = one if isinstance(one, Mapping) else {}
        exit_ = {
            "type": code(ENDING_TYPES, sent.get("type")),
            "reason": code(EXIT_REASONS, sent.get("reason")),
            "count": count(sent.get("count")),
        }
        held.append(exit_)
        n += refused({k: sent.get(k) for k in exit_}, exit_) + (0 if sent else 1)
    return held, n


def guardrails(raw: object) -> tuple[list[dict], int]:
    """The AVA aggregates' guardrails of a call: each one's category and count only."""
    held, n = [], 0
    for one in raw if isinstance(raw, list) else []:
        sent = one if isinstance(one, Mapping) else {}
        guard = {
            "category": code(GUARDRAIL_CATEGORIES, sent.get("category")),
            "count": count(sent.get("count")),
        }
        held.append(guard)
        n += refused({k: sent.get(k) for k in guard}, guard) + (0 if sent else 1)
    return held, n


def turn(sent: Mapping, tools: Sequence[Mapping]) -> tuple[dict, int]:
    """A turn's codes as kept, from `sent` ({at, ms, result, end, guardrails, version}) and its
    tool calls, and how many values were refused."""
    held = {
        "at": time(sent.get("at")),
        "ms": amount(sent.get("ms")),
        "result": code(TURN_RESULTS, sent.get("result")),
        "guardrails": count(sent.get("guardrails")),
        "version": version(sent.get("version")),
    }
    ended, n_end = end(sent.get("end"))
    kept = [tool(t) for t in tools if isinstance(t, Mapping)]
    n = refused({k: sent.get(k) for k in held}, held) + n_end + sum(k for _, k in kept)
    return {**held, "end": ended, "tools": [t for t, _ in kept]}, n


def call(sent: Mapping) -> tuple[dict, int]:
    """A call's own codes as kept: its channel, bot result and category, start and end."""
    held = {
        "channel": code(CHANNELS, sent.get("channel")),
        "botResult": code(BOT_RESULTS, sent.get("botResult")),
        "botResultCategory": code(BOT_RESULT_CATEGORIES, sent.get("botResultCategory")),
        "started": time(sent.get("started")),
        "ended": time(sent.get("ended")),
    }
    return held, refused({k: sent.get(k) for k in held}, held)
