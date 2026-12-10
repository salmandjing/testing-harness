"""Client-credentials OAuth token provider with in-memory caching.

Mints a bearer token from the habitat login host, caches it until shortly before expiry, and
refreshes on demand. The httpx client is injected so tests drive it with httpx.MockTransport
(no network). A lock serializes concurrent mints.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Protocol

import httpx

logger = logging.getLogger(__name__)


class AuthError(RuntimeError):
    """Raised when a token cannot be minted (missing creds or a non-200 from the login host)."""


class TokenProvider(Protocol):
    async def get_token(self, *, force_refresh: bool = False) -> str: ...


@dataclass
class ClientCredentialsTokenProvider:
    login_base: str
    client_id: str | None = field(repr=False)  # never render OAuth creds in repr/logs/tracebacks
    client_secret: str | None = field(repr=False)
    http: httpx.AsyncClient
    skew_seconds: float = 30.0
    _token: str | None = field(default=None, init=False, repr=False)
    _expiry: float = field(default=0.0, init=False, repr=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)

    async def get_token(self, *, force_refresh: bool = False) -> str:
        """Return a cached token if still valid, else mint a fresh one. `force_refresh` bypasses
        the cache (used for a single 401 retry)."""
        async with self._lock:
            now = time.monotonic()
            if not force_refresh and self._token is not None and now < self._expiry:
                return self._token
            if not self.client_id or not self.client_secret:
                raise AuthError("GENESYS_CLIENT_ID / GENESYS_CLIENT_SECRET not set")
            resp = await self.http.post(
                f"{self.login_base}/oauth/token",
                data={"grant_type": "client_credentials"},
                auth=(self.client_id, self.client_secret),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            if resp.status_code != 200:
                # Log the login host's body here only; it is never passed on to the tool's caller
                # (a raw OAuth-endpoint response does not belong in a result or a record).
                logger.error("token request failed: HTTP %s %s", resp.status_code, resp.text[:500])
                raise AuthError(f"token request failed: HTTP {resp.status_code}")
            payload = resp.json()
            token = payload.get("access_token")
            if not token:
                raise AuthError("token response had no access_token")
            self._token = token
            self._expiry = now + float(payload.get("expires_in", 3600)) - self.skew_seconds
            return token
