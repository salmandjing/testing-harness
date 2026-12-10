"""The second count of the Monitor's folded rows: each listed call's own row, the Faults row's
list and tools table, and the Response time row's table and slowest turns, worked out from the
kept calls by monitor_recount_rows (the second count's own code, which shares nothing with the
first count) and compared with the snapshot. Each part is tested three ways: the count itself on
calls that reach its edges, the two counts agreeing (on the 23 real calls too), and one number
changed in the snapshot caught and named."""

import copy
from dataclasses import replace

import pytest

from test_monitor_recount import (
    ORDER_AT_LIMIT,
    ORDER_FAILED,
    ORDER_LATE,
    _agrees,
    _agrees_but_for_unread_latencies,
    _caller_turn,
    _real,
    _set,
    _snap,
    _tripled,
)
from testing_harness import monitor_recount, monitor_recount_rows

TOOLED = 20  # the real call that looked up a delivery: 2 caller turns, one with the tool
SPOKE_MOST = 22  # the real call with 4 caller turns


def _edges(kept):
    """The real calls with every edge a listed call's row has: read in part, no ending read, a
    tool that timed out on a turn over 10 s, no start, a start after the snapshot, an end before
    the start, a chat, a call only the Navigator answered, and versions not all versions."""
    tooled, most, *rest = [kept[TOOLED], kept[SPOKE_MOST], *kept[:TOOLED], kept[21]]
    late = _caller_turn(tooled, tools=[ORDER_LATE, ORDER_AT_LIMIT], ms=11000)
    part = {**most, "turnsComplete": False, "turns": most["turns"][:2]}
    a, b, c, d, e, f, g, *others = rest
    return [
        late,
        part,
        {**a, "metricsRead": False},
        {**b, "started": None},
        {**c, "started": "2026-12-06T09:00:00.000Z", "ended": "2026-12-06T09:01:00.000Z"},
        {**d, "ended": "2026-11-01T00:00:00.000Z"},
        {**e, "channel": "Messaging"},
        {**f, "ava": None, "turns": [{**t, "navigator": True} for t in f["turns"]]},
        {**g, "versions": ["1.0", "not a version", 2]},
        *others,
    ]


def test_a_listed_calls_row_is_read_from_its_kept_line_by_the_second_counts_own_rule():
    _, kept, _ = _real()
    late = _caller_turn(kept[TOOLED], tools=[ORDER_LATE, ORDER_AT_LIMIT], ms=11000)
    row = monitor_recount_rows.call_row({**late, "versions": ["1.0", "x", 2]})
    assert row == {
        "at": "2026-11-27T19:24:59.298Z",
        "conversationId": late["conversationId"],
        "ava": "orders",
        "versions": ["1.0", "2"],
        "channel": "Call",
        "botResult": "ExitRequestedByBot",
        "lengthMs": 34904,
        "turns": 2,
        "toolCalls": 2,
        "tools": ["Order status"],
        "longestMs": 11000,
        "slow": True,
        "partial": False,
    }


def test_a_row_says_no_start_no_length_and_whose_call_it_was_when_the_line_does_not_say():
    _, kept, _ = _real()
    call = kept[SPOKE_MOST]
    assert monitor_recount_rows.call_row({**call, "started": None})["lengthMs"] is None
    assert monitor_recount_rows.call_row({**call, "started": "4 Dec"})["at"] is None
    backwards = {**call, "ended": "2026-11-01T00:00:00.000Z"}
    assert monitor_recount_rows.call_row(backwards)["lengthMs"] is None
    alone = {**call, "ava": None, "turns": [{**t, "navigator": True} for t in call["turns"]]}
    assert monitor_recount_rows.call_row(alone)["ava"] == "navigator"
    assert monitor_recount_rows.call_row(alone)["turns"] == 0  # a Navigator's turn is no caller's
    nobody = {**call, "ava": None, "turns": []}
    assert monitor_recount_rows.call_row(nobody)["ava"] == "an AVA not in the project"
    part = {**call, "turnsComplete": False, "botResult": "Something new", "channel": "Fax"}
    held = monitor_recount_rows.call_row(part)
    assert (held["partial"], held["botResult"], held["channel"]) == (True, None, None)


