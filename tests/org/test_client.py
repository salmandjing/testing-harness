"""GenesysClient tests: 401 refresh-and-retry, error mapping, empty-body handling, and a 5xx or a
transport error sent again only for a request safe to repeat."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from testing_harness.org.genesys.client import MAX_SERVER_RETRIES, GenesysApiError, GenesysClient


class _FakeTokenProvider:
    def __init__(self) -> None:
        self.refreshes: list[bool] = []

    async def get_token(self, *, force_refresh: bool = False) -> str:
        self.refreshes.append(force_refresh)
        return "fresh" if force_refresh else "stale"


def _client(handler) -> GenesysClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GenesysClient(
        api_base="https://api.example", token_provider=_FakeTokenProvider(), http=http
    )


def test_get_returns_parsed_json():
    def handler(request):
        assert request.headers["Authorization"] == "Bearer stale"
        return httpx.Response(200, json={"id": "x"})

    assert asyncio.run(_client(handler).request("GET", "/api/v2/thing")) == {"id": "x"}


def test_401_refreshes_token_and_retries():
    state = {"n": 0}

    def handler(request):
        state["n"] += 1
        if state["n"] == 1:
            assert request.headers["Authorization"] == "Bearer stale"
            return httpx.Response(401, json={"message": "expired"})
        assert request.headers["Authorization"] == "Bearer fresh"
        return httpx.Response(200, json={"ok": True})

    out = asyncio.run(_client(handler).request("GET", "/api/v2/thing"))
    assert out == {"ok": True}
    assert state["n"] == 2


def test_error_maps_code_and_message():
    client = _client(lambda r: httpx.Response(409, json={"code": "conflict", "message": "busy"}))
    with pytest.raises(GenesysApiError) as exc:
        asyncio.run(client.request("DELETE", "/api/v2/thing/jobs"))
    assert exc.value.status == 409
    assert exc.value.code == "conflict"
    assert "busy" in exc.value.message


def test_error_keeps_the_specific_reasons_genesys_lists_under_a_general_message():
    # A 400 "Validation error" says why only in its errors and details: keep them, distinct.
    body = {
        "code": "bad.request",
        "message": "Validation error",
        "errors": [
            {"message": "The version is published ProductionReady", "code": "invalid.state"},
            {"message": "The version is published ProductionReady", "code": "invalid.state"},
        ],
        "details": [{"errorCode": "invalid.value", "fieldName": "status"}, "not an object"],
    }
    client = _client(lambda r: httpx.Response(400, json=body))
    with pytest.raises(GenesysApiError) as exc:
        asyncio.run(client.request("POST", "/api/v2/thing/publish"))
    assert exc.value.code == "bad.request"
    assert exc.value.message == (
        "Validation error (The version is published ProductionReady; status invalid.value)"
    )
    assert str(exc.value) == f"HTTP 400 bad.request: {exc.value.message}"


def test_empty_body_returns_empty_dict():
    client = _client(lambda r: httpx.Response(202, content=b""))
    assert asyncio.run(client.request("DELETE", "/x")) == {}


def test_request_rejects_non_object_body():
    # A list body through request() -> a clear error, not a raw list handed on as a result.
    client = _client(lambda r: httpx.Response(200, json=[{"a": 1}]))
    with pytest.raises(GenesysApiError) as exc:
        asyncio.run(client.request("GET", "/api/v2/thing"))
    assert exc.value.code == "unexpected-response-shape"


def test_bodyless_request_omits_content_type_header():
    seen: dict = {}

    def handler(request):
        seen["ct"] = request.headers.get("Content-Type")
        return httpx.Response(200, json={"ok": True})

    asyncio.run(_client(handler).request("GET", "/x"))
    assert seen["ct"] is None  # no JSON body -> no Content-Type advertised


# --- a 5xx or a transport error: sent again only when safe to repeat ---------------------------

DOWN = httpx.Response(502, json={"code": "bad.gateway", "message": "upstream"})


def _replies(*replies):
    """A handler that answers each request with the next reply (an exception is raised), and the
    requests it saw."""
    seen: list[httpx.Request] = []
    left = list(replies)

    def handler(request):
        seen.append(request)
        reply = left.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    return handler, seen


def _retrying(handler, sleeps: list, jitter: float = 0.5) -> GenesysClient:
    async def fake_sleep(seconds):
        sleeps.append(seconds)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GenesysClient(
        api_base="https://api.example",
        token_provider=_FakeTokenProvider(),
        http=http,
        sleep=fake_sleep,
        jitter=lambda: jitter,
    )


def _ok():
    return httpx.Response(200, json={"ok": True})


@pytest.mark.parametrize(("jitter", "waits"), [(0.0, [0.5, 1.0]), (0.5, [0.75, 1.5])])
def test_a_get_is_sent_again_after_a_5xx_with_a_jittered_back_off(jitter, waits):
    handler, seen = _replies(DOWN, httpx.Response(503, text="busy"), _ok())
    sleeps: list[float] = []
    out = asyncio.run(_retrying(handler, sleeps, jitter).request("GET", "/x"))
    assert out == {"ok": True}
    assert len(seen) == 3
    assert sleeps == waits  # doubling, of which the jitter keeps from half to all


def test_a_get_is_sent_again_after_a_transport_error():
    reset, slow = httpx.ConnectError("reset"), httpx.ReadTimeout("slow")
    handler, seen = _replies(reset, slow, httpx.RemoteProtocolError("hung up"), _ok())
    sleeps: list[float] = []
    assert asyncio.run(_retrying(handler, sleeps).request("GET", "/x")) == {"ok": True}
    assert len(seen) == 4 and len(sleeps) == 3


def test_a_get_that_keeps_failing_raises_the_same_typed_error_once_the_retries_run_out():
    handler, seen = _replies(*[DOWN] * (1 + MAX_SERVER_RETRIES))
    sleeps: list[float] = []
    with pytest.raises(GenesysApiError) as exc:
        asyncio.run(_retrying(handler, sleeps, jitter=0.0).request("GET", "/x"))
    assert (exc.value.status, exc.value.code) == (502, "bad.gateway")
    assert len(seen) == 1 + MAX_SERVER_RETRIES
    assert sleeps == [0.5, 1.0, 2.0]
    handler, seen = _replies(*[httpx.ConnectTimeout("t")] * (1 + MAX_SERVER_RETRIES))
    with pytest.raises(httpx.ConnectTimeout):
        asyncio.run(_retrying(handler, []).request("GET", "/x"))
    assert len(seen) == 1 + MAX_SERVER_RETRIES


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("failure", [DOWN, httpx.ReadTimeout("slow")], ids=["5xx", "transport"])
def test_a_write_is_never_sent_twice_after_a_5xx_or_a_transport_error(method, failure):
    # The first try may have landed: a request that is not a read is not repeated.
    handler, seen = _replies(failure, _ok())
    sleeps: list[float] = []
    with pytest.raises((GenesysApiError, httpx.ReadTimeout)):
        asyncio.run(_retrying(handler, sleeps).request(method, "/x", json={}))
    assert len(seen) == 1 and sleeps == []


def test_a_post_the_caller_marks_as_a_read_is_sent_again_after_a_5xx():
    handler, seen = _replies(DOWN, _ok())
    client = _retrying(handler, [])
    asyncio.run(client.request("POST", "/q", json={"query": 1}, read=True))
    assert [r.method for r in seen] == ["POST", "POST"]
    assert seen[1].content == seen[0].content  # the same body, sent again


def test_a_429_keeps_its_retry_after_beside_the_5xx_retries():
    throttled = httpx.Response(429, headers={"Retry-After": "3"}, json={"message": "slow down"})
    handler, seen = _replies(throttled, DOWN, _ok())
    sleeps: list[float] = []
    assert asyncio.run(_retrying(handler, sleeps, jitter=0.0).request("GET", "/x")) == {"ok": True}
    assert sleeps == [3.0, 0.5]


def test_the_read_helper_that_posts_is_sent_again_after_a_5xx():
    # The AVA aggregates query is the one read that asks with a POST.
    from testing_harness.org.genesys.observability import LiveObservabilityApi

    handler, seen = _replies(DOWN, _ok())
    asyncio.run(LiveObservabilityApi(_retrying(handler, [])).ava_aggregates({}))
    assert [r.method for r in seen] == ["POST", "POST"]


@pytest.mark.parametrize("path", ["@other.example/x", ".other.example/x", "x", "", None])
def test_a_path_that_does_not_start_at_the_api_host_sends_nothing(path):
    # The path is appended to the API host: "@other.example/x" would make that host the user
    # name of another one, and the token would go there.
    seen: list = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={})

    with pytest.raises(ValueError, match="not an API path"):
        asyncio.run(_client(handler).request("GET", path))
    assert seen == []


def test_a_path_keeps_the_request_on_the_api_host_whatever_follows_its_slash():
    seen: list = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(200, json={})

    asyncio.run(_client(handler).request("GET", "//other.example/x"))
    asyncio.run(_client(handler).request("GET", "/api/v2/things?after=c1"))
    assert seen == ["api.example", "api.example"]
