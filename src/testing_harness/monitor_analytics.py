"""The Monitor's analytics on a lane: the KPIs over three windows, each against the equal span
before it, by day, by version, by AVA, the caller turns' times and why the AVA did not finish a
call. Every number is computed here, so the page only draws: each rate is a share
(monitor_status.share: a count under 20 calls, a rate from 20) with its n, each median the true
one, and "nothing read" for what was not read. Every rule is the Monitor's own, reused: how a call
ended (ending_detail), containment (monitor_status.contained), faults (monitor_status.faults),
tool success (evidence.tool_succeeded), slow turns (evidence.over_limit) and response time
(source_stats)."""

from __future__ import annotations

import math
import statistics
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta

from testing_harness import evidence
from testing_harness.monitor_calls import version_key
from testing_harness.monitor_conversations import (
    DETAIL_BOT_DISCONNECT,
    DETAIL_FINISHED,
    DETAIL_HUNG_UP_AFTER,
    DETAIL_HUNG_UP_BEFORE,
    DETAIL_HUNG_UP_PARTIAL,
    DETAIL_NOT_RECOGNISED,
    DETAIL_OTHER,
    DETAIL_SILENT,
    ENDED_ERROR,
    ENDED_GUARDRAIL,
    ENDED_TRANSFERRED,
    ENDED_UNREAD,
    counted_ones,
    ending,
    ending_detail,
)
from testing_harness.monitor_lane import aware, day
from testing_harness.monitor_status import RATE_MIN_CALLS, contained, faults, share
from testing_harness.monitor_timing import (
    LONG_TURN_MS,
    P90,
    SOURCE_ORDER,
    median_ms,
    response,
    source_stats,
    timed_turns,
)
from testing_harness.monitor_value import value

# each way a call ended (ending_detail) as its KPI's key: the calls the AVA held (contained),
# then the calls the bot flow dropped, then the rest
DETAIL_KEYS = {
    DETAIL_FINISHED: "finished",
    DETAIL_HUNG_UP_BEFORE: "hungUpBefore",
    DETAIL_HUNG_UP_AFTER: "hungUpAfter",
    DETAIL_HUNG_UP_PARTIAL: "hungUpPartial",
    DETAIL_OTHER: "other",
    DETAIL_SILENT: "silent",
    DETAIL_NOT_RECOGNISED: "recognitionFailed",
    DETAIL_BOT_DISCONNECT: "botDisconnected",
    ENDED_GUARDRAIL: "guardrail",
    ENDED_TRANSFERRED: "transferred",
    ENDED_ERROR: "errors",
}
# the KPIs that are a share, so a window's change against the span before it is in points
RATE_KPIS = (*DETAIL_KEYS.values(), "contained", "toolSuccess", "faults")


def kpis(conversations: Sequence[Mapping]) -> dict:
    """The one KPI function: the windows, the tables and the alerts all call it. Over the
    lane's conversations (voice_conversations): the calls, how many had their ending read, each
    way they ended as a share of those, the calls the bot flow dropped, containment as the
    Contained reading counts it, the handle time and the caller turns a call (true medians, with
    n, each for one source: by_source), tool success by the one rule over every tool call, and
    the calls with a fault. Went silent is a share of the calls that kept a bot result or a
    category (silent)."""
    held = contained(conversations)  # the one containment rule, and its n: the endings read
    read = held["of"]
    ended = Counter(ending_detail(c) for c in counted_ones(conversations))
    return {
        "calls": len(conversations),
        "read": read,
        "unread": held["unread"],
        **{key: share(ended[detail], read) for detail, key in DETAIL_KEYS.items()},
        "silent": silent(conversations),
        "dropped": share(held["dropped"], read),
        "contained": share(held["count"], read),
        "handle": handle(conversations),
        "turns": caller_turns(conversations),
        "toolSuccess": tool_success(conversations),
        "faults": fault_share(conversations),
    }


def fault_share(conversations: Sequence[Mapping]) -> dict:
    """The calls with a fault as a share of those whose metrics were read, with the calls whose
    exits were not read (`exitsUnread`: their error exits could not be counted) and whose metrics
    were not (`unread`), from the one function the Faults reading uses (monitor_status.faults),
    and said beside the share."""
    broke = faults(conversations)
    told = share(broke["calls"], broke["of"])
    missing = broke["exitsUnread"]
    said = f"{told['said']}, error exits not read for {missing}" if missing else told["said"]
    return {**told, "said": said, "exitsUnread": missing, "unread": broke["unread"]}


