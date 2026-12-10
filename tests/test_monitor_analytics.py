"""The Monitor's analytics: one KPI function, monitor_analytics.kpis, that the windows, the tables
and the alerts share, each rate a share (counts under 20, rates from 20) over the calls whose ending
was read, and every number with its n."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from test_monitor_voice import ERRORED, ESCALATED, _kept
from testing_harness import monitor_analytics, monitor_conversations, monitor_status
from testing_harness.monitor_analytics import kpis

TAKEN = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
GREETING = {"at": "2026-11-25T10:00:01.000Z", "ms": 900, "caller": False, "navigator": False}
FAILED = [{"name": "Order status", "status": "Failure", "latencyMs": 900}]
# how each of the six kinds (and the two endings left as said) is made from a kept line
KINDS = {
    "finished": {"botResult": "ExitRequestedByBot"},
    "other": {"botResultCategory": "UserExit"},
    "after": {"exits": [], "botResultCategory": "UserDisconnect"},
    "before": {"exits": [], "botResultCategory": "UserDisconnect", "turns": [GREETING]},
    "silent": {"botResultCategory": "UserExit", "botResult": "DisconnectSessionExpired"},
    "transferred": {"exits": ESCALATED, "botResultCategory": "UserExit"},
    "error": {"exits": ERRORED},
    "unread": {"metricsRead": False},
}


def _line(kind="finished", session=None, *, at=None, seconds=90, tools=None, **extra):
    """A kept line that ended as `kind`, started at `at` (TAKEN less an hour by default) and
    lasting `seconds`, its caller turn calling `tools` (one that succeeds by default)."""
    start = at or TAKEN - timedelta(hours=1)
    line = {
        **_kept(session or f"{kind}-{start.isoformat()}", tools=tools),
        "ava": "orders",
        "started": start.isoformat(),
        "ended": (start + timedelta(seconds=seconds)).isoformat(),
        **KINDS[kind],
    }
    return {**line, **extra}


def _convs(*lines):
    return monitor_conversations.voice_conversations(list(lines))


def _each_kind():
    return _convs(*(_line(kind, kind) for kind in KINDS))


def test_kpis_count_each_ending_detail_as_a_share_of_the_calls_whose_ending_was_read():
    out = kpis(_each_kind())
    assert (out["calls"], out["read"], out["unread"]) == (8, 7, 1)
    for key in ("finished", "other", "hungUpBefore", "hungUpAfter", "transferred"):
        assert out[key] == {"count": 1, "of": 7, "rate": None, "said": "1 of 7"}, key
    # went silent: every line kept the bot flow's category, which tells it, so none is left out
    # as not recorded
    assert out["silent"]["said"] == "1 of 7"
    assert out["errors"]["said"] == "1 of 7"
    # contained: finished, another way and both hang-ups; the silent one was dropped
    assert out["contained"] == {"count": 4, "of": 7, "rate": None, "said": "4 of 7"}
    assert out["dropped"]["said"] == "1 of 7"


def test_the_kpis_contained_count_is_the_contained_readings():
    convs = _each_kind()
    reading = monitor_status.contained(convs)
    out = kpis(convs)["contained"]
    assert (out["count"], out["of"]) == (reading["count"], reading["of"])


def test_from_20_read_calls_a_kpi_is_a_rate_with_its_count():
    convs = _convs(
        *[_line("finished", f"f{i}") for i in range(15)],
        *[_line("transferred", f"t{i}") for i in range(5)],
    )
    out = kpis(convs)
    assert out["finished"] == {"count": 15, "of": 20, "rate": 75, "said": "75% (15 of 20)"}
    assert out["transferred"]["rate"] == 25
    assert out["contained"]["rate"] == 75


def test_handle_time_is_the_true_median_of_the_calls_lengths_with_its_n():
    convs = _convs(
        _line(session="a", seconds=60),
        _line(session="b", seconds=91),
        {**_line(session="c"), "started": None},  # no length: left out, and n says so
    )
    assert kpis(convs)["handle"] == {"source": "voice", "medianMs": 75500, "n": 2, "others": []}
    assert kpis([])["handle"] == {"source": None, "medianMs": None, "n": 0, "others": []}


def test_turns_a_call_is_the_median_of_its_caller_turns_leaving_out_a_call_read_in_part():
    convs = _convs(
        _line("before", "a"),  # no caller turn
        _line("finished", "b"),  # one
        {**_line("finished", "c"), "turnsComplete": False},  # read in part: left out
    )
    assert kpis(convs)["turns"] == {"source": "voice", "median": 0.5, "n": 2, "others": []}
    assert kpis(convs[:1])["turns"] == {"source": "voice", "median": 0, "n": 1, "others": []}


def test_tool_success_counts_the_tool_calls_that_succeeded_by_the_one_rule():
    tools = [
        {"name": "Order status", "status": "Success", "latencyMs": 60},
        {"name": "Order status", "status": "Failure", "latencyMs": 900},
        {"name": "Order status", "status": "Timeout", "latencyMs": 60001},
    ]
    turn = {"at": "2026-12-05T10:00:20Z", "ms": 1200, "caller": True, "tools": tools}
    out = kpis(_convs(_line(session="a", turns=[GREETING, turn]), _line(session="b")))
    assert out["toolSuccess"] == {"count": 2, "of": 4, "rate": None, "said": "2 of 4"}


def test_with_no_tool_call_tool_success_says_nothing_was_read():
    none = _line(session="a", turns=[GREETING])
    assert kpis(_convs(none))["toolSuccess"]["said"] == "nothing read"


def test_faults_are_the_calls_with_a_fault_by_the_one_rule_over_the_calls_read():
    convs = _convs(
        _line(session="a", tools=FAILED), _line("error", "b"), _line(session="c"), _line("unread")
    )
    reading = monitor_status.faults(convs)
    told = kpis(convs)["faults"]
    assert (told["count"], told["of"]) == (reading["calls"], reading["of"])
    assert (told["exitsUnread"], told["unread"]) == (reading["exitsUnread"], reading["unread"])
    assert told["said"] == "2 of 4, error exits not read for 1"  # the unread line's exits


def test_kpis_never_change_the_conversations_given():
    convs = _each_kind()
    before = repr(convs)
    kpis(convs)
    monitor_analytics.analytics(convs, TAKEN.isoformat(), {})
    assert repr(convs) == before


def _at(**delta):
    return TAKEN - timedelta(**delta)


# the lane read every span these tests use, with no gap (monitor_analytics.covered)
READ = {"from": "2026-01-01T00:00:00+00:00", "to": TAKEN.isoformat(), "gaps": []}


def _analytics(*lines, account=None):
    return monitor_analytics.analytics(_convs(*lines), TAKEN.isoformat(), account or {}, read=READ)


def _answered(line, version, ava="orders"):
    """`line` answered by `ava`'s `version`, as a kept line records it on each turn (and the
    call's versions say)."""
    turns = [{**t, "ava": ava, "version": version} for t in line["turns"]]
    return {**line, "ava": ava, "versions": [version], "turns": turns}


