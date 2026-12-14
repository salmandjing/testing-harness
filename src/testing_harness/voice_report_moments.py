"""What the round's own files say of a call, for the report (voice_report): at each requirement
the judge failed, its reason and the time in the call of the turn it cites; and the AVA's slowest
answer, with where it was and what the caller had just said.

Read at report time from the round's own files on this machine, never from the record: the record
holds nothing said on a call (voice_results). The judge's verdict (judge/<slot>.json) names the
turn it rests on, "table turn N (Genesys 00:06.9)", or quotes it («...» or “...”) and names none;
the call's evidence pack (evidence/<slot>.md), the table the judge read, holds that turn and when
it can be heard. A quote is looked up by its words alone (case, punctuation and a closing "…" set
aside), in turn order, and only when it has QUOTE_WORDS words or more. The slowest answer is the
longest silence the pack marks between a caller's turn and the AVA's next one: a silence after the
AVA's own turn is the caller's, and one after the line's greeting is the greeting playing. A file
that is missing, a link, not a regular file or larger than MAX_BYTES is not read, and a verdict
that cites no turn found there has no time. Nothing here writes, and nothing reaches an org or
OpenAI."""

from __future__ import annotations

import json
import re
import stat
from pathlib import Path

MAX_BYTES = 2 * 1024 * 1024
JUDGED_MAX = 600  # characters of the judge's reason kept
SLOT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
QUOTE_WORDS = 3  # fewer could be anyone's ("Merci")
_CITED = re.compile(r"table turn (\d+)")
_QUOTED = re.compile(r"«([^»]+)»|“([^”]+)”|\"([^\"]+)\"")
_WORD = re.compile(r"\w+")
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


def _words(text: str) -> str:
    return " ".join(_WORD.findall(text.replace("’", "'").lower()))


def _quoted(reason: str, turns: dict[int, dict]) -> dict | None:
    """The first turn that holds a passage the reason quotes, or None."""
    for found in _QUOTED.finditer(reason):
        words = _words(next(part for part in found.groups() if part))
        if len(words.split()) < QUOTE_WORDS:
            continue
        for number in sorted(turns):
            if " " + words in " " + _words(turns[number]["said"]):  # from a word's start
                return turns[number]
    return None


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


def of_call(round_dir: Path, slot: str) -> dict:
    """What the round's files say of one call, empty when they are not there: `failed`, by
    assertion id, each assertion the judge failed, with `judged` (its reason) and, when it cites or
    quotes a turn the pack holds, `at` (that turn's time, in seconds into the call); `wait`, the
    AVA's slowest answer (_wait)."""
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
    failed: dict[str, dict] = {}
    for verdict in verdicts:
        if verdict.get("verdict") != "fail":
            continue
        reason = " ".join(str(verdict.get("evidence") or verdict.get("reason") or "").split())
        cited = _CITED.search(reason)
        turn = turns.get(int(cited.group(1))) if cited else _quoted(reason, turns)
        failed[str(verdict.get("id") or "")] = {
            **({"judged": reason[:JUDGED_MAX]} if reason else {}),
            **({"at": turn["at"]} if turn and "at" in turn else {}),
        }
    wait = _wait(pack, turns)
    return {**({"failed": failed} if failed else {}), **({"wait": wait} if wait else {})}


def of_round(round_dir: Path | None, slots: list[str]) -> dict[str, dict]:
    """of_call for each slot that has any, by slot."""
    if round_dir is None:
        return {}
    found = {slot: of_call(round_dir, slot) for slot in slots}
    return {slot: held for slot, held in found.items() if held}
