"""A call that can never be read whole never pins every read a day back. On a lane whose bot flow
holds a Navigator, a call the Navigator handled alone never appears in the AVA aggregates, so it
is never whole by them. Each round reads from each flow's own point to now first, then reads
again, at most one span a round, only the calls that can still complete: so the newest calls are
always read, and an error in the last hour can make Act."""

import json
from datetime import timedelta

from test_monitor_limits import _since
from test_monitor_live import LINE_FLOW, ORG_ID
from test_monitor_voice import _CLOCK, _file, _setup
from testing_harness import cli, monitor_calls, monitor_reads, monitor_target
from testing_harness.monitor_conversations import voice_conversations
from testing_harness.monitor_lane import aware
from testing_harness.monitor_live import NumberLane

T = aware("2026-11-26T12:00:00+00:00")
AGENT = "8b199781-58db-57e8-aeb7-6e5d579dd2a1"
NAVIGATOR_ACTION = "AgenticAskForIntentAction"
EVERY = timedelta(minutes=3)  # 20 calls an hour
TURNS = 10  # caller and AVA turns a call
# one read holds this many sessions and this many turns, then it is cut, as the read's page
# limit (1,000 each) cuts a read of 60 calls an hour: here a third of both, for 20 calls an hour
PAGE = 333
ALONE_EVERY = 5  # one call in five the Navigator handled alone
ROUNDS = (T, T + timedelta(minutes=30), T + timedelta(minutes=60), T + timedelta(minutes=90))
ERROR_AT = T + timedelta(minutes=75)  # a call the bot flow ended in error, in the last round's hour


def _turns(start, alone):
    """A call's turns: every one the Navigator's when it handled the call alone, else the AVA's."""
    return [
        {
            "at": (start + timedelta(seconds=5 * n)).isoformat(),
            "ms": 900,
            "callerSpoke": n % 2 == 1,
            "result": None,
            "actionType": NAVIGATOR_ACTION if alone else "CallAgenticVirtualAgentAction",
            "agentId": None if alone else AGENT,
            "agentVersion": None if alone else "3.0",
            "tools": [],
            "guardrails": 0,
            "end": None,
        }
        for n in range(TURNS)
    ]


def _calls(until):
    """Every call from a day before T to `until`: one every three minutes, 90 seconds long, one
    in five the Navigator's alone, and one that ended in error at ERROR_AT."""
    out, start, n = [], T - timedelta(hours=24), 0
    while start <= until:
        alone = n % ALONE_EVERY == 0
        errored = start == ERROR_AT
        out.append(
            {
                "sessionId": f"s{n:04d}",
                "conversationId": f"c{n:04d}",
                "channel": "Call",
                "botResult": "ExitError" if errored else "DisconnectRequestedByUser",
                "botResultCategory": "Error" if errored else "UserDisconnect",
                "started": start.isoformat(),
                "ended": (start + timedelta(seconds=90)).isoformat(),
                "alone": alone,
                "turns": _turns(start, alone),
            }
        )
        start, n = start + EVERY, n + 1
    return out


class _BusyOrg:
    """An org whose flow holds `calls`, read as list_bot_flow_calls reads it: the
    sessions that started in the span and had ended by the clock's now, the oldest first, and
    their turns, each cut at PAGE, every call's turns not whole when the turns were cut; the AVA
    aggregates hold every call an AVA answered."""

    def __init__(self, calls, clock):
        self.calls, self.clock, self.asked = calls, clock, []

    def _now(self):
        return aware(self.clock["now"])

    def __call__(self, tool, args):
        if tool == "whoami":
            return {"orgId": ORG_ID, "orgName": "Acme", "habitat": "mypurecloud.com"}
        if tool == "list_bot_flow_calls":
            return self._read(args)
        if tool == "get_ava_window_metrics":
            since, until = aware(args["since"]), aware(args["until"])
            held = {"turns": TURNS, "exits": [], "guardrails": []}
            return {"sessions": {c["sessionId"]: held for c in self._ended(since, until)}}
        if tool == "get_genesys_status":
            return {"region": args["region"], "unread": "no region"}
        if tool == "get_limits":
            return {"limits": []}
        if tool == "get_ava_turn_peak":
            return {"busiestMinute": None, "busiestDay": None}
        raise AssertionError(f"monitor called {tool}")

    def _ended(self, since, until):
        return [
            c
            for c in self.calls
            if since <= aware(c["started"]) < until
            and aware(c["ended"]) <= self._now()
            and not c["alone"]
        ]

    def _read(self, args):
        since, until = aware(args["since"]), aware(args["until"])
        self.asked.append((since, until))
        found = [
            c
            for c in self.calls
            if since <= aware(c["started"]) < until and aware(c["ended"]) <= self._now()
        ]
        turns = [(c["sessionId"], t) for c in found for t in c["turns"]][:PAGE]
        cut = len(found) > PAGE or sum(len(c["turns"]) for c in found) > PAGE
        calls = [
            {
                **{k: v for k, v in c.items() if k != "alone"},
                "turns": [t for sid, t in turns if sid == c["sessionId"]],
                "turnsComplete": not cut and aware(c["ended"]) < until,
            }
            for c in found[:PAGE]
        ]
        return {"calls": calls, "truncated": cut}


