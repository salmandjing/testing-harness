"""The voice report's small shared parts (voice_report): reading the record's scenarios and calls,
escaping and showing values, a scenario's status as a mark and a badge, the run's split by
status, and a call's recording as a data: URI. Pure apart from reading a recording file."""

from __future__ import annotations

import base64
import html
import math
import re
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from testing_harness import voice_audio
from testing_harness.voice_rounds import text

MAX_RECORDING_BYTES = 40 * 1024 * 1024  # a recording larger than this stays out of the file

MIME = {voice_audio.MP3: "audio/mpeg", voice_audio.WAV: "audio/wav"}

NO_RECORDING = "no recording"

MB = 1024 * 1024


def unfit(path: Path) -> str | None:
    """Why a recording stays out of the file, or None when it goes in: it must be a regular file
    itself, never a link, of MAX_RECORDING_BYTES or less."""
    try:
        info = path.lstat()
    except OSError as error:
        return f"it could not be read ({error.strerror or type(error).__name__})"
    if not stat.S_ISREG(info.st_mode):
        return "it is not a regular file"
    if info.st_size > MAX_RECORDING_BYTES:
        return f"it is larger than {MAX_RECORDING_BYTES / MB:g} MB"
    return None


def data_uri(path: Path) -> str | None:
    """The recording as a data: URI; None when it is no mp3 or WAV or stays out of the file."""
    mime = MIME.get(path.suffix)
    if mime is None or unfit(path) is not None:
        return None
    try:
        data = path.read_bytes()
    except OSError:
        return None
    uri = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    return uri if len(data) <= MAX_RECORDING_BYTES else None


# A finding ends with where it was heard (voice_results): "(conversation <id>)" or "(call <slot>)".
TAIL = re.compile(r"(.*) \((conversation|call) ([^\s()]+)\)", re.S)


@dataclass(frozen=True)
class Call:
    """One call of a scenario as the evidence names it."""

    attempt: int
    slot: str
    conversation: str | None
    timing: dict | None
    scores: dict | None


def number(value: object) -> int | None:
    ok = isinstance(value, int) and not isinstance(value, bool) and value > 0
    return value if ok else None


def objects(value: object) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def texts(value: object) -> list[str]:
    return [x for x in value if isinstance(x, str) and x] if isinstance(value, list) else []


def _attempts(scenario: dict, evidence: dict) -> list[int]:
    """The attempt numbers, in order, of the scenario's calls the evidence names: by its timing
    and scores, its recordings' copies, the calls left unjudged or judged only, and the calls its
    findings name."""
    sid = text(scenario.get("id"))
    if sid is None:
        return []
    said = texts(scenario.get("findings")) + texts(scenario.get("judged"))
    slots = [
        *(PurePosixPath(path).stem for path in texts(scenario.get("audio"))),
        *texts(evidence.get("unjudged")),
        *texts(evidence.get("judgingOnly")),
        *(tail[3] for f in said if (tail := TAIL.fullmatch(f)) and tail[2] == "call"),
    ]
    own = re.compile(rf"{re.escape(sid)}-A([1-9][0-9]{{0,5}})")
    listed = [*objects(scenario.get("timing")), *objects(scenario.get("scores"))]
    named = [number(item.get("attempt")) for item in listed]
    named += [int(m[1]) for slot in slots if (m := own.fullmatch(slot))]
    return sorted({n for n in named if n is not None})


def _by_attempt(value: object) -> dict[int, dict]:
    return {n: item for item in objects(value) if (n := number(item.get("attempt"))) is not None}


def _tied(scenario: dict, attempts: list[int]) -> dict[int, str]:
    """Each call's conversation, only when every call of the scenario is named and had one: the
    evidence lists the conversations in attempt order for the calls that had one, so only then
    is the n-th the n-th call's."""
    held = texts(scenario.get("conversations"))
    total = number(scenario.get("attempts"))
    if total is None or attempts != list(range(1, total + 1)) or len(held) != total:
        return {}
    return dict(zip(attempts, held, strict=True))


def calls_of(scenario: dict, evidence: dict) -> list[Call]:
    sid = text(scenario.get("id")) or ""
    attempts = _attempts(scenario, evidence)
    talks = _tied(scenario, attempts)
    timing, scores = _by_attempt(scenario.get("timing")), _by_attempt(scenario.get("scores"))
    return [Call(n, f"{sid}-A{n}", talks.get(n), timing.get(n), scores.get(n)) for n in attempts]


def e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def plain(value: object) -> str | None:
    """A string or a finite number as shown; anything else is not shown."""
    if isinstance(value, str):
        return value or None
    number = isinstance(value, int | float) and not isinstance(value, bool)
    return str(value) if number and math.isfinite(value) else None


def count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


# A scenario's mark by its tone: a tick, a cross, a dash, drawn in the mark's own colour.
_STROKE = 'fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"'

MARK = {
    "pass": f'<path d="M5.5 10.5l3 3 6-7" stroke-linejoin="round" {_STROKE}/>',
    "fail": f'<path d="M6.5 6.5l7 7M13.5 6.5l-7 7" {_STROKE}/>',
    "other": f'<path d="M6 10h8" {_STROKE}/>',
}

NOT_RUN = "not run"


def tone(status: object) -> str:
    return status if status in ("pass", "fail") else "other"


def split(scenarios: Sequence[dict]) -> list[tuple[str, str, int, str]]:
    """The scenarios counted by status, in the order the page lists them: what didn't pass first
    (failures leading, then each other status as it first comes, a scenario never played last),
    then what passed. Each part is (its colour, its words, its count, the group it is listed in)."""
    held: dict[str, int] = {}
    for scenario in scenarios:
        state = plain(scenario.get("status")) or "no result recorded"
        held[state] = held.get(state, 0) + 1
    rank = {"fail": 0, NOT_RUN: 2, "pass": 3}
    order = sorted(held, key=lambda state: rank.get(state, 1))  # sorted keeps first-come order
    words = {"fail": "failed", "pass": "passed"}
    return [
        (
            "notrun" if state == NOT_RUN else tone(state),
            f"{held[state]} {words.get(state, state)}",
            held[state],
            "g-pass" if state == "pass" else "g-open",
        )
        for state in order
    ]


def badge(status: object) -> str:
    word = plain(status) or "no result recorded"
    return f'<span class="badge {tone(word)}">{e(word)}</span>'


def facts(pairs: Sequence[tuple[str, str | None]], css: str) -> str:
    """A list of label and value, each value HTML already escaped; empty when none has one."""
    shown = "".join(f"<div><dt>{e(k)}</dt><dd>{v}</dd></div>" for k, v in pairs if v)
    return f'<dl class="{css}">{shown}</dl>' if shown else ""


def when(recorded_at: str) -> str:
    """The record's time as a reader takes it in: the day and the minute, in UTC. A time that is
    not ISO-8601 with its zone is shown as recorded."""
    try:
        at = datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
    except ValueError:
        return recorded_at
    if at.tzinfo is None:
        return recorded_at
    return at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
