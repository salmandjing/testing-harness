"""The calls the Monitor keeps beside the project: one line a finished call, numbers and ids only,
past Genesys's 10 days."""

import json
from datetime import UTC, datetime

import pytest

from testing_harness import monitor_calls
from testing_harness.monitor_lane import aware
from testing_harness.monitor_live import NumberLane

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
LANE = NumberLane(
    kind="test-line",
    org="test",
    since="2026-11-19T04:17:16+00:00",
    flows=("flow-line",),
    agents={"8b199781-58db-57e8-aeb7-6e5d579dd2a1": "deliveries"},
)


def _raw_call(session="s-1", conversation="c-1", ended="2026-11-25T10:01:30.000Z"):
    return {
        "sessionId": session,
        "conversationId": conversation,
        "channel": "Call",
        "botResult": "ExitRequestedByBot",
        "botResultCategory": "BotExit",
        "started": "2026-11-25T10:00:00.000Z",
        "ended": ended,
        "turnsComplete": True,
        "turns": [
            {
                "at": "2026-11-25T10:00:01.000Z",
                "ms": 2200,
                "callerSpoke": False,
                "result": None,
                "actionType": "CallAgenticVirtualAgentAction",
                "agentId": "8b199781-58db-57e8-aeb7-6e5d579dd2a1",
                "agentVersion": "4.0",
                "tools": [],
                "guardrails": 0,
                "end": None,
            },
            {
                "at": "2026-11-25T10:00:20.000Z",
                "ms": 1330,
                "callerSpoke": True,
                "result": "SuccessCollection",
                "actionType": "CallAgenticVirtualAgentAction",
                "agentId": "8b199781-58db-57e8-aeb7-6e5d579dd2a1",
                "agentVersion": "4.0",
                "tools": [
                    {
                        "name": "Order status",
                        "type": "DataAction",
                        "status": "Success",
                        "latencyMs": 68,
                    }
                ],
                "guardrails": 0,
                "end": None,
            },
        ],
    }


METRICS = {
    "sessions": {
        "s-1": {
            "turns": 2,
            "exits": [{"type": "Exit", "reason": "TriggeredByUser", "count": 1}],
            "guardrails": [],
        }
    }
}


def test_a_finished_voice_call_becomes_one_kept_line():
    lines = monitor_calls.call_lines({"calls": [_raw_call()]}, METRICS, lane=LANE)
    assert lines == [
        {
            "sessionId": "s-1",
            "conversationId": "c-1",
            "lane": "test-line",
            "org": "test",
            "started": "2026-11-25T10:00:00.000Z",
            "ended": "2026-11-25T10:01:30.000Z",
            "ava": "deliveries",
            "versions": ["4.0"],
            "channel": "Call",
            "botResult": "ExitRequestedByBot",
            "botResultCategory": "BotExit",
            "metricsRead": True,
            "turnsComplete": True,
            "exits": [{"type": "Exit", "reason": "TriggeredByUser", "count": 1}],
            "guardrails": [],
            "turns": [
                {
                    "at": "2026-11-25T10:00:01.000Z",
                    "ms": 2200,
                    "caller": False,
                    "navigator": False,
                    "result": None,
                    "end": None,
                    "guardrails": 0,
                    "ava": "deliveries",
                    "version": "4.0",
                    "tools": [],
                },
                {
                    "at": "2026-11-25T10:00:20.000Z",
                    "ms": 1330,
                    "caller": True,
                    "navigator": False,
                    "result": "SuccessCollection",
                    "end": None,
                    "guardrails": 0,
                    "ava": "deliveries",
                    "version": "4.0",
                    "tools": [
                        {
                            "name": "Order status",
                            "type": "DataAction",
                            "status": "Success",
                            "latencyMs": 68,
                        }
                    ],
                },
            ],
            "unknownCodes": 0,  # every code was on its field's list (monitor_codes)
        }
    ]


def test_a_text_session_and_a_call_not_yet_finished_are_not_kept():
    raw = {"calls": [_raw_call(conversation=None), _raw_call(session="s-2", ended=None)]}
    assert monitor_calls.call_lines(raw, METRICS, lane=LANE) == []


def test_merging_keeps_one_line_a_call_and_completes_one_read_before_its_metrics():
    first = monitor_calls.call_lines({"calls": [_raw_call()]}, {"sessions": {}}, lane=LANE)
    again = monitor_calls.call_lines({"calls": [_raw_call(), _raw_call()]}, METRICS, lane=LANE)
    kept, added = monitor_calls.merged(first, again)
    assert len(kept) == 1 and added == 0 and kept[0]["metricsRead"] is True