LANE = NumberLane(
    kind="test-line",
    org="test",
    since=(T - timedelta(hours=24)).isoformat(),
    flows=(LINE_FLOW,),
    agents={AGENT: "orders"},
)


def _round(org, state, kept, now):
    """One snapshot's read and keep, as cli_monitor._read_and_keep composes the pure functions: each
    flow read from its own point (and the calls to read again), the calls kept, the read state
    moved on."""
    org.clock["now"] = now.isoformat()
    redo = monitor_calls.redo_calls(kept, LANE, now)
    window, windows = monitor_calls.windows(LANE, state, now, redo=redo)
    got = monitor_reads.read_calls(org, LANE, window, windows)
    new = monitor_calls.call_lines(got["raw"], got["metrics"], lane=LANE)
    kept, _ = monitor_calls.merged(kept, new, tried=got["metricsWhy"] is None)
    kept = monitor_calls.settled(kept, now)
    state = monitor_calls.after_read(state, windows, got["flows"], ran=now.isoformat())
    return state, kept, got


def test_rounds_on_a_busy_navigator_lane_each_reach_now_after_the_first():
    org = _BusyOrg(_calls(ROUNDS[-1]), {"now": None})
    state, kept, reached = {"to": None, "gaps": []}, [], []
    for now in ROUNDS:
        state, kept, got = _round(org, state, kept, now)
        reached.append(now - aware(monitor_calls.flow_point(state, LINE_FLOW)[0]))
    # the first round reads a day of calls and stops at its cap; every round after reaches now
    assert reached[0] > timedelta(hours=1)
    assert reached[1:] == [timedelta(0)] * (len(ROUNDS) - 1), reached
    sessions = {c["sessionId"] for c in kept}
    newest = [c for c in _calls(ROUNDS[-1]) if aware(c["ended"]) <= ROUNDS[-1]]
    assert {c["sessionId"] for c in newest[-40:]} <= sessions  # the last two hours are kept


def test_a_call_the_navigator_handled_alone_is_whole_once_its_turns_are_and_ends_as_it_says():
    org = _BusyOrg(_calls(ROUNDS[0]), {"now": None})
    _, kept, _ = _round(org, {"to": None, "gaps": []}, [], ROUNDS[0])
    alone = [c for c in kept if c["sessionId"] == "s0000"]
    assert alone and not alone[0]["metricsRead"] and monitor_calls.whole(alone[0])


def _monitor(tmp_path, monkeypatch, org, now):
    """One `monitor` against `org` at `now`, through the command line."""
    _setup(monkeypatch, org, now.isoformat())
    assert cli.main([str(tmp_path / "project.json"), "monitor"]) == 0
    return json.loads((tmp_path / "monitor.json").read_text())


def test_an_error_in_the_last_hour_of_a_busy_navigator_lane_makes_act(tmp_path, monkeypatch):
    project = _since(LANE.since)
    _file(tmp_path, project)
    assert AGENT in monitor_target.lane_of(project, "test").agents  # the project's AVA answers
    org = _BusyOrg(_calls(ROUNDS[-1]), _CLOCK)
    for now in ROUNDS:
        snap = _monitor(tmp_path, monkeypatch, org, now)
    kept = {c["sessionId"]: c for c in monitor_calls.read(tmp_path)}
    (errored,) = [c for c in org.calls if aware(c["started"]) == ERROR_AT]
    assert errored["sessionId"] in kept
    assert snap["status"]["word"] == "Act" and "in the last hour" in snap["status"]["why"]
    assert snap["window"]["cut"] is False


# ---- what is read again, how often, and what is kept as read ----

NOW = T
METRICS = {"sessions": {}}  # the AVA aggregates held none of these calls: not whole


def _kept(session, begun, *, whole=False, alone=False, ended=None):
    """A kept line of LANE that started at `begun`, ended 90 seconds later unless `ended` says
    otherwise."""
    call = {
        "sessionId": session,
        "conversationId": "c-" + session,
        "channel": "Call",
        "botResult": "DisconnectRequestedByUser",
        "botResultCategory": "UserDisconnect",
        "started": begun.isoformat(),
        "ended": ended or (begun + timedelta(seconds=90)).isoformat(),
        "turnsComplete": whole,
        "turns": _turns(begun, alone),
    }
    (line,) = monitor_calls.call_lines({"calls": [call]}, METRICS, lane=LANE)
    return line


def test_the_calls_read_again_are_one_span_of_an_hour_read_after_the_flows_reach_now():
    kept = [
        _kept("a", NOW - timedelta(hours=5)),
        _kept("b", NOW - timedelta(hours=4, minutes=30)),
        _kept("c", NOW - timedelta(hours=3)),  # past the hour: the next round's
    ]
    state = {"to": NOW.isoformat(), "read": NOW.isoformat(), "gaps": []}
    later = NOW + timedelta(minutes=10)
    window, flows = monitor_calls.windows(
        LANE, state, later, redo=monitor_calls.redo_calls(kept, LANE, later)
    )
    assert flows[LINE_FLOW]["from"] == (NOW - monitor_calls.OVERLAP).isoformat()
    start = NOW - timedelta(hours=5)
    end = NOW - timedelta(hours=4, minutes=30) + timedelta(seconds=91)
    assert window["redo"] == {"from": start.isoformat(), "to": end.isoformat()}
    org = _BusyOrg([], {"now": later.isoformat()})
    monitor_reads.read_calls(org, LANE, window, flows)
    assert org.asked == [(aware(flows[LINE_FLOW]["from"]), later), (start, end)]


