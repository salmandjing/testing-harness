"""The single HTTP seam every org read goes through: bearer auth, one 401 refresh-and-retry, a
429 waited out, a 5xx or a transport error sent again for a request safe to repeat, and typed
error mapping. Tests drive it with httpx.MockTransport and a fake TokenProvider.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass

import httpx

from testing_harness.org.genesys.auth import TokenProvider


class GenesysApiError(RuntimeError):
    """A non-2xx response from the Platform API, carrying the parsed code/message when present."""

    def __init__(self, status: int, code: str, message: str) -> None:
        self.status = status
        self.code = code
        self.message = message
        super().__init__(f"HTTP {status} {code}: {message}")


MAX_429_RETRIES = 3  # hard cap; then the 429 surfaces as GenesysApiError
MAX_RETRY_AFTER = 30.0  # seconds; never sleep longer than this per retry
MAX_SERVER_RETRIES = 3  # a 5xx or a transport error, on a request safe to repeat; then it stands
SERVER_BACKOFF = 1.0  # seconds before the first of those retries, doubled each time
MAX_SERVER_BACKOFF = 8.0  # seconds; never wait longer than this per retry
# A transport failure the next try may get past: a timeout, a connection refused or reset, a
# server that hung up without answering. Anything else (a bad URL, a proxy) raises at once.
TRANSIENT_ERRORS = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)
# A request sent again after a 5xx or a transport error: a GET, or a POST its caller marks `read`
# (an analytics query). Any other request never is: its first try may have landed.
SAFE_TO_REPEAT = frozenset({"GET"})


def _retry_after(resp: httpx.Response, attempt: int) -> float:
    try:
        wait = float(resp.headers.get("Retry-After", ""))
    except ValueError:
        wait = 2.0**attempt
    return max(0.0, min(wait, MAX_RETRY_AFTER))


def _backoff(attempt: int, jitter: float) -> float:
    """The wait before retry `attempt` (from 1) after a 5xx or a transport error: SERVER_BACKOFF
    doubled each time, at most MAX_SERVER_BACKOFF, of which `jitter` (0 to 1) keeps from half to
    all, so the clients a fault hit together do not all come back together."""
    wait = min(SERVER_BACKOFF * 2 ** (attempt - 1), MAX_SERVER_BACKOFF)
    return wait * (1 + jitter) / 2


@dataclass
class GenesysClient:
    api_base: str
    token_provider: TokenProvider
    http: httpx.AsyncClient
    sleep: object = asyncio.sleep  # injectable for tests
    jitter: object = random.random  # injectable for tests: a number from 0 to 1

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: dict | None = None,
        params: dict | None = None,
        read: bool = False,
    ) -> dict:
        """Call the API and return the parsed JSON object ({} for empty/204). Refreshes the token
        once on a 401 and retries. Raises GenesysApiError on any 4xx/5xx, or if the 2xx body is not
        a JSON object (every tool returns an object, never a bare list).
        `read=True` marks a POST that only reads (an analytics query): like a GET, it is sent
        again after a 5xx or a transport error (_answer)."""
        body = await self._request_json(method, path, json=json, params=params, read=read)
        if body is None:
            return {}
        if not isinstance(body, dict):
            raise GenesysApiError(
                200, "unexpected-response-shape", f"expected a JSON object from {method} {path}"
            )
        return body

    async def request_any(
        self,
        method: str,
        path: str,
        *,
        json: dict | list | None = None,
        params: dict | None = None,
        read: bool = False,
    ) -> dict | list | None:
        """Call the API and return the parsed JSON as it came: an object, a list, or None for an
        empty/204 body. For the few answers that are a bare list (a bulk read of messages)."""
        return await self._request_json(method, path, json=json, params=params, read=read)

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        json: dict | list | None,
        params: dict | None,
        read: bool = False,
    ) -> dict | list | None:
        """Shared send path: the answer _answer settles on, then typed 4xx/5xx mapping.
        Returns the parsed JSON (dict or list), or None for an empty/204 body."""
        if not isinstance(path, str) or not path.startswith("/"):
            # The path is appended to the API host: one that does not start with "/" (a
            # `nextUri` such as "@other.example/x") would send the token to another host.
            raise ValueError(f"not an API path: {str(path)[:60]!r}")
        repeatable = read or method.upper() in SAFE_TO_REPEAT
        resp = await self._answer(method, path, json, params, repeatable=repeatable)
        if resp.status_code >= 400:
            raise self._to_error(resp)
        if resp.status_code == 204 or not resp.content:
            return None
        return resp.json()

    async def _answer(
        self,
        method: str,
        path: str,
        json: dict | list | None,
        params: dict | None,
        *,
        repeatable: bool,
    ) -> httpx.Response:
        """Send with bearer auth until an answer stands: one 401 refreshes the token, a 429 waits
        (Retry-After, at most MAX_429_RETRIES), and when `repeatable` a 5xx or a transport error
        waits (_backoff, at most MAX_SERVER_RETRIES). The last answer is returned; the last
        transport error is raised as it came."""
        token = await self.token_provider.get_token()
        refreshed, throttled, failed = False, 0, 0
        while True:
            try:
                resp = await self._send(method, path, token, json, params)
            except TRANSIENT_ERRORS:
                if not repeatable or failed >= MAX_SERVER_RETRIES:
                    raise
                failed += 1
                await self.sleep(_backoff(failed, self.jitter()))
                continue
            status = resp.status_code
            if status == 401 and not refreshed:
                refreshed = True
                token = await self.token_provider.get_token(force_refresh=True)
            elif status == 429 and throttled < MAX_429_RETRIES:
                throttled += 1
                await self.sleep(_retry_after(resp, throttled))
            elif status >= 500 and repeatable and failed < MAX_SERVER_RETRIES:
                failed += 1
                await self.sleep(_backoff(failed, self.jitter()))
            else:
                return resp

    async def _send(
        self,
        method: str,
        path: str,
        token: str,
        json: dict | list | None,
        params: dict | None,
    ) -> httpx.Response:
        # Only advertise a JSON body when one is actually sent; bodyless GET/DELETE stay clean.
        headers = {"Authorization": f"Bearer {token}"}
        if json is not None:
            headers["Content-Type"] = "application/json"
        return await self.http.request(
            method,
            f"{self.api_base}{path}",
            headers=headers,
            json=json,
            params=params,
        )

    @staticmethod
    def _to_error(resp: httpx.Response) -> GenesysApiError:
        code = "unknown"
        message = resp.text[:300]
        try:
            body = resp.json()
            if isinstance(body, dict):
                code = body.get("code") or code
                message = body.get("message") or message
                reasons = _reasons(body, general=message)
                if reasons:
                    message = f"{message} ({'; '.join(reasons)})"
        except ValueError:
            pass
        return GenesysApiError(resp.status_code, code, message)


MAX_REASONS = 3  # enough to say why; an error line stays readable
MAX_REASON_CHARS = 200


def _reasons(body: dict, *, general: str) -> list[str]:
    """The specific reasons Genesys lists under a general message such as "Validation error":
    each entry of `errors` (its message) and of `details` (its field and error code), distinct,
    at most MAX_REASONS. Without them a refusal says only that it was refused."""
    found: list[str] = []
    entries = [*(body.get("errors") or []), *(body.get("details") or [])]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        text = entry.get("message") or " ".join(
            str(entry[key]) for key in ("fieldName", "errorCode") if entry.get(key)
        )
        text = str(text).strip()[:MAX_REASON_CHARS]
        if text and text != general and text not in found:
            found.append(text)
    return found[:MAX_REASONS]
