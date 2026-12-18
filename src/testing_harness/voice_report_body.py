"""The voice report's page (voice_report): what did not pass first. Each requirement a call
failed is one line saying so, and one line of the judge's reason, with a button that plays the
call from the moment it cites (voice_report_moments). A fail the judge's own quote does not
confirm (voice_quotes) is "Not counted", with why: it never decides a result on its own. The
report names what went wrong on the call, never a fix. Then what passed, one line each, and the
run's facts in a footer, where the ids a reader does not need to decode the result (scenario ids,
conversation ids) are kept. Scores show only below their bar and timing only when the AVA was
slow to answer, with when and after what. Every value is escaped. Pure apart from reading the
recordings."""

from __future__ import annotations

import re
from pathlib import Path

from testing_harness import voice_audio, voice_language, voice_timing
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


# A requirement as voice_results words it: "A2 must: <the scenario's sentence>", with why code
# decided it after "; found: " (voice_results.FOUND); "blocked" when a failed tool kept the call
# from testing it.
_ASSERTION = re.compile(
    r"(A\d+) (must|should|may|blocked)( not exercised)?: (.*?)(?:; found: (.*))?", re.S
)
BLOCKED_LABEL = "Not tested: a tool failed"

UNRELIABLE = "the judge marked this call's evaluation unreliable"

REQUIREMENT = '<span class="tag">Requirement</span>'  # what the line after it is
# What the line after it is when code decided the requirement from the call's record in Genesys.
CHECKED_TAG = "Checked against the Genesys record"
# Why a fail was not counted (voice_quotes' reasons), as a reader takes it in.
NOT_COUNTED = "Not counted"
_UNCONFIRMED = {
    "no quote of the AVA's words": "it quoted none of the AVA's words",
    "its quote cites no table turn": "it did not say where in the call it heard it",
    "no Genesys timeline to find its quote in": (
        "the call has no Genesys timeline to check its quote against"
    ),
}
_NOT_AT_TURN = re.compile(r"its quote is not in what the AVA said at table turns? [\d, ]+")
HELD_WHY = (
    "The judge failed this, but {why}, so it does not count on its own: a failure counts only "
    "when the words the judge quotes are what was said at that point in the call."
)
HELD_TREND = "A failure the judge reported was not counted: its quote was not found in the call"
# A code check the round's files could not make (voice_experience.NOT_CHECKED), as it reads.
_UNCHECKED = "not checked, "
UNCHECKED_WHY = "It could not be checked: {why}. The call does not pass until it can be."
WHY_MAX = 180  # characters of the judge's reason shown: one line
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-ZÀ-ÖØ-Þ«\"“])")

WAIT_FLAG_MS = 5000  # an answer the AVA took this long or longer to start is raised
ANSWER_FLAG_MS = 3000  # one answer in ten slower than this, when the files do not say which


def _seek(slot: str, at: float) -> str:
    """A button that plays the call's recording from a second before `at`."""
    return (
        f'<button type="button" class="seek" data-slot="{e(slot)}" data-at="{at:g}">'
        f'<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M7 5l8 5-8 5z"/></svg>'
        f"Hear it from {_clock(max(at - 1, 0))}</button>"
    )


def _why(found: dict | None, slot: str) -> str:
    """One line of why a requirement failed, from the judge's reason, and a button that plays the
    call from just before the moment it cites; "" when the round's files hold neither."""
    if not found:
        return ""
    at = found.get("at") if isinstance(found.get("at"), int | float) else None
    reason = _one_line(str(found.get("judged") or ""))
    button = _seek(slot, at) if at is not None else ""
    if not reason and not button:
        return ""
    said = f'<span class="tag">Reason for failure</span>{e(reason)}' if reason else ""
    return f'<div class="why-row"><p class="why">{said}</p>{button}</div>'


