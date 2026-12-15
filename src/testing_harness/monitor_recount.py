"""The Monitor counted twice: a second count of the numbers the Monitor computes for a lane, from
the lane's kept calls, compared with the snapshot as written to monitor.json, so a rule changed in
one count and not the other shows as a number that differs, on the page and in the command's line.

Its worth is being different code that reaches the same numbers: it imports only the standard
library and its own second module, monitor_recount_rows (a test reads the imports of both), and is
written from the Monitor's rules in words, not from the first count's functions. Pure, it never
raises on odd input (what it cannot recount is said in `differs`, never skipped), and is advisory:
no reading or status word changes. NOT_COUNTED names what the page shows and it does not count,
Genesys's lamps first."""

from __future__ import annotations

import math
import operator
import re
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

from testing_harness.monitor_recount_rows import (
    BOT_RESULTS,
    CANNOT,
    CATEGORIES,
    DETAILS,
    DROPPED,
    FROM,
    LISTED,
    UNREAD,
    WORDS,
    _cannot,
    _dig,
    _half_up,
    _items,
    _keyed,
    _maps,
    _median,
    _ms,
    _name,
    _num,
    _percent,
    _plain,
    _rank90,
    _rate,
    _said,
    _same,
    _text,
    _time,
    _tool,
    _turn_tools,
    _version,
    call_faults,
    call_row,
    changes,
    earlier,
    faults,
    history,
    listed,
    response_rows,
)

VERSION = 1
RULES = 6  # the rules monitor.json's numbers are counted under that this count was written for
LANES = ("test-line", "production")
DAY, WEEK = timedelta(hours=24), timedelta(days=7)
SLOW_MS, SLOW_TOOL_MS, LONG_MS = 3000, 6000, 10_000  # a turn's limit, with a tool; one this long
BUCKET_MS, BUCKETS = 500, 21  # caller turns in half seconds to 10 s, then one bucket over it
NOT_COUNTED = ("the org-limits lamp", "the Genesys status lamp")
NOT_COUNTED += ("each listed call's timeline",)
SOURCES = ("voice", "chat")  # a call first, then a chat
WINDOWS = (("24h", "24 hours", DAY), ("7d", "7 days", WEEK), ("all", "every kept call", None))
SPANS = {"1h": timedelta(hours=1), "24h": DAY, "7d": WEEK}
OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
PERCENT = ("contained", "finished", "transferred", "abandoned", "tool-failures", "slow-turns")
# the endings the AVA held, the hang-ups too: not dropped, closed by a guardrail, transferred or
# in error
CONTAINED = ("finished", "hungUpBefore", "hungUpAfter", "hungUpPartial", "other")
RATE_KEYS = (*DETAILS, "contained", "toolSuccess", "faults")
DAY_KEYS = (*DETAILS, "dropped", "silentNotRecorded", UNREAD)
# the rows a part compares: (words, the page's path[, the recount's key when it differs])
KPI_ROWS = (
    ("calls", "calls"),
    ("endings not recorded", UNREAD),
    *((w, k) for k, w in DETAILS.items()),
    ("dropped", "dropped"),
    ("contained", "contained"),
    ("calls with a fault", "faults"),
    ("tool success", "toolSuccess"),
    ("went silent, bot result not recorded", "silent.notRecorded", "silentNotRecorded"),
    ("calls with a fault, error exits not read", "faults.exitsUnread", "exitsUnread"),
    *(("handle time (source, median ms, n)", "handle"), ("caller turns a call", "turns")),
)
TABLE_ROWS = tuple((w, f"kpis.{k}", k) for w, k in (("calls", "calls"), ("finished", "finished")))
TABLE_ROWS += tuple((w, f"kpis.{w}", w) for w in ("contained", "transferred"))
TABLE_ROWS += (("calls with a fault", "kpis.faults", "faults"),)
OUTCOME_ROWS = (("hung up", "hungUp"), ("transferred", "transferred"), ("ended in error", "errors"))
OUTCOME_ROWS += (("ended by a guardrail", "guardrailExits"), ("dropped", "dropped"))
OUTCOME_ROWS += (("endings not recorded", UNREAD),)
FAULT_ROWS = (("calls", "calls"), ("of", "of"), ("error exits not read", "exitsUnread"))
FAULT_ROWS += (("metrics not read", UNREAD),)
RESPONSE_ROWS = (("timed turns", "turns"), ("median (ms)", "medianMs"), ("which it shows", "basis"))
RESPONSE_ROWS += (("slowest turn (ms)", "slowestMs"), ("the number it shows (ms)", "valueMs"))
RESPONSE_ROWS += (("other sources off target", "offTarget"),)
WINDOW_ROWS = (("kept calls", "calls"), ("calls the readings judge", "judgedCalls"))
WINDOW_ROWS += (("kept calls that started before the lane began", "before"),)
WINDOW_ROWS += (("kept calls with no start, or one after the snapshot", "undated"),)
WINDOW_ROWS += (("kept calls read in part", "partial"), ("calls that reached no AVA", "noAva"))
WINDOW_ROWS += (("kept calls not read whole and no longer read again", "keptAsRead"),)
LAMPS = {"tool-failures": "tool failures", "error-exits": "error exits"}
LAMPS |= {"guardrails": "guardrails", "slow-turns": "slow turns"}
NA = {"value": "n/a", "state": "unread"}
OFF_KEYS = ("source", "slowestMs", "overLong", "turns")
ID = re.compile(r"[A-Za-z0-9-]{1,64}")  # an id looks like one: no word, name or path


