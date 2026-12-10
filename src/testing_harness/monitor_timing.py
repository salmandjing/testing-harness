"""How the Monitor reads a lane's response time. A call's turns are timed by Genesys's reporting
turns: from the caller's words recognized to the answer sent. A chat on a lane's bot flow is timed
by the same reporting turns and read as its own source, never pooled with the calls. The reading
uses one source, named with its clock, n, method and the AVAs it covers; the other stays in the
details. One rule judges it: a turn is on time within 3 s, or 6 s when it called a tool, and the
reading is on target when no more than 5% of the source's turns are over that (a share judged
from 20 turns) and none took over 10 s."""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal

from testing_harness import evidence

SOURCE_VOICE = "voice"
SOURCE_CHAT = "chat"  # a Messenger chat on a lane's bot flow
SOURCE_LABELS = {
    SOURCE_VOICE: "Voice call",
    SOURCE_CHAT: "Chat (Messenger)",
}
# what callers get is read first: a call, then a chat
SOURCE_ORDER = (SOURCE_VOICE, SOURCE_CHAT)
CLOCKS = {
    SOURCE_VOICE: "reporting-turn-span",
    SOURCE_CHAT: "reporting-turn-span",
}
CLOCK_WORDS = {
    SOURCE_VOICE: (
        "on a call, Genesys's reporting turns from the caller's words recognized to the answer "
        "sent, before speech synthesis"
    ),
    SOURCE_CHAT: (
        "in a chat, Genesys's reporting turns from the message received to the answer sent"
    ),
}
# what the reading measures, on the tile: recognition to the reply sent, so the lower bound of
# what a caller hears
MEASURES = {SOURCE_VOICE: "to the answer sent", SOURCE_CHAT: "to the answer sent"}
WHERE = {
    SOURCE_VOICE: "on a call",
    SOURCE_CHAT: "in a chat",
}
METHOD = "nearest rank"
P90_MIN_TURNS = 20  # under this many timed turns a p90 is the slowest turn: the tile says so
SLOW_SHARE_LIT = 0.05  # the slow-turns lamp lights above this share of a source's timed turns
# a rate only from this many values, a count under it: the one number,
# monitor_status.RATE_MIN_CALLS for calls, and the turns a slow share is judged from
RATE_MIN = 20
LONG_TURN_MS = 10_000  # one turn this long is Watch however rare
SLOWEST_SHOWN = 5
RESPONSE_TARGET_MS = (
    evidence.SLOW_TURN_MS
)  # an advisory target: the 3 s a turn without a tool is slow over
SLOWEST, P90 = "slowest", "p90"


