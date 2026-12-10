"""The Monitor counted twice, its second module: the folded rows' own lines, which monitor_recount
hands it each kept call's facts for (each listed call's row), with the plain reading of a kept
value and the exact arithmetic both modules' parts share. Under the same rule as monitor_recount:
the standard library only and nothing of the first count (a test reads the imports of both),
written from the Monitor's rules in words."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from itertools import zip_longest

FROM = 20  # a rate, a p90, a judged slow share and a value only from 20; a count under it
SLOW_MS, SLOW_TOOL_MS = 3000, 6000  # a caller turn's limit, and with a tool
TOOL_TIMEOUT_MS = 60_000  # a tool call this slow did not succeed, whatever it answered
LISTED = 500  # the Conversations row lists the newest this many kept calls
TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,9})?(Z|[+-]\d{2}:\d{2})?")
AVA_VERSION = re.compile(r"\d{1,4}(\.\d{1,4})?")
CANNOT = "could not be recounted: "
EARLIEST = datetime.min.replace(tzinfo=UTC)
NAVIGATOR, NO_AVA = "navigator", "an AVA not in the project"  # a call that named no AVA
DETAILS = {  # how a call ended, in kinds, in the KPIs' order
    "finished": "finished with the AVA",
    "hungUpBefore": "hung up before speaking",
    "hungUpAfter": "hung up after speaking",
    "hungUpPartial": "hung up, turns not all read",
    "other": "contained, ended another way",
    "silent": "went silent",
    "recognitionFailed": "recognition failed",
    "botDisconnected": "disconnected by the bot flow",
    "guardrail": "ended by a guardrail",
    "transferred": "transferred",
    "errors": "error",
}
# the kinds the bot flow drops a call by, each with Genesys's codes for it: its category, then the
# bot results that say the same; together, "dropped"
DROPPED = {
    "recognitionFailed": (
        "RecognitionFailure",
        "ExitRecognitionFailure",
        "DisconnectRecognitionFailure",
    ),
    "botDisconnected": ("BotDisconnect", "DisconnectRequestedByBot"),
    "silent": ("SessionExpired", "DisconnectSessionExpired"),
}
UNREAD = "unread"
WORDS = {**DETAILS, UNREAD: "not recorded"}
# Genesys's channels and bot results (the Architect API): a code off its list is kept as none
CHANNELS = frozenset({"Call", "Chat", "Messaging"})
BOT_RESULTS = frozenset(
    "Unknown ExitRequestedByUser ExitRequestedByBot ExitError ExitRecognitionFailure "
    "DisconnectRequestedByUser DisconnectRequestedByBot DisconnectSessionExpired DisconnectError "
    "DisconnectRecognitionFailure TransferToACD TransferToUser TransferToGroup TransferToNumber "
    "TransferToUserVoicemail TransferToGroupVoicemail TransferToACDVoicemail".split()
)
CATEGORIES = frozenset(
    "Unknown UserExit BotExit Error RecognitionFailure UserDisconnect BotDisconnect SessionExpired "
    "Transfer".split()
)
# the AVA aggregates' codes a fault names (the Architect API, the aggregates' values seen)
GUARDRAILS = frozenset({"Custom", "Jailbreak", "Harmful", "Inappropriate", "Unknown"})
EXIT_TYPES = frozenset({"Exit", "Disconnect"})
EXIT_REASONS = frozenset({"Escalation", "TriggeredByUser", "Guardrails", "Error"})
TOOL_FAILED, GUARDRAIL, ERROR_EXIT = "tool failed", "guardrail", "error exit"  # a fault's kinds
TOOL_KEYS = ("calls", "failed", "timed", "medianMs", "slowestMs", "p90Ms")
TOOL_WORDS = "calls, failed or timed out, timed, median, slowest, p90 (ms)"
SLOWEST = 5  # the slowest turns the Response time row shows of each source
STAT_KEYS = ("turns", "medianMs", "p90Ms", "slowestMs", "slow", "overLong")
STAT_WORDS = "timed turns, median, p90, slowest (ms), over their limit, over 10 s"
PLACE_WORDS = "its call's start, AVA and stage, and its conversation id"
SNAPSHOT_VERSION = 1  # the version of monitor.json a snapshot before must have been written in
READINGS = {"Contained": "outcome", "Response time": "response", "Calls with a fault": "faults"}
CHANGE_WORDS = "the change since the snapshot before (change, since)"
HISTORY = 50  # the Snapshots row keeps the newest this many earlier snapshots
# a listed call's own row as the page draws it: (words, the row's fields)
ROW = (
    ("when it started, and its conversation id", ("at", "conversationId")),
    ("AVA and versions", ("ava", "versions")),
    ("source and Genesys's codes (channel, bot result)", ("source", "channel", "botResult")),
    ("how it ended", ("ending", "detail")),
    ("length (ms)", ("durationMs",)),
    ("caller turns", ("turns",)),
    ("tool calls and the tools used", ("toolCalls", "tools")),
    ("longest caller turn (ms), and whether a turn was slow", ("longestMs", "slow")),
    ("marks (judged, read in part)", ("judged", "partial")),
)


def call_row(line: Mapping) -> dict:
    """What a listed call's own row shows, from its kept line alone: when it started, its AVA (the
    Navigator's when only the Navigator answered, else no AVA of the project when it named none) and
    versions, Genesys's codes for it, its length in whole ms rounded once half up, its caller turns,
    its tool calls and the tools used, its longest caller turn and whether a caller turn was over
    its limit, and its marks. A value its field cannot hold is none: a start that is no ISO time, a
    code off Genesys's list, an end before the start."""
    turns = [t for t in _items(line.get("turns")) if isinstance(t, Mapping)]
    spoken = [t for t in turns if t.get("caller") and not t.get("navigator")]
    names = [_tool(x)[0] for t in turns for x in _turn_tools(t)]
    timed = [(ms, bool(_turn_tools(t))) for t in spoken if (ms := _ms(t.get("ms"))) is not None]
    start, end = (_time(line.get(key), kept=True) for key in ("started", "ended"))
    alone = bool(turns) and all(t.get("navigator") for t in turns)
    known = start is not None and end is not None and end >= start
    return {
        "at": line.get("started") if start else None,
        "conversationId": line.get("conversationId"),
        "ava": _text(line.get("ava")) or (NAVIGATOR if alone else NO_AVA),
        "versions": [v for v in map(_version, _items(line.get("versions"))) if v is not None],
        "channel": _code(CHANNELS, line.get("channel")),
        "botResult": _code(BOT_RESULTS, line.get("botResult")),
        "lengthMs": _whole_ms(end - start) if known else None,
        "turns": len(spoken),
        "toolCalls": len(names),
        "tools": list(dict.fromkeys(name for name in names if name)),
        "longestMs": max((ms for ms, _ in timed), default=None),
        "slow": any(ms > (SLOW_TOOL_MS if tool else SLOW_MS) for ms, tool in timed),
        "partial": not line.get("turnsComplete"),
    }


