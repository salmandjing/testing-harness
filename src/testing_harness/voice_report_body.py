"""The voice report's page (voice_report): what did not pass first, each requirement it failed
with the turn Genesys Cloud recorded at that moment (voice_report_moments) and a button that plays
the call from there; then what passed, one line each; then the run's facts in a footer. Scores
show only below their bar and timing only out of range; the scores across the run are drawn in
the Method dialog. Every value is escaped. Pure apart from reading the recordings."""

from __future__ import annotations

import re
from pathlib import Path

from testing_harness import voice_report_moments as moments
from testing_harness import voice_report_radar as radar
from testing_harness import voice_timing
from testing_harness.voice_report_bits import (
    MARK,
    NO_RECORDING,
    NOT_RUN,
    TAIL,
    Call,
    badge,
    calls_of,
    count,
    data_uri,
    e,
    facts,
    number,
    objects,
    plain,
    texts,
    tone,
    when,
)
from testing_harness.voice_rounds import amount, obj


def _clock(seconds: float) -> str:
    whole = max(round(seconds), 0)
    return f"{whole // 60}:{whole % 60:02d}"


# A requirement as voice_results words it: "A2 must: <the scenario's sentence>".
_ASSERTION = re.compile(r"(A\d+) (must|should|may)(?: not exercised)?: (.*)", re.S)

UNRELIABLE = "the judge marked this call's evaluation unreliable"

CAVEAT = (
    "The judge was unsure of its own reading of this call: the caller's transcript and what "
    "Genesys Cloud recorded did not line up. Listen to it, or run it again, before acting on "
    "this result."
)

SILENCE_FLAG_MS, ANSWER_FLAG_MS = 5000, 3000  # what a call's timing line is raised for
SAME_GAP_MS = 200  # the slowest answers and the longest silence within this: one gap, said once


def _moment(found: dict | None, slot: str) -> str:
    """What happened at a failed requirement: the turn Genesys recorded, the judge's reason, and
    a button that plays the call from just before it."""
    if not found:
        return ""
    at = found.get("at") if isinstance(found.get("at"), int | float) else None
    parts = []
    if found.get("said"):
        who = moments.WHO.get(str(found.get("who")), "The call")
        heard = f"{who} said" + (f", at {_clock(at)}" if at is not None else "")
        parts.append(
            f'<blockquote class="quote"><p class="who">{e(heard)}</p>'
            f"<p>{e(found['said'])}</p></blockquote>"
        )
    if found.get("judged"):
        parts.append(f'<p class="why"><b>Why it failed</b> {e(_plainly(found["judged"]))}</p>')
    if at is not None:
        parts.append(
            f'<button type="button" class="seek" data-slot="{e(slot)}" data-at="{at:g}">'
            f'<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M7 5l8 5-8 5z"/></svg>'
            f"Hear it from {_clock(max(at - 1, 0))}</button>"
        )
    return "".join(parts)


# How a judge cites the conversation: "at table turn 1 (Genesys 00:06.9)", "table turn 4".
_CITE = re.compile(
    r"(?:\s*,)?\s*(?:at |in |by )?table turns? \d+(?:\s*(?:and|-|to)\s*\d+)?"
    r"(?:\s*\(Genesys (\d{1,2}):(\d{2}(?:\.\d+)?)\))?"
)


def _plainly(judged: str) -> str:
    """The judge's reason without its references to the evidence table: "at 0:07" for one that
    names the time, nothing for one that does not."""
    said = _CITE.sub(
        lambda m: f" at {_clock(int(m[1]) * 60 + float(m[2]))}" if m[1] else "",
        judged,
    )
    return " ".join(said.split()).replace(" ,", ",").replace(" .", ".")


def _failure(finding: str, found: dict | None, slot: str | None) -> str:
    said = _ASSERTION.fullmatch(finding)
    if said is None:
        return f'<li class="failure"><p class="req">{e(finding)}</p></li>'
    held = (found or {}).get(said[1]) if slot else None
    return (
        f'<li class="failure"><p class="req"><span class="label">Required</span>'
        f"{e(said[3])}</p>{_moment(held, slot or '')}</li>"
    )


def _belongs(finding: str, call: Call, alone: bool) -> bool:
    """Whether a finding was heard on this call: its tail names the call's conversation or its
    slot, or the scenario has this one call and the call has no conversation to tell it by."""
    tail = TAIL.fullmatch(finding)
    if tail is None:
        return alone
    return tail[3] in (call.conversation, call.slot) or (alone and not call.conversation)


def _own(found: list[str], call: Call, alone: bool) -> list[str]:
    """The findings heard on this call, their tails cut."""
    return [TAIL.sub(r"\1", f) for f in found if _belongs(f, call, alone)]