def _one_line(judged: str) -> str:
    """The judge's first sentence, without its references to the evidence table, WHY_MAX
    characters at most, cut at a word."""
    said = _SENTENCE.split(_plainly(judged), maxsplit=1)[0] if judged else ""
    if len(said) <= WHY_MAX:
        return said
    return said[:WHY_MAX].rsplit(" ", 1)[0].rstrip(",;:") + "\u2026"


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
    """A failed requirement: "Fail" (and that the judge was unsure, when it was), the requirement,
    and one line of why."""
    said = _ASSERTION.fullmatch(finding)
    if said is None:
        return f'<li class="failure"><p class="req">{e(finding)}</p></li>'
    held = (found or {}).get("failed", {}).get(said[1]) if slot else None
    if said[2] == "blocked":  # a tool failed first: not a failure of the AVA, said with why
        return (
            f'<li class="failure"><p class="req"><span class="label">{BLOCKED_LABEL}</span>'
            f"{REQUIREMENT}{e(said[4])}</p>{_checked_why({'why': said[5] or ''})}</li>"
        )
    if said[3]:  # the call never reached what it asks: not a failure, so no why
        return (
            '<li class="failure"><p class="req"><span class="label">Not tested by this call</span>'
            f"{REQUIREMENT}{e(said[4])}</p></li>"
        )
    checked = bool(held and held.get("checked"))
    mark = "Fail, the judge was unsure" if unsure and not checked else "Fail"
    why = _checked_why(held) if checked else _why(held, slot or "")
    return (
        f'<li class="failure"><p class="req"><span class="label fail">{mark}</span>'
        f"{REQUIREMENT}{e(said[4])}</p>{why}</li>"
    )


def _checked_why(found: dict) -> str:
    """Why code failed a requirement, from the call's record in Genesys (voice_checks)."""
    return (
        f'<div class="why-row"><p class="why"><span class="tag">{CHECKED_TAG}</span>'
        f"{e(str(found.get('why') or ''))}</p></div>"
    )


# Why the second judge took a call (the bundled judge's escalation reasons), as a reader takes it.
SECOND_LOOK_WHY = {
    "must_assertion_failed": "a requirement failed on the first look",
    "must_not_exercised": "the first look could not check a requirement",
    "voice_gate_failed": "a score was below its bar on the first look",
    "evaluation_unreliable": "the first look was unsure",
    "schema_validation_failed": "the first look's answer was malformed",
    "high_emotional_load": "a scenario with a high emotional load",
    "large_context": "a long call",
}


def judged_line(scenario: dict, call: Call) -> str:
    """Which model judged the call, and whether a second look did and why; "" when the record
    does not say."""
    held = next(
        (
            j
            for j in scenario.get("judgedBy") or []
            if isinstance(j, dict) and j.get("attempt") == call.attempt
        ),
        None,
    )
    if not held or not held.get("model"):
        return ""
    said = f"Judged by {held['model']}"
    if held.get("secondLook"):
        why = [SECOND_LOOK_WHY.get(str(r), str(r)) for r in held.get("why") or []]
        said += ", on a second look" + (f" ({'; '.join(why)})" if why else "")
    return f'<p class="judged-by">{e(said)}.</p>'


def _with_checks(scenario: dict, call: Call, found: dict) -> dict:
    """`found` with why code failed each requirement it failed on this call (the scenario's
    `decided`), in place of the judge's reason."""
    mine = {
        str(d.get("id")): {"checked": True, "why": str(d.get("why") or "")}
        for d in scenario.get("decided") or []
        if isinstance(d, dict) and d.get("attempt") == call.attempt
    }
    if not mine:
        return found
    return {**found, "failed": {**(found.get("failed") or {}), **mine}}