def test_a_calls_length_is_whole_ms_rounded_once_half_up():
    _, kept, _ = _real()
    call = {**kept[0], "started": "2026-12-04T17:20:33.0000Z"}
    assert (
        monitor_recount_rows.call_row({**call, "ended": "2026-12-04T17:20:34.0005Z"})["lengthMs"]
        == 1001
    )
    assert (
        monitor_recount_rows.call_row({**call, "ended": "2026-12-04T17:20:34.0004Z"})["lengthMs"]
        == 1000
    )


@pytest.mark.parametrize(
    "lane_of",
    [
        lambda lane: lane,
        lambda lane: replace(lane, since="2026-12-01T00:00:00+00:00"),
        lambda lane: replace(lane, kind="production"),
    ],
    ids=["a test lane", "a test lane that began after some calls", "Production"],
)
def test_each_listed_calls_row_agrees_with_the_first_counts_on_every_edge(lane_of):
    real, kept, taken = _real()
    lane = lane_of(real)
    held = [{**c, "lane": lane.kind} for c in _edges(kept)]
    snap = _snap(lane, held, taken)
    told = _agrees(snap, held)
    assert "each listed call's own row" not in told["notCounted"]
    assert "each listed call's timeline" in told["notCounted"]


def test_only_the_newest_500_calls_are_listed_and_counted_row_by_row():
    lane, kept, taken = _real()
    many = [
        {**c, "sessionId": f"{c['sessionId'][:30]}-{n}", "conversationId": f"c-{n}-{i}"}
        for n in range(22)
        for i, c in enumerate(kept)
    ]
    snap = _snap(lane, many, taken)
    assert len(snap["details"]["calls"]) == 500 and snap["details"]["callsLeft"] == 6
    _agrees(snap, many)


def _changed(snap, row, key, value):
    out = copy.deepcopy(snap)
    out["details"]["calls"][row][key] = value
    return out


@pytest.fixture(scope="module")
def edged():
    lane, kept, taken = _real()
    held = _edges(kept)
    return _snap(lane, held, taken), held


ROW_CHANGES = [
    ("at", "2026-12-04T17:20:34.444Z", "when it started"),
    ("conversationId", "c-other", "when it started"),
    ("ava", "billing", "AVA and versions"),
    ("versions", ["2.0"], "AVA and versions"),
    ("source", "chat", "source and Genesys's codes"),
    ("botResult", "DisconnectSessionExpired", "source and Genesys's codes"),
    ("ending", "transferred", "how it ended"),
    ("detail", "went silent", "how it ended"),
    ("durationMs", 1, "length (ms)"),
    ("turns", 9, "caller turns"),
    ("toolCalls", 7, "tool calls"),
    ("tools", ["Lookup"], "tool calls"),
    ("longestMs", 99999, "longest caller turn"),
    ("judged", False, "marks"),
    ("partial", True, "marks"),
]


@pytest.mark.parametrize(("key", "value", "where"), ROW_CHANGES, ids=[c[0] for c in ROW_CHANGES])
def test_a_number_changed_in_a_listed_calls_row_is_caught_and_named(edged, key, value, where):
    snap, held = edged
    row = next(i for i, r in enumerate(snap["details"]["calls"]) if r["turns"] == 2)
    told = monitor_recount.recount(_changed(snap, row, key, value), held)
    named = [d["where"] for d in told["differs"]]
    call = snap["details"]["calls"][row]["sessionId"]
    assert any(w.startswith(f"Conversations, call {call}: {where}") for w in named), named


def test_a_slow_turn_shown_on_a_row_that_had_none_is_caught():
    lane, kept, taken = _real()
    snap = _snap(lane, kept, taken)
    out = copy.deepcopy(snap)
    out["details"]["calls"][0]["timeline"][2]["slow"] = True
    (row,) = monitor_recount.recount(out, kept)["differs"]
    assert row["where"].endswith("longest caller turn (ms), and whether a turn was slow")
    assert (row["page"], row["recount"]) == ([423, True], [423, False])


def test_two_listed_calls_out_of_order_are_caught_where_the_order_first_differs():
    lane, kept, taken = _real()
    snap = _snap(lane, kept, taken)
    out = copy.deepcopy(snap)
    calls = out["details"]["calls"]
    calls[1], calls[2] = calls[2], calls[1]
    told = monitor_recount.recount(out, kept)
    (order,) = [d for d in told["differs"] if d["where"].startswith("Conversations: the call")]
    assert order == {
        "where": "Conversations: the call listed at place 2, newest first",
        "page": kept[2]["sessionId"],
        "recount": kept[1]["sessionId"],
    }


