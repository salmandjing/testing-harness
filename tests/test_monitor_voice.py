"""Real calls in the Monitor: a call keeps no words, so its caller turns say so with `caller`;
the snapshot from the kept calls; and the `monitor` command against a fake org."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from test_monitor_calls import _raw_call
from test_monitor_live import ORG_ID, _project
from testing_harness import (
    cli,
    cli_monitor,
    evidence,
    monitor,
    monitor_calls,
    monitor_conversations,
    monitor_details,
    monitor_lane,
    monitor_reads,
    monitor_status,
    monitor_target,
    monitor_timing,
)
from testing_harness.harness.client import HarnessError
from testing_harness.monitor_lane import aware
from testing_harness.monitor_live import NumberLane
from testing_harness.project import STATE_DIR
from testing_harness.session import Session

GREETING = {"caller": False, "ms": None, "calls": [], "results": []}
SPOKE = {"caller": True, "ms": 7100, "calls": [], "results": []}


def test_a_turn_is_the_callers_when_it_says_the_caller_spoke():
    assert evidence.is_caller_turn(SPOKE)
    assert not evidence.is_caller_turn(GREETING)
    assert not evidence.is_caller_turn({"caller": None})
    assert not evidence.is_caller_turn({})


def test_a_voice_turn_the_caller_spoke_is_judged_slow_like_any_other():
    assert evidence.over_limit(SPOKE)
    assert not evidence.over_limit({**GREETING, "ms": 9000})


def test_a_calls_signals_are_its_slow_turns_faults_and_error_exit():
    tool_first = {
        "caller": False,
        "ms": None,
        "calls": [{"tool": "T"}],
        "results": [{"tool": "T"}],
    }
    metrics = {
        "found": True,
        "toolResults": [],
        "exits": [{"type": "Exit", "reason": "Error", "count": 1}],
    }
    kinds = [s["kind"] for s in evidence.call_signals([tool_first, SPOKE], metrics)]
    assert kinds == [evidence.SLOW_TURN, evidence.ERROR_EXIT]


def test_a_tool_call_genesys_says_timed_out_is_timed_out_whatever_its_latency():
    turns = [{"caller": True, "calls": [{"tool": "T"}], "results": [{"tool": "T"}]}]
    metrics = {
        "found": True,
        "toolResults": [{"tool": "T", "success": None, "timedOut": True, "latencyMs": 5000}],
    }
    assert [f["reason"] for f in evidence.tool_faults(turns, metrics)] == [evidence.TIMED_OUT]


def _kept(session="s-1", exits=None, category="BotExit", read=True, tools=None, ms=1330):
    return {
        "sessionId": session,
        "conversationId": "c-" + session,
        "lane": "test-line",
        "org": "test",
        "started": "2026-11-25T10:00:00.000Z",
        "ended": "2026-11-25T10:01:30.000Z",
        "ava": "deliveries",
        "versions": ["4.0"],
        "botResultCategory": category,
        "metricsRead": read,
        "turnsComplete": True,
        "exits": exits
        if exits is not None
        else [{"type": "Exit", "reason": "TriggeredByUser", "count": 1}],
        "guardrails": [],
        "turns": [
            {
                "at": "2026-11-25T10:00:01.000Z",
                "ms": 2200,
                "caller": False,
                "navigator": False,
                "tools": [],
            },
            {
                "at": "2026-11-25T10:00:20.000Z",
                "ms": ms,
                "caller": True,
                "navigator": False,
                "tools": tools
                if tools is not None
                else [{"name": "Order status", "status": "Success", "latencyMs": 68}],
            },
        ],
    }


def test_a_kept_call_is_a_voice_conversation_with_no_words():
    (c,) = monitor_conversations.voice_conversations([_kept()])
    assert (c["source"], c["stage"], c["ava"], c["observed"]) == (
        "voice",
        "Voice call",
        "deliveries",
        True,
    )
    assert all("user" not in t and "reply" not in t for t in c["turns"])
    assert [evidence.is_caller_turn(t) for t in c["turns"]] == [False, True]
    assert c["metrics"]["toolResults"] == [
        {"tool": "Order status", "success": True, "timedOut": False, "latencyMs": 68}
    ]
    assert c["faults"] == [] and c["signals"] == []


def test_a_failed_and_a_timed_out_tool_on_a_call_are_faults():
    tools = [
        {"name": "Order status", "status": "Failure", "latencyMs": 900},
        {"name": "Order status", "status": "Timeout", "latencyMs": 60001},
    ]
    (c,) = monitor_conversations.voice_conversations([_kept(tools=tools)])
    assert sorted(f["reason"] for f in c["faults"]) == [evidence.FAILED, evidence.TIMED_OUT]


def test_only_the_callers_turns_are_timed_on_the_voice_clock():
    conversations = monitor_conversations.voice_conversations([_kept(), _kept("s-2", ms=900)])
    stats = monitor_timing.source_stats(monitor_timing.timed_turns(conversations))
    assert [(s["source"], s["turns"], s["medianMs"], s["clock"]) for s in stats] == [
        ("voice", 2, 1115, "reporting-turn-span")
    ]
    said = monitor_timing.response(stats, ["deliveries"])
    assert said["measures"] == "to the answer sent"


def test_a_call_ends_contained_transferred_hung_up_in_error_or_not_recorded():
    def ended(**kw):
        return monitor_conversations.ending(
            monitor_conversations.voice_conversations([_kept(**kw)])[0]
        )

    assert ended() == "contained"
    assert ended(exits=[{"type": "Exit", "reason": "Escalation", "count": 1}]) == "transferred"
    assert ended(exits=[{"type": "Exit", "reason": "Error", "count": 1}]) == "error"
    assert ended(exits=[], category="UserDisconnect") == "hung up"
    assert ended(read=False) == "not recorded"


def test_a_calls_row_names_its_versions_and_keeps_no_history():
    (c,) = monitor_conversations.voice_conversations([_kept()])
    row = monitor_details._call(c)
    assert (
        row["source"],
        row["ending"],
        row["turns"],
        row["versions"],
        row["uat"],
        row["history"],
    ) == ("voice", "contained", 1, ["4.0"], False, None)
    assert row["conversationId"] == "c-s-1"


def test_a_call_whose_aggregates_were_not_read_still_has_its_tool_faults_and_no_ending():
    tools = [{"name": "Order status", "status": "Failure", "latencyMs": 900}]
    (c,) = monitor_conversations.voice_conversations([_kept(read=False, tools=tools)])
    assert c["observed"] is True and c["exitsRead"] is False
    assert [f["reason"] for f in c["faults"]] == [evidence.FAILED]
    assert c["metrics"]["exits"] == [] and c["metrics"]["guardrails"] == []
    assert monitor_conversations.ending(c) == monitor_conversations.ENDED_UNREAD


def test_a_call_read_in_part_is_partial_in_the_conversation_and_its_row():
    whole = _kept()
    part = {**_kept("s-2"), "turnsComplete": False}
    (c,) = monitor_conversations.voice_conversations([part])
    (w,) = monitor_conversations.voice_conversations([whole])
    assert c["partial"] is True and w["partial"] is False
    assert monitor_details._call(c)["partial"] is True
    assert monitor_details._call(w)["partial"] is False


def _with_navigator():
    call = _kept()
    nav = {
        "at": "2026-11-25T10:00:30.000Z",
        "ms": 5000,
        "caller": True,
        "navigator": True,
        "tools": [],
    }
    return {**call, "turns": [nav, *call["turns"]]}


def test_a_navigators_turn_is_not_a_turn_of_the_ava():
    (c,) = monitor_conversations.voice_conversations([_with_navigator()])
    assert c["navigatorTurns"] == 1
    assert [evidence.is_caller_turn(t) for t in c["turns"]] == [False, False, True]
    assert c["turns"][0]["ms"] is None


def test_the_ava_a_call_reached_is_named_else_the_navigator_else_none_in_the_project():
    nav_only = {**_with_navigator(), "ava": None}
    nav_only["turns"] = nav_only["turns"][:1]
    none = {**_kept(), "ava": None}
    got = [
        c["ava"]
        for c in monitor_conversations.voice_conversations([_with_navigator(), nav_only, none])
    ]
    assert got == [
        "deliveries",
        monitor_conversations.NAVIGATOR_TARGET,
        monitor_conversations.UNKNOWN_AVA,
    ]


def test_a_voice_call_with_the_error_category_ended_in_error_even_with_no_error_exit():
    (c,) = monitor_conversations.voice_conversations([_kept(category="Error")])
    assert monitor_conversations.ending(c) == monitor_conversations.ENDED_ERROR


TAKEN = datetime(2026, 11, 25, 10, 30, tzinfo=UTC)
ESCALATED = [{"type": "Exit", "reason": "Escalation", "count": 1}]
ERRORED = [{"type": "Exit", "reason": "Error", "count": 1}]


def _voice(*calls):
    return monitor_conversations.voice_conversations(list(calls))


def test_contained_counts_the_calls_neither_transferred_nor_in_error_and_names_the_hang_ups():
    convs = _voice(
        _kept("a"),
        _kept("b", exits=[], category="UserDisconnect"),
        _kept("c", exits=ESCALATED),
        _kept("d", read=False),
    )
    out = monitor_status.contained(convs)
    assert out == {
        "kind": "contained",
        "count": 2,
        "of": 3,
        "value": None,  # under 20 calls a count, no percent (monitor_status.share)
        "rate": None,
        "said": "2 of 3",
        "target": 70,
        "judged": "the 70% target is judged from 20 calls",
        "hungUp": 1,
        "transferred": 1,
        "errors": 0,
        "guardrailExits": 0,
        "dropped": 0,
        "unread": 1,
        "texts": 0,  # no text session among them
    }


ORG_LIMITS = {
    "limits": [
        {
            "namespace": "agentic.virtual.agents",
            "key": "session.turn.requests.per.minute",
            "value": 100,
            "default": 100,
        }
    ]
}


def test_the_org_limits_lamp_lights_past_80_percent_of_the_ava_turn_limit():
    limits = ORG_LIMITS
    lit = monitor_reads.limits_lamp(limits, {"busiestMinute": {"turns": 85}})
    clear = monitor_reads.limits_lamp(limits, {"busiestMinute": {"turns": 40}})
    assert (lit["state"], lit["value"], clear["state"]) == ("lit", "85%", "clear")
    assert monitor_reads.limits_lamp("HTTP 403", {})["state"] == "unread"


def test_the_org_limits_note_names_the_limit_in_plain_numbers():
    (limit,) = [{**x, "value": 200.0} for x in ORG_LIMITS["limits"]]
    lamp = monitor_reads.limits_lamp({"limits": [limit]}, {"busiestMinute": {"turns": 80}})
    assert lamp["note"] == "busiest minute 80 of 200 AVA turns a minute, last 7 days"


def test_the_status_lamp_lights_on_an_incident_and_is_unread_when_the_page_was():
    assert (
        monitor_reads.status_lamp(
            {
                "region": "us-east-1",
                "component": "Americas (US East)",
                "status": "partial_outage",
                "incident": True,
            }
        )["state"]
        == "lit"
    )
    assert (
        monitor_reads.status_lamp({"region": "x", "unread": "no status component"})["state"]
        == "unread"
    )


def _live(kept, status=None, why=None):
    """A lane's status as the snapshot gives it: through snapshot_live, from kept calls."""
    snap = monitor.snapshot_live(
        _project(),
        LANE,
        _calls(*kept),
        taken_at=TAKEN.isoformat(),
        reads={**READS, "status": status or READS["status"], "metricsWhy": why},
        window=WINDOW,
    )
    return snap["status"], {lamp["key"]: lamp for lamp in snap["lamps"]}


