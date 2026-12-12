"""What happened at each failed requirement of a call, for the report (voice_report): the turn the
judge cites, quoted as Genesys Cloud recorded it, with its time in the call.

Read at report time from the round's own files on this machine, never from the record: the record
holds nothing said on a call (voice_results). The judge's verdict (judge/<slot>.json) names the
turn it rests on, "table turn N (Genesys 00:06.9)"; the call's evidence pack
(evidence/<slot>.md), the table the judge read, holds that turn: who spoke, when, and what Genesys
recorded. The quote is that row's text, not the judge's paraphrase; the judge's sentence is kept
beside it as its reason. A file that is missing, a link, not a regular file or larger than
MAX_BYTES is not read, and a verdict that cites no turn found there has no quote. Nothing here
writes, and nothing reaches an org or OpenAI."""

from __future__ import annotations

import json
import re
import stat
from pathlib import Path

MAX_BYTES = 2 * 1024 * 1024
JUDGED_MAX = 600  # characters of the judge's reason kept
SLOT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
_CITED = re.compile(r"table turn (\d+)")
_ROW = re.compile(
    r"^\|\s*(\d+)\s*\|\s*(ava|caller|flow)\s*\|\s*([^|]*?)\s*\|\s*([^|]*?)\s*\|\s*(.*?)\s*\|\s*$",
    re.MULTILINE,
)
_CLOCK = re.compile(r"(\d{1,2}):(\d{2}(?:\.\d+)?)")
WHO = {"ava": "The AVA", "caller": "The caller", "flow": "The line"}


def _text(path: Path) -> str | None:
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


def _seconds(clock: str) -> float | None:
    found = _CLOCK.search(clock)
    return round(int(found.group(1)) * 60 + float(found.group(2)), 1) if found else None


def _turns(pack: str | None) -> dict[int, dict]:
    """The evidence pack's timeline rows by turn number."""
    rows = {}
    for found in _ROW.finditer(pack or ""):
        number, who, genesys, heard, said = found.groups()
        at = _seconds(heard) if heard and heard != "—" else _seconds(genesys)
        rows[int(number)] = {"who": who, "said": said, **({"at": at} if at is not None else {})}
    return rows


def of_call(round_dir: Path, slot: str) -> dict[str, dict]:
    """By assertion id, each assertion the judge failed on this call: `judged` (the judge's
    reason) and, when it cites a turn the pack holds, `who`, `said` and `at` (seconds into the
    call). Empty when the files are not there."""
    if not SLOT.fullmatch(slot):
        return {}
    raw = _text(round_dir / "judge" / f"{slot}.json")
    try:
        judge = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    turns = _turns(_text(round_dir / "evidence" / f"{slot}.md"))
    out: dict[str, dict] = {}
    for verdict in judge.get("assertions") or [] if isinstance(judge, dict) else []:
        if not isinstance(verdict, dict) or verdict.get("verdict") != "fail":
            continue
        ident = str(verdict.get("id") or "")
        reason = " ".join(str(verdict.get("evidence") or verdict.get("reason") or "").split())
        cited = _CITED.search(reason)
        turn = turns.get(int(cited.group(1))) if cited else None
        out[ident] = {
            **({"judged": reason[:JUDGED_MAX]} if reason else {}),
            **(turn or {}),
        }
    return out


def of_round(round_dir: Path | None, slots: list[str]) -> dict[str, dict[str, dict]]:
    """of_call for each slot that has any, by slot."""
    if round_dir is None:
        return {}
    found = {slot: of_call(round_dir, slot) for slot in slots}
    return {slot: held for slot, held in found.items() if held}
