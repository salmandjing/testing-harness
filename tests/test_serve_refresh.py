"""The snapshot the Monitor page's server runs on a refresh (testing_harness.serve_refresh): its
command line, its environment without any credential, and what it says when it stops. No test
runs the real `monitor` command: each runs a small command of its own."""

import json
import shutil
import sys
import time
from pathlib import Path

import pytest

from testing_harness import page, serve_refresh

FIXTURES = Path(__file__).parent / "fixtures" / "page"
SECRET = "kq3Zp9Lx2Vb7Nw4Rt8Ys1Md6Hc0Jf5Ga"  # shaped like a client secret; made up


def python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def project_file(tmp_path: Path, name: str = "healthy") -> Path:
    return Path(shutil.copytree(FIXTURES / name, tmp_path / name)) / "project.json"


def test_the_command_is_the_monitor_command_for_the_org_on_the_page(tmp_path):
    path = project_file(tmp_path)
    argv = serve_refresh.command(path, python="py")
    assert argv[:3] == ["py", "-c", serve_refresh.ENTRY]
    assert argv[3:] == [str(path), "monitor", "--org", "main"]


def test_with_no_snapshot_yet_the_command_names_no_org(tmp_path):
    path = project_file(tmp_path, "no-snapshot")
    assert serve_refresh.command(path, python="py")[3:] == [str(path), "monitor"]


def test_an_org_the_project_no_longer_has_is_not_named(tmp_path):
    path = project_file(tmp_path)
    snapshot = json.loads((path.parent / "monitor.json").read_text(encoding="utf-8"))
    for org in ("gone", "--help", 7, None):
        held = json.dumps({**snapshot, "org": org})
        (path.parent / "monitor.json").write_text(held, encoding="utf-8")
        assert serve_refresh.command(path, python="py")[3:] == [str(path), "monitor"]


def test_nothing_but_the_projects_own_org_key_reaches_the_command_line(tmp_path):
    path = project_file(tmp_path)
    project = json.loads(path.read_text(encoding="utf-8"))
    odd = "main; rm -rf ~"
    path.write_text(
        json.dumps({**project, "orgs": {odd: project["orgs"]["main"]}}), encoding="utf-8"
    )
    snapshot = json.loads((path.parent / "monitor.json").read_text(encoding="utf-8"))
    (path.parent / "monitor.json").write_text(
        json.dumps({**snapshot, "org": odd}), encoding="utf-8"
    )
    with pytest.raises(serve_refresh.Refused, match="not a plain name"):
        serve_refresh.command(path)
    said = serve_refresh.Refresh(lambda: serve_refresh.command(path), tmp_path)()
    assert said.ok is False and said.said.startswith("The snapshot was not run: the org key")
    assert odd not in said.said


def test_a_project_file_that_cannot_be_read_is_said_plainly(tmp_path):
    missing = tmp_path / "project.json"
    said = serve_refresh.Refresh(lambda: serve_refresh.command(missing), tmp_path)()
    assert said.ok is False
    assert said.said.startswith("The snapshot was not run: the project file could not be read")
    assert str(tmp_path) not in said.said


def test_the_snapshot_runs_with_no_credential_in_its_environment():
    env = {
        "PATH": "/usr/bin",
        "HOME": "/home/you",
        "GENESYS_CLIENT_ID": "id",
        "GENESYS_CLIENT_SECRET": SECRET,
        "AVA_HABITAT": "prod",
        "AVA_V2_FLOW_DIVISION": "d",
        "OPENAI_API_KEY": SECRET,
        "My_Token": SECRET,
        "DB_PASSWORD": "x",
    }
    assert serve_refresh.without_credentials(env) == {"PATH": "/usr/bin", "HOME": "/home/you"}
    child = serve_refresh.child_env({**env, "PYTHONPATH": "/elsewhere"})
    assert SECRET not in child.values()
    assert child["PYTHONPATH"].split(":") == [str(serve_refresh.SOURCES), "/elsewhere"]


def test_a_snapshot_that_ends_well_says_when(tmp_path, monkeypatch):
    monkeypatch.setenv("GENESYS_CLIENT_SECRET", SECRET)
    code = "import os, sys; sys.exit(1 if 'GENESYS_CLIENT_SECRET' in os.environ else 0)"
    said = serve_refresh.run(python(code), tmp_path)
    assert said.ok is True and said.said.endswith("+00:00")


