"""A voice test's measured timing: each call's, pass
or fail, and the round's medians across its calls, in the record's evidence, and the round's in
one printed line. Pure: it reads a call's figures from the round's files and nothing else.

A call's figures come from one place, with the source and precision that place states:

- the scorecard's attempt (scorecard.json attempts[].metrics_computed), which scoring.js keeps
  after metrics.js applyRecordingGaps has measured the gaps on the Genesys trunk recording
  (timing_source "genesys_recording", about 150 ms); else
- the call file (calls/<slot>.json metrics), the runner's live timeline ("live_timeline", about
  400 ms).

Of it: the response gap's median and 90th percentile (response_gap_p50_ms, response_gap_p90_ms),
the time to the AVA's first words (first_agent_words_ms, else time_to_first_agent_speech_net_ms,
as scoring.js latencyRoundSummary takes them), the longest AVA turn (longest_agent_turn_ms) and
the longest dead air (max_dead_air_ms). The gap's split comes from the call's latency
decomposition (genesys/<slot>.latency-decomposition.json, else the scorecard attempt's
latency_decomposition), which the bundled code marks advisory: the median, over the turns it did
not mark unreliable, of endpointing (the caller's end to Genesys starting the turn), thinking with
tools (the turn's own duration) and voice start (the turn's end to the AVA's voice).

Only finite numbers of zero or more are figures: a figure missing or unreadable is left out, and a
call with none has no timing; nothing becomes a zero. A median is scoring.js's: the middle value,
or the mean of the middle two rounded half up. Nothing a call said is read: no snippet, no reason.

Each AVA answer's own gap (reply_gaps, for the customer experience signals, voice_experience):
the scorecard's gap details as measured on the recording, of which only the numbers are read
(`agent_turn`, the table turn of the Genesys authoritative timeline, and `ms`); else, for a call
with no scorecard attempt, worked out from that timeline the way scoring.js applyRecordingGaps
does, when the bundle did not mark the timeline unreliable."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

from testing_harness.voice_rounds import amount, obj, read, text

GENESYS = "genesys"
MIXED, UNKNOWN = "mixed", "unknown"
# metrics.js TIMING_PRECISION_MS's sources, as a line says where a figure came from.
SOURCES = {
    "genesys_recording": "the recording",
    "live_timeline": "the live timeline",
    "playback_events": "playback events",
    "audio_bytes": "the audio stream",
    "text_estimate": "a text estimate",
    MIXED: "mixed sources",
    UNKNOWN: "an unknown source",
}
# The record's figures and where a call's metrics hold each (the first one present).
FIGURES = {
    "responseGapMedianMs": ("response_gap_p50_ms",),
    "responseGapP90Ms": ("response_gap_p90_ms",),
    "firstWordsMs": ("first_agent_words_ms", "time_to_first_agent_speech_net_ms"),
    "longestAvaTurnMs": ("longest_agent_turn_ms",),
    "longestDeadAirMs": ("max_dead_air_ms",),
}
# The gap's split: each part's field in a decomposition turn.
PARTS = {
    "endpointingMs": "endpointing_ms",
    "thinkingMs": "ava_thinking_ms",
    "voiceStartMs": "voice_start_ms",
}
# How the line says each figure (the gap's two are said together) and each part.
FIGURE_WORDS = {
    "firstWordsMs": "first words",
    "longestAvaTurnMs": "longest AVA turn",
    "longestDeadAirMs": "longest dead air",
}
PART_WORDS = {
    "endpointingMs": "endpointing",
    "thinkingMs": "thinking with tools",
    "voiceStartMs": "voice start",
}


def median(values: Sequence[float]) -> float | None:
    """scoring.js median: the middle value, or the mean of the middle two rounded half up (as
    Math.round does); None for none."""
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return math.floor((ordered[middle - 1] + ordered[middle]) / 2 + 0.5)


def seconds(ms: float) -> str:
    """Milliseconds as seconds to one decimal, rounded half up on the tenth: 2250 is "2.3"."""
    return f"{math.floor(ms / 100 + 0.5) / 10:.1f}"


def _whole(value: float) -> float:
    return int(value) if float(value).is_integer() else value


# --- one call -----------------------------------------------------------------------------------


def _figures(metrics: dict) -> dict:
    out = {}
    for key, fields in FIGURES.items():
        found = (amount(metrics.get(field)) for field in fields)
        value = next((v for v in found if v is not None), None)
        if value is not None:
            out[key] = _whole(value)
    return out


def _measured(metrics: dict) -> dict | None:
    """A call's timing from one place's metrics: its source and precision, then its figures; None
    when it holds no figure."""
    figures = _figures(metrics)
    if not figures:
        return None
    source = text(metrics.get("timing_source"))
    precision = amount(metrics.get("timing_precision_estimate_ms"))
    return {
        "source": source if source in SOURCES and source != MIXED else UNKNOWN,
        **({"precisionMs": _whole(precision)} if precision else {}),
        **figures,
    }


def _turns(round_dir: Path, slot: str, scored: dict) -> list:
    held = read(round_dir / GENESYS / f"{slot}.latency-decomposition.json")
    turns = obj(held if held is not None else scored.get("latency_decomposition")).get("per_turn")
    return turns if isinstance(turns, list) else []


def _split(turns: list) -> dict | None:
    """The gap's split: each part's median over the turns the bundled code did not mark
    unreliable, and how many those were; None when no part was measured."""
    reliable = [obj(t) for t in turns if obj(t).get("unreliable_match") is False]
    out = {}
    for key, field in PARTS.items():
        values = [v for v in (amount(t.get(field)) for t in reliable) if v is not None]
        if values:
            out[key] = _whole(median(values))
    return {**out, "turns": len(reliable)} if out else None


def call_timing(round_dir: Path, slot: str, scored: dict, call: dict) -> dict | None:
    """One placed call's timing: the scorecard attempt's metrics (`scored`), else its call file's
    (`call`), with the gap's split when its decomposition gives one; None when nothing timed it."""
    for metrics in (obj(scored.get("metrics_computed")), obj(call.get("metrics"))):
        found = _measured(metrics)
        if found is not None:
            split = _split(_turns(round_dir, slot, scored))
            return {**found, **({"gapSplit": split} if split else {})}
    return None