def recount(
    snapshot: object, kept_calls: object, previous: object = None, own: Collection[str] = ()
) -> dict:
    """`snapshot` (monitor.json) recounted from `kept_calls` (monitor-calls.jsonl's lines) and
    `previous`, the snapshot monitor.json held before it (None when it held none): the numbers
    compared, those that agreed, each that differs in words with both values. `own` are the
    conversation ids of the tool's own test traffic, which the Monitor leaves out: they are left
    out here too, and how many calls and texts that was is a number compared like the rest."""
    try:
        rows = _all(snapshot, kept_calls, previous, frozenset(own))
    except Exception as exc:  # the last guard: odd input is said, never raised
        rows = [("the snapshot", None, _cannot(f"{type(exc).__name__}: {str(exc)[:120]}"))]
    differs = [
        {"where": where, "page": _plain(page), "recount": _plain(mine)}
        for where, page, mine in rows
        if (isinstance(mine, str) and mine.startswith(CANNOT)) or not _same(page, mine)
    ]
    said = {"checked": len(rows), "agreed": len(rows) - len(differs), "differs": differs}
    return {"version": VERSION, **said, "notCounted": list(NOT_COUNTED)}


def _all(snap: object, kept: object, previous: object, own: frozenset[str]) -> list[tuple]:
    """Every number and its second count, (where, page, recount); a part that fails says so."""
    refused = _refused(snap, kept)
    if refused:
        return refused
    lines = [c for c in kept if isinstance(c, Mapping)]
    lane_lines = [c for c in lines if _of_lane(c, snap)]
    mine = [c for c in lane_lines if c.get("conversationId") not in own]
    odd = len(kept) - len(lines)
    rows = [("the kept calls", None, _cannot(f"{odd} lines are no call"))] if odd else []
    rows += _left_out(snap, [c for c in lane_lines if c.get("conversationId") in own])
    lane = _Lane(snap, [_fact(c) for c in mine], earlier(previous))
    for name, part in lane.parts():
        try:
            rows += part()
        except Exception as exc:
            rows.append((name, None, _cannot(f"{type(exc).__name__}: {str(exc)[:120]}")))
    return rows + _shapes(mine)


def _left_out(snap: Mapping, gone: Sequence[Mapping]) -> list[tuple]:
    """The tool's own test traffic left out, calls and texts apart, beside the page's
    `ownLeftOut` (which names neither when nothing was left out)."""
    texts = sum(1 for c in gone if _channel(c.get("channel")) == "chat")
    page = snap.get("ownLeftOut") if isinstance(snap.get("ownLeftOut"), Mapping) else {}
    return [
        ("Left out: the tool's own test calls", page.get("calls") or 0, len(gone) - texts),
        ("Left out: the tool's own test texts", page.get("texts") or 0, texts),
    ]


def _refused(snap: object, kept: object) -> list[tuple]:
    """Why nothing can be recounted, as one row, or none."""
    if not isinstance(snap, Mapping):
        return [("the snapshot", None, _cannot("it is not a snapshot"))]
    lane, rules, why = snap.get("lane"), snap.get("rules"), None
    if lane not in LANES:
        why = "it is no lane's snapshot"
    elif rules != RULES:
        said = (
            f"taken under version {rules} of the Monitor's counting rules"
            if _num(rules)
            else "it does not say its counting rules"
        )
        why = f"{said}; the second count counts by version {RULES}"
    elif _time(snap.get("takenAt")) is None:
        why = "its time is not a time"
    elif not isinstance(kept, (list, tuple)):
        return [("the kept calls", None, _cannot("they are not a list of calls"))]
    return [("the snapshot", rules if lane in LANES else lane, _cannot(why))] if why else []


def _of_lane(line: Mapping, snap: Mapping) -> bool:
    """A kept line of the snapshot's lane and org whose ids look like ids (no word, name, path)."""
    same = line.get("lane") == snap.get("lane") and line.get("org") == snap.get("org")
    ids = (line.get(key) for key in ("sessionId", "conversationId"))
    return same and all(isinstance(i, str) and ID.fullmatch(i) for i in ids)


def _shapes(lines: Sequence[Mapping]) -> list[tuple]:
    """A field in a shape this count does not know: counted as empty, and the page is told."""
    odd: Counter = Counter()
    for line in lines:
        for key in ("turns", "exits", "guardrails", "versions"):
            if line.get(key) is not None and not isinstance(line.get(key), (list, tuple)):
                odd[f"{key} that are not a list"] += 1
        for turn in _items(line.get("turns")):
            if not isinstance(turn, Mapping):
                odd["a turn that is not a turn"] += 1
            elif turn.get("tools") is not None and not isinstance(turn.get("tools"), list):
                odd["a turn's tools that are not a list"] += 1
    return [("the kept calls", None, _cannot(f"{n} kept calls hold {w}")) for w, n in odd.items()]


