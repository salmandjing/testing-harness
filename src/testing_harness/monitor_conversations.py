"""The conversations the Monitor reads: each kept call (monitor_calls) with where it came from (a
voice call or a chat), whether Genesys's metrics were read for it, the tool results and signals it
holds, and how it ended. The one failure rule (evidence.tool_faults) and the one "metrics read"
rule (evidence.metrics_read) are evidence's."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from testing_harness import evidence
from testing_harness import monitor_codes as codes
from testing_harness.endings import (  # noqa: F401  (the ending words, re-exported)
    ENDED_CONTAINED,
    ENDED_DROPPED,
    ENDED_ERROR,
    ENDED_GUARDRAIL,
    ENDED_HUNG_UP,
    ENDED_TRANSFERRED,
    ENDED_UNREAD,
    GUARDRAILS_EXIT,
    exit_reasons,
)
from testing_harness.monitor_lane import span_ms
from testing_harness.monitor_timing import SOURCE_CHAT, SOURCE_VOICE

# a tool that failed on every call it had, for at least this many callers' calls, is down
DOWN_MIN_CALLS = 2


def read_ones(conversations: Sequence[Mapping]) -> list[Mapping]:
    """The conversations whose Genesys metrics were read."""
    return [c for c in conversations if c["observed"]]


def counted_ones(conversations: Sequence[Mapping]) -> list[Mapping]:
    """The conversations whose endings and tool results the readings count: those whose Genesys
    metrics were read."""
    return [c for c in conversations if c["observed"]]


def exits_unread(conversations: Sequence[Mapping]) -> int:
    """How many calls had no exits read (`exitsRead` false: the AVA aggregates were not read for
    them, so no error exit, guardrail or ending is known). The one count every view uses."""
    return sum(1 for c in conversations if c.get("exitsRead") is False)


def tool_rows(conversations: Sequence[Mapping]) -> dict[tuple[str, str], dict]:
    """Each tool Genesys recorded a result for, by (tool name, source), over the conversations
    the readings count (counted_ones): its results in the order they came, its `failed` calls,
    counted from evidence.tool_faults (the one rule the lamp and the Faults list count by), and
    `calls`, how many conversations used it. The lane's AVAs are pooled by name (the same Data
    Action is one tool); the sources are not: their latencies are measured differently."""
    rows: dict[tuple[str, str], dict] = {}
    users: dict[tuple[str, str], set[int]] = {}
    for number, c in enumerate(counted_ones(conversations)):
        for result in c["metrics"].get("toolResults") or []:
            key = (result.get("tool") or "a tool", c["source"])
            rows.setdefault(key, {"results": [], "failed": 0})["results"].append(result)
            users.setdefault(key, set()).add(number)
        for fault in c["faults"]:
            key = (fault.get("tool") or "a tool", c["source"])
            rows.setdefault(key, {"results": [], "failed": 0})["failed"] += 1
            users.setdefault(key, set()).add(number)
    return {key: {**row, "calls": len(users[key])} for key, row in rows.items()}


def down_by_source(conversations: Sequence[Mapping]) -> dict[str, list[str]]:
    """The tools that failed on every call they had in a source: down, not flaky, by source:
    {source: [tool names]}. At least DOWN_MIN_CALLS callers' calls used the tool, so one caller
    whose lookup failed twice is a failing call, not a tool down (Act is callers failing now)."""
    down: dict[str, set[str]] = {}
    for (name, source), row in tool_rows(conversations).items():
        if row["calls"] >= DOWN_MIN_CALLS and row["failed"] >= len(row["results"]):
            down.setdefault(source, set()).add(name)
    return {source: sorted(names) for source, names in down.items()}


VOICE_STAGE = "Voice call"
CHAT_STAGE = "Chat"
MESSAGING = "Messaging"  # the channel Genesys names a Messenger session's
# a kept line's mark when it was not read whole and is no longer read again (monitor_calls.settled)
KEPT_AS_READ = "keptAsRead"
NAVIGATOR_TARGET = "navigator"  # the AVA named for a call only a Navigator answered
UNKNOWN_AVA = "an AVA not in the project"
HUNG_UP = "UserDisconnect"  # the bot flow's category when the caller hung up
# The ending words, and the endings that count as contained, are endings' (one rule).
TRANSFER = "Transfer"  # the bot flow's category for its own transfer (TransferToACD and the like)


def voice_conversations(calls: Sequence[Mapping]) -> list[dict]:
    """The kept calls (monitor_calls) as the Monitor's conversations: source Voice call, or Chat
    when Genesys named the channel Messaging, no words (a caller turn says `caller`), each tool
    call's result from the reporting turns, and its exits and guardrails from the AVA aggregates
    when they were read. Each line's codes are read by the rules they are kept by
    (monitor_codes), so a line edited by hand keeps no word, name or number in a code: what is
    refused is counted in `unknownCodes` with what its keeping refused."""
    return [_voice(*_cleaned(call)) for call in calls]


def _cleaned(call: Mapping) -> tuple[dict, int]:
    """A kept line with every code read again by its field's rule (monitor_codes), and how many
    values it had that the rules refuse, its own count of those refused when kept included."""
    own, n_call = codes.call(call)
    exits, n_exits = codes.exits(call.get("exits") or [])
    guards, n_guards = codes.guardrails(call.get("guardrails") or [])
    turns = [_kept_turn(t) for t in call.get("turns") or [] if isinstance(t, Mapping)]
    versions = [v for raw in call.get("versions") or [] if (v := codes.version(raw))]
    n_versions = len(call.get("versions") or []) - len(versions)
    kept = codes.count(call.get("unknownCodes")) or 0
    n = kept + n_call + n_exits + n_guards + n_versions + sum(k for _, k in turns)
    line = {**call, **own, "exits": exits, "guardrails": guards, "versions": versions}
    return {**line, "turns": [turn for turn, _ in turns]}, n


def _kept_turn(t: Mapping) -> tuple[dict, int]:
    """A kept turn with its codes read again (monitor_codes.turn)."""
    sent = {k: t.get(k) for k in ("at", "ms", "result", "end", "guardrails", "version")}
    held, n = codes.turn(sent, t.get("tools") or [])
    return {**t, **held}, n


def _source(call: Mapping) -> tuple[str, str]:
    """(source, stage) of a kept call: a chat when its channel is Messaging; else a voice call,
    as a line with no channel is (it was read as one)."""
    if call.get("channel") == MESSAGING:
        return SOURCE_CHAT, CHAT_STAGE
    return SOURCE_VOICE, VOICE_STAGE


def _voice(call: Mapping, unknown: int = 0) -> dict:
    raw = call.get("turns") or []
    # a Navigator's turn is the Navigator's, not the AVA's: it stays as a turn with no caller
    turns = [_voice_turn(t) for t in raw]
    navigator_turns = sum(1 for t in raw if t.get("navigator"))
    exits_read = bool(call.get("metricsRead"))
    metrics = {
        "found": True,
        "exits": list(call.get("exits") or []) if exits_read else [],
        "guardrails": list(call.get("guardrails") or []) if exits_read else [],
        "versions": list(call.get("versions") or []),
        "toolResults": [tool_result(x) for t in raw for x in t.get("tools") or []],
    }
    source, stage = _source(call)
    return {
        "ava": call.get("ava") or _unnamed_ava(raw, navigator_turns),
        "at": call.get("started"),
        "stage": stage,
        "source": source,
        "channel": call.get("channel"),
        "turns": turns,
        "sessionId": call.get("sessionId"),
        "conversationId": call.get("conversationId"),
        "metrics": metrics,
        "observed": True,  # the reporting turns were read
        "exitsRead": exits_read,  # the AVA aggregates (exits, guardrails) were
        "partial": not call.get("turnsComplete"),
        "navigatorTurns": navigator_turns,
        "noAva": no_ava(call),  # no AVA answered it: its bot flow's session is all of it
        # the caller spoke to the Navigator: a call no AVA answered says so by these turns
        "navigatorSpoke": any(t.get("caller") and t.get("navigator") for t in raw),
        "keptAsRead": bool(call.get(KEPT_AS_READ)),  # not read whole, and not read again
        "signals": evidence.call_signals(turns, metrics, call.get("botResultCategory")),
        "faults": evidence.tool_faults(turns, metrics),
        "versions": list(call.get("versions") or []),
        "hungUp": call.get("botResultCategory") == HUNG_UP,
        "botResultCategory": call.get("botResultCategory"),
        "botResult": call.get("botResult"),  # None on a line that kept none
        "durationMs": span_ms(call.get("started"), call.get("ended")),
        "unknownCodes": unknown,  # values the codes' rules refused (monitor_codes)
    }


def no_ava(call: Mapping) -> bool:
    """Whether no AVA answered a kept call: its turns all read (turnsComplete) and each, if any,
    the Navigator's, which handled the call alone. The AVA aggregates never hold such a call, so
    its bot flow's session and turns are all of it."""
    turns = [t for t in call.get("turns") or [] if isinstance(t, Mapping)]
    return bool(call.get("turnsComplete")) and all(t.get("navigator") for t in turns)