def test_calls_on_target_are_healthy_and_say_so_in_numbers():
    state, _ = _live([_kept("a"), _kept("b")])
    assert state["word"] == "Healthy"
    assert state["why"].startswith("2 of 2 calls contained (the 70% target is judged from 20")


def test_an_error_exit_in_the_last_hour_is_act_and_an_older_one_is_watch():
    recent = {**_kept("a", exits=ERRORED), "started": "2026-11-25T10:00:00.000Z"}
    old = {**_kept("b", exits=ERRORED), "started": "2026-11-25T08:00:00.000Z"}
    assert _live([recent])[0]["word"] == "Act"
    assert _live([old])[0]["word"] == "Watch"


def test_containment_under_target_is_watch_and_points_at_the_contained_row():
    state, _ = _live([_kept(f"k{n}", exits=ESCALATED if n % 2 else None) for n in range(20)])
    assert state["word"] == "Watch"
    assert "50% (10 of 20) calls were contained, under the 70% target." in state["why"]
    assert state["next"].startswith("Open Contained below")


def test_no_call_yet_is_watch_never_healthy():
    state, _ = _live([])
    assert (state["word"], state["why"]) == ("Watch", "No call was read in this window yet.")


def test_a_genesys_incident_in_the_region_is_act():
    status = {
        "region": "us-east-1",
        "component": "Americas (US East)",
        "status": "major_outage",
        "incident": True,
    }
    assert _live([_kept("a")], status)[0]["word"] == "Act"


