"""dispatch.call: the one way a command reaches an org read. A tool that is not known, is given
arguments it does not take, fails, or returns no object raises HarnessToolError, naming the
tool with the underlying message; and the tools, their names and their arguments are a contract
with the code that calls them."""

from __future__ import annotations

import asyncio
import inspect

import httpx
import pytest

from testing_harness.harness.client import HarnessError, McpHarnessReader
from testing_harness.org import dispatch
from testing_harness.org.dispatch import TOOLS, HarnessToolError, call
from testing_harness.org.genesys.client import GenesysApiError

AVA = "50074ad1-5b66-4295-9e6d-f08618541246"
ACTION = "custom_-_ea6b7faa-194b-4410-9999-f5a9581085b9"


@pytest.fixture
def stub_tools(monkeypatch):
    """Tools that reach no org, in place of the real ones."""

    async def get_ava(agentId: str) -> dict:
        if agentId == "missing":
            raise RuntimeError("AVA 'missing' was not found")
        return {"id": agentId, "name": "Example AVA"}

    async def odd_result(agentId: str) -> dict:
        return [agentId]  # a tool that returns no object

    async def nothing() -> dict:
        return None

    async def not_json() -> dict:
        return {"when": object()}

    async def quiet_failure() -> dict:
        raise httpx.ReadTimeout("")

    async def listing(
        names: list[str],
        resourceType: str = "ava",
        pageSize: int = 25,
        fetchAll: bool = False,
        name: str | None = None,
    ) -> dict:
        return {
            "names": names,
            "resourceType": resourceType,
            "pageSize": pageSize,
            "fetchAll": fetchAll,
            "name": name,
        }

    stubs = {
        f.__name__: f for f in (get_ava, odd_result, nothing, not_json, quiet_failure, listing)
    }
    monkeypatch.setattr(dispatch, "TOOLS", stubs)
    return stubs


# --- a call that works --------------------------------------------------------------------------


def test_a_call_returns_the_tools_object(stub_tools):
    assert call("get_ava", {"agentId": "a-1"}) == {"id": "a-1", "name": "Example AVA"}


def test_arguments_left_out_take_the_tools_defaults(stub_tools):
    assert call("listing", {"names": ["a", "b"]}) == {
        "names": ["a", "b"],
        "resourceType": "ava",
        "pageSize": 25,
        "fetchAll": False,
        "name": None,
    }
    given = {"names": [], "pageSize": 100, "fetchAll": True, "name": None}
    assert call("listing", given)["pageSize"] == 100


def test_a_tuple_is_a_list_as_it_is_in_json(stub_tools):
    assert call("listing", {"names": ("a", "b")})["names"] == ["a", "b"]


def test_the_callers_arguments_are_not_changed(stub_tools):
    given = {"names": ("a",)}
    call("listing", given)
    assert given == {"names": ("a",)}


def test_call_is_the_invoker_a_reader_takes(stub_tools):
    assert McpHarnessReader(call).get_ava(AVA) == {"id": AVA, "name": "Example AVA"}


# --- an unknown tool ----------------------------------------------------------------------------


def test_an_unknown_tool_is_refused_and_named(stub_tools):
    with pytest.raises(HarnessToolError, match="^create_ava: unknown tool") as raised:
        call("create_ava", {"name": "x"})
    assert raised.value.tool == "create_ava"
    assert isinstance(raised.value, HarnessError)
    assert "get_ava" in str(raised.value)  # it says which tools there are


@pytest.mark.parametrize("name", [None, 3, ["get_ava"], {"tool": "get_ava"}])
def test_a_tool_name_that_is_not_text_is_an_unknown_tool(stub_tools, name):
    with pytest.raises(HarnessToolError, match="unknown tool"):
        call(name, {})


