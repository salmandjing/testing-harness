"""One voice test run as a single HTML file to send: the latest Voice test record of an AVA in
an org, its result, cost and timing, each scenario
with what was checked and what a model scored by ear, and each call with its conversation, timing,
eight voice scores and recording, embedded as a data: URI so the file opens with nothing beside it.

Everything shown is the record's evidence, in voice_results' words where they exist: nothing is
judged, computed or rounded again, and no transcript is shown. A call is one the evidence names by
the runner's slot id, <scenario>-A<attempt> (round-plan.js; voice_test refuses any other). The
evidence lists a scenario's conversations without their calls, so one is named beside a call only
when every call of the scenario is named and had one; otherwise they are listed under it. Every
value is escaped. The file has its own look (voice_report_look) and fetches nothing
from a network; its one script is the player's and the Method dialog's, which reads no evidence.
A recording is read
only from the round's visible folder (voice_audio), only when it is a regular file of
MAX_RECORDING_BYTES or less, never a link. Nothing here reaches an org or OpenAI, prints, or
writes but the report."""

from __future__ import annotations

import base64
import contextlib
import html
import math
import os
import re
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from testing_harness import (
    voice_audio,
    voice_only,
    voice_results,
    voice_scores,
    voice_state,
    voice_timing,
)
from testing_harness import voice_report_look as look
from testing_harness import voice_report_method as method
from testing_harness import voice_report_radar as radar
from testing_harness.project import Project, Record
from testing_harness.voice_ids import VOICE_TEST_STAGE
from testing_harness.voice_rounds import amount, obj, text
from testing_harness.voice_unrecorded import record_of

MAX_RECORDING_BYTES = 40 * 1024 * 1024  # a recording larger than this stays out of the file
MIME = {voice_audio.MP3: "audio/mpeg", voice_audio.WAV: "audio/wav"}
REPORTS = ("voice", "reports")  # the default report's folder in the project folder
NO_RECORDING = "no recording"
CHECKED = "Checked and measured"  # a scenario's findings (voice_results), apart from its judged
# What voice_results.lines reads of a record, checked before anything is shown.
NEEDED = ("summary", "calls", "scenarios", "cost", "dropped", "unjudged")
COST = ("estimateUsd", "capUsd", "actualUsd", "callSeconds", "judgeUsd", "pricesAsOf")
# A call's figures as voice_timing.line says them, the gap's two first.
FIGURES = (
    ("responseGapMedianMs", "response gap"),
    ("responseGapP90Ms", "response gap 90th percentile"),
    *voice_timing.FIGURE_WORDS.items(),
)
CALLS = (("planned", "Planned"), ("placed", "Placed"), ("judged", "Judged"), ("passed", "Passed"))
# A finding ends with where it was heard (voice_results): "(conversation <id>)" or "(call <slot>)".
_TAIL = re.compile(r"(.*) \((conversation|call) ([^\s()]+)\)", re.S)
_MB = 1024 * 1024
HEAD = (
    '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
    '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
    '<meta name="color-scheme" content="light dark">\n'
)


@dataclass(frozen=True)
class Call:
    """One call of a scenario as the evidence names it."""

    attempt: int
    slot: str
    conversation: str | None
    timing: dict | None
    scores: dict | None


def latest(project: Project, ava: str, org: str, round_id: str | None = None) -> Record:
    """The latest Voice test record of the AVA's lane in `org` (of round `round_id` when given;
    voice-judge appends a newer record for the same round, and the newest one wins).
    Raises ValueError with a plain sentence when there is none."""
    if round_id is not None:
        found = record_of(project, ava, org, round_id)
        if found is None:
            raise ValueError(f"no Voice test record of {ava} in {org} names round {round_id}")
        return found
    held = [r for r in project.lane_records(ava, org) if r.stage == VOICE_TEST_STAGE]
    if not held:
        raise ValueError(f"{ava} has no Voice test record in {org}")
    return held[-1]


def _check(evidence: dict) -> None:
    """Refuse evidence that is not a voice test's as voice_results writes it: a key it reads is
    missing, or a figure of its cost is no number."""
    cost = obj(evidence.get("cost"))
    bad = [k for k in COST if k not in cost or (k != "pricesAsOf" and amount(cost[k]) is None)]
    missing = [key for key in NEEDED if key not in evidence] + [f"cost.{k}" for k in bad]
    if missing:
        raise ValueError(f"the record's evidence is not a voice test's: no {', '.join(missing)}")