def test_calls_whose_exits_were_not_read_are_counted_beside_the_fault_count():
    convs = _voice(_kept("a"), _kept("b", read=False), _kept("c", read=False))
    out = monitor_status.faults(convs)
    assert (out["calls"], out["of"], out["exitsUnread"]) == (0, 3, 2)
    assert monitor_status.faults(_voice(_kept("a")))["exitsUnread"] == 0
    assert monitor_status.faults([])["exitsUnread"] == 0


def test_the_printed_line_says_how_many_calls_had_their_error_exits_unread():
    def printed(*kept):
        snap = monitor.snapshot_live(
            _project(),
            LANE,
            _calls(*kept),
            taken_at=TAKEN.isoformat(),
            reads=READS,
            window=WINDOW,
        )
        return monitor.line(snap)

    assert ", error exits not read for 1" in printed(_kept("a"), _kept("b", read=False))
    assert "error exits" not in printed(_kept("a"))


LANE = NumberLane(
    kind="test-line",
    org="test",
    since="2026-11-19T04:17:16+00:00",
    flows=("flow-line-orders",),
    agents={"8b199781-58db-57e8-aeb7-6e5d579dd2a1": "orders"},
)
WINDOW = {"from": "2026-11-19T04:17:16+00:00", "to": "2026-11-25T10:30:00+00:00", "gap": None}
READS = {
    "limits": "not read here",
    "peak": {},
    "status": {"region": "us-east-1", "unread": "not read here"},
}