@pytest.mark.parametrize(
    "write",
    [
        "create_ava",
        "create_version",
        "publish_version",
        "update_ava",
        "delete_ava",
        "create_flow",
        "update_flow",
        "delete_flow",
        "create_call_route",
        "delete_call_route",
        "execute_data_action",
        "create_data_action",
        "delete_data_action",
    ],
)
def test_no_tool_that_writes_to_an_org_is_known(write):
    assert write not in TOOLS
    if write in dispatch.SMS_TOOLS:  # an SMS test's own flow, behind its prefix and confirmName
        return
    with pytest.raises(HarnessToolError, match="unknown tool"):
        call(write, {})


SMS_CONTRACT = {
    "list_open_messaging_integrations": [],
    "create_open_messaging_integration": ["name", "confirm?"],
    "route_message_recipient": ["integrationId", "flowId", "confirm?"],
    "delete_open_messaging_integration": ["integrationId", "confirmName", "confirm?"],
    "send_open_message": ["integrationId", "customerId", "text"],
    "get_message_conversation": ["conversationId"],
    "end_message_conversation": ["integrationId", "conversationId", "confirm?"],
    "get_flow": ["flowId"],
    "get_flow_configuration": ["flowId", "version?"],
    "create_flow": ["yaml"],
    "delete_flow": ["flowId", "confirmName"],
}


def test_the_sms_tools_and_their_arguments_are_the_contract():
    tools = dispatch.SMS_TOOLS
    assert {name: [a for a in _arguments(tool)] for name, tool in tools.items()} == SMS_CONTRACT
    for name, tool in tools.items():
        assert inspect.iscoroutinefunction(tool) and tool.__name__ == name
        assert (tool.__doc__ or "").strip(), f"{name} says nothing about itself"


def test_an_sms_write_without_confirm_is_refused_before_anything_is_sent(monkeypatch):
    monkeypatch.setenv("GENESYS_CLIENT_ID", "made-up-id")
    monkeypatch.setenv("GENESYS_CLIENT_SECRET", "made-up-secret")
    monkeypatch.setenv("AVA_HABITAT", "prod")
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(500)

    real = httpx.AsyncClient

    def fake(*args, **kwargs):
        kwargs.pop("timeout", None)
        return real(transport=httpx.MockTransport(answer))

    monkeypatch.setattr(httpx, "AsyncClient", fake)
    with pytest.raises(HarnessToolError, match="confirm=true"):
        call("create_open_messaging_integration", {"name": "SMS UAT (standalone) - x"})
    assert sent == []


# --- bad arguments ------------------------------------------------------------------------------


def test_an_argument_the_tool_does_not_declare_is_refused(stub_tools):
    # A flag the tool would drop in silence must fail loudly instead.
    with pytest.raises(HarnessToolError, match="get_ava: unexpected argument.*testOnly"):
        call("get_ava", {"agentId": "a-1", "testOnly": True})


def test_a_missing_argument_is_refused_and_named(stub_tools):
    with pytest.raises(HarnessToolError, match="get_ava: missing argument.*agentId"):
        call("get_ava", {})


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"names": "a"}, "names must be a list of text, got str"),
        ({"names": ["a", 3]}, "names must be a list of text, got list"),
        ({"names": None}, "names must be a list of text"),
        ({"names": [], "pageSize": "25"}, "pageSize must be a whole number, got str"),
        ({"names": [], "pageSize": True}, "pageSize must be a whole number, got bool"),
        ({"names": [], "pageSize": 2.5}, "pageSize must be a whole number, got float"),
        ({"names": [], "fetchAll": 1}, "fetchAll must be true or false, got int"),
        ({"names": [], "resourceType": None}, "resourceType must be text"),
        ({"names": [], "name": 7}, "name must be text or null, got int"),
    ],
)
def test_an_argument_of_the_wrong_type_is_refused_and_named(stub_tools, args, said):
    with pytest.raises(HarnessToolError, match=f"listing: argument {said}"):
        call("listing", args)


@pytest.mark.parametrize("args", [None, ["agentId"], "agentId"])
def test_arguments_that_are_not_an_object_are_refused(stub_tools, args):
    with pytest.raises(HarnessToolError, match="get_ava: arguments must be an object"):
        call("get_ava", args)


