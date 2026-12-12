"""A voice test's eight voice scores: a model's
opinion from listening to the call, kept apart from what was checked. Pure.

Each call's scores come from the scorecard's attempt (scorecard.json attempts[].voice[<key>].score,
what scoring.js scored against each bar), else from its judge file (judge/<slot>.json scores); only
finite numbers of zero or more are scores. A score below its bar is a judged finding ("Listening 3
< 4"), shown under its own heading, never among the checked ones.

A call failed on judged scores only when the scorecard failed it, no checked finding was found on
it, and every reason the scorecard gave for failing it is one of its scores below a bar (the
reasons are counted, never read): so a reason no finding shows, such as a must assertion the judge
gave no verdict on, never lets a call pass for judged only."""

from __future__ import annotations

import math
from collections.abc import Sequence

from testing_harness.voice_rounds import amount, obj

FAIL = "fail"  # a call's status in scorecard.json when it failed
JUDGED_HEADING = "Scored by a model from listening (advisory)"
# lib/policy.js DIMENSIONS, in its order, as the scorecard's reasons name them.
DIMENSION_LABELS = {
    "clarity": "Clarity",
    "listening": "Listening",
    "turn_taking": "Turn-taking",
    "pacing": "Pacing",
    "naturalness": "Naturalness",
    "brevity": "Brevity",
    "empathy_tone": "Empathy (tone)",
    "confidence": "Confidence",
}


def shown(value: object) -> str:
    """A voice score or bar as printed: a number in its shortest form; anything else is never
    printed (a "?")."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return f"{value:g}"
    return "?"


def findings(scored: dict) -> list[str]:
    """Each voice score the scorecard found below its bar: "Listening 3 < 4"."""
    return [
        f"{DIMENSION_LABELS[key]} {shown(bar.get('score'))} < {shown(bar.get('threshold'))}"
        for key, bar in obj(scored.get("voice")).items()
        if key in DIMENSION_LABELS and obj(bar).get("pass") is False
    ]


def judged_only(scored: dict, checked: Sequence[str], judged: Sequence[str]) -> bool:
    """Whether the scorecard failed this call (`scored`) on its judged scores alone."""
    reasons = scored.get("reasons")
    return (
        scored.get("status") == FAIL
        and bool(judged)
        and not checked
        and isinstance(reasons, list)
        and len(reasons) == len(judged)
    )


def _of(scores: dict) -> dict:
    return {
        key: int(value) if value.is_integer() else value
        for key in DIMENSION_LABELS
        if (value := amount(scores.get(key))) is not None
    }


def call_scores(scored: dict, judge: dict | None) -> dict:
    """One call's scores by dimension, in the dimensions' order: the scorecard's, else the judge
    file's; empty when neither holds one."""
    voice = {key: obj(bar).get("score") for key, bar in obj(scored.get("voice")).items()}
    return _of(voice) or _of(obj(obj(judge).get("scores")))


def bars(attempts: Sequence[dict]) -> dict:
    """Each voice score's bar as the scorecard held it (attempts[].voice[<key>].threshold), in
    the dimensions' order, kept only when every call that held one held the same: a bar rises
    with the caller's emotional load, and one figure for calls with different bars would mark a
    call red against another call's bar. Empty when no call held one."""
    held: dict[str, set[float]] = {}
    for attempt in attempts:
        for key, bar in obj(obj(attempt).get("voice")).items():
            value = amount(obj(bar).get("threshold"))
            if key in DIMENSION_LABELS and value is not None:
                held.setdefault(key, set()).add(value)
    return {
        key: int(value) if float(value).is_integer() else value
        for key in DIMENSION_LABELS
        if len(held.get(key, ())) == 1
        for value in held[key]
    }


def means(calls: Sequence[dict]) -> dict | None:
    """The round's mean of each score across the calls that have it (call_scores'), rounded to
    two places half up, as scoring.js toFixed(2) does, and how many calls were scored; None when
    none was."""
    if not calls:
        return None
    out = {}
    for key in DIMENSION_LABELS:
        values = [call[key] for call in calls if key in call]
        if values:
            out[key] = math.floor(math.fsum(values) / len(values) * 100 + 0.5) / 100
    return {"calls": len(calls), **out}
