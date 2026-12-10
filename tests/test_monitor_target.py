"""A Monitor target: the AVA to monitor in an org and the bot flows that carry its calls, named
with --flow or found by reading each bot flow's calls for a turn the AVA answered."""

import pytest

from test_monitor_live import ORG_ID, _bare, _project
from testing_harness import monitor_target
from testing_harness.harness.client import HarnessError
from testing_harness.monitor_target import TargetRefused

AGENT = "6f1d2c3b-4a59-4e68-9f70-8a9b0c1d2e3f"
OTHER = "11111111-2222-4333-8444-555555555555"
NOW = "2026-12-10T09:30:00Z"


def _flow(n, name=None):
    return {"id": f"flow-{n}", "name": name or f"Flow {n}", "type": "bot", "publishedVersion": "1"}


def _call(agent, session="s-1"):
    """A call as the read gives it, with one turn `agent` answered."""
    return {
        "sessionId": session,
        "conversationId": "c-" + session,
        "turns": [{"agentId": None}, {"agentId": agent}],
    }


class _Org:
    """The org's reads for `monitor-target`: the AVA, its published version, the bot flows and
    each flow's calls. Every read asked is kept in `asked`; nothing else is answered."""

    def __init__(self, flows, calls=None, *, cut=False, published="7.0", fails=()):
        self.flows, self.calls, self.cut = flows, calls or {}, cut
        self.published, self.fails, self.asked = published, set(fails), []

    def __call__(self, tool, args):
        self.asked.append((tool, dict(args)))
        if tool == "whoami":
            return {"orgId": ORG_ID, "orgName": "Acme test"}
        if tool == "get_ava":
            if args["agentId"] != AGENT:
                return {}
            pointer = {"version": self.published} if self.published else None
            return {"id": AGENT, "name": "Acme Orders", "latestProductionReadyVersion": pointer}
        if tool == "get_latest_published_version":
            return {"version": self.published, "definition": {}}
        if tool == "list_bot_flows":
            name = (args.get("name") or "").casefold()
            flows = [f for f in self.flows if name in f["name"].casefold()]
            if name:
                return {"flows": flows, "truncated": False}
            return {"flows": flows[:100] if self.cut else flows, "truncated": self.cut}
        if tool == "list_bot_flow_calls":
            if args["botFlowId"] in self.fails:
                raise HarnessError("HTTP 502")
            got = self.calls.get(args["botFlowId"], [])
            return {"calls": got, "truncated": args["botFlowId"] in getattr(self, "busy", ())}
        raise AssertionError(f"monitor-target called {tool}")

    def read(self, tool):
        return [args for name, args in self.asked if name == tool]


FLOWS = [_flow(1, "Orders line"), _flow(2, "Billing line"), _flow(3, "Orders Line (old)")]


# ---- a flow named with --flow ----


def test_a_flow_is_named_by_its_exact_id():
    org = _Org(FLOWS)
    assert monitor_target.settle(org, AGENT, ["flow-2"], NOW) == [
        {"id": "flow-2", "name": "Billing line"}
    ]
    assert org.read("list_bot_flow_calls") == []  # a named flow needs no call yet


def test_a_flow_is_named_by_its_exact_name_whatever_its_case():
    org = _Org(FLOWS)
    assert monitor_target.settle(org, AGENT, ["  orders LINE "], NOW) == [
        {"id": "flow-1", "name": "Orders line"}
    ]


def test_several_flows_are_named_each_once():
    org = _Org(FLOWS)
    found = monitor_target.settle(org, AGENT, ["flow-2", "Orders line", "billing line"], NOW)
    assert [flow["id"] for flow in found] == ["flow-2", "flow-1"]


def test_a_name_two_flows_share_is_refused_and_lists_both_with_their_ids():
    org = _Org([*FLOWS, _flow(9, "orders line")])
    with pytest.raises(TargetRefused) as refused:
        monitor_target.settle(org, AGENT, ["Orders line"], NOW)
    said = str(refused.value)
    assert said.startswith("2 bot flows are named 'Orders line': ")
    assert "Orders line (flow-1)" in said and "orders line (flow-9)" in said
    assert "Give --flow the id of the one you mean" in said