def silent(conversations: Sequence[Mapping]) -> dict:
    """The calls that went silent (their session expired: dropped, ending_detail) as a share of
    the calls whose ending was read and that kept Genesys's bot result or its category, either
    of which tells it: a line that kept neither cannot show it, so it is counted in
    `notRecorded` and said "not recorded", never counted as not silent."""
    read = [c for c in counted_ones(conversations) if ending(c) != ENDED_UNREAD]
    kept = [c for c in read if _told(c)]
    told = share(sum(1 for c in kept if ending_detail(c) == DETAIL_SILENT), len(kept))
    missing = len(read) - len(kept)
    if not missing:
        return {**told, "notRecorded": 0}
    said = f"{told['said']}, not recorded for {missing}" if kept else f"not recorded for {missing}"
    return {**told, "said": said, "notRecorded": missing}


def _told(conversation: Mapping) -> bool:
    """Whether a call kept a code that tells an expired session: its bot result or category."""
    return any(conversation.get(k) is not None for k in ("botResult", "botResultCategory"))


def by_source(
    conversations: Sequence[Mapping], figure: Callable[[Sequence[Mapping]], dict]
) -> dict:
    """A figure (a median with its n) for one source, never two pooled: a chat lasts and turns
    unlike a call. The source is chosen as the Response reading chooses its own (SOURCE_ORDER: a
    call first, then a chat), the first with an n; the other sources' figures are listed beside it
    in `others`, as the Response reading's offTarget lists its other sources."""
    found = [
        {"source": source, **told}
        for source in SOURCE_ORDER
        if (mine := [c for c in conversations if c["source"] == source])
        and (told := figure(mine))["n"]
    ]
    if not found:
        return {"source": None, **figure([]), "others": []}
    return {**found[0], "others": found[1:]}


def handle(conversations: Sequence[Mapping]) -> dict:
    """How long a call lasted, from its start to its end, for one source (by_source): the true
    median (median_ms) over the calls whose length is known, with n. None of none."""
    return by_source(conversations, _handle)


def _handle(conversations: Sequence[Mapping]) -> dict:
    lengths = [c["durationMs"] for c in conversations if evidence.is_timed(c.get("durationMs"))]
    return {"medianMs": median_ms(lengths) if lengths else None, "n": len(lengths)}


def caller_turns(conversations: Sequence[Mapping]) -> dict:
    """The caller turns a call (evidence.is_caller_turn) for one source (by_source): the true
    median, with n. A call read in part has turns missing, so it is left out. The median of a
    count is said as it is (half of an even count's middle two may be .5), never rounded to a
    turn that did not happen."""
    return by_source(conversations, _caller_turns)


def _caller_turns(conversations: Sequence[Mapping]) -> dict:
    counts = [
        sum(1 for t in c["turns"] if evidence.is_caller_turn(t))
        for c in conversations
        if not c.get("partial")
    ]
    return {"median": _exact_median(counts), "n": len(counts)}


def _exact_median(values: Sequence[int]) -> int | float | None:
    if not values:
        return None
    middle = statistics.median(values)
    return int(middle) if middle == int(middle) else middle


def tool_success(conversations: Sequence[Mapping]) -> dict:
    """The tool calls Genesys recorded that succeeded (evidence.tool_succeeded, the one rule) of
    every tool call, over the calls whose metrics were read (counted_ones, as the Tools row
    counts them); of none, "nothing read"."""
    results = [
        r for c in counted_ones(conversations) for r in c["metrics"].get("toolResults") or []
    ]
    return share(sum(1 for r in results if evidence.tool_succeeded(r)), len(results))


# The three windows a reading is shown over, each against the equal span just before it (every
# kept call has none before it): (key, label, span).
WINDOWS = (
    ("24h", "the last 24 hours", timedelta(hours=24)),
    ("7d", "the last 7 days", timedelta(days=7)),
    ("all", "every kept call", None),
)
BUCKET_MS = 500  # the caller turns' times in half seconds to LONG_TURN_MS, then one "over it"


