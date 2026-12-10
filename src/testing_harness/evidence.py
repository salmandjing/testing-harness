"""Signals: what a call's evidence flags for you to look at, never a pass or fail by itself. Each
names its turn (None for the whole call), what it found, and the evidence behind it. A turn is
{caller, calls, results, ms}; metrics are what Genesys recorded for the call ({found, exits,
guardrails, toolResults}). The rules here are the one home of "a caller turn", "a slow turn" and
"a tool call that did not succeed": every reading, lamp and row of the Monitor counts by them."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence

SLOW_TURN_MS = 3000  # a reply with no tool call
SLOW_TOOL_TURN_MS = 6000  # a reply that called a tool
TOOL_TIMEOUT_MS = 60000  # the Data Action timeout: Genesys answers 504 at 60,001 ms

FAILED = "failed"  # a tool call's reasons: Genesys says it failed
NO_VERDICT = "returned no verdict"  # Genesys has a result for it that says neither way
NOTHING = "returned nothing"  # the turn has the call and no result, and Genesys none either
TIMED_OUT = "timed out"  # it took the Data Action timeout or longer, whatever it answered
# The kinds of tool that search knowledge, as Genesys names them (a tool result's `type`). Genesys
# flags such a search only when it wrote an answer: one with no flag ran and found nothing, or
# found sources and wrote none, and its own turn record calls that a Success.
KNOWLEDGE_TYPES = frozenset({"KnowledgeBase", "KnowledgeSetting"})

SLOW_TURN = "slow turn"
TOOL_FAILED = "tool failed"
NO_ANSWER = "no answer found"  # a knowledge search that came back with none: not a fault
GUARDRAIL = "guardrail"
ERROR_EXIT = "error exit"
ERROR_CATEGORY = "Error"  # the bot flow's result category for a call that ended in error


def is_timed(ms: object) -> bool:
    """Whether a turn's `ms` is a time: a finite int or float, never a bool (True is not 1 ms),
    never None, NaN or infinity. The one test every view uses for "this turn was timed"."""
    return isinstance(ms, (int, float)) and not isinstance(ms, bool) and math.isfinite(ms)


def tool_succeeded(result: Mapping) -> bool:
    """The one rule for a tool call Genesys recorded: it succeeded only when its result says
    `success: true` and it answered in time, so it is no fault (_reason: not timed out, under the
    Data Action timeout). A failure, a result with no verdict or an answer at 60 s or later did
    not succeed: one call is never a success and a fault."""
    return _reason(result) is None


def metrics_read(metrics: object) -> bool:
    """The one rule for "Genesys's metrics were read" for a call: a dict that does not say
    `found: false`."""
    return isinstance(metrics, dict) and metrics.get("found") is not False


def is_caller_turn(turn: Mapping) -> bool:
    """The one rule for a caller turn: the caller said something. A kept call holds no words, so
    its turn says `caller: True`. The AVA's greeting and a turn where the caller said nothing are
    no caller turn."""
    return turn.get("caller") is True


def over_limit(turn: Mapping) -> bool:
    """The one slow rule for a turn: a caller turn (the AVA's greeting is no turn) that took more
    than its limit: slow_limit(turn)."""
    ms = turn.get("ms")
    return is_caller_turn(turn) and is_timed(ms) and ms > slow_limit(turn)


def slow_limit(turn: Mapping) -> int:
    """A turn's slow limit: SLOW_TURN_MS, or SLOW_TOOL_TURN_MS when it called a tool."""
    return SLOW_TOOL_TURN_MS if turn.get("calls") else SLOW_TURN_MS


def call_signals(
    turns: Sequence[dict], metrics: Mapping | None = None, category: str | None = None
) -> list[dict]:
    """A call's signals: its slow turns, its tool faults, and from Genesys's metrics its
    guardrails and an error exit. A call the bot flow ended in the Error category is an error exit
    too, though its exits were not read (one signal, never two)."""
    found = [*_slow(turns), *fault_signals(turns, metrics), *_no_answers(turns, metrics)]
    if metrics_read(metrics):
        found += [*_guardrails(metrics), *_error_exit(metrics)]
    if category == ERROR_CATEGORY and not any(s["kind"] == ERROR_EXIT for s in found):
        found.append(_signal(ERROR_EXIT, None, "the bot flow ended the call in the Error category"))
    return found


def tool_faults(turns: Sequence[Mapping], metrics: Mapping | None = None) -> list[dict]:
    """The one rule for a failed tool call: every call that did not succeed, once, with its reason
    (FAILED, NO_VERDICT, NOTHING or TIMED_OUT), as {tool, turn, reason, latencyMs, calls}; `turn`
    is None when the tool was called more often than once (its calls cannot be told apart by
    name), and `calls` is how often. Genesys's results (when its metrics were read) and the
    turns' calls are two views of the same calls: a turn's call with no result is the same call
    as a Genesys result of the same tool that did not succeed, and counts once, unless the calls
    that came back already account for that result (_spare_faults: one that returned nothing and
    one that failed are two faults). A knowledge search that found no answer is no fault
    (_found_no_answer), and neither is the turn's call it is, shown with no result."""
    made = _calls_made(turns)
    results = metrics.get("toolResults") or [] if metrics_read(metrics) else []
    found = [_fault(result, made) for result in results if _reason(result)]
    quiet = Counter(result.get("tool") for result in results if _found_no_answer(result))
    spare = _spare_faults(turns, results)
    for number, name in _unanswered(turns):
        match = _same_call(found, name) if spare[name] > 0 else None
        if match is not None:
            spare[name] -= 1
        if match is None and quiet[name]:
            quiet[name] -= 1
            continue
        if match is None:
            found.append(
                {"tool": name, "turn": number, "reason": NOTHING, "latencyMs": None, "calls": 1}
            )
            continue
        match["matched"] = True
        if match["reason"] == NO_VERDICT:  # nothing came back: the turn says it better
            match.update(reason=NOTHING, turn=number, calls=1)
    return [{k: v for k, v in f.items() if k != "matched"} for f in found]


def _spare_faults(turns: Sequence[Mapping], results: Sequence[Mapping]) -> Counter:
    """For each tool, how many of Genesys's faulty results for it may be a call a turn shows with
    no result: its faults, less those the calls that came back (with a result on the turn) carry
    beyond Genesys's successes. A call that came back and that Genesys records no success for is
    one of its faults, so a call with no result and no Genesys result of its own returned
    nothing: a fault of its own."""
    answered = Counter(r.get("tool") for turn in turns for r in turn.get("results") or [])
    faults = Counter(r.get("tool") for r in results if _reason(r))
    succeeded = Counter(
        r.get("tool") for r in results if _reason(r) is None and not _found_no_answer(r)
    )
    return Counter(
        {name: n - max(0, answered[name] - succeeded[name]) for name, n in faults.items()}
    )


def _same_call(found: Sequence[dict], name: str) -> dict | None:
    """The Genesys fault of tool `name` a call with no result on its turn is: one with no verdict
    first (nothing came back), else any not taken yet."""
    free = [f for f in found if f["tool"] == name and not f["matched"]]
    return next((f for f in free if f["reason"] == NO_VERDICT), free[0] if free else None)


def _calls_made(turns: Sequence[Mapping]) -> dict[str, list[int]]:
    """Each tool the turns called, with the turns that called it."""
    made: dict[str, list[int]] = {}
    for number, turn in enumerate(turns):
        for call in turn.get("calls") or []:
            made.setdefault(call.get("tool"), []).append(number)
    return made


def _reason(result: Mapping) -> str | None:
    """Why a Genesys tool result is a fault, or None when the call succeeded in time. A result
    with no success flag is a fault for every kind of tool but a knowledge search, where it says
    the search found no answer (KNOWLEDGE_TYPES)."""
    if result.get("timedOut") is True:  # Genesys said so (a reporting turn's Timeout status)
        return TIMED_OUT
    if result.get("success") is False:
        return FAILED
    if (result.get("latencyMs") or 0) >= TOOL_TIMEOUT_MS:
        return TIMED_OUT
    if result.get("success") is True or result.get("type") in KNOWLEDGE_TYPES:
        return None
    return NO_VERDICT


def _found_no_answer(result: Mapping) -> bool:
    """A knowledge search that came back in time with no answer: no fault, and worth a signal."""
    return (
        result.get("type") in KNOWLEDGE_TYPES
        and result.get("success") is None
        and _reason(result) is None
    )


def _no_answers(turns: Sequence[Mapping], metrics: Mapping | None) -> Iterator[dict]:
    """One NO_ANSWER signal for each knowledge search Genesys recorded with no answer, at the
    turn that searched when the turns have the tool called once."""
    made = _calls_made(turns)
    for result in metrics.get("toolResults") or [] if metrics_read(metrics) else []:
        if not _found_no_answer(result):
            continue
        name, calls = result.get("tool"), made.get(result.get("tool"), [])
        took = f"{name} found no answer in {result.get('latencyMs') or 0} ms"
        yield _signal(NO_ANSWER, calls[0] if len(calls) == 1 else None, took)


def _fault(result: Mapping, made: Mapping[str, list[int]]) -> dict:
    name = result.get("tool")
    calls = made.get(name, [])
    return {
        "tool": name,
        "turn": calls[0] if len(calls) == 1 else None,
        "reason": _reason(result),
        # a latency Genesys never gave stays unknown: it is never shown as 0 ms
        "latencyMs": result.get("latencyMs") if is_timed(result.get("latencyMs")) else None,
        "calls": len(calls),
        "matched": False,
    }


def fault_signals(turns: Sequence[Mapping], metrics: Mapping | None = None) -> list[dict]:
    """tool_faults as signals: one TOOL_FAILED each, its detail naming the tool, the reason and
    the time."""
    return [_fault_signal(f) for f in tool_faults(turns, metrics)]


def _fault_signal(fault: Mapping) -> dict:
    return _signal(TOOL_FAILED, fault["turn"], fault_said(fault))


def fault_said(fault: Mapping) -> str:
    """A tool_faults fault in words: the tool, the reason and the time ("Visit lookup failed
    after 900 ms")."""
    name, reason, latency = fault["tool"], fault["reason"], fault["latencyMs"]
    where = (
        f" (one of its {fault['calls']} calls)"
        if fault["calls"] > 1 and fault["turn"] is None
        else ""
    )
    if reason == NOTHING:
        return f"{name} was called and returned nothing"
    verb = {FAILED: "failed", TIMED_OUT: "timed out"}.get(reason, reason)
    took = ", latency not known" if latency is None else f" after {latency} ms"
    return f"{name} {verb}{took}{where}"


def _signal(kind: str, turn: int | None, detail: str) -> dict:
    return {"kind": kind, "turn": turn, "detail": detail}


def _slow(turns: Sequence[Mapping]) -> Iterator[dict]:
    """A SLOW_TURN signal for each caller turn over its limit."""
    for number, turn in enumerate(turns):
        if over_limit(turn):
            limit = slow_limit(turn)
            yield _signal(SLOW_TURN, number, f"{turn['ms'] / 1000:.1f} s, over {limit // 1000} s")


def _unanswered(turns: Sequence[Mapping]) -> Iterator[tuple[int, str]]:
    """(turn, tool) for each call the turns hold no result for."""
    for number, turn in enumerate(turns):
        answered = Counter(result.get("tool") for result in turn.get("results") or [])
        for call in turn.get("calls") or []:
            name = call.get("tool")
            if answered[name]:
                answered[name] -= 1
            else:
                yield number, name


def guardrail_firings(metrics: Mapping, signals: Sequence[Mapping] = ()) -> tuple[int, bool]:
    """The one rule for how often guardrails fired in a call, as (firings, floor). Genesys lists
    each category with the AVA turns it fired on (`count`); a category on a turn is one firing,
    so the firings are the counts' sum. An entry whose count is not a whole number of at least 1
    was still listed, so it fired: it counts as one and `floor` says the sum is at least that.
    Metrics that hold no list of guardrails leave the call's own guardrail signals, each one
    firing at least."""
    listed = metrics.get("guardrails")
    if not isinstance(listed, (list, tuple)):
        kept = sum(1 for s in signals if s.get("kind") == GUARDRAIL)
        return kept, kept > 0
    counts = [_turns_fired(entry) for entry in listed]
    return sum(n or 1 for n in counts), None in counts


def _turns_fired(entry: object) -> int | None:
    """An entry's count of turns when it is a whole number of at least 1, else None."""
    n = entry.get("count") if isinstance(entry, Mapping) else None
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 1 else None


def _guardrails(metrics: Mapping) -> Iterator[dict]:
    for hit in metrics.get("guardrails") or []:
        yield _signal(GUARDRAIL, None, f"{hit.get('category')} ({hit.get('count')} turn(s))")


def _error_exit(metrics: Mapping) -> Iterator[dict]:
    for ending in metrics.get("exits") or []:
        if ending.get("reason") == "Error":
            detail = f"the AVA ended the session with an error ({ending.get('type')})"
            yield _signal(ERROR_EXIT, None, detail)
