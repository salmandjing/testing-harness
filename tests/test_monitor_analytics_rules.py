"""The analytics' rules: every number speaks for one source, one attribution and one set of
calls, and says what it was not told."""

from datetime import UTC, datetime, timedelta

from test_monitor_analytics import TAKEN, _analytics, _answered, _convs, _line, _timed
from testing_harness import evidence
from testing_harness.monitor_analytics import analytics, kpis
from testing_harness.monitor_conversations import ending, ending_detail


def test_handle_time_and_caller_turns_speak_for_one_source_never_a_chat_pooled_with_calls():
    calls = [_line(session=f"v{i}", seconds=10) for i in range(3)]
    chats = [{**_line(session=f"m{i}", seconds=3600), "channel": "Messaging"} for i in range(4)]
    out = kpis(_convs(*calls, *chats))
    assert out["handle"] == {
        "source": "voice",
        "medianMs": 10_000,
        "n": 3,
        "others": [{"source": "chat", "medianMs": 3_600_000, "n": 4}],
    }
    assert out["turns"] == {
        "source": "voice",
        "median": 1,
        "n": 3,
        "others": [{"source": "chat", "median": 1, "n": 4}],
    }


def test_with_chats_alone_handle_time_speaks_for_the_chats_and_with_none_for_nothing():
    chats = [{**_line(session=f"m{i}", seconds=60), "channel": "Messaging"} for i in range(2)]
    out = kpis(_convs(*chats))
    assert (out["handle"]["source"], out["handle"]["n"], out["handle"]["others"]) == ("chat", 2, [])
    assert kpis([])["handle"] == {"source": None, "medianMs": None, "n": 0, "others": []}
    assert kpis([])["turns"] == {"source": None, "median": None, "n": 0, "others": []}


def test_a_hang_up_whose_turns_were_not_all_read_is_never_said_to_be_before_speaking():
    partial = {**_line("before", "p"), "turnsComplete": False}
    (call,) = _convs(partial)
    assert (ending(call), ending_detail(call)) == ("hung up", "hung up, turns not all read")
    spoke = {**_line("after", "q"), "turnsComplete": False}  # a caller turn was seen: spoke
    assert ending_detail(_convs(spoke)[0]) == "hung up after speaking"
    out = kpis(_convs(partial, _line("before", "b")))
    assert out["hungUpPartial"]["said"] == out["hungUpBefore"]["said"] == "1 of 2"
    assert out["contained"]["said"] == "2 of 2"  # still a hang-up, inside Contained
    told = analytics(_convs(partial), TAKEN.isoformat(), {})
    assert told["byDay"][0]["hungUpPartial"] == 1
    assert told["whyNot"]["details"] == [{"detail": "hung up, turns not all read", "count": 1}]


def test_went_silent_is_counted_only_over_calls_that_kept_a_bot_result_or_a_category():
    kept = [_line("silent", "s"), _line("finished", "f")]  # both kept their bot result
    # kept with neither Genesys's bot result nor its category (one off its list is kept as none):
    # either tells an expired session
    old = [_line("other", f"o{i}", botResultCategory=None) for i in range(3)]
    out = kpis(_convs(*kept, *old))["silent"]
    assert out == {
        "count": 1,
        "of": 2,
        "rate": None,
        "said": "1 of 2, not recorded for 3",
        "notRecorded": 3,
    }
    none = kpis(_convs(*old))["silent"]
    assert (none["of"], none["notRecorded"], none["said"]) == (0, 3, "not recorded for 3")
    every = kpis(_convs(*kept))["silent"]
    assert (every["said"], every["notRecorded"]) == ("1 of 2", 0)
    day = analytics(_convs(*kept, *old), TAKEN.isoformat(), {})["byDay"][0]
    assert (day["silent"], day["silentNotRecorded"]) == (1, 3)


def test_no_version_is_new_on_the_first_kept_day_the_data_cannot_show_it():
    first_day = datetime(2026, 12, 3, 10, tzinfo=UTC)
    out = _analytics(
        _answered(_line(session="a", at=first_day), "4.0"),
        _answered(_line(session="b", at=first_day + timedelta(days=1)), "4.0"),
        _answered(_line(session="c", at=first_day + timedelta(days=1)), "5.0"),
    )
    first, second = out["byDay"]
    four, five = {"ava": "orders", "version": "4.0"}, {"ava": "orders", "version": "5.0"}
    assert (first["versions"], first["newVersions"]) == ([four], [])
    assert (second["versions"], second["newVersions"]) == ([four, five], [five])


def _turn(ava, version, at="2026-12-05T10:00:00Z"):
    return {"at": at, "ms": 900, "caller": True, "navigator": False, "ava": ava, "version": version}


