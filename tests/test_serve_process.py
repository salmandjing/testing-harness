"""The life of the Monitor page's server (testing_harness.serve_process): started once per
project in the background, found again and reused, stopped on request. These tests start the
real server process on 127.0.0.1; none takes a snapshot."""

import http.client
import json
import os
import shutil
import stat
from pathlib import Path

import pytest

from testing_harness import page, serve, serve_process
from testing_harness.project import STATE_DIR

FIXTURES = Path(__file__).parent / "fixtures" / "page"


@pytest.fixture
def project(tmp_path):
    """A project with its page written; its server, if a test starts one, is stopped after."""
    path = Path(shutil.copytree(FIXTURES / "healthy", tmp_path / "project")) / "project.json"
    page.render(path.parent)
    yield path
    serve_process.stop(path)


def get(url: str, cookie: str | None = None):
    """One GET of `url` on the local server: (status, headers, body)."""
    host, _, path = url.removeprefix("http://").partition("/")
    conn = http.client.HTTPConnection(host, timeout=10)
    try:
        conn.request("GET", "/" + path, headers={"Cookie": cookie} if cookie else {})
        answer = conn.getresponse()
        return answer.status, dict(answer.getheaders()), answer.read().decode()
    finally:
        conn.close()


def test_no_server_until_view_starts_one(project):
    assert serve_process.read(project.parent) is None
    assert serve_process.stop(project) == serve_process.NONE_RUNNING


def test_a_server_is_started_serves_the_tab_its_key_opens_and_is_reused(project):
    record = serve_process.ensure(project)
    assert record.port > 1024 and record.pid != os.getpid()
    state = project.parent / STATE_DIR
    assert json.loads((state / serve_process.RECORD).read_text())["port"] == record.port
    for name in (serve_process.RECORD, serve_process.LOG, serve_process.PORT):
        assert stat.S_IMODE((state / name).stat().st_mode) == 0o600  # yours alone to read

    link = serve_process.link(project, record)
    assert link.startswith(f"http://127.0.0.1:{record.port}/?k=")
    status, headers, _ = get(link)
    assert status == 302 and headers["Location"] == "/" + serve.PAGE
    cookie = headers["Set-Cookie"].split(";")[0]
    status, headers, body = get(serve_process.address(record.port), cookie)
    assert status == 200 and headers["Server"] == serve.SERVER_NAME
    assert "<title>AVA Monitor</title>" in body
    assert get(link)[0] == 403  # the key worked once
    assert get(serve_process.address(record.port))[0] == 403  # and no other tab is answered

    again = serve_process.ensure(project)
    assert again == record  # found and reused, not started twice
    another = serve_process.link(project, again)
    assert another and another != link


def test_the_record_never_holds_the_token_or_a_key(project):
    record = serve_process.ensure(project)
    key = serve_process.claim_key(project.parent)
    state = project.parent / STATE_DIR
    kept = (state / serve_process.RECORD).read_text()
    assert set(json.loads(kept)) == {"port", "pid", "startedAt"}
    assert key and key not in kept
    assert record.started_at.endswith("+00:00")


def test_stop_ends_the_server_and_the_next_start_takes_the_same_port(project):
    record = serve_process.ensure(project)
    assert serve_process.stop(project) == f"Stopped the page server (port {record.port})."
    assert serve_process.read(project.parent) is None
    assert not (project.parent / STATE_DIR / serve_process.KEY).exists()
    with pytest.raises(OSError):
        get(serve_process.address(record.port))
    assert serve_process.stop(project) == serve_process.NONE_RUNNING
    again = serve_process.ensure(project)
    assert again.pid != record.pid and again.port == record.port


def test_a_record_left_by_a_server_that_died_gets_no_other_process_stopped(project):
    state = project.parent / STATE_DIR
    state.mkdir()
    left = {"port": 9, "pid": os.getpid(), "startedAt": "2026-12-09T15:30:00+00:00"}
    (state / serve_process.RECORD).write_text(json.dumps(left))
    assert serve_process.stop(project) == "The page server had already stopped."
    assert (
        serve_process.read(project.parent) is None
    )  # and this process, whose pid it named, runs on


def test_a_server_that_cannot_start_says_why(project, monkeypatch):
    monkeypatch.setattr(serve_process, "_command", lambda path: ["/no/such/python"])
    with pytest.raises(serve_process.NotServed):
        serve_process.ensure(project)
    assert serve_process.read(project.parent) is None
