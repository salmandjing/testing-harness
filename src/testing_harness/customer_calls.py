"""What the round's own files on this machine say of a voice test's calls, for the customer report
(customer_results): every answer's response gap the scorecard measured on the recording, for the
round's 90th percentile, and what the caller and the AVA said on each call, from its evidence pack.

Read at report time from the round's folder, never from the record (it holds nothing said on a
call). A file that is missing, a link, not a regular file or larger than MAX_BYTES is not read; a
round folder outside the project's is never looked in. Only the said words of the caller and the
AVA are kept: never a time, a tool, a conversation id or the line's own rows."""

from __future__ import annotations

import json
import math
import re
import stat
from collections.abc import Collection, Sequence
from pathlib import Path, PurePosixPath

from testing_harness import voice_audio, voice_cli, voice_state
from testing_harness.voice_report_bits import objects, texts
from testing_harness.voice_rounds import obj, text

MAX_BYTES = 2 * 1024 * 1024
MAX_SAID = 2000  # characters of one turn kept
MAX_TURNS = 200  # turns of one call kept
P90 = 0.9
RECORDING = "genesys_recording"  # the scorecard measured the gaps on Genesys's recording
WHO = {"caller": "caller", "ava": "ava"}  # the rows kept: the line's own rows are not a turn
_ROW = re.compile(
    r"^\|\s*(\d+)\s*\|\s*(ava|caller|flow)\s*\|\s*[^|]*?\s*\|\s*[^|]*?\s*\|\s*(.*?)\s*\|\s*$",
    re.MULTILINE,
)


def _read(path: Path) -> str | None:
    """A regular file's text, never through a link, MAX_BYTES at most; None otherwise."""
    try:
        held = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(held.st_mode) or held.st_size > MAX_BYTES:
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def round_of(evidence: dict) -> str | None:
    """The record's round: its `round`, else the folder of its recordings' copies."""
    paths = [p for s in objects(evidence.get("scenarios")) for p in texts(s.get("audio"))]
    copies = [PurePosixPath(p).parent.name for p in paths if voice_audio.AUDIO_PATH.fullmatch(p)]
    return text(evidence.get("round")) or (copies[0] if copies else None)


def round_dir(project_dir: Path, ava: str, round_id: str | None) -> Path | None:
    """The round's own folder, where the bundled CLI keeps its scorecard and evidence packs; None
    when an id may not name a folder or the folder is not a real one inside the project's."""
    if round_id is None or voice_audio.visible_folder(ava, round_id) is None:
        return None
    suite = voice_state.suite_dir(project_dir / voice_cli.WORKSPACE, ava)
    folder = suite / "rounds" / round_id
    try:
        inside = folder.resolve().is_relative_to(project_dir.resolve())
    except OSError:
        return None
    return folder if inside and folder.is_dir() and not folder.is_symlink() else None


def p90(values: Sequence[int]) -> int | None:
    """The 90th percentile, by nearest rank; None of nothing."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(P90 * len(ordered)) - 1)]


def reply_gaps(folder: Path | None, slots: Collection[str]) -> list[int]:
    """Every answer's response gap in ms on the round's calls `slots`, as the scorecard measured
    it on the recording; a call it timed another way gives none."""
    raw = _read(folder / "scorecard.json") if folder is not None else None
    try:
        card = json.loads(raw) if raw else {}
    except ValueError:
        card = {}
    gaps = []
    for attempt in objects(obj(card).get("attempts")):
        metrics = obj(attempt.get("metrics_computed"))
        if attempt.get("slot_id") not in slots or metrics.get("timing_source") != RECORDING:
            continue
        for detail in objects(metrics.get("response_gap_details")):
            ms = detail.get("ms")
            if isinstance(ms, int | float) and not isinstance(ms, bool) and ms >= 0:
                gaps.append(round(ms))
    return gaps


def pooled_p90(folder: Path | None, slots: Collection[str]) -> int | None:
    """The round's 90th percentile answer in ms over every answer of its calls, pooled: never a
    median of each call's own 90th percentile."""
    return p90(reply_gaps(folder, slots))


def said(folder: Path | None, slot: str) -> list[dict]:
    """What the caller and the AVA said on one call, in turn order, from its evidence pack
    (evidence/<slot>.md); [] when there is none."""
    if folder is None or not voice_audio.SAFE_ID.fullmatch(slot):
        return []
    pack = _read(folder / "evidence" / f"{slot}.md") or ""
    rows = sorted(
        (int(number), who, words)
        for number, who, words in _ROW.findall(pack)
        if who in WHO and words.strip()
    )
    return [{"who": WHO[who], "said": words[:MAX_SAID]} for _, who, words in rows][:MAX_TURNS]