def listed(details: Mapping, calls: Sequence[Mapping], judged: set) -> list[tuple]:
    """Each listed call's own row (the newest 500 kept calls, newest first, those with no start
    last): the order where it first differs, then each call's row against the page's row of its
    session (a session listed twice, each in turn)."""
    newest = sorted(calls, key=_newest, reverse=True)[:LISTED]
    page = _maps(details.get("calls"))
    rows = [_order([r.get("sessionId") for r in page], [c["id"] for c in newest])]
    shown: dict[str, list[Mapping]] = {}
    for r in page:
        if isinstance(r.get("sessionId"), str):
            shown.setdefault(r["sessionId"], []).append(r)
    seen: Counter = Counter()
    for c in newest:
        held, n = shown.get(c["id"], []), seen[c["id"]]
        seen[c["id"]] += 1
        rows += _call_rows(c, held[n] if n < len(held) else {}, c["id"] in judged)
    return rows


def call_faults(line: Mapping) -> list[list]:
    """Each fault of one call as the Faults list names it, [kind, turn, what happened] (each failure
    with its tool and what happened; an Error exit is a fault): each tool call that did not succeed,
    at its turn when its tool was called once in the call; then, from the AVA aggregates when they
    were read, each guardrail category listed and each error exit; and the bot flow's Error category
    when no error exit was read (one fault, never two)."""
    turns = [t for t in _items(line.get("turns")) if isinstance(t, Mapping)]
    made = [(n, *_tool(x), x.get("status")) for n, t in enumerate(turns) for x in _turn_tools(t)]
    calls = Counter(name for _, name, *_ in made)
    found = [
        _tool_fault(n, name, ms, status, calls[name]) for n, name, ok, ms, status in made if not ok
    ]
    read = bool(line.get("metricsRead"))
    for fired in _items(line.get("guardrails")) if read else []:
        held = fired if isinstance(fired, Mapping) else {}
        category, n = _code(GUARDRAILS, held.get("category")), _count(held.get("count"))
        found.append([GUARDRAIL, None, f"{category} ({n} turn(s))"])
    for ended in _maps(line.get("exits")) if read else []:
        if _code(EXIT_REASONS, ended.get("reason")) == "Error":
            kind = _code(EXIT_TYPES, ended.get("type"))
            found.append([ERROR_EXIT, None, f"the AVA ended the session with an error ({kind})"])
    if line.get("botResultCategory") == "Error" and all(f[0] != ERROR_EXIT for f in found):
        found.append([ERROR_EXIT, None, "the bot flow ended the call in the Error category"])
    return found


