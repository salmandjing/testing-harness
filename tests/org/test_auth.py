"""Token provider tests via httpx.MockTransport (no network)."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from testing_harness.org.genesys.auth import AuthError, ClientCredentialsTokenProvider


def _provider(handler):
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ClientCredentialsTokenProvider(
        login_base="https://login.example", client_id="cid", client_secret="sec", http=http
    )


def test_mints_and_caches_token():
    calls: list = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})

    provider = _provider(handler)

    async def go():
        return await provider.get_token(), await provider.get_token()

    first, second = asyncio.run(go())
    assert first == "tok-1"
    assert second == "tok-1"
    assert len(calls) == 1  # second call served from cache


def test_force_refresh_remints():
    tokens = ["tok-1", "tok-2"]
    calls: list = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200, json={"access_token": tokens[len(calls) - 1], "expires_in": 3600}
        )

    provider = _provider(handler)

    async def go():
        return await provider.get_token(), await provider.get_token(force_refresh=True)

    first, second = asyncio.run(go())
    assert first == "tok-1"
    assert second == "tok-2"
    assert len(calls) == 2


def test_missing_creds_raises():
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    provider = ClientCredentialsTokenProvider(
        login_base="https://login.example", client_id=None, client_secret=None, http=http
    )
    with pytest.raises(AuthError):
        asyncio.run(provider.get_token())


def test_non_200_raises():
    provider = _provider(lambda r: httpx.Response(401, json={"error": "invalid_client"}))
    with pytest.raises(AuthError):
        asyncio.run(provider.get_token())


def test_non_200_does_not_forward_upstream_body_but_logs_it(caplog):
    # The raised AuthError carries only the status, never the raw OAuth-endpoint body (a login
    # host's response does not belong in a tool's result). The body is logged for diagnosis.
    secret_body = "SENSITIVE_UPSTREAM_DETAIL"
    provider = _provider(lambda r: httpx.Response(403, text=secret_body))
    with caplog.at_level("ERROR"):
        with pytest.raises(AuthError) as exc:
            asyncio.run(provider.get_token())
    assert secret_body not in str(exc.value)
    assert "HTTP 403" in str(exc.value)
    assert secret_body in caplog.text  # in the log only