def test_a_call_kept_with_part_of_its_turns_takes_a_later_whole_read():
    partial = {**_raw_call(), "turnsComplete": False}
    whole = {**_raw_call(), "turnsComplete": True}
    first = monitor_calls.call_lines({"calls": [partial]}, METRICS, lane=LANE)
    again = monitor_calls.call_lines({"calls": [whole]}, METRICS, lane=LANE)
    kept, _ = monitor_calls.merged(first, again)
    assert kept[0]["turnsComplete"] is True
    back, _ = monitor_calls.merged(again, first)  # a later partial read never replaces a whole one
    assert back[0]["turnsComplete"] is True


def test_the_first_read_starts_at_the_lane_and_a_later_one_just_before_the_last():
    first = monitor_calls.read_window(LANE.since, None, NOW)
    assert first == {
        "from": "2026-11-19T04:17:16+00:00",
        "to": "2026-11-26T12:00:00+00:00",
        "gap": None,
    }
    later = monitor_calls.read_window(LANE.since, "2026-11-26T11:00:00+00:00", NOW)
    assert later["from"] == "2026-11-26T10:00:00+00:00" and later["gap"] is None


def test_a_read_reaching_back_past_ten_days_names_the_gap():
    window = monitor_calls.read_window("2026-11-01T00:00:00+00:00", None, NOW)
    assert window["gap"] == {"from": "2026-11-01T00:00:00+00:00", "to": "2026-11-16T12:00:00+00:00"}
    assert window["from"] == "2026-11-16T12:00:00+00:00"


def test_write_then_read_gives_the_same_lines_and_no_temp_file(tmp_path):
    lines = monitor_calls.call_lines({"calls": [_raw_call()]}, METRICS, lane=LANE)
    monitor_calls.write(tmp_path, lines)
    assert monitor_calls.read(tmp_path) == lines
    held = tmp_path / ".state"
    assert [p.name for p in held.iterdir()] == ["monitor-calls.jsonl"]


def test_a_broken_line_stops_the_read_and_names_it(tmp_path):
    (tmp_path / ".state").mkdir()
    (tmp_path / ".state" / "monitor-calls.jsonl").write_text('{"sessionId": "s-1"}\nnot json\n')
    with pytest.raises(ValueError, match="line 2"):
        monitor_calls.read(tmp_path)


def test_no_word_or_number_from_the_caller_can_be_kept():
    raw = _raw_call()
    raw["ani"], raw["dnis"] = "+15551110001", "+15552220002"
    raw["turns"][1]["userInput"] = "zebra marmalade"
    raw["turns"][1]["botPrompts"] = ["quokka sandwich"]
    raw["turns"][1]["tools"][0]["errorText"] = "walrus tractor"
    kept = json.dumps(monitor_calls.call_lines({"calls": [raw]}, METRICS, lane=LANE))
    for key in ("userInput", "botPrompts", "errorText", "ani", "dnis"):
        assert key not in kept
    for value in ("+1555", "zebra", "quokka", "walrus"):
        assert value not in kept


def test_no_free_text_can_enter_through_a_calls_codes():
    """The codes kept are Genesys's own; words in their place, a single word, a run of digits or
    a name, a nested object, or an end with more than its two codes keep nothing
    (monitor_codes)."""
    raw = _raw_call()
    raw["channel"] = "zebra marmalade please"
    raw["botResult"] = {"words": "quokka sandwich"}
    raw["botResultCategory"] = "Zebra"
    first, second = raw["turns"]
    first["result"] = "I want walrus tractor"
    first["end"] = {"type": {"text": "zebra"}, "reason": "llama blanket", "words": "quokka"}
    first["guardrails"] = ["walrus"]
    first["agentVersion"] = "zebra 1"
    second["end"] = {"type": "Exit", "reason": "TriggeredByFlow", "transcript": "walrus"}
    second["tools"][0]["type"] = "quokka list"
    second["tools"][0]["status"] = "JohnSmith"
    second["result"] = "4155550123"
    second["agentId"] = {"zebra": "8b199781-58db-57e8-aeb7-6e5d579dd2a1"}
    (line,) = monitor_calls.call_lines({"calls": [raw]}, METRICS, lane=LANE)
    kept = json.dumps(line)
    for value in ("zebra", "Zebra", "quokka", "walrus", "llama", "transcript", "words", "text"):
        assert value not in kept, value
    assert "JohnSmith" not in kept and "4155550123" not in kept
    assert line["channel"] is None and line["botResult"] is None
    a, b = line["turns"]
    assert (a["result"], a["end"], a["guardrails"], a["version"]) == (
        None,
        {"type": None, "reason": None},
        None,
        None,
    )
    assert b["end"] == {"type": "Exit", "reason": "TriggeredByFlow"} and b["ava"] is None
    assert b["tools"][0]["type"] is None


