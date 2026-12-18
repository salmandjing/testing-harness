"""The customer report's test results (customer_copy): each AVA's latest voice test in the words a
customer reads, and the summary the report opens with (glance).

Picked by name: a scenario is named by the golden test set's title for it (else its id in words)
and the caller's first line; a result by its word and one sentence why. Never a cost or a cap, a
model, a recording, a conversation or call id, a file path, a score's figures beyond its bar, or a
tool's inputs or results. The words said on each call are read from the round's own files on this
machine (customer_calls), for the evidence the page folds away.

The review fixes this keeps: a voice test reads Fail only when a scenario failed (Incomplete when
one could not be judged); an expectation the judge had no chance to check is "Not judged on this
call", never "Not shown"; nothing here says the caller got what they called for, which no check
measures; 9 in 10 answers is the round's pooled 90th percentile, never a median of each call's; a
record's UTC time is said as the local day; a finding shared by several scenarios is counted in
each; a first reply that only greets is something to look at. A fail the judge's quote did not
confirm (voice_results' `unverified`, `heldBack`) is never counted as a fail: its scenario reads
not judged, says why, and its unconfirmed scores are not among what was found."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from testing_harness import (
    customer_calls,
    days,
    tools_down,
    voice_golden,
    voice_standing,
    voice_timing,
)
from testing_harness.project import Project, Record
from testing_harness.voice_ids import VOICE_TEST_STAGE
from testing_harness.voice_report_bits import calls_of, objects, plain

# What each kind of test is called in the report, and the part of an AVA's details it is in.
VOICE, SMS = "Voice calls", "Text messages"
PARTS = {VOICE: "voice", SMS: "sms"}
A_TEST = "A test scenario"
LOOK_FIRST = 8  # items the summary lists first
NAMED_IN_GROUP = 3  # scenario titles a shared finding names before "and N more"
PASS, FAIL, INCOMPLETE, NOT_RUN = "pass", "fail", "incomplete", "not run"
WATCH = "watch"

_INTERNAL = re.compile(r"\s*\((?:conversation|session|call) [^)]*\)", re.I)
_UUID = re.compile(r"\s*\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
# "A1 must: <text>", "A1 must not exercised: <text>", or with why code decided it,
# "A1 must: <text>; found: <why>" and "A1 blocked: <text>; found: <why>" (voice_results.FOUND).
_EXPECTED = re.compile(
    r"^A\d+ (must|should|blocked)( not exercised)?: (.+?)(?:; found: (.+))?$", re.S
)
_LEADS = {
    "blocked": "Not tested on this call, a tool failed first: ",
    "unreached": "Not judged on this call: ",
    "failed": "Expected, not met: ",
}
_SCORED = re.compile(r"^(.+?) (\d) < (\d)$")
_UNTRIED = re.compile(r"^not exercised: (.+)$", re.S | re.I)
_UNRELIABLE = "the judge marked this call's evaluation unreliable"
_FIRST = re.compile(r"^.*?[.!?](?=\s|$)", re.S)
_TAIL = re.compile(r"(.*) (\((?:conversation|call) [^\s()]+\))", re.S)
NOT_JUDGED = "not judged"
HELD_BACK = (
    "A failure the judge reported could not be confirmed in what the AVA said, so it is not "
    "counted."
)
# Why a scenario with no finding has the result it has.
QUIET = {
    NOT_JUDGED: "The call was not judged.",
    INCOMPLETE: "Not enough of its calls could be judged to give a result.",
}


def latest(project: Project, key: str) -> Record | None:
    """The AVA's latest Voice test record, in any org; None when it has none."""
    found = [r for r in project.records if r.stage == VOICE_TEST_STAGE and r.ava == key]
    return found[-1] if found else None


