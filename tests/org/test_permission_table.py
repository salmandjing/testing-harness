"""The stored permission table against the tools themselves: every tool is run against a fake
org, and what it sends must be what the table lists for it, no more and no less. A new request
cannot go unlisted, and a tool cannot claim a permission it has no use for."""

from __future__ import annotations

import re

import pytest

from testing_harness.org import dispatch
from testing_harness.org.config import load_config
from testing_harness.org.permissions import grants, table
from testing_harness.org.tools import observability

from . import canned_org as org

TABLE = table.load()
API_HOST = load_config(env={}).api_base.removeprefix("https://")
# The sends that do not go through the API client, by the host they reach.
SENDS = {
    org.FILES_HOST: "SEND genesys.observability.LiveObservabilityApi.download",
    org.STATUS_HOST: "SEND tools.calls.run_get_genesys_status",
}


def _pattern(key: str) -> re.Pattern:
    method, path = key.split(" ", 1)
    parts = [r"[^/]+" if part == "{}" else re.escape(part) for part in path.split("/")]
    return re.compile(f"^{method} {'/'.join(parts)}$")


def _operation(method: str, path: str) -> str:
    """The table's operation for a request: the one whose path fits, an id standing for each
    `{}`; of several that fit, the one with the most parts written out."""
    sent = f"{method} {path}"
    fits = [
        key for key in TABLE.operations if not key.startswith("SEND ") and _pattern(key).match(sent)
    ]
    assert fits, f"the table lists no operation for {sent}"
    return max(fits, key=lambda key: sum(part != "{}" for part in key.split("/")))


@pytest.fixture
def sent_by_tool(fake_org, monkeypatch) -> dict[str, set[str]]:
    """Each tool's operations, from running it: every request it sent, as the table names it."""
    monkeypatch.setattr(observability, "POLL_SECONDS", 0)  # no waiting on a fake job
    requests = fake_org(org.answers)
    sent: dict[str, set[str]] = {name: set() for name in dispatch.TOOLS}
    for tool, args in org.CALLS:
        before = len(requests)
        dispatch.call(tool, args)
        for request in requests[before:]:
            host, path = request.url.host, request.url.path
            if path.endswith("/oauth/token"):
                continue  # the token: every tool's, and no permission of its own
            if host in SENDS:
                sent[tool].add(SENDS[host])
            else:
                assert host == API_HOST, f"{tool} sent a request to {host}"
                sent[tool].add(_operation(request.method, path))
    return sent


def test_the_table_lists_exactly_the_registered_tools():
    assert set(TABLE.tools) == set(dispatch.TOOLS)
    assert {tool for tool, _ in org.CALLS} == set(dispatch.TOOLS)  # and the test runs them all


def test_each_tool_sends_what_the_table_lists_for_it_and_nothing_else(sent_by_tool):
    assert sent_by_tool == {name: set(keys) for name, keys in TABLE.tools.items()}


def test_every_operation_in_the_table_is_one_a_tool_sends(sent_by_tool):
    assert set(TABLE.operations) == set().union(*sent_by_tool.values())


def test_every_operation_is_a_read():
    for key in TABLE.operations:
        method = key.split(" ", 1)[0]
        assert method in ("GET", "SEND") or key == (
            "POST /api/v2/analytics/agenticvirtualagents/aggregates/query"
        ), key


def test_no_operation_asks_for_a_permission_that_adds_edits_or_deletes():
    held = {p for operation in TABLE.operations.values() for p in operation.permissions}
    assert held, "the table states no permission at all"
    for permission in held:
        action = permission.rsplit(":", 1)[1]
        assert action in ("view", "viewAll"), permission


def test_every_operation_states_its_permissions():
    # Nothing a kept tool sends is left for the reader to guess.
    assert [key for key, operation in TABLE.operations.items() if not operation.stated] == []
    assert grants.required(TABLE, ["*"])["unstated"] == []


def test_a_tool_the_table_does_not_list_is_refused():
    with pytest.raises(ValueError, match="unknown tool 'create_ava'"):
        TABLE.of("create_ava")
    with pytest.raises(ValueError, match="unknown tool\\(s\\) create_ava"):
        grants.required(TABLE, ["whoami", "create_ava"])


def test_an_any_of_operation_is_loaded_as_one():
    listing = TABLE.operations["GET /api/v2/integrations/actions"]
    assert listing.any and set(listing.permissions) == {
        "bridge:actions:view",
        "integrations:action:view",
    }
    one = TABLE.operations["GET /api/v2/agentic/virtualagents/{}"]
    assert not one.any and one.permissions == ("agentic:virtualAgent:view",)


# The Monitor's reads. Of list_resources it uses the AVA listing alone.
MONITOR_READS = [
    "whoami",
    "get_ava",
    "get_latest_published_version",
    "list_bot_flows",
    "list_bot_flow_calls",
    "get_ava_window_metrics",
    "get_limits",
    "get_ava_turn_peak",
    "list_resources",
]
LIST_AVAS = "GET /api/v2/agentic/virtualagents"


def _needed(found: table.Table, tools: list[str]) -> list[list[str]]:
    return [need["permissions"] for need in grants.required(found, tools)["needed"]]


def test_what_the_monitors_reads_need():
    # What the setup guide asks an admin to grant for the Monitor: six permissions, all views.
    assert LIST_AVAS in TABLE.tools["list_resources"]
    avas_only = table.Table(
        read=TABLE.read,
        tools={**TABLE.tools, "list_resources": (LIST_AVAS,)},
        operations=TABLE.operations,
    )
    assert _needed(avas_only, MONITOR_READS) == [
        ["agentic:virtualAgent:view"],
        ["agentic:virtualAgentVersion:view"],
        ["analytics:agenticVirtualAgentAggregate:view"],
        ["analytics:botFlowReportingTurn:view"],
        ["analytics:botFlowSession:view"],
        ["architect:flow:view"],
    ]


def test_list_resources_as_a_whole_tool_also_needs_its_other_resource_types():
    # The table speaks for a tool, not for one of its arguments: asked about list_resources, it
    # names what every resource type needs (Data Actions: any one of two; knowledge: three).
    whole = _needed(TABLE, MONITOR_READS)
    assert [need for need in whole if need[0].split(":")[0] not in ("agentic", "analytics")] == [
        ["architect:flow:view"],
        ["bridge:actions:view", "integrations:action:view"],
        ["knowledge:knowledgeSetting:view"],
        ["knowledge:knowledgebase:view"],
        ["knowledge:source:view"],
    ]