def _unconfirmed(item: str) -> str:
    """A fail the judge's quote did not confirm (voice_results' `unverified`, its tail cut): what
    it was, and why it was not counted, in a reader's words; or a code check the round's files
    could not make, and why."""
    what, _, why = item.rpartition(": ")
    if not what:
        return f'<li class="failure held"><p class="req">{e(item)}</p></li>'
    if why.startswith(_UNCHECKED):
        said = UNCHECKED_WHY.format(why=why.removeprefix(_UNCHECKED))
        return (
            '<li class="failure held"><p class="req"><span class="label held">Not checked</span>'
            f'{e(what[:1].upper() + what[1:])}</p><p class="why"><span class="tag">Why</span>'
            f"{e(said)}</p></li>"
        )
    said = _ASSERTION.fullmatch(what)
    shown = said[4] if said else what
    plain = _UNCONFIRMED.get(why) or (
        "the words it quoted are not what was said at that point in the call"
        if _NOT_AT_TURN.fullmatch(why)
        else why
    )
    return (
        f'<li class="failure held"><p class="req"><span class="label held">{NOT_COUNTED}</span>'
        f"{REQUIREMENT if said else ''}{e(shown)}</p>"
        f'<p class="why"><span class="tag">Why</span>{e(HELD_WHY.format(why=plain))}</p></li>'
    )


def _confirmed(judged: list[str], unverified: list[str]) -> list[str]:
    """The judged scores below their bar the judge's quotes confirm: an unverified one ("Listening
    3 < 4: why") is shown as not counted instead."""
    held = {u.rpartition(": ")[0] for u in unverified}
    return [j for j in judged if j not in held]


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


def _slow(timing: dict | None, wait: dict | None = None) -> float | None:
    """How long the AVA took to answer, in seconds, when _flag raises it; None when it does not."""
    if wait:
        seconds = amount(wait.get("seconds"))
        return seconds if seconds is not None and seconds * 1000 >= WAIT_FLAG_MS else None
    held = timing or {}
    dead, slow = amount(held.get("longestDeadAirMs")), amount(held.get("responseGapP90Ms"))
    if dead is not None and dead >= WAIT_FLAG_MS:
        return dead / 1000
    if slow is not None and slow > ANSWER_FLAG_MS:
        return slow / 1000
    return None


def _below(judged: list[str]) -> str:
    """The voice scores below their bars, on one line."""
    if not judged:
        return ""
    return (
        '<p class="below"><span class="label">Scored below the bar</span>'
        f'{e("; ".join(judged))} <span class="note">(a model\'s opinion from listening)</span></p>'
    )


GENESYS_S = "Genesys’s recording"  # a copy made from Genesys's recording (voice_audio)


def player(slot: str, path: Path | None, named: str = "the call") -> str:
    """The call's recording, `named` as the page names the call ("the call", "call 2"), captioned
    as Genesys's when its copy was made from Genesys's recording."""
    uri = data_uri(path) if path is not None else None
    if path is None or uri is None:
        return f'<p class="no-recording">{NO_RECORDING}</p>'
    said = f"{GENESYS_S if voice_audio.from_genesys(path) else 'Recording'} of {named}"
    return (
        f'<figure class="recording" data-slot="{e(slot)}"><audio controls preload="metadata" '
        f'src="{e(uri)}" aria-label="{e(said)}"></audio><figcaption>{e(said)}</figcaption></figure>'
    )


def _call(scenario: dict, call: Call, path: Path | None, found: dict, many: int) -> str:
    """One call of a scenario that did not pass: each requirement it failed, with one line of why;
    the scores below their bars, a slow answer, and its recording. Headed only when the scenario
    had more than one call."""
    alone = many == 1
    found = _with_checks(scenario, call, found)
    checked = _own(texts(scenario.get("findings")), call, alone)
    unsure = UNRELIABLE in checked
    failures = [f for f in checked if f != UNRELIABLE]
    items = "".join(_failure(f, found, call.slot, unsure) for f in failures)
    items += "".join(_unconfirmed(u) for u in _own(texts(scenario.get("unverified")), call, alone))
    named = "the call" if alone else f"call {call.attempt}"
    parts = [
        '<article class="call">',
        "" if alone else f'<h3 class="call-head">Call {call.attempt} of {many}</h3>',
        f'<ol class="failures">{items}</ol>' if items else "",
        _below(_confirmed_on(scenario, call, alone)),
        _flag(call.timing, found.get("wait"), call.slot),
        judged_line(scenario, call),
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
        *(_call(scenario, c, audio.get(c.slot), found.get(c.slot, {}), len(calls)) for c in calls),
        "</section>",
    ]
    return "".join(parts)


