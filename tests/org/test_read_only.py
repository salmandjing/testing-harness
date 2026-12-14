"""The org package only reads, but for an SMS test's own writes. Two checks that do not depend on
each other: the source (every request written in the package is a GET, or the one POST marked as
a read, outside the two SMS write seams), and the read tools themselves (run against a fake org,
each sends only such requests). The SMS writes are tested in test_open_messaging.py and
test_flow_writes.py: each refused unless confirmed and only on an object an SMS test named."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import testing_harness.org as package
from testing_harness.org import dispatch
from testing_harness.org.genesys.observability import AVA_AGGREGATES, READ_ONLY_POSTS
from testing_harness.org.tools import observability

from . import canned_org as org

ROOT = Path(package.__file__).parent
SOURCES = sorted(ROOT.rglob("*.py"))
# The request plumbing: every request passes through it with its caller's method, none starts
# there. And the token: the one POST that is not an API read.
PLUMBING = ROOT / "genesys" / "client.py"
TOKEN = ROOT / "genesys" / "auth.py"
WRITE_VERBS = {"post", "put", "patch", "delete", "stream", "send"}
# The only sources that write: an SMS test's Open Messaging and the flows it publishes and deletes.
SMS_WRITERS = {ROOT / "genesys" / "open_messaging.py", ROOT / "genesys" / "flow_writes.py"}


def _calls(path: Path) -> list[ast.Call]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    ]


def _where(path: Path, call: ast.Call) -> str:
    return f"{path.relative_to(ROOT)}:{call.lineno}"


def test_the_package_has_sources_to_check():
    assert len(SOURCES) > 15 and PLUMBING in SOURCES and TOKEN in SOURCES


def test_every_request_written_in_the_package_is_a_get_or_a_post_marked_as_a_read():
    found = 0
    for path in SOURCES:
        if path == PLUMBING or path in SMS_WRITERS:
            continue
        for call in _calls(path):
            if call.func.attr != "request":
                continue
            found += 1
            method = call.args[0] if call.args else None
            assert isinstance(method, ast.Constant), f"{_where(path, call)}: method not written"
            if method.value == "GET":
                continue
            marked = any(
                k.arg == "read" and isinstance(k.value, ast.Constant) and k.value.value is True
                for k in call.keywords
            )
            assert method.value == "POST" and marked, (
                f"{_where(path, call)}: a {method.value} that is not marked as a read"
            )
    assert found > 20  # the check saw the requests: it is not passing on nothing


def test_the_only_send_outside_the_api_client_that_is_not_a_get_is_the_token():
    for path in SOURCES:
        if path in (PLUMBING, TOKEN) or path in SMS_WRITERS:
            continue
        for call in _calls(path):
            assert call.func.attr not in WRITE_VERBS, f"{_where(path, call)}: {call.func.attr}"
    token_posts = [c for c in _calls(TOKEN) if c.func.attr in WRITE_VERBS]
    assert [c.func.attr for c in token_posts] == ["post"]


def test_the_sms_writers_exist_and_no_read_tool_reaches_them():
    from testing_harness.org import dispatch, wiring

    assert all(path in SOURCES for path in SMS_WRITERS)
    assert not set(dispatch.TOOLS) & set(dispatch.SMS_TOOLS)
    source = Path(wiring.__file__).read_text(encoding="utf-8")
    assert "open_messaging" not in source and "flow_writes" not in source


def test_the_one_post_that_reads_goes_to_the_ava_aggregates():
    assert READ_ONLY_POSTS == {AVA_AGGREGATES}


def test_no_api_class_holds_a_method_that_writes():
    import inspect

    from testing_harness.org import genesys

    words = ("create", "update", "delete", "publish", "execute", "checkout", "unlock", "start_")
    for path in sorted((ROOT / "genesys").glob("*.py")):
        if path in SMS_WRITERS:
            continue
        module = __import__(f"{genesys.__name__}.{path.stem}", fromlist=["x"])
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if not cls.__name__.startswith("Live"):
                continue
            for name in vars(cls):
                if name == "start_execution_job":  # a GET: it asks for an execution's history
                    continue
                assert not name.startswith(words), f"{cls.__name__}.{name}"


def test_every_tool_run_against_a_fake_org_only_reads(fake_org, monkeypatch):
    monkeypatch.setattr(observability, "POLL_SECONDS", 0)  # no waiting on a fake job
    requests = fake_org(org.answers)
    for tool, args in org.CALLS:
        dispatch.call(tool, args)
    assert len(requests) > 40
    for request in requests:
        path = request.url.path
        if request.method == "GET":
            continue
        assert request.method == "POST", f"{request.method} {path}"
        assert path == AVA_AGGREGATES or path.endswith("/oauth/token"), f"POST {path}"


def test_no_tool_sends_the_secret_anywhere_but_the_login_host(fake_org, monkeypatch):
    monkeypatch.setattr(observability, "POLL_SECONDS", 0)
    requests = fake_org(org.answers)
    for tool, args in org.CALLS:
        dispatch.call(tool, args)
    for request in requests:
        if request.url.path.endswith("/oauth/token"):
            assert request.url.host == "login.mypurecloud.com"
            continue
        assert "made-up-secret" not in str(request.url)
        assert "made-up-secret" not in request.content.decode()
        assert request.headers.get("authorization") in (None, "Bearer t")
        if request.url.host in (org.FILES_HOST, org.STATUS_HOST):
            assert "authorization" not in request.headers  # no token leaves for another host


HOSTILE = [
    f"../flows/{org.FLOW}",
    "../../oauth/clients/abc",
    f"{org.AVA}/../{org.FLOW}",
    "abc%2e%2e",
    "abc?flow=1",
    "abc#",
    f"{org.AVA}/jobs",
]
WINDOW = {"since": org.SINCE, "until": org.UNTIL}
# (tool, the id argument under test, the other arguments)
ID_CASES = [
    ("get_ava", "agentId", {}),
    ("get_latest_saved_version", "agentId", {}),
    ("get_latest_published_version", "agentId", {}),
    ("get_data_action_schema", "dataActionId", {}),
    ("list_bot_flow_calls", "botFlowId", WINDOW),
    ("get_flow_execution", "instanceId", {}),
]


@pytest.mark.parametrize("value", HOSTILE)
@pytest.mark.parametrize(("tool", "param", "rest"), ID_CASES)
def test_a_tool_refuses_an_id_that_is_not_an_id_before_sending_anything(
    fake_org, tool, param, rest, value
):
    # An id goes into the URL as it is: "../flows/<id>" would walk a read to another resource.
    requests = fake_org(org.answers)
    with pytest.raises(dispatch.HarnessToolError, match="not an id|not a Data Action id|not a pl"):
        dispatch.call(tool, {**rest, param: value})
    assert requests == []


@pytest.mark.parametrize("value", HOSTILE)
def test_a_hostile_flow_id_never_reaches_a_url(fake_org, value):
    # The two org-wide settings are read first; the flow's own level is refused before it is.
    requests = fake_org(org.answers)
    with pytest.raises(dispatch.HarnessToolError, match="not a plain id"):
        dispatch.call("get_execution_settings", {"flowIds": [value]})
    sent = [r.url.path for r in requests if "/oauth/" not in r.url.path]
    assert sent == [
        "/api/v2/flows/instances/settings/executiondata",
        "/api/v2/flows/instances/settings/loglevels/default",
    ]


@pytest.mark.parametrize("namespace", ["..", "abc%2e%2e", "abc?x=1", "abc#", "a b", "Agentic.X"])
def test_a_limits_namespace_that_is_not_dotted_words_sends_nothing(fake_org, namespace):
    requests = fake_org(org.answers)
    with pytest.raises(dispatch.HarnessToolError, match="not a limits namespace"):
        dispatch.call("get_limits", {"limits": [f"{namespace}/some.key"]})
    assert requests == []


def test_a_limits_key_never_goes_into_a_url(fake_org):
    # Only the namespace is part of the path: the key picks one limit out of the answer.
    requests = fake_org(org.answers)
    out = dispatch.call("get_limits", {"limits": ["agentic.virtual.agents/../../users"]})
    assert out["limits"][0]["key"] == "../../users" and out["limits"][0]["value"] is None
    assert all("users" not in str(r.url) for r in requests)


def test_an_honest_id_still_reaches_its_own_resource(fake_org):
    requests = fake_org(org.answers)
    dispatch.call("get_ava", {"agentId": org.AVA})
    assert ("GET", f"/api/v2/agentic/virtualagents/{org.AVA}") in [
        (r.method, r.url.path) for r in requests
    ]
