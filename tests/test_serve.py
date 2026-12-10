"""The Monitor page's local server (testing_harness.serve): what it serves and to whom, and how
the Refresh button's request is taken. Each test runs a real server on 127.0.0.1 with a runner
of its own, so no snapshot is taken and no org is read."""

import contextlib
import http.client
import json
import shutil
import threading
from pathlib import Path

import pytest

from testing_harness import page, serve

FIXTURES = Path(__file__).parent / "fixtures" / "page"
TOKEN = "the-page-token"
TAKEN = "2026-12-09T15:31:00+00:00"


class Runner:
    """A snapshot that is never taken: it counts its runs, and can be held open."""

    def __init__(self, outcome: serve.Outcome | None = None):
        self.outcome = outcome or serve.Outcome(True, TAKEN)
        self.runs = 0
        self.started = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def __call__(self) -> serve.Outcome:
        self.runs += 1
        self.started.set()
        self.release.wait(10)
        return self.outcome


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def folder(tmp_path) -> Path:
    """A project folder with its page written, a report, and what must never be served."""
    made = Path(shutil.copytree(FIXTURES / "healthy", tmp_path / "project"))
    (made / "main.env").write_text("Client Secret: never-served\n", encoding="utf-8")
    (made / ".env").write_text("SECRET=never-served\n", encoding="utf-8")
    (made / ".state").mkdir()
    (made / ".state" / "serve.json").write_text('{"port": 1}', encoding="utf-8")
    (made / "notes.txt").write_text("not the page's", encoding="utf-8")
    reports = made / "voice" / "reports"
    reports.mkdir(parents=True)
    (reports / "orders-R1.html").write_text("<p>a voice test</p>", encoding="utf-8")
    (reports / "linked.html").symlink_to(made / "main.env")
    (made / "linked.html").symlink_to(made / "main.env")
    page.render(made)
    return made


@contextlib.contextmanager
def running(server):
    """`server` answering requests until the block ends; then it is closed."""
    done = threading.Event()
    wall = lambda: 1.0 if done.is_set() else 0.0  # noqa: E731  (the loop's clock: past its end once done)
    thread = threading.Thread(target=serve.serve_until, args=(server, 1.0, wall), daemon=True)
    thread.start()
    try:
        yield server
    finally:
        done.set()
        thread.join(5)
        server.server_close()


@pytest.fixture
def served(folder):
    """A running server over `folder`: (server, runner, clock)."""
    runner, clock = Runner(), Clock()
    with running(serve.make(folder, runner, token=TOKEN, clock=clock)) as server:
        yield server, runner, clock


def ask(server, method: str, path: str, headers: dict | None = None):
    """One request to the server: (status, headers, body)."""
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    try:
        conn.request(method, path, headers={"Host": server.host, **(headers or {})})
        answer = conn.getresponse()
        return answer.status, dict(answer.getheaders()), answer.read().decode()
    finally:
        conn.close()


def session(server) -> dict:
    """The cookie of a tab `view` opened: a one-time key swapped for a session."""
    status, headers, _ = ask(server, "GET", f"/?k={server.issue_key()}")
    assert status == 302 and headers["Location"] == "/monitor.html"
    return {"Cookie": headers["Set-Cookie"].split(";")[0]}


def refresh(server, headers: dict):
    status, _, body = ask(server, "POST", "/refresh", headers)
    return status, json.loads(body)


def test_it_listens_on_this_machine_only(served):
    server, _, _ = served
    assert server.server_address[0] == "127.0.0.1"
    assert server.server_port > 0


def test_the_tab_view_opened_gets_the_page_with_the_token_and_nothing_cacheable(served):
    server, _, _ = served
    status, headers, body = ask(server, "GET", "/monitor.html", session(server))
    assert status == 200 and headers["Content-Type"] == "text/html; charset=utf-8"
    assert f'<meta name="monitor-token" content="{TOKEN}">' in body
    assert page.TOKEN_MARK not in body
    assert headers["Cache-Control"] == "no-store" and headers["X-Frame-Options"] == "DENY"
    policy = headers["Content-Security-Policy"]
    assert "default-src 'none'" in policy and "frame-ancestors 'none'" in policy
    assert "http:" not in policy and "https:" not in policy and "*" not in policy