def _unnamed_ava(raw: Sequence[Mapping], navigator_turns: int) -> str:
    """The AVA of a call that reached none of the project's: the Navigator's when every turn was
    the Navigator's, else no AVA of the project (a call part Navigator, part unknown is not
    claimed for the Navigator)."""
    return NAVIGATOR_TARGET if raw and navigator_turns == len(raw) else UNKNOWN_AVA


TURN_CODES = ("at", "navigator", "ava", "version", "result", "guardrails")


def _voice_turn(t: Mapping) -> dict:
    """A kept turn as the rules read it (no words; `ms` only on a caller turn, the one the
    response reading times), with its codes kept for its call's timeline: `spanMs` is Genesys's
    span of any turn, the greeting's too. A line that kept no codes reads each as None."""
    caller = bool(t.get("caller")) and not t.get("navigator")
    tools = [x for x in t.get("tools") or [] if isinstance(x, Mapping)]
    end = t.get("end")
    return {
        "caller": caller,
        "calls": [{"tool": x.get("name")} for x in tools],
        "results": [{"tool": x.get("name")} for x in tools],
        "ms": t.get("ms") if caller else None,
        **{key: t.get(key) for key in TURN_CODES},
        "end": dict(end) if isinstance(end, Mapping) else None,
        "spanMs": t.get("ms"),
        "tools": [dict(x) for x in tools],
    }