def _tool_fault(turn: int, name: object, ms: object, status: object, calls: int) -> list:
    """A tool call that did not succeed, in the list's words: why (Genesys's Timeout or Failure,
    else 60 s or more is timed out, else no verdict) and its latency as Genesys gave it, or that
    the latency is not known when none was (a number not read is never 0); one of several calls
    of its tool has no turn of its own."""
    if status in ("Timeout", "Failure"):
        why = "timed out" if status == "Timeout" else "failed"
    else:
        why = "timed out" if (ms or 0) >= TOOL_TIMEOUT_MS else "returned no verdict"
    took = ", latency not known" if ms is None else f" after {ms} ms"
    where = "" if calls == 1 else f" (one of its {calls} calls)"
    return [TOOL_FAILED, turn if calls == 1 else None, f"{name} {why}{took}{where}"]


def faults(details: Mapping, judged: Sequence[Mapping]) -> list[tuple]:
    """The Faults row: its list, each fault of the judged calls, newest call first; and its
    tools table, each tool by name and source over every judged call."""
    page = _maps(details.get("faults"))
    return _fault_list(page, judged) + _tools_table(_maps(details.get("tools")), judged)


def _fault_list(page: list[Mapping], real: Sequence[Mapping]) -> list[tuple]:
    """The list call by call: whose each fault is, in order; then each call's faults and where
    they were (its start, AVA, stage and source)."""
    mine = [c["id"] for c in real for _ in c["faultList"]]
    rows = [("Faults: the list, call by call", [r.get("sessionId") for r in page], mine)]
    named = [r.get("sessionId") for r in page if isinstance(r.get("sessionId"), str)]
    for call in dict.fromkeys([*mine, *named]):
        shown = [r for r in page if r.get("sessionId") == call]
        own = [c for c in real if c["id"] == call and c["faultList"]]
        where = f"Faults, call {call}"
        found = [[r.get(k) for k in ("kind", "turn", "detail")] for r in shown]
        rows.append((f"{where}: kind, turn, what happened", found, [*_faults_of(own)]))
        places = _distinct([[r.get(k) for k in ("at", "ava", "stage", "source")] for r in shown])
        rows.append((f"{where}: when, AVA and source", places, _distinct(map(_place, own))))
    return rows


def _faults_of(calls: Sequence[Mapping]) -> list[list]:
    return [fault for c in calls for fault in c["faultList"]]


def _place(call: Mapping) -> list:
    stage = "Chat" if call["source"] == "chat" else "Voice call"
    return [call["row"]["at"], call["row"]["ava"], stage, call["source"]]


