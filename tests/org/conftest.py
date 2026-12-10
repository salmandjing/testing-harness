"""Shared test doubles. No network: the fake implements the AvaAdminApi Protocol in memory and
records every call, so a test can say which reads a tool made.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest


@dataclass
class FakeAvaAdminApi:
    ava: dict = field(default_factory=dict)
    ava_error: Exception | None = None
    version: dict = field(default_factory=lambda: {"version": "1.0", "status": "TestReady"})
    calls: list[str] = field(default_factory=list)

    async def get_ava(self, agent_id: str) -> dict:
        self.calls.append(f"get_ava:{agent_id}")
        if self.ava_error is not None:
            raise self.ava_error
        return self.ava

    async def get_version(self, agent_id: str, version: str) -> dict:
        self.calls.append(f"get_version:{agent_id}:{version}")
        return self.version


@pytest.fixture
def make_api():
    def _make(**kwargs: object) -> FakeAvaAdminApi:
        return FakeAvaAdminApi(**kwargs)

    return _make


@pytest.fixture
def fake_org(monkeypatch):
    """Stand a fake org in for Genesys: `fake_org(handler)` makes every httpx client the wiring
    opens answer from `handler` (an httpx.MockTransport handler; the token request is answered
    here), sets made-up credentials in the environment, and returns the list every request is
    recorded in. Nothing reaches a network."""
    import types

    import httpx

    from testing_harness.org import wiring

    def _install(handler) -> list:
        seen: list = []

        def answer(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if request.url.path.endswith("/oauth/token"):
                return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
            return handler(request)

        def client(**_kwargs: object) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.MockTransport(answer))

        monkeypatch.setenv("GENESYS_CLIENT_ID", "made-up-id")
        monkeypatch.setenv("GENESYS_CLIENT_SECRET", "made-up-secret")
        monkeypatch.setenv("AVA_HABITAT", "prod")
        monkeypatch.delenv("AVA_V2_FLOW_DIVISION", raising=False)
        monkeypatch.setattr(wiring, "httpx", types.SimpleNamespace(AsyncClient=client))
        return seen

    return _install