def test_a_call_counts_for_every_ava_and_version_that_answered_a_turn_in_it():
    """A call reaching orders 1.0 then billing 2.0, and a billing-only call."""
    both = {**_line(session="t1"), "turns": [_turn("orders", "1.0"), _turn("billing", "2.0")]}
    one = {**_line(session="t2"), "ava": "billing", "turns": [_turn("billing", "2.0")]}
    out = _analytics(both, one)
    assert [(r["ava"], r["kpis"]["calls"]) for r in out["byAva"]] == [("billing", 2), ("orders", 1)]
    assert [(r["ava"], r["version"], r["kpis"]["calls"]) for r in out["byVersion"]] == [
        ("billing", "2.0", 2),
        ("orders", "1.0", 1),
    ]
    assert out["windows"][2]["kpis"]["calls"] == 2
    assert (out["severalAvas"], out["severalVersions"]) == (1, 1)


def test_a_turn_of_an_ava_with_no_version_counts_in_its_avas_unversioned_row_only_alone():
    mixed = {**_line(session="m"), "turns": [_turn("orders", None), _turn("orders", "1.0")]}
    bare = {**_line(session="b"), "turns": [_turn("orders", None)]}
    rows = _analytics(mixed, bare)["byVersion"]
    assert [(r["version"], r["kpis"]["calls"]) for r in rows] == [("1.0", 1), (None, 1)]


def test_the_faults_kpi_carries_the_calls_whose_exits_or_metrics_were_not_read():
    """Three calls whose exits were not read never read "0 of 3", as if none had an error
    exit."""
    out = kpis(_convs(*[_line("unread", f"n{i}") for i in range(3)]))["faults"]
    assert out == {
        "count": 0,
        "of": 3,
        "rate": None,
        "said": "0 of 3, error exits not read for 3",
        "exitsUnread": 3,
        "unread": 0,
    }
    read = kpis(_convs(_line(session="a")))["faults"]
    assert (read["said"], read["exitsUnread"], read["unread"]) == ("0 of 1", 0, 0)


def test_an_undated_or_future_call_is_left_out_of_every_table_and_counted_in_undated():
    """A call with no start, and one after the snapshot, are left out of the windows and of
    whyNot, byVersion and turnTimes alike."""
    undated = {**_line("transferred", "u"), "started": None}
    future = _line("transferred", "f", at=TAKEN + timedelta(hours=1))
    out = _analytics(_line(session="d"), undated, future)
    assert out["undated"] == 2
    assert out["windows"][2]["kpis"]["calls"] == 1
    assert (out["whyNot"]["read"], out["whyNot"]["details"]) == (1, [])
    assert [r["kpis"]["calls"] for r in out["byVersion"]] == [1]
    assert out["turnTimes"]["n"] == 1
    assert sum(d["calls"] for d in out["byDay"]) == 1


def test_a_tool_call_genesys_calls_a_success_at_61_s_is_a_fault_and_never_a_success():
    """Never a success in toolSuccess and a timed-out fault in faults at once."""
    late = [{"name": "Lookup", "type": "DataAction", "status": "Success", "latencyMs": 61_000}]
    out = kpis(_convs(_line(session="s", tools=late)))
    assert (out["toolSuccess"]["said"], out["faults"]["said"]) == ("0 of 1", "1 of 1")
    assert not evidence.tool_succeeded({"success": True, "latencyMs": 61_000})
    assert not evidence.tool_succeeded({"success": True, "timedOut": True, "latencyMs": 50})
    assert evidence.tool_succeeded({"success": True, "latencyMs": 59_999})


def test_a_turn_on_its_limit_sits_in_the_bucket_that_ends_there_and_one_over_it_after():
    """A 3000 ms turn, on time, never sits in the bucket that starts at 3000."""
    times = _analytics(
        _timed(
            "a",
            (0, False),
            (3000, False),
            (3001, False),
            (6000, True),
            (6001, True),
            (10_000, False),
            (10_001, False),
        )
    )["turnTimes"]
    buckets = {(b["fromMs"], b["toMs"]): b for b in times["buckets"]}
    assert buckets[(0, 500)]["noTool"] == 1
    assert buckets[(2500, 3000)]["noTool"] == 1 and buckets[(3000, 3500)]["noTool"] == 1
    assert buckets[(5500, 6000)]["withTool"] == 1 and buckets[(6000, 6500)]["withTool"] == 1
    assert buckets[(9500, 10_000)]["noTool"] == 1 and buckets[(10_000, None)]["noTool"] == 1
    assert times["over"]["said"] == "4 of 7"  # 3001, 6001 with a tool, 10000, 10001
