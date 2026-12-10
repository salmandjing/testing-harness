"""Write a file whole and on disk: the one way the project file and the Monitor's kept calls are
written. A temp file of its own beside the target is flushed to the
disk (fsync) before it replaces the target, and the folder is flushed after, so the rename is on
disk too: a reader never sees half a file, a failure leaves none, and a power loss just after the
write leaves the old file or the new one, never an empty one. A plain fsync: on macOS it hands the
data to the drive, which keeps it through a crash of the system; the F_FULLFSYNC that also empties
the drive's own cache costs tens of milliseconds a write."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

TEMP_SUFFIX = ".partial"


def write_whole(target: Path, content: str | bytes) -> Path:
    """Write `content` (text as UTF-8, or bytes as they are) to `target` whole and on disk (the
    module docstring); its folder must exist."""
    descriptor, temporary = tempfile.mkstemp(
        dir=target.parent, prefix=f".{target.name}.", suffix=TEMP_SUFFIX
    )
    try:
        raw = content if isinstance(content, bytes) else content.encode("utf-8")
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())  # on disk before it replaces the target
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    _flush_folder(target.parent)
    return target


def _flush_folder(folder: Path) -> None:
    """The folder's entries on disk, the rename among them."""
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
