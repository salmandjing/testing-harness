"""check_access: over/under-scope compute, live /tokens/me, and the wiring."""

from __future__ import annotations

import asyncio

import httpx

from testing_harness.org.config import load_config
from testing_harness.org.genesys.client import GenesysClient
from testing_harness.org.genesys.identity import LiveOrgApi
from testing_harness.org.tools.readiness import REQUIRED_SCOPES, run_check_access
from testing_harness.org.wiring import _run_check_access

FULL = sorted(REQUIRED_SCOPES)


def _run(coro):
    return asyncio.run(coro)


class _TokenProvider:
    async def get_token(self, *, force_refresh: bool = False) -> str:
        return "t"


class _FakeOrgApi:
    def __init__(self, token_info: dict) -> None:
        self._info = token_info

    async def get_organization(self) -> dict:
        return {}

    async def get_token_info(self) -> dict:
        return self._info


# --- compute logic ---


def test_ready_when_all_required_granted():
    api = _FakeOrgApi(
        {"authorizedScope": FULL, "organization": {"id": "org-1", "name": "Example Org"}}
    )
    r = _run(run_check_access(api))
    assert r.ready is True
    assert r.missing == []
    assert r.org_id == "org-1"
    assert r.org_name == "Example Org"


def test_missing_required_scope_not_ready():
    api = _FakeOrgApi({"authorizedScope": [s for s in FULL if s != "knowledge"]})
    r = _run(run_check_access(api))
    assert r.ready is False
    assert "knowledge" in r.missing


def test_write_parent_satisfies_readonly_requirement():
    # organization:readonly is required; granting the parent 'organization' satisfies it.
    granted = [
        "agentic-virtualagents",
        "integrations",
        "knowledge",
        "organization",
        "user-basic-info",
    ]
    r = _run(run_check_access(_FakeOrgApi({"authorizedScope": granted})))
    assert "organization:readonly" not in r.missing
    assert r.ready is True


def test_readonly_only_does_not_satisfy_write_requirement():
    # 'integrations:readonly' granted but the write scope 'integrations' is required -> missing.
    granted = [
        "agentic-virtualagents",
        "integrations:readonly",
        "knowledge",
        "organization:readonly",
        "user-basic-info",
    ]
    r = _run(run_check_access(_FakeOrgApi({"authorizedScope": granted})))
    assert "integrations" in r.missing
    assert r.ready is False


def test_extra_scopes_flagged_but_do_not_affect_readiness():
    r = _run(
        run_check_access(
            _FakeOrgApi({"authorizedScope": [*FULL, "routing", "conversation:readonly"]})
        )
    )
    assert "routing" in r.extra
    assert "conversation:readonly" in r.extra
    assert r.ready is True


def test_everything_wildcard_satisfies_all_but_flagged_extra():
    # Genesys 'everything' wildcard: fully privileged -> ready, but maximal over-grant -> extra.
    r = _run(run_check_access(_FakeOrgApi({"authorizedScope": ["everything"]})))
    assert r.ready is True
    assert r.missing == []
    assert r.extra == ["everything"]


def test_readonly_variant_of_required_not_flagged_extra():
    r = _run(
        run_check_access(
            _FakeOrgApi({"authorizedScope": [*FULL, "agentic-virtualagents:readonly"]})
        )
    )
    assert "agentic-virtualagents:readonly" not in r.extra


def test_empty_scopes_reported_role_based_not_missing():
    # A role-based client (permissions from roles, not scopes) exposes no authorizedScope.
    # Reporting every scope "missing" would cry wolf on a working org, so report role-based.
    r = _run(run_check_access(_FakeOrgApi({"authorizedScope": []})))
    assert r.scope_model == "role-based"
    assert r.ready is True
    assert r.missing == []
    assert r.extra == []
    assert r.note is not None


def test_scoped_model_when_scopes_present():
    r = _run(run_check_access(_FakeOrgApi({"authorizedScope": FULL})))
    assert r.scope_model == "scoped"
    assert r.note is None


# --- live /tokens/me path ---


def test_live_tokens_me_endpoint():
    seen: dict = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(
            200, json={"authorizedScope": ["integrations"], "organization": {"id": "o"}}
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    api = LiveOrgApi(
        client=GenesysClient(
            api_base="https://api.example", token_provider=_TokenProvider(), http=http
        )
    )
    info = _run(api.get_token_info())
    assert info["authorizedScope"] == ["integrations"]
    assert seen["url"].endswith("/api/v2/tokens/me")


# --- the wiring ---


def test_wiring_check_access_maps_result():
    def handler(request):
        path = request.url.path
        if path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        if path.endswith("/tokens/me"):
            return httpx.Response(
                200,
                json={
                    "authorizedScope": FULL,
                    "organization": {"id": "org-1", "name": "Example Org"},
                },
            )
        return httpx.Response(404, json={"message": f"unexpected {path}"})

    cfg = load_config(
        env={"GENESYS_CLIENT_ID": "c", "GENESYS_CLIENT_SECRET": "s", "AVA_HABITAT": "prod"}
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = _run(_run_check_access(cfg, http))
    assert out["ready"] is True
    assert out["orgId"] == "org-1"
    assert out["missingScopes"] == []
    assert set(out["requiredScopes"]) == set(REQUIRED_SCOPES)
