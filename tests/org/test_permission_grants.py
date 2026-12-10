"""permissions.grants and check_access(tools): what a client lacks for a set of tools, with
Genesys's answers faked (an org of three divisions, invented permissions)."""

from __future__ import annotations

import asyncio

import pytest

from testing_harness.org import dispatch, wiring
from testing_harness.org.permissions import grants
from testing_harness.org.permissions.table import Operation, Table
from testing_harness.org.tools.readiness import run_check_access

DIVISIONS = ["Home", "Sales", "Support"]
TABLE = Table(
    read="2026-12-07",
    tools={
        "read": ("GET /org",),
        "list": ("GET /flows",),
        "build": ("POST /flows", "GET /flows"),
        "publish": ("POST /publish",),
        "talk": ("POST /talk", "DELETE /talk"),
    },
    operations={
        "GET /org": Operation("GET /org"),
        "GET /flows": Operation("GET /flows", ("flow:view",)),
        "POST /flows": Operation("POST /flows", ("flow:add", "flow:edit")),
        "POST /publish": Operation("POST /publish", ("flow:publish", "flow:edit"), any=True),
        "POST /talk": Operation("POST /talk", ("talk:add", "talk:all"), any=True),
        "DELETE /talk": Operation("DELETE /talk", stated=False),
    },
)


class FakeApi:
    """Genesys's three answers: where the client holds a permission, the org's divisions, the
    client's roles. `held` maps a permission to its divisions; a missing one is held nowhere."""

    def __init__(self, held: dict[str, list[str]], scopes: list[str] | None = None) -> None:
        self.held = held
        self.scopes = scopes or []
        self.asked: list[str] = []

    async def get_token_info(self) -> dict:
        return {"authorizedScope": self.scopes, "organization": {"id": "org-1", "name": "Org"}}

    async def get_subject(self) -> dict:
        return {
            "grants": [
                {"role": {"name": "AVA builder"}, "division": {"name": "Sales"}},
                {"role": {"name": "AVA builder"}, "division": {"name": "Home"}},
                {"role": {"name": "Reader"}, "division": {"name": "Home"}},
            ]
        }

    async def list_divisions(self, page: int) -> dict:
        rows = [{"name": name, "homeDivision": name == "Home"} for name in DIVISIONS]
        return {"entities": rows[(page - 1) * 2 : page * 2], "pageCount": 2}

    async def divisions_permitted(self, permission: str, page: int) -> dict:
        self.asked.append(permission)
        return {"entities": [{"name": n} for n in self.held.get(permission, [])], "pageCount": 1}


EVERYWHERE = {
    p: DIVISIONS for p in ("flow:view", "flow:add", "flow:edit", "flow:publish", "talk:add")
}


def _check(held: dict, tools: list[str], division: str | None = None) -> dict:
    return asyncio.run(grants.check(FakeApi(held), TABLE, tools, division))


def _texts(rows: list[dict]) -> list[list[str]]:
    return [row["permissions"] for row in rows]


def test_needs_are_each_permission_once_with_the_tools_that_need_it():
    found = grants.needs(TABLE, ["list", "build"])
    assert [(n.permissions, n.tools) for n in found] == [
        (("flow:add",), ("build",)),
        (("flow:edit",), ("build",)),
        (("flow:view",), ("build", "list")),
    ]


def test_an_any_of_need_is_one_need_and_is_left_out_when_one_of_them_is_needed_outright():
    assert [n.permissions for n in grants.needs(TABLE, ["publish"])] == [
        ("flow:edit", "flow:publish")
    ]
    both = [n.permissions for n in grants.needs(TABLE, ["publish", "build"])]
    assert ("flow:edit", "flow:publish") not in both
    assert ("flow:edit",) in both


def test_required_lists_what_the_tools_need_without_an_org():
    found = grants.required(TABLE, ["talk", "read"])
    assert found["needed"] == [{"permissions": ["talk:add", "talk:all"], "tools": ["talk"]}]
    assert found["unstated"] == ["DELETE /talk"]
    assert found["descriptionRead"] == "2026-12-07"


def test_every_tool_is_asked_for_with_a_star_and_an_unknown_one_is_refused():
    assert grants.tool_names(TABLE, ["*"]) == sorted(TABLE.tools)
    assert grants.tool_names(TABLE, ["list", "list", "read"]) == ["list", "read"]
    with pytest.raises(ValueError, match="unknown tool\\(s\\) nope"):
        grants.tool_names(TABLE, ["list", "nope"])


def test_a_client_that_holds_everything_is_ready():
    found = _check(EVERYWHERE, ["*"])
    assert found["ready"] is True
    assert found["missing"] == [] and found["elsewhere"] == []
    assert found["division"] == "Home" and found["divisionSet"] is False
    assert found["divisions"] == DIVISIONS
    assert found["perDivision"] == {"needed": 0, "divisions": []}
    assert found["roles"] == [
        {"role": "AVA builder", "divisions": ["Home", "Sales"]},
        {"role": "Reader", "divisions": ["Home"]},
    ]


