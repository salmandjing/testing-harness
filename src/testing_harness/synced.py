"""Whether a folder is one a cloud drive copies off this machine. The tool keeps each org's OAuth
client secret (projects/<ID>/<org>.env), the OpenAI key (openai.env) and every test call's
recording in its own folder, and says they stay on this machine; in a folder that OneDrive,
iCloud Drive, Dropbox, Google Drive or Box syncs, they do not (seen 2026-12-16: a clone on a
Desktop that OneDrive backs up). Judged on the real path, so a Desktop that is a link into such
a folder counts. scripts/setup.sh makes the same check in bash, before Python is installed.

- On a Mac each of these drives syncs a folder under ~/Library/CloudStorage (named for the drive
  and the account, such as OneDrive-<company>), and iCloud Drive one under
  ~/Library/Mobile Documents.
- On Linux, and with older Mac clients, the client syncs a folder named after it in the home
  folder (~/Dropbox, ~/OneDrive - <company>, ~/Google Drive). Only the home folder's own children
  are read that way, so a project named Dropbox is not a drive.

Nothing here reads a file or prints: the CLI says the warning."""

from __future__ import annotations

import os
import re
from pathlib import Path

# A folder under ~/Library/CloudStorage starts with its drive's name: OneDrive-<company>,
# GoogleDrive-<account>, Dropbox, Box-Box.
_CLOUD_STORAGE = (
    ("OneDrive", "OneDrive"),
    ("GoogleDrive", "Google Drive"),
    ("Dropbox", "Dropbox"),
    ("Box", "Box"),
)
# A sync client's own folder in the home folder, with an account after it or not.
_HOME_FOLDER = re.compile(r"(OneDrive|Dropbox|Google Drive)(?:$| - | \()")


def drive(path: Path) -> str | None:
    """The cloud drive that syncs `path` (named as its maker does), or None. `path` need not
    exist: the part of it that does is followed through links."""
    real = Path(os.path.realpath(path))
    parts = real.parts
    for i, part in enumerate(parts[:-2]):
        if part != "Library":
            continue
        if parts[i + 1] == "Mobile Documents":
            return "iCloud Drive"
        if parts[i + 1] == "CloudStorage":
            folder = parts[i + 2]
            named = (shown for start, shown in _CLOUD_STORAGE if folder.startswith(start))
            return next(named, "a cloud drive")
    return _home_child(real)


def _home_child(real: Path) -> str | None:
    home = Path(os.path.realpath(Path.home()))
    try:
        first = real.relative_to(home).parts[0]
    except (ValueError, IndexError):
        return None
    found = _HOME_FOLDER.match(first)
    return found.group(1) if found else None


def warning(path: Path) -> str | None:
    """What every command says on stderr when `path` (its project file) is in a synced folder:
    the drive by its name only, never its folder's (which names an account)."""
    found = drive(path)
    if found is None:
        return None
    return (
        f"warning: this folder is in {found}, which copies it off this machine: each org's client "
        "secret (projects/<ID>/<org>.env), the OpenAI key (openai.env) and every test call's "
        f"recording kept here go with it.\nMove the folder somewhere {found} does not sync, such "
        "as your home folder (SETUP.md, step 1)."
    )