def tool_result(tool: Mapping) -> dict:
    """A kept tool call as Genesys's result for it, which the one fault rule (evidence.tool_faults)
    reads: Success succeeded, Failure failed, Timeout timed out."""
    status = tool.get("status")
    return {
        "tool": tool.get("name"),
        "success": True if status == "Success" else False if status == "Failure" else None,
        "timedOut": status == "Timeout",
        "latencyMs": tool.get("latencyMs"),
    }


def ending(conversation: Mapping) -> str:
    """How a call ended: not recorded when Genesys's metrics were not read; else the bot flow's
    Error category first (known whether or not the exits were read), then the AVA's exits (an
    Error, an Escalation), and a call that neither errored nor was transferred ends as
    _held_or_not says. A call whose exits were not read is not recorded, unless no AVA answered
    it (_ended_alone)."""
    if not conversation["observed"]:
        return ENDED_UNREAD
    reasons = exit_reasons(conversation["metrics"].get("exits") or [])
    if conversation.get("botResultCategory") == evidence.ERROR_CATEGORY:
        return ENDED_ERROR  # the bot flow's own word: known whether or not the exits were read
    if not conversation.get("exitsRead"):
        return _ended_alone(conversation) if conversation.get("noAva") else ENDED_UNREAD
    if "Error" in reasons:
        return ENDED_ERROR
    if "Escalation" in reasons:
        return ENDED_TRANSFERRED
    return _held_or_not(conversation, reasons)


def _ended_alone(conversation: Mapping) -> str:
    """How a call no AVA answered ended (no_ava: the AVA aggregates never hold it), from what its
    bot flow's session says alone: transferred or dropped. A caller who hung up there never
    reached the AVA, so that call is no call the AVA held: it is not recorded, as is one whose
    bot flow's exit, or a category not kept, does not say whether the caller was served."""
    ended = _held_or_not(conversation, set())
    return ended if ended in SAID_ALONE else ENDED_UNREAD


def _held_or_not(conversation: Mapping, reasons: set) -> str:
    """How a call ended that neither errored nor escalated: closed by a guardrail (the AVA's
    Guardrails exit), transferred by the bot flow itself (its category, or its bot result),
    dropped by the bot flow (dropped_kind); else the AVA held it: hung up when the caller hung up
    (contained, and named), contained otherwise."""
    if GUARDRAILS_EXIT in reasons:
        return ENDED_GUARDRAIL
    if conversation.get("botResultCategory") == TRANSFER or (
        conversation.get("botResult") in TRANSFER_RESULTS
    ):
        return ENDED_TRANSFERRED
    if dropped_kind(conversation):
        return ENDED_DROPPED
    return ENDED_HUNG_UP if conversation.get("hungUp") else ENDED_CONTAINED