def _round_of(evidence: dict) -> str | None:
    """The record's round: its `round`, else the folder of its recordings' copies (an older record
    names no round)."""
    paths = [p for s in _objects(evidence.get("scenarios")) for p in _texts(s.get("audio"))]
    copies = [PurePosixPath(p).parent.name for p in paths if voice_audio.AUDIO_PATH.fullmatch(p)]
    return text(evidence.get("round")) or (copies[0] if copies else None)


def _number(value: object) -> int | None:
    ok = isinstance(value, int) and not isinstance(value, bool) and value > 0
    return value if ok else None


def _objects(value: object) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _texts(value: object) -> list[str]:
    return [x for x in value if isinstance(x, str) and x] if isinstance(value, list) else []


def _attempts(scenario: dict, evidence: dict) -> list[int]:
    """The attempt numbers, in order, of the scenario's calls the evidence names: by its timing
    and scores, its recordings' copies, the calls left unjudged or judged only, and the calls its
    findings name."""
    sid = text(scenario.get("id"))
    if sid is None:
        return []
    said = _texts(scenario.get("findings")) + _texts(scenario.get("judged"))
    slots = [
        *(PurePosixPath(path).stem for path in _texts(scenario.get("audio"))),
        *_texts(evidence.get("unjudged")),
        *_texts(evidence.get("judgingOnly")),
        *(tail[3] for f in said if (tail := _TAIL.fullmatch(f)) and tail[2] == "call"),
    ]
    own = re.compile(rf"{re.escape(sid)}-A([1-9][0-9]{{0,5}})")
    listed = [*_objects(scenario.get("timing")), *_objects(scenario.get("scores"))]
    named = [_number(item.get("attempt")) for item in listed]
    named += [int(m[1]) for slot in slots if (m := own.fullmatch(slot))]
    return sorted({n for n in named if n is not None})


def _by_attempt(value: object) -> dict[int, dict]:
    return {n: item for item in _objects(value) if (n := _number(item.get("attempt"))) is not None}


def _tied(scenario: dict, attempts: list[int]) -> dict[int, str]:
    """Each call's conversation, only when every call of the scenario is named and had one: the
    evidence lists the conversations in attempt order for the calls that had one, so only then
    is the n-th the n-th call's."""
    held = _texts(scenario.get("conversations"))
    total = _number(scenario.get("attempts"))
    if total is None or attempts != list(range(1, total + 1)) or len(held) != total:
        return {}
    return dict(zip(attempts, held, strict=True))


def _calls(scenario: dict, evidence: dict) -> list[Call]:
    sid = text(scenario.get("id")) or ""
    attempts = _attempts(scenario, evidence)
    talks = _tied(scenario, attempts)
    timing, scores = _by_attempt(scenario.get("timing")), _by_attempt(scenario.get("scores"))
    return [Call(n, f"{sid}-A{n}", talks.get(n), timing.get(n), scores.get(n)) for n in attempts]


def _unfit(path: Path) -> str | None:
    """Why a recording stays out of the file, or None when it goes in: it must be a regular file
    itself, never a link, of MAX_RECORDING_BYTES or less."""
    try:
        info = path.lstat()
    except OSError as error:
        return f"it could not be read ({error.strerror or type(error).__name__})"
    if not stat.S_ISREG(info.st_mode):
        return "it is not a regular file"
    if info.st_size > MAX_RECORDING_BYTES:
        return f"it is larger than {MAX_RECORDING_BYTES / _MB:g} MB"
    return None


def _data_uri(path: Path) -> str | None:
    """The recording as a data: URI; None when it is no mp3 or WAV or stays out of the file."""
    mime = MIME.get(path.suffix)
    if mime is None or _unfit(path) is not None:
        return None
    try:
        data = path.read_bytes()
    except OSError:
        return None
    uri = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    return uri if len(data) <= MAX_RECORDING_BYTES else None


