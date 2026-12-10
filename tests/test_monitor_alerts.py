"""Alerts judged at every snapshot: each rule over the kept calls of its window, by the KPI function
and the response-time functions; a percent rule from its minimum calls; a cooldown; the status
getting worse, built in; a history, one line a firing. Advisory: an alert never changes the status
word or a reading."""

import copy
import json
from datetime import timedelta

import pytest

from test_monitor_voice import ERRORED, ESCALATED, TAKEN, _kept
from testing_harness import (
    monitor,
    monitor_alert_log,
    monitor_alerting,
    monitor_alerts,
    monitor_calls,
    monitor_rules,
)
from testing_harness.monitor_conversations import voice_conversations

AT = TAKEN.isoformat()  # 2026-11-25T10:30:00+00:00
STARTED = "2026-11-25T10:00:00.000Z"  # inside every window
FAILED_TOOL = [{"name": "Order status", "status": "Failure", "latencyMs": 68}]


def _calls(contained=0, transferred=0, errored=0, failed=0, slow=0, started=STARTED):
    kept = [_kept(f"c{i}") for i in range(contained)]
    kept += [_kept(f"t{i}", exits=ESCALATED) for i in range(transferred)]
    kept += [_kept(f"e{i}", exits=ERRORED) for i in range(errored)]
    kept += [_kept(f"f{i}", tools=FAILED_TOOL) for i in range(failed)]
    kept += [_kept(f"s{i}", ms=7000) for i in range(slow)]
    return voice_conversations([{**c, "started": started, "ava": "orders"} for c in kept])


def _rule(text, number=1, window="24h", **options):
    return {"id": f"r{number}", **monitor_rules.parse(text, window=window, **options)}


def _snap(word="Healthy", at=AT, lane="test-line", why="Every call was on target."):
    return {
        "takenAt": at,
        "lane": lane,
        "org": "test",
        "rules": monitor.RULES,
        "status": {"word": word, "why": why, "next": None},
        "window": {"judgedCalls": 20},
    }


def _judge(rules, calls, snap=None, previous=None, history=()):
    return monitor_alerts.judge(snap or _snap(), previous, rules, calls, list(history))


def _only(told):
    [rule] = told["rules"]
    return rule


# ---- a rule's state ----


def test_a_percent_rule_fires_when_its_condition_holds_over_its_window():
    told = _judge([_rule("contained < 70")], _calls(contained=13, transferred=7))
    rule = _only(told)
    assert (rule["state"], rule["said"], rule["number"], rule["calls"]) == (
        "firing",
        "contained 65% (13 of 20)",
        65,
        20,
    )
    assert (rule["condition"], rule["windowWords"]) == ("contained under 70%", "the last 24 hours")
    [fired] = told["new"]
    assert fired == {
        "at": AT,
        "rule": "r1",
        "name": "contained under 70%",
        "severity": "watch",
        "metric": "contained",
        "said": "contained 65% (13 of 20)",
        "number": 65,
        "op": "<",
        "threshold": 70,
        "window": "24h",
        "condition": "contained under 70%",
        "windowWords": "the last 24 hours",
        "calls": 20,
        "lane": "test-line",
        "org": "test",
    }
    assert told["fired"] == [fired]


def test_a_rule_whose_condition_does_not_hold_is_ok_and_fires_nothing():
    told = _judge([_rule("contained < 70")], _calls(contained=15, transferred=5))
    assert (_only(told)["state"], _only(told)["said"]) == ("ok", "contained 75% (15 of 20)")
    assert told["new"] == [] and told["fired"] == []


def test_a_percent_rule_under_its_minimum_calls_reads_too_few_and_does_not_fire():
    told = _judge([_rule("contained < 70")], _calls(transferred=4))
    rule = _only(told)
    assert (rule["state"], rule["said"]) == ("too few calls", "too few calls to judge (4 of 20)")
    assert told["new"] == []


def test_a_rule_with_its_own_minimum_judges_from_it_and_says_a_count_under_20():
    told = _judge([_rule("contained < 70", min_calls="4")], _calls(transferred=4))
    assert (_only(told)["state"], _only(told)["said"]) == ("firing", "contained 0 of 4")
    assert len(told["new"]) == 1


def test_a_percent_rule_with_no_call_in_its_window_is_not_read():
    old = _calls(contained=20, started="2026-11-24T08:00:00.000Z")
    rule = _only(_judge([_rule("contained < 70", window="1h")], old))
    assert (rule["state"], rule["said"], rule["calls"]) == (
        "not read",
        "no call in the last hour",
        0,
    )


