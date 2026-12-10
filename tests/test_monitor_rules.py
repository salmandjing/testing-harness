"""The Monitor's alert rules: the rules are the Monitor's settings, kept in
.state/monitor-rules.json and written only by the `alerts` command, whole; each refusal says why
in plain words."""

import json

import pytest

from test_monitor_live import _project
from testing_harness import cli, cli_monitor, monitor_rules
from testing_harness.monitor_conversations import DETAIL_FINISHED, DETAIL_HUNG_UP_BEFORE
from testing_harness.monitor_status import RATE_MIN_CALLS

AT = "2026-11-26T12:00:00+00:00"


def test_a_rule_reads_its_metric_op_and_value_with_the_defaults():
    rule = monitor_rules.parse("contained < 70", window="24h")
    assert rule == {
        "metric": "contained",
        "op": "<",
        "value": 70,
        "window": "24h",
        "severity": "watch",
        "minCalls": RATE_MIN_CALLS,
        "cooldown": 60,
        "name": "contained under 70%",
    }


def test_a_percent_may_say_its_sign_and_seconds_their_unit_and_spaces_are_optional():
    assert monitor_rules.parse("abandoned>=12.5%", window="1h")["value"] == 12.5
    timed = monitor_rules.parse("response > 3s", window="1h")
    assert (timed["value"], timed["minCalls"], timed["name"]) == (3, None, "response over 3 s")


def test_a_count_rule_has_no_minimum_and_its_options_are_kept():
    rule = monitor_rules.parse(
        "errors > 0", window="1h", severity="act", cooldown="15", name="  Errors now  "
    )
    assert (rule["minCalls"], rule["severity"], rule["cooldown"], rule["name"]) == (
        None,
        "act",
        15,
        "Errors now",
    )
    assert monitor_rules.parse("calls < 1", window="1h")["name"] == "calls under 1"


@pytest.mark.parametrize(
    ("text", "options", "said"),
    [
        ("containment < 70", {}, "unknown metric 'containment': the metrics are contained,"),
        ("contained < many", {}, "'many' is not a number"),
        ("contained < nan", {}, "'nan' is not a number"),
        ("contained < 120", {}, "a percent is from 0 to 100: got 120"),
        ("contained < -1", {}, "a percent is from 0 to 100: got -1"),
        ("errors > 2.5", {}, "a count is a whole number of 0 or more: got 2.5"),
        ("response > -1", {}, "seconds are 0 or more: got -1"),
        ("errors > 1%", {}, "'1%' is not a number"),
        ("contained = 70", {}, "the op is one of <, <=, >, >=: got '='"),
        ("contained", {}, 'takes "<metric> <op> <value>", like "contained < 70": got'),
        ("contained < 70", {"window": "2h"}, "--window 2h is not offered: 1h, 24h or 7d"),
        ("contained < 70", {"window": None}, "--add needs --window: 1h, 24h or 7d"),
        ("contained < 70", {"severity": "high"}, "--severity is watch or act: got 'high'"),
        ("contained < 70", {"min_calls": "0"}, "--min-calls is a whole number of calls, at"),
        ("contained < 70", {"min_calls": "ten"}, "--min-calls is a whole number of calls, at"),
        ("errors > 0", {"min_calls": "5"}, "--min-calls is for a percent rule: errors is a"),
        ("response > 3", {"min_calls": "5"}, "--min-calls is for a percent rule: response is"),
        ("contained < 70", {"cooldown": "-5"}, "--cooldown is whole minutes, 0 or more"),
        ("contained < 70", {"name": "   "}, "--name needs words"),
        ("contained < 70", {"name": "a\nb"}, "--name is one line"),
        ("contained < 70", {"name": "x" * 81}, "--name is at most 80 characters"),
    ],
)
def test_every_wrong_rule_is_refused_with_its_reason(text, options, said):
    given = {"window": "24h", **options}
    with pytest.raises(ValueError, match=None) as refused:
        monitor_rules.parse(text, **given)
    assert said in str(refused.value)


