"""The Monitor page's local server. It lets the page's Refresh button ask for a snapshot, and
nothing else.

A refresh runs a command that uses your org's credentials, so no other site in the browser and
no other request shape may reach it:

- it listens on 127.0.0.1 only, at its previous port when that is free (the page remembers its
  timed-refresh switch per address), else at a port the system picks;
- it answers only the tab `view` opened: the port is visible to every local process, so `view`
  opens the page with a one-time key, swapped once for a session cookie (HttpOnly,
  SameSite=Strict), and every other request needs that cookie;
- every request must name the server's own address in `Host` (another site's name resolved to
  127.0.0.1, a DNS rebinding, names its own) and, when present, in `Origin`; a request another
  site started (`Sec-Fetch-Site` cross-site or same-site, so another port on this machine too)
  is refused;
- it serves three things, GET and HEAD only, never a listing: the page, the page's stamp and the
  voice tests' report files. Nothing else in the project folder has an address: never a `*.env`,
  anything under a dot-folder, the project file, or a path outside the folder;
- `POST /refresh` runs the one runner the server was made with, which takes nothing from the
  request, and only with the session and the token made at this start. The token is put into the
  page as it is served and never written: the second factor against a request another site makes;
- one refresh at a time, at most one every 30 seconds; every answer forbids framing (a click on
  Refresh from another site's frame), caching (the page holds the token) and embedding by another
  site; the page may load nothing from any other address, and a report is served sandboxed, so
  it cannot read the token from the page.

The server never reads credentials: the snapshot's own command does, as when you run it in a
terminal. Standard library only.
"""

from __future__ import annotations

import hmac
import json
import mimetypes
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, unquote

from testing_harness.page import OUTPUT_NAME, STAMP_NAME, TOKEN_MARK

