"""The Monitor's commands through the command line: `monitor-target`, `monitor`, `alerts` and
`facts`, against a fake org. No test reaches a live org or reads a credentials file."""

import json
import sys
import types

import pytest

from test_monitor_calls import _raw_call
from test_monitor_live import LINE_FLOW, ORG_ID, _bare, _project, _target
from test_monitor_target import AGENT, FLOWS, OTHER, _call, _Org
from test_monitor_voice import _CLOCK, T1, _file, _setup
from testing_harness import cli, cli_monitor, monitor, monitor_calls, monitor_target
from testing_harness.project import load

NOW = "2026-12-10T09:30:00Z"
_REPAGE = cli_monitor._repage  # the real one: the shared setup leaves the page unwritten


def _run(path, *args):
    return cli.main([str(path), *args])


def _targeted(tmp_path, monkeypatch, org, *args, project=None):
    """`monitor-target --ava orders --agent-id AGENT` with `args`, against `org`, at NOW."""
    path = _file(tmp_path, project or _bare())
    _setup(monkeypatch, org, NOW)
    code = _run(path, "monitor-target", "--ava", "orders", "--agent-id", AGENT, *args)
    return path, code


# ---- what the commands are ----


def test_the_monitor_brings_its_four_commands_and_their_options():
    top, table = cli.parser()
    assert {"monitor-target", "monitor", "alerts", "facts"} <= set(table)
    assert set(cli_monitor.COMMANDS) == {"monitor-target", "monitor", "alerts", "facts"}
    args = top.parse_args(
        ["P", "monitor-target", "--ava", "a", "--agent-id", "x", "--flow", "f", "--flow", "g"]
    )
    assert (args.flow, args.since, args.org) == (["f", "g"], None, None)
    args = top.parse_args(["P", "monitor", "--org", "main", "--watch", "5"])
    assert (args.org, args.watch, args.milestone) == ("main", "5", "on request")
    args = top.parse_args(["P", "facts", "--cost-per-person-call", "6.50", "--currency", "USD"])
    assert (args.cost_per_person_call, args.cost_per_ava_call, args.currency) == (
        "6.50",
        None,
        "USD",
    )
    args = top.parse_args(["P", "alerts", "--add", "contained < 70", "--window", "24h"])
    assert (args.add, args.window, args.remove) == ("contained < 70", "24h", None)


# ---- monitor-target ----


def test_monitor_target_records_the_ava_and_its_named_flow_and_writes_nothing_to_the_org(
    tmp_path, monkeypatch, capsys
):
    org = _Org(FLOWS)
    path, code = _targeted(tmp_path, monkeypatch, org, "--flow", "Billing line")
    assert code == 0
    project = load(path)
    assert project.avas == {"orders": "Acme Orders"}
    (record,) = project.records
    assert (record.stage, record.ava, record.org, record.status) == (
        "Monitor target",
        "orders",
        "test",
        "pass",
    )
    assert record.evidence == {
        "agentId": AGENT,
        "agentName": "Acme Orders",
        "version": "7.0",
        "flows": [{"id": "flow-2", "name": "Billing line"}],
        "orgId": ORG_ID,
        "since": "2026-12-03T00:00:00Z",
    }
    assert {tool for tool, _ in org.asked} == {
        "whoami",
        "get_ava",
        "get_latest_published_version",
        "list_bot_flows",
    }
    out = capsys.readouterr().out
    assert f"Monitor target: orders in test is Acme Orders ({AGENT}), published version 7.0" in out
    assert "  bot flow: Billing line (flow-2)" in out
    assert "  calls are read from 2026-12-03T00:00:00Z" in out
    assert "read only: nothing in the org was changed" in out
    lane = monitor_target.lane_of(project, "test")
    assert (lane.flows, lane.agents, lane.since) == (
        ("flow-2",),
        {AGENT: "orders"},
        "2026-12-03T00:00:00Z",
    )


def test_monitor_target_finds_the_flow_by_the_avas_calls_and_says_each_flow_it_read(
    tmp_path, monkeypatch, capsys
):
    org = _Org(FLOWS, {"flow-1": [_call(AGENT)], "flow-2": [_call(OTHER)]})
    path, code = _targeted(tmp_path, monkeypatch, org, "--since", "2026-12-05")
    assert code == 0
    (record,) = load(path).records
    assert record.evidence["flows"] == [{"id": "flow-1", "name": "Orders line"}]
    assert record.evidence["since"] == "2026-12-05T00:00:00Z"
    out = capsys.readouterr().out
    assert "  Orders line: 1 call, the AVA answered there" in out
    assert "  Billing line: 1 call, none answered by the AVA" in out