def test_each_turn_names_the_projects_ava_it_reached_and_none_for_another():
    raw = _raw_call()
    nav = {**raw["turns"][0], "agentId": "navigator-agent", "agentVersion": "2.0"}
    raw["turns"].insert(0, nav)
    (line,) = monitor_calls.call_lines({"calls": [raw]}, METRICS, lane=LANE)
    assert [(t["ava"], t["version"]) for t in line["turns"]] == [
        (None, "2.0"),
        ("deliveries", "4.0"),
        ("deliveries", "4.0"),
    ]


def _before_codes(line):
    """A line that kept no codes: no channel, bot result or turn codes."""
    turns = [
        {k: t[k] for k in ("at", "ms", "caller", "navigator")}
        | {"tools": [{k: x[k] for k in ("name", "status", "latencyMs")} for x in t["tools"]]}
        for t in line["turns"]
    ]
    return {k: v for k, v in line.items() if k not in ("channel", "botResult")} | {"turns": turns}


def test_a_reread_that_adds_the_codes_to_a_line_kept_before_them_replaces_it():
    (line,) = monitor_calls.call_lines({"calls": [_raw_call()]}, METRICS, lane=LANE)
    kept, added = monitor_calls.merged([_before_codes(line)], [line])
    assert added == 0 and kept == [line]


def test_a_reread_that_loses_a_code_the_kept_line_holds_does_not_replace_it():
    (line,) = monitor_calls.call_lines({"calls": [_raw_call()]}, METRICS, lane=LANE)
    for lost in ("channel", "botResult"):
        kept, _ = monitor_calls.merged([line], [{**line, lost: None}])
        assert kept == [line], lost
    kept, _ = monitor_calls.merged([line], [_before_codes(line)])
    assert kept == [line]


def test_versions_come_only_from_the_projects_agents_and_sort_numerically():
    raw = _raw_call()
    raw["turns"][0]["agentVersion"] = "10.0"
    raw["turns"][1]["agentVersion"] = "9.0"
    nav = {**raw["turns"][0], "agentId": "navigator-agent", "agentVersion": "99.0"}
    raw["turns"].append(nav)
    (line,) = monitor_calls.call_lines({"calls": [raw]}, METRICS, lane=LANE)
    assert line["versions"] == ["9.0", "10.0"]


def test_a_repeat_with_nothing_kept_counts_one_new_call():
    line = monitor_calls.call_lines({"calls": [_raw_call()]}, METRICS, lane=LANE)[0]
    kept, added = monitor_calls.merged([], [line, line])
    assert len(kept) == 1 and added == 1


@pytest.mark.parametrize("text", ["[1]", '{"no": "session"}', '"s"'])
def test_a_line_that_is_not_a_kept_call_stops_the_read(tmp_path, text):
    (tmp_path / ".state").mkdir()
    (tmp_path / ".state" / "monitor-calls.jsonl").write_text(text + "\n")
    with pytest.raises(ValueError, match="line 1"):
        monitor_calls.read(tmp_path)


def test_a_time_that_is_no_date_stops_the_window():
    with pytest.raises(ValueError, match="last read"):
        monitor_calls.read_window(LANE.since, "garbage", NOW)
    with pytest.raises(ValueError, match="start"):
        monitor_calls.read_window("garbage", None, NOW)


def test_a_naive_now_is_read_as_utc():
    window = monitor_calls.read_window(LANE.since, None, datetime(2026, 11, 26, 12, 0))
    assert window["to"] == "2026-11-26T12:00:00+00:00"


def test_a_last_read_ahead_of_now_never_puts_the_window_past_now():
    window = monitor_calls.read_window(LANE.since, "2026-11-26T15:00:00+00:00", NOW)
    assert window["to"] == "2026-11-26T12:00:00+00:00"
    assert aware(window["from"]) <= NOW


