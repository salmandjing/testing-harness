"""What the round's own files say of a call, for the report (voice_report): at each requirement
the judge failed, the turn it cites, quoted as Genesys Cloud recorded it, with its time in the call,
and the change the judge proposes for it; why the judge doubted the call, when it did; and the
AVA's slowest answer, with where it was and what the caller had just said.

Read at report time from the round's own files on this machine, never from the record: the record
holds nothing said on a call (voice_results). The judge's verdict (judge/<slot>.json) names the
turn it rests on, "table turn N (Genesys 00:06.9)"; the call's evidence pack
(evidence/<slot>.md), the table the judge read, holds that turn: who spoke, when, and what Genesys
recorded. The quote is that row's text, not the judge's paraphrase; the judge's sentence is kept
beside it as its reason. The change is the judge's own improvement for the area it blames the
failure on (its `root_cause_area`), each used once. The slowest answer is the longest silence the
pack marks between a caller's turn and the AVA's next one: a silence after the AVA's own turn is
the caller's, and one after the line's greeting is the greeting playing. A file that is missing,
a link, not a regular file or larger than MAX_BYTES is not read, and a verdict that cites no turn
found there has no quote. Nothing here writes, and nothing reaches an org or OpenAI."""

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
# "[SILENCE GAP: 00:56.8–01:04.4 (7.7s between table turns 10 and 11)]"
_GAP = re.compile(
    r"\[SILENCE GAP: (\d{1,2}:\d{2}(?:\.\d+)?)\s*[–-]\s*\d{1,2}:\d{2}(?:\.\d+)?\s*"
    r"\((\d+(?:\.\d+)?)s between table turns (\d+) and (\d+)\)\]"
)
# The pack's own word that the caller's transcript and Genesys's turns did not line up.
TIMELINE_DOUBT = "**Timeline unreliable**"
CHANGE_MAX = 400  # characters of a change the judge proposes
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


def _wait(pack: str | None, turns: dict[int, dict]) -> dict | None:
    """The AVA's slowest answer: `seconds`, `at` (when the silence began), `from` (when the caller
    began the turn it answers), `after` (what the caller said) and `closing` when the answer was
    the AVA's last turn; None when the pack marks none."""
    waits = []
    for found in _GAP.finditer(pack or ""):
        start, length, before, after = found.groups()
        said, answer = turns.get(int(before)), turns.get(int(after))
        began = _seconds(start)
        if not said or not answer or said["who"] != "caller" or answer["who"] != "ava":
            continue
        if began is None:
            continue
        last = int(after) == max(n for n, t in turns.items() if t["who"] == "ava")
        waits.append(
            {
                "seconds": float(length),
                "at": began,
                "after": said["said"],
                **({"from": said["at"]} if "at" in said else {}),
                **({"closing": True} if last else {}),
            }
        )
    return max(waits, key=lambda w: w["seconds"], default=None)


def _changes(judge: dict, failed: list[dict]) -> dict[str, str]:
    """By assertion id, the judge's proposed change for the area it blames, each used once."""
    left = [i for i in judge.get("improvements") or [] if isinstance(i, dict)]
    out = {}
    for verdict in failed:
        area = verdict.get("root_cause_area")
        match = next((i for i in left if area and i.get("area") == area), None)
        change = " ".join(str((match or {}).get("change") or "").split())
        if match is None or not change:
            continue
        left.remove(match)
        out[str(verdict.get("id") or "")] = change[:CHANGE_MAX]
    return out


def of_call(round_dir: Path, slot: str) -> dict:
    """What the round's files say of one call, empty when they are not there:
    `failed`, by assertion id, each assertion the judge failed: `judged` (its reason), `change`
    (its proposed change) and, when it cites a turn the pack holds, `who`, `said` and `at`
    (seconds into the call), and `opening` when that turn is the AVA's first on a line that plays
    its own greeting before the AVA; `doubt`, "timeline" when the pack found the caller's
    transcript and Genesys's turns did not line up, "judge" when only the judge was unsure;
    `wait`, the AVA's slowest answer (_wait)."""
    if not SLOT.fullmatch(slot):
        return {}
    raw = _text(round_dir / "judge" / f"{slot}.json")
    try:
        judge = json.loads(raw) if raw else {}
    except ValueError:
        judge = {}
    judge = judge if isinstance(judge, dict) else {}
    pack = _text(round_dir / "evidence" / f"{slot}.md")
    turns = _turns(pack)
    verdicts = [v for v in judge.get("assertions") or [] if isinstance(v, dict)]
    failed_ones = [v for v in verdicts if v.get("verdict") == "fail"]
    changes = _changes(judge, failed_ones)
    failed: dict[str, dict] = {}
    for verdict in failed_ones:
        ident = str(verdict.get("id") or "")
        reason = " ".join(str(verdict.get("evidence") or verdict.get("reason") or "").split())
        cited = _CITED.search(reason)
        number = int(cited.group(1)) if cited else None
        turn = turns.get(number) if number is not None else None
        # the AVA's first turn, on a line that plays its own greeting before the AVA
        opening = (
            turn is not None
            and turn["who"] == "ava"
            and number == min(n for n, t in turns.items() if t["who"] == "ava")
            and any(t["who"] == "flow" for t in turns.values())
        )
        failed[ident] = {
            **({"opening": True} if opening else {}),
            **({"judged": reason[:JUDGED_MAX]} if reason else {}),
            **({"change": changes[ident]} if ident in changes else {}),
            **(turn or {}),
        }
    doubt = (
        "timeline"
        if pack and TIMELINE_DOUBT in pack
        else "judge"
        if judge.get("evaluation_reliable") is False
        else None
    )
    wait = _wait(pack, turns)
    return {
        **({"failed": failed} if failed else {}),
        **({"doubt": doubt} if doubt else {}),
        **({"wait": wait} if wait else {}),
    }


def of_round(round_dir: Path | None, slots: list[str]) -> dict[str, dict]:
    """of_call for each slot that has any, by slot."""
    if round_dir is None:
        return {}
    found = {slot: of_call(round_dir, slot) for slot in slots}
    return {slot: held for slot, held in found.items() if held}