def _flag(timing: dict | None) -> str:
    """One plain line when a call's timing is out of range; "" otherwise."""
    held = timing or {}
    said = []
    dead, slow = amount(held.get("longestDeadAirMs")), amount(held.get("responseGapP90Ms"))
    if dead is not None and dead >= SILENCE_FLAG_MS:
        said.append(f"A silence of {voice_timing.seconds(dead)} s at one point.")
    same = dead is not None and slow is not None and abs(dead - slow) < SAME_GAP_MS
    if slow is not None and slow > ANSWER_FLAG_MS and not (said and same):
        said.append(f"One answer in ten took {voice_timing.seconds(slow)} s or more.")
    return f'<p class="flag">{e(" ".join(said))}</p>' if said else ""


def _below(judged: list[str]) -> str:
    """The voice scores below their bars, on one line."""
    if not judged:
        return ""
    return (
        '<p class="below"><span class="label">Scored below the bar</span>'
        f'{e("; ".join(judged))} <span class="note">(a model\'s opinion from listening)</span></p>'
    )


def player(slot: str, path: Path | None) -> str:
    uri = data_uri(path) if path is not None else None
    if path is None or uri is None:
        return f'<p class="no-recording">{NO_RECORDING}</p>'
    return (
        f'<figure class="recording" data-slot="{e(slot)}"><audio controls preload="metadata" '
        f'src="{e(uri)}" aria-label="Recording of call {e(slot)}"></audio><figcaption>'
        f"Recording of <code>{e(slot)}</code></figcaption></figure>"
    )


def _call(scenario: dict, call: Call, path: Path | None, found: dict, alone: bool) -> str:
    """One call of a scenario that did not pass: each requirement it failed, with what happened,
    then what else was found, the judge's doubt when it had one, and its recording."""
    checked = _own(texts(scenario.get("findings")), call, alone)
    unsure = UNRELIABLE in checked
    failures = [f for f in checked if f != UNRELIABLE]
    items = "".join(_failure(f, found, call.slot) for f in failures)
    talk = call.conversation
    parts = [
        '<article class="call">',
        f'<header class="call-head"><h3>Call {call.attempt}</h3>'
        + (f'<p class="conversation">conversation <code>{e(talk)}</code></p>' if talk else "")
        + "</header>",
        f'<ol class="failures">{items}</ol>' if items else "",
        f'<p class="caveat"><b>Uncertain verdict.</b> {e(CAVEAT)}</p>' if unsure else "",
        _below(_own(texts(scenario.get("judged")), call, alone)),
        _flag(call.timing),
        player(call.slot, path),
        "</article>",
    ]
    return "".join(parts)


def _state(scenario: dict, dropped: list[str]) -> str:
    if scenario.get("status") == NOT_RUN:
        return "dropped for the cap" if scenario.get("id") in dropped else "not run"
    passed, attempts = plain(scenario.get("passed")), plain(scenario.get("attempts"))
    counted = f"{passed} of {attempts} passed" if passed and attempts else ""
    return counted + (" (on judged scores only)" if scenario.get("judgedOnly") is True else "")


def _tags(scenario: dict) -> str:
    sid, golden = plain(scenario.get("id")), plain(scenario.get("golden"))
    ids = [
        f"<code>{e(sid)}</code>" if sid else "",
        f'<span class="tag">{e(golden)}</span>' if golden else "",
        '<span class="tag">voice-only extra</span>' if scenario.get("extra") is True else "",
    ]
    return " ".join(i for i in ids if i)


def _mark(status: object) -> str:
    shade = tone(status)
    return (
        f'<span class="st {shade}" aria-hidden="true"><svg viewBox="0 0 20 20">{MARK[shade]}'
        "</svg></span>"
    )


def _open(scenario: dict, evidence: dict, audio, found, index: int) -> str:
    """A scenario that did not pass, open: its head, then each of its calls."""
    head = f"scenario-{index}"
    calls = calls_of(scenario, evidence)
    title = plain(scenario.get("title")) or plain(scenario.get("id")) or "Scenario"
    alone = len(calls) == 1
    heard = texts(scenario.get("findings"))
    # a finding no call can be told by (calls not tied to their conversations) stays with the
    # scenario, with the conversations it was heard on
    loose = [f for f in heard if not any(_belongs(f, c, alone) for c in calls)]
    tied = any(c.conversation for c in calls)
    talks = [] if tied else texts(scenario.get("conversations"))
    noun = "conversation" if len(talks) == 1 else "conversations"
    parts = [
        f'<section class="scenario card {tone(scenario.get("status"))}" id="{head}" '
        f'aria-labelledby="{head}-t">',
        f'<header class="scenario-head">{_mark(scenario.get("status"))}<div>'
        f'<p class="ids">{_tags(scenario)}</p><h3 id="{head}-t">{e(title)}</h3></div>'
        f'<p class="state">{badge(scenario.get("status"))} '
        f"<span>{e(_state(scenario, texts(evidence.get('dropped'))))}</span></p></header>",
        (
            f'<p class="conversation">{noun} '
            + ", ".join(f"<code>{e(t)}</code>" for t in talks)
            + "</p>"
        )
        if talks
        else "",
        (
            '<ol class="failures">'
            + "".join(_failure(TAIL.sub(r"\1", f), None, None) for f in loose)
            + "</ol>"
        )
        if loose
        else "",
        *(_call(scenario, c, audio.get(c.slot), found.get(c.slot, {}), alone) for c in calls),
        "</section>",
    ]
    return "".join(parts)


