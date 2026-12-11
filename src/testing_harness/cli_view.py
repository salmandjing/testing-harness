"""`view`: write the Monitor's page from the project's files and open it in the browser.

    th <project> view             write the page, start (or reuse) its local server, open a tab
    th <project> view --no-open   the same, but only print the address
    th <project> view --file      open the page from its file, with no server and no Refresh
    th <project> view --stop      stop the page's local server

The page is opened from the project's own local server so its Refresh button can ask for a
snapshot (serve.py says what the server will and will not do). The address `view` opens carries
a one-time key that gives that tab its session; the server answers no other tab. When the server
cannot start, the page opens from its file and `view` says so.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import webbrowser
from pathlib import Path

from testing_harness import page
from testing_harness.cli import EXIT_OK, Context, Refused

NO_KEY = "the page server gave no key in time: the page opens from its file"
NOT_OPENED = "no browser could be opened: open the address above yourself"


def register(commands: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    view = commands.add_parser(
        "view", help="write the Monitor's page and open it in the browser, with a Refresh button"
    )
    view.add_argument(
        "--no-open", action="store_true", help="write the page and print its address: open nothing"
    )
    view.add_argument(
        "--file",
        action="store_true",
        help="open the page from its file, with no local server (and so no Refresh button)",
    )
    view.add_argument(
        "--stop", action="store_true", help="stop the page's local server; the next view starts it"
    )


def _view(ctx: Context) -> int:
    ctx.held()
    if ctx.args.stop:
        print(_stopped(ctx.path))
        return EXIT_OK
    written = page.render(ctx.folder)
    if written is None:
        raise Refused(f"the page was not written: {ctx.path} holds no project")
    target, note = (None, "") if ctx.args.file else _served(ctx.path)
    address = target or written.resolve().as_uri()
    print(f"page: {address}")
    if note:
        print(note)
    if target and ctx.args.no_open:
        print("this address opens the page once: run view again for another")
    if not ctx.args.no_open and not _open(address):
        print(NOT_OPENED)
    return EXIT_OK


def _open(address: str) -> bool:
    """Open the address in the default browser; whether it was handed over. On macOS the
    system's `open` does it: Python's own opener goes through AppleScript there, which a
    terminal without the Automation permission runs to no effect while reporting success."""
    if sys.platform == "darwin":
        try:
            done = subprocess.run(["/usr/bin/open", address], capture_output=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            return webbrowser.open(address)
        return done.returncode == 0 or webbrowser.open(address)
    return webbrowser.open(address)


def _served(path: Path) -> tuple[str | None, str]:
    """An address on the project's local server that opens one tab (the server started now when
    none is alive), or None with why the page opens from its file instead."""
    try:
        from testing_harness import serve_process
    except ImportError:  # no file locks on this system: the server's life cannot be kept
        return None, "the page server does not run on this system: the page opens from its file"
    try:
        record = serve_process.ensure(path)
    except serve_process.NotServed as exc:
        return None, (
            f"the page server did not start ({exc}): the page opens from its file, with no "
            "Refresh button"
        )
    link = serve_process.link(path, record)
    return (link, "") if link else (None, NO_KEY)


def _stopped(path: Path) -> str:
    try:
        from testing_harness import serve_process
    except ImportError:
        return "No page server runs on this system."
    return serve_process.stop(path)


COMMANDS = {"view": _view}