def tool_rows(calls: Sequence[Mapping]) -> dict[tuple, list]:
    """Each tool by (name, source) over these calls, "a tool" when it had no name: its calls,
    those that did not succeed, those timed, and over the timed the true median (rounded once,
    half up) and the slowest, and from 20 timed a nearest-rank p90."""
    found: dict[tuple, list] = {}
    for c in calls:
        for name, ok, ms in c["tools"]:
            found.setdefault((name or "a tool", c["source"]), []).append((ok, ms))
    return {key: _tool_numbers(found[key]) for key in sorted(found)}


def _tool_numbers(results: Sequence[tuple]) -> list:
    took = sorted(ms for _, ms in results if ms is not None)
    middle, p90 = _half_up(_median(took)) if took else None, None
    if len(took) >= FROM:
        p90 = took[_rank90(len(took))]
    failed = sum(1 for ok, _ in results if not ok)
    return [len(results), failed, len(took), middle, took[-1] if took else None, p90]


def _tools_table(page: list[Mapping], judged: Sequence[Mapping]) -> list[tuple]:
    mine = tool_rows(judged)
    keyed = [((r.get("tool"), r.get("source")), r) for r in page]
    shown = {key: r for key, r in keyed if all(isinstance(k, str) for k in key)}
    pairs = [[r.get("tool"), r.get("source")] for r in page]
    rows = [("Faults: the tools table, by tool and source", pairs, [list(k) for k in mine])]
    for (tool, source), numbers in mine.items():
        held = shown.get((tool, source), {})
        said = [held.get(k) for k in TOOL_KEYS]
        rows.append((f"Faults, tool {tool} on {source}: {TOOL_WORDS}", said, numbers))
    return rows


def response_rows(
    details: Mapping, judged: Sequence[Mapping], stats: Sequence[Mapping]
) -> list[tuple]:
    """The Response time row (each source on its own clock, never pooled, then each source's
    slowest turns): its table, source by source, of the judged calls' timed caller
    turns (`stats`, the second count's own), with the AVAs they came from; then the slowest."""
    held = _dig(details, "response")
    page = _keyed(held.get("sources"), "source")
    listed = [s.get("source") for s in _maps(held.get("sources"))]
    rows = [("Response time: the sources in its table", listed, [s["source"] for s in stats])]
    rows += [("Response time: a p90 is shown from (timed turns)", held.get("p90MinTurns"), FROM)]
    for stat in stats:
        source, where = stat["source"], f"Response time, {stat['source']}"
        shown = page.get(source, {})
        said = [shown.get(k) for k in STAT_KEYS]
        rows.append((f"{where}: {STAT_WORDS}", said, [stat[k] for k in STAT_KEYS]))
        avas = sorted({c["row"]["ava"] for c in judged if c["source"] == source and c["timed"]})
        rows.append((f"{where}: the AVAs its turns came from", shown.get("avas"), avas))
    slowest = _maps(details.get("slowest"))
    return rows + _slowest_rows(slowest, judged, [s["source"] for s in stats])


def slowest_turns(calls: Sequence[Mapping], source: str) -> list[tuple]:
    """A source's slowest timed caller turns, (call, turn), the SLOWEST longest; on a tie the
    call listed first (the newest), then the earlier turn."""
    turns = [(c, t) for c in calls if c["source"] == source for t in c["timed"]]
    return sorted(turns, key=lambda pair: pair[1][0], reverse=True)[:SLOWEST]


def _slowest_rows(
    page: list[Mapping], judged: Sequence[Mapping], sources: Sequence[str]
) -> list[tuple]:
    """Each source's slowest turns against the page's of that source, in order: whose call and
    which turn, its time and tools, and where its call is."""
    mine = [(source, c, t) for source in sources for c, t in slowest_turns(judged, source)]
    shown = [r.get("source") for r in page]
    rows = [("Response time: the slowest turns, by source", shown, [s for s, _, _ in mine])]
    for source in sources:
        held = [r for r in page if r.get("source") == source]
        own = [(c, t) for s, c, t in mine if s == source]
        for i, (c, (ms, _, in_tools, n, names)) in enumerate(own):
            r = held[i] if i < len(held) else {}
            where = f"Response time, {source}: slowest turn {i + 1}"
            said = [r.get("sessionId"), r.get("turn"), r.get("ms"), r.get("tools"), r.get("toolMs")]
            rows.append(
                (
                    f"{where} (session, turn, ms, tools, in tools)",
                    said,
                    [c["id"], n, ms, names, in_tools],
                )
            )
            said = [r.get(k) for k in ("at", "ava", "stage", "conversationId")]
            place = [*_place(c)[:3], c["row"]["conversationId"]]
            rows.append((f"{where}: {PLACE_WORDS}", said, place))
    return rows