def test_a_row_with_odd_fields_in_the_snapshot_is_said_rather_than_raising():
    lane, kept, taken = _real()
    snap = _snap(lane, kept, taken)
    odd = copy.deepcopy(snap)
    odd["details"]["calls"] = [{"sessionId": ["x"], "timeline": 4}, 7, *odd["details"]["calls"]]
    told = monitor_recount.recount(odd, kept)
    assert told["agreed"] == told["checked"] - len(told["differs"]) and told["differs"]


def test_a_call_whose_start_the_codes_refuse_is_listed_last_with_the_calls_with_no_start():
    # monitor._newest_first reads a start by the codes' rule, so a date with no time is listed
    # with the calls that have no start, never among the dated calls
    lane, kept, taken = _real()
    held = [{**kept[0], "started": "2026-12-05"}, *kept[1:]]
    snap = _snap(lane, held, taken)
    assert snap["details"]["calls"][-1]["at"] is None
    assert snap["details"]["calls"][-1]["sessionId"] == kept[0]["sessionId"]
    _agrees(snap, held)


def test_the_first_count_rounds_a_calls_length_half_up_as_the_second_count_does():
    # monitor_lane.span_ms rounds half up, never half to even: 1000.5 ms is 1001 ms
    lane, kept, taken = _real()
    held = [
        {**kept[0], "started": "2026-12-04T17:20:33.0000Z", "ended": "2026-12-04T17:20:34.0005Z"},
        *kept[1:],
    ]
    _agrees(_snap(lane, held, taken), held)


# The Faults row: its list and its tools table
LOOKUP = {"name": "Lookup", "type": "DataAction", "status": "Unknown", "latencyMs": None}
FIRED = [{"category": "Custom", "count": 3}, {"category": "Jailbreak"}]


def _faulty(call):
    """The call after its greeting with two caller turns calling the order tool three times
    (failed, timed out, at the 60 s limit) and a lookup once that gave no verdict, with two
    guardrails listed (one with no count) and an error exit."""
    greeting = call["turns"][0]
    first = {**greeting, "caller": True, "tools": [ORDER_FAILED], "ms": 800}
    second = {**first, "tools": [ORDER_LATE, ORDER_AT_LIMIT, LOOKUP], "ms": 11000}
    exits = [{"type": "Exit", "reason": "Error", "count": 1}]
    return {**call, "turns": [greeting, first, second], "guardrails": FIRED, "exits": exits}


def _ok(ms):
    return {"name": "Order status", "type": "DataAction", "status": "Success", "latencyMs": ms}


def _greeting_tool(call, i):
    """The call with its greeting calling the order tool, each call at a latency of its own."""
    first, *rest = call["turns"]
    return {**call, "turns": [{**first, "tools": [_ok(100 + 37 * i)]}, *rest]}


def _faulted(kept):
    """Three copies of the real calls, a quarter faulty, every greeting looking up an order."""
    held = [_greeting_tool(c, i) for i, c in enumerate(_tripled(kept))]
    return [_faulty(c) if i % 4 == 1 else c for i, c in enumerate(held)]


def test_a_calls_faults_are_listed_by_the_one_fault_rule_in_the_second_counts_words():
    _, kept, _ = _real()
    assert monitor_recount_rows.call_faults(_faulty(kept[TOOLED])) == [
        ["tool failed", None, "Order status failed after 900 ms (one of its 3 calls)"],
        ["tool failed", None, "Order status timed out after 61000 ms (one of its 3 calls)"],
        ["tool failed", None, "Order status timed out after 60000 ms (one of its 3 calls)"],
        ["tool failed", 2, "Lookup returned no verdict, latency not known"],
        ["guardrail", None, "Custom (3 turn(s))"],
        ["guardrail", None, "Jailbreak (None turn(s))"],
        ["error exit", None, "the AVA ended the session with an error (Exit)"],
    ]
    given_as_zero = _caller_turn(kept[TOOLED], tools=[{**ORDER_FAILED, "latencyMs": 0}])
    assert monitor_recount_rows.call_faults(given_as_zero) == [
        ["tool failed", 1, "Order status failed after 0 ms"]  # a 0 Genesys gave is said
    ]