def _calls(*calls):
    return [{**c, "ava": "orders"} for c in calls]


def test_the_live_snapshot_reads_the_kept_calls_of_its_lane():
    kept = _calls(_kept("a"), _kept("b", exits=ESCALATED), {**_kept("x"), "lane": "production"})
    snap = monitor.snapshot_live(
        _project(), LANE, kept, taken_at=TAKEN.isoformat(), reads=READS, window=WINDOW
    )
    assert (snap["lane"], snap["org"], snap["rules"]) == ("test-line", "test", monitor.RULES)
    out = snap["readings"]["outcome"]
    assert (out["kind"], out["count"], out["of"]) == ("contained", 1, 2)
    assert snap["sources"] == {"voice": 2}
    assert (
        snap["window"]["calls"] == 2 and snap["window"]["judged"] == "every call since 19 Nov 2026"
    )
    assert [row["day"] for row in snap["details"]["contained"]] == ["25 Nov 2026"]


def test_production_judges_the_last_24_hours_and_lists_every_kept_call_by_day():
    lane = replace(LANE, kind="production")
    old = {**_kept("old"), "lane": "production", "started": "2026-11-20T10:00:00.000Z"}
    new = {**_kept("new"), "lane": "production"}
    snap = monitor.snapshot_live(
        _project(),
        lane,
        _calls(old, new),
        taken_at=TAKEN.isoformat(),
        reads=READS,
        window=WINDOW,
    )
    assert snap["readings"]["outcome"]["of"] == 1
    assert snap["window"]["judged"] == "the last 24 hours"
    assert len(snap["details"]["contained"]) == 2


def test_the_printed_line_speaks_of_calls():
    snap = monitor.snapshot_live(
        _project(),
        LANE,
        _calls(_kept("a"), _kept("b", exits=ESCALATED)),
        taken_at=TAKEN.isoformat(),
        reads=READS,
        window=WINDOW,
    )
    said = monitor.line(snap)
    assert "1 of 2 calls contained" in said and "of 2 calls" in said.split("faults")[1]


