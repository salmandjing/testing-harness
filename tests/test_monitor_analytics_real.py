"""The analytics on real calls: 23 calls of a test lane (a capture, anonymized: ids replaced, no
words by construction): 4 on 27 November, 10 on 3 December, 9 on 4 December. Every KPI of the
window of every kept call is checked against a recount of the raw read written here in plain
Python, with no function of the Monitor in it, so a rule that drifts shows as a number that
disagrees."""

import json
import statistics
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from test_monitor_voice import LANE
from testing_harness import (
    monitor_analytics,
    monitor_calls,
    monitor_conversations,
    monitor_status,
)

REAL = Path(__file__).parent / "fixtures" / "monitor" / "test-line-calls-23.json"
ENDINGS = (
    "finished",
    "hungUpBefore",
    "hungUpAfter",
    "hungUpPartial",
    "silent",
    "other",
    "transferred",
    "errors",
)


def _read():
    """The raw read, its calls as the Monitor keeps them, and the analytics as of the read's end."""
    data = json.loads(REAL.read_text())
    (agent,) = {t["agentId"] for c in data["calls"]["calls"] for t in c["turns"]}
    lane = replace(LANE, flows=(data["calls"]["botFlowId"],), agents={agent: "orders"})
    kept = monitor_calls.call_lines(data["calls"], data["metrics"], lane=lane)
    convs = monitor_conversations.voice_conversations(kept)
    return data, convs, monitor_analytics.analytics(convs, data["window"]["until"], {})


def _ended(call, held):
    """How a raw call ended, from Genesys's own codes: its bot result category, the session's
    exits in the AVA aggregates (None when the aggregates hold no such session), its bot result
    and whether the caller spoke."""
    reasons = {e["reason"] for e in held["exits"]} if held else set()
    if call["botResultCategory"] == "Error":
        return "errors"
    if held is None:
        return "unread"
    if "Error" in reasons:
        return "errors"
    if "Escalation" in reasons:
        return "transferred"
    if call["botResult"] == "DisconnectSessionExpired":
        return "silent"
    if call["botResultCategory"] == "UserDisconnect":
        if any(t["callerSpoke"] for t in call["turns"]):
            return "hungUpAfter"
        return "hungUpBefore" if call["turnsComplete"] else "hungUpPartial"
    return "finished" if call["botResultCategory"] == "BotExit" else "other"


def _ms(call):
    start, end = (datetime.fromisoformat(call[k]) for k in ("started", "ended"))
    return (end - start) // timedelta(milliseconds=1)


def _recount(data):
    """The window of every kept call, recounted from the raw read."""
    calls = data["calls"]["calls"]
    sessions = data["metrics"]["sessions"]
    ended = Counter(_ended(c, sessions.get(c["sessionId"])) for c in calls)
    tools = [x for c in calls for t in c["turns"] for x in t["tools"]]
    # a fault: a tool call that did not succeed, or a call that ended in error
    broke = [
        c
        for c in calls
        if _ended(c, sessions.get(c["sessionId"])) == "errors"
        or any(x["status"] != "Success" for t in c["turns"] for x in t["tools"])
    ]
    return {
        "calls": len(calls),
        "read": len(calls) - ended["unread"],
        "ended": ended,
        "silentCallers": sum(1 for c in calls if not any(t["callerSpoke"] for t in c["turns"])),
        "handleMs": statistics.median(_ms(c) for c in calls),
        "turns": statistics.median(sum(t["callerSpoke"] for t in c["turns"]) for c in calls),
        "tools": (sum(1 for x in tools if x["status"] == "Success"), len(tools)),
        "faults": len(broke),
    }