def test_rules_are_numbered_in_order_and_a_number_is_never_given_twice():
    held = monitor_rules.empty()
    held, first = monitor_rules.add(held, monitor_rules.parse("contained < 70", window="24h"), AT)
    held, second = monitor_rules.add(held, monitor_rules.parse("errors > 0", window="1h"), AT)
    assert (first["id"], second["id"], first["added"]) == ("r1", "r2", AT)
    held, gone = monitor_rules.remove(held, "r2")
    held, third = monitor_rules.add(held, monitor_rules.parse("calls < 1", window="1h"), AT)
    assert gone["id"] == "r2" and third["id"] == "r3"
    assert [r["id"] for r in held["rules"]] == ["r1", "r3"]


def test_adding_and_removing_never_change_the_rules_given():
    held = monitor_rules.empty()
    after, _ = monitor_rules.add(held, monitor_rules.parse("errors > 0", window="1h"), AT)
    assert held == monitor_rules.empty() and len(after["rules"]) == 1
    monitor_rules.remove(after, "r1")
    assert len(after["rules"]) == 1


def test_a_rule_that_says_what_one_already_says_is_refused():
    held, _ = monitor_rules.add(
        monitor_rules.empty(), monitor_rules.parse("contained < 70", window="24h"), AT
    )
    again = monitor_rules.parse("contained<70%", window="24h", severity="act", name="Other")
    with pytest.raises(ValueError, match="rule r1 already says that: contained under 70%"):
        monitor_rules.add(held, again, AT)
    monitor_rules.add(held, monitor_rules.parse("contained < 70", window="1h"), AT)


def test_removing_a_rule_that_is_not_there_names_the_ones_that_are():
    with pytest.raises(ValueError, match="no rule 'r9': there are no rules yet"):
        monitor_rules.remove(monitor_rules.empty(), "r9")
    held, _ = monitor_rules.add(
        monitor_rules.empty(), monitor_rules.parse("errors > 0", window="1h"), AT
    )
    with pytest.raises(ValueError, match="no rule 'r9': the rules are r1"):
        monitor_rules.remove(held, "r9")


def test_the_rules_file_is_written_whole_beside_the_kept_calls_and_read_back(tmp_path):
    assert monitor_rules.read(tmp_path) == monitor_rules.empty()
    held, _ = monitor_rules.add(
        monitor_rules.empty(), monitor_rules.parse("errors > 0", window="1h"), AT
    )
    written = monitor_rules.write(tmp_path, held)
    assert written == tmp_path / ".state" / "monitor-rules.json"
    assert monitor_rules.read(tmp_path) == held
    assert [p.name for p in written.parent.iterdir()] == ["monitor-rules.json"]


def test_a_rules_file_that_is_not_one_stops_the_read_and_names_it(tmp_path):
    (tmp_path / ".state").mkdir()
    target = tmp_path / ".state" / "monitor-rules.json"
    for text in ("{not json", '{"version": 1, "next": 1, "rules": [{"metric": "x"}]}', "[]"):
        target.write_text(text)
        with pytest.raises(ValueError, match="monitor-rules.json is not the Monitor's alert rules"):
            monitor_rules.read(tmp_path)


def test_a_rule_is_said_as_its_condition_and_window():
    rule = monitor_rules.parse("tool-failures >= 10", window="7d")
    assert monitor_rules.condition(rule) == "tool calls failed at least 10%"
    assert monitor_rules.window_words("7d") == "the last 7 days"
    assert monitor_rules.described(rule) == "tool calls failed at least 10% over the last 7 days"
    slow = monitor_rules.parse("slow-turns <= 5", window="1h")
    assert monitor_rules.condition(slow) == "turns over their limit at most 5%"


# ---- the command ----