def test_a_call_whose_aggregates_were_not_read_lists_its_tools_and_the_flows_error_once():
    _, kept, _ = _real()
    unread = {**_faulty(kept[TOOLED]), "metricsRead": False, "botResultCategory": "Error"}
    listed = monitor_recount_rows.call_faults(unread)
    assert [f[0] for f in listed] == ["tool failed"] * 4 + ["error exit"]
    assert listed[-1] == ["error exit", None, "the bot flow ended the call in the Error category"]
    read = {**_faulty(kept[TOOLED]), "botResultCategory": "Error"}
    assert [f[0] for f in monitor_recount_rows.call_faults(read)].count("error exit") == 1
    once = _caller_turn(kept[TOOLED], tools=[ORDER_FAILED])
    assert monitor_recount_rows.call_faults(once) == [
        ["tool failed", 1, "Order status failed after 900 ms"]
    ]


def test_each_tools_calls_failures_and_latency_are_counted_by_name_and_source():
    ok = [("Order status", True, ms) for ms in range(100, 2100, 100)]  # 20 timed calls
    calls = [
        {"source": "voice", "tools": ok[:10]},
        {"source": "voice", "tools": [*ok[10:], ("Order status", False, None)]},
        {"source": "chat", "tools": [(None, True, 7)]},
    ]
    assert monitor_recount_rows.tool_rows(calls) == {
        ("Order status", "voice"): [21, 1, 20, 1050, 2000, 1800],
        ("a tool", "chat"): [1, 0, 1, 7, 7, None],
    }


@pytest.mark.parametrize(
    "lane_of",
    [lambda lane: lane, lambda lane: replace(lane, kind="production")],
    ids=["a test lane", "Production"],
)
def test_the_faults_list_and_tools_table_agree_with_the_first_counts(lane_of):
    real, kept, taken = _real()
    lane = lane_of(real)
    held = [{**c, "lane": lane.kind} for c in _faulted(kept)]
    snap = _snap(lane, held, taken)
    (order,) = [t for t in snap["details"]["tools"] if t["tool"] == "Order status"]
    assert len(snap["details"]["faults"]) > 7 and order["p90Ms"] is not None
    told = _agrees_but_for_unread_latencies(snap, held)
    assert "the Faults row's list and table" not in told["notCounted"]


def test_the_first_count_says_a_tool_faults_unread_latency_is_not_known_as_the_second_count_does():
    lane, kept, taken = _real()
    held = _faulted(kept)
    _agrees(_snap(lane, held, taken), held)


@pytest.fixture(scope="module")
def faulted():
    lane, kept, taken = _real()
    held = _faulted(kept)
    return _snap(lane, held, taken), held


FAULT_CHANGES = [
    (("faults", 0, "detail"), "Order status failed after 1 ms", "Faults, call"),
    (("faults", 0, "turn"), 5, "Faults, call"),
    (("faults", 1, "ava"), "billing", "Faults, call"),
    (("faults", 2, "sessionId"), "s-other", "Faults: the list, call by call"),
    (("tools", 0, "failed"), 9, "Faults, tool"),
    (("tools", 1, "medianMs"), 1, "Faults, tool"),
    (("tools", 1, "p90Ms"), 1, "Faults, tool"),
    (("tools", 0, "tool"), "Lookup", "Faults: the tools table"),
]


@pytest.mark.parametrize(
    ("path", "value", "where"), FAULT_CHANGES, ids=[f"{p[0]} {p[2]}" for p, _, _ in FAULT_CHANGES]
)
def test_a_number_changed_in_the_faults_row_is_caught_and_named(faulted, path, value, where):
    snap, held = faulted
    out = copy.deepcopy(snap)
    out["details"][path[0]][path[1]][path[2]] = value
    named = [d["where"] for d in monitor_recount.recount(out, held)["differs"]]
    assert any(w.startswith(where) for w in named), named


def test_a_fault_row_the_page_lost_is_caught():
    lane, kept, taken = _real()
    held = _faulted(kept)
    snap = _snap(lane, held, taken)
    out = copy.deepcopy(snap)
    out["details"]["faults"] = out["details"]["faults"][1:]
    named = [d["where"] for d in monitor_recount.recount(out, held)["differs"]]
    assert "Faults: the list, call by call" in named