def _fact(line: Mapping) -> dict:
    """What every count needs from one kept call, worked out once."""
    turns = [t for t in _items(line.get("turns")) if isinstance(t, Mapping)]
    read = bool(line.get("metricsRead"))  # the AVA aggregates (exits, guardrails) were read
    reasons = [e.get("reason") for e in _items(line.get("exits")) if isinstance(e, Mapping)]
    reasons = reasons if read else []
    spoken = [t for t in turns if t.get("caller") and not t.get("navigator")]
    named = [_tool(x) for t in turns for x in _turn_tools(t)]
    category = line.get("botResultCategory")
    failed = sum(1 for _, ok, _ in named if not ok)
    errors = sum(1 for r in reasons if r == "Error") or int(category == "Error")
    start, end = (_time(line.get(key), kept=True) for key in ("started", "ended"))
    detail, bot = _detail(line, reasons, spoken), line.get("botResult")
    length = None if start is None or end is None or end < start else end - start
    return {
        "id": line.get("sessionId"),
        "start": start,
        "source": _channel(line.get("channel")),
        "detail": detail,
        "hungUp": category == "UserDisconnect" and detail in CONTAINED,
        # Genesys's bot result or category kept: either tells an expired session
        "botKept": _on(BOT_RESULTS, bot) or _on(CATEGORIES, category),
        "partial": not line.get("turnsComplete"),
        "keptAsRead": bool(line.get("keptAsRead")),  # marked when no longer read again
        "spoken": len(spoken),
        "timed": _timed(turns, named),
        "tools": named,
        "failed": failed,
        "errorExits": errors,
        "fault": failed > 0 or errors > 0,
        "exitsRead": read,
        "guardrails": _fired(line.get("guardrails")) if read else (0, False),
        "lengthUs": None if length is None else length // timedelta(microseconds=1),
        "pairs": _answered(line, turns),
        "ava": line.get("ava") if isinstance(line.get("ava"), str) else None,
        "row": call_row(line),
        "faultList": call_faults(line),
    }


def _on(codes: frozenset, value: object) -> bool:
    """Whether a kept value is one of Genesys's codes for its field (a list or a map is not)."""
    return isinstance(value, str) and value in codes


def _fired(listed: object) -> tuple[int, bool]:
    """(firings, at least): each category on each turn; one with no count of 1 or more, once."""
    counts = [g.get("count") if isinstance(g, Mapping) else None for g in _items(listed)]
    turns = [n for n in counts if isinstance(n, int) and not isinstance(n, bool) and n >= 1]
    return sum(turns) + len(counts) - len(turns), len(turns) < len(counts)


def _channel(channel: object) -> str:
    """A chat when Genesys named the channel Messaging, else a call (as a line with none is)."""
    return "chat" if channel == "Messaging" else "voice"


def _detail(line: Mapping, reasons: Sequence, spoken: Sequence) -> str:
    """How a call ended, one rule, in kinds. A call no AVA answered (_alone) ends as its bot flow
    says when that is a transfer or a drop; else (a hang-up at the Navigator, the bot flow's exit)
    it is not recorded: the AVA never held it."""
    category, result = line.get("botResultCategory"), line.get("botResult")
    if category == "Error":
        return "errors"
    alone = not line.get("metricsRead") and _alone(line)
    if not line.get("metricsRead") and not alone:
        return UNREAD
    if "Error" in reasons or "Escalation" in reasons:
        return "errors" if "Error" in reasons else "transferred"
    if "Guardrails" in reasons:
        return "guardrail"
    if category == "Transfer" or (_on(BOT_RESULTS, result) and result.startswith("TransferTo")):
        return "transferred"
    for code in (category, result):
        dropped = [kind for kind, codes in DROPPED.items() if code in codes]
        if dropped:
            return dropped[0]
    if alone:  # a hang-up at the Navigator, or the bot flow's exit: the AVA never held the call
        return UNREAD
    if category == "UserDisconnect":
        if spoken:
            return "hungUpAfter"
        return "hungUpBefore" if line.get("turnsComplete") else "hungUpPartial"
    return "finished" if category == "BotExit" else "other"


def _alone(line: Mapping) -> bool:
    """Whether no AVA answered a call: its turns all read, each, if any, the Navigator's. The AVA
    aggregates never hold such a call."""
    turns = [t for t in _items(line.get("turns")) if isinstance(t, Mapping)]
    return bool(line.get("turnsComplete")) and all(t.get("navigator") for t in turns)


def _timed(turns: Sequence[Mapping], named: Sequence[tuple]) -> list[tuple]:
    """Each timed caller turn: (ms, called a tool, its time in tools when each was called once,
    its place among the call's turns, its tools' names)."""
    out = []
    for n, turn in enumerate(turns):
        if not turn.get("caller") or turn.get("navigator") or (ms := _ms(turn.get("ms"))) is None:
            continue
        mine = [_tool(x)[0] for x in _turn_tools(turn)]
        found = [[lat for n, _, lat in named if n == name] for name in mine]
        held = all(len(f) == 1 and f[0] is not None for f in found)
        out.append((ms, bool(mine), sum(f[0] for f in found) if held else None, n, mine))
    return out