def _recordings(
    project_dir: Path, ava: str, round_id: str, slots: Sequence[str]
) -> tuple[dict[str, Path], list[str], dict[str, str]]:
    """Each call's copy in the round's visible folder (the mp3 before the WAV) that goes in the
    file, the calls with none, and each one left out with why. A slot id that may not name a file
    has none, and none is looked for in a folder that resolves out of the project folder."""
    named = voice_audio.visible_folder(ava, round_id)
    folder = project_dir.joinpath(*named.split("/")) if named else None
    if folder is None or not folder.resolve().is_relative_to(project_dir.resolve()):
        return {}, list(slots), {}
    safe = [s for s in slots if voice_audio.SAFE_ID.fullmatch(s)]
    held = {s: [folder / f"{s}{x}" for x in (voice_audio.MP3, voice_audio.WAV)] for s in safe}
    paths = {s: p for s, each in held.items() if (p := next(filter(os.path.lexists, each), None))}
    why = {slot: _unfit(path) for slot, path in paths.items()}
    found = {slot: paths[slot] for slot, said in why.items() if said is None}
    left = {slot: f"{said} ({paths[slot].name})" for slot, said in why.items() if said}
    return found, [slot for slot in slots if slot not in paths], left


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _plain(value: object) -> str | None:
    """A string or a finite number as shown; anything else is not shown."""
    if isinstance(value, str):
        return value or None
    number = isinstance(value, int | float) and not isinstance(value, bool)
    return str(value) if number and math.isfinite(value) else None


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


# A scenario's mark by its tone: a tick, a cross, a dash, drawn in the mark's own colour.
_STROKE = 'fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"'
_MARK = {
    "pass": f'<path d="M5.5 10.5l3 3 6-7" stroke-linejoin="round" {_STROKE}/>',
    "fail": f'<path d="M6.5 6.5l7 7M13.5 6.5l-7 7" {_STROKE}/>',
    "other": f'<path d="M6 10h8" {_STROKE}/>',
}


NOT_RUN = "not run"
# The order a tally names the statuses in, and the word for each.
_TALLY = (("pass", "passed"), ("fail", "failed"), ("incomplete", "incomplete"), (NOT_RUN, NOT_RUN))


def _tone(status: object) -> str:
    return status if status in ("pass", "fail") else "other"


def _bead(status: object) -> str:
    """A bead's colour: its status's, but a scenario never played is hollow (nothing was judged),
    apart from one that was played and is incomplete."""
    return "notrun" if status == NOT_RUN else _tone(status)


def _tally(scenarios: Sequence[dict]) -> str:
    """What the beads are, in words: how many scenarios, and how many in each status ("10
    scenarios: 5 passed, 1 incomplete, 4 not run"). The headline counts calls; the beads count
    scenarios, and a scenario dropped for the cap has no call."""
    states = [_plain(s.get("status")) or "no result recorded" for s in scenarios]
    named = [f"{states.count(status)} {word}" for status, word in _TALLY if status in states]
    known = {status for status, _ in _TALLY}
    named += [f"{states.count(other)} {other}" for other in sorted(set(states) - known)]
    count = len(states)
    return f"{count} scenario{'' if count == 1 else 's'}: {', '.join(named)}"


def _badge(status: object) -> str:
    word = _plain(status) or "no result recorded"
    return f'<span class="badge {_tone(word)}">{_e(word)}</span>'


def _facts(pairs: Sequence[tuple[str, str | None]], css: str) -> str:
    """A list of label and value, each value HTML already escaped; empty when none has one."""
    shown = "".join(f"<div><dt>{_e(k)}</dt><dd>{v}</dd></div>" for k, v in pairs if v)
    return f'<dl class="{css}">{shown}</dl>' if shown else ""


def _when(recorded_at: str) -> str:
    """The record's time as a reader takes it in: the day and the minute, in UTC. A time that is
    not ISO-8601 with its zone is shown as recorded."""
    try:
        at = datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
    except ValueError:
        return recorded_at
    if at.tzinfo is None:
        return recorded_at
    return at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _hero(evidence: dict, ava_name: str, org_name: str, recorded_at: str) -> str:
    """The page's header: the brand bar, then where and when the run was, and the AVA's name."""
    facts = [
        ("Org", _e(org_name)),
        ("Round", _e(_plain(evidence.get("round"))) or None),
        ("Recorded", f'<time datetime="{_e(recorded_at)}">{_e(_when(recorded_at))}</time>'),
        ("Version", _e(_plain(evidence.get("version"))) or None),
    ]
    return (
        '<div class="hero"><header class="appbar"><div class="wrap"><div class="mark">'
        f"<span>AVA Testing Harness</span></div>{method.opener()}</div></header>"
        '<div class="head"><div class="wrap"><div class="doctitle"><p>Voice test report</p>'
        f"<h1>{_e(ava_name)}</h1></div>{_facts(facts, 'docline')}</div></div></div>"
    )