def earlier(value: object) -> Mapping | None:
    """The snapshot before as the Monitor reads monitor.json back: one this version wrote, with
    its lane, org, milestone and time, a status word, the three readings, the outcome's kind and
    value and the faults' calls. Anything else is no snapshot before, so nothing is compared."""
    if not isinstance(value, Mapping) or value.get("version") != SNAPSHOT_VERSION:
        return None
    if any(key not in value for key in ("lane", "org", "milestone", "takenAt")):
        return None
    word, readings = _dig(value, "status").get("word"), _dig(value, "readings")
    if not isinstance(word, str) or not all(_dig(readings, key) for key in READINGS.values()):
        return None
    outcome, broke = readings["outcome"], readings["faults"]
    return value if {"kind", "value"} <= set(outcome) and "calls" in broke else None


def changes(snap: Mapping, before: Mapping | None, now: Mapping) -> list[tuple]:
    """Each reading's change since the snapshot before, against the one the snapshot says, with
    the snapshot it is counted from (change_since)."""
    mine, readings = change_since(snap, before, now), _dig(snap, "readings")
    rows = []
    for words, key in READINGS.items():
        shown = [_dig(readings, key).get("change"), _dig(readings, key).get("since")]
        rows.append((f"{words}: {CHANGE_WORDS}", shown, mine.get(key, [None, None])))
    return rows


def change_since(snap: Mapping, before: Mapping | None, now: Mapping) -> dict:
    """Each reading's [change, since] against the snapshot before, only when that one read the
    same lane and org under the same rules: the contained percent judged from 20 calls on both
    sides (under 20 no change in points), the response's number on the same source and basis,
    the calls with a fault when both read some. `now` is the second count's own readings."""
    lane = [snap.get("lane"), snap.get("org")]
    if before is None or [before.get("lane"), before.get("org")] != lane:
        return {}
    was = before["readings"]
    if before.get("rules", 1) != snap.get("rules"):
        return {}
    since = {"at": before.get("takenAt"), "milestone": before.get("milestone")}
    out = {}
    percent, was_percent = now["percent"], _judged_percent(was["outcome"])
    if _num(percent) and _num(was_percent) and was["outcome"].get("kind") == "contained":
        out["outcome"] = [percent - was_percent, since]
    said, was_said = now["response"], was["response"]
    same = [said["source"], said["basis"]] == [was_said.get("source"), was_said.get("basis")]
    if _num(said["valueMs"]) and _num(was_said.get("valueMs")) and same:
        out["response"] = [said["valueMs"] - was_said["valueMs"], since]
    (calls, of), was_broke = now["faults"], was["faults"]
    if of and bool(was_broke.get("of")) and _num(was_broke.get("calls")):
        out["faults"] = [calls - was_broke["calls"], since]
    return out


def history(snap: Mapping, before: Mapping | None) -> list[tuple]:
    """The Snapshots row against the one the snapshot shows: how many rows, the snapshot before's
    own (its headline, counted here from that snapshot), and the earlier rows as it kept them."""
    page, mine = snap.get("history"), snapshots_before(snap, before)
    shown = _items(page)
    rows = [("Snapshots: the rows", len(shown) if isinstance(page, list) else page, len(mine))]
    last = [shown[-1] if shown else None, mine[-1] if mine else None]
    rows.append(("Snapshots: the snapshot before (status, outcome, response, faults)", *last))
    words = "Snapshots: the earlier rows, as the snapshot before kept them"
    return [*rows, (words, shown[:-1], mine[:-1])]