class _FakeOrg:
    """The org's reads for `monitor`: whoami, then the reads, never a write."""

    def __init__(self, calls, truncated=False, fails=None, metrics_fail=None):
        self.calls, self.truncated, self.fails = calls, truncated, fails
        self.metrics_fail = metrics_fail
        self.asked, self.since = [], []

    def __call__(self, tool, args):
        self.asked.append(tool)
        if tool == "whoami":
            return {"orgId": ORG_ID, "orgName": "Acme test", "habitat": "mypurecloud.com"}
        if tool == "list_bot_flow_calls":
            if self.fails:
                raise HarnessError(self.fails)
            self.since.append(args["since"])
            return {"calls": self.calls, "truncated": self.truncated}
        if tool == "get_ava_window_metrics":
            if self.metrics_fail:
                raise HarnessError(self.metrics_fail)
            return {"sessions": {"s-1": {"turns": 2, "exits": [], "guardrails": []}}}
        if tool == "get_genesys_status":
            if not args["region"]:  # as the real tool: no region, nothing to read
                return {"region": "", "unread": "no region"}
            return {"region": args["region"], "status": "operational", "incident": False}
        if tool == "get_limits":
            return {"limits": []}
        if tool == "get_ava_turn_peak":
            return {"busiestMinute": None, "busiestDay": None}
        raise AssertionError(f"monitor called {tool}")


def _file(tmp_path, project):
    path = tmp_path / "project.json"
    path.write_text(json.dumps(project.to_dict()))
    return path


T1 = "2026-11-26T12:00:00+00:00"
T2 = "2026-11-26T13:00:00+00:00"


_CLOCK = {"now": T1}


REAL_WRITE = monitor.write


def _agreed(folder, snap):
    """monitor.write, after checking that the snapshot's second count agrees with its first
    (monitor_recount shares no code with the first count): a change to one count without the
    other fails the test that wrote the snapshot. A test that makes them differ on purpose puts
    REAL_WRITE back."""
    told = snap.get("recount") if isinstance(snap, dict) else None
    if isinstance(told, dict):
        assert told.get("differs") == [], told.get("differs")
    return REAL_WRITE(folder, snap)


def _connect(org):
    """session.connect's stand-in: the fake org's whoami first, as a real connection asks, then
    a session whose reads are the fake org's. No credentials file is read."""

    def connect(project, key, folder, *, actor, tools, **_):
        try:
            found = org("whoami", {})
        except HarnessError as exc:
            raise cli.WrongOrgError(f"could not reach org {key!r}: {exc}") from exc
        return Session(
            invoke=org,
            org=key,
            org_id=project.orgs[key].org_id,
            org_name=found["orgName"],
            region=project.orgs[key].region,
            actor=actor,
            tools=dict(tools),
            state_dir=folder / STATE_DIR,
        )

    return connect


def _setup(monkeypatch, org, now=T1):
    """The fake org, and the command's clock pinned to `now` (every call of one command reads
    one time). Whatever snapshot the command writes, its two counts must agree (_agreed). The
    page is not written: these tests are of the snapshot, whatever page there is to draw it."""
    monkeypatch.setattr(cli, "connect", _connect(org))
    monkeypatch.setattr(monitor, "write", _agreed)
    monkeypatch.setattr(cli_monitor, "_repage", lambda folder: None)
    _CLOCK["now"] = now
    monkeypatch.setattr(cli_monitor, "_now", lambda: _CLOCK["now"])


def test_monitor_reads_the_lane_keeps_the_calls_and_writes_nothing_to_the_org(
    tmp_path, monkeypatch, capsys
):
    org = _FakeOrg([_raw_call()])
    _setup(monkeypatch, org)
    path = _file(tmp_path, _project())
    assert cli.main([str(path), "monitor"]) == 0
    assert org.asked[0] == "whoami"
    assert set(org.asked) <= {
        "whoami",
        "list_bot_flow_calls",
        "get_ava_window_metrics",
        "get_limits",
        "get_ava_turn_peak",
        "get_genesys_status",
    }
    assert [c["sessionId"] for c in monitor_calls.read(tmp_path)] == ["s-1"]
    snap = json.loads((tmp_path / "monitor.json").read_text())
    assert snap["lane"] == "test-line"
    # one wording rule with the status (monitor_status.contained_said): one call is one call
    assert "  1 of 1 call contained ·" in capsys.readouterr().out
    assert snap["window"]["calls"] == 1 and snap["window"]["cut"] is False
    assert snap["recount"]["differs"] == []  # counted twice