def test_every_kpi_of_every_kept_call_agrees_with_a_plain_recount_of_the_real_read():
    data, _, out = _read()
    want = _recount(data)
    every = out["windows"][2]["kpis"]
    assert every["calls"] == want["calls"] == 23
    assert (every["read"], every["unread"]) == (want["read"], want["ended"]["unread"])
    for key in ENDINGS:
        assert (every[key]["count"], every[key]["of"]) == (want["ended"][key], want["read"]), key
    held = want["read"] - want["ended"]["transferred"] - want["ended"]["errors"]
    assert every["contained"]["count"] == held
    # every real call is a voice call: each median speaks for the calls, nothing beside it
    assert every["handle"] == {
        "source": "voice",
        "medianMs": want["handleMs"],
        "n": 23,
        "others": [],
    }
    assert every["turns"] == {"source": "voice", "median": want["turns"], "n": 23, "others": []}
    assert (every["toolSuccess"]["count"], every["toolSuccess"]["of"]) == want["tools"]
    assert (every["faults"]["count"], every["faults"]["of"]) == (want["faults"], 23)


def test_the_real_reads_every_kept_call_says_most_callers_hung_up_in_the_greeting():
    data, _, out = _read()
    want = _recount(data)
    every = out["windows"][2]
    assert (every["from"], every["to"]) == (
        "2026-11-27T19:22:43.871000+00:00",
        data["window"]["until"],
    )
    kpis = every["kpis"]
    assert want["silentCallers"] == 19  # no caller turn: each hung up in the greeting
    assert dict(want["ended"]) == {
        "hungUpBefore": 19,
        "hungUpAfter": 1,
        "finished": 2,
        "transferred": 1,
    }
    assert [
        kpis[k]["said"] for k in ("hungUpBefore", "hungUpAfter", "finished", "transferred")
    ] == [
        "83% (19 of 23)",
        "4% (1 of 23)",
        "9% (2 of 23)",
        "4% (1 of 23)",
    ]
    assert kpis["contained"]["said"] == "96% (22 of 23)"
    assert kpis["handle"] == {"source": "voice", "medianMs": 6361, "n": 23, "others": []}
    assert kpis["turns"] == {"source": "voice", "median": 0, "n": 23, "others": []}
    assert want["tools"] == (1, 1) and kpis["toolSuccess"]["said"] == "1 of 1"  # the one tool call
    assert kpis["faults"]["said"] == "0% (0 of 23)"


def test_the_kpis_contained_agrees_with_the_contained_reading_on_the_real_calls():
    _, convs, out = _read()
    reading = monitor_status.contained(convs)
    every = out["windows"][2]["kpis"]["contained"]
    assert (every["count"], every["of"]) == (reading["count"], reading["of"]) == (22, 23)


def test_the_real_calls_by_window_day_version_and_turn_time():
    data, _, out = _read()
    day, week, _ = out["windows"]
    assert (day["kpis"]["calls"], day["previous"]["kpis"]["calls"]) == (9, 10)
    assert (week["kpis"]["calls"], week["previous"]["kpis"]["calls"]) == (19, 4)
    assert all(change is None for change in day["changes"].values())  # under 20 calls each
    by_day = Counter(c["started"][:10] for c in data["calls"]["calls"])
    assert [(d["day"], d["calls"]) for d in out["byDay"]] == sorted(by_day.items())
    # the first kept day (27 November) can show no version as new: the calls before it were not
    # kept; 1.0 answered every later day too, so no day has a new version
    assert [d["newVersions"] for d in out["byDay"]] == [[], [], []]
    (version,) = out["byVersion"]
    assert (version["version"], version["kpis"]["calls"]) == ("1.0", 23)
    caller_turns = sum(t["callerSpoke"] for c in data["calls"]["calls"] for t in c["turns"])
    assert version["response"]["turns"] == out["turnTimes"]["n"] == caller_turns == 8
    assert (version["response"]["basis"], version["response"]["p90Ms"]) == ("slowest", None)
    assert out["byAva"] == [] and out["undated"] == 0
    assert out["whyNot"]["details"] == [
        {"detail": "hung up before speaking", "count": 19},
        {"detail": "hung up after speaking", "count": 1},
        {"detail": "transferred", "count": 1},
    ]