def test_a_count_rule_has_no_minimum_and_judges_no_call_at_all():
    told = _judge([_rule("calls < 1", window="1h")], [])
    assert (_only(told)["state"], _only(told)["said"], _only(told)["number"]) == (
        "firing",
        "0 calls",
        0,
    )
    errors = _only(_judge([_rule("errors > 0")], _calls(contained=2, errored=1)))
    assert (errors["state"], errors["said"], errors["number"]) == (
        "firing",
        "calls ended in error 1 of 3",
        1,
    )


def test_tool_failures_are_the_failed_tool_calls_of_every_tool_call():
    rule = _only(_judge([_rule("tool-failures >= 10")], _calls(contained=17, failed=3)))
    assert (rule["state"], rule["said"], rule["number"]) == (
        "firing",
        "tool calls failed 15% (3 of 20)",
        15,
    )


def test_slow_turns_and_response_read_the_response_readings_source_and_rule():
    calls = _calls(contained=17, slow=3)
    told = _judge([_rule("slow-turns > 10"), _rule("response > 5", 2)], calls)
    slow, timed = told["rules"]
    assert (slow["state"], slow["said"], slow["number"]) == (
        "firing",
        "turns over their limit 15% (3 of 20)",
        15,
    )
    assert (timed["state"], timed["said"], timed["number"]) == (
        "firing",
        "p90 7.0 s on a call (n 20)",
        7.0,
    )
    few = _only(_judge([_rule("response > 5")], _calls(slow=1)))
    assert few["said"] == "slowest turn 7.0 s on a call (n 1)"
    assert _only(_judge([_rule("response > 5")], []))["state"] == "not read"


def test_abandoned_is_hung_up_before_speaking():
    greeted = [t for t in _kept()["turns"] if not t["caller"]]
    hung = [{**_kept(f"h{i}", category="UserDisconnect"), "turns": greeted} for i in range(5)]
    kept = [*hung, *[_kept(f"c{i}") for i in range(15)]]
    calls = voice_conversations([{**c, "started": STARTED, "ava": "orders"} for c in kept])
    rule = _only(_judge([_rule("abandoned > 20")], calls))
    assert (rule["state"], rule["said"]) == ("firing", "hung up before speaking 25% (5 of 20)")


# ---- when a firing is new ----


def _fired_at(minutes_before, rule="r1"):
    return {"at": (TAKEN - timedelta(minutes=minutes_before)).isoformat(), "rule": rule}


def test_a_rule_that_fired_waits_out_its_cooldown_while_its_state_stays_firing():
    rules, calls = [_rule("contained < 70")], _calls(contained=13, transferred=7)
    told = _judge(rules, calls, history=[_fired_at(59)])
    assert _only(told)["state"] == "firing" and told["new"] == []
    assert len(_judge(rules, calls, history=[_fired_at(60)])["new"]) == 1
    assert len(_judge(rules, calls, history=[_fired_at(5, rule="r2")])["new"]) == 1
    eager = [_rule("contained < 70", cooldown="0")]
    assert len(_judge(eager, calls, history=[_fired_at(1)])["new"]) == 1


def test_a_snapshot_no_later_than_the_one_before_fires_nothing():
    rules, calls = [_rule("contained < 70")], _calls(contained=13, transferred=7)
    told = _judge(rules, calls, previous=_snap())
    assert _only(told)["state"] == "firing" and told["new"] == []


@pytest.mark.parametrize(
    ("was", "now", "severity"),
    [("Healthy", "Watch", "watch"), ("Healthy", "Act", "act"), ("Watch", "Act", "act")],
)
def test_the_status_getting_worse_is_an_alert_with_the_status_sentence(was, now, severity):
    earlier = _snap(was, at=(TAKEN - timedelta(hours=1)).isoformat())
    told = _judge(
        [], [], snap=_snap(now, why="The AVA ended 1 call with an error."), previous=earlier
    )
    [alert] = told["new"]
    assert (alert["rule"], alert["severity"], alert["said"]) == (
        "status",
        severity,
        "The AVA ended 1 call with an error.",
    )
    assert alert["name"] == f"Status went from {was} to {now}"
    assert (alert["metric"], alert["number"], alert["calls"]) == ("status", None, 20)


@pytest.mark.parametrize(
    ("was", "now"), [("Watch", "Watch"), ("Act", "Act"), ("Act", "Watch"), ("Watch", "Healthy")]
)
def test_a_status_that_holds_or_gets_better_is_no_alert(was, now):
    earlier = _snap(was, at=(TAKEN - timedelta(hours=1)).isoformat())
    assert _judge([], [], snap=_snap(now), previous=earlier)["new"] == []