def test_the_token_is_never_written_into_the_file(served, folder):
    server, _, _ = served
    ask(server, "GET", "/monitor.html", session(server))
    assert TOKEN not in (folder / "monitor.html").read_text(encoding="utf-8")


def test_without_a_session_nothing_is_served(served):
    server, runner, _ = served
    for path in ("/monitor.html", "/", "/monitor-stamp.js", "/voice/reports/orders-R1.html"):
        status, _, body = ask(server, "GET", path)
        assert status == 403 and "Run view to open this page" in body
    status, said = refresh(server, {serve.TOKEN_HEADER: TOKEN})
    assert status == 403 and said["ok"] is False and runner.runs == 0


def test_a_key_opens_one_session_and_only_once(served):
    server, _, _ = served
    key = server.issue_key()
    assert ask(server, "GET", f"/?k={key}")[0] == 302
    status, _, body = ask(server, "GET", f"/?k={key}")
    assert status == 403 and "used already" in body
    assert ask(server, "GET", "/?k=not-a-key")[0] == 403
    assert ask(server, "HEAD", f"/?k={server.issue_key()}")[0] == 403  # a key is spent by GET only


@pytest.mark.parametrize(
    "path",
    [
        "/.env",
        "/main.env",
        "/MAIN.ENV",
        "/.state/serve.json",
        "/%2Estate/serve.json",
        "/project.json",
        "/monitor.json",
        "/notes.txt",
        "/linked.html",
        "/voice/reports/linked.html",
        "/voice/reports/../../main.env",
        "/voice/reports/%2E%2E/%2E%2E/main.env",
        "/..%2Fmain.env",
        "/../main.env",
        "//etc/passwd",
        "/monitor.html/",
        "/./monitor.html",
        "/monitor.html%00.env",
    ],
)
def test_a_dot_file_an_env_file_and_anything_but_the_page_have_no_address(served, path):
    server, _, _ = served
    status, _, body = ask(server, "GET", path, session(server))
    assert status == 404
    assert "never-served" not in body and "Secret" not in body


@pytest.mark.parametrize("path", ["/voice/", "/voice/reports/", "/voice", "/.state/"])
def test_a_folder_is_never_listed(served, path):
    server, _, _ = served
    status, _, body = ask(server, "GET", path, session(server))
    assert status == 404 and "orders-R1" not in body


def test_the_root_leads_to_the_page_and_the_stamp_is_served(served):
    server, _, _ = served
    cookie = session(server)
    status, headers, _ = ask(server, "GET", "/", cookie)
    assert status == 302 and headers["Location"] == "/monitor.html"
    status, _, body = ask(server, "GET", "/monitor-stamp.js", cookie)
    assert status == 200 and body.startswith("window.__monitorStamp = ")


def test_a_voice_report_is_served_in_a_sandbox_without_the_token(served):
    server, _, _ = served
    status, headers, body = ask(server, "GET", "/voice/reports/orders-R1.html", session(server))
    assert status == 200 and body == "<p>a voice test</p>"
    assert headers["Content-Security-Policy"].startswith("sandbox allow-scripts;")
    assert TOKEN not in body


def test_a_request_from_another_site_or_under_another_name_is_refused(served):
    server, runner, _ = served
    cookie = session(server)
    good = {**cookie, serve.TOKEN_HEADER: TOKEN}
    for wrong in (
        {"Host": f"localhost:{server.server_port}"},
        {"Host": "evil.example"},
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
    ):
        assert ask(server, "GET", "/monitor.html", {**cookie, **wrong})[0] == 403
        status, said = refresh(server, {**good, **wrong})
        assert status == 403 and said == {"ok": False, "error": serve.REFUSED}
    assert runner.runs == 0