def _dock(evidence: dict, status: str, scenarios: Sequence[dict]) -> str:
    """The result, floating over the header's edge: the verdict, the record's own summary, and
    one bead for each scenario, in its status's colour, that leads to it, under a line that says
    what the beads count."""
    beads = []
    for index, scenario in enumerate(scenarios, 1):
        state = _plain(scenario.get("status")) or "no result recorded"
        named = f"{_plain(scenario.get('id')) or index}: {state}"
        beads.append(
            f'<li><a class="bead {_bead(state)}" href="#scenario-{index}" title="{_e(named)}">'
            f'<span class="sr">{_e(named)}</span></a></li>'
        )
    return (
        '<nav class="dock wrap" aria-label="Result and scenarios"><div class="glass">'
        f'{_badge(status)}<p class="said">{_e(evidence["summary"])}</p>'
        f'<div class="tallied"><p class="tally">{_e(_tally(scenarios))}</p>'
        f'<ul class="beads">{"".join(beads)}</ul></div></div></nav>'
    )


def _notes(evidence: dict, status: str) -> str:
    """voice_results.lines' own words under its first line (judging only, stopped early, edited
    by hand, dropped for the cap, not judged and why, counted at the limit): its indented lines,
    for the evidence with no scenario, report or recordings."""
    view = {**evidence, "scenarios": [], "report": None, "recordings": None}
    said = [line.strip() for line in voice_results.lines(view, status)[1:] if line[:2] == "  "]
    return f'<ul class="notes">{"".join(f"<li>{_e(s)}</li>" for s in said)}</ul>' if said else ""


def _cost(cost: dict) -> str:
    """Estimate, cap and actual as recorded, formatted as voice_results.lines prints them, and
    the actual drawn against the cap."""
    money = (("Estimate", "estimateUsd"), ("Cap", "capUsd"), ("Actual", "actualUsd"))
    figures = [(label, _e(f"{cost[key]:.2f} USD")) for label, key in money]
    said = (
        f"{cost['callSeconds']:.0f} s of calls, {cost['judgeUsd']:.2f} USD judging; "
        f"prices as of {cost['pricesAsOf']}"
    )
    held = _texts(cost.get("notCounted"))
    said += "; not counted: " + "; ".join(held) if held else ""
    cap, actual = float(cost["capUsd"]), float(cost["actualUsd"])
    share = min(max(actual / cap * 100, 0.0), 100.0) if cap > 0 else 0.0
    drawn = f"{actual:.2f} USD of a {cap:.2f} USD cap"
    bar = f'<i style="--w:{share:.1f}"></i>'
    meter = f'<div class="cap" role="img" aria-label="{_e(drawn)}">{bar}</div>'
    return (
        f'<section class="card b-cost"><h2>Cost</h2>{_facts(figures, "cells big")}{meter}'
        f'<p class="small">{_e(said)}</p></section>'
    )


def _scores(found: dict, heading: str, bars: dict | None = None) -> str:
    """Voice scores (a call's, or the round's means) by voice_scores' labels and in their order,
    as recorded, each beside a track out of five with its bar's tick when the record holds one,
    after `heading`; a score below its bar says so in words too. Empty when there is none."""
    rows = []
    for key, label in voice_scores.DIMENSION_LABELS.items():
        if key not in found:
            continue
        value = amount(found[key])
        level = min(max(value or 0.0, 0.0), 5.0)
        shown = _e(voice_scores.shown(found[key]))
        bar = amount((bars or {}).get(key))
        tick = f";--b:{min(max(bar, 0.0), 5.0):g}" if bar is not None else ""
        low = value is not None and bar is not None and value < bar
        said = (
            f' <span class="sr">below its bar of {bar:g}</span>' if low and bar is not None else ""
        )
        rows.append(
            f"<div{' class="low"' if low else ''}><dt>{_e(label)}</dt><dd>"
            f'<i style="--v:{level:g}{tick}"{" data-bar" if tick else ""}></i>'
            f"<b>{shown}{said}</b></dd></div>"
        )
    return f'{heading}<dl class="meters">{"".join(rows)}</dl>' if rows else ""