def _answered(line: Mapping, turns: Sequence[Mapping]) -> frozenset:
    """Every (AVA, version) that answered a turn; for a line whose turns name no AVA,
    the call's AVA with each version it reached, or with none."""
    seen = {(t["ava"], _version(t.get("version"))) for t in turns if _text(t.get("ava"))}
    versioned = {p for p in seen if p[1] is not None}
    named = {ava for ava, _ in versioned}
    pairs = versioned | {(ava, None) for ava, _ in seen if ava not in named}
    if pairs:
        return frozenset(pairs)
    alone = bool(turns) and all(t.get("navigator") for t in turns)
    ava = _text(line.get("ava")) or ("navigator" if alone else "an AVA not in the project")
    reached = {v for v in map(_version, _items(line.get("versions"))) if v is not None}
    return frozenset({(ava, v) for v in reached} or {(ava, None)})


def _kpis(calls: Sequence[dict]) -> dict:
    """The KPIs of some calls, each share as (count, of), each median for one source only."""
    read = [c for c in calls if c["detail"] != UNREAD]
    count = Counter(c["detail"] for c in calls)
    bot = [c for c in read if c["botKept"]]
    tools = sum(len(c["tools"]) for c in calls)
    return {
        "calls": len(calls),
        "read": len(read),
        UNREAD: count[UNREAD],
        **{key: (count[key], len(read)) for key in DETAILS},
        "silent": (sum(1 for c in bot if c["detail"] == "silent"), len(bot)),
        "silentNotRecorded": len(read) - len(bot),
        "dropped": (sum(1 for c in read if c["detail"] in DROPPED), len(read)),
        "contained": (sum(1 for c in read if c["detail"] in CONTAINED), len(read)),
        "faults": (sum(1 for c in calls if c["fault"]), len(calls)),
        "exitsUnread": sum(1 for c in calls if not c["exitsRead"]),
        "toolSuccess": (tools - sum(c["failed"] for c in calls), tools),
        "handle": _by_source(calls, _handle),
        "turns": _by_source(calls, _turn_count),
    }


def _by_source(calls: Sequence[dict], figure: Callable) -> list[list]:
    """[source, median, n] for the first source that has one, then each other source's."""
    found = [[s, *figure([c for c in calls if c["source"] == s])] for s in SOURCES]
    return [row for row in found if row[2]] or [[None, None, 0]]


def _handle(calls: Sequence[dict]) -> list:
    lengths = [c["lengthUs"] for c in calls if c["lengthUs"] is not None]  # whole microseconds
    return [_half_up(_median(lengths) / 1000) if lengths else None, len(lengths)]


def _turn_count(calls: Sequence[dict]) -> list:
    """Caller turns a call over the calls read whole: the true median, as it is (2.5 is 2.5)."""
    counts = [c["spoken"] for c in calls if not c["partial"]]
    middle = _median(counts) if counts else Fraction(0)
    said = int(middle) if middle.denominator == 1 else float(middle)
    return [said if counts else None, len(counts)]


def _stats(calls: Sequence[dict]) -> list[dict]:
    """Each source's timed caller turns: n, median, nearest-rank p90, slowest, slow, over 10 s."""
    out = []
    for source in SOURCES:
        turns = [t for c in calls if c["source"] == source for t in c["timed"]]
        times = sorted(ms for ms, *_ in turns)
        if not times:
            continue
        n, slow = len(times), sum(1 for ms, tool, *_ in turns if _slow(ms, tool))
        stat = {"source": source, "turns": n, "medianMs": _half_up(_median(times))}
        stat |= {"p90Ms": times[_rank90(n)], "slowestMs": times[-1], "slow": slow}
        out.append(stat | {"overLong": sum(1 for ms in times if ms > LONG_MS)})
    return out


def _slow(ms: float, tool: bool) -> bool:
    return ms > (SLOW_TOOL_MS if tool else SLOW_MS)


def _on_target(stat: Mapping) -> bool:
    """No more than 5% of its turns over their limit (judged from 20 turns), none over 10 s."""
    lit = stat["turns"] >= FROM and 20 * stat["slow"] > stat["turns"]
    return not lit and stat["slowestMs"] <= LONG_MS


def _shown(stat: Mapping) -> tuple:
    """(basis, the number shown): the p90 from 20 turns, else the slowest turn."""
    return ("p90", stat["p90Ms"]) if stat["turns"] >= FROM else ("slowest", stat["slowestMs"])