def voice(project: Project, key: str, folder: Path) -> dict | None:
    """The AVA's voice result on its latest tested version and test set (voice_standing): each
    scenario's latest verdict across its rounds, failures first (title, the caller's first line,
    result, why, what was found, what was said on each of its calls), its counts, which test runs
    it comes from (`spanNote`), and how fast the AVA answered and how often its first reply acted,
    on the calls the result comes from: the latest run's figures for a result from one run, else
    taken across the runs' calls the same way (_across)."""
    held = voice_standing.standing(project, key)
    if held is None:
        return None
    named = Names(folder, key)
    shown = []
    for scenario, record in held["scenarios"]:
        ev = record.evidence
        calls = customer_calls.round_dir(folder, key, customer_calls.round_of(ev))
        shown.append(_voice_scenario(named, scenario, ev, calls))
    run = [s for s in shown if s["status"] != NOT_RUN]
    record = held["last"]
    ev = record.evidence
    calls = customer_calls.round_dir(folder, key, customer_calls.round_of(ev))
    slots = {call.slot for s in objects(ev.get("scenarios")) for call in calls_of(s, ev)}
    runs = held["runs"]
    days = [local_day(r.at) or "" for r in runs]
    note = voice_standing.span_note(runs, days, len(run), len(shown))
    timing = _timing(ev.get("timing"), customer_calls.pooled_p90(calls, slots))
    first = first_reply(ev.get("experience"))
    if len(runs) > 1:
        timing, first = _across(folder, key, held["scenarios"])
    return {
        "on": local_day(record.at),
        "version": plain(ev.get("version")),
        "status": scenarios_status(run),
        "passed": sum(1 for s in run if s["status"] == PASS),
        "of": len(run),
        "notRun": len(shown) - len(run),
        **({"spanNote": note} if note else {}),
        "scenarios": failures_first(shown, lambda s: s["status"]),
        "timing": timing,
        "firstReply": first,
        "toolsDown": tools_down.latest(runs),
    }


def _across(folder: Path, key: str, merged: Sequence[tuple]) -> tuple[dict | None, dict | None]:
    """The timing and the first reply across the calls of a result that spans runs (each scenario
    from the run that decided it), taken as one round's are: medians of each call's own figure,
    the 90th percentile pooled over every answer, and the calls whose first reply acted."""
    timed: list[Mapping] = []
    gaps: list[int] = []
    acted = of = again = 0
    for scenario, record in merged:
        if scenario.get("status") == NOT_RUN:
            continue
        ev = record.evidence
        timed += [t for t in objects(scenario.get("timing"))]
        held = customer_calls.round_dir(folder, key, customer_calls.round_of(ev))
        gaps += customer_calls.reply_gaps(held, {call.slot for call in calls_of(scenario, ev)})
        for call in objects(scenario.get("experience")):
            signals = call.get("signals") if isinstance(call.get("signals"), Mapping) else {}
            acts = (signals.get("firstReplyActs") or {}).get("value")
            if isinstance(acts, bool):
                of, acted = of + 1, acted + acts
                again += bool((signals.get("repeats") or {}).get("value"))
    figures = {
        figure: voice_timing.median([t[figure] for t in timed if _number(t.get(figure))])
        for figure in ("responseGapMedianMs", "firstWordsMs")
    }
    timing = _timing({**figures, "calls": len(timed)}, customer_calls.p90(gaps))
    return timing, ({"acted": acted, "of": of, "askedAgain": again} if of else None)


def _number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def scenarios_status(run: Sequence[Mapping]) -> str:
    """A voice test's word from the scenarios that ran: fail only when one failed, incomplete
    when one could not be judged and none failed, pass when every one passed. The record's own
    status fails a round with an incomplete scenario; a customer reading "Fail" looks for a
    failure that is not there."""
    words = {str(s.get("status")) for s in run}
    if FAIL in words:
        return FAIL
    if not run:
        return NOT_RUN
    return PASS if words == {PASS} else INCOMPLETE


def _voice_scenario(named: Names, s: Mapping, ev: dict, calls: Path | None) -> dict:
    status = str(s.get("status") or "")
    ref = str(s.get("golden") or "")
    own = str(s.get("title") or "")
    title = own if s.get("extra") is True and own else named.title(ref, str(s.get("id") or ""))
    found = [] if status in (PASS, NOT_RUN) else _found(s)
    why = "Not run in this round." if status == NOT_RUN else None
    if status not in (PASS, NOT_RUN):
        failed = [f for f in found if f.startswith(_LEADS["failed"])] if status == FAIL else []
        why = (failed or found or [None])[0] or QUIET.get(status)
    if status == NOT_JUDGED and s.get("heldBack"):
        why = HELD_BACK
    heard = [
        {"attempt": c.attempt, "turns": customer_calls.said(calls, c.slot)} for c in calls_of(s, ev)
    ]
    return {
        "title": title,
        "opening": named.opening(ref),
        "status": status,
        "why": why,
        "found": found,
        "calls": [c for c in heard if c["turns"]],
    }


