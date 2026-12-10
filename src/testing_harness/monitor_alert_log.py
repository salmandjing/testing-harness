"""The alerts' history: `.state/monitor-alerts.jsonl` beside the kept calls, one line a firing
(monitor_alerts.firing), numbers, names and times only. It is appended, never rewritten: each
snapshot's firings go in one write, flushed to disk. A crash mid-write can leave half a line; it
is skipped when read, and the next firing starts a line of its own, so half a line is never read
as a firing."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

from testing_harness.project import STATE_DIR

FILE = "monitor-alerts.jsonl"


def path(folder: Path) -> Path:
    return folder / STATE_DIR / FILE


def read(folder: Path) -> list[dict]:
    """The firings, oldest first, or [] before the first. A line that is not a firing (half a
    line a crash left, or one edited by hand) is skipped: the history is advisory, and the
    firings around it still stand."""
    held = path(folder)
    if not held.is_file():
        return []
    fired = []
    for text in held.read_text(encoding="utf-8").splitlines():
        try:
            line = json.loads(text)
        except ValueError:
            continue
        if _is_firing(line):
            fired.append(line)
    return fired


def append(folder: Path, firings: Sequence[Mapping]) -> None:
    """Add the firings at the end in one write, on disk before it returns. When the file does not
    end a line (a crash cut the last one), a line ends first, so the broken one stays alone."""
    if not firings:
        return
    held = path(folder)
    held.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(dict(f), sort_keys=True) + "\n" for f in firings)
    with held.open("a+b") as handle:
        if handle.seek(0, os.SEEK_END) > 0:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                text = "\n" + text
        handle.write(text.encode("utf-8"))
        handle.flush()
        os.fsync(handle.fileno())


def _is_firing(line: object) -> bool:
    return (
        isinstance(line, dict)
        and isinstance(line.get("at"), str)
        and isinstance(line.get("rule"), str)
    )