LIFETIME_S = 8 * 3600  # it stops after 8 hours; `view` starts another
MIN_GAP_S = 30  # at most one refresh every 30 seconds
POLL_S = 0.2  # how often the serving loop looks at the clock and tends the key file
PAGE = OUTPUT_NAME
TOKEN_HEADER = "X-Monitor-Token"
SERVER_NAME = "ava-monitor"
REFUSED = "Refused: this server answers its own page only."
BUSY = "Busy: another refresh is running"
UNEXPECTED = "The refresh stopped unexpectedly."
NO_SESSION = "Run view to open this page: this server answers only the tab view opened."
SPENT_KEY = "This link was used already or is not this server's: run view to open the page."
KEPT_MAX = 32  # unspent keys and sessions kept; the oldest goes first
# What has an address, as a path from the project folder: the page, its stamp, a voice report.
REPORT = re.compile(r"voice/reports/[A-Za-z0-9][A-Za-z0-9._-]{0,150}\.html")
_FETCH_SITES = ("same-origin", "none")  # the page itself, or you opening it
_GUARDS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
}
# The page: its own inline styles and script, its stamp and its own server; nothing from anywhere
# else. A report: its own player script, in a sandbox with no origin of its own. Anything else:
# a sandbox with nothing allowed.
_PAGE_POLICY = (
    "default-src 'none'; script-src 'unsafe-inline' 'self'; style-src 'unsafe-inline'; "
    "img-src data:; font-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)
_REPORT_POLICY = "sandbox allow-scripts; frame-ancestors 'none'"
_OTHER_POLICY = "sandbox; frame-ancestors 'none'"


@dataclass(frozen=True)
class Outcome:
    """What a refresh did: ok with the time it finished (ISO), or what stopped it, in plain words
    the page shows as they are."""

    ok: bool
    said: str


Runner = Callable[[], Outcome]


class OneAtATime:
    """One refresh at a time, at most one every MIN_GAP_S seconds, counted from each start."""

    def __init__(self, clock: Callable[[], float]):
        self._clock = clock
        self._lock = threading.Lock()
        self._running = False
        self._last: float | None = None

    def enter(self) -> tuple[int, str] | None:
        """None when a refresh may start now (and it has started); else the status and why not."""
        with self._lock:
            if self._running:
                return 409, BUSY
            now = self._clock()
            if self._last is not None and now - self._last < MIN_GAP_S:
                wait = int(MIN_GAP_S - (now - self._last) + 0.999)
                return 429, f"Wait {wait} seconds: one refresh every {MIN_GAP_S} seconds"
            self._running, self._last = True, now
            return None

    def leave(self) -> None:
        with self._lock:
            self._running = False


class MonitorServer(ThreadingHTTPServer):
    """One project's server: its folder, its runner, its token, the one-time keys it gave out and
    the sessions those keys opened (in memory only, never written), and one refresh at a time."""

    daemon_threads = True

    def __init__(
        self,
        folder: Path,
        runner: Runner,
        token: str,
        clock: Callable[[], float],
        port: int = 0,
    ):
        super().__init__(("127.0.0.1", port), _Handler)
        self.folder = Path(folder).resolve()
        self.runner = runner
        self.token = token
        self.turns = OneAtATime(clock)
        self._held = threading.Lock()
        self._keys: dict[str, None] = {}  # unspent one-time keys, oldest first
        self._sessions: dict[str, None] = {}

    @property
    def host(self) -> str:
        return f"127.0.0.1:{self.server_port}"

    @property
    def origin(self) -> str:
        return f"http://{self.host}"

    @property
    def cookie(self) -> str:
        """The session cookie's name: a browser sends a host's cookies to its every port, so each
        server names its own."""
        return f"monitor-{self.server_port}"

    def issue_key(self) -> str:
        """A new one-time key that opens one session: `view` puts it in the address it opens."""
        key = secrets.token_urlsafe(32)
        with self._held:
            self._keys[key] = None
            _trim(self._keys)
        return key

    def spend_key(self, given: str) -> str | None:
        """A new session for an unspent key, which is spent; else None. Compared in constant time
        with every unspent key."""
        with self._held:
            found = _matching(given, self._keys)
            if found is None:
                return None
            del self._keys[found]
            session = secrets.token_urlsafe(32)
            self._sessions[session] = None
            _trim(self._sessions)
            return session

    def unspent(self, key: str) -> bool:
        with self._held:
            return _matching(key, self._keys) is not None

    def has_session(self, values: Iterable[str]) -> bool:
        with self._held:
            return any(_matching(value, self._sessions) is not None for value in values)

    def server_close(self) -> None:
        """Close, stopping a snapshot still running (the runner's `stop`): every way the server
        ends closes it, so none is left behind with the org's credentials."""
        stop = getattr(getattr(self, "runner", None), "stop", None)  # none yet if bind failed
        try:
            if callable(stop):
                stop()
        finally:
            super().server_close()


def _matching(given: str, kept: Iterable[str]) -> str | None:
    found = None
    for value in list(kept):
        if hmac.compare_digest(_bytes(given), _bytes(value)):
            found = value
    return found


def _trim(kept: dict[str, None]) -> None:
    while len(kept) > KEPT_MAX:
        del kept[next(iter(kept))]


def make(
    folder: Path,
    runner: Runner,
    token: str | None = None,
    clock: Callable[[], float] = time.monotonic,
    port: int = 0,
) -> MonitorServer:
    """A server for the project `folder`, bound and ready, at `port` when it is free, else at a
    port the system picks; a fresh token unless a test names one."""
    token = token or secrets.token_urlsafe(32)
    if 1024 < port < 65536:
        try:
            return MonitorServer(folder, runner, token, clock, port)
        except OSError:
            pass  # taken: any free port will do
    return MonitorServer(folder, runner, token, clock)


def serve_until(
    server: MonitorServer,
    deadline: float,
    clock: Callable[[], float] = time.time,
    tend: Callable[[], None] | None = None,
) -> None:
    """Answer requests until the wall clock reaches `deadline` (its start plus LIFETIME_S): wall
    time, so a laptop asleep for the night still ends it on waking. `tend` runs between requests
    (serve_process keeps a one-time key in its file)."""
    server.timeout = POLL_S
    while clock() < deadline:
        server.handle_request()
        if tend is not None:
            tend()


class _Handler(BaseHTTPRequestHandler):
    server: MonitorServer
    _policy = _OTHER_POLICY  # this answer's content policy; reset for every request

    def version_string(self) -> str:
        return SERVER_NAME

    def handle_one_request(self) -> None:
        """Each request judged afresh, on a kept connection too: no page's policy carries over."""
        self._policy = _OTHER_POLICY
        super().handle_one_request()

    def log_message(self, format: str, *args: object) -> None:
        """No request log: nothing a request carried is kept."""

    def end_headers(self) -> None:
        for name, value in _GUARDS.items():
            self.send_header(name, value)
        self.send_header("Content-Security-Policy", self._policy)
        super().end_headers()

    def do_GET(self) -> None:
        self._file(with_body=True)

    def do_HEAD(self) -> None:
        self._file(with_body=False)

    def do_POST(self) -> None:
        if not self._allowed() or not self._in_session():
            return
        if self.path != "/refresh":
            self._answer(405, {"ok": False, "error": "Only /refresh takes a POST."})
            return
        given = self.headers.get(TOKEN_HEADER, "")
        if not hmac.compare_digest(_bytes(given), _bytes(self.server.token)):
            self._answer(403, {"ok": False, "error": "The refresh needs the page's token."})
            return
        self._refresh()

    def _refresh(self) -> None:
        stopped = self.server.turns.enter()
        if stopped is not None:
            self._answer(stopped[0], {"ok": False, "error": stopped[1]})
            return
        try:
            outcome = self.server.runner()
        except Exception:  # never a traceback to the page; the runner says its own failures
            outcome = Outcome(False, UNEXPECTED)
        finally:
            self.server.turns.leave()
        if outcome.ok:
            self._answer(200, {"ok": True, "at": outcome.said})
        else:
            self._answer(502, {"ok": False, "error": outcome.said})

    def _allowed(self) -> bool:
        """Its own address in Host and, when sent, in Origin; nothing another site started. Each
        header once: a doubled one is refused, whatever it says."""
        hosts = self.headers.get_all("Host") or []
        origins = self.headers.get_all("Origin") or []
        sites = self.headers.get_all("Sec-Fetch-Site") or []
        ok = (
            hosts == [self.server.host]
            and origins in ([], [self.server.origin])
            and (sites == [] or (len(sites) == 1 and sites[0] in _FETCH_SITES))
        )
        if not ok:
            self._refuse(403, REFUSED)
        return ok

    def _in_session(self) -> bool:
        """The cookie of a session a one-time key opened: the tab `view` opened, nothing else."""
        values = []
        for header in self.headers.get_all("Cookie") or []:
            for part in header.split(";"):
                name, _, value = part.strip().partition("=")
                if name == self.server.cookie:
                    values.append(value)
        ok = self.server.has_session(values)
        if not ok:
            self._refuse(403, NO_SESSION)
        return ok

    def _open_session(self, key: str) -> None:
        session = self.server.spend_key(key)
        if session is None:
            self._refuse(403, SPENT_KEY)
            return
        self.send_response(302)
        self.send_header("Location", "/" + PAGE)
        cookie = f"{self.server.cookie}={session}; HttpOnly; SameSite=Strict; Path=/"
        self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _file(self, with_body: bool) -> None:
        if not self._allowed():
            return
        key = _key(self.path)
        if key is not None:
            if with_body:
                self._open_session(key)
            else:
                self._refuse(403, SPENT_KEY)
            return
        if not self._in_session():
            return
        found = _target(self.server.folder, self.path)
        if found == "":
            self.send_response(302)
            self.send_header("Location", "/" + PAGE)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        try:
            body = found.read_bytes() if isinstance(found, Path) else None
        except OSError:
            body = None
        if body is None:
            self._refuse(404, "Not found.")
            return
        ref = found.relative_to(self.server.folder).as_posix()
        if ref == PAGE:
            self._policy = _PAGE_POLICY
            filled = f'<meta name="monitor-token" content="{self.server.token}">'
            body = body.replace(TOKEN_MARK.encode(), filled.encode(), 1)
        elif REPORT.fullmatch(ref):
            self._policy = _REPORT_POLICY
        self.send_response(200)
        self.send_header("Content-Type", _kind(found.name))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if with_body:
            self.wfile.write(body)

    def _refuse(self, status: int, said: str) -> None:
        """A refusal in plain words: JSON for the page's POST, text for a page or file."""
        if self.command == "POST":
            self._answer(status, {"ok": False, "error": said})
            return
        body = (said + "\n").encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _answer(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


def _key(raw: str) -> str | None:
    """The one-time key of `/?k=<key>` (any key, judged later; "" when it is empty or doubled),
    or None when the request is not a key's."""
    path, _, query = raw.partition("?")
    if not query or "k=" not in query:
        return None
    keys = parse_qs(query.split("#", 1)[0], keep_blank_values=True).get("k", [])
    if path != "/":
        return ""
    return keys[0] if len(keys) == 1 else ""


def served(ref: str, folder: Path) -> str | None:
    """`ref`, a path from the project folder, as the posix path the server may serve; None when
    it has no address. Two rules, both of which must hold. The folder's: no absolute path, no
    `..`, no dotfile or dot-folder, no env file, and the path must resolve (a link followed)
    inside the folder to a path those rules allow, so a link to the credentials file is refused
    as its target is. The server's: the page, its stamp or a voice report, nothing else."""
    text = str(ref).strip().replace("\\", "/")
    if not text or PurePosixPath(text).is_absolute():
        return None
    parts = [part for part in PurePosixPath(text).parts if part != "."]
    if not parts or any(_refused(part) for part in parts):
        return None
    path = PurePosixPath(*parts).as_posix()
    if path not in (PAGE, STAMP_NAME) and not REPORT.fullmatch(path):
        return None
    root = Path(folder).resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root):
        return None
    if target.relative_to(root).as_posix() != path:  # reached through a link: never served
        return None
    return path


def _refused(part: str) -> bool:
    """A segment never served: `..`, a dotfile or dot-folder (.state, .env, .git), or an env
    file (main.env, prod.env.bak)."""
    name = part.lower()
    return part.startswith(".") or name.endswith(".env") or ".env." in name


def _target(folder: Path, raw: str) -> Path | str | None:
    """The file a request's path names: "" for the root (it leads to the page), None when it has
    no address or is no file (a folder is never listed). The query is dropped; the path is
    decoded once, then judged whole, so an encoded `..` or dot-folder is refused too."""
    path = raw.split("?", 1)[0].split("#", 1)[0]
    if not path.startswith("/"):
        return None
    try:
        text = unquote(path, errors="strict")
    except UnicodeDecodeError:
        return None
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        return None
    text = text[1:]
    if text == "":
        return ""
    ref = served(text, folder)
    if ref is None or ref != text:  # only a file's one plain address, never another spelling of it
        return None
    target = folder / ref
    try:
        return target if target.is_file() else None
    except (OSError, ValueError):
        return None


def _kind(name: str) -> str:
    kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
    textual = kind.startswith("text/") or kind in ("application/javascript", "application/json")
    return kind + "; charset=utf-8" if textual else kind


def _bytes(text: str) -> bytes:
    return text.encode("utf-8", "replace")