def test_analytics_gives_exactly_its_keys_and_three_windows():
    out = _analytics(_line())
    assert set(out) == {
        "rateMin",
        "simulated",
        "undated",
        "windows",
        "byDay",
        "byVersion",
        "byAva",
        "severalAvas",
        "severalVersions",
        "turnTimes",
        "whyNot",
    }
    assert (out["rateMin"], out["simulated"], out["undated"]) == (20, 0, 0)
    assert [(w["key"], w["label"]) for w in out["windows"]] == [
        ("24h", "the last 24 hours"),
        ("7d", "the last 7 days"),
        ("all", "every kept call"),
    ]
    for window in out["windows"]:
        assert set(window) == {
            "key",
            "label",
            "from",
            "to",
            "partial",
            "covered",
            "kpis",
            "previous",
            "changes",
            "value",
        }


def test_a_call_counts_in_a_window_by_its_start_against_the_equal_span_before():
    out = _analytics(
        *(
            _line(session=s, at=_at(**{u: n}))
            for s, u, n in (
                ("1h", "hours", 1),
                ("30h", "hours", 30),
                ("3d", "days", 3),
                ("10d", "days", 10),
                ("20d", "days", 20),
            )
        )
    )
    day, week, every = out["windows"]
    assert (day["from"], day["to"]) == (_at(hours=24).isoformat(), TAKEN.isoformat())
    before = day["previous"]
    assert (before["from"], before["to"]) == (_at(hours=48).isoformat(), _at(hours=24).isoformat())
    assert (day["kpis"]["calls"], before["kpis"]["calls"]) == (1, 1)
    assert (week["kpis"]["calls"], week["previous"]["kpis"]["calls"]) == (3, 1)
    assert (every["from"], every["to"]) == (_at(days=20).isoformat(), TAKEN.isoformat())
    assert (every["kpis"]["calls"], every["previous"]) == (5, None)