def test_a_read_that_fails_writes_nothing_and_gives_the_cause(tmp_path, monkeypatch, capsys):
    org = _FakeOrg([_raw_call()], fails="429 too many requests")
    _setup(monkeypatch, org)
    path = _file(tmp_path, _project())
    assert cli.main([str(path), "monitor"]) == 2
    err = capsys.readouterr().err
    assert "refused: the org could not be read: the list_bot_flow_calls read failed" in err
    assert "429 too many requests" in err  # the read's own message, for the terminal alone
    assert not (tmp_path / "monitor.json").exists() and monitor_calls.read(tmp_path) == []
    assert not monitor_calls.state_path(tmp_path).exists()


def test_a_second_monitor_reads_from_where_the_first_ended(tmp_path, monkeypatch):
    org = _FakeOrg([_raw_call()])
    _setup(monkeypatch, org)
    path = _file(tmp_path, _project())
    assert cli.main([str(path), "monitor"]) == 0
    _CLOCK["now"] = T2
    assert cli.main([str(path), "monitor"]) == 0
    first, second = org.since
    assert first != second
    assert aware(second) == datetime(2026, 11, 26, 12, 0, tzinfo=UTC) - (monitor_calls.OVERLAP)


def test_a_read_cut_at_every_span_moves_on_and_the_snapshot_says_so(tmp_path, monkeypatch):
    """A cut read never keeps its start: the flow's point moves on past what was read."""
    path = _file(tmp_path, _project())
    lane = monitor_target.lane_of(_project(), "test")
    _setup(monkeypatch, _FakeOrg([_raw_call()]))
    assert cli.main([str(path), "monitor"]) == 0
    assert monitor_calls.read_state(tmp_path, lane)["to"] is not None
    _setup(monkeypatch, _FakeOrg([_raw_call()], truncated=True), T2)
    assert cli.main([str(path), "monitor"]) == 0
    assert monitor_calls.read_state(tmp_path, lane)["to"] == T2
    snap = json.loads((tmp_path / "monitor.json").read_text())
    assert snap["window"]["cut"] is True
    assert snap["status"]["word"] == "Watch" and "were not all read" in snap["status"]["why"]


def test_with_no_call_at_all_the_error_exits_lamp_is_unread_never_zero():
    _, lamp_by_key = _live([])
    lamp = lamp_by_key["error-exits"]
    assert (lamp["value"], lamp["state"], lamp["why"]) == ("n/a", "unread", "no call to judge")


CAPTURE = Path(__file__).parent / "fixtures" / "monitor" / "test-line-calls.json"


def _captured():
    """Four real calls on a test lane (a capture, anonymized): a delivery status, a request for
    a person, a hang-up in the greeting, an emergency."""
    data = json.loads(CAPTURE.read_text())
    (agent,) = {t["agentId"] for c in data["calls"]["calls"] for t in c["turns"]}
    lane = replace(
        LANE,
        since="2026-11-19T04:17:16+00:00",
        flows=(data["calls"]["botFlowId"],),
        agents={agent: "orders"},
    )
    return data, lane


def test_the_real_calls_read_as_two_contained_one_transferred_one_hung_up():
    data, lane = _captured()
    kept = monitor_calls.call_lines(data["calls"], data["metrics"], lane=lane)
    convs = monitor_conversations.voice_conversations(kept)
    assert len(kept) == 4 and all(c["ava"] == "orders" and c["metricsRead"] for c in kept)
    assert sorted(monitor_conversations.ending(c) for c in convs) == [
        "contained",
        "contained",
        "hung up",
        "transferred",
    ]
    with_tool = [c for c in convs if c["metrics"]["toolResults"]]
    assert [monitor_conversations.ending(c) for c in with_tool] == ["contained"]
    assert with_tool[0]["metrics"]["toolResults"] == [
        {"tool": "Look up delivery", "success": True, "timedOut": False, "latencyMs": 52}
    ]
    out = monitor_status.contained(convs)
    assert (out["count"], out["of"], out["hungUp"], out["transferred"], out["unread"]) == (
        3,
        4,
        1,
        1,
        0,
    )
    caller = [t for c in convs for t in c["turns"] if evidence.is_caller_turn(t)]
    assert len(caller) == 7 and all(t["ms"] is not None for t in caller)
    (stats,) = monitor_timing.source_stats(monitor_timing.timed_turns(convs))
    assert (stats["turns"], stats["medianMs"], stats["p90Ms"]) == (7, 551, 1041)
    assert all(c["faults"] == [] for c in convs)