def _confirmed_on(scenario: dict, call: Call, alone: bool) -> list[str]:
    """The call's judged scores below their bar that the judge's quotes confirm (_confirmed)."""
    unverified = _own(texts(scenario.get("unverified")), call, alone)
    return _confirmed(_own(texts(scenario.get("judged")), call, alone), unverified)


def _passed(scenario: dict, evidence: dict, audio, found, index: int) -> str:
    """A scenario that passed, as one line that opens on its recording."""
    calls = calls_of(scenario, evidence)
    title = plain(scenario.get("title")) or plain(scenario.get("id")) or "Scenario"
    alone = len(calls) == 1
    inside = "".join(
        _below(_confirmed_on(scenario, c, alone))
        + _flag(c.timing, found.get(c.slot, {}).get("wait"), c.slot)
        + judged_line(scenario, c)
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


def _patterns(evidence: dict, scenarios: list[dict]) -> tuple[list[dict], list[int], list[int]]:
    """The run's failure patterns: each requirement a call failed (not one its calls never
    reached), in order, with how many calls failed it, whether the judge was unsure of every one,
    and the scenarios it failed in (by their place on the page); the scenarios that did not
    pass with no requirement failed (a score below its bar, a judge unsure of the whole call);
    and apart from those, the ones a fail not counted held back (voice_quotes)."""
    held: dict[str, dict] = {}
    other, back = [], []
    for index, scenario in enumerate(scenarios, 1):
        if scenario.get("status") in ("pass", NOT_RUN):
            continue
        calls = calls_of(scenario, evidence)
        alone = len(calls) == 1
        found = texts(scenario.get("findings"))
        failed_here = False
        for finding in found:
            said = _ASSERTION.fullmatch(TAIL.sub(r"\1", finding))
            if said is None or said[3] or said[2] == "blocked":  # never reached: not failed
                continue
            failed_here = True
            on = [c for c in calls if _belongs(finding, c, alone)] or calls[:1]
            unsure = all(UNRELIABLE in _own(found, c, alone) for c in on) if on else False
            row = held.setdefault(said[4], {"calls": 0, "unsure": True, "in": []})
            row["calls"] += max(len(on), 1)
            row["unsure"] = row["unsure"] and unsure
            if index not in row["in"]:
                row["in"].append(index)
        if not failed_here:
            (back if scenario.get("heldBack") else other).append(index)
    return [{"requirement": r, **row} for r, row in held.items()], other, back


def _jump(index: int, scenarios: list[dict]) -> str:
    """A link to a scenario on the page, by its title."""
    scenario = scenarios[index - 1]
    title = plain(scenario.get("title")) or plain(scenario.get("id")) or f"Scenario {index}"
    return f'<a href="#scenario-{index}">{e(title)}</a>'


# A voice score below its bar, as voice_scores words it: "Listening 3 < 4".
_SCORE = re.compile(r"(.+?)\s+[\d.]+\s*<\s*[\d.]+")


def _warnings(evidence: dict, scenarios: list[dict], found: dict) -> list[dict]:
    """The run's warnings, the page's yellow lines gathered: the calls where the AVA was slow to
    answer (_slow), and each voice score below its bar; each with how many calls and the
    scenarios it was in (by their place on the page), passed or not."""
    slow: dict = {"said": "The AVA was slow to answer", "calls": 0, "worst": 0.0, "in": []}
    below: dict[str, dict] = {}
    for index, scenario in enumerate(scenarios, 1):
        if scenario.get("status") == NOT_RUN:
            continue
        calls = calls_of(scenario, evidence)
        alone = len(calls) == 1
        for call in calls:
            seconds = _slow(call.timing, found.get(call.slot, {}).get("wait"))
            if seconds is not None:
                slow["calls"] += 1
                slow["worst"] = max(slow["worst"], seconds)
                slow["in"] += [] if index in slow["in"] else [index]
            for judged in _confirmed_on(scenario, call, alone):
                named = _SCORE.match(judged)
                said = f"{named[1] if named else judged} scored below its bar"
                row = below.setdefault(said, {"said": said, "calls": 0, "in": []})
                row["calls"] += 1
                row["in"] += [] if index in row["in"] else [index]
    return ([slow] if slow["calls"] else []) + list(below.values())


def _row(kind: str, said: str, where: str, scenarios: list[dict], places: list[int]) -> str:
    links = ", ".join(_jump(i, scenarios) for i in places)
    return (
        f'<li class="{kind}"><p class="t-req">{e(said)}</p>'
        f'<p class="t-where">{e(where)}{": " + links if links else ""}</p></li>'
    )


def trends(evidence: dict, scenarios: list[dict], found: dict | None = None) -> str:
    """Key trends, collapsed: each failure pattern, how many calls it failed and links to the
    scenarios it failed in, and the scenarios that did not pass for another reason; then each
    warning (a slow answer, a voice score below its bar) the same way; "" when there is
    neither."""
    patterns, other, back = _patterns(evidence, scenarios)
    warned = _warnings(evidence, scenarios, found or {})
    rows = [
        _row(
            "fail",
            p["requirement"],
            f"Failed in {_calls(p['calls'])}" + (", the judge unsure" if p["unsure"] else ""),
            scenarios,
            p["in"],
        )
        for p in patterns
    ]
    if other:
        rows.append(_row("fail", "Did not pass for another reason", "In", scenarios, other))
    if back:
        rows.append(_row("warn", HELD_TREND, "In", scenarios, back))
    for w in warned:
        worst = f", the longest {voice_timing.seconds(w['worst'] * 1000)} s" if "worst" in w else ""
        rows.append(_row("warn", w["said"], f"In {_calls(w['calls'])}{worst}", scenarios, w["in"]))
    if not rows:
        return ""
    failures, warnings = len(patterns) + (1 if other else 0), len(warned) + (1 if back else 0)
    counts = (f'<span class="t-count">{_many(failures, "failure")}</span>' if failures else "") + (
        f'<span class="t-count warn">{_many(warnings, "warning")}</span>' if warnings else ""
    )
    return (
        '<details class="trends card"><summary><span class="t-title">Key trends</span>'
        f'{counts}</summary><ul class="t-list">{"".join(rows)}</ul></details>'
    )


def _many(n: int, what: str) -> str:
    return f"{n} {what}" if n == 1 else f"{n} {what}s"


def _calls(n: int) -> str:
    return "1 call" if n == 1 else f"{n} calls"


def groups(evidence: dict, scenarios: list[dict], audio, found) -> str:
    """What did not pass, open, failures first and a scenario never played last (the order of the
    result bar, voice_report_bits.split), then what passed, one line each."""
    rank = {"fail": 0, NOT_RUN: 2}
    open_ = sorted(
        ((i, s) for i, s in enumerate(scenarios, 1) if s.get("status") != "pass"),
        key=lambda held: rank.get(held[1].get("status"), 1),
    )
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
    up by: the footer. How the cost is counted is in the How it works sheet."""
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
    """The voice scores across the run, for the How it works sheet: the shape and its legend."""
    means, bars = obj(evidence.get("scoreMeans")), obj(evidence.get("scoreBars"))
    calls = [obj(c) for s in objects(evidence["scenarios"]) for c in objects(s.get("scores"))]
    drawn = radar.svg(means, bars, calls)
    if not drawn:
        return ""
    return (
        f'<figure class="rd">{drawn}<figcaption>{radar.legend(means, bars, calls)}'
        "</figcaption></figure>"
    )
