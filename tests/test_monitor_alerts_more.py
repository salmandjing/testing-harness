"""A rule reads the one KPI function, so every metric's number is the KPI's own (handle time and
turns for one source, the faults' unread exits), and `tool-failures` counts a tool call by the one
success rule: an answer recorded as a success at 60 s or later is a failure, never both."""

from test_monitor_alerts import STARTED, _calls, _judge, _only, _rule
from test_monitor_voice import _kept
from testing_harness.monitor_analytics import kpis
from testing_harness.monitor_conversations import voice_conversations

LATE = [{"name": "Order status", "status": "Success", "latencyMs": 61_000}]


def _late(n):
    kept = [_kept(f"l{i}", tools=LATE) for i in range(n)]
    return voice_conversations([{**c, "started": STARTED, "ava": "orders"} for c in kept])


def test_a_success_recorded_at_61_s_is_a_tool_failure_for_the_rule_and_the_tile_alike():
    calls = [*_calls(contained=18), *_late(2)]
    told = kpis(calls)["toolSuccess"]
    assert (told["count"], told["of"]) == (18, 20)
    rule = _only(_judge([_rule("tool-failures >= 10")], calls))
    assert (rule["state"], rule["number"], rule["said"]) == (
        "firing",
        10,
        "tool calls failed 10% (2 of 20)",
    )


def test_a_lane_with_chats_judges_every_metric_with_no_pooled_figure():
    chats = voice_conversations(
        [
            {**_kept(f"m{i}"), "channel": "Messaging", "started": STARTED, "ava": "orders"}
            for i in range(3)
        ]
    )
    calls = [*_calls(contained=20), *chats]
    rules = [
        _rule(text, number=n)
        for n, text in enumerate(
            ("calls < 1", "contained < 70", "response > 5", "slow-turns > 5", "faults > 0"), 1
        )
    ]
    told = _judge(rules, calls)
    states = {r["metric"]: (r["state"], r["number"]) for r in told["rules"]}
    assert states["calls"] == ("ok", 23)
    assert states["contained"] == ("ok", 100)
    assert states["slow-turns"][0] == "ok" and states["faults"] == ("ok", 0)
    assert "on a call" in next(r for r in told["rules"] if r["metric"] == "response")["said"]