def test_a_call_on_a_windows_edge_counts_in_the_window_never_in_the_span_before_too():
    out = _analytics(_line(session="edge", at=_at(hours=24)), _line(session="now", at=TAKEN))
    day = out["windows"][0]
    assert (day["kpis"]["calls"], day["previous"]["kpis"]["calls"]) == (2, 0)


def test_a_change_is_in_points_and_only_when_both_spans_have_a_rate():
    now = [_line("finished", f"n{i}", at=_at(hours=2)) for i in range(20)]
    before = [
        _line("finished" if i < 10 else "transferred", f"b{i}", at=_at(hours=30)) for i in range(20)
    ]
    day, week, every = _analytics(*now, *before)["windows"]
    assert set(day["changes"]) == set(monitor_analytics.RATE_KPIS)
    assert (day["changes"]["finished"], day["changes"]["transferred"]) == (50, -50)
    assert all(change is None for change in week["changes"].values())  # nothing before it
    assert all(change is None for change in every["changes"].values())
    few = _analytics(*now, *before[:19])["windows"][0]  # 19 calls before: a count, no rate
    assert few["changes"]["finished"] is None


def test_a_call_with_no_start_is_left_out_of_the_windows_and_the_days_and_counted():
    out = _analytics(_line(session="a"), {**_line(session="b"), "started": None})
    assert out["undated"] == 1
    assert [w["kpis"]["calls"] for w in out["windows"]] == [1, 1, 1]
    assert [d["calls"] for d in out["byDay"]] == [1]


def test_with_no_call_every_window_counts_none_and_every_kept_call_starts_nowhere():
    out = _analytics()
    every = out["windows"][2]
    assert (every["from"], every["kpis"]["calls"]) == (None, 0)
    assert every["kpis"]["finished"]["said"] == "nothing read"
    assert (out["byDay"], out["byVersion"], out["byAva"]) == ([], [], [])


def test_by_day_counts_each_utc_day_by_how_its_calls_ended_oldest_first():
    late = datetime(2026, 12, 3, 23, 30, tzinfo=UTC)
    east = timezone(timedelta(hours=5))
    out = _analytics(
        _line("finished", "a", at=late),
        _line("other", "z", at=datetime(2026, 12, 4, 1, 0, tzinfo=east)),  # 3 Dec, 20:00 UTC
        _line("before", "b", at=late + timedelta(minutes=45)),  # 4 Dec, 00:15 UTC
        _line("transferred", "c", at=late + timedelta(hours=1)),
        _line("unread", "d", at=late + timedelta(hours=2)),
        _line("error", "e", at=late - timedelta(days=1)),
    )
    days = out["byDay"]
    assert [(d["day"], d["said"], d["calls"]) for d in days] == [
        ("2026-12-02", "2 Dec 2026", 1),
        ("2026-12-03", "3 Dec 2026", 2),
        ("2026-12-04", "4 Dec 2026", 3),
    ]
    assert set(days[0]) == {
        "day",
        "said",
        "calls",
        "finished",
        "hungUpBefore",
        "hungUpAfter",
        "hungUpPartial",
        "silent",
        "silentNotRecorded",
        "recognitionFailed",
        "botDisconnected",
        "dropped",
        "guardrail",
        "other",
        "transferred",
        "errors",
        "unread",
        "contained",
        "faults",
        "versions",
        "newVersions",
    }
    assert (days[0]["errors"], days[0]["faults"]["said"]) == (1, "1 of 1")
    assert (days[1]["finished"], days[1]["other"], days[1]["contained"]["said"]) == (1, 1, "2 of 2")
    third = days[2]
    assert (third["hungUpBefore"], third["transferred"], third["unread"]) == (1, 1, 1)
    assert third["contained"]["said"] == "1 of 2"