def test_arguments_that_are_not_json_are_refused(stub_tools):
    with pytest.raises(HarnessToolError, match="get_ava: arguments are not plain JSON"):
        call("get_ava", {"agentId": object()})


def test_bad_arguments_never_start_the_tool(monkeypatch):
    started: list = []

    async def get_ava(agentId: str) -> dict:
        started.append(agentId)
        return {}

    monkeypatch.setattr(dispatch, "TOOLS", {"get_ava": get_ava})
    for args in ({}, {"agentId": 3}, {"agentId": "a", "extra": 1}):
        with pytest.raises(HarnessToolError):
            call("get_ava", args)
    assert started == []


# --- a tool that raises -------------------------------------------------------------------------


def test_a_tool_error_names_the_tool_and_keeps_its_message(stub_tools):
    with pytest.raises(HarnessToolError) as raised:
        call("get_ava", {"agentId": "missing"})
    assert isinstance(raised.value, HarnessError)
    assert raised.value.tool == "get_ava"
    assert str(raised.value) == "get_ava: AVA 'missing' was not found"
    assert isinstance(raised.value.__cause__, RuntimeError)  # the cause is kept for a traceback


def test_an_error_with_no_message_is_said_by_its_kind(stub_tools):
    with pytest.raises(HarnessToolError, match="^quiet_failure: ReadTimeout$"):
        call("quiet_failure", {})


def test_a_refusal_from_genesys_comes_back_with_its_status_and_reason(fake_org):
    refusal = {"code": "missing.permissions", "message": "no"}
    fake_org(lambda request: httpx.Response(403, json=refusal))
    with pytest.raises(HarnessToolError) as raised:
        call("get_ava", {"agentId": AVA})
    assert str(raised.value) == "get_ava: HTTP 403 missing.permissions: no"
    assert isinstance(raised.value.__cause__, GenesysApiError)