@pytest.mark.parametrize(
    ("args", "calls", "said"),
    [
        ((), {}, "no bot flow read had a call the AVA answered in the last 7 days."),
        (("--flow", "nope"), {}, "no bot flow has the id or the name 'nope'."),
        (("--flow", "flow-1", "--since", "soon"), {}, "--since takes a day as YYYY-MM-DD"),
    ],
)
def test_a_target_that_cannot_be_settled_is_refused_and_records_nothing(
    tmp_path, monkeypatch, capsys, args, calls, said
):
    path, code = _targeted(tmp_path, monkeypatch, _Org(FLOWS, calls), *args)
    assert code == 2
    assert f"refused: {said}" in capsys.readouterr().err
    held = load(path)
    assert held.records == () and held.avas == {}


def test_an_ava_with_no_published_version_is_recorded_all_the_same(tmp_path, monkeypatch, capsys):
    org = _Org(FLOWS, published=None)
    path, code = _targeted(tmp_path, monkeypatch, org, "--flow", "flow-1")
    assert code == 0
    assert load(path).records[0].evidence["version"] is None
    assert "no published version yet" in capsys.readouterr().out


def test_targeting_a_key_again_replaces_its_target_and_keeps_its_name(tmp_path, monkeypatch):
    org = _Org(FLOWS)
    path, code = _targeted(tmp_path, monkeypatch, org, "--flow", "flow-1")
    assert code == 0
    _CLOCK["now"] = "2026-12-11T10:00:00Z"
    again = ["monitor-target", "--ava", "orders", "--agent-id", AGENT, "--flow", "flow-2"]
    assert _run(path, *again, "--flow", "flow-3") == 0
    project = load(path)
    assert [r.attempt for r in project.records] == [1, 2] and project.avas == {
        "orders": "Acme Orders"
    }
    lane = monitor_target.lane_of(project, "test")
    assert lane.flows == ("flow-2", "flow-3") and lane.since == "2026-12-04T00:00:00Z"


def test_a_second_ava_in_the_org_joins_the_lane(tmp_path, monkeypatch):
    project = _project()  # already monitors `orders` on LINE_FLOW
    org = _Org(FLOWS)
    path = _file(tmp_path, project)
    _setup(monkeypatch, org, NOW)
    assert (
        _run(path, "monitor-target", "--ava", "billing", "--agent-id", AGENT, "--flow", "flow-2")
        == 0
    )
    lane = monitor_target.lane_of(load(path), "test")
    assert lane.flows == (LINE_FLOW, "flow-2")
    assert lane.agents == {"8b199781-58db-57e8-aeb7-6e5d579dd2a1": "orders", AGENT: "billing"}


def test_a_key_that_is_no_key_is_refused_before_the_org_is_asked(tmp_path, monkeypatch, capsys):
    org = _Org(FLOWS)
    path = _file(tmp_path, _bare())
    _setup(monkeypatch, org, NOW)
    assert _run(path, "monitor-target", "--ava", "my orders", "--agent-id", AGENT) == 2
    assert "AVA key 'my orders' must be" in capsys.readouterr().err
    assert org.asked == []


# ---- monitor ----


class _TwoFlows:
    """An org whose two flows each hold one call, answered by the AVA that flow carries."""

    def __init__(self):
        self.asked = []

    def __call__(self, tool, args):
        self.asked.append((tool, dict(args)))
        if tool == "whoami":
            return {"orgId": ORG_ID, "orgName": "Acme test"}
        if tool == "list_bot_flow_calls":
            flow = args["botFlowId"]
            agent = "8b199781-58db-57e8-aeb7-6e5d579dd2a1" if flow == LINE_FLOW else "agent-billing"
            call = _raw_call(session=f"s-{flow}", conversation=f"c-{flow}")
            turns = [{**turn, "agentId": agent} for turn in call["turns"]]
            return {"calls": [{**call, "turns": turns}], "truncated": False}
        if tool == "get_ava_window_metrics":
            held = {"turns": 2, "exits": [], "guardrails": []}
            return {"sessions": {f"s-{LINE_FLOW}": held, "s-flow-billing": held}}
        if tool == "get_limits":
            return {"limits": []}
        if tool == "get_ava_turn_peak":
            return {"busiestMinute": None, "busiestDay": None}
        raise AssertionError(f"monitor called {tool}")