def analytics(
    conversations: Sequence[Mapping],
    taken_at: str,
    account: Mapping,
    *,
    read: Mapping | None = None,
) -> dict:
    """A lane's analytics over every kept call of the lane, as of `taken_at`, the value from the
    project's cost facts (`account`). A call counts in a window and a day by its start; a call with
    no readable start, or one after `taken_at`, is in no part of the analytics and counted
    (`undated`: dated, the one rule). The response time by version and AVA and the turn times read
    the one source the Response reading's rule chooses over these calls, never pooled. `read` is
    what the lane read (covered): each window and the span before it say the parts of it they hold;
    None, not known, claims none."""
    taken = aware(taken_at)
    if taken is None:
        raise ValueError(f"taken_at {taken_at!r} is not a time")
    starts, undated = dated(conversations, taken)
    calls = [c for c, _ in starts]  # every table reads these, never an undated call
    source = chosen_source(calls)
    return {
        "rateMin": RATE_MIN_CALLS,
        "simulated": 0,  # every call here is a real one: the key stays for the page
        "undated": len(undated),
        "windows": [
            window(key, label, span, starts, taken, account, read) for key, label, span in WINDOWS
        ],
        "byDay": by_day(starts),
        "byVersion": by_version(calls, source),
        "byAva": by_ava(calls, source),
        **several(calls),
        "turnTimes": turn_times(calls, source),
        "whyNot": why_not(calls),
    }


def window(
    key: str,
    label: str,
    span: timedelta | None,
    starts: Sequence[tuple[Mapping, datetime]],
    taken: datetime,
    account: Mapping,
    read: Mapping | None = None,
) -> dict:
    """One window: the calls that started from its start through `taken`, their KPIs and value,
    and the same over the equal span just before it, which ends where the window starts (a call
    on that edge is the window's, never both). Every kept call runs from the first of them. Each
    span says the parts the lane read (covered); a change is given only when both were wholly
    read."""
    if span is None:
        mine = [c for c, _ in starts]
        start = min((when for _, when in starts), default=None)
        before = None
    else:
        start = taken - span
        mine = [c for c, when in starts if start <= when <= taken]
        prior = [c for c, when in starts if start - span <= when < start]
        before = {
            "from": (start - span).isoformat(),
            "to": start.isoformat(),
            "kpis": kpis(prior),
            **covered(start - span, start, read),
        }
    now = kpis(mine)
    here = covered(start, taken, read) if start else {"partial": False, "covered": []}
    whole = before is not None and not before["partial"] and not here["partial"]
    return {
        "key": key,
        "label": label,
        "from": start.isoformat() if start else None,
        "to": taken.isoformat(),
        **here,
        "kpis": now,
        "previous": before,
        "changes": changes(now, before["kpis"] if whole else None),
        "value": value(now, account),
    }


def covered(start: datetime, end: datetime, read: Mapping | None) -> dict:
    """The parts of the span from `start` to `end` the lane read: from the lane's start
    (`read["from"]`) to the end of what was wholly read (`read["to"]`: a cut read's span is not),
    less each gap Genesys no longer held. `partial` when they are not the whole span; with `read`
    not known (None), or a time in it that is no time, no part is claimed."""
    lo, hi = (aware((read or {}).get(k)) for k in ("from", "to"))
    if lo is None or hi is None:
        return {"partial": True, "covered": []}
    parts = [(max(start, lo), min(end, hi))]
    for gap in read.get("gaps") or []:
        g_from, g_to = aware(gap.get("from")), aware(gap.get("to"))
        if g_from is None or g_to is None:
            return {"partial": True, "covered": []}
        parts = [(a, min(b, g_from)) for a, b in parts] + [(max(a, g_to), b) for a, b in parts]
    held = sorted((a, b) for a, b in parts if a < b)
    return {
        "partial": held != [(start, end)],
        "covered": [{"from": a.isoformat(), "to": b.isoformat()} for a, b in held],
    }


def changes(now: Mapping, before: Mapping | None) -> dict:
    """Each rate KPI's change in percentage points, only when both spans have a rate (20 calls
    each, monitor_status.share), so the page never works one out; else None."""
    return {key: _points(now[key], before[key] if before else None) for key in RATE_KPIS}


def _points(now: Mapping, before: Mapping | None) -> int | None:
    if before is None or now["rate"] is None or before["rate"] is None:
        return None
    return now["rate"] - before["rate"]


def why_not(conversations: Sequence[Mapping]) -> dict:
    """The calls the AVA did not finish, by how they ended, most first (ties in DETAIL_KEYS'
    order), with the calls whose ending was read and those whose ending was not."""
    told = kpis(conversations)
    found = [
        {"detail": detail, "count": told[key]["count"]}
        for detail, key in DETAIL_KEYS.items()
        if detail != DETAIL_FINISHED and told[key]["count"]
    ]
    return {
        "read": told["read"],
        "unread": told["unread"],
        "details": sorted(found, key=lambda row: -row["count"]),
    }


