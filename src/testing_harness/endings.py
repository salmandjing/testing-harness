"""How a conversation ended, in the Monitor's words, and which endings count as contained: the
one rule behind the Monitor's Contained reading (monitor_status.contained). The Monitor's own
reading of a call is monitor_conversations.ending."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

ENDED_ERROR = "error"
ENDED_TRANSFERRED = "transferred"  # a real call's Escalation exit
ENDED_ESCALATED = "escalated"  # a preview or text session's: nothing was transferred
ENDED_BY_AVA = "ended by the AVA"
ENDED_CLOSED = "closed after the last line"
ENDED_CONTAINED = "contained"  # a real call the AVA held: none of the endings below
ENDED_HUNG_UP = "hung up"  # a real call the caller hung up: contained, and named
ENDED_UNREAD = "not recorded"  # Genesys's metrics were not read: how it ended is not known
# A real call that is not contained though neither transferred nor in error (Genesys Cloud's own
# AVA dashboard counts both apart from Contained): a
# guardrail closed it (the AVA's Guardrails exit), or the bot flow dropped it (dropped_kind)
ENDED_GUARDRAIL = "ended by a guardrail"
ENDED_DROPPED = "dropped"
GUARDRAILS_EXIT = "Guardrails"  # the AVA aggregates' exit reason when a guardrail closed it
ERROR_EXIT = "Error"  # the exit reason Genesys records when the AVA ended in error
ESCALATION_EXIT = "Escalation"  # ...and when the AVA transferred the caller
# The endings the Monitor never counts as contained (monitor_status.contained): transferred (or,
# in a test session, escalated), in error, closed by a guardrail, dropped by the bot flow.
NOT_CONTAINED = frozenset(
    {ENDED_ERROR, ENDED_TRANSFERRED, ENDED_ESCALATED, ENDED_GUARDRAIL, ENDED_DROPPED}
)
_EXIT = "Exit"


def held(ended: str) -> bool | None:
    """Whether a conversation that ended `ended` was contained, by the Monitor's counting rule:
    every ending but those in NOT_CONTAINED; None when how it ended was not recorded."""
    if ended == ENDED_UNREAD:
        return None
    return ended not in NOT_CONTAINED


def exit_reasons(exits: Sequence[Mapping]) -> set:
    """The reasons of the exits Genesys recorded for a session."""
    return {exit_.get("reason") for exit_ in exits if isinstance(exit_, Mapping)}