def _passed(scenario: dict, evidence: dict, audio, index: int) -> str:
    """A scenario that passed, as one line that opens on its recording."""
    calls = calls_of(scenario, evidence)
    title = plain(scenario.get("title")) or plain(scenario.get("id")) or "Scenario"
    alone = len(calls) == 1
    inside = "".join(
        _below(_own(texts(scenario.get("judged")), c, alone))
        + _flag(c.timing)
        + player(c.slot, audio.get(c.slot))
        for c in calls
    )
    return (
        f'<li><details class="passline" id="scenario-{index}"><summary>{_mark("pass")}'
        f'<span class="pl-title">{e(title)}</span><span class="ids">{_tags(scenario)}</span>'
        f'<span class="pl-state">{e(_state(scenario, []))}</span></summary>'
        f'<div class="pl-body">{inside}</div></details></li>'
    )


def groups(evidence: dict, scenarios: list[dict], audio, found) -> str:
    """What did not pass, open, then what passed, one line each."""
    open_ = [(i, s) for i, s in enumerate(scenarios, 1) if s.get("status") != "pass"]
    passed = [(i, s) for i, s in enumerate(scenarios, 1) if s.get("status") == "pass"]
    parts = []
    if open_:
        parts += [
            '<section class="group" aria-labelledby="g-open">',
            '<h2 class="group-title" id="g-open">What didn\'t pass</h2>',
            *(_open(s, evidence, audio, found, i) for i, s in open_),
            "</section>",
        ]
    if passed:
        parts += [
            '<section class="group" aria-labelledby="g-pass">',
            '<h2 class="group-title" id="g-pass">What passed</h2><ul class="passes">',
            *(_passed(s, evidence, audio, i) for i, s in passed),
            "</ul></section>",
        ]
    return "".join(parts)


def _timing_said(timing: object) -> str | None:
    """The round's timing medians in plain words; None when there are none."""
    held = obj(timing)
    words = (
        ("responseGapMedianMs", "a typical answer came after"),
        ("firstWordsMs", "the AVA's first words came after"),
        ("longestDeadAirMs", "the longest silence was"),
    )
    said = [
        f"{phrase} {voice_timing.seconds(value)} s"
        for key, phrase in words
        if (value := amount(held.get(key))) is not None
    ]
    if not said:
        return None
    across = number(held.get("calls"))
    tail = f" (medians of {count(across, 'call')}, measured on the recordings)" if across else ""
    joined = "; ".join(said)
    return joined[:1].upper() + joined[1:] + tail + "."


def about(evidence: dict, org_name: str, recorded_at: str) -> str:
    """Where and when the run was, what it placed and what it cost: the footer."""
    cost, calls = obj(evidence["cost"]), obj(evidence.get("calls"))
    money = (
        f"{cost['actualUsd']:.2f} USD of a {cost['capUsd']:.2f} USD cap (estimated "
        f"{cost['estimateUsd']:.2f}); {cost['callSeconds']:.0f} s of calls and "
        f"{cost['judgeUsd']:.2f} USD of judging, at list prices as of {cost['pricesAsOf']}. "
        "The OpenAI dashboard has the bill."
    )
    held = texts(cost.get("notCounted"))
    money += " Not counted: " + "; ".join(held) + "." if held else ""
    placed = " of ".join(
        str(n) for n in (number(calls.get("placed")), number(calls.get("planned"))) if n is not None
    )
    rows = [
        ("Org", e(org_name)),
        ("Round", e(plain(evidence.get("round"))) or None),
        ("AVA version", e(plain(evidence.get("version"))) or None),
        ("Recorded", f'<time datetime="{e(recorded_at)}">{e(when(recorded_at))}</time>'),
        ("Caller", e(plain(evidence.get("caller"))) or None),
        (
            "Calls",
            e(f"{placed} placed, {number(calls.get('judged'))} judged") if placed else None,
        ),
        ("Timing", e(_timing_said(evidence.get("timing"))) or None),
        ("Cost", e(money)),
    ]
    return (
        '<footer class="about wrap" aria-labelledby="about-h">'
        f'<h2 id="about-h">About this run</h2>{facts(rows, "about-list")}</footer>'
    )


def profile(evidence: dict) -> str:
    """The voice scores across the run, for the Method dialog: the shape and its legend."""
    means, bars = obj(evidence.get("scoreMeans")), obj(evidence.get("scoreBars"))
    calls = [obj(c) for s in objects(evidence["scenarios"]) for c in objects(s.get("scores"))]
    drawn = radar.svg(means, bars, calls)
    if not drawn:
        return ""
    return (
        f'<figure class="rd">{drawn}<figcaption>{radar.legend(means, bars, calls)}'
        "</figcaption></figure>"
    )