def test_monitor_reads_every_flow_of_two_avas_as_one_lane(tmp_path, monkeypatch, capsys):
    project = _target(_project(), "billing", "agent-billing", ["flow-billing"])
    org = _TwoFlows()
    _setup(monkeypatch, org)
    path = _file(tmp_path, project)
    assert _run(path, "monitor") == 0
    read = [args["botFlowId"] for tool, args in org.asked if tool == "list_bot_flow_calls"]
    assert read == [LINE_FLOW, "flow-billing"]
    (metrics,) = [args for tool, args in org.asked if tool == "get_ava_window_metrics"]
    assert metrics["agentIds"] == ["8b199781-58db-57e8-aeb7-6e5d579dd2a1", "agent-billing"]
    assert {c["sessionId"]: c["ava"] for c in monitor_calls.read(tmp_path)} == {
        f"s-{LINE_FLOW}": "orders",
        "s-flow-billing": "billing",
    }
    snap = json.loads((tmp_path / "monitor.json").read_text())
    assert snap["window"]["avas"] == ["billing", "orders"] and snap["window"]["calls"] == 2
    assert [row["ava"] for row in snap["analytics"]["byAva"]] == ["billing", "orders"]
    assert snap["recount"]["differs"] == []
    assert "2 of 2 calls contained" in capsys.readouterr().out


def test_a_production_orgs_lane_judges_the_last_24_hours(tmp_path, monkeypatch):
    org = _TwoFlows()
    _setup(monkeypatch, org)
    path = _file(tmp_path, _project(purpose="production"))
    assert _run(path, "monitor") == 0
    snap = json.loads((tmp_path / "monitor.json").read_text())
    assert (snap["lane"], snap["window"]["judged"]) == ("production", "the last 24 hours")
    # the call started on 25 Nov, over 24 hours before the snapshot: kept, not judged
    assert (snap["window"]["calls"], snap["window"]["judgedCalls"]) == (1, 0)
    assert snap["status"]["why"].startswith("No call in the last 24 hours (1 kept")


def test_monitor_names_the_org_when_the_project_has_several(tmp_path, monkeypatch, capsys):
    project = _project()
    other = type(project.orgs["test"])(purpose="production", org_id=ORG_ID, name="Acme live")
    path = _file(tmp_path, project.with_org("live", other))
    _setup(monkeypatch, _TwoFlows())
    assert _run(path, "monitor") == 2
    assert "name one with --org" in capsys.readouterr().err
    assert _run(path, "monitor", "--org", "live") == 2  # that org has no target yet
    assert "no Monitor target in org live" in capsys.readouterr().err
    assert _run(path, "monitor", "--org", "test") == 0


def _page(monkeypatch, render):
    """Stand in for the page module with one whose `render` is this."""
    module = types.ModuleType("testing_harness.page")
    module.render = render
    monkeypatch.setitem(sys.modules, "testing_harness.page", module)
    monkeypatch.setattr("testing_harness.page", module, raising=False)


def test_monitor_writes_the_page_after_the_snapshot(tmp_path, monkeypatch):
    seen = []
    path = _file(tmp_path, _project())
    _setup(monkeypatch, _TwoFlows())
    monkeypatch.setattr(cli_monitor, "_repage", _REPAGE)
    _page(monkeypatch, lambda folder: seen.append((folder, (folder / "monitor.json").exists())))
    assert _run(path, "monitor") == 0
    assert seen == [(tmp_path, True)]  # once, after monitor.json was written


def test_monitor_says_the_status_and_exits_0_when_only_the_page_failed(
    tmp_path, monkeypatch, capsys
):
    def fail(folder):
        raise OSError("read-only folder")

    path = _file(tmp_path, _project())
    _setup(monkeypatch, _TwoFlows())
    monkeypatch.setattr(cli_monitor, "_repage", _REPAGE)
    _page(monkeypatch, fail)
    assert _run(path, "monitor") == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("Healthy:")
    assert "monitor: the page was not written (read-only folder)" in captured.err
    assert monitor.read(tmp_path)["status"]["word"] == "Healthy"


def test_monitor_works_before_there_is_a_page_to_write(tmp_path, monkeypatch, capsys):
    path = _file(tmp_path, _project())
    _setup(monkeypatch, _TwoFlows())
    monkeypatch.setattr(cli_monitor, "_repage", _REPAGE)
    monkeypatch.setitem(sys.modules, "testing_harness.page", None)  # importing it fails
    monkeypatch.delattr("testing_harness.page", raising=False)
    assert _run(path, "monitor") == 0
    assert capsys.readouterr().err == ""


# ---- facts ----