def test_the_status_is_compared_only_with_a_snapshot_of_the_same_lane_org_and_rules():
    hour = (TAKEN - timedelta(hours=1)).isoformat()
    for earlier in (
        {**_snap("Healthy", at=hour), "lane": "production"},
        {**_snap("Healthy", at=hour), "org": "prod"},
        {**_snap("Healthy", at=hour), "rules": monitor.RULES - 1},
        None,
    ):
        assert _judge([], [], snap=_snap("Act"), previous=earlier)["new"] == []


def test_the_latest_50_firings_are_kept_newest_first():
    history = [_fired_at(500 - n, rule=f"r{n}") for n in range(60)]
    told = _judge([_rule("contained < 70")], _calls(contained=13, transferred=7), history=history)
    assert len(told["fired"]) == 50
    assert told["fired"][0] == told["new"][0]
    assert told["fired"][1]["rule"] == "r59" and told["fired"][-1]["rule"] == "r11"


def test_judging_never_changes_what_it_was_given():
    rules, calls = [_rule("contained < 70")], _calls(contained=13, transferred=7)
    history = [_fired_at(90)]
    snap, earlier = _snap("Act"), _snap(at=(TAKEN - timedelta(hours=1)).isoformat())
    given = copy.deepcopy((rules, calls, history, snap, earlier))
    monitor_alerts.judge(snap, earlier, rules, calls, history)
    assert (rules, calls, history, snap, earlier) == given


def test_a_firing_holds_names_numbers_and_times_only():
    told = _judge([_rule("errors > 0", name="Errors now")], _calls(contained=2, errored=1))
    [fired] = told["new"]
    for key, value in fired.items():
        assert value is None or isinstance(value, int | float | str), key
    assert set(fired) == set(monitor_alerts.FIRING_KEYS)


# ---- the history: .state/monitor-alerts.jsonl ----


def test_the_history_keeps_one_line_a_firing_appended_beside_the_kept_calls(tmp_path):
    assert monitor_alert_log.read(tmp_path) == []
    monitor_alert_log.append(tmp_path, [_fired_at(10), _fired_at(5, rule="r2")])
    monitor_alert_log.append(tmp_path, [])
    monitor_alert_log.append(tmp_path, [_fired_at(1)])
    held = monitor_alert_log.path(tmp_path)
    assert held == tmp_path / ".state" / "monitor-alerts.jsonl"
    assert len(held.read_text().splitlines()) == 3
    assert [f["rule"] for f in monitor_alert_log.read(tmp_path)] == ["r1", "r2", "r1"]


def test_a_broken_last_line_is_skipped_and_the_next_firing_starts_its_own_line(tmp_path):
    monitor_alert_log.append(tmp_path, [_fired_at(10)])
    held = monitor_alert_log.path(tmp_path)
    held.write_text(held.read_text() + '{"at": "2026-11-25T10:2')  # a crash mid-line
    assert [f["rule"] for f in monitor_alert_log.read(tmp_path)] == ["r1"]
    monitor_alert_log.append(tmp_path, [_fired_at(1, rule="r2")])
    assert [f["rule"] for f in monitor_alert_log.read(tmp_path)] == ["r1", "r2"]
    held.write_text(held.read_text() + "[1, 2]\n")
    assert len(monitor_alert_log.read(tmp_path)) == 2


# ---- the snapshot gains its alerts ----


def _kept_lane(tmp_path, kept):
    monitor_calls.write(tmp_path, [{**c, "started": STARTED, "ava": "orders"} for c in kept])


def _ruled(tmp_path, *texts):
    held = monitor_rules.empty()
    for text in texts:
        held, _ = monitor_rules.add(held, monitor_rules.parse(text, window="24h"), AT)
    monitor_rules.write(tmp_path, held)


def test_a_snapshot_gains_its_rules_firings_and_new_alerts_and_keeps_the_rest(tmp_path):
    _kept_lane(
        tmp_path,
        [
            *[_kept(f"c{i}") for i in range(13)],
            *[_kept(f"t{i}", exits=ESCALATED) for i in range(7)],
        ],
    )
    _ruled(tmp_path, "contained < 70", "errors > 0")
    snap = _snap()
    out = monitor_alerting.alerted(tmp_path, snap)
    assert {k: v for k, v in out.items() if k != "alerts"} == snap
    alerts = out["alerts"]
    assert [r["state"] for r in alerts["rules"]] == ["firing", "ok"]
    assert [f["rule"] for f in alerts["new"]] == ["r1"] and alerts["fired"] == alerts["new"]
    assert [f["rule"] for f in monitor_alert_log.read(tmp_path)] == ["r1"]
    again = monitor_alerting.alerted(tmp_path, {**snap, "takenAt": "2026-11-25T10:45:00+00:00"})
    assert again["alerts"]["new"] == [] and len(again["alerts"]["fired"]) == 1