def _found(s: Mapping) -> list[str]:
    """Each thing the scenario's calls were found wanting on, in the customer's words, once: its
    checks first, then the judge's scores under their bar."""
    unconfirmed = _unconfirmed(s)
    held = [
        f
        for key in ("findings", "judged")
        for f in s.get(key) or []
        if isinstance(f, str) and f not in unconfirmed
    ]
    said = [voice_said(f) for f in held]
    return list(dict.fromkeys(x for x in said if x))


def _unconfirmed(s: Mapping) -> set[str]:
    """The scenario's judged scores the judge's quote did not confirm, as its `judged` words
    them: "Listening 3 < 4: <why> (conversation x)" is "Listening 3 < 4 (conversation x)"."""
    out = set()
    for item in s.get("unverified") or []:
        tail = _TAIL.fullmatch(item) if isinstance(item, str) else None
        if tail is not None:
            out.add(f"{tail[1].rpartition(': ')[0]} {tail[2]}")
    return out


def voice_said(text: str) -> str | None:
    """A voice finding as a customer reads it: an expectation not met, or not judged on the call,
    a score under its bar in words, never an id of a call or of a conversation."""
    said = plain_text(text).replace(" (all must)", "").strip()
    expected = _EXPECTED.match(said)
    if expected:
        kind, unreached, what, why = expected.groups()
        lead = _LEADS["blocked" if kind == "blocked" else "unreached" if unreached else "failed"]
        said = lead + _lower(what) + (f" ({why.rstrip('.')})" if why else "")
    untried = _UNTRIED.match(said)
    if untried:
        said = _cap(untried.group(1))
    scored = _SCORED.match(said)
    if scored:
        name, got, bar = scored.groups()
        said = f"{name} scored {got} of 5, under the bar of {bar}"
    if said.lower().startswith(_UNRELIABLE):
        said = "The judge was unsure of its own verdicts on this call"
    return first_sentence(said)


def first_sentence(text: object) -> str | None:
    """The first sentence of a text, capitalised and closed by a full stop; None for none."""
    held = text.strip() if isinstance(text, str) else ""
    if not held:
        return None
    found = _FIRST.match(held)
    return _cap(found.group() if found else held + ".")


def failures_first(items: list, status_of) -> list:
    """`items` failures first, then what neither passed nor failed, then passes, then what never
    ran; within each, the run's own order. A new list."""
    rank = {FAIL: 0, PASS: 2, NOT_RUN: 3}
    return sorted(items, key=lambda item: rank.get(str(status_of(item) or ""), 1))


def local_day(at: object) -> str | None:
    """The day a record's time falls on here: a record's time is UTC, and a test run at 23:30 in
    New York is on the 13th there, never the 14th. A bare date is kept as it is."""
    held = str(at or "")
    if len(held) <= 10:
        return held or None
    return days.local_day(held)


class Names:
    """How the report names a scenario and quotes its first line: by the golden test set's own
    title for it (else its id in words) and its first caller line said (not a key press)."""

    def __init__(self, folder: Path, key: str):
        self._set = _golden_names(folder, key)

    def title(self, ref: str, scenario: str = "") -> str:
        held = self._set.get(ref)
        return held[0] if held and held[0] else _from_id(ref or scenario)

    def opening(self, ref: str) -> str | None:
        held = self._set.get(ref)
        return held[1] if held else None

    def count(self) -> int:
        """How many scenarios the test set holds (0 when it does not read)."""
        return len(self._set)


def _golden_names(folder: Path, key: str) -> dict[str, tuple[str, str | None]]:
    """Each scenario of the project's golden test set (golden/<ava>.json): its title and its
    first line said; {} when the set is not there or does not read."""
    try:
        found = voice_golden.load(voice_golden.path(folder, key))
    except (OSError, ValueError):  # VoiceRefused is a ValueError: no set
        return {}
    named = {}
    for scenario in found.scenarios:
        lines = [step for step in scenario.caller if isinstance(step, str)]
        named[scenario.id] = (scenario.title or _from_id(scenario.id), lines[0] if lines else None)
    return named


def _from_id(scenario: str) -> str:
    """A scenario the test set gives no title, by its id in words: "s-next-appointment" is "Next
    appointment", "sms-late-delivery" is "Late delivery"."""
    bare = re.sub(r"^(?:s|uat|sc|sms)[-_]", "", scenario, flags=re.I)
    words = " ".join(re.split(r"[-_\s]+", bare)).strip()
    return words[:1].upper() + words[1:] if words else A_TEST