def test_a_refusal_is_said_in_its_own_words_without_its_prefix(tmp_path):
    code = (
        "import sys; print('working...'); "
        "print('refused: no Monitor target in org main', file=sys.stderr); sys.exit(2)"
    )
    said = serve_refresh.run(python(code), tmp_path)
    assert said == serve_refresh.Outcome(
        False, "Couldn't take the snapshot: no Monitor target in org main"
    )


@pytest.mark.parametrize(
    "line",
    [
        "refused: no credentials file at /Users/you/th/projects/ACME/main.env: write one",
        "refused: projects/ACME/prod.env.bak holds no Client Secret",
        f"refused: the org refused the client (secret {SECRET})",
        "refused: C:\\th\\projects\\ACME\\main.ENV is missing",
    ],
)
def test_what_stopped_it_never_carries_a_secret_or_a_credentials_file_path(line):
    said = serve_refresh.plain(f"reading...\n{line}\n", 2)
    assert said.startswith("Couldn't take the snapshot: ")
    assert ".env" not in said.lower() and SECRET not in said and "projects" not in said
    assert "the credentials file" in said or "[hidden]" in said


def test_a_traceback_is_only_its_exit_code():
    stderr = f'Traceback (most recent call last):\n  File "/x/session.py"\nKeyError: {SECRET!r}\n'
    said = serve_refresh.plain(stderr, 1)
    assert said == (
        "The snapshot stopped on an unexpected error (exit 1): run the monitor command in a "
        "terminal to see it."
    )


def test_what_stopped_it_is_cut_short_and_says_so_when_it_said_nothing():
    assert serve_refresh.plain("", 3) == "The snapshot stopped (exit 3) without saying why."
    long = serve_refresh.plain("refused: " + "the read stopped " * 60, 2)
    assert len(long) == serve_refresh.SAID_MAX and long.endswith("…")
    assert serve_refresh.plain("\x1b[31mrefused: red\x1b[0m\n", 2).endswith(": red")


def test_a_snapshot_that_takes_too_long_is_stopped_with_all_it_started(tmp_path):
    marker = tmp_path / "still-running"
    later = "import sys, time; time.sleep(2); open(sys.argv[1], 'w').close()"
    code = (
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]])\n"
        "time.sleep(30)\n"
    )
    began = time.monotonic()
    said = serve_refresh.run([*python(code), later, str(marker)], tmp_path, timeout=1)
    assert said == serve_refresh.Outcome(False, "The snapshot took over 1 seconds and was stopped.")
    assert time.monotonic() - began < 15
    time.sleep(2.5)
    assert not marker.exists()  # what the snapshot started was stopped with it


def test_a_command_that_cannot_start_says_so_without_a_path(tmp_path):
    said = serve_refresh.run([str(tmp_path / "no-such-python")], tmp_path)
    assert said.ok is False and said.said.startswith("The snapshot could not start: ")
    assert str(tmp_path) not in said.said


def test_after_a_snapshot_the_page_is_written_again(tmp_path):
    path = project_file(tmp_path)
    written = []
    refresh = serve_refresh.Refresh(
        lambda: python("pass"), tmp_path, after=lambda: written.append(page.render(path.parent))
    )
    assert refresh().ok is True
    assert written == [path.parent / "monitor.html"] and written[0].is_file()


def test_a_page_that_cannot_be_written_is_said_and_a_failed_snapshot_writes_none(tmp_path):
    def broken() -> None:
        raise OSError("disk full")

    assert serve_refresh.Refresh(lambda: python("pass"), tmp_path, after=broken)() == (
        serve_refresh.Outcome(False, serve_refresh.NOT_WRITTEN)
    )
    calls = []
    failing = serve_refresh.Refresh(
        lambda: python("import sys; sys.exit(2)"), tmp_path, after=lambda: calls.append(1)
    )
    assert failing().ok is False and calls == []


def test_a_stopped_runner_takes_no_more_snapshots(tmp_path):
    refresh = serve_refresh.Refresh(lambda: python("pass"), tmp_path)
    refresh.stop()
    assert refresh() == serve_refresh.Outcome(False, serve_refresh.STOPPED)


def test_the_real_runner_starts_the_cli_the_way_th_does(tmp_path):
    """The real command line, run for a project with no Monitor target: `monitor` refuses before
    it reads any org, and the refusal comes back in its own words."""
    path = project_file(tmp_path, "no-snapshot")
    said = serve_refresh.runner(path, timeout=60)()
    assert said.ok is False
    assert said.said.startswith("Couldn't take the snapshot: ")
    assert "unexpected error" not in said.said
