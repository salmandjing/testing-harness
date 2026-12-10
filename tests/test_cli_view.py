"""`th <project> view` (testing_harness.cli_view): the page is written, then opened from the
project's local server, or from its file. No test opens a real browser, and only the last
starts a real server."""

import argparse
import http.client
import shutil
from pathlib import Path

import pytest

from testing_harness import cli, cli_view, serve_process
from testing_harness.project import load

FIXTURES = Path(__file__).parent / "fixtures" / "page"
LINK = "http://127.0.0.1:50123/?k=a-one-time-key"


@pytest.fixture
def project(tmp_path) -> Path:
    return Path(shutil.copytree(FIXTURES / "healthy", tmp_path / "project")) / "project.json"


@pytest.fixture
def opened(monkeypatch) -> list[str]:
    """Every address `view` asked the browser to open, in order; no browser is opened."""
    seen: list[str] = []
    monkeypatch.setattr(cli_view.webbrowser, "open", lambda address: seen.append(address) or True)
    return seen


def view(path: Path, *options: str) -> int:
    """Run `view` as the command line does, with its own options only."""
    top = argparse.ArgumentParser()
    commands = top.add_subparsers(dest="command")
    cli_view.register(commands, argparse.ArgumentParser(add_help=False))
    args = top.parse_args(["view", *options])
    project = load(path) if path.exists() else None
    return cli_view.COMMANDS["view"](cli.Context(path=path, args=args, project=project))


def served(monkeypatch, link: str | None = LINK, note: str = "") -> None:
    monkeypatch.setattr(cli_view, "_served", lambda path: (link, note))


def test_view_writes_the_page_and_opens_it_from_the_local_server(
    project, opened, monkeypatch, capsys
):
    served(monkeypatch)
    assert view(project) == 0
    assert (project.parent / "monitor.html").is_file()
    assert opened == [LINK]
    assert capsys.readouterr().out == f"page: {LINK}\n"


def test_no_open_prints_the_address_and_opens_nothing(project, opened, monkeypatch, capsys):
    served(monkeypatch)
    assert view(project, "--no-open") == 0
    assert opened == []
    out = capsys.readouterr().out.splitlines()
    assert out == [f"page: {LINK}", "this address opens the page once: run view again for another"]


def test_file_opens_the_page_from_its_file_and_starts_no_server(
    project, opened, monkeypatch, capsys
):
    monkeypatch.setattr(cli_view, "_served", lambda path: pytest.fail("no server with --file"))
    assert view(project, "--file") == 0
    address = (project.parent / "monitor.html").resolve().as_uri()
    assert opened == [address] and address.startswith("file://")
    assert capsys.readouterr().out == f"page: {address}\n"
    assert not (project.parent / ".state").exists()


def test_when_the_server_cannot_start_the_page_opens_from_its_file_and_view_says_so(
    project, opened, monkeypatch, capsys
):
    def refused(path):
        raise serve_process.NotServed("it stopped as it started, exit 1")

    monkeypatch.setattr(serve_process, "ensure", refused)
    assert view(project) == 0
    address = (project.parent / "monitor.html").resolve().as_uri()
    assert opened == [address]
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"page: {address}"
    assert out[1].startswith("the page server did not start (it stopped as it started, exit 1)")
    assert "no Refresh button" in out[1]


def test_when_no_key_comes_the_page_opens_from_its_file(project, opened, monkeypatch, capsys):
    record = serve_process.Record(50123, 1, "2026-12-09T15:30:00+00:00")
    monkeypatch.setattr(serve_process, "ensure", lambda path: record)
    monkeypatch.setattr(serve_process, "link", lambda path, found: None)
    assert view(project) == 0
    assert opened == [(project.parent / "monitor.html").resolve().as_uri()]
    assert cli_view.NO_KEY in capsys.readouterr().out


def test_stop_stops_the_server_and_writes_no_page(project, opened, monkeypatch, capsys):
    monkeypatch.setattr(serve_process, "stop", lambda path: "Stopped the page server (port 50123).")
    assert view(project, "--stop") == 0
    assert capsys.readouterr().out == "Stopped the page server (port 50123).\n"
    assert opened == [] and not (project.parent / "monitor.html").exists()


def test_a_browser_that_cannot_be_opened_is_said(project, monkeypatch, capsys):
    served(monkeypatch)
    monkeypatch.setattr(cli_view.webbrowser, "open", lambda address: False)
    assert view(project) == 0
    assert capsys.readouterr().out.splitlines() == [f"page: {LINK}", cli_view.NOT_OPENED]


def test_view_before_the_first_snapshot_still_writes_and_opens_the_page(
    tmp_path, opened, monkeypatch
):
    path = Path(shutil.copytree(FIXTURES / "no-snapshot", tmp_path / "new")) / "project.json"
    served(monkeypatch)
    assert view(path) == 0
    assert "HARBOR-04" in (path.parent / "monitor.html").read_text(encoding="utf-8")
    assert opened == [LINK]


def test_view_of_no_project_is_refused_and_writes_nothing(tmp_path, opened):
    with pytest.raises(cli.Refused, match="no project at"):
        view(tmp_path / "projects" / "NONE" / "project.json")
    assert opened == [] and list(tmp_path.iterdir()) == []


def test_through_the_command_line_view_serves_a_page_one_tab_can_open(project, opened, capsys):
    """The whole path, with the real server: `th <project.json> view`, then --stop."""
    try:
        assert cli.main([str(project), "view"]) == 0
        (link,) = opened
        assert link.startswith("http://127.0.0.1:") and "/?k=" in link
        assert capsys.readouterr().out == f"page: {link}\n"
        host, _, rest = link.removeprefix("http://").partition("/")
        conn = http.client.HTTPConnection(host, timeout=10)
        conn.request("GET", "/" + rest)
        answer = conn.getresponse()
        answer.read()
        conn.close()
        assert answer.status == 302 and answer.getheader("Location") == "/monitor.html"
    finally:
        assert cli.main([str(project), "view", "--stop"]) == 0
    assert capsys.readouterr().out.startswith("Stopped the page server (port ")