class _Lane:
    """A lane's kept calls, those dated, and those the panel judges (a test lane every one since
    the lane began, Production the last 24 hours); each part of the page a method."""

    def __init__(self, snap: Mapping, calls: list[dict], before: Mapping | None):
        self.snap, self.calls, self.taken = snap, calls, _time(snap.get("takenAt"))
        self.before = before  # the snapshot before, when monitor.json held one
        since = _time(_dig(snap, "window").get("since"))
        self.since = since or datetime.min.replace(tzinfo=UTC)
        self.dated = [(c, c["start"]) for c in calls if c["start"] and c["start"] <= self.taken]
        production = snap.get("lane") == "production"  # it judges the last 24 hours
        floor = max(self.since, self.taken - DAY) if production else self.since
        newest = sorted(self.dated, key=lambda pair: -pair[1].timestamp())
        self.judged = [c for c, when in newest if when >= floor]
        self.every = [c for c, _ in self.dated]
        self.analytics = _dig(snap, "analytics")
        timed = (s for s in SOURCES if any(c["timed"] for c in self.every if c["source"] == s))
        self.source = next(timed, None)  # the Response reading's rule, over every dated call

    def parts(self) -> list[tuple[str, Callable]]:
        names = ("the panel", "the KPI strip", "Over time", "By version and By AVA", "Turn times")
        names += ("the Conversations row", "Alerts", "each listed call's own row", "Faults")
        names += ("the Response time row", "the change since the snapshot before")
        names += ("the Snapshots row",)
        parts = (self.panel, self.strip, self.over_time, self.tables, self.turn_times)
        parts += (self.conversations, self.alerts, self.listed, self.faults, self.response)
        parts += (self.changes, self.history)
        return list(zip(names, parts, strict=True))

    def panel(self) -> list[tuple]:
        """The three readings, the four lamps the calls light and each reading's change."""
        readings, judged = _dig(self.snap, "readings"), self.judged
        out, k, stats = _dig(readings, "outcome"), _kpis(judged), _stats(judged)
        rate, value = out.get("rate"), out.get("value")  # the tile draws `value`: the same
        said = _as(out | {"rate": rate if _same(rate, value) else f"rate {rate}, value {value}"})
        ended = {"hungUp": sum(c["hungUp"] for c in judged), UNREAD: k[UNREAD]}
        ended |= {key: k[key][0] for key in ("transferred", "errors", "dropped")}
        ended |= {"guardrailExits": k["guardrail"][0]}
        broke = {"calls": k["faults"][0], "of": k["faults"][1], UNREAD: 0}
        broke |= {"exitsUnread": k["exitsUnread"]}
        rows = [("Contained", said, _as(k["contained"]))]
        rows += _rows("Contained", out, ended, OUTCOME_ROWS)
        rows += _rows("Calls with a fault", readings.get("faults"), broke, FAULT_ROWS)
        rows += _response(_dig(readings, "response"), stats)
        page = _keyed(self.snap.get("lamps"), "key")
        for key, words in LAMPS.items():
            mine = _lamp_said(_lamp(judged, stats, key))
            rows.append((f"Lamp {words}", _lamp_said(page.get(key)), mine))
        return rows

    def strip(self) -> list[tuple]:
        """Each window and the equal span before it: their KPIs, changes in points and value."""
        windows, taken, rows = _keyed(self.analytics.get("windows"), "key"), self.taken, []
        for key, words, span in WINDOWS:
            page = _dig(windows, key)
            mine = _kpis([c for c, at in self.dated if not span or taken - span <= at <= taken])
            rows += _rows(words, _dig(page, "kpis"), mine, KPI_ROWS)
            if span is not None:
                start = taken - span
                prior = _kpis([c for c, at in self.dated if start - span <= at < start])
                before = _dig(page, "previous", "kpis")
                rows += _rows(f"the {words} before", before, prior, KPI_ROWS)
                rows.append(self.change_row(words, page, mine, prior))
            rows += self.value_rows(words, _dig(page, "value"), mine)
        return rows

    def change_row(self, words: str, page: Mapping, mine: Mapping, prior: Mapping) -> tuple:
        """The changes in points, only when both spans were wholly read and both have a rate."""
        where = f"{words}: changes in points against the {words} before"
        shown = {k: v for k, v in _dig(page, "changes").items() if v is not None}
        here, there = page.get("partial"), _dig(page, "previous").get("partial")
        if not isinstance(here, bool) or not isinstance(there, bool):
            return (where, shown, _cannot("the window does not say whether it was wholly read"))
        now = {k: (_rate(mine[k]), _rate(prior[k])) for k in RATE_KEYS}
        rated = {k: a - b for k, (a, b) in now.items() if a is not None and b is not None}
        return (where, shown, {} if here or there else rated)

    def value_rows(self, words: str, value: Mapping, k: Mapping) -> list[tuple]:
        """Saved = finished x a person's call - every call x an AVA's call, exact, from 20 calls."""
        person, ava = value.get("personCost"), value.get("avaCost")
        if not isinstance(person, str) or not isinstance(ava, str):
            return []
        where, calls, finished = f"{words}: value", k["calls"], k["finished"][0]
        if calls < FROM:
            shown = [_dig(value, "tooFew").get(key) for key in ("calls", "of")]
            return [(f"{where}, too few calls (calls, of)", shown, [calls, FROM])]
        try:
            worth, spent = finished * Decimal(person), calls * Decimal(ava)
            saved = str((worth - spent).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
            per = spent and str((worth / spent).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
        except ArithmeticError:
            return [(f"{where}, saved", value.get("saved"), _cannot("its figures are no amounts"))]
        shown = [value.get("calls"), value.get("finished")]
        rows = [(f"{where}, calls and finished", shown, [calls, finished])]
        rows += [(f"{where}, saved", value.get("saved"), saved)]
        return rows + [(f"{where}, for each 1 spent on the AVA", value.get("perUnit"), per or None)]

    def over_time(self) -> list[tuple]:
        """Each UTC day with a call (no version is new on the first kept day), then why not."""
        page, by = _keyed(self.analytics.get("byDay"), "day"), {}
        for c, when in sorted(self.dated, key=lambda pair: pair[1]):
            by.setdefault(when.astimezone(UTC).date().isoformat(), []).append(c)
        first: dict = {}
        for day in sorted(by):
            for pair in (p for c in by[day] for p in c["pairs"]):
                first.setdefault(pair, day)
        rows = [("Over time: the days with a call", sorted(page), sorted(by))]
        for day in sorted(set(page) & set(by)):
            new = {_name(p) for c in by[day] for p in c["pairs"] if p[1] and first[p] == day}
            rows += self.day_rows(day, page[day], _kpis(by[day]), [] if day == min(by) else new)
        return rows + self.why_not(_dig(self.analytics, "whyNot"), _kpis(self.every))

    def day_rows(self, day: str, page: Mapping, k: Mapping, new: set) -> list[tuple]:
        """A day's calls, how they ended, contained, faults and the versions new that day."""
        counts = {key: (k[key][0] if isinstance(k[key], tuple) else k[key]) for key in DAY_KEYS}
        ended = {key: page.get(key) for key in DAY_KEYS if page.get(key)}
        named = [(v.get("ava"), v.get("version")) for v in _maps(page.get("newVersions"))]
        rows = [("calls", page.get("calls"), k["calls"])]
        rows += [("calls by how they ended", ended, {key: n for key, n in counts.items() if n})]
        rows += [("contained", _as(page.get("contained")), _as(k["contained"]))]
        rows += [("calls with a fault", _as(page.get("faults")), _as(k["faults"]))]
        rows += [("versions first answered", sorted(map(_name, named)), sorted(new))]
        return [(f"Over time, {day}: {w}", p, m) for w, p, m in rows]

    def why_not(self, page: Mapping, k: Mapping) -> list[tuple]:
        """The calls the AVA did not finish, by how they ended, most first (ties in KPI order)."""
        mine = [[w, k[key][0]] for key, w in DETAILS.items() if key != "finished" and k[key][0]]
        shown = [[row.get("detail"), row.get("count")] for row in _maps(page.get("details"))]
        why = "Why the AVA did not finish"
        rows = [(f"{why}: calls whose ending was read", page.get("read"), k["read"])]
        rows += [(f"{why}: endings not recorded", page.get(UNREAD), k[UNREAD])]
        return rows + [(f"{why}: by how they ended", shown, sorted(mine, key=lambda r: -r[1]))]

    def tables(self) -> list[tuple]:
        """By version and By AVA (from two AVAs): a call counts for each one that answered it."""
        versions: dict[str, list] = {}
        avas: dict[str, list] = {}
        for c in self.every:
            for pair in c["pairs"]:
                versions.setdefault(_name(pair), []).append(c)
            for ava in sorted({str(a) for a, _ in c["pairs"]}):
                avas.setdefault(ava, []).append(c)
        avas = avas if len(avas) > 1 else {}
        by_v = _maps(self.analytics.get("byVersion"))
        page_v = {_name((r.get("ava"), r.get("version"))): r for r in by_v}
        page_a = {str(r.get("ava")): r for r in _maps(self.analytics.get("byAva"))}
        rows = [("By version: the rows", sorted(page_v), sorted(versions))]
        rows += [("By AVA: the rows", sorted(page_a), sorted(avas))]
        for where, page, mine in (("By version", page_v, versions), ("By AVA", page_a, avas)):
            for name in sorted(set(page) & set(mine)):
                rows += self.table_row(f"{where}, {name}", page[name], mine[name])
        many = [(len({a for a, _ in c["pairs"]}), len(c["pairs"])) for c in self.every]
        avas_n, versions_n = (self.analytics.get(k) for k in ("severalAvas", "severalVersions"))
        rows += [("calls that reached more than one AVA", avas_n, sum(a > 1 for a, _ in many))]
        two = sum(v > 1 for _, v in many)
        return rows + [("calls that reached more than one version", versions_n, two)]

    def table_row(self, where: str, page: Mapping, calls: list[dict]) -> list[tuple]:
        """One row of By version or By AVA, its response on the source the reading chose."""
        rows = _rows(where, page, _kpis(calls), TABLE_ROWS)
        stat = next((s for s in _stats(calls) if s["source"] == self.source), None)
        mine = [self.source, 0, None, None, None]
        if stat:
            p90 = stat["p90Ms"] if stat["turns"] >= FROM else None
            mine = [self.source, stat["turns"], stat["medianMs"], p90, stat["slowestMs"]]
        keys = ("source", "turns", "medianMs", "p90Ms", "slowestMs")
        shown = [_dig(page, "response").get(k) for k in keys]
        rows.append((f"{where}: response (source, n, median, p90, slowest)", shown, mine))
        if not where.startswith("By version"):
            return rows
        starts = sorted(c["start"] for c in calls)
        shown = [page.get("firstAt"), page.get("lastAt")]
        mine = [starts[0].isoformat(), starts[-1].isoformat()]
        return rows + [(f"{where}: answered (first, last)", shown, mine)]

    def turn_times(self) -> list[tuple]:
        """Every dated call's turns on the reading's source, by half second (an edge sits below)."""
        page, buckets = _dig(self.analytics, "turnTimes"), [[0, 0] for _ in range(BUCKETS)]
        turns = [t for c in self.every if c["source"] == self.source for t in c["timed"]]
        for ms, tool, *_ in turns:
            at = math.ceil(Fraction(str(ms)) / BUCKET_MS) - 1
            buckets[min(max(at, 0), BUCKETS - 1)][int(tool)] += 1
        held = _maps(page.get("buckets"))
        shown = {b.get("fromMs"): [b.get("noTool"), b.get("withTool")] for b in held}
        over = sum(1 for ms, tool, *_ in turns if _slow(ms, tool))
        rows = [(": source", page.get("source"), self.source)]
        rows += [(": timed turns", page.get("n"), len(turns)), (": buckets", len(held), BUCKETS)]
        rows += [(": over their limit", _as(page.get("over")), _as((over, len(turns))))]
        for i, counts in enumerate(buckets):
            on_page, start = shown.get(i * BUCKET_MS, [None, None]), f"{i / 2:.1f}"
            said = f"{start} s and over" if i == BUCKETS - 1 else f"{start} to {(i + 1) / 2:.1f} s"
            if any(counts) or any(on_page):
                rows.append((f", {said}: no tool, a tool", on_page, counts))
        return [(f"Turn times{w}", p, m) for w, p, m in rows]

    def conversations(self) -> list[tuple]:
        """The calls kept, judged, listed and left, and the listed judged ones by how they ended."""
        window, details, calls = _dig(self.snap, "window"), _dig(self.snap, "details"), self.calls
        listed, counted = details.get("calls"), {c["id"]: c for c in self.judged}
        rows, n = _maps(listed), len(calls)
        mine = {"calls": n, "judgedCalls": len(self.judged), "undated": n - len(self.dated)}
        mine |= {"before": sum(1 for _, when in self.dated if when < self.since)}
        mine |= {"partial": sum(c["partial"] for c in calls)}
        mine |= {"keptAsRead": sum(c["keptAsRead"] for c in calls)}
        avas, why = window.get("avas"), "the snapshot does not name the lane's AVAs"
        held = sum(c["ava"] not in avas for c in self.judged) if isinstance(avas, list) else None
        mine |= {"noAva": _cannot(why) if held is None else held}
        out = _rows("Conversations", window, mine, WINDOW_ROWS)
        shown = len(listed) if isinstance(listed, list) else None
        out += [("Conversations: calls listed", shown, min(n, LISTED))]
        left = details.get("callsLeft")
        out += [("Conversations: kept calls not listed", left, max(0, n - LISTED))]
        judged = [r for r in rows if r.get("judged") is not False]
        ended = Counter(str(r.get("detail") or r.get("ending")) for r in judged)
        ids = [i for r in rows if isinstance(i := r.get("sessionId"), str) and i in counted]
        mine_ended = Counter(WORDS[counted[i]["detail"]] for i in ids)
        how = "Conversations: the listed calls judged, by how they ended"
        out += [(how, dict(ended), dict(mine_ended))]
        return out

    def listed(self) -> list[tuple]:
        """Each listed call's own row (monitor_recount_rows.listed), its judged mark from the
        calls the readings judge."""
        judged = {c["id"] for c in self.judged}
        return listed(_dig(self.snap, "details"), self.calls, judged)

    def faults(self) -> list[tuple]:
        """The Faults row's list and tools table over the judged calls
        (monitor_recount_rows.faults)."""
        return faults(_dig(self.snap, "details"), self.judged)

    def response(self) -> list[tuple]:
        """The Response time row's table and each source's slowest turns over the judged calls
        (monitor_recount_rows.response_rows)."""
        return response_rows(_dig(self.snap, "details"), self.judged, _stats(self.judged))

    def changes(self) -> list[tuple]:
        """Each reading's change since the snapshot before, from this count's own readings of
        the judged calls (monitor_recount_rows.changes)."""
        k, stats = _kpis(self.judged), _stats(self.judged)
        basis, value = _shown(stats[0]) if stats else (None, None)
        source = stats[0]["source"] if stats else None
        said = {"valueMs": value, "source": source, "basis": basis}
        now = {"percent": _rate(k["contained"]), "response": said, "faults": k["faults"]}
        return changes(self.snap, self.before, now)

    def history(self) -> list[tuple]:
        """The Snapshots row, from the snapshot before (monitor_recount_rows.history)."""
        return history(self.snap, self.before)

    def alerts(self) -> list[tuple]:
        """Each alert rule's state, number and calls now, over its window ending at the snapshot."""
        rows = []
        for rule in _maps(_dig(self.snap, "alerts").get("rules")):
            name = rule.get("name") if isinstance(rule.get("name"), str) else rule.get("id")
            where = f"Alert {name}: reads now (state, number, calls)"
            page = [rule.get("state"), rule.get("number"), rule.get("calls")]
            span, op = SPANS.get(_text(rule.get("window")) or ""), rule.get("op")
            known = rule.get("metric") in (*PERCENT, "response", "errors", "faults", "calls")
            if span is None or op not in OPS or not known:
                rows.append((where, page, _cannot("its metric, op or window is not the Monitor's")))
                continue
            mine = [c for c, when in self.dated if self.taken - span <= when <= self.taken]
            number, of = _measured(rule["metric"], mine)
            try:
                rows.append((where, page, [_alert_state(rule, number, of), number, len(mine)]))
            except TypeError:
                rows.append((where, page, _cannot("its threshold is not a number")))
        return rows


def _rows(where: str, page: object, mine: Mapping, spec: Sequence[tuple]) -> list[tuple]:
    """(where, the page's, the recount's) for each (words, page path[, recount key])."""
    out = []
    for words, path, *key in spec:
        *steps, last = path.split(".")
        shown, held = _dig(page, *steps).get(last), mine.get(key[0] if key else path)
        out.append((f"{where}: {words}", _as(shown), _as(held)))
    return out


def _as(value: object) -> object:
    """A value said one way for both sides: a share from its count, n and rate (never the page's
    text), a median by source as [source, median, n] each, a source off target as a list."""
    if isinstance(value, tuple):  # the recount's share: (count, of)
        return _said(*value)
    if isinstance(value, Mapping) and "of" in value and "count" in value:
        count, of, rate = value.get("count"), value.get("of"), value.get("rate")
        if not of:
            return "nothing read" if not count and rate is None else f"{count} of {of}, {rate}"
        return f"{count} of {of}" if rate is None else f"{rate}% ({count} of {of})"
    if isinstance(value, Mapping) and "n" in value:  # a median by source
        key = "medianMs" if "medianMs" in value else "median"
        others = [[o.get("source"), o.get(key), o.get("n")] for o in _maps(value.get("others"))]
        return [[value.get("source"), value.get(key), value.get("n")], *others]
    if isinstance(value, list) and value and isinstance(value[0], Mapping):  # off target
        return [[o.get(k) for k in OFF_KEYS] for o in _maps(value)]
    return value


def _response(page: Mapping, stats: list[dict]) -> list[tuple]:
    """The Response reading: the first source with timed turns, and the p90 from 20 turns."""
    rows = [("Response time: source", page.get("source"), stats[0]["source"] if stats else None)]
    if not stats:
        return [*rows, ("Response time: timed turns", page.get("turns"), None)]
    basis, value = _shown(stats[0])
    off = [[s[k] for k in OFF_KEYS] for s in stats[1:] if not _on_target(s)]
    mine = stats[0] | {"basis": basis, "valueMs": value, "offTarget": off}
    rows += _rows("Response time", page, mine, RESPONSE_ROWS)
    p90 = [("Response time: p90 (ms)", page.get("p90Ms"), value)]
    return rows + (p90 if basis == "p90" else [])


def _lamp(judged: Sequence[dict], stats: Sequence[dict], key: str) -> dict:
    """A lamp the calls light, over the judged calls."""
    real = judged
    if key == "slow-turns":
        if not stats:
            return NA
        worst = max(stats, key=lambda s: Fraction(s["slow"], s["turns"]))
        lit = any(not _on_target(s) for s in stats)
        said = _said(worst["slow"], worst["turns"])
        return {"value": said, "source": worst["source"], "state": "lit" if lit else "clear"}
    if key == "tool-failures":
        n = sum(c["failed"] for c in real) if real else None
    elif key == "guardrails":
        read = [c["guardrails"] for c in real if c["exitsRead"]]
        n = sum(fired for fired, _ in read) if read else None
        if any(at_least for _, at_least in read):  # one listed without its turns: n is a floor
            return {"value": str(n), "state": "lit", "floor": True}
    else:
        n = sum(1 for c in judged if c["errorExits"])
        unread = sum(not c["exitsRead"] for c in judged)
        n = None if not judged or (unread == len(judged) and not n) else n
    return NA if n is None else {"value": str(n), "state": "lit" if n else "clear"}


def _lamp_said(lamp: object) -> list | None:
    if not isinstance(lamp, Mapping):
        return None
    said = [lamp.get("value"), *([lamp["source"]] if lamp.get("source") else []), lamp.get("state")]
    return said + (["at least"] if lamp.get("floor") is True else [])


def _measured(metric: str, calls: Sequence[dict]) -> tuple:
    """(what a metric reads over these calls, its n): a percent, the response in s, or a count."""
    k, stats = _kpis(calls), _stats(calls)
    if metric in ("contained", "finished", "transferred", "abandoned"):
        count, of = k["hungUpBefore" if metric == "abandoned" else metric]
    elif metric == "tool-failures":
        ok, of = k["toolSuccess"]
        count = of - ok
    elif metric == "slow-turns":
        count, of = (stats[0]["slow"], stats[0]["turns"]) if stats else (0, 0)
    elif metric == "response":
        return (_shown(stats[0])[1] / 1000 if stats else None), 0
    elif metric == "calls":
        return len(calls), len(calls)
    else:
        count, of = k["errors" if metric == "errors" else "faults"]
        return (None if calls and not of else count), of
    return (_percent(count, of) if of else None), of


def _alert_state(rule: Mapping, number: object, of: int) -> str:
    if number is None:
        return "not read"
    if rule.get("metric") in PERCENT and of < (rule.get("minCalls") or 0):
        return "too few calls"
    return "firing" if OPS[rule["op"]](number, rule.get("value")) else "ok"
