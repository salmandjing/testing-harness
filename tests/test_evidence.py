"""The signals (testing_harness.evidence): what a call's turns, times and Genesys metrics flag for
you to look at, never a pass or fail. A turn holds no words: a caller turn says `caller`."""

import copy

from testing_harness import evidence as ev


def _turn(caller=True, ms=500, calls=(), results=()):
    return {"caller": caller, "calls": list(calls), "results": list(results), "ms": ms}


def _call(name: str) -> dict:
    return {"tool": name}


def _res(name: str) -> dict:
    return {"tool": name}


def _kinds(found: list[dict]) -> list[tuple]:
    return [(s["kind"], s["turn"]) for s in found]


GREETING = _turn(caller=False)
CLEAN = {"found": True, "toolResults": [], "guardrails": [], "exits": []}


def test_a_quick_clean_call_flags_nothing():
    turns = [GREETING, _turn(ms=2500, calls=[_call("Lookup")], results=[_res("Lookup")])]
    metrics = {**CLEAN, "toolResults": [{"tool": "Lookup", "success": True, "latencyMs": 80}]}
    assert ev.call_signals(turns, metrics) == []


def test_a_turn_over_its_limit_is_slow_and_a_turn_with_a_tool_gets_more_time():
    turns = [
        _turn(caller=False, ms=9000),  # the greeting is no caller turn: never slow
        _turn(ms=3100),
        _turn(ms=5900, calls=[_call("Lookup")], results=[_res("Lookup")]),
        _turn(ms=6100, calls=[_call("Lookup")], results=[_res("Lookup")]),
    ]
    found = [s for s in ev.call_signals(turns) if s["kind"] == ev.SLOW_TURN]
    assert _kinds(found) == [("slow turn", 1), ("slow turn", 3)]
    assert found[0]["detail"] == "3.1 s, over 3 s"


def test_a_turn_on_its_limit_is_on_time():
    assert not ev.over_limit(_turn(ms=3000))
    assert ev.over_limit(_turn(ms=3001))
    assert not ev.over_limit(_turn(ms=6000, calls=[_call("Lookup")]))
    assert ev.over_limit(_turn(ms=6001, calls=[_call("Lookup")]))
    assert ev.slow_limit(_turn()) == 3000 and ev.slow_limit(_turn(calls=[_call("T")])) == 6000


def test_is_timed_is_a_finite_int_or_float_never_a_bool():
    assert ev.is_timed(0) and ev.is_timed(1330) and ev.is_timed(950.5)
    for odd in (None, True, False, "1330", float("nan"), float("inf"), [1]):
        assert not ev.is_timed(odd), odd


def test_a_call_with_no_result_in_its_turn_is_a_failed_tool():
    turns = [
        GREETING,
        _turn(calls=[_call("Lookup"), _call("Lookup")], results=[_res("Lookup")]),
    ]
    found = ev.call_signals(turns)
    assert _kinds(found) == [("tool failed", 1)]
    assert found[0]["detail"] == "Lookup was called and returned nothing"


def test_a_result_genesys_marks_failed_or_timed_out_is_a_failed_tool():
    turns = [
        GREETING,
        _turn(calls=[_call("Lookup")], results=[_res("Lookup")]),
        _turn(calls=[_call("Stock")], results=[_res("Stock")]),
    ]
    metrics = {
        **CLEAN,
        "toolResults": [
            {"tool": "Lookup", "success": False, "latencyMs": 900},
            {"tool": "Stock", "success": None, "latencyMs": 60001},
        ],
    }
    found = ev.call_signals(turns, metrics)
    assert _kinds(found) == [("tool failed", 1), ("tool failed", 2)]
    assert found[0]["detail"] == "Lookup failed after 900 ms"
    assert found[1]["detail"] == "Stock timed out after 60001 ms"


def test_a_tool_call_genesys_says_timed_out_is_timed_out_whatever_its_latency():
    turns = [_turn(calls=[_call("T")], results=[_res("T")])]
    metrics = {
        **CLEAN,
        "toolResults": [{"tool": "T", "success": None, "timedOut": True, "latencyMs": 5000}],
    }
    assert [f["reason"] for f in ev.tool_faults(turns, metrics)] == [ev.TIMED_OUT]


def test_a_tool_called_more_than_once_flags_the_call_not_a_guessed_turn():
    turns = [
        GREETING,
        _turn(calls=[_call("Lookup")], results=[_res("Lookup")]),
        _turn(calls=[_call("Lookup")], results=[_res("Lookup")]),
    ]
    metrics = {**CLEAN, "toolResults": [{"tool": "Lookup", "success": False, "latencyMs": 900}]}
    found = ev.call_signals(turns, metrics)
    assert _kinds(found) == [("tool failed", None)]
    assert found[0]["detail"] == "Lookup failed after 900 ms (one of its 2 calls)"


