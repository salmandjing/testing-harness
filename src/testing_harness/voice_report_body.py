"""The voice report's page (voice_report): what did not pass first. A call the judge doubted says
so before anything else; then each requirement it failed, with the turn Genesys Cloud recorded at
that moment (voice_report_moments), a button that plays the call from there, the judge's reason
and the change it proposes (to check first, when the judge doubted the call). Then what passed,
one line each, and the run's facts in a footer, where the ids a reader does not need to decode
the result (scenario ids, conversation ids) are kept. Scores show only below their bar and timing
only when the AVA was slow to answer, with when and after what. Every value is escaped. Pure
apart from reading the recordings."""

from __future__ import annotations

import re
from pathlib import Path

from testing_harness import voice_language, voice_timing
from testing_harness import voice_report_moments as moments
from testing_harness import voice_report_radar as radar
from testing_harness.voice_report_bits import (
    MARK,
    NO_RECORDING,
    NOT_RUN,
    TAIL,
    Call,
    badge,
    calls_of,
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

# Why the judge doubted a call, by what the round's files say (voice_report_moments).
DOUBT = {
    "timeline": (
        "The judge was unsure of its own reading of this call: the caller's transcript and what "
        "Genesys Cloud recorded did not line up."
    ),
    "judge": "The judge was unsure of its own reading of this call.",
}
CHECK = "Listen to the moment, or run the call again, before changing anything."
OPENING = (
    "Listen to the opening first. The test line plays its own greeting before the AVA speaks: if "
    "that greeting does what the requirement asks, the AVA is fine and the requirement needs "
    "rewording, or testing on the flow."
)

WAIT_FLAG_MS = 5000  # an answer the AVA took this long or longer to start is raised
ANSWER_FLAG_MS = 3000  # one answer in ten slower than this, when the files do not say which


def _seek(slot: str, at: float) -> str:
    """A button that plays the call's recording from a second before `at`."""
    return (
        f'<button type="button" class="seek" data-slot="{e(slot)}" data-at="{at:g}">'
        f'<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M7 5l8 5-8 5z"/></svg>'
        f"Hear it from {_clock(max(at - 1, 0))}</button>"
    )


def _moment(found: dict | None, slot: str, unsure: bool, shaky: bool = False) -> str:
    """What happened at a failed requirement: the turn Genesys recorded and a button that plays
    the call from just before it, the judge's reason, and the change it proposes: to check first
    when the judge doubted the call, or when the turn is the AVA's first on a line that greets
    callers itself (the greeting may be what the requirement asks for). `shaky`: the call's
    timeline did not line up, so its times are approximate."""
    if not found:
        return ""
    at = found.get("at") if isinstance(found.get("at"), int | float) else None
    parts = []
    if found.get("said"):
        who = moments.WHO.get(str(found.get("who")), "The call")
        about = "around " if shaky else "at "
        heard = f"{who} said" + (f", {about}{_clock(at)}" if at is not None else "")
        parts.append(
            f'<blockquote class="quote"><p class="who">{e(heard)}</p>'
            f"<p>{e(found['said'])}</p></blockquote>"
        )
    if at is not None:
        parts.append(_seek(slot, at))
    if found.get("judged"):
        reason = _plainly(found["judged"], str(found.get("said") or ""))
        parts.append(f'<p class="why"><b>Why it failed</b> {e(reason)}</p>')
    change = str(found.get("change") or "")
    if unsure or found.get("opening"):
        first = OPENING if found.get("opening") else CHECK
        then = f" If it holds: {change}" if change else ""
        then = f" If no greeting plays: {change}" if change and found.get("opening") else then
        parts.append(f'<p class="change check"><b>Check first</b> {e(first + then)}</p>')
    elif change:
        parts.append(f'<p class="change"><b>What to change</b> {e(change)}</p>')
    return "".join(parts)


# How a judge cites the conversation: "at table turn 1 (Genesys 00:06.9)", "table turn 4".
_CITE = re.compile(
    r"(?:\s*,)?\s*(?:at |in |by )?table turns? \d+(?:\s*(?:and|-|to)\s*\d+)?"
    r"(?:\s*\(Genesys (\d{1,2}):(\d{2}(?:\.\d+)?)\))?"
)


def _folded(text: str) -> str:
    return " ".join(text.replace("\u2019", "'").split()).strip(" ?.!").casefold()


def _plainly(judged: str, quoted: str = "") -> str:
    """The judge's reason without its references to the evidence table ("at 0:07" for one that
    names the time, nothing for one that does not), and the turn quoted above it, when it quotes
    it again, as "the line above"."""
    said = _CITE.sub(
        lambda m: f" at {_clock(int(m[1]) * 60 + float(m[2]))}" if m[1] else "",
        judged,
    )
    if quoted:
        said = re.sub(
            r"[«\"“]\s*([^»\"”]+?)\s*[»\"”](?:\s*at \d+:\d{2})?",
            lambda m: "the line above" if _folded(m[1]) == _folded(quoted) else m[0],
            said,
        )
    return " ".join(said.split()).replace(" ,", ",").replace(" .", ".")


def _failure(finding: str, found: dict | None, slot: str | None, unsure: bool = False) -> str:
    said = _ASSERTION.fullmatch(finding)
    if said is None:
        return f'<li class="failure"><p class="req">{e(finding)}</p></li>'
    held = (found or {}).get("failed", {}).get(said[1]) if slot else None
    shaky = (found or {}).get("doubt") == "timeline"
    return (
        f'<li class="failure"><p class="req"><span class="label">Required</span>'
        f"{e(said[3])}</p>{_moment(held, slot or '', unsure, shaky)}</li>"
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


def _flag(timing: dict | None, wait: dict | None = None, slot: str = "") -> str:
    """One plain line when the AVA was slow to answer, "" otherwise: when the round's files say
    where (`wait`, voice_report_moments), how long, when and after what, with a button that plays
    it; else the call's timing figures, which say how long but not where."""
    if wait:
        seconds = amount(wait.get("seconds"))
        if seconds is None or seconds * 1000 < WAIT_FLAG_MS:
            return ""
        began = amount(wait.get("at"))
        what = "give its closing line" if wait.get("closing") else "answer"
        said = f"The AVA took {voice_timing.seconds(seconds * 1000)} s to {what}" + (
            f" at {_clock(began)}" if began is not None else ""
        )
        after = str(wait.get("after") or "")
        stop = "" if after.endswith((".", "?", "!")) else "."
        said += f", after the caller said \u201c{after}{stop}\u201d" if after else "."
        start = amount(wait.get("from"))
        button = _seek(slot, start) if slot and start is not None else ""
        return f'<div class="flag-row"><p class="flag">{e(said)}</p>{button}</div>'
    held = timing or {}
    dead, slow = amount(held.get("longestDeadAirMs")), amount(held.get("responseGapP90Ms"))
    if dead is not None and dead >= WAIT_FLAG_MS:
        said = f"The AVA's slowest answer took {voice_timing.seconds(dead)} s to start."
    elif slow is not None and slow > ANSWER_FLAG_MS:
        said = f"One of the AVA's answers in ten took {voice_timing.seconds(slow)} s or more."
    else:
        return ""
    return f'<p class="flag">{e(said)}</p>'


def _below(judged: list[str]) -> str:
    """The voice scores below their bars, on one line."""
    if not judged:
        return ""
    return (
        '<p class="below"><span class="label">Scored below the bar</span>'
        f'{e("; ".join(judged))} <span class="note">(a model\'s opinion from listening)</span></p>'
    )


def player(slot: str, path: Path | None, named: str = "the call") -> str:
    """The call's recording, `named` as the page names the call ("the call", "call 2")."""
    uri = data_uri(path) if path is not None else None
    if path is None or uri is None:
        return f'<p class="no-recording">{NO_RECORDING}</p>'
    return (
        f'<figure class="recording" data-slot="{e(slot)}"><audio controls preload="metadata" '
        f'src="{e(uri)}" aria-label="Recording of {e(named)}"></audio><figcaption>'
        f"Recording of {e(named)}</figcaption></figure>"
    )


def _caveat(doubt: str | None, language: str | None) -> str:
    """The judge's doubt, first in a call: why, and when the language has not been through a
    passing voice test here, that the line's speech settings for it may be the cause."""
    said = DOUBT.get(doubt or "", DOUBT["judge"])
    if language and voice_language.unproven(language):
        said += (
            f" {voice_language.name(language)} is new on this harness: the test line's speech "
            "settings for it may be the cause."
        )
    return f'<p class="caveat"><b>Uncertain verdict.</b> {e(said)}</p>'


def _call(
    scenario: dict, call: Call, path: Path | None, found: dict, many: int, language: str | None
) -> str:
    """One call of a scenario that did not pass: the judge's doubt first, when it had one; each
    requirement it failed, with what happened; the scores below their bars, a slow answer, and
    its recording. Headed only when the scenario had more than one call."""
    alone = many == 1
    checked = _own(texts(scenario.get("findings")), call, alone)
    unsure = UNRELIABLE in checked
    failures = [f for f in checked if f != UNRELIABLE]
    items = "".join(_failure(f, found, call.slot, unsure) for f in failures)
    named = "the call" if alone else f"call {call.attempt}"
    parts = [
        '<article class="call">',
        "" if alone else f'<h3 class="call-head">Call {call.attempt} of {many}</h3>',
        _caveat(found.get("doubt"), language) if unsure else "",
        f'<ol class="failures">{items}</ol>' if items else "",
        _below(_own(texts(scenario.get("judged")), call, alone)),
        _flag(call.timing, found.get("wait"), call.slot),
        player(call.slot, path, named),
        "</article>",
    ]
    return "".join(parts)


def _state(scenario: dict, dropped: list[str]) -> str:
    if scenario.get("status") == NOT_RUN:
        return "dropped for the cap" if scenario.get("id") in dropped else "not run"
    passed, attempts = plain(scenario.get("passed")), plain(scenario.get("attempts"))
    # one call: its badge says it all
    many = attempts not in (None, "1")
    counted = f"{passed} of {attempts} calls passed" if passed and many else ""
    if scenario.get("judgedOnly") is True:
        return f"{counted} (on judged scores only)" if counted else "on judged scores only"
    return counted


def _ids(scenario: dict) -> str:
    """The scenario's ids for the footer: its id, the test set's name for it, and whether it is
    one of the voice-only extras this tool adds."""
    sid, golden = plain(scenario.get("id")), plain(scenario.get("golden"))
    held = [sid or "", golden or "", "added for voice" if scenario.get("extra") is True else ""]
    return ", ".join(h for h in held if h)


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
    # scenario
    loose = [f for f in heard if not any(_belongs(f, c, alone) for c in calls)]
    state = _state(scenario, texts(evidence.get("dropped")))
    language = plain(evidence.get("language"))
    parts = [
        f'<section class="scenario card {tone(scenario.get("status"))}" id="{head}" '
        f'aria-labelledby="{head}-t">',
        f'<header class="scenario-head">{_mark(scenario.get("status"))}'
        f'<h3 id="{head}-t">{e(title)}</h3>'
        f'<p class="state">{badge(scenario.get("status"))}'
        + (f" <span>{e(state)}</span>" if state else "")
        + "</p></header>",
        (
            '<ol class="failures">'
            + "".join(_failure(TAIL.sub(r"\1", f), None, None) for f in loose if f != UNRELIABLE)
            + "</ol>"
        )
        if loose
        else "",
        *(
            _call(scenario, c, audio.get(c.slot), found.get(c.slot, {}), len(calls), language)
            for c in calls
        ),
        "</section>",
    ]
    return "".join(parts)


def _passed(scenario: dict, evidence: dict, audio, found, index: int) -> str:
    """A scenario that passed, as one line that opens on its recording."""
    calls = calls_of(scenario, evidence)
    title = plain(scenario.get("title")) or plain(scenario.get("id")) or "Scenario"
    alone = len(calls) == 1
    inside = "".join(
        _below(_own(texts(scenario.get("judged")), c, alone))
        + _flag(c.timing, found.get(c.slot, {}).get("wait"), c.slot)
        + player(c.slot, audio.get(c.slot), "the call" if alone else f"call {c.attempt}")
        for c in calls
    )
    state = _state(scenario, [])
    return (
        f'<li><details class="passline" id="scenario-{index}"><summary>{_mark("pass")}'
        f'<span class="pl-title">{e(title)}</span>'
        f'<span class="pl-state">{e(state)}</span></summary>'
        f'<div class="pl-body">{inside}</div></details></li>'
    )


def requirements(evidence: dict) -> list[tuple[str, bool]]:
    """Each requirement a scenario that did not pass failed, once, in order, and whether every
    call it failed on was one the judge doubted."""
    held: dict[str, bool] = {}
    for scenario in objects(evidence.get("scenarios")):
        if scenario.get("status") in ("pass", NOT_RUN):
            continue
        calls = calls_of(scenario, evidence)
        alone = len(calls) == 1
        found = texts(scenario.get("findings"))
        for finding in found:
            said = _ASSERTION.fullmatch(TAIL.sub(r"\1", finding))
            if said is None:
                continue
            on = [c for c in calls if _belongs(finding, c, alone)]
            unsure = bool(on) and all(UNRELIABLE in _own(found, c, alone) for c in on)
            held[said[3]] = held.get(said[3], True) and unsure
    return list(held.items())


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
            *(_passed(s, evidence, audio, found, i) for i, s in passed),
            "</ul></section>",
        ]
    return "".join(parts)


def _timing_said(timing: object) -> str | None:
    """The round's typical timing in plain words; None when there is none."""
    held = obj(timing)
    words = (
        ("responseGapMedianMs", "a typical answer came after"),
        ("firstWordsMs", "the AVA's first words came after"),
    )
    said = [
        f"{phrase} {voice_timing.seconds(value)} s"
        for key, phrase in words
        if (value := amount(held.get(key))) is not None
    ]
    if not said:
        return None
    joined = "; ".join(said)
    return joined[:1].upper() + joined[1:] + ", measured on the recordings."


def _conversations(evidence: dict) -> str | None:
    """Each scenario's ids and its calls' Genesys Cloud conversation ids, to look a call up."""
    rows = []
    for scenario in objects(evidence.get("scenarios")):
        title = plain(scenario.get("title")) or plain(scenario.get("id")) or "Scenario"
        talks = texts(scenario.get("conversations"))
        ids = _ids(scenario)
        if not talks and not ids:
            continue
        codes = ", ".join(f"<code>{e(t)}</code>" for t in talks)
        rows.append(
            f"<li>{e(title)}"
            + (f" ({e(ids)})" if ids else "")
            + (f": {codes}" if codes else "")
            + "</li>"
        )
    return f'<ul class="talks">{"".join(rows)}</ul>' if rows else None


def about(evidence: dict, org_name: str, recorded_at: str) -> str:
    """Where and when the run was, what it placed and what it cost, and the ids to look its calls
    up by: the footer. How the cost is counted is in the Method dialog."""
    cost, calls = obj(evidence["cost"]), obj(evidence.get("calls"))
    money = f"{cost['actualUsd']:.2f} USD of a {cost['capUsd']:.2f} USD cap"
    placed = " of ".join(
        str(n) for n in (number(calls.get("placed")), number(calls.get("planned"))) if n is not None
    )
    language = plain(evidence.get("language"))
    rows = [
        ("Org", e(org_name)),
        ("Round", e(plain(evidence.get("round"))) or None),
        ("AVA version", e(plain(evidence.get("version"))) or None),
        ("Recorded", f'<time datetime="{e(recorded_at)}">{e(when(recorded_at))}</time>'),
        ("Language", e(voice_language.name(language)) if language else None),
        ("Caller", e(plain(evidence.get("caller"))) or None),
        (
            "Calls",
            e(f"{placed} placed, {number(calls.get('judged'))} judged") if placed else None,
        ),
        ("Timing", e(_timing_said(evidence.get("timing"))) or None),
        ("Cost", e(money)),
    ]
    talks = _conversations(evidence)
    return (
        '<footer class="about wrap" aria-labelledby="about-h">'
        f'<h2 id="about-h">About this run</h2>{facts(rows, "about-list")}'
        + (
            f'<div class="about-talks"><h3>Scenarios and their Genesys Cloud conversations</h3>'
            f"{talks}</div>"
            if talks
            else ""
        )
        + "</footer>"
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