def test_a_permission_held_in_no_division_is_missing_with_the_tools_that_need_it():
    held = {**EVERYWHERE, "flow:add": []}
    found = _check(held, ["build", "list"])
    assert found["missing"] == [{"permissions": ["flow:add"], "tools": ["build"]}]
    assert found["ready"] is False


def test_an_any_of_need_is_met_by_any_one_and_missing_only_without_all():
    assert _check({"talk:all": DIVISIONS}, ["talk"])["missing"] == []
    assert _texts(_check({}, ["talk"])["missing"]) == [["talk:add", "talk:all"]]


def test_held_only_in_another_division_than_the_one_named_is_its_own_finding():
    held = {**EVERYWHERE, "flow:add": ["Sales"], "flow:edit": ["Sales"]}
    found = _check(held, ["build"], division="Support")
    assert found["missing"] == []
    assert found["elsewhere"] == [
        {"permissions": ["flow:add"], "tools": ["build"], "divisions": ["Sales"]},
        {"permissions": ["flow:edit"], "tools": ["build"], "divisions": ["Sales"]},
    ]
    assert found["ready"] is False
    assert found["perDivision"] == {"needed": 2, "divisions": ["Sales"]}


def test_the_configured_division_that_holds_them_is_ready():
    held = {**EVERYWHERE, "flow:add": ["Sales"], "flow:edit": ["Sales"]}
    found = _check(held, ["build"], division="Sales")
    assert found["elsewhere"] == [] and found["ready"] is True
    assert found["division"] == "Sales" and found["divisionSet"] is True


def test_with_no_division_configured_the_one_that_holds_them_is_suggested():
    held = {**EVERYWHERE, "flow:add": ["Sales"], "flow:edit": ["Sales", "Support"]}
    found = _check(held, ["build"])
    assert found["suggestedDivisions"] == ["Sales"]
    assert found["division"] == "Sales"
    assert found["elsewhere"] == []
    assert found["ready"] is False  # until the file names it


def test_with_no_division_configured_home_is_used_when_it_holds_them():
    held = {**EVERYWHERE, "flow:add": ["Home", "Sales"]}
    found = _check(held, ["build"])
    assert found["suggestedDivisions"] == [] and found["division"] == "Home"
    assert found["ready"] is True


def test_per_division_permissions_split_over_divisions_are_held_elsewhere_than_home():
    held = {**EVERYWHERE, "flow:add": ["Sales"], "flow:edit": ["Support"]}
    found = _check(held, ["build"])
    assert found["suggestedDivisions"] == []
    assert _texts(found["elsewhere"]) == [["flow:add"], ["flow:edit"]]


def test_a_configured_division_the_org_does_not_have_is_said():
    found = _check(EVERYWHERE, ["list"], division="Slaes")
    assert found["divisionKnown"] is False and found["ready"] is False


def test_a_division_the_org_does_not_have_makes_nothing_held_elsewhere():
    """The line is what is wrong, not the client: nothing is asked of the admin for it."""
    found = _check(EVERYWHERE, ["build", "list"], division="home")
    assert found["divisionKnown"] is False
    assert found["elsewhere"] == [] and found["missing"] == []
    assert found["division"] == "home" and found["ready"] is False


def test_several_divisions_that_fit_are_yours_to_choose_not_a_grant_to_ask_for():
    held = {**EVERYWHERE, "flow:add": ["Sales", "Support"], "flow:edit": ["Sales", "Support"]}
    found = _check(held, ["build"])
    assert found["suggestedDivisions"] == ["Sales", "Support"]
    assert found["elsewhere"] == [] and found["missing"] == []
    assert found["division"] is None and found["ready"] is False


def test_each_permission_is_asked_of_genesys_once():
    api = FakeApi(EVERYWHERE)
    asyncio.run(grants.check(api, TABLE, ["*"], None))
    assert sorted(api.asked) == ["flow:add", "flow:edit", "flow:view", "talk:add", "talk:all"]


# --- check_access ---


def test_check_access_without_tools_reads_scopes_only():
    api = FakeApi(EVERYWHERE)
    result = asyncio.run(run_check_access(api))
    assert result.permissions is None and result.scope_model == "role-based"
    assert "Name the tools" in result.note
    assert api.asked == []


def test_check_access_with_tools_is_not_ready_when_a_permission_is_missing(monkeypatch):
    from testing_harness.org.tools import readiness

    monkeypatch.setattr(readiness.table, "load", lambda: TABLE)
    missing = asyncio.run(run_check_access(FakeApi({}), tools=["list"], division=None))
    assert missing.ready is False and missing.note is None
    assert _texts(missing.permissions["missing"]) == [["flow:view"]]
    held = asyncio.run(run_check_access(FakeApi(EVERYWHERE), tools=["list"], division=None))
    assert held.ready is True


def test_the_offline_list_is_a_registered_tool_that_needs_no_credentials(monkeypatch):
    for name in ("GENESYS_CLIENT_ID", "GENESYS_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    listed = asyncio.run(wiring.list_required_permissions(["whoami", "get_ava"]))
    assert listed["tools"] == ["whoami", "get_ava"]
    assert {"permissions": ["agentic:virtualAgent:view"], "tools": ["get_ava"]} in listed["needed"]
    assert {"check_access", "list_required_permissions"} <= set(dispatch.TOOLS)