def test_a_last_read_older_than_ten_days_names_the_gap_from_it():
    window = monitor_calls.read_window(
        "2026-11-01T00:00:00+00:00", "2026-11-10T00:00:00+00:00", NOW
    )
    assert window["gap"] == {"from": "2026-11-10T00:00:00+00:00", "to": "2026-11-16T12:00:00+00:00"}


def test_a_last_read_before_the_lane_starts_reads_from_the_lane():
    window = monitor_calls.read_window(LANE.since, "2026-11-01T00:00:00+00:00", NOW)
    assert window["from"] == "2026-11-19T04:17:16+00:00" and window["gap"] is None


ESCALATED = [{"type": "Exit", "reason": "Escalation", "count": 1}]


def test_a_later_read_that_found_the_calls_ending_replaces_the_first():
    early = {**_raw_call(), "turns": _raw_call()["turns"][:1]}
    first = monitor_calls.call_lines(
        {"calls": [early]},
        {"sessions": {"s-1": {"turns": 1, "exits": [], "guardrails": []}}},
        lane=LANE,
    )
    again = monitor_calls.call_lines(
        {"calls": [_raw_call()]},
        {"sessions": {"s-1": {"turns": 2, "exits": ESCALATED, "guardrails": []}}},
        lane=LANE,
    )
    kept, added = monitor_calls.merged(first, again)
    assert added == 0 and kept[0]["exits"] == ESCALATED and len(kept[0]["turns"]) == 2
    back, _ = monitor_calls.merged(again, first)  # a later read holding less never replaces
    assert back[0]["exits"] == ESCALATED and len(back[0]["turns"]) == 2


def _line(session, started, *, metrics=True, whole=True):
    call = {**_raw_call(session, "c-" + session), "started": started, "turnsComplete": whole}
    sessions = {session: METRICS["sessions"]["s-1"]} if metrics else {}
    (line,) = monitor_calls.call_lines({"calls": [call]}, {"sessions": sessions}, lane=LANE)
    return line


def test_a_recent_call_not_read_whole_is_read_again_apart_never_pulling_the_flows_back():
    """The calls to read again are read in a span of their own after the flows were read from
    their points to now; the flows' windows stay where they are."""
    kept = [
        _line("done", "2026-11-26T01:00:00.000Z"),
        _line("no-metrics", "2026-11-26T02:00:00.000Z", metrics=False),
        _line("in-part", "2026-11-26T03:00:00.000Z", whole=False),
        _line("too-old", "2026-11-24T02:00:00.000Z", metrics=False),
        {**_line("elsewhere", "2026-11-26T00:30:00.000Z", metrics=False), "lane": "production"},
    ]
    redo = monitor_calls.redo_calls(kept, LANE, NOW)
    assert [c["sessionId"] for c in redo] == ["no-metrics", "in-part"]
    state = {"to": "2026-11-26T11:00:00+00:00", "read": NOW.isoformat(), "gaps": []}
    window, flows = monitor_calls.windows(LANE, state, NOW, redo=redo)
    assert flows["flow-line"]["from"] == "2026-11-26T11:00:00+00:00"
    # one span a round: from the earliest to just after the last that started within the hour
    # ended (these lines' ends, from another day, are before their starts: read as the start)
    assert window["redo"] == {
        "from": "2026-11-26T02:00:00+00:00",
        "to": "2026-11-26T02:00:01+00:00",
    }
    assert window["from"] == "2026-11-26T02:00:00+00:00" and window["gap"] is None
    assert monitor_calls.redo_calls(kept[:1], LANE, NOW) == []
    assert monitor_calls.windows(LANE, state, NOW)[0]["redo"] is None


def test_a_call_another_ava_answered_on_a_shared_flow_is_not_kept_and_is_counted():
    raw = _raw_call()
    other = {**raw, "sessionId": "s-other", "conversationId": "c-other"}
    other["turns"] = [{**t, "agentId": "another-ava"} for t in raw["turns"]]

    lines = monitor_calls.call_lines({"calls": [raw, other]}, METRICS, lane=LANE)

    assert [line["sessionId"] for line in lines] == [raw["sessionId"]]
    assert monitor_calls.left_to_others({"calls": [raw, other]}, LANE) == 1


def test_a_call_no_ava_answered_is_still_kept():
    raw = _raw_call()
    alone = {**raw, "turns": [{**t, "agentId": None} for t in raw["turns"]]}

    assert len(monitor_calls.call_lines({"calls": [alone]}, METRICS, lane=LANE)) == 1
    assert monitor_calls.left_to_others({"calls": [alone]}, LANE) == 0
