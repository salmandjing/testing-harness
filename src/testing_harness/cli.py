"""The command line: `uv run th <project> <command> [options]`.

`<project>` is a project's id (`projects/<ID>/project.json`) or a path to a project file. Each
feature brings its own commands in a `cli_*` module with two names:

    register(commands, common)   adds its subparsers; `common` is a parent parser with --org
    COMMANDS                     {command name: run(ctx) -> int}

Exit codes: 0 done, 1 a failed result, 2 refused (nothing was written).
"""

from __future__ import annotations

import argparse
import importlib
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from testing_harness import __version__, synced
from testing_harness.project import (
    FILE_NAME,
    Person,
    Project,
    ProjectError,
    load,
    save,
)
from testing_harness.session import (
    CredentialsError,
    Session,
    WrongOrgError,
    connect,
)

PROJECTS_DIR = "projects"
EXIT_OK, EXIT_FAILED, EXIT_REFUSED = 0, 1, 2
# The feature modules, in the order their commands are listed.
FEATURES = (
    "testing_harness.cli_setup",
    "testing_harness.cli_monitor",
    "testing_harness.cli_view",
    "testing_harness.cli_voice",
    "testing_harness.cli_customer",
    "testing_harness.cli_share",
    "testing_harness.cli_sms",
)


class Refused(Exception):
    """A command refuses to run: its message says why and what to do. Exit 2, nothing written."""


@dataclass
class Context:
    """What a command runs with."""

    path: Path  # the project file
    args: argparse.Namespace
    project: Project | None = None  # None only for `start`, which creates it
    _sessions: dict[str, Session] = field(default_factory=dict)

    @property
    def folder(self) -> Path:
        return self.path.parent

    def held(self) -> Project:
        """The project, or a refusal when the file does not exist yet."""
        if self.project is None:
            raise Refused(f"no project at {self.path}: start one with `uv run th <ID> start`")
        return self.project

    def org_key(self) -> str:
        """The org a command works in: --org, else the project's only org."""
        named = getattr(self.args, "org", None)
        project = self.held()
        if named:
            if named not in project.orgs:
                raise Refused(f"unknown org {named!r}: the project's are {list(project.orgs)}")
            return named
        try:
            return project.only_org()
        except ProjectError as exc:
            raise Refused(str(exc)) from exc

    def session(self, org: str | None = None) -> Session:
        """A confirmed connection to the org (session.connect), made once a command."""
        key = org or self.org_key()
        if key not in self._sessions:
            self._sessions[key] = connect(
                self.held(), key, self.folder, actor=actor(), tools=tool_versions()
            )
        return self._sessions[key]

    def save(self, project: Project) -> None:
        """Write the project and keep it as the current one."""
        save(self.path, project)
        self.project = project

    def now(self) -> str:
        return now()


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def actor() -> Person:
    """Who runs the command: git's user.name, else the login name."""
    try:
        found = subprocess.run(
            ["git", "config", "user.name"], capture_output=True, text=True, timeout=5, check=False
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        found = ""
    return Person(name=found or os.environ.get("USER") or os.environ.get("USERNAME") or "unknown")


def tool_versions() -> dict[str, str]:
    return {"testing-harness": __version__}


def project_path(named: str, root: Path | None = None) -> Path:
    """The project file a command line names: a path to it, a folder that holds it, or an id
    under `projects/`."""
    given = Path(named)
    if given.name == FILE_NAME:
        return given
    if given.is_dir() and (given / FILE_NAME).exists():
        return given / FILE_NAME
    return (root or Path.cwd()) / PROJECTS_DIR / named / FILE_NAME


def _features() -> list:
    found = []
    for name in FEATURES:
        try:
            found.append(importlib.import_module(name))
        except ModuleNotFoundError as exc:
            if exc.name != name:  # the feature is there and one of its imports is not
                raise
    return found


def parser() -> tuple[argparse.ArgumentParser, dict[str, Callable[[Context], int]]]:
    top = argparse.ArgumentParser(
        prog="th",
        description="AVA Testing Harness: monitor a Genesys AVA's calls, and voice or SMS test it.",
    )
    top.add_argument("--version", action="version", version=f"testing-harness {__version__}")
    top.add_argument(
        "project", help="a project's id (projects/<ID>/) or a path to its project.json"
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--org", help="the org's key in the project (needed when it has several)")
    commands = top.add_subparsers(dest="command", required=True, metavar="<command>")
    table: dict[str, Callable[[Context], int]] = {}
    for feature in _features():
        feature.register(commands, common)
        for name, run in feature.COMMANDS.items():
            if name in table:
                raise RuntimeError(f"two features bring the command {name!r}")
            table[name] = run
    return top, table


def main(argv: list[str] | None = None) -> int:
    top, table = parser()
    args = top.parse_args(argv)
    path = project_path(args.project)
    note = synced.warning(path)  # secrets and recordings would leave the machine: said first
    if note is not None:
        print(note, file=sys.stderr)
    try:
        project = load(path) if path.exists() else None
        ctx = Context(path=path, args=args, project=project)
        result = table[args.command](ctx)
        return EXIT_OK if result is None else int(result)
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except (ProjectError, CredentialsError, WrongOrgError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except KeyboardInterrupt:
        print("stopped.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    # Run the package's own copy of this module: the features import `Refused` and `Context`
    # from `testing_harness.cli`, which is another module object than `__main__`.
    from testing_harness.cli import main as _main

    sys.exit(_main())