# --- each answer's gap --------------------------------------------------------------------------

RECORDING = "genesys_recording"
_NO_INPUT = "NoInputCollection"
_PLATFORM = "(platform "


def _count(value: object) -> int | None:
    found = amount(value)
    return int(round(found)) if found is not None else None


def _answer(row: dict) -> bool:
    """scoring.js isRecordedAvaAnswer: an AVA prompt Genesys reported, not a no-input re-prompt
    and not the platform's placeholder."""
    words = text(row.get("text")) or ""
    return (
        row.get("who") == "ava"
        and row.get("ask_result") != _NO_INPUT
        and not words.startswith(_PLATFORM)
    )


def _from_timeline(timeline: dict) -> dict[int, int] | None:
    rows = [obj(r) for r in timeline.get("sequence") or []]
    timed = [
        r for r in rows
        if (r.get("who") == "caller" or _answer(r))
        and amount(r.get("audio_start_ms")) is not None
        and amount(r.get("audio_end_ms")) is not None
    ]  # fmt: skip
    out = {}
    for before, row in zip(timed, timed[1:], strict=False):
        turn = row.get("turn")
        if row.get("who") == "ava" and before.get("who") == "caller" and isinstance(turn, int):
            out[turn] = max(0, round(row["audio_start_ms"] - before["audio_end_ms"]))
    return out or None


def reply_gaps(scored: dict, timeline: dict | None) -> dict[int, int] | None:
    """Each AVA answer's response gap in ms, by its table turn: the scorecard attempt's when it
    measured the gaps on the recording; else, with no scorecard attempt, the timeline's when it
    is not marked unreliable; None when neither gives one."""
    metrics = obj(scored.get("metrics_computed"))
    if metrics.get("timing_source") == RECORDING:
        out = {}
        for detail in metrics.get("response_gap_details") or []:
            turn, ms = obj(detail).get("agent_turn"), _count(obj(detail).get("ms"))
            if isinstance(turn, int) and not isinstance(turn, bool) and ms is not None:
                out[turn] = ms
        return out or None
    if scored or not timeline or timeline.get("timeline_unreliable") is not False:
        return None
    return _from_timeline(timeline)


# --- the round ----------------------------------------------------------------------------------


def _medians(items: Sequence[dict], keys) -> dict:
    out = {}
    for key in keys:
        values = [item[key] for item in items if key in item]
        if values:
            out[key] = _whole(median(values))
    return out


def round_timing(calls: Sequence[dict]) -> dict | None:
    """The round's timing from its timed calls (call_timing's): how many, their source when they
    share one (else "mixed"), the coarsest of their precisions when each states one, each
    figure's median across them, and the gap split's medians across those that have one. None
    when no call was timed."""
    if not calls:
        return None
    sources = {call["source"] for call in calls}
    precisions = [call.get("precisionMs") for call in calls]
    splits = [call["gapSplit"] for call in calls if "gapSplit" in call]
    split = _medians(splits, PARTS)
    return {
        "calls": len(calls),
        "source": sources.pop() if len(sources) == 1 else MIXED,
        **({"precisionMs": max(precisions)} if None not in precisions else {}),
        **_medians(calls, FIGURES),
        **({"gapSplit": {**split, "calls": len(splits)}} if split else {}),
    }


# --- the line -----------------------------------------------------------------------------------


def _shown(found: dict, key: str) -> str | None:
    value = amount(found.get(key))
    return f"{seconds(value)} s" if value is not None else None


def _said(found: dict, words: dict) -> list[str]:
    return [f"{said} {_shown(found, key)}" for key, said in words.items() if _shown(found, key)]


def _gap(found: dict) -> list[str]:
    middle, high = _shown(found, "responseGapMedianMs"), _shown(found, "responseGapP90Ms")
    if middle and high:
        return [f"response gap {middle} (90th percentile {high})"]
    if middle:
        return [f"response gap {middle}"]
    return [f"response gap 90th percentile {high}"] if high else []


def _head(found: dict) -> str:
    calls = found.get("calls")
    counted = isinstance(calls, int) and not isinstance(calls, bool) and calls > 0
    head = "1 call" if calls == 1 and counted else f"medians of {calls} calls" if counted else ""
    source = SOURCES.get(text(found.get("source")) or UNKNOWN, SOURCES[UNKNOWN])
    head = f"{head}, from {source}" if head else f"medians, from {source}"
    precision = amount(found.get("precisionMs"))
    return f"{head}, to about {precision:g} ms" if precision else head


def line(timing: object) -> str | None:
    """The round's timing in one line: "Timing (medians of 6 calls, from the recording, to about
    150 ms): response gap 2.1 s (90th percentile 2.3 s), first words 4.2 s, ...", then the gap's
    split when there is one; None when it holds no figure."""
    found = obj(timing)
    parts = [*_gap(found), *_said(found, FIGURE_WORDS)]
    if not parts:
        return None
    split = _said(obj(found.get("gapSplit")), PART_WORDS)
    tail = f"; split of the gap, advisory: {', '.join(split)}" if split else ""
    return f"Timing ({_head(found)}): {', '.join(parts)}{tail}."
