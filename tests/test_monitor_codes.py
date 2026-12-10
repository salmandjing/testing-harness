"""Each kept field takes only what it can be: a code from its field's Genesys list, a version
that looks like one, a time that reads as one, a tool name no longer than a name can be. Anything
else is kept as None and counted in the line's `unknownCodes`, both when a call is kept and when a
kept line is read again, so no word, name or number reaches monitor.json through a code. Every
field is tried with a single word, a run of digits and name-like values."""

import copy
import json

import pytest

from test_monitor_calls import LANE, METRICS, _raw_call
from test_monitor_live import _project
from test_monitor_voice import LANE as NUMBER_LANE
from test_monitor_voice import READS, TAKEN, WINDOW
from testing_harness import (
    monitor,
    monitor_analytics,
    monitor_calls,
    monitor_codes,
    monitor_conversations,
    monitor_details,
)

HOSTILE = ("Walrus", "4155550123", "JohnSmith", "Jane Doe", "jane.doe", "Ssn-123-45-6789")


def _base():
    """A real call and its metrics with every code field filled with a value Genesys gives."""
    raw, metrics = _raw_call(), copy.deepcopy(METRICS)
    raw["turns"][1]["end"] = {"type": "Exit", "reason": "TriggeredByFlow"}
    metrics["sessions"]["s-1"]["guardrails"] = [{"category": "Custom", "count": 1}]
    return raw, metrics


# where each code field sits: (call or metrics, the path of keys and indexes to it)
PLACES = {
    "channel": ("call", ("channel",)),
    "botResult": ("call", ("botResult",)),
    "botResultCategory": ("call", ("botResultCategory",)),
    "started": ("call", ("started",)),
    "ended": ("call", ("ended",)),
    "turn.at": ("call", ("turns", 1, "at")),
    "turn.result": ("call", ("turns", 1, "result")),
    "turn.agentVersion": ("call", ("turns", 1, "agentVersion")),
    "turn.end.type": ("call", ("turns", 1, "end", "type")),
    "turn.end.reason": ("call", ("turns", 1, "end", "reason")),
    "tool.type": ("call", ("turns", 1, "tools", 0, "type")),
    "tool.status": ("call", ("turns", 1, "tools", 0, "status")),
    "exit.type": ("metrics", ("sessions", "s-1", "exits", 0, "type")),
    "exit.reason": ("metrics", ("sessions", "s-1", "exits", 0, "reason")),
    "guardrail.category": ("metrics", ("sessions", "s-1", "guardrails", 0, "category")),
}


def _set(field, value):
    """The base call and metrics, the field at `field` set to `value`."""
    raw, metrics = _base()
    where, path = PLACES[field]
    holder = raw if where == "call" else metrics
    for step in path[:-1]:
        holder = holder[step]
    holder[path[-1]] = value
    return raw, metrics


def _kept(raw, metrics):
    (line,) = monitor_calls.call_lines({"calls": [raw]}, metrics, lane=LANE)
    return line


@pytest.mark.parametrize("field", sorted(PLACES))
@pytest.mark.parametrize("value", HOSTILE)
def test_no_word_name_or_number_is_kept_in_any_code_field(field, value):
    line = _kept(*_set(field, value))
    assert value not in json.dumps(line), (field, value)
    assert line["unknownCodes"] == 1, field


def test_every_value_genesys_gives_is_kept_and_counts_nothing():
    line = _kept(*_base())
    assert line["unknownCodes"] == 0
    assert (line["channel"], line["botResult"], line["botResultCategory"]) == (
        "Call",
        "ExitRequestedByBot",
        "BotExit",
    )
    turn = line["turns"][1]
    assert (turn["result"], turn["end"], turn["version"]) == (
        "SuccessCollection",
        {"type": "Exit", "reason": "TriggeredByFlow"},
        "4.0",
    )
    assert line["guardrails"] == [{"category": "Custom", "count": 1}]
    assert line["exits"] == [{"type": "Exit", "reason": "TriggeredByUser", "count": 1}]