def snapshots_before(snap: Mapping, before: Mapping | None) -> list:
    """The Snapshots row's rows (one row per earlier snapshot, its status, outcome, response with
    its basis and source, and faults): those the snapshot before kept, each as it was, then its
    own headline, the newest HISTORY; none with no snapshot before."""
    if before is None:
        return []
    kept = before.get("history")
    return [*(kept if isinstance(kept, list) else []), headline(before)][-HISTORY:]


def headline(snap: Mapping) -> dict:
    """A snapshot in one row of the Snapshots row: when, under which rules, of which lane and org,
    its milestone and status word, its outcome (its percent only where it is judged, from 20
    calls), the response's number with its basis and source (an older snapshot's p90), and its
    calls with a fault."""
    readings = snap["readings"]
    out, said = readings["outcome"], readings["response"]
    p90 = said.get("p90Ms")
    outcome = {"kind": out["kind"], "value": _judged_percent(out)}
    return {
        "takenAt": snap["takenAt"],
        "rules": snap.get("rules", 1),
        **{key: snap[key] for key in ("lane", "org", "milestone")},
        "status": snap["status"]["word"],
        "outcome": {**outcome, "count": out.get("count"), "of": out.get("of")},
        "responseMs": said.get("valueMs", p90),
        "basis": said.get("basis", "p90" if p90 is not None else None),
        "source": said.get("source"),
        "faults": readings["faults"]["calls"],
    }


def _judged_percent(outcome: Mapping) -> object:
    """The percent the Contained reading is compared by: only from 20 calls."""
    of = outcome.get("of")
    return outcome.get("value") if _num(of) and of >= FROM else None


def _distinct(values: Iterable) -> list:
    """The values in order, each once (a list of lists, so no set)."""
    out: list = []
    for value in values:
        if value not in out:
            out.append(value)
    return out


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _newest(call: Mapping) -> tuple[bool, datetime]:
    return call["start"] is not None, call["start"] or EARLIEST


def _order(shown: list, mine: list) -> tuple:
    """The first place the page's order differs from newest first, with the session each lists
    there; none on either side when the two orders are the same."""
    pairs = enumerate(zip_longest(shown, mine))
    at = next((i for i, (page, own) in pairs if page != own), None)
    if at is None:
        return ("Conversations: the calls listed, newest first", None, None)
    picked = [ids[at] if at < len(ids) else None for ids in (shown, mine)]
    return (f"Conversations: the call listed at place {at + 1}, newest first", *picked)


def _call_rows(c: Mapping, shown: Mapping, judged: bool) -> list[tuple]:
    """One listed call's row, field by field as the page draws it (ROW); its slow mark is read
    from the page's timeline, where the row takes it."""
    mine = {**c["row"], "source": c["source"], "ending": _ending(c), "detail": WORDS[c["detail"]]}
    mine |= {"durationMs": c["row"]["lengthMs"], "judged": judged}
    page = {**shown, "slow": any(t.get("slow") is True for t in _maps(shown.get("timeline")))}
    where = f"Conversations, call {c['id']}"
    return [(f"{where}: {words}", _pick(page, keys), _pick(mine, keys)) for words, keys in ROW]


def _ending(call: Mapping) -> str:
    """How a call ended, in the seven words its row says: transferred, error and
    not recorded as its kind says; ended by a guardrail as said; a call the bot flow dropped,
    dropped; else hung up when the caller hung up, contained otherwise."""
    if call["detail"] in ("transferred", "errors", UNREAD, "guardrail"):
        return WORDS[call["detail"]]
    if call["detail"] in DROPPED:
        return "dropped"
    return "hung up" if call["hungUp"] else "contained"


def _pick(held: Mapping, keys: Sequence[str]) -> object:
    return held.get(keys[0]) if len(keys) == 1 else [held.get(key) for key in keys]


def _code(allowed: frozenset, value: object) -> str | None:
    return value if isinstance(value, str) and value in allowed else None