def _rate(calls: dict) -> str:
    """The calls that passed, drawn against the calls planned; "" when either is not a count."""
    passed, planned = calls.get("passed"), _number(calls.get("planned"))
    if planned is None or isinstance(passed, bool) or not isinstance(passed, int) or passed < 0:
        return ""
    share = min(passed / planned * 100, 100.0)
    placed = calls.get("placed")
    if isinstance(placed, int) and not isinstance(placed, bool) and 0 <= placed < planned:
        # fewer calls were placed than planned (a cap, a stop): say both, so this line and the
        # headline ("5 of 6 calls passed") never read as two different results
        drawn = f"{passed} of the {_count(placed, 'call')} placed passed; {planned} were planned"
    else:
        drawn = f"{passed} of {_count(planned, 'call')} passed"
    return (
        f'<div class="cap rate" role="img" aria-label="{_e(drawn)}">'
        f'<i style="--w:{share:.1f}"></i></div><p class="small">{_e(drawn)}</p>'
    )


def _run(evidence: dict, status: str) -> str:
    calls = obj(evidence.get("calls"))
    counted = [(label, _e(_plain(calls.get(key))) or None) for key, label in CALLS]
    timed = _timing(evidence.get("timing"))
    means = obj(evidence.get("scoreMeans"))
    scored = _number(means.get("calls"))
    across = f"means across {_count(scored, 'scored call')}" if scored else "means"
    judged = f'<h2 class="label judged">{_e(voice_scores.JUDGED_HEADING)}, {_e(across)}</h2>'
    bars = obj(evidence.get("scoreBars"))
    meters = _scores(means, judged, bars)
    calls_scored = [
        obj(c) for s in _objects(evidence["scenarios"]) for c in _objects(s.get("scores"))
    ]
    drawn = radar.svg(means, bars, calls_scored)
    profile = (
        f'<h2>Voice profile</h2><div class="profile"><figure class="rd">{drawn}'
        f"<figcaption>{radar.legend(means, bars, calls_scored)}</figcaption></figure>"
        f"<div>{meters}</div></div>"
        if drawn
        else meters
    )
    parts = [
        '<p class="eyebrow" id="run">The run</p>',
        '<div class="bento" role="group" aria-labelledby="run">',
        f'<section class="card b-calls"><h2>Calls</h2>{_facts(counted, "cells big")}'
        f"{_rate(calls)}{_notes(evidence, status)}</section>",
        _cost(obj(evidence["cost"])),
        f'<section class="card b-scores">{profile}</section>' if meters else "",
        f'<section class="card b-time"><h2>Timing</h2>{timed}</section>' if timed else "",
        "</div>",
    ]
    return "".join(parts)


def _findings(heading: str | None, found: list[str], css: str) -> str:
    """Findings, each with where it was heard as code, after `heading` when there is one."""
    tails = [(f, _TAIL.fullmatch(f)) for f in found]
    items = "".join(
        f"<li>{_e(t[1])} ({_e(t[2])} <code>{_e(t[3])}</code>)</li>" if t else f"<li>{_e(f)}</li>"
        for f, t in tails
    )
    top = f'<h3 class="label {css}">{_e(heading)}</h3>' if heading else ""
    return f'<div>{top}<ul class="findings {css}">{items}</ul></div>' if found else ""


def _state(scenario: dict, dropped: list[str]) -> str:
    """A scenario's line after its status, as voice_results.lines says it: its passes, then
    "(on judged scores only)" when it failed on them alone; a scenario not run, why when dropped."""
    if scenario.get("status") == voice_results.NOT_RUN:
        return "dropped for the cap" if scenario.get("id") in dropped else ""
    passed, attempts = _plain(scenario.get("passed")), _plain(scenario.get("attempts"))
    counted = f"{passed} of {attempts} passed" if passed and attempts else ""
    return counted + (" (on judged scores only)" if scenario.get("judgedOnly") is True else "")


