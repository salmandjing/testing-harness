"""An SMS conversation's evidence: a text session through a bot flow, read back from Architect's
execution history. The AVA call action in that history holds the AVA's own turns: what it heard
and said, each tool with its input, output and times, and how it ended. transcript() gives the
checks (sms_gate) their shape; metrics() gives each tool's result and the AVA's exit."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime

AVA_ACTION = "actionCallAgenticVirtualAgent"
_EXIT = "Exit"


def ava_steps(flows: Sequence[Mapping]) -> list[dict]:
    """Each AVA execution in the execution history, once, in the order they began. Through a
    Navigator the history holds one execution several times, as growing snapshots (the same
    executionId, each later one holding more turns; a run in a real org, 2026-12-10): the last,
    the fullest, is its step, where the first snapshot ran. A call action with no executionId is a
    step of its own, as a line's is."""
    steps: list[dict] = []
    at: dict[str, int] = {}
    for body in _ava_actions(flows):
        key = body.get("executionId")
        if key is None:
            steps.append(body)
        elif key in at:
            steps[at[key]] = body
        else:
            at[key] = len(steps)
            steps.append(body)
    return steps


def _ava_actions(flows: Sequence[Mapping]) -> list[dict]:
    """Each AVA call action in the execution history, snapshots included, in the order they ran."""
    return [
        body
        for flow in flows
        for step in flow.get("execution") or []
        for kind, body in step.items()
        if kind == AVA_ACTION
    ]


def read(steps: Sequence[Mapping]) -> tuple[list[dict], dict]:
    """The AVA's transcript and metrics over every execution of a session (ava_steps), in
    order: each execution's turns after the one before, their tool results and exits together.
    One execution reads as transcript() and metrics() read it."""
    turns = [turn for step in steps for turn in transcript(step)]
    read_each = [metrics(step) for step in steps]
    joined = {
        "found": True,
        "toolResults": [result for found in read_each for result in found["toolResults"]],
        "guardrails": [],
        "exits": [exit_ for found in read_each for exit_ in found["exits"]],
    }
    return turns, joined


def path(flows: Sequence[Mapping]) -> list[str]:
    """The kind of each step the session ran through, flow by flow: the path a record keeps."""
    return [kind for flow in flows for step in flow.get("execution") or [] for kind in step]


def transcript(step: Mapping) -> list[dict]:
    """The AVA's turns as the checks read them: what the caller said (None for the AVA's opening),
    what the AVA said, its tool calls and their results, the reply's time, and Exit on the last
    turn once the AVA ended the conversation."""
    turns = []
    for heard, said, tools in _paired(step):
        turns.append(
            {
                "user": _words(heard) or None,
                "reply": " ".join(words for words in map(_words, said) if words),
                "next": "WaitForInput",
                "calls": [
                    {"tool": tool.get("toolName"), "input": _action(tool).get("input") or {}}
                    for tool in tools
                ],
                "results": [
                    {
                        "tool": tool.get("toolName"),
                        "output": _parsed(_action(tool)["successOutput"]),
                    }
                    for tool in tools
                    if "successOutput" in _action(tool)
                ],
                "ms": _ms(
                    (heard or {}).get("dateTime"), (said[-1] if said else {}).get("dateTime")
                ),
            }
        )
    if turns and (step.get("outputData") or {}).get("exitReason"):
        turns[-1]["next"] = _EXIT
    return turns


def _paired(step: Mapping) -> list[tuple[Mapping | None, list[Mapping], list[Mapping]]]:
    """Each caller line with what followed it until the next one: the replies and the tools; the
    AVA's opening comes first, with no line. A voice call's entry holds a line and its reply; a
    text session's history gives each its own entry."""
    paired: list[tuple[Mapping | None, list[Mapping], list[Mapping]]] = []
    for turn in _turns(step):
        heard = turn.get("fromParticipant")
        if heard or not paired:
            paired.append((heard or None, [], []))
        if turn.get("toParticipant"):
            paired[-1][1].append(turn["toParticipant"])
        paired[-1][2].extend(turn.get("tools") or [])
    return paired


def metrics(step: Mapping) -> dict:
    """Each tool's latency and whether it returned, and how the AVA ended, in the shape the
    signals read. A tool with no successOutput has no result, and the signals flag it."""
    results = [
        {
            "tool": tool.get("toolName"),
            "success": True if "successOutput" in _action(tool) else None,
            "latencyMs": _ms(tool.get("startDateTime"), tool.get("endDateTime")),
        }
        for turn in _turns(step)
        for tool in turn.get("tools") or []
    ]
    reason = (step.get("outputData") or {}).get("exitReason")
    exits = [{"type": _EXIT, "reason": reason, "count": 1}] if reason else []
    return {"found": True, "toolResults": results, "guardrails": [], "exits": exits}


def _turns(step: Mapping) -> list[dict]:
    return [entry.get("turn") or {} for entry in step.get("execution") or []]


def _action(tool: Mapping) -> Mapping:
    """A tool's action entry (dataAction, for a Data Action), whichever kind it is."""
    return next((value for value in tool.values() if isinstance(value, Mapping)), {})


def _words(participant: Mapping | None) -> str:
    """The words in a participant entry, whatever the channel: a caller's transcription, each
    item's text (what the AVA said), or a plain text field."""
    found: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, Mapping):
            if isinstance(node.get("transcription"), Mapping):
                found.append(str(node["transcription"].get("text") or ""))
                return
            for key, value in node.items():
                if key == "text" and isinstance(value, str):
                    found.append(value)
                elif key != "alternates":
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(participant or {})
    return " ".join(text for text in found if text).strip()


def _stamp(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _ms(start: object, end: object) -> int | None:
    begun, done = _stamp(start), _stamp(end)
    return round((done - begun).total_seconds() * 1000) if begun and done else None


def _parsed(output: object) -> object:
    if isinstance(output, str):
        try:
            return json.loads(output)
        except json.JSONDecodeError:
            return output
    return output