# The Response time row: its table, source by source, and each source's slowest turns
def _turn(n, ms, names=(), in_tools=0):
    """A timed caller turn as the second count keeps it: (ms, called a tool, time in tools, its
    place in the call, its tools' names)."""
    return (ms, bool(names), in_tools, n, list(names))


def _timed_call(session, source, *turns):
    row = {"at": "2026-12-04T10:00:00.000Z", "ava": "orders"}
    return {"id": session, "source": source, "timed": list(turns), "row": row}


def test_each_sources_slowest_turns_are_its_five_longest_the_earlier_listed_first_on_a_tie():
    calls = [
        _timed_call("a", "voice", _turn(1, 900), _turn(3, 11000, ["Order status"], None)),
        _timed_call("b", "voice", _turn(2, 900), _turn(4, 400), _turn(5, 700)),
        _timed_call("c", "chat", _turn(1, 5000)),
        _timed_call("d", "voice", _turn(1, 950)),
    ]
    slowest = monitor_recount_rows.slowest_turns(calls, "voice")
    assert [(c["id"], t[3], t[0]) for c, t in slowest] == [
        ("a", 3, 11000),
        ("d", 1, 950),
        ("a", 1, 900),
        ("b", 2, 900),
        ("b", 5, 700),
    ]
    assert monitor_recount_rows.slowest_turns(calls, "another source") == []


def _timed_edges(kept):
    """The real calls three times over: a chat every fifth call (two sources), one caller turn
    over 10 s whose tool timed out, a tool called twice on a turn (no time in tools for it) and
    tied with the real slowest turn."""
    out = []
    for i, call in enumerate(_tripled(kept)):
        call = {**call, "channel": "Messaging"} if i % 5 == 0 else call
        if i == 22:
            call = _caller_turn(call, tools=[ORDER_LATE], ms=11000)
        elif i == 43:
            call = _caller_turn(call, tools=[ORDER_FAILED, ORDER_FAILED], ms=1041)
        out.append(call)
    return out


@pytest.mark.parametrize(
    "lane_of",
    [lambda lane: lane, lambda lane: replace(lane, kind="production")],
    ids=["a test lane", "Production"],
)
def test_the_response_table_and_slowest_turns_agree_with_the_first_counts(lane_of):
    real, kept, taken = _real()
    lane = lane_of(real)
    held = [{**c, "lane": lane.kind} for c in _timed_edges(kept)]
    snap = _snap(lane, held, taken)
    assert snap["details"]["slowest"]
    told = _agrees(snap, held)
    assert "the Response time row's table and slowest turns" not in told["notCounted"]


@pytest.fixture(scope="module")
def timed():
    lane, kept, taken = _real()
    held = _timed_edges(kept)
    return _snap(lane, held, taken), held


RESPONSE_CHANGES = [
    (("response", "sources", 0, "medianMs"), "Response time, voice: timed turns"),
    (("response", "sources", 0, "slow"), "Response time, voice: timed turns"),
    (("response", "sources", 1, "overLong"), "Response time, chat: timed turns"),
    (("response", "sources", 0, "avas"), "Response time, voice: the AVAs"),
    (("response", "p90MinTurns"), "Response time: a p90 is shown from"),
    (("slowest", 0, "ms"), "Response time, voice: slowest turn 1 (session"),
    (("slowest", 0, "toolMs"), "Response time, voice: slowest turn 1 (session"),
    (("slowest", 1, "turn"), "Response time, voice: slowest turn 2 (session"),
    (("slowest", 2, "conversationId"), "Response time, voice: slowest turn 3: its call's"),
    (("slowest", 2, "sessionId"), "Response time, voice: slowest turn 3 (session"),
    (("slowest", 5, "ava"), "Response time, chat: slowest turn 1: its call's"),
]


def _wrong(value):
    return ["billing"] if isinstance(value, list) else "x" if isinstance(value, str) else 99999


@pytest.mark.parametrize(
    ("path", "where"), RESPONSE_CHANGES, ids=["-".join(map(str, p)) for p, _ in RESPONSE_CHANGES]
)
def test_a_number_changed_in_the_response_time_row_is_caught_and_named(timed, path, where):
    snap, held = timed
    told = monitor_recount.recount(_set(snap, ("details", *path), _wrong), held)
    named = [d["where"] for d in told["differs"]]
    assert any(w.startswith(where) for w in named), named
