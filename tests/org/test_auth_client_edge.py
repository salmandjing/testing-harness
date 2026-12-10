"""Last defensive branches: a token response missing access_token, and a non-JSON error body."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from testing_harness.org.genesys.auth import AuthError, ClientCredentialsTokenProvider
from testing_harness.org.genesys.client import GenesysApiError, GenesysClient


class _TokenProvider:
    async def get_token(self, *, force_refresh: bool = False) -> str:
        return "t"


def test_token_response_without_access_token_raises():
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"expires_in": 3600}))
    )
    provider = ClientCredentialsTokenProvider(
        login_base="https://login.example", client_id="c", client_secret="s", http=http
    )
    with pytest.raises(AuthError):
        asyncio.run(provider.get_token())


def test_non_json_error_body_maps_to_text_message():
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(500, text="boom plaintext"))
    )

    async def no_sleep(_seconds):  # a GET's 5xx is retried first: no real waits
        return None

    client = GenesysClient(
        api_base="https://api.example", token_provider=_TokenProvider(), http=http, sleep=no_sleep
    )
    with pytest.raises(GenesysApiError) as exc:
        asyncio.run(client.request("GET", "/x"))
    assert exc.value.status == 500
    assert "boom plaintext" in exc.value.message
