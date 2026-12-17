"""A copy of the tool in a folder a cloud drive syncs is said out loud (synced). The tool keeps
each org's client secret, the OpenAI key and every test call's recording in its folder and says
they stay on this machine; in a folder OneDrive, iCloud Drive, Dropbox, Google Drive or Box
syncs, they do not (seen 2026-12-16: a clone on a Desktop that OneDrive backs up). Setup stops
there, before installing anything; every command run there warns. Judged on the real path, so a
Desktop that is a link into such a folder counts. Every folder here is made under tmp_path."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from testing_harness import cli, synced

SETUP = Path(__file__).resolve().parents[1] / "scripts" / "setup.sh"
ONEDRIVE = ("Library", "CloudStorage", "OneDrive-Northwind Traders", "Desktop")


@pytest.mark.parametrize(
    ("parts", "drive"),
    [
        (ONEDRIVE, "OneDrive"),
        (
            ("Library", "CloudStorage", "GoogleDrive-someone@example.com", "My Drive"),
            "Google Drive",
        ),
        (("Library", "CloudStorage", "Dropbox"), "Dropbox"),
        (("Library", "CloudStorage", "Box-Box"), "Box"),
        (("Library", "Mobile Documents", "com~apple~CloudDocs"), "iCloud Drive"),
        (("code",), None),
        (("Desktop",), None),
    ],
)
def test_a_folder_a_cloud_drive_syncs_is_named_by_its_drive(tmp_path, parts, drive):
    path = tmp_path.joinpath(*parts, "testing-harness")
    path.mkdir(parents=True)

    assert synced.drive(path) == drive


@pytest.mark.parametrize(
    ("name", "drive"),
    [
        ("OneDrive", "OneDrive"),
        ("OneDrive - Northwind Traders", "OneDrive"),
        ("Dropbox", "Dropbox"),
        ("Dropbox (Northwind)", "Dropbox"),
        ("Google Drive", "Google Drive"),
        ("code", None),
    ],
)
def test_a_sync_client_s_folder_in_the_home_folder_is_one_too(tmp_path, monkeypatch, name, drive):
    # Linux clients, and older Mac ones, sync a folder named after them in the home folder
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    path = home / name / "testing-harness"
    path.mkdir(parents=True)

    assert synced.drive(path) == drive


def test_a_project_named_like_a_drive_is_not_one(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    path = home / "code" / "testing-harness" / "projects" / "Dropbox"
    path.mkdir(parents=True)

    assert synced.drive(path) is None


def test_a_desktop_that_links_into_a_synced_folder_counts(tmp_path):
    # OneDrive's Desktop backup leaves ~/Desktop a link into its own folder
    real = tmp_path.joinpath(*ONEDRIVE)
    real.mkdir(parents=True)
    (tmp_path / "Desktop").symlink_to(real)

    assert synced.drive(tmp_path / "Desktop" / "testing-harness" / "projects") == "OneDrive"


def test_every_command_in_a_synced_folder_warns_on_stderr(tmp_path, capsys):
    # Arrange
    tool = tmp_path.joinpath(*ONEDRIVE, "testing-harness")

    # Act
    code = cli.main([str(tool / "projects" / "ACME" / "project.json"), "start"])

    # Assert: the command still runs; the warning says what syncs and what to do
    assert code == 0
    err = capsys.readouterr().err
    assert err.startswith("warning: this folder is in OneDrive, which copies it off")
    for named in ("client secret", "OpenAI key", "recording", "SETUP.md"):
        assert named in err
    assert "Northwind" not in err  # the drive's own folder name (an account) is not repeated


def test_a_command_elsewhere_says_nothing_of_it(tmp_path, capsys):
    code = cli.main([str(tmp_path / "code" / "projects" / "ACME" / "project.json"), "start"])

    assert code == 0
    assert "warning" not in capsys.readouterr().err


def _copy(folder: Path) -> Path:
    """The setup script in a copy of the tool at `folder`."""
    (folder / "scripts").mkdir(parents=True)
    shutil.copy(SETUP, folder / "scripts" / "setup.sh")
    (folder / "pyproject.toml").write_text("[project]\nname = 'copy'\n")
    return folder


def _setup(script: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=dict(os.environ),
    )


def test_setup_stops_in_a_synced_folder_before_installing_anything(tmp_path):
    repo = _copy(tmp_path.joinpath(*ONEDRIVE, "testing-harness"))

    done = _setup(repo / "scripts" / "setup.sh")

    assert done.returncode == 1
    assert "Something to fix: this folder is in OneDrive" in done.stderr
    assert "client secret" in done.stderr
    assert "packages" not in done.stdout and not (repo / ".venv").exists()


def test_setup_follows_a_desktop_that_links_into_a_synced_folder(tmp_path):
    real = tmp_path.joinpath(*ONEDRIVE)
    _copy(real / "testing-harness")
    (tmp_path / "Desktop").symlink_to(real)

    done = _setup(tmp_path / "Desktop" / "testing-harness" / "scripts" / "setup.sh")

    assert done.returncode == 1
    assert "this folder is in OneDrive" in done.stderr