def _timing(timing: object, pooled_ms: int | None) -> dict | None:
    """How fast the AVA answered, in seconds: the round's median gap after the caller stopped,
    the 90th percentile of every answer in the round (pooled, customer_calls; the record's own
    figure is a median of each call's, so it is never shown), and the median of its first words
    after the call connected."""
    if not isinstance(timing, Mapping):
        return None
    held = {
        "gap": _seconds(timing.get("responseGapMedianMs")),
        "gap90": _seconds(pooled_ms),
        "firstWords": _seconds(timing.get("firstWordsMs")),
        "calls": timing.get("calls") if isinstance(timing.get("calls"), int) else None,
    }
    return held if held["gap"] is not None else None


def _seconds(ms: object) -> float | None:
    return round(ms / 1000, 1) if isinstance(ms, int | float) and not isinstance(ms, bool) else None


def first_reply(experience: object) -> dict | None:
    """How many calls' first reply acted on the caller's first words, when the round measured it
    (an `experience` roll-up with firstReplyActs n of m); None otherwise."""
    if not isinstance(experience, Mapping):
        return None
    acts = experience.get("firstReplyActs")
    if not isinstance(acts, Mapping) or not isinstance(acts.get("of"), int):
        return None
    repeats = experience.get("repeats")
    again = repeats.get("conversations") if isinstance(repeats, Mapping) else None
    return {"acted": acts.get("n"), "of": acts["of"], "askedAgain": again}


def plain_text(text: object) -> str:
    """A sentence with no conversation, call or other id."""
    return _UUID.sub("", _INTERNAL.sub("", str(text or ""))).strip()


_IDENTIFIER = re.compile(r"\w*_\w*\b")  # verify_patient_identity: a name, never capitalised


def _cap(text: str) -> str:
    return text if _IDENTIFIER.match(text) else text[:1].upper() + text[1:]


def _lower(text: str) -> str:
    return text[:1].lower() + text[1:] if text[1:2].islower() else text


# --- the summary --------------------------------------------------------------------------------


def glance(ava: Mapping) -> dict:
    """The summary of one AVA the report opens with: one row per kind of test (its result, what
    it showed, when and on which version), and what to look at first: a note that the texts
    reached another version than expected (it frames every result), then failures before
    anything else, each in one sentence; each row and item names the part of the AVA's details its
    evidence is in (`part`) and, for one scenario or conversation, its place there (`index`). The
    SMS part is read when the AVA has one (the `sms` slot); without it, nothing of it shows."""
    rows, look, first = [], [], []
    for kind, held in ((VOICE, ava.get("voice")), (SMS, ava.get("sms"))):
        if not isinstance(held, Mapping):
            continue
        rows.append(_row(kind, held))
        items = _items(held)
        shared = {str(i.get("why")) for _, i in items if i.get("status") not in (PASS, NOT_RUN)}
        for n, item in items:
            if item.get("status") not in (PASS, NOT_RUN):
                look += _looks(kind, item, n, shared)
        look += _greeted(kind, held)
        first += _tools_note(kind, held) + _version_note(kind, held)
    ranked = first + failures_first(_grouped(look), lambda item: item.get("status", FAIL))
    return {
        "rows": rows,
        "lookFirst": ranked[:LOOK_FIRST],
        "more": max(0, len(ranked) - LOOK_FIRST),
    }


def _row(kind: str, held: Mapping) -> dict:
    noun = "conversation" if kind == SMS else "scenario"
    said = _of(int(held.get("passed") or 0), int(held.get("of") or 0), noun)
    if held.get("notRun"):
        said += f", {held['notRun']} not run"
    return {
        "test": kind,
        "part": PARTS[kind],
        "status": held.get("status"),
        "said": said,
        "on": held.get("on"),
        "version": held.get("version"),
    }


def _items(held: Mapping) -> Sequence[tuple[int, Mapping]]:
    """Each scenario or conversation with its place in the details, as the page numbers them."""
    items = held.get("scenarios") or held.get("conversations") or []
    return [(n, i) for n, i in enumerate(items, 1) if isinstance(i, Mapping)]