def test_by_day_names_the_versions_that_answered_and_those_that_answered_first_that_day():
    first_day = datetime(2026, 12, 3, 10, tzinfo=UTC)
    then = first_day + timedelta(days=1)
    out = _analytics(
        _answered(_line(session="a", at=first_day), "4.0"),
        _answered(_line(session="b", at=then), "4.0"),
        _answered(_line(session="c", at=then), "5.0"),
    )
    first, second = out["byDay"]
    four, five = {"ava": "orders", "version": "4.0"}, {"ava": "orders", "version": "5.0"}
    assert (first["versions"], first["newVersions"]) == ([four], [])  # the first kept day: none
    assert (second["versions"], second["newVersions"]) == ([four, five], [five])


def test_by_version_gives_each_avas_versions_newest_first_with_their_kpis_and_span():
    at = datetime(2026, 12, 3, 10, tzinfo=UTC)
    out = _analytics(
        _answered(_line("finished", "a", at=at), "9.0"),
        _answered(_line("transferred", "b", at=at + timedelta(hours=2)), "10.0"),
        _answered(_line("finished", "c", at=at + timedelta(hours=5)), "10.0"),
        _answered(_line("finished", "d", at=at), "1.0", ava="billing"),
    )
    rows = out["byVersion"]
    assert [(r["ava"], r["version"]) for r in rows] == [
        ("billing", "1.0"),
        ("orders", "10.0"),
        ("orders", "9.0"),
    ]
    ten = rows[1]
    assert set(ten) == {"ava", "version", "firstAt", "lastAt", "kpis", "response"}
    assert (ten["firstAt"], ten["lastAt"]) == (
        (at + timedelta(hours=2)).isoformat(),
        (at + timedelta(hours=5)).isoformat(),
    )
    assert (ten["kpis"]["calls"], ten["kpis"]["finished"]["said"]) == (2, "1 of 2")


def test_a_call_kept_before_the_turn_codes_counts_by_its_versions_and_one_with_none_unversioned():
    out = _analytics(
        _answered(_line(session="a"), "4.0"),
        _line(session="old"),  # its turns name no version: the call's versions say 4.0
        {**_line(session="b"), "versions": []},
    )
    rows = [(r["ava"], r["version"], r["kpis"]["calls"]) for r in out["byVersion"]]
    assert rows == [("orders", "4.0", 2), ("orders", None, 1)]


def test_a_rows_response_is_its_sources_with_a_p90_only_from_20_turns():
    few = [_answered(_line(session=f"a{i}"), "4.0") for i in range(19)]
    many = [_answered(_line(session=f"b{i}"), "5.0") for i in range(20)]
    rows = {r["version"]: r["response"] for r in _analytics(*few, *many)["byVersion"]}
    assert rows["4.0"] == {
        "source": "voice",
        "turns": 19,
        "medianMs": 1330,
        "p90Ms": None,
        "slowestMs": 1330,
        "basis": "slowest",
    }
    assert (rows["5.0"]["turns"], rows["5.0"]["p90Ms"], rows["5.0"]["basis"]) == (20, 1330, "p90")


def test_every_row_reads_the_one_source_the_response_reading_chose_never_pooled():
    chat = {**_answered(_line(session="chat"), "1.0", ava="billing"), "channel": "Messaging"}
    out = _analytics(_answered(_line(session="call"), "4.0"), chat)
    by_ava = {r["ava"]: r["response"] for r in out["byAva"]}
    assert by_ava["orders"]["source"] == by_ava["billing"]["source"] == "voice"
    assert (by_ava["billing"]["turns"], by_ava["billing"]["medianMs"]) == (0, None)
    assert (out["turnTimes"]["source"], out["turnTimes"]["n"]) == ("voice", 1)