def _scenario_head(scenario: dict, head: str, dropped: list[str]) -> str:
    sid, golden = _plain(scenario.get("id")), _plain(scenario.get("golden"))
    ids = [
        f"<code>{_e(sid)}</code>" if sid else "",
        f'<span class="tag">{_e(golden)}</span>' if golden else "",
        '<span class="tag">voice-only extra</span>' if scenario.get("extra") is True else "",
    ]
    title = _plain(scenario.get("title")) or sid or "Scenario"
    tone = _tone(scenario.get("status"))
    drawn = f'<svg viewBox="0 0 20 20">{_MARK[tone]}</svg>'
    mark = f'<span class="st {tone}" aria-hidden="true">{drawn}</span>'
    return (
        f'<header class="scenario-head">{mark}<div><p class="ids">{" ".join(i for i in ids if i)}'
        f'</p><h2 id="{head}">{_e(title)}</h2></div><p class="state">'
        f"{_badge(scenario.get('status'))} <span>{_e(_state(scenario, dropped))}</span></p>"
        "</header>"
    )


def _timing(timing: object, css: str = "cells") -> str:
    """Timing figures in voice_timing's words (a call's, or the round's medians), with where they
    come from and the gap's split; "" when there is none."""
    found = obj(timing)
    figures = [
        (words, _e(f"{voice_timing.seconds(value)} s"))
        for key, words in FIGURES
        if (value := amount(found.get(key))) is not None
    ]
    unknown = voice_timing.SOURCES[voice_timing.UNKNOWN]
    source = voice_timing.SOURCES.get(text(found.get("source")) or "", unknown)
    precision = amount(found.get("precisionMs"))
    across = _number(found.get("calls"))
    said = f"medians of {_count(across, 'call')}, " if across else ""
    said += f"from {source}" + (f", to about {precision:g} ms" if precision else "")
    split = [
        f"{words} {voice_timing.seconds(value)} s"
        for key, words in voice_timing.PART_WORDS.items()
        if (value := amount(obj(found.get("gapSplit")).get(key))) is not None
    ]
    said += f"; split of the gap, advisory: {', '.join(split)}" if split else ""
    return f'{_facts(figures, css)}<p class="small">{_e(said)}</p>' if figures else ""


def _call_timing(timing: dict | None) -> str:
    shown = _timing(timing)
    return f'<div><p class="label">Timing</p>{shown}</div>' if shown else ""


def _player(slot: str, path: Path | None) -> str:
    uri = _data_uri(path) if path is not None else None
    if path is None or uri is None:
        return f'<p class="no-recording">{NO_RECORDING}</p>'
    return (
        f'<figure class="recording"><audio controls preload="metadata" src="{_e(uri)}" '
        f'aria-label="Recording of call {_e(slot)}"></audio><figcaption>Recording of '
        f"<code>{_e(slot)}</code>, {_e(path.suffix.lstrip('.'))}</figcaption></figure>"
    )


def _call(call: Call, path: Path | None, bars: dict | None = None) -> str:
    talk = call.conversation
    judged = f'<p class="label judged">{_e(voice_scores.JUDGED_HEADING)}</p>'
    scored = _scores(obj(call.scores), judged, bars)
    facts = _call_timing(call.timing) + (f"<div>{scored}</div>" if scored else "")
    parts = [
        '<article class="call"><header class="call-head">',
        f"<h3>Call {call.attempt} <code>{_e(call.slot)}</code></h3>",
        f'<p class="conversation">conversation <code>{_e(talk)}</code></p>' if talk else "",
        "</header>",
        _player(call.slot, path),
        f'<div class="call-facts">{facts}</div>' if facts else "",
        "</article>",
    ]
    return "".join(parts)


def _scenario(scenario: dict, evidence: dict, audio: Mapping[str, Path], index: int) -> str:
    """A scenario: its head, its checked findings, its judged ones under their heading (an older
    record may have no `judged`: its findings, both kinds, show under no heading), its conversations
    when no call is tied to one, then each call."""
    head = f"scenario-{index}"
    calls = _calls(scenario, evidence)
    held = [] if any(c.conversation for c in calls) else _texts(scenario.get("conversations"))
    noun = "conversation" if len(held) == 1 else "conversations"
    named = ", ".join(f"<code>{_e(c)}</code>" for c in held)
    parts = [
        f'<section class="scenario card {_tone(scenario.get("status"))}" aria-labelledby="{head}">',
        _scenario_head(scenario, head, _texts(evidence.get("dropped"))),
        _findings(
            CHECKED if "judged" in scenario else None, _texts(scenario.get("findings")), "checked"
        ),
        _findings(voice_scores.JUDGED_HEADING, _texts(scenario.get("judged")), "judged"),
        f'<p class="conversation">{noun} {named}</p>' if held else "",
        *(_call(c, audio.get(c.slot), obj(evidence.get("scoreBars"))) for c in calls),
        "</section>",
    ]
    return "".join(parts)