def _looks(kind: str, item: Mapping, index: int, shared: set[str]) -> list[dict]:
    """What a scenario or conversation that did not pass gives to look at: its reason, and each
    other finding of its own that is another's reason (or, for an SMS conversation, the Tone's
    own reason), so a finding shared by several is counted in each of them."""
    first = _look(kind, item, index)
    tone = [
        str(r.get("why"))
        for r in item.get("results") or []
        if isinstance(r, Mapping) and r.get("name") == "Tone" and r.get("verdict") == FAIL
    ]
    others = [f for f in item.get("found") or [] if f in shared] + tone[:1]
    # a check a failed tool blocked is said by the tool's own note, never beside a fail
    blocked = _LEADS["blocked"]
    extra = [
        w
        for w in dict.fromkeys(others)
        if w and w != first["why"] and not (item.get("status") == FAIL and w.startswith(blocked))
    ]
    return [first, *({**first, "why": w} for w in extra)]


def _look(kind: str, item: Mapping, index: int) -> dict:
    return {
        "test": kind,
        "part": PARTS[kind],
        "index": index,
        "title": item.get("title"),
        "opening": item.get("opening"),
        "status": item.get("status"),
        "why": item.get("why"),
    }


def _greeted(kind: str, held: Mapping) -> list[dict]:
    """The calls or conversations whose first reply only greeted, as one item when there are
    any: a reply that only greets is what a customer notices first, whether or not it failed."""
    first = held.get("firstReply")
    if not isinstance(first, Mapping) or not isinstance(first.get("of"), int):
        return []
    missed = first["of"] - int(first.get("acted") or 0)
    if missed <= 0:
        return []
    noun = "conversations" if kind == SMS else "calls"
    who = f"in all {first['of']}" if missed == first["of"] else f"in {missed} of {first['of']}"
    heard = "first text" if kind == SMS else "first words"
    again = ", so they had to ask again" if first.get("askedAgain") else ""
    return [
        {
            "test": kind,
            "part": PARTS[kind],
            "status": WATCH,
            "title": f"first replies ({missed} {noun})",
            "why": f"The AVA's first reply only greeted {who} {noun}, without acting on the "
            f"customer's {heard}{again}.",
        }
    ]


def _tools_note(kind: str, held: Mapping) -> list[dict]:
    """The tools that failed every time they were used (tools_down) as one item to watch, first:
    it frames every result after it."""
    down = held.get("toolsDown") or []
    title = "tools that failed" if len(down) > 1 else "a tool that failed"
    return [
        {"test": kind, "part": PARTS[kind], "status": WATCH, "title": title, "why": said}
        for said in tools_down.customer(down)
    ]


def _version_note(kind: str, held: Mapping) -> list[dict]:
    """The test's version note (the texts reached another version than the one expected) as one
    item to watch, when it has one."""
    said = held.get("versionNote")
    if not isinstance(said, str) or not said:
        return []
    return [
        {"test": kind, "part": PARTS[kind], "status": WATCH, "title": "the version tested",
         "why": said}
    ]  # fmt: skip


def _grouped(look: list[dict]) -> list[dict]:
    """The same reason in one test said once: a reason found in five scenarios is one item for
    the five, named by their titles, in the order first seen."""
    groups: dict[tuple, list[dict]] = {}
    for item in look:
        why = str(item.get("why") or "")
        key = (item.get("test"), item.get("status"), re.sub(r"\bText \d+\b", "A text", why))
        groups.setdefault(key, []).append(item)
    out = []
    for (test, status, why), items in groups.items():
        if len(items) == 1:
            out.append(items[0])
            continue
        noun = "conversations" if test == SMS else "scenarios"
        first = items[0]
        out.append(
            {
                "test": test,
                "part": first.get("part"),
                "index": first.get("index"),
                "status": status,
                "title": f"{_titles(items)} ({len(items)} {noun})",
                "why": why,
            }
        )
    return out


def _titles(items: Sequence[Mapping]) -> str:
    named = list(dict.fromkeys(str(i.get("title") or A_TEST) for i in items))
    if len(named) <= NAMED_IN_GROUP:
        return ", ".join(named[:-1]) + (" and " if len(named) > 1 else "") + named[-1]
    return f"{', '.join(named[:NAMED_IN_GROUP])} and {len(named) - NAMED_IN_GROUP} more"


def _of(passed: int, total: int, noun: str) -> str:
    return f"{passed} of {total} {noun if total == 1 else noun + 's'} passed"