def test_a_call_three_reads_found_not_whole_is_kept_as_read_and_read_no_more():
    kept = [_kept("a", NOW - timedelta(hours=2))]
    again = [_kept("a", NOW - timedelta(hours=2))]
    for _ in range(monitor_calls.REDO_TRIES):
        kept, _ = monitor_calls.merged(kept, again)
    kept = monitor_calls.settled(kept, NOW)
    assert kept[0][monitor_calls.TRIES] == monitor_calls.REDO_TRIES
    assert kept[0]["keptAsRead"] == "tries"
    assert monitor_calls.redo_calls(kept, LANE, NOW) == []


def test_a_call_that_started_minutes_ago_is_read_again_whatever_its_reads():
    # A watch every minute spends three reads within minutes of the call's end.
    began = NOW - monitor_calls.REDO_SETTLE + timedelta(minutes=1)
    kept = [{**_kept("a", began), monitor_calls.TRIES: monitor_calls.REDO_TRIES + 4}]

    settled = monitor_calls.settled(kept, NOW)

    assert "keptAsRead" not in settled[0]
    assert monitor_calls.redo_calls(settled, LANE, NOW) == settled
    later = monitor_calls.settled(kept, NOW + timedelta(minutes=2))
    assert later[0]["keptAsRead"] == "tries"


def test_a_read_whose_aggregates_failed_counts_no_try():
    kept = [_kept("a", NOW - timedelta(hours=2))]
    for _ in range(5):
        kept, _ = monitor_calls.merged(kept, [_kept("a", NOW - timedelta(hours=2))], tried=False)
    assert monitor_calls.TRIES not in kept[0]
    assert monitor_calls.redo_calls(kept, LANE, NOW) == kept


def test_a_better_read_keeps_the_count_and_a_whole_one_drops_the_mark():
    first = [{**_kept("a", NOW - timedelta(hours=2)), monitor_calls.TRIES: 2}]
    deeper = {**_kept("a", NOW - timedelta(hours=2)), "metricsRead": True}  # still in part
    kept, _ = monitor_calls.merged(first, [deeper])
    assert kept[0]["metricsRead"] and kept[0][monitor_calls.TRIES] == 3
    marked = monitor_calls.settled(kept, NOW)
    assert marked[0]["keptAsRead"] == "tries"
    whole = {**_kept("a", NOW - timedelta(hours=2), whole=True), "metricsRead": True}
    kept, _ = monitor_calls.merged(marked, [whole])  # read whole after all, by a later read
    assert monitor_calls.whole(kept[0]) and "keptAsRead" not in monitor_calls.settled(kept, NOW)[0]


def test_a_call_that_started_over_a_day_ago_is_kept_as_read_by_age():
    kept = monitor_calls.settled([_kept("old", NOW - timedelta(hours=25))], NOW)
    assert kept[0]["keptAsRead"] == "age"
    assert monitor_calls.redo_calls(kept, LANE, NOW) == []


def test_a_call_no_ava_answered_ends_as_its_bot_flow_says_when_that_is_enough():
    from testing_harness.monitor_conversations import ending, ending_detail

    def ended(category, whole=True):
        line = {**_kept("n", NOW, whole=whole, alone=True), "botResultCategory": category}
        (c,) = voice_conversations([line])
        return ending(c), ending_detail(c)

    # a caller who hung up at the Navigator never reached the AVA: no call the AVA held
    assert ended("UserDisconnect") == ("not recorded", "not recorded")
    assert ended("Transfer") == ("transferred", "transferred")
    assert ended("RecognitionFailure") == ("dropped", "recognition failed")
    assert ended("BotExit") == ("not recorded", "not recorded")  # its exit says no more
    assert ended("UserDisconnect", whole=False) == ("not recorded", "not recorded")


def test_the_window_counts_the_calls_kept_as_read_and_says_what_they_are():
    from test_monitor_recount import _agrees, _snap

    kept = monitor_calls.settled(
        [{**_kept(f"k{n}", NOW - timedelta(hours=2, minutes=n)), "ava": "orders"} for n in range(2)]
        + [{**_kept("w", NOW - timedelta(hours=1), whole=True), "metricsRead": True}],
        NOW - timedelta(minutes=1) + timedelta(hours=24),
    )
    snap = _snap(LANE, kept, NOW.isoformat())
    assert snap["window"]["keptAsRead"] == 2
    said = "Counted as read: 2 kept calls not read whole and no longer read again"
    assert any(note.startswith(said) for note in snap["window"]["notes"])
    _agrees(snap, kept)