def test_the_real_calls_snapshot_keeps_no_words():
    data, lane = _captured()
    kept = monitor_calls.call_lines(data["calls"], data["metrics"], lane=lane)
    window = {"from": lane.since, "to": data["window"]["until"], "gap": None}
    snap = monitor.snapshot_live(
        _project(),
        lane,
        kept,
        taken_at=data["window"]["until"],
        reads={**READS, "status": data["status"]},
        window=window,
    )
    text = json.dumps(snap)
    assert all(f'"{key}"' not in text for key in ("userInput", "botPrompts", "errorText"))
    assert all(row["timeline"] for row in snap["details"]["calls"])  # the check covers them
    assert snap["sources"] == {"voice": 4}


def test_a_lanes_calls_are_listed_newest_first_however_they_were_read():
    data, lane = _captured()
    kept = monitor_calls.call_lines(data["calls"], data["metrics"], lane=lane)
    window = {"from": lane.since, "to": data["window"]["until"], "gap": None}

    def listed(calls):
        snap = monitor.snapshot_live(
            _project(),
            lane,
            calls,
            taken_at=data["window"]["until"],
            reads=READS,
            window=window,
        )
        return [c["at"] for c in snap["details"]["calls"]]

    newest_first = sorted((c["started"] for c in kept), reverse=True)
    assert listed(kept) == listed(list(reversed(kept))) == newest_first


def test_a_call_whose_start_the_codes_refuse_is_listed_last_as_one_with_no_start():
    """A kept start that is a date with no time is no start by the codes (monitor_codes.time),
    so its row says none: it goes last, with the calls that have no start, however it was read."""
    data, lane = _captured()
    kept = monitor_calls.call_lines(data["calls"], data["metrics"], lane=lane)
    held = [{**kept[0], "started": "2099-01-01"}, *kept[1:]]  # later than every call, as a date
    window = {"from": lane.since, "to": data["window"]["until"], "gap": None}
    for calls in (held, list(reversed(held))):
        snap = monitor.snapshot_live(
            _project(),
            lane,
            calls,
            taken_at=data["window"]["until"],
            reads=READS,
            window=window,
        )
        rows = snap["details"]["calls"]
        assert (rows[-1]["sessionId"], rows[-1]["at"]) == (kept[0]["sessionId"], None)
        assert [r["at"] for r in rows[:-1]] == sorted(
            (c["started"] for c in kept[1:]), reverse=True
        )


def test_a_calls_length_is_whole_ms_rounded_once_half_up():
    """span_ms rounds once, half up, as the Monitor's other numbers: 1000.5 ms is 1001 ms."""
    start = "2026-12-04T17:20:33.0000Z"
    assert monitor_lane.span_ms(start, "2026-12-04T17:20:34.0005Z") == 1001
    assert monitor_lane.span_ms(start, "2026-12-04T17:20:36.0025Z") == 3003
    assert monitor_lane.span_ms(start, "2026-12-04T17:20:34.0004Z") == 1000
    assert monitor_lane.span_ms(start, start) == 0
    assert monitor_lane.span_ms(start, "2026-12-04T17:20:32.9995Z") is None  # ends before


def test_calls_whose_metrics_failed_are_read_again_by_the_next_monitor(tmp_path, monkeypatch):
    call = {
        **_raw_call(),
        "started": "2026-11-26T10:00:00.000Z",
        "ended": "2026-11-26T10:01:30.000Z",
    }
    org = _FakeOrg([call], metrics_fail="429 too many requests")
    _setup(monkeypatch, org)
    path = _file(tmp_path, _project())
    assert cli.main([str(path), "monitor"]) == 0
    assert [c["metricsRead"] for c in monitor_calls.read(tmp_path)] == [False]
    org.metrics_fail = None
    _CLOCK["now"] = "2026-11-26T20:00:00+00:00"
    assert cli.main([str(path), "monitor"]) == 0
    # the flow is read from its point first (an hour before the last read), then the call to read
    # again, from its start: it never pulls the flow's read back
    first, again = org.since[1:]
    assert aware(first) == datetime(2026, 11, 26, 11, 0, tzinfo=UTC)
    assert aware(again) == datetime(2026, 11, 26, 10, 0, tzinfo=UTC)
    assert [c["metricsRead"] for c in monitor_calls.read(tmp_path)] == [True]


