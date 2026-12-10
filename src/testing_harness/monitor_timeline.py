"""A kept call's timeline: what happened in a call, turn by turn, in numbers and Genesys's codes,
never words. Each turn's time and place in the call, whose it was, its ask-action result, whether
it was slow and each tool's fault by the one rules (evidence.over_limit, evidence.tool_faults),
its guardrails and how the session ended on it. A line that kept no codes reads them as None:
not recorded."""

from __future__ import annotations

from collections.abc import Mapping

from testing_harness import evidence
from testing_harness.monitor_conversations import tool_result
from testing_harness.monitor_lane import span_ms


def timeline(conversation: Mapping) -> list[dict]:
    """Each turn of a conversation (monitor_conversations.voice_conversations), numbered from 0
    as the Faults and Response time rows number turns, `offsetMs` from the call's start."""
    start = conversation.get("at")
    return [_step(n, turn, start) for n, turn in enumerate(conversation["turns"])]


def _step(n: int, turn: Mapping, start: object) -> dict:
    end = turn.get("end")
    return {
        "n": n,
        "at": turn.get("at"),
        "offsetMs": span_ms(start, turn.get("at")),
        "ms": turn.get("spanMs"),  # Genesys's span of the turn, the greeting's too
        "caller": evidence.is_caller_turn(turn),
        "navigator": bool(turn.get("navigator")),
        "ava": turn.get("ava"),
        "version": turn.get("version"),
        "result": turn.get("result"),
        "slow": evidence.over_limit(turn),
        "guardrails": turn.get("guardrails"),
        "tools": [_tool(x) for x in turn.get("tools") or [] if isinstance(x, Mapping)],
        "end": dict(end) if isinstance(end, Mapping) else None,
    }


def _tool(tool: Mapping) -> dict:
    return {
        "name": tool.get("name"),
        "type": tool.get("type"),
        "status": tool.get("status"),
        "latencyMs": tool.get("latencyMs"),
        "fault": fault(tool),
    }


def fault(tool: Mapping) -> str | None:
    """The one fault rule (evidence.tool_faults) read for this one tool call: its reason (failed,
    timed out, no verdict), or None when it succeeded in time. A call's faults on the timeline are
    the ones the Faults row counts for it."""
    name = tool.get("name")
    one = [{"calls": [{"tool": name}], "results": [{"tool": name}]}]
    found = evidence.tool_faults(one, {"found": True, "toolResults": [tool_result(tool)]})
    return found[0]["reason"] if found else None