def test_facts_records_the_two_costs_and_the_currency_and_the_snapshot_reads_them(
    tmp_path, monkeypatch, capsys
):
    path = _file(tmp_path, _project())
    assert _run(path, "facts") == 0
    said = capsys.readouterr().out
    assert "a call a person handles: not recorded" in said
    assert "The value estimate needs both" in said
    given = ["--cost-per-person-call", "6.50", "--cost-per-ava-call", "0.40", "--currency", "EUR"]
    assert _run(path, "facts", *given) == 0
    assert load(path).facts == {
        "costPerPersonCall": "6.50",
        "costPerAvaCall": "0.40",
        "costCurrency": "EUR",
    }
    said = capsys.readouterr().out
    assert (
        "a call a person handles: 6.50 EUR" in said and "a call the AVA handles: 0.40 EUR" in said
    )
    _setup(monkeypatch, _TwoFlows(), T1)
    assert _run(path, "monitor") == 0
    value = json.loads((tmp_path / "monitor.json").read_text())["analytics"]["windows"][2]["value"]
    assert (value["personCost"], value["avaCost"], value["currency"]) == ("6.50", "0.40", "EUR")
    assert value["tooFew"] == {"calls": 1, "of": 20}  # an estimate only from 20 calls


@pytest.mark.parametrize(
    ("option", "value", "said"),
    [
        ("--cost-per-person-call", "-1", "costPerPersonCall takes an amount like 6.50"),
        ("--cost-per-person-call", "$6.50", "costPerPersonCall takes an amount like 6.50"),
        ("--cost-per-ava-call", "forty cents", "costPerAvaCall takes an amount like 6.50"),
        ("--cost-per-person-call", "9" * 29, "costPerPersonCall takes an amount like 6.50"),
        ("--cost-per-person-call", "1.123456", "costPerPersonCall takes an amount like 6.50"),
        ("--currency", "euro", "--currency takes a three-letter code in capitals"),
        ("--currency", "eur", "--currency takes a three-letter code in capitals"),
    ],
)
def test_a_cost_fact_is_refused_unless_it_is_an_amount_or_a_currency_code(
    tmp_path, capsys, option, value, said
):
    path = _file(tmp_path, _project())
    assert _run(path, "facts", f"{option}={value}") == 2
    assert said in capsys.readouterr().err
    assert load(path).facts == {}


def test_one_fact_is_changed_without_the_others_and_an_empty_one_is_removed(tmp_path, capsys):
    path = _file(
        tmp_path, _project().with_facts({"costPerPersonCall": "6.50", "costCurrency": "EUR"})
    )
    assert _run(path, "facts", "--cost-per-ava-call", "0") == 0
    assert load(path).facts == {
        "costPerPersonCall": "6.50",
        "costCurrency": "EUR",
        "costPerAvaCall": "0",
    }
    assert _run(path, "facts", "--currency=") == 0
    assert "costCurrency" not in load(path).facts


# ---- a project that is not there ----


@pytest.mark.parametrize("command", [["monitor"], ["alerts"], ["facts"]])
def test_a_command_with_no_project_is_refused(tmp_path, capsys, command):
    assert _run(tmp_path / "project.json", *command) == 2
    assert "no project at" in capsys.readouterr().err


def test_moving_a_target_earlier_forgets_the_read_points_so_the_span_is_read(
    tmp_path, monkeypatch, capsys
):
    org = _Org(FLOWS)
    path, code = _targeted(tmp_path, monkeypatch, org, "--flow", "flow-1")
    assert code == 0
    lane = monitor_target.lane_of(load(path), "test")
    monitor_calls.write_state(tmp_path, lane, {"to": NOW, "read": NOW, "gaps": []})
    assert monitor_calls.read_state(tmp_path, lane)["to"] == NOW
    again = ["monitor-target", "--ava", "orders", "--agent-id", AGENT, "--flow", "flow-1"]

    assert _run(path, *again, "--since", "2026-12-01") == 0

    moved = monitor_target.lane_of(load(path), "test")
    assert moved.since.startswith("2026-12-01")
    assert monitor_calls.read_state(tmp_path, moved).get("to") != NOW
    assert "reads these flows again" in capsys.readouterr().out


def test_targeting_again_without_moving_earlier_keeps_the_read_points(tmp_path, monkeypatch):
    org = _Org(FLOWS)
    path, _ = _targeted(tmp_path, monkeypatch, org, "--flow", "flow-1")
    lane = monitor_target.lane_of(load(path), "test")
    monitor_calls.write_state(tmp_path, lane, {"to": NOW, "read": NOW, "gaps": []})
    _CLOCK["now"] = "2026-12-11T10:00:00Z"

    assert (
        _run(path, "monitor-target", "--ava", "orders", "--agent-id", AGENT, "--flow", "flow-1")
        == 0
    )

    assert monitor_calls.read_state(tmp_path, lane)["to"] == NOW