def render(
    evidence: dict,
    *,
    ava_name: str,
    org_name: str,
    recorded_at: str,
    status: str,
    audio: Mapping[str, Path],
) -> str:
    """The whole HTML document as text. `audio` maps a call's slot id (e.g. "UAT-01-A1") to its
    recording file; a slot without one shows "no recording" in place of a player. Pure apart from
    reading those files and the report's fonts (voice_report_look)."""
    _check(evidence)
    named = _plain(evidence.get("round"))
    title = f"Voice test, {ava_name}" + (f", round {named}" if named else "")
    scenarios = _objects(evidence["scenarios"])
    parts = [
        f"{HEAD}<title>{_e(title)}</title><style>{look.fonts()}{look.style()}</style></head><body>",
        _hero(evidence, ava_name, org_name, recorded_at),
        _dock(evidence, status, scenarios),
        f'<main class="wrap">{_run(evidence, status)}<div class="scenarios">',
        *(_scenario(s, evidence, audio, i) for i, s in enumerate(scenarios, 1)),
        "</div></main>",
        method.dialog(evidence, ava_name, recordings=bool(audio)),
        # without the script the dialog cannot open: its text then shows at the page's end
        "<noscript><style>.method-open{display:none}#method{display:block;position:static;"
        "margin:0 auto 48px;max-height:none;box-shadow:var(--card)}</style></noscript>",
        f"<script>{look.script()}</script></body></html>\n",
    ]
    return "\n".join(parts)


def planned(ava: str, round_id: str) -> str | None:
    """Where a run's report goes, from the project folder (voice/reports/<ava>-<round>.html),
    for its record; None when the ids may not name a file."""
    if voice_audio.visible_folder(ava, round_id) is None:
        return None
    return PurePosixPath(*REPORTS, f"{ava}-{round_id}.html").as_posix()


def names(project: Project, ava: str, org: str, workspace: Path) -> tuple[str, str]:
    """The AVA's name and the org's, as the report heads them: the AVA as its Voice target
    names it, the org as the voice workspace's own config holds it since voice testing was on,
    else as the project names it."""
    aimed = voice_only.target(project, ava, org)
    ava_name = (aimed.evidence.get("agentName") if aimed else None) or project.avas.get(ava) or ava
    try:
        config = voice_state.read_config(voice_state.suite_dir(workspace, ava))
    except (OSError, ValueError):  # no workspace left: the org is named as the project names it
        config = {}
    genesys = config.get("genesys") if isinstance(config.get("genesys"), dict) else {}
    held = project.orgs.get(org)
    org_name = str(genesys.get("org_name") or "") or (held.name if held else None) or org
    return str(ava_name), org_name


def before_record(
    project: Project,
    ava: str,
    org: str,
    evidence: dict,
    *,
    workspace: Path,
    at: str,
    status: str,
) -> tuple[str | None, list[str]]:
    """The report of a run about to be recorded, from its evidence, written where planned()
    says; returns where it is from the project folder (None when it was not written, so the
    record never names a file that is not there) and the lines to print under the run's own:
    each call whose recording was left out of the file, or why the report was not written. Never
    raises: the paid run is recorded whatever happens here."""
    round_ = _round_of(evidence)
    try:
        ava_name, org_name = names(project, ava, org, workspace)
        if round_ is None:
            raise ValueError("the run names no round")
        _, lines = _written(
            evidence,
            ava,
            round_,
            project_dir=workspace.parent,
            ava_name=ava_name,
            org_name=org_name,
            recorded_at=at,
            status=status,
        )
    except Exception as error:  # noqa: BLE001 - the record comes first; say what went wrong
        said = str(error).strip()
        why = f"{type(error).__name__}: {said}" if said else type(error).__name__
        return None, [
            f"  the report was not written ({why}); voice-report --ava {ava} --org {org} "
            "writes it once the run is recorded"
        ]
    # a recording missing here is said by the run's own lines; one left out of the file is not
    return planned(ava, round_), [line for line in lines[1:] if "left out of the file" in line]