def answered(conversation: Mapping) -> set[tuple[str, str | None]]:
    """Every (AVA, version) that answered a turn in a call, the one attribution byVersion and byAva
    share: its turns' own (a line that names each turn's AVA), an AVA none of whose turns kept a
    version with none (not recorded); else, for a line whose turns name no AVA, the call's AVA with
    each version it reached, or with none. Every call is in a version's row; a call that reached two
    is in both."""
    seen = {(t["ava"], t.get("version")) for t in conversation["turns"] if t.get("ava")}
    versioned = {(ava, v) for ava, v in seen if v is not None}
    named = {ava for ava, _ in versioned}
    pairs = versioned | {(ava, None) for ava, _ in seen if ava not in named}
    if pairs:
        return pairs
    reached = conversation.get("versions") or []
    return {(conversation["ava"], v) for v in reached} or {(conversation["ava"], None)}


def several(conversations: Sequence[Mapping]) -> dict:
    """How many calls reached more than one AVA, and more than one version (answered), so the
    page can say byAva's and byVersion's rows may add up to more than the calls."""
    reached = [answered(c) for c in conversations]
    return {
        "severalAvas": sum(1 for pairs in reached if len({ava for ava, _ in pairs}) > 1),
        "severalVersions": sum(1 for pairs in reached if len(pairs) > 1),
    }


def by_day(dated: Sequence[tuple[Mapping, datetime]]) -> list[dict]:
    """One row a UTC day with a call, the oldest first: its calls by how they ended, contained
    and faults as shares, the versions that answered and those that answered for the first time
    that day (so the page marks the day a version came in). The first kept day has none: the
    calls before it were not kept, so the data cannot show a version was new on it."""
    days: dict[date, list[Mapping]] = {}
    for c, when in sorted(dated, key=lambda pair: pair[1]):
        days.setdefault(when.astimezone(UTC).date(), []).append(c)
    first: dict[tuple, date] = {}
    for on, calls in days.items():
        for c in calls:
            for pair in answered(c):
                first.setdefault(pair, on)
    opening = min(days, default=None)
    return [_day_row(on, calls, first, on == opening) for on, calls in days.items()]


def _day_row(
    on: date, calls: Sequence[Mapping], first: Mapping[tuple, date], opening: bool
) -> dict:
    pairs = {pair for c in calls for pair in answered(c) if pair[1] is not None}
    ordered = sorted(pairs, key=lambda pair: (pair[0], version_key(pair[1])))
    return {
        "day": on.isoformat(),
        "said": day(on.isoformat()),
        **day_counts(calls),
        "versions": [_named(pair) for pair in ordered],
        "newVersions": [_named(pair) for pair in ordered if first[pair] == on and not opening],
    }


def day_counts(calls: Sequence[Mapping]) -> dict:
    """A day's calls by how they ended (kpis, the one count): each detail's count, the calls the bot
    flow dropped (the three kinds together), the calls whose bot result or ending was not recorded,
    and contained and faults as shares. The Contained row of the folded details is built from these
    too (monitor_details.contained_rows), so one day never shows two "contained" counts."""
    told = kpis(calls)
    return {
        "calls": told["calls"],
        **{key: told[key]["count"] for key in DETAIL_KEYS.values()},
        "dropped": told["dropped"]["count"],
        "silentNotRecorded": told["silent"]["notRecorded"],
        "unread": told["unread"],
        "contained": told["contained"],
        "faults": told["faults"],
    }


def dated(
    conversations: Sequence[Mapping], taken: datetime
) -> tuple[list[tuple[Mapping, datetime]], list[Mapping]]:
    """The calls the analytics can hold, each with its start, and the others (`undated`, the one
    rule every part of the analytics and the Contained row reads): a call with no readable start, or
    one that started after `taken`, is in no window, on no day and in no table."""
    pairs = [
        (c, when)
        for c in conversations
        if (when := aware(c.get("at"))) is not None and when <= taken
    ]
    held = {id(c) for c, _ in pairs}
    return pairs, [c for c in conversations if id(c) not in held]


def _named(pair: tuple[str, str | None]) -> dict:
    return {"ava": pair[0], "version": pair[1]}


def by_version(conversations: Sequence[Mapping], source: str | None) -> list[dict]:
    """Per AVA and version: when it first and last answered, its KPIs and its response time on
    `source`; the AVAs in order, each one's newest version first, a version not recorded last. A
    call counts for every AVA and version that answered a turn in it (answered), so the rows may
    add up to more than the calls (severalVersions says how many reached more than one)."""
    groups: dict[tuple, list[Mapping]] = {}
    for c in conversations:
        for pair in answered(c):
            groups.setdefault(pair, []).append(c)
    return [_version_row(pair, groups[pair], source) for pair in newest_first(groups)]