def test_by_ava_is_given_only_when_more_than_one_ava_answered():
    assert _analytics(_line(session="a"), _line(session="b"))["byAva"] == []
    two = _analytics(_line(session="a"), {**_line("transferred", "b"), "ava": "billing"})
    assert [(r["ava"], r["kpis"]["calls"]) for r in two["byAva"]] == [("billing", 1), ("orders", 1)]
    assert set(two["byAva"][0]) == {"ava", "kpis", "response"}


def _timed(session, *turns):
    """A call whose caller turns took each (ms, called a tool) given."""
    tool = [{"name": "Order status", "status": "Success", "latencyMs": 50}]
    said = [
        {"at": TAKEN.isoformat(), "ms": ms, "caller": True, "tools": tool if called else []}
        for ms, called in turns
    ]
    return _line(session=session, turns=[GREETING, *said])


def test_turn_times_count_caller_turns_by_half_second_with_and_without_a_tool():
    out = _analytics(
        _timed(
            "a",
            (0, False),
            (499, False),
            (500, True),
            (3100, False),
            (9999, True),
            (10000, False),
            (25000, True),
        )
    )
    times = out["turnTimes"]
    assert set(times) == {"source", "n", "over", "buckets"}
    assert (times["source"], times["n"]) == ("voice", 7)
    buckets = times["buckets"]
    assert len(buckets) == 21
    # a bucket holds the turns over its fromMs up to and including its toMs (the first from 0)
    assert buckets[0] == {"fromMs": 0, "toMs": 500, "noTool": 2, "withTool": 1}
    assert buckets[1] == {"fromMs": 500, "toMs": 1000, "noTool": 0, "withTool": 0}
    assert buckets[6] == {"fromMs": 3000, "toMs": 3500, "noTool": 1, "withTool": 0}
    assert buckets[19] == {"fromMs": 9500, "toMs": 10000, "noTool": 1, "withTool": 1}
    assert buckets[20] == {"fromMs": 10000, "toMs": None, "noTool": 0, "withTool": 1}
    # over the limit (3 s, 6 s with a tool): 3.1 s, 9.999 s with a tool, 10 s and 25 s
    assert times["over"]["said"] == "4 of 7"


def test_with_no_timed_turn_the_turn_times_say_nothing_was_read():
    times = _analytics(_line("before", "a"))["turnTimes"]
    assert (times["source"], times["n"], times["over"]["said"]) == (None, 0, "nothing read")
    assert all(b["noTool"] == b["withTool"] == 0 for b in times["buckets"])


def test_why_not_gives_the_calls_the_ava_did_not_finish_by_how_they_ended_most_first():
    out = _analytics(
        _line("finished", "a"),
        _line("before", "b1"),
        _line("before", "b2"),
        _line("error", "d"),
        _line("transferred", "c"),
        _line("unread", "e"),
    )
    assert out["whyNot"] == {
        "read": 5,
        "unread": 1,
        "details": [
            {"detail": "hung up before speaking", "count": 2},
            {"detail": "transferred", "count": 1},
            {"detail": "error", "count": 1},
        ],
    }


def test_a_taken_at_that_is_no_time_is_refused():
    with pytest.raises(ValueError, match="not a time"):
        monitor_analytics.analytics([], "yesterday", {})


def test_each_window_carries_the_value_of_its_own_calls():
    account = {"costPerPersonCall": "6.50", "costPerAvaCall": "0.40"}
    today = [_line(session=f"a{i}") for i in range(20)]
    earlier = [_line("transferred", f"b{i}", at=_at(days=3)) for i in range(2)]
    day, week, _ = _analytics(*today, *earlier, account=account)["windows"]
    # 20 x 6.50 = 130.00, less 20 x 0.40 = 8.00; the week's 22 calls cost 8.80
    assert (day["value"]["finished"], day["value"]["calls"], day["value"]["saved"]) == (
        20,
        20,
        "122.00",
    )
    assert (week["value"]["finished"], week["value"]["calls"], week["value"]["saved"]) == (
        20,
        22,
        "121.20",
    )
    assert "missing" in _analytics(_line())["windows"][0]["value"]
    few = _analytics(*earlier, account=account)["windows"][1]["value"]
    assert few["said"] == "too few calls for an estimate (2 of 20)"