def nearest_rank(values: Sequence[float], percent: int) -> float:
    """The `percent`th percentile by nearest rank: always a value that happened, so with few
    turns the p90 is the slowest one."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percent / 100 * len(ordered)) - 1)]


def median_ms(values: Sequence[float]) -> int:
    """The true median of the times, rounded once, half up, to whole ms on the decimal value:
    950.5 ms is 951 ms (the median of an even count is the middle two's mean, which may be no
    turn's time; a nearest-rank p50 is a different number and must not be called the median)."""
    return int(Decimal(str(statistics.median(values))).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def secs(ms: float) -> str:
    """Seconds with one decimal, rounded half up on the decimal value: 1,250 ms is 1.3 s."""
    tenths = (Decimal(str(ms)) / 1000).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{tenths} s"


def duration(ms: float) -> str:
    """The Monitor's one duration rule: under a second in ms, under a minute seconds with one
    decimal, a minute or more minutes and whole seconds ("2 min 24 s", never "143.5 s"), an hour
    or more hours and whole minutes ("1 h 2 min"), each rounded half up once, on the value as it
    is."""
    exact = Decimal(str(ms))
    whole = exact.quantize(Decimal(1), rounding=ROUND_HALF_UP)
    if whole < 1000:
        return f"{whole} ms"
    said = secs(ms)
    if Decimal(said.removesuffix(" s")) < 60:
        return said
    seconds = int((exact / 1000).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60} s"
    minutes = int((exact / 60_000).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return f"{minutes // 60} h {minutes % 60} min"


def timed_turns(conversations: Sequence[Mapping]) -> list[tuple[Mapping, int, Mapping]]:
    """Each caller turn with a time: (its conversation, its number, the turn). The greeting is no
    turn (the caller said nothing), and a turn the org did not time is left out."""
    return [
        (c, number, turn)
        for c in conversations
        for number, turn in enumerate(c["turns"])
        if evidence.is_caller_turn(turn) and evidence.is_timed(turn.get("ms"))
    ]


def source_stats(timed: Sequence[tuple]) -> list[dict]:
    """Each source's caller turns, read on its own clock: n, the true median, the nearest-rank p90,
    the slowest turn, how many were slow or over 10 s, and the AVAs they came from. A call first,
    then a chat; a source with no timed turn is left out."""
    stats = []
    for source in SOURCE_ORDER:
        mine = [turn for c, _, turn in timed if c["source"] == source]
        if not mine:
            continue
        times = [turn["ms"] for turn in mine]
        slow = sum(1 for turn in mine if evidence.over_limit(turn))
        stats.append(
            {
                "source": source,
                "clock": CLOCKS[source],
                "clockWords": CLOCK_WORDS[source],
                "method": METHOD,
                "turns": len(times),
                "medianMs": median_ms(times),
                "p90Ms": nearest_rank(times, 90),
                "slowestMs": max(times),
                "avas": sorted({c["ava"] for c, _, _ in timed if c["source"] == source}),
                "slow": slow,
                "slowShare": slow / len(times),
                "overLong": sum(1 for ms in times if ms > LONG_TURN_MS),
            }
        )
    return stats


def slow_share_lit(stat: Mapping) -> bool:
    """Whether a source's share of turns over their limit is over SLOW_SHARE_LIT, judged only from
    RATE_MIN timed turns: a share of a handful is a count and lights nothing; one turn over
    LONG_TURN_MS still does (on_target)."""
    return stat["turns"] >= RATE_MIN and stat["slowShare"] > SLOW_SHARE_LIT


def on_target(stat: Mapping) -> bool:
    """The one rule for a source's response: no more than SLOW_SHARE_LIT of its timed turns over
    their limit (3 s, 6 s with a tool), judged from RATE_MIN turns (slow_share_lit), and none over
    LONG_TURN_MS at any n."""
    return not slow_share_lit(stat) and stat["slowestMs"] <= LONG_TURN_MS


def rule_words() -> str:
    """The rule on_target applies, as the tile says it."""
    return (
        f"a turn is on time within {duration(RESPONSE_TARGET_MS)}, or "
        f"{duration(evidence.SLOW_TOOL_TURN_MS)} when it called a tool; the reading is on target "
        f"when no more than {SLOW_SHARE_LIT:.0%} of turns are over that (judged from {RATE_MIN} "
        f"turns) and none took over {duration(LONG_TURN_MS)}"
    )


def response(stats: Sequence[Mapping], avas: Sequence[str]) -> dict:
    """The response reading: the first source with timed turns (a call, else a chat). Its big
    number is the p90 from P90_MIN_TURNS turns on, else the slowest turn (a p90 of a handful of
    turns is that turn); both stay in it, with n, the method, the source, its clock, the AVAs it
    covers and the lane's AVAs it leaves to another source (`left`), whether the source is on
    target by on_target's rule, and the other sources that are not (`offTarget`: the tile names
    them, so a calm reading never hides one)."""
    if not stats:
        return {
            "unavailable": "no turn was timed",
            "targetMs": RESPONSE_TARGET_MS,
            "toolTargetMs": evidence.SLOW_TOOL_TURN_MS,
            "rule": rule_words(),
        }
    chosen = stats[0]
    basis = P90 if chosen["turns"] >= P90_MIN_TURNS else SLOWEST
    keep = ("source", "clock", "clockWords", "method", "turns", "medianMs", "p90Ms", "slowestMs")
    return {
        **{k: chosen[k] for k in keep},
        "measures": MEASURES.get(chosen["source"]),
        "basis": basis,
        "valueMs": chosen["p90Ms"] if basis == P90 else chosen["slowestMs"],
        "targetMs": RESPONSE_TARGET_MS,
        "toolTargetMs": evidence.SLOW_TOOL_TURN_MS,
        "onTarget": on_target(chosen),
        "rule": rule_words(),
        "avas": list(chosen["avas"]),
        "left": [ava for ava in avas if ava not in chosen["avas"]],
        "offTarget": [
            {k: other[k] for k in ("source", "slowestMs", "overLong", "turns")}
            for other in stats[1:]
            if not on_target(other)
        ],
    }