def test_an_id_wins_over_a_flow_named_like_it():
    org = _Org([*FLOWS, _flow(7, "flow-1")])
    assert monitor_target.settle(org, AGENT, ["flow-1"], NOW) == [
        {"id": "flow-1", "name": "Orders line"}
    ]


def test_a_flow_that_is_not_there_is_refused_and_lists_what_was_found():
    org = _Org(FLOWS)
    with pytest.raises(TargetRefused) as refused:
        monitor_target.settle(org, AGENT, ["Orders"], NOW)  # part of a name is no name
    said = str(refused.value)
    assert said.startswith("no bot flow has the id or the name 'Orders'.")
    assert "Orders line (flow-1), Billing line (flow-2), Orders Line (old) (flow-3)" in said
    assert "Nothing was recorded." in said
    with pytest.raises(TargetRefused, match="--flow is empty"):
        monitor_target.settle(org, AGENT, ["  "], NOW)


def test_a_flow_beyond_a_listing_cut_short_is_asked_for_by_its_name():
    many = [_flow(n) for n in range(150)]
    org = _Org(many, cut=True)
    assert monitor_target.settle(org, AGENT, ["flow 140"], NOW) == [
        {"id": "flow-140", "name": "Flow 140"}
    ]
    assert org.read("list_bot_flows") == [{}, {"name": "flow 140"}]


def test_a_listing_that_fails_is_refused():
    def org(tool, args):
        raise HarnessError("HTTP 403: missing permission")

    with pytest.raises(TargetRefused, match="the org's bot flows could not be listed"):
        monitor_target.settle(org, AGENT, ["flow-1"], NOW)


# ---- flows found by the AVA's calls ----


def test_discovery_keeps_the_flows_in_which_a_turn_was_answered_by_the_ava():
    calls = {
        "flow-1": [_call(OTHER, "a"), _call(AGENT, "b")],
        "flow-2": [_call(OTHER, "c")],
        "flow-3": [],
    }
    org, said = _Org(FLOWS, calls), []
    found = monitor_target.settle(org, AGENT, [], NOW, said.append)
    assert found == [{"id": "flow-1", "name": "Orders line"}]
    # each flow read over the last 7 days, one progress line a flow
    assert org.read("list_bot_flow_calls") == [
        {
            "botFlowId": flow["id"],
            "since": "2026-12-03T09:30:00+00:00",
            "until": "2026-12-10T09:30:00+00:00",
        }
        for flow in FLOWS
    ]
    assert said == [
        "looking for the AVA in 3 bot flows, each one's calls of the last 7 days",
        "  Orders line: 2 calls, the AVA answered there",
        "  Billing line: 1 call, none answered by the AVA",
        "  Orders Line (old): 0 calls, none answered by the AVA",
    ]


def test_discovery_keeps_every_flow_the_ava_answered_in():
    calls = {"flow-1": [_call(AGENT)], "flow-3": [_call(AGENT, "z")]}
    found = monitor_target.settle(_Org(FLOWS, calls), AGENT, [], NOW, lambda line: None)
    assert [flow["id"] for flow in found] == ["flow-1", "flow-3"]


def test_discovery_that_finds_no_flow_is_refused_and_names_the_flow_option():
    org = _Org(FLOWS, {"flow-1": [_call(OTHER)]})
    with pytest.raises(TargetRefused) as refused:
        monitor_target.settle(org, AGENT, [], NOW, lambda line: None)
    said = str(refused.value)
    assert said.startswith("no bot flow read had a call the AVA answered in the last 7 days.")
    assert "--flow <id or name>" in said and "Nothing was recorded." in said