def test_a_knowledge_search_that_found_no_answer_is_no_failed_tool():
    # the same missing flag is a fault for a Data Action and not for a knowledge search: the
    # search ran and found nothing, or found sources and wrote no answer
    turns = [
        GREETING,
        _turn(calls=[_call("Policies")], results=[]),
        _turn(calls=[_call("Stock")], results=[_res("Stock")]),
    ]
    metrics = {
        **CLEAN,
        "toolResults": [
            {"tool": "Policies", "type": "KnowledgeBase", "success": None, "latencyMs": 368},
            {"tool": "Stock", "type": "DataAction", "success": None, "latencyMs": 70},
        ],
    }
    assert [(f["tool"], f["reason"]) for f in ev.tool_faults(turns, metrics)] == [
        ("Stock", "returned no verdict")
    ]
    found = ev.call_signals(turns, metrics)
    assert _kinds(found) == [("tool failed", 2), ("no answer found", 1)]
    assert found[1]["detail"] == "Policies found no answer in 368 ms"
    assert ev.tool_succeeded(metrics["toolResults"][0])


def test_a_knowledge_search_that_took_the_timeout_or_failed_is_still_a_failed_tool():
    turns = [GREETING, _turn(calls=[_call("Policies")])]
    slow = {"tool": "Policies", "type": "KnowledgeSetting", "success": None, "latencyMs": 60001}
    failed = {"tool": "Policies", "type": "KnowledgeBase", "success": False, "latencyMs": 300}
    for result, reason in ((slow, "timed out"), (failed, "failed")):
        faults = ev.tool_faults(turns, {**CLEAN, "toolResults": [result]})
        assert [(f["tool"], f["reason"]) for f in faults] == [("Policies", reason)]


def test_a_result_with_no_flag_and_no_kind_is_a_fault():
    # nothing tells the search apart when the result does not say its kind
    turns = [GREETING, _turn(calls=[_call("Policies")])]
    metrics = {**CLEAN, "toolResults": [{"tool": "Policies", "success": None, "latencyMs": 368}]}
    assert [f["reason"] for f in ev.tool_faults(turns, metrics)] == ["returned nothing"]


def test_a_tool_succeeded_only_when_genesys_says_so_and_in_time():
    assert ev.tool_succeeded({"tool": "T", "success": True, "latencyMs": 59_999})
    assert not ev.tool_succeeded({"tool": "T", "success": True, "latencyMs": 60_000})
    assert not ev.tool_succeeded({"tool": "T", "success": False, "latencyMs": 10})
    assert not ev.tool_succeeded({"tool": "T", "success": None, "latencyMs": 10})
    assert not ev.tool_succeeded({"tool": "T", "success": True, "timedOut": True})


def test_guardrails_and_an_error_exit_come_from_genesys_metrics():
    metrics = {
        **CLEAN,
        "guardrails": [{"category": "Jailbreak", "count": 1}],
        "exits": [{"type": "Exit", "reason": "Error", "count": 1}],
    }
    assert _kinds(ev.call_signals([GREETING], metrics)) == [
        ("guardrail", None),
        ("error exit", None),
    ]


def test_without_metrics_only_the_turns_are_read():
    turns = [_turn(ms=4000)]
    assert _kinds(ev.call_signals(turns, None)) == [("slow turn", 0)]
    assert _kinds(ev.call_signals(turns, {"found": False})) == [("slow turn", 0)]
    assert not ev.metrics_read(None) and not ev.metrics_read({"found": False})
    assert ev.metrics_read({}) and ev.metrics_read({"found": True})


def test_the_bot_flows_error_category_is_an_error_exit_once_never_twice():
    errored = {**CLEAN, "exits": [{"type": "Exit", "reason": "Error", "count": 1}]}
    for metrics in (None, CLEAN, errored):
        found = ev.call_signals([GREETING], metrics, ev.ERROR_CATEGORY)
        assert [s["kind"] for s in found].count(ev.ERROR_EXIT) == 1, metrics
    assert ev.call_signals([GREETING], CLEAN, "BotExit") == []


def test_reading_the_signals_never_changes_what_it_is_given():
    turns = [GREETING, _turn(ms=7000, calls=[_call("Lookup")], results=[_res("Lookup")])]
    metrics = {**CLEAN, "toolResults": [{"tool": "Lookup", "success": False, "latencyMs": 900}]}
    before = (copy.deepcopy(turns), copy.deepcopy(metrics))
    ev.call_signals(turns, metrics, "Error")
    assert (turns, metrics) == before