def newest_first(pairs: Collection[tuple[str, str | None]]) -> list[tuple[str, str | None]]:
    """(AVA, version) pairs, the AVAs in order, each one's numbered versions newest first
    (monitor_calls.version_key), then any that is no number, then the one not recorded."""
    out = []
    for ava in sorted({a for a, _ in pairs}):
        mine = [v for a, v in pairs if a == ava and v is not None]
        numbered = [v for v in mine if version_key(v)[0] == 0]
        named = sorted(numbered, key=version_key, reverse=True)
        named += sorted(v for v in mine if v not in numbered)
        none = [None] if (ava, None) in pairs else []
        out += [(ava, v) for v in [*named, *none]]
    return out


def _version_row(
    pair: tuple[str, str | None], calls: Sequence[Mapping], source: str | None
) -> dict:
    starts = [when for c in calls if (when := aware(c.get("at"))) is not None]
    return {
        **_named(pair),
        "firstAt": min(starts).isoformat() if starts else None,
        "lastAt": max(starts).isoformat() if starts else None,
        "kpis": kpis(calls),
        "response": row_response(calls, source),
    }


def by_ava(conversations: Sequence[Mapping], source: str | None) -> list[dict]:
    """Per AVA that answered, its KPIs and response time on `source`: only when more than one
    answered (one AVA's row would be the windows again), the AVAs in order. A call counts for
    every AVA that answered a turn in it (answered, as byVersion counts), so the rows may add up
    to more than the calls (severalAvas says how many reached more than one)."""
    groups: dict[str, list[Mapping]] = {}
    for c in conversations:
        for ava in sorted({ava for ava, _ in answered(c)}):
            groups.setdefault(ava, []).append(c)
    if len(groups) < 2:
        return []
    return [
        {"ava": ava, "kpis": kpis(calls), "response": row_response(calls, source)}
        for ava, calls in sorted(groups.items())
    ]


def chosen_source(conversations: Sequence[Mapping]) -> str | None:
    """The source the Response reading's rule (monitor_timing.response) chooses over these calls:
    the first with timed turns (a call before a chat); None when no turn was timed."""
    return response(source_stats(timed_turns(conversations)), ()).get("source")


ROW_RESPONSE = ("source", "turns", "medianMs", "p90Ms", "slowestMs", "basis")


def row_response(calls: Sequence[Mapping], source: str | None) -> dict:
    """A row's response time on `source` alone, by the Response reading's own rule: n, the true
    median, the slowest turn, and a p90 only from P90_MIN_TURNS turns (None under it). With no
    turn timed on `source`, n is 0 and the rest None."""
    stats = [s for s in source_stats(timed_turns(calls)) if s["source"] == source]
    if not stats:
        return {"source": source, "turns": 0, **dict.fromkeys(ROW_RESPONSE[2:])}
    told = response(stats, ())
    row = {key: told[key] for key in ROW_RESPONSE}
    return {**row, "p90Ms": row["p90Ms"] if row["basis"] == P90 else None}


def turn_times(conversations: Sequence[Mapping], source: str | None) -> dict:
    """The caller turns timed on `source`, in half-second buckets to LONG_TURN_MS and one bucket for
    over it, each split by whether the turn called a tool, with n and the share over their limit
    (evidence.over_limit). A bucket holds the turns over its fromMs up to and including its toMs
    (the first from 0), so the 3 s and 6 s limits and the 10 s one fall on bucket edges the way the
    rules count: a turn on its limit is on time and sits below the edge."""
    turns = [t for c, _, t in timed_turns(conversations) if c["source"] == source]
    last = LONG_TURN_MS // BUCKET_MS
    counts = Counter((_bucket(t["ms"], last), _called_a_tool(t)) for t in turns)
    buckets = [
        {
            "fromMs": n * BUCKET_MS,
            "toMs": None if n == last else (n + 1) * BUCKET_MS,
            "noTool": counts[(n, False)],
            "withTool": counts[(n, True)],
        }
        for n in range(last + 1)
    ]
    over = sum(1 for t in turns if evidence.over_limit(t))
    return {"source": source, "n": len(turns), "over": share(over, len(turns)), "buckets": buckets}


def _bucket(ms: float, last: int) -> int:
    """The bucket of a turn's time, up to and including its edge; the last is over LONG_TURN_MS."""
    return min(max(math.ceil(ms / BUCKET_MS) - 1, 0), last)


def _called_a_tool(turn: Mapping) -> bool:
    """Whether a turn called a tool, as the slow rule tells it (evidence.slow_limit gives such a
    turn the longer limit), so the chart and the slow count split turns the same way."""
    return evidence.slow_limit(turn) == evidence.SLOW_TOOL_TURN_MS