def _default(project_dir: Path, ava: str, round_id: str) -> Path:
    """project_dir/voice/reports/<ava>-<round>.html, its folder made when missing; refused when
    an id may not name a file or a folder on the way is a link."""
    if voice_audio.visible_folder(ava, round_id) is None:
        raise ValueError(f"the AVA key {ava} or the round {round_id} cannot name a file")
    if not project_dir.is_dir():
        raise ValueError(f"no project folder {project_dir}")
    folder = project_dir.joinpath(*REPORTS)
    if (project_dir / REPORTS[0]).is_symlink() or folder.is_symlink():
        raise ValueError(f"{folder} is reached through a link: the report needs a real folder")
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{ava}-{round_id}.html"


def _refuse(target: Path) -> None:
    """Refuse a report whose folder is missing or a link, or that is a link or a folder."""
    parent = target.parent
    if parent.is_symlink():
        raise ValueError(f"{parent} is a link: the report is written only into a real folder")
    if not parent.is_dir():
        raise ValueError(f"no folder {parent} to write the report in")
    if target.is_symlink():
        raise ValueError(f"{target} is a link: the report is never written through one")
    if target.is_dir():
        raise ValueError(f"{target} is a folder: the report is never written over one")


def _save(target: Path, page: str) -> int:
    """Write the report under a hidden name, then move it in place, so a failed write never
    leaves half a report; its size in bytes."""
    data = page.encode("utf-8")
    part = target.with_name(f".{target.name}.part")
    try:
        part.unlink(missing_ok=True)
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "wb") as held:
            held.write(data)
        os.replace(part, target)
    finally:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
    return len(data)


def write(
    project: Project,
    ava: str,
    org: str,
    *,
    project_dir: Path,
    ava_name: str,
    org_name: str,
    out: Path | None = None,
    round_id: str | None = None,
) -> tuple[Path, list[str]]:
    """Find the record (latest), find each call's recording under
    project_dir/voice/recordings/<ava>/<round>/ (the mp3 before the WAV), render, and write the
    file, over an earlier report of the same name. Default `out`: project_dir / "voice" /
    "reports" / f"{ava}-{round}.html". Returns the path and the lines to print: where the file
    is, its size in MB, how many recordings are inside, each call whose recording was not found
    and each one left out, with why."""
    record = latest(project, ava, org, round_id)
    evidence = record.evidence
    _check(evidence)
    round_ = round_id or _round_of(evidence)
    if round_ is None:
        raise ValueError(f"the Voice test record of {ava} in {org} names no round: name one")
    return _written(
        evidence,
        ava,
        round_,
        project_dir=project_dir,
        ava_name=ava_name,
        org_name=org_name,
        recorded_at=record.at,
        status=record.status,
        out=out,
    )


def _written(
    evidence: dict,
    ava: str,
    round_: str,
    *,
    project_dir: Path,
    ava_name: str,
    org_name: str,
    recorded_at: str,
    status: str,
    out: Path | None = None,
) -> tuple[Path, list[str]]:
    """write()'s work, from the evidence itself: a run not yet recorded is written the same."""
    _check(evidence)
    target = out if out is not None else _default(project_dir, ava, round_)
    _refuse(target)
    slots = [c.slot for s in _objects(evidence["scenarios"]) for c in _calls(s, evidence)]
    found, missing, left = _recordings(project_dir, ava, round_, slots)
    page = render(
        evidence,
        ava_name=ava_name,
        org_name=org_name,
        recorded_at=recorded_at,
        status=status,
        audio=found,
    )
    size = _save(target, page)
    where = voice_audio.visible_folder(ava, round_) or "the round's recordings folder"
    return target, [
        f"Voice test report: {target} ({size / _MB:.2f} MB, "
        f"{_count(len(found), 'recording')} inside)",
        *(f"  no recording of {slot} found in {where}" for slot in missing),
        *(f"  {slot}'s recording left out of the file: {why}" for slot, why in left.items()),
    ]