# How a call ended, in kinds.
# The Monitor's self-service: the bot flow's own exit closed the session (BotExit). Real calls
# end that way after the caller ended the conversation, so the words say the call finished with
# the AVA, never that the AVA ended it.
DETAIL_FINISHED = "finished with the AVA"
DETAIL_HUNG_UP_BEFORE = "hung up before speaking"  # the Monitor's abandonment
DETAIL_HUNG_UP_AFTER = "hung up after speaking"  # may be a caller who was helped: contained
# a hang-up whose turns were not all read and where no caller turn was seen: whether the caller
# spoke is not known, so it is never said to be before speaking; still a hang-up for `ending`,
# inside Contained
DETAIL_HUNG_UP_PARTIAL = "hung up, turns not all read"
DETAIL_OTHER = "contained, ended another way"
# How the bot flow dropped a call: each is Genesys's own code, so each is its own kind, and all of
# them are the one ending ENDED_DROPPED
DETAIL_NOT_RECOGNISED = "recognition failed"  # it could not recognise the caller, and ended
DETAIL_BOT_DISCONNECT = "disconnected by the bot flow"
DETAIL_SILENT = "went silent"  # the session expired
BOT_EXIT = "BotExit"  # the bot flow's category when the bot flow ended the session
SESSION_EXPIRED = "DisconnectSessionExpired"  # the bot result when the session expired
# each way the bot flow drops a call, by its category or its bot result, each from Genesys's own
# list (monitor_codes)
DROPPED_BY = {
    "RecognitionFailure": DETAIL_NOT_RECOGNISED,
    "ExitRecognitionFailure": DETAIL_NOT_RECOGNISED,
    "DisconnectRecognitionFailure": DETAIL_NOT_RECOGNISED,
    "BotDisconnect": DETAIL_BOT_DISCONNECT,
    "DisconnectRequestedByBot": DETAIL_BOT_DISCONNECT,
    "SessionExpired": DETAIL_SILENT,
    SESSION_EXPIRED: DETAIL_SILENT,
}
# the bot results of the bot flow's own transfer (category Transfer)
TRANSFER_RESULTS = frozenset(r for r in codes.BOT_RESULTS if r.startswith("TransferTo"))
REFINED = (ENDED_CONTAINED, ENDED_HUNG_UP)  # the endings a detail splits; the rest stay as said
# the endings a call no AVA answered can be read as from its bot flow's session alone
SAID_ALONE = (ENDED_TRANSFERRED, ENDED_DROPPED)


def dropped_kind(conversation: Mapping) -> str | None:
    """How the bot flow dropped a call (DROPPED_BY), by its category first, then its bot result;
    None when it did not."""
    for kept in (conversation.get("botResultCategory"), conversation.get("botResult")):
        if isinstance(kept, str) and kept in DROPPED_BY:
            return DROPPED_BY[kept]
    return None


def ending_detail(conversation: Mapping) -> str:
    """How a call or a chat ended, in kinds: `ending` refined, never changed. A contained call the
    bot flow ended (BotExit) finished with the AVA; a hang-up is before or after speaking by its
    caller turns (evidence.is_caller_turn), or, with none seen in turns not all read (`partial`),
    its turns were not all read; any other contained call ended another way. A dropped call says
    how the bot flow dropped it (dropped_kind: recognition failed, disconnected by the bot flow,
    went silent). Ended by a guardrail, transferred, error and not recorded are as `ending`
    says."""
    ended = ending(conversation)
    if ended == ENDED_DROPPED:
        return dropped_kind(conversation) or ENDED_DROPPED
    if ended not in REFINED:
        return ended
    if ended == ENDED_HUNG_UP:
        if _spoke(conversation):
            return DETAIL_HUNG_UP_AFTER
        return DETAIL_HUNG_UP_PARTIAL if conversation.get("partial") else DETAIL_HUNG_UP_BEFORE
    if conversation.get("botResultCategory") == BOT_EXIT:
        return DETAIL_FINISHED
    return DETAIL_OTHER


def _spoke(conversation: Mapping) -> bool:
    """Whether the caller spoke: a caller turn to the AVA (evidence.is_caller_turn), or, on a call
    no AVA answered, to the Navigator."""
    if any(evidence.is_caller_turn(t) for t in conversation["turns"]):
        return True
    return bool(conversation.get("noAva") and conversation.get("navigatorSpoke"))