def test_a_tool_name_stays_the_one_free_text_but_never_longer_than_a_name_or_two_lines():
    for name, kept in (
        ("Look up delivery", "Look up delivery"),
        ("x" * 256, "x" * 256),
        ("x" * 257, None),
        ("Look up\nJane Doe called about order 12345", None),
    ):
        raw = _raw_call()
        raw["turns"][1]["tools"][0]["name"] = name
        assert _kept(raw, METRICS)["turns"][1]["tools"][0]["name"] == kept


def test_a_number_that_is_no_time_or_no_latency_is_never_kept():
    raw = _raw_call()
    raw["turns"][1]["ms"] = "4155550123"
    raw["turns"][1]["tools"][0]["latencyMs"] = "order 12345 for Jane Doe"
    turn = _kept(raw, METRICS)["turns"][1]
    assert (turn["ms"], turn["tools"][0]["latencyMs"]) == (None, None)


def _line_kept_before_the_rule():
    """A line someone edited: words and numbers in its codes."""
    line = _kept(_raw_call(), METRICS)
    turn = {
        **line["turns"][1],
        "at": "I want to cancel my order",
        "result": "JohnSmith",
        "version": "4155550123",
        "end": {"type": "Exit", "reason": "Ssn-123-45-6789"},
        "tools": [{"name": "Order", "type": "Walrus", "status": "order 12345 for Jane Doe"}],
    }
    return {
        **line,
        "channel": "4155550123",
        "botResult": "JohnSmith",
        "botResultCategory": "my card is 4111 1111 1111 1111",
        "versions": ["4155550123"],
        "exits": [{"type": "Exit", "reason": "caller said goodbye", "count": 1}],
        "guardrails": [{"category": "PII leak: 555-12-3456", "count": 1}],
        "turns": [line["turns"][0], turn],
    }


SECRETS = (
    "4155550123",
    "JohnSmith",
    "4111 1111",
    "cancel my order",
    "Ssn-123",
    "Jane Doe",
    "Walrus",
    "goodbye",
    "555-12-3456",
)


def test_a_line_kept_before_the_rule_is_cleaned_when_read_and_its_codes_counted():
    old = _line_kept_before_the_rule()
    (conversation,) = monitor_conversations.voice_conversations([old])
    row = monitor_details.live_call(conversation, True, "us-east-1")
    held = monitor_analytics.analytics([conversation], "2026-12-05T06:00:00Z", {})
    said = json.dumps({"row": row, "analytics": held, "conversation": conversation})
    for secret in SECRETS:
        assert secret not in said, secret
    # its channel, bot result and category, its version, its exit's reason and its guardrail's
    # category, and the turn's time, result, version, end reason, tool type and tool status
    assert conversation["unknownCodes"] == 12


def test_a_snapshot_counts_the_codes_its_kept_calls_did_not_keep():
    lines = [{**_line_kept_before_the_rule(), "ava": "orders"}, {**_kept(_raw_call(), METRICS)}]
    lines[1] = {**lines[1], "sessionId": "s-2", "ava": "orders", "unknownCodes": 2}
    snap = monitor.snapshot_live(
        _project(),
        NUMBER_LANE,
        lines,
        taken_at=TAKEN.isoformat(),
        reads=READS,
        window=WINDOW,
    )
    assert snap["window"]["unknownCodes"] == 14  # 12 refused when read, 2 when kept
    text = json.dumps(snap)
    for secret in SECRETS:
        assert secret not in text, secret


def test_the_lists_hold_every_value_the_real_calls_use():
    assert {"ExitRequestedByBot", "ExitRequestedByUser", "DisconnectRequestedByUser"} <= (
        monitor_codes.BOT_RESULTS
    )
    assert {"TriggeredByFlow", "AgentRequestedByUser"} <= monitor_codes.END_REASONS
    assert {"Escalation", "TriggeredByUser"} <= monitor_codes.EXIT_REASONS
    assert monitor_codes.version("12") == "12" and monitor_codes.version(7) == "7"
    assert monitor_codes.version("415.555.0123") is None
    assert monitor_codes.time("20261204") is None