def test_discovery_reads_at_most_80_flows_says_so_and_asks_for_the_flow_beyond():
    many = [_flow(n) for n in range(85)]
    org, said = _Org(many, {"flow-83": [_call(AGENT)]}), []
    with pytest.raises(TargetRefused, match="--flow <id or name>"):
        monitor_target.settle(org, AGENT, [], NOW, said.append)
    assert len(org.read("list_bot_flow_calls")) == monitor_target.DISCOVERY_FLOWS == 80
    assert said[0].startswith("looking for the AVA in 80 bot flows")
    assert said[-1] == (
        "  only 80 flows were read (the most one run reads is 80): a flow beyond them is named "
        "with --flow <id or name>"
    )
    # a flow found among the first 80 is kept, and the cap is still said
    org, said = _Org(many, {"flow-5": [_call(AGENT)]}), []
    assert monitor_target.settle(org, AGENT, [], NOW, said.append) == [
        {"id": "flow-5", "name": "Flow 5"}
    ]
    assert said[-1].startswith("  only 80 flows were read")


def test_a_flow_whose_read_failed_or_was_cut_short_is_said_and_never_kept():
    org, said = _Org(FLOWS, {"flow-3": [_call(OTHER)]}, fails={"flow-2"}), []
    org.busy = {"flow-3"}  # its read came back cut at the page limit, the AVA not seen
    with pytest.raises(TargetRefused) as refused:
        monitor_target.settle(org, AGENT, [], NOW, said.append)
    assert "  Billing line: could not be read (HarnessError)" in said
    assert "  Orders Line (old): 1 call read of more (its page limit), the AVA not seen" in said
    assert "Not judged: Billing line, Orders Line (old)." in str(refused.value)


# ---- the AVA, and when its target begins ----


def test_the_ava_is_read_for_its_name_and_the_version_a_call_reaches():
    assert monitor_target.read_ava(_Org(FLOWS), AGENT) == ("Acme Orders", "7.0")
    org = _Org(FLOWS, published=None)
    assert monitor_target.read_ava(org, AGENT) == (
        "Acme Orders",
        None,
    )  # never published: no refusal
    assert org.read("get_latest_published_version") == []


def test_an_ava_the_org_does_not_have_is_refused():
    with pytest.raises(TargetRefused, match=f"AVA {OTHER} could not be read"):
        monitor_target.read_ava(_Org(FLOWS), OTHER)
    with pytest.raises(TargetRefused, match="not a valid AVA id"):
        monitor_target.read_ava(_Org(FLOWS), "orders")


def test_a_target_begins_a_week_back_or_on_the_day_given_at_midnight_utc():
    assert monitor_target.since_of(None, NOW) == "2026-12-03T00:00:00Z"
    assert monitor_target.since_of("2026-12-03", NOW) == "2026-12-03T00:00:00Z"
    assert monitor_target.since_of("2026-12-10", NOW) == "2026-12-10T00:00:00Z"
    with pytest.raises(TargetRefused, match="YYYY-MM-DD"):
        monitor_target.since_of("last week", NOW)
    with pytest.raises(TargetRefused, match="after today"):
        monitor_target.since_of("2026-12-11", NOW)


def test_the_record_holds_the_ava_its_flows_the_org_and_the_start():
    flows = [{"id": "flow-1", "name": "Orders line", "type": "bot"}]
    assert monitor_target.target_evidence(AGENT, "Acme Orders", "7.0", flows, ORG_ID, NOW) == {
        "agentId": AGENT,
        "agentName": "Acme Orders",
        "version": "7.0",
        "flows": [{"id": "flow-1", "name": "Orders line"}],
        "orgId": ORG_ID,
        "since": NOW,
    }


def test_a_lane_with_no_start_in_its_target_begins_when_the_target_was_recorded():
    project = _bare().with_ava("orders", "Acme Orders")
    project, record = project.append(
        ava="orders",
        org="test",
        stage=monitor_target.MONITOR_TARGET_STAGE,
        passed=True,
        evidence={"agentId": AGENT, "flows": [{"id": "flow-1", "name": "Orders line"}]},
        at="2026-12-01T08:00:00Z",
    )
    assert monitor_target.lane_of(project, "test").since == record.at
    assert monitor_target.lane_of(_project(), "live") is None  # an org with no target