def _project_file(tmp_path):
    path = tmp_path / "ACME-01" / "project.json"
    path.parent.mkdir()
    path.write_text(json.dumps(_project().to_dict()))
    return path


def _alerts(path, *args):
    return cli.main([str(path), "alerts", *args])


def test_alerts_adds_lists_and_removes_a_rule_and_writes_only_the_rules_file(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(cli_monitor, "_now", lambda: AT)
    path = _project_file(tmp_path)
    project = path.read_text()
    assert _alerts(path, "--add", "contained < 70", "--window", "24h", "--severity", "act") == 0
    assert "added r1: contained under 70% over the last 24 hours (act)" in capsys.readouterr().out
    assert path.read_text() == project
    assert {p.name for p in (path.parent / ".state").iterdir()} == {"monitor-rules.json"}
    assert _alerts(path) == 0
    listed = capsys.readouterr().out
    assert "r1  contained under 70% over the last 24 hours" in listed
    assert "not judged yet: the next monitor judges it" in listed
    assert "No alert has fired yet." in listed
    assert _alerts(path, "--remove", "r1") == 0
    assert "removed r1: contained under 70% over the last 24 hours" in capsys.readouterr().out
    assert monitor_rules.read(path.parent)["rules"] == []


def test_alerts_with_no_rules_says_how_to_add_one(tmp_path, capsys):
    path = _project_file(tmp_path)
    assert _alerts(path) == 0
    said = capsys.readouterr().out
    assert said.startswith("No rules yet. Add one:")
    assert 'th ACME-01 alerts --add "contained < 70" --window 24h' in said


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (("--add", "nope < 1", "--window", "1h"), "unknown metric 'nope'"),
        (("--add", "contained < x", "--window", "1h"), "'x' is not a number"),
        (("--add", "contained < 101", "--window", "1h"), "a percent is from 0 to 100"),
        (("--add", "contained < 70", "--window", "3d"), "--window 3d is not offered"),
        (("--add", "contained < 70"), "--add needs --window"),
        (("--remove", "r4"), "no rule 'r4'"),
        (("--add", "errors > 0", "--window", "1h", "--remove", "r1"), "one at a time"),
        (("--window", "1h"), "--window goes with --add"),
        (("--name", "x"), "--name goes with --add"),
    ],
)
def test_the_command_refuses_each_wrong_ask_and_writes_nothing(tmp_path, capsys, args, said):
    path = _project_file(tmp_path)
    assert _alerts(path, *args) == 2
    assert said in capsys.readouterr().err
    assert not (path.parent / ".state" / "monitor-rules.json").exists()


def test_the_command_refuses_a_rule_identical_to_one_that_exists(tmp_path, capsys):
    path = _project_file(tmp_path)
    assert _alerts(path, "--add", "errors > 0", "--window", "1h") == 0
    assert _alerts(path, "--add", "errors > 0", "--window", "1h", "--severity", "act") == 2
    assert "rule r1 already says that" in capsys.readouterr().err
    assert len(monitor_rules.read(path.parent)["rules"]) == 1


def test_the_command_never_connects_to_an_org(tmp_path, monkeypatch):
    def refused(*args, **kwargs):
        raise AssertionError("alerts connected to an org")

    monkeypatch.setattr(cli, "connect", refused)
    path = _project_file(tmp_path)
    assert _alerts(path, "--add", "calls < 1", "--window", "1h") == 0
    assert _alerts(path) == 0


def test_a_rules_words_for_how_a_call_ended_are_the_monitors_own():
    """One label: a call the bot flow's exit closed finished with the AVA, as the tiles, the list
    and the timeline say it."""
    assert monitor_rules.METRIC_WORDS["finished"] == DETAIL_FINISHED
    assert monitor_rules.METRIC_WORDS["abandoned"] == DETAIL_HUNG_UP_BEFORE
    assert monitor_rules.parse("finished < 30", window="24h")["name"].startswith(DETAIL_FINISHED)
