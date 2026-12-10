"""What the Monitor's folded rows show: each call, each failure and guardrail with its call, each
tool's calls per source, the response time per source and the slowest turns of each, and the
calls by day. Numbers and ids only: a kept call holds no words, so a call's row opens to its
timeline and its link into Genesys Cloud."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from testing_harness import evidence
from testing_harness.monitor_conversations import (
    ending,
    ending_detail,
    read_ones,
    tool_rows,
)
from testing_harness.monitor_links import interaction_link
from testing_harness.monitor_timeline import timeline
from testing_harness.monitor_timing import (
    P90_MIN_TURNS,
    SLOWEST_SHOWN,
    median_ms,
    nearest_rank,
)

# the Contained row of the calls in no day: no readable start, or one after the snapshot
# (monitor_analytics.dated)
NO_START = "no start time, or after the snapshot"
# The kinds the Faults row lists: a tool-failed or guardrail detail holds only a tool name, a
# latency and a Genesys category.
EVENT_KINDS = (evidence.TOOL_FAILED, evidence.ERROR_EXIT, evidence.GUARDRAIL)
# The Conversations row lists the newest this many kept calls; `callsLeft` says how many more
# were kept.
CALLS_SHOWN = 500


def details(
    conversations: Sequence[Mapping],
    timed: Sequence[tuple],
    stats: Sequence[Mapping],
    region: str,
) -> dict:
    """What the folded rows show of the judged calls: each failure and guardrail with its call,
    each tool's calls per source, the response time per source and the slowest turns of each.
    `criteria` is always empty (the Monitor reads calls, not test criteria): the key stays for
    the page that reads it."""
    return {
        "faults": _events(conversations),
        "tools": _tools(conversations),
        "toolsNote": tools_note(),
        "response": {"sources": [dict(s) for s in stats], "p90MinTurns": P90_MIN_TURNS},
        "slowest": [
            _slow_row(c, n, t, region) for s in stats for c, n, t in _slowest(timed, s["source"])
        ],
        "criteria": [],
    }


def contained_rows(days: Sequence[Mapping], undated: Mapping | None) -> list[dict]:
    """The Contained row, in the keys the page reads (day, calls, contained, hungUp, transferred,
    errors, guardrail, dropped, unread), built from the analytics' days (monitor_analytics.by_day,
    the earliest first) so one day never shows two "contained" counts: contained counts the
    hang-ups, as the tile does, and hungUp names them apart. `undated` is the calls in no day
    (monitor_analytics.dated) counted by the same rule (monitor_analytics.day_counts), or None: they
    come last, under their own text."""
    rows = [_contained_row(d["said"], d) for d in days]
    return [*rows, _contained_row(NO_START, undated)] if undated else rows


def _contained_row(said: str, counts: Mapping) -> dict:
    hung_up = sum(counts[key] for key in ("hungUpBefore", "hungUpAfter", "hungUpPartial"))
    return {
        "day": said,
        "calls": counts["calls"],
        "contained": counts["contained"]["count"],
        "hungUp": hung_up,
        "transferred": counts["transferred"],
        "errors": counts["errors"],
        "guardrail": counts["guardrail"],
        "dropped": counts["dropped"],
        "unread": counts["unread"],
    }


def _call(conversation: Mapping) -> dict:
    """One call: how it went in numbers. `scenario`, `sample`, `uat` and `history` are always
    empty here (a kept call is no scripted test and keeps no words): the keys stay for the page
    that reads them."""
    turns = conversation["turns"]
    calls = [call.get("tool") for turn in turns for call in turn.get("calls") or []]
    timed = [
        t["ms"] for t in turns if evidence.is_caller_turn(t) and evidence.is_timed(t.get("ms"))
    ]
    return {
        "at": conversation["at"],
        "ava": conversation["ava"],
        "stage": conversation["stage"],
        "source": conversation["source"],
        "scenario": None,
        "sample": None,
        "sessionId": conversation["sessionId"],
        "conversationId": conversation.get("conversationId"),
        "versions": list(conversation.get("versions") or []),
        "uat": False,
        "partial": bool(conversation.get("partial")),
        "observed": conversation["observed"],
        "ending": ending(conversation),
        "turns": sum(1 for t in turns if evidence.is_caller_turn(t)),
        "toolCalls": len(calls),
        "tools": list(dict.fromkeys(name for name in calls if name)),
        "longestMs": max(timed) if timed else None,
        "history": None,
    }


def live_calls(every: Sequence[Mapping], judged: Sequence[Mapping], region: str) -> dict:
    """The Conversations row: every kept call of the lane (`every`, newest first), at most
    CALLS_SHOWN, each marked `judged` when the readings count it, and `callsLeft`, the kept calls
    not listed. The Faults, tools and slowest rows count the judged calls only."""
    counted = {c["sessionId"] for c in judged}
    shown = list(every[:CALLS_SHOWN])
    return {
        "calls": [live_call(c, c["sessionId"] in counted, region) for c in shown],
        "callsLeft": len(every) - len(shown),
    }


def live_call(conversation: Mapping, judged: bool, region: str) -> dict:
    """A call's row: how it went in numbers, whether the readings judge it, its length, how it
    ended in its kinds (ending_detail), Genesys's codes for it, its link into Genesys Cloud (where
    its transcript is), how many of Genesys's values for it no code's list holds (`unknownCodes`,
    monitor_codes: each kept as None) and its timeline."""
    return {
        **_call(conversation),
        "judged": judged,
        "durationMs": conversation.get("durationMs"),
        "detail": ending_detail(conversation),
        "botResult": conversation.get("botResult"),
        "channel": conversation.get("channel"),
        "link": interaction_link(region, conversation.get("conversationId")),
        "unknownCodes": conversation.get("unknownCodes") or 0,
        "timeline": timeline(conversation),
    }


def _events(conversations: Sequence[Mapping]) -> list[dict]:
    """Each failure and guardrail, with where it was, among the conversations whose metrics were
    read. Tool-failed and guardrail details hold only a tool name, a latency and a Genesys
    category."""
    return [
        {
            "at": c["at"],
            "ava": c["ava"],
            "stage": c["stage"],
            "source": c["source"],
            "scenario": None,
            "sample": None,
            "turn": s.get("turn"),
            "sessionId": c["sessionId"],
            "kind": s["kind"],
            "detail": s.get("detail", ""),
        }
        for c in read_ones(conversations)
        for s in c["signals"]
        if s.get("kind") in EVENT_KINDS
    ]


def tools_note() -> str:
    """What the tools table's columns count, as the page says it (the payload's, never the page's
    own words)."""
    timeout = f"{evidence.TOOL_TIMEOUT_MS // 1000} s"
    return (
        "A tool call counts under Failed or timed out when Genesys recorded it as failing or with "
        f"no verdict, when it returned nothing, or when it took {timeout} or longer. Latency is "
        "the median and the slowest of the calls that were timed; a p90 (nearest rank) is given "
        f"only from {P90_MIN_TURNS} timed calls."
    )


def _tools(conversations: Sequence[Mapping]) -> list[dict]:
    """Each tool Genesys recorded a result for, one row per tool and source (the clocks differ):
    its calls, its failed or timed out calls (evidence.tool_faults, the rule the lamp counts by)
    and its latency: n timed, the true median and the slowest, and from P90_MIN_TURNS timed calls
    a nearest-rank p90."""
    rows = []
    for (name, source), row in sorted(tool_rows(conversations).items()):
        results = row["results"]
        took = _timed(results)
        rows.append(
            {
                "tool": name,
                "source": source,
                "calls": len(results),
                "failed": row["failed"],
                "timed": len(took),
                "medianMs": median_ms(took) if took else None,
                "slowestMs": max(took) if took else None,
                "p90Ms": nearest_rank(took, 90) if len(took) >= P90_MIN_TURNS else None,
            }
        )
    return rows


def _timed(results: Sequence[Mapping]) -> list[float]:
    return [r["latencyMs"] for r in results if evidence.is_timed(r.get("latencyMs"))]


def _slowest(timed: Sequence[tuple], source: str) -> list[tuple]:
    mine = [item for item in timed if item[0]["source"] == source]
    return sorted(mine, key=lambda item: item[2]["ms"], reverse=True)[:SLOWEST_SHOWN]


def _slow_row(conversation: Mapping, number: int, turn: Mapping, region: str) -> dict:
    """One slow turn, with its call's ids and its link into Genesys Cloud, so you can open the
    call it came from."""
    return {
        "at": conversation["at"],
        "ava": conversation["ava"],
        "stage": conversation["stage"],
        "source": conversation["source"],
        "scenario": None,
        "sample": None,
        "turn": number,
        "ms": turn["ms"],
        "tools": [call.get("tool") for call in turn.get("calls") or []],
        "toolMs": _tool_ms(conversation, turn),
        "sessionId": conversation["sessionId"],
        "conversationId": conversation.get("conversationId"),
        "link": interaction_link(region, conversation.get("conversationId")),
    }


def _tool_ms(conversation: Mapping, turn: Mapping) -> int | None:
    """The turn's time in tools, when Genesys's results tell it: each tool the turn called was
    called once in the conversation, so its one result is that call's. Else None."""
    if not conversation["observed"]:
        return None
    total = 0
    results = conversation["metrics"].get("toolResults") or []
    for call in turn.get("calls") or []:
        found = [r for r in results if r.get("tool") == call.get("tool")]
        if len(found) != 1 or not evidence.is_timed(found[0].get("latencyMs")):
            return None
        total += found[0]["latencyMs"]
    return total