def test_monitor_that_cannot_reach_the_org_writes_nothing_and_says_why(
    tmp_path, monkeypatch, capsys
):
    def refused(tool, args):
        raise HarnessError("the token was refused")

    _setup(monkeypatch, refused)
    path = _file(tmp_path, _project())
    assert cli.main([str(path), "monitor"]) == 2
    assert not (tmp_path / "monitor.json").exists() and monitor_calls.read(tmp_path) == []
    assert not monitor_calls.state_path(tmp_path).exists()
    err = capsys.readouterr().err
    assert "refused: the org could not be read: the whoami read failed (WrongOrgError)" in err
    assert "the token was refused" in err  # the connection's own message, for the terminal


def test_monitor_with_no_target_is_refused_and_names_monitor_target(tmp_path, capsys):
    from test_monitor_live import _bare

    path = _file(tmp_path, _bare())
    assert cli.main([str(path), "monitor"]) == 2
    err = capsys.readouterr().err
    assert "no Monitor target in org test" in err and "monitor-target --ava" in err
    assert not (tmp_path / "monitor.json").exists()


def test_a_snapshot_under_earlier_rules_says_so():
    assert monitor.behind({"lane": "test-line", "org": "test", "rules": 1}) == [
        "Counted under an earlier version of the Monitor's counting rules; its numbers may count "
        "differently. Take a new one."
    ]
    assert monitor.behind({"lane": "test-line", "org": "test", "rules": monitor.RULES}) == []
    assert monitor.behind(None) == []


def test_a_missing_region_is_said_without_asking_for_the_status(tmp_path, monkeypatch):
    org = _FakeOrg([_raw_call()])
    _setup(monkeypatch, org)
    path = _file(tmp_path, _project())
    assert cli.main([str(path), "monitor"]) == 0
    assert "get_genesys_status" not in org.asked
    snap = json.loads((tmp_path / "monitor.json").read_text())
    lamp = next(x for x in snap["lamps"] if x["key"] == "genesys-status")
    assert lamp["state"] == "unread"
    assert "names no region for org test" in lamp["why"] and "org --add test" in lamp["why"]


def test_the_status_is_asked_for_the_orgs_aws_region(tmp_path, monkeypatch):
    seen = []

    class _Org(_FakeOrg):
        def __call__(self, tool, args):
            if tool == "get_genesys_status":
                seen.append(args["region"])
            return super().__call__(tool, args)

    _setup(monkeypatch, _Org([_raw_call()]))
    path = _file(tmp_path, _project(region="prod-euw1"))
    assert cli.main([str(path), "monitor"]) == 0
    assert seen == ["eu-west-1"]
    snap = json.loads((tmp_path / "monitor.json").read_text())
    assert snap["region"] == "eu-west-1"
    (row,) = snap["details"]["calls"]
    assert row["link"] == "https://apps.mypurecloud.ie/directory/#/engage/admin/interactions/c-1"


def test_a_live_snapshot_carries_the_windows_notes_in_the_status_words():
    snap = monitor.snapshot_live(
        _project(region="prod"),
        LANE,
        _calls(_kept("a")),
        taken_at=TAKEN.isoformat(),
        reads=READS,
        window={**WINDOW, "cut": True},
    )
    assert snap["region"] == "us-east-1"
    assert snap["window"]["notes"] == [monitor_status.CUT_SAID]
    assert all(note in snap["status"]["why"] for note in snap["window"]["notes"])


def test_the_keys_the_page_reads_of_what_this_tool_never_has_stay_and_are_empty():
    snap = monitor.snapshot_live(
        _project(),
        LANE,
        _calls(_kept("a")),
        taken_at=TAKEN.isoformat(),
        reads=READS,
        window=WINDOW,
    )
    window, details = snap["window"], snap["details"]
    assert snap["final"] is None
    assert (window["uat"], window["numbers"], window["unrouted"]) == (0, [], [])
    assert (details["cutOff"], details["cutOffSince"], details["criteria"]) == (0, None, [])
    assert snap["readings"]["faults"]["simulated"] == 0 and snap["analytics"]["simulated"] == 0
    (row,) = details["calls"]
    assert (row["uat"], row["scenario"], row["sample"], row["history"]) == (False, None, None, None)