def test_a_rules_file_that_is_not_one_is_said_and_the_snapshot_goes_on(tmp_path):
    (tmp_path / ".state").mkdir()
    monitor_rules.path(tmp_path).write_text("{broken")
    out = monitor_alerting.alerted(tmp_path, _snap())
    assert out["alerts"]["rules"] == []
    assert "monitor-rules.json is not the Monitor's alert rules" in out["alerts"]["error"]
    assert out["status"] == _snap()["status"]


def test_the_status_alert_compares_with_the_snapshot_on_disk(tmp_path):
    monitor.write(
        tmp_path,
        {
            **_snap("Healthy", at="2026-11-25T09:30:00+00:00"),
            "version": 1,
            "milestone": "on request",
            "readings": {
                "outcome": {"kind": "contained", "value": 100},
                "response": {},
                "faults": {"calls": 0},
            },
        },
    )
    out = monitor_alerting.alerted(tmp_path, _snap("Watch", why="Containment is under target."))
    [alert] = out["alerts"]["new"]
    assert alert["name"] == "Status went from Healthy to Watch"
    assert json.loads(monitor_alert_log.path(tmp_path).read_text())["rule"] == "status"


def test_the_printed_line_names_each_new_alert():
    snap = {
        **_snap(),
        "alerts": {
            "rules": [],
            "fired": [],
            "new": [
                {"severity": "act", "name": "Errors now", "said": "calls ended in error 1 of 3"},
                {"severity": "watch", "name": "Status went from Healthy to Watch", "said": "x."},
            ],
        },
    }
    lines = monitor_alerting.alert_lines(snap)
    assert lines == [
        "ALERT (act): Errors now: calls ended in error 1 of 3",
        "ALERT (watch): Status went from Healthy to Watch: x.",
    ]
    assert monitor_alerting.alert_lines(_snap()) == []


# ---- what the commands say of the rules ----


def _written(tmp_path, snap):
    """`snap` written beside the kept calls as a snapshot the Monitor reads back."""
    readings = {
        "outcome": {"kind": "contained", "value": None},
        "response": {},
        "faults": {"calls": 0},
    }
    full = {**snap, "version": monitor.VERSION, "milestone": "on request", "readings": readings}
    monitor.write(tmp_path, full)


def test_alerts_says_a_rule_with_too_few_calls_once_not_twice(tmp_path):
    # never "too few calls, too few calls to judge (1 of 20)"
    _kept_lane(tmp_path, [_kept("c0")])
    _ruled(tmp_path, "contained < 70")
    _written(tmp_path, monitor_alerting.alerted(tmp_path, _snap()))
    [line] = [x for x in monitor_alerting.listing(tmp_path / "project.json") if "r1" in x]
    assert line.endswith("cooldown 60 min): too few calls to judge (1 of 20)")
    assert line.count("too few") == 1


def test_a_rule_that_fires_or_holds_is_listed_with_its_state_then_what_it_read(tmp_path):
    _kept_lane(tmp_path, [_kept(f"c{i}") for i in range(20)])
    _ruled(tmp_path, "contained < 90", "errors > 0")
    _written(tmp_path, monitor_alerting.alerted(tmp_path, _snap()))
    listed = monitor_alerting.listing(tmp_path / "project.json")
    assert [x.split("): ", 1)[1] for x in listed if x.startswith("  r")] == [
        "ok, contained 100% (20 of 20)",
        "ok, calls ended in error 0% (0 of 20)",
    ]


def test_monitor_says_how_many_rules_it_judged_and_how_many_fire():
    # `monitor` names a rule that read too few calls too, not only `alerts`
    rules = [
        {"state": "firing"},
        {"state": "ok"},
        {"state": "too few calls"},
        {"state": "not read"},
        {"state": "not read"},
    ]
    snap = {**_snap(), "alerts": {"rules": rules, "fired": [], "new": []}}
    assert monitor_alerting.judged_line(snap) == (
        "  alert rules: 5 judged, 1 firing (1 with too few calls to judge, 2 not read); "
        "`alerts` lists what each read"
    )
    one = {**_snap(), "alerts": {"rules": [{"state": "too few calls"}], "fired": [], "new": []}}
    assert monitor_alerting.judged_line(one) == (
        "  alert rules: 1 judged, none firing (1 with too few calls to judge); "
        "`alerts` lists what each read"
    )
    assert monitor_alerting.judged_line(_snap()) is None  # no rule judged: nothing said
    held = {**_snap(), "alerts": {"rules": [], "fired": [], "new": [], "error": "x"}}
    assert monitor_alerting.judged_line(held) is None  # the rules file's own line says why