def test_missing_credentials_are_a_tool_error_before_any_request(monkeypatch):
    monkeypatch.delenv("GENESYS_CLIENT_ID", raising=False)
    monkeypatch.delenv("GENESYS_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("AVA_HABITAT", "prod")
    with pytest.raises(HarnessToolError, match="whoami: GENESYS_CLIENT_ID / GENESYS_CLIENT_SECRET"):
        call("whoami", {})  # refused at the token, before any request is sent


def test_a_refused_client_is_a_tool_error_that_holds_neither_the_secret_nor_the_answer(
    monkeypatch,
):
    import types

    from testing_harness.org import wiring

    sent: list = []

    def refuse(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(401, text="invalid_client: SENSITIVE_DETAIL")

    def client(**_kwargs: object) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(refuse))

    monkeypatch.setenv("GENESYS_CLIENT_ID", "the-client-id")
    monkeypatch.setenv("GENESYS_CLIENT_SECRET", "the-client-secret")
    monkeypatch.setenv("AVA_HABITAT", "prod")
    monkeypatch.setattr(wiring, "httpx", types.SimpleNamespace(AsyncClient=client))
    with pytest.raises(HarnessToolError) as raised:
        call("whoami", {})
    assert str(raised.value) == "whoami: token request failed: HTTP 401"
    assert len(sent) == 1 and sent[0].url.host == "login.mypurecloud.com"
    for said in (str(raised.value), repr(raised.value), str(raised.value.__cause__)):
        for secret in ("the-client-secret", "the-client-id", "SENSITIVE_DETAIL"):
            assert secret not in said


def test_an_unknown_region_is_a_tool_error(monkeypatch):
    monkeypatch.setenv("AVA_HABITAT", "nowhere-1")
    with pytest.raises(HarnessToolError, match="whoami: unknown AVA_HABITAT 'nowhere-1'"):
        call("whoami", {})


# --- a result that is not an object -------------------------------------------------------------


def test_a_result_that_is_not_an_object_is_refused(stub_tools):
    with pytest.raises(HarnessToolError, match="odd_result: returned no object \\(got list\\)"):
        call("odd_result", {"agentId": "a-1"})
    with pytest.raises(HarnessToolError, match="nothing: returned no object \\(got NoneType\\)"):
        call("nothing", {})


def test_a_result_that_is_not_json_is_refused(stub_tools):
    with pytest.raises(HarnessToolError, match="not_json: returned a result that is not plain"):
        call("not_json", {})


# --- the event loop -----------------------------------------------------------------------------


def test_call_refuses_to_run_inside_a_running_event_loop(stub_tools):
    async def inside():
        return call("get_ava", {"agentId": "a-1"})

    with pytest.raises(HarnessToolError, match="get_ava: cannot be called from inside a running"):
        asyncio.run(inside())


def test_each_call_runs_on_its_own_loop_so_one_after_another_works(stub_tools):
    assert [call("get_ava", {"agentId": n})["id"] for n in ("a", "b", "c")] == ["a", "b", "c"]


# --- the contract: the tools, their names and their arguments -----------------------------------

# Each tool with its arguments in order; a "?" marks one that may be left out.
CONTRACT = {
    "whoami": [],
    "check_access": ["tools?"],
    "check_voice_access": [],
    "list_required_permissions": ["tools"],
    "get_ava": ["agentId"],
    "get_latest_saved_version": ["agentId"],
    "get_latest_published_version": ["agentId"],
    "get_data_action_schema": ["dataActionId"],
    "list_resources": ["resourceType", "name?", "pageSize?", "fetchAll?"],
    "list_flows": ["name?", "flowType?", "pageSize?", "fetchAll?"],
    "list_bot_flows": ["name?"],
    "list_call_routes": ["number?", "flowId?"],
    "list_speech": ["ttsEngine?"],
    "get_flow_execution": ["instanceId", "waitSeconds?"],
    "get_execution_settings": ["flowIds?"],
    "get_limits": ["limits"],
    "get_ava_turn_peak": [],
    "list_bot_flow_calls": ["botFlowId", "since", "until"],
    "get_ava_window_metrics": ["agentIds", "since", "until"],
    "get_genesys_status": ["region"],
}


def _arguments(tool) -> list[str]:
    return [
        name + ("" if parameter.default is inspect.Parameter.empty else "?")
        for name, parameter in inspect.signature(tool).parameters.items()
    ]


def test_the_tools_and_their_arguments_are_the_contract():
    assert {name: _arguments(tool) for name, tool in TOOLS.items()} == CONTRACT


def test_every_tool_is_an_async_function_registered_under_its_own_name_with_words():
    for name, tool in TOOLS.items():
        assert inspect.iscoroutinefunction(tool), name
        assert tool.__name__ == name
        assert (tool.__doc__ or "").strip(), f"{name} says nothing about itself"


def test_every_argument_is_of_a_type_the_dispatcher_checks():
    # A parameter of another type would raise at the first call, not at import.
    import typing

    for name, tool in TOOLS.items():
        hints = typing.get_type_hints(tool)
        for parameter in inspect.signature(tool).parameters:
            dispatch._fits(None, hints[parameter])  # TypeError for a type it does not know
            assert dispatch._said(hints[parameter]), name


def test_every_call_the_reader_makes_names_a_tool_and_its_arguments(monkeypatch):
    # harness.client.McpHarnessReader is how the commands read AVAs: each tool it names must be
    # here, and take every argument it passes.
    calls: list[tuple[str, dict]] = []

    def invoke(tool: str, args: dict) -> dict:
        calls.append((tool, args))
        return {"id": AVA, "latestProductionReadyVersion": "1.0", "items": []}

    reader = McpHarnessReader(invoke)
    reader.list_resources("data_action", "Order status", fetch_all=True, page_size=50)
    reader.list_resources("ava")
    reader.get_latest_published_version(AVA)
    reader.get_latest_saved_version(AVA)
    reader.get_data_action_schema(ACTION)
    reader.get_ava(AVA)
    assert {tool for tool, _ in calls} == {
        "list_resources",
        "get_ava",
        "get_latest_published_version",
        "get_latest_saved_version",
        "get_data_action_schema",
    }
    for tool, args in calls:
        dispatch._arguments(tool, TOOLS[tool], args)  # HarnessToolError if one does not fit