def test_a_refresh_needs_the_pages_token(served):
    server, runner, _ = served
    cookie = session(server)
    for headers in (cookie, {**cookie, serve.TOKEN_HEADER: "a-guess"}):
        status, said = refresh(server, headers)
        assert status == 403 and said == {
            "ok": False,
            "error": "The refresh needs the page's token.",
        }
    assert runner.runs == 0


def test_a_refresh_runs_the_snapshot_once_and_says_when(served):
    server, runner, _ = served
    status, said = refresh(server, {**session(server), serve.TOKEN_HEADER: TOKEN})
    assert (status, said) == (200, {"ok": True, "at": TAKEN})
    assert runner.runs == 1


def test_only_refresh_takes_a_post(served):
    server, runner, _ = served
    status, _, body = ask(
        server, "POST", "/monitor.html", {**session(server), serve.TOKEN_HEADER: TOKEN}
    )
    assert status == 405 and json.loads(body)["ok"] is False and runner.runs == 0


def test_one_refresh_at_a_time_and_at_most_one_every_30_seconds(served):
    server, runner, clock = served
    headers = {**session(server), serve.TOKEN_HEADER: TOKEN}
    runner.release.clear()
    first: list = []
    thread = threading.Thread(target=lambda: first.append(refresh(server, headers)))
    thread.start()
    assert runner.started.wait(10)
    status, said = refresh(server, headers)  # while the first still runs
    assert (status, said) == (409, {"ok": False, "error": serve.BUSY})
    runner.release.set()
    thread.join(10)
    assert first == [(200, {"ok": True, "at": TAKEN})]
    clock.now += 12
    status, said = refresh(server, headers)
    assert status == 429 and said["error"] == "Wait 18 seconds: one refresh every 30 seconds"
    clock.now += 18
    assert refresh(server, headers)[0] == 200
    assert runner.runs == 2


def test_a_refresh_that_fails_says_why_in_the_runners_words(folder):
    runner = Runner(serve.Outcome(False, "Couldn't take the snapshot: the org could not be read"))
    with running(serve.make(folder, runner, token=TOKEN)) as server:
        status, said = refresh(server, {**session(server), serve.TOKEN_HEADER: TOKEN})
    assert status == 502
    assert said == {"ok": False, "error": "Couldn't take the snapshot: the org could not be read"}


def test_a_runner_that_breaks_never_sends_its_traceback(folder):
    def broken() -> serve.Outcome:
        raise RuntimeError("Client Secret: never-served")

    with running(serve.make(folder, broken, token=TOKEN)) as server:
        status, said = refresh(server, {**session(server), serve.TOKEN_HEADER: TOKEN})
        again = refresh(server, {**session(server), serve.TOKEN_HEADER: TOKEN})
    assert (status, said) == (502, {"ok": False, "error": serve.UNEXPECTED})
    assert again[0] == 429  # and the server is free again: the next is only too soon


def test_closing_the_server_stops_a_snapshot_still_running(folder):
    stopped = []

    class Held(Runner):
        def stop(self) -> None:
            stopped.append(True)

    server = serve.make(folder, Held(), token=TOKEN)
    server.server_close()
    assert stopped == [True]


@pytest.mark.parametrize(
    ("ref", "kept"),
    [
        ("monitor.html", "monitor.html"),
        ("./monitor.html", "monitor.html"),
        ("monitor-stamp.js", "monitor-stamp.js"),
        ("voice/reports/orders-R1.html", "voice/reports/orders-R1.html"),
        ("voice/reports/.hidden.html", None),
        ("voice/reports/main.env.html", None),
        ("voice/recordings/orders/R1/a.mp3", None),
        ("project.json", None),
        ("", None),
        ("/etc/passwd", None),
    ],
)
def test_what_has_an_address(folder, ref, kept):
    assert serve.served(ref, folder) == kept