def _whole_ms(span: timedelta) -> int:
    """A span of zero or more in whole ms, rounded once, half up (1000.5 ms is 1001 ms)."""
    return (span // timedelta(microseconds=1) + 500) // 1000


def _turn_tools(turn: Mapping) -> list[Mapping]:
    return [x for x in _items(turn.get("tools")) if isinstance(x, Mapping)]


def _tool(tool: Mapping) -> tuple:
    """(name, succeeded, latency): only Success under the Data Action timeout succeeded."""
    latency, name = _ms(tool.get("latencyMs")), tool.get("name")
    ok = tool.get("status") == "Success" and (latency or 0) < TOOL_TIMEOUT_MS
    printable = isinstance(name, str) and 0 < len(name) <= 256 and name.isprintable()
    return (name if printable else None, ok, latency)


def _said(count: int, of: int) -> str:
    """A share as the Monitor says it: "nothing read", "3 of 4" under 20, "75% (15 of 20)"."""
    if not of:
        return "nothing read" if not count else f"{count} of nothing"
    return f"{count} of {of}" if of < FROM else f"{_percent(count, of)}% ({count} of {of})"


def _name(pair: tuple) -> str:
    return f"{pair[0]} {pair[1]}" if pair[1] is not None else f"{pair[0]} version not recorded"


def _rate(share: tuple) -> int | None:
    return _percent(*share) if share[1] >= FROM else None


def _percent(count: int, of: int) -> int:
    """A whole percent, rounded once, half up (12.5% is 13%)."""
    return (200 * count + of) // (2 * of)


def _rank90(n: int) -> int:
    """Where the p90 sits by nearest rank: the ceiling of 90% of n, counted from 1."""
    return (90 * n + 99) // 100 - 1


def _median(values: Sequence) -> Fraction:
    """The true median, exact: the middle value, or the mean of the middle two."""
    ordered, mid = sorted(values), len(values) // 2
    middle = [Fraction(str(v)) for v in ordered[mid - 1 + len(values) % 2 : mid + 1]]
    return sum(middle, Fraction(0)) / len(middle)


def _half_up(value: Fraction) -> int:
    return math.floor(value + Fraction(1, 2))


def _ms(value: object) -> int | float | None:
    """A time Genesys gave in ms: a finite number of zero or more, never a bool."""
    return value if _num(value) and value >= 0 else None


def _version(value: object) -> str | None:
    value = str(value) if isinstance(value, int) and not isinstance(value, bool) else value
    return value if isinstance(value, str) and AVA_VERSION.fullmatch(value) else None


def _time(value: object, kept: bool = False) -> datetime | None:
    """A time, one with no zone read as UTC; a kept call's only an ISO date and time."""
    if kept and not (isinstance(value, str) and TIME.fullmatch(value)):
        return None
    try:
        when = datetime.fromisoformat(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def _num(value: object) -> bool:
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return number and math.isfinite(value)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _items(value: object) -> list:
    return list(value) if isinstance(value, (list, tuple)) else []


def _maps(value: object) -> list[Mapping]:
    return [v for v in _items(value) if isinstance(v, Mapping)]


def _keyed(value: object, field: str) -> dict[str, Mapping]:
    return {v[field]: v for v in _maps(value) if isinstance(v.get(field), str)}


def _dig(value: object, *keys: str) -> Mapping:
    """The object at `keys` inside `value`, or an empty one when any step is no object."""
    for key in keys:
        value = value.get(key) if isinstance(value, Mapping) else None
    return value if isinstance(value, Mapping) else {}


def _same(page: object, mine: object) -> bool:
    """Equal as numbers and words are: 2 is 2.0, but True is never 1."""
    if isinstance(page, bool) or isinstance(mine, bool):
        return type(page) is type(mine) and page == mine
    if isinstance(page, (list, tuple)) and isinstance(mine, (list, tuple)):
        return len(page) == len(mine) and all(map(_same, page, mine))
    if isinstance(page, Mapping) and isinstance(mine, Mapping):
        return set(page) == set(mine) and all(_same(page[k], mine[k]) for k in page)
    return page == mine


def _cannot(why: str) -> str:
    return f"{CANNOT}{why}"


def _plain(value: object) -> object:
    """A value as monitor.json can hold it."""
    if isinstance(value, Fraction):
        return float(value)
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value if isinstance(value, (str, int, float, bool, type(None))) else str(value)
