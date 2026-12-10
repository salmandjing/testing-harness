"""The lane the Monitor reads in an org, built from the project's Monitor targets, and the
helpers the Monitor's other tests build a project with."""

from testing_harness import monitor_target
from testing_harness.project import Org, Project

ORG_ID = "0f1e2d3c-4b5a-4978-8695-a4b3c2d1e0f9"
LINE_FLOW = "flow-line-orders"
SINCE = "2026-11-17T10:00:00Z"


def _target(project, ava, agent, flows, *, org="test", since=SINCE, at=SINCE, version="4.0"):
    """The project with one more Monitor target: `ava` is the AVA `agent`, carried by `flows`."""
    name = f"Acme {ava.title()}"
    if ava not in project.avas:
        project = project.with_ava(ava, name)
    evidence = monitor_target.target_evidence(
        agent,
        name,
        version,
        [{"id": flow, "name": f"{flow} (bot)"} for flow in flows],
        project.orgs[org].org_id,
        since,
    )
    project, _ = project.append(
        ava=ava,
        org=org,
        stage=monitor_target.MONITOR_TARGET_STAGE,
        passed=True,
        evidence=evidence,
        at=at,
    )
    return project


def _bare(purpose="test", region=""):
    """A project with one org, `test`, and no Monitor target yet."""
    org = Org(purpose=purpose, org_id=ORG_ID, region=region, name="Acme test")
    return Project(id="ACME-01", brand="Acme", created=SINCE, orgs={"test": org})


def _project(purpose="test", region=""):
    """A project whose org `test` monitors one AVA, `orders`, on one bot flow."""
    return _target(
        _bare(purpose, region), "orders", "8b199781-58db-57e8-aeb7-6e5d579dd2a1", [LINE_FLOW]
    )


def test_no_target_no_lane():
    assert monitor_target.lane_of(_bare(), "test") is None


def test_a_target_in_a_test_org_makes_a_test_lane_from_its_start():
    lane = monitor_target.lane_of(_project(), "test")
    assert (lane.kind, lane.org, lane.flows) == ("test-line", "test", (LINE_FLOW,))
    assert lane.since == SINCE
    assert lane.agents == {"8b199781-58db-57e8-aeb7-6e5d579dd2a1": "orders"}


def test_a_target_in_a_production_org_makes_a_production_lane():
    lane = monitor_target.lane_of(_project(purpose="production"), "test")
    assert lane.kind == "production"


def test_two_avas_in_one_org_make_one_lane_of_both_their_flows():
    project = _target(
        _project(),
        "billing",
        "agent-billing",
        ["flow-billing", LINE_FLOW],
        since="2026-11-15T00:00:00Z",
        at="2026-11-20T09:00:00Z",
    )
    lane = monitor_target.lane_of(project, "test")
    assert lane.flows == (LINE_FLOW, "flow-billing")  # each flow once, in the targets' order
    assert lane.agents == {
        "8b199781-58db-57e8-aeb7-6e5d579dd2a1": "orders",
        "agent-billing": "billing",
    }
    assert lane.since == "2026-11-15T00:00:00Z"  # the earliest target's start


def test_a_target_in_another_org_is_not_in_this_orgs_lane():
    project = _project()
    other = Org(purpose="production", org_id="9" * 8 + ORG_ID[8:], name="Acme live")
    project = project.with_org("live", other)
    project = _target(project, "billing", "agent-billing", ["flow-billing"], org="live")
    assert monitor_target.lane_of(project, "test").agents == {
        "8b199781-58db-57e8-aeb7-6e5d579dd2a1": "orders"
    }
    live = monitor_target.lane_of(project, "live")
    assert (live.kind, live.flows, live.agents) == (
        "production",
        ("flow-billing",),
        {"agent-billing": "billing"},
    )


def test_targeting_a_key_again_replaces_its_target():
    project = _target(
        _project(),
        "orders",
        "agent-orders-2",
        ["flow-new"],
        since="2026-11-21T00:00:00Z",
        at="2026-11-21T08:00:00Z",
    )
    lane = monitor_target.lane_of(project, "test")
    assert (lane.flows, lane.agents) == (("flow-new",), {"agent-orders-2": "orders"})
    assert lane.since == "2026-11-21T00:00:00Z"
    assert len(monitor_target.targets(project, "test")) == 1


def test_a_failed_target_record_is_not_a_target():
    project = _bare().with_ava("orders", "Acme Orders")
    project, _ = project.append(
        ava="orders",
        org="test",
        stage=monitor_target.MONITOR_TARGET_STAGE,
        passed=False,
        evidence={
            "agentId": "8b199781-58db-57e8-aeb7-6e5d579dd2a1",
            "flows": [{"id": LINE_FLOW, "name": "x"}],
        },
        at=SINCE,
    )
    assert monitor_target.lane_of(project, "test") is None
