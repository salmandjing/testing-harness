"""A voice test's record from its round files: round
files in, record evidence out, and the lines to print. Pure: it reads the round folder the bundled
CLI wrote (plan.json, calls/<slot>.json, judge/<slot>.json, scorecard.json, and each call's latency
decomposition under genesys/) and nothing else; what was placed and spent is voice_rounds', each
call's timing voice_timing's and its eight voice scores voice_scores'.

A scenario's `findings` are what was checked and measured (its assertions, metric gates and
outcome); its `judged` the voice scores below their bars, a model's opinion from listening, kept
apart and printed under their own heading. Neither changes what is decided: a scenario's status
and passes are the scorecard's, and `judgedOnly` only says that a failed one failed on judged
scores alone (voice_scores.judged_only).

Nothing said on a call reaches the evidence or the lines, and no other text of the bundled code
does: no transcript, no judge's evidence, summary, issues, highlights or notes. A finding is built
only from what the bundled code computes (an assertion's verdict, a voice score against its bar, a
metric gate's value against its limit, the call's end state), printed as numbers or the bundled
code's own fixed words (voice_limits lists them), and, for an assertion, from the words of the
scenario file the call played, never
from the judge's quote. Each finding names the conversation it was heard on (an id of letters,
digits, dots, dashes and underscores) or else the call's slot. Money is rounded to cents in the
evidence and nowhere before it, the actual spend up (voice_rounds.money_of). A call's recording is
named by its listenable copy's path alone (voice_audio), never by anything in it.

Each failed assertion and each voice score below its bar is checked after the judge: its «quote»
must be in what was said at the table turn it cites (voice_quotes). One whose quote is not there
is `unverified` (never deciding a status alone): it leaves the call's findings for the scenario's
`unverified`, worded from the scenario file, and a call whose only fails are unverified is held
back (`heldBack`, its attempt numbers): its scenario reads "not judged" when such calls could have
made up the passes it lacks, never "fail". Each scenario names its judge's version (`judge`:
model, prompt and rules hashes).

What the customer felt is measured after the judge, in this tool's Python: each scenario's
`experience` lists each judged or measured call's signals (voice_experience, with no word said on
the call). A golden scenario's `withinTurns` and `firstReplyActs` are code checks among the
findings (a check the round files cannot make is among `unverified`, and the call is not passed),
and its `critical` gives "n of m" and pass^k in the evidence's `critical`, beside the round's
`experience` roll-up. A critical scenario is never played more times than the run asked: each
call costs money."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from testing_harness import (
    experience,
    voice_experience,
    voice_limits,
    voice_quotes,
    voice_scores,
    voice_timing,
)
from testing_harness.voice_audio import AUDIO_PATH
from testing_harness.voice_cost import Estimate
from testing_harness.voice_limits import METRIC_LABELS, NOT_EXERCISED
from testing_harness.voice_rounds import (
    CALLS,
    JUDGE,
    PLAN,
    assumed,
    call_costs,
    judged,
    money_of,
    obj,
    placed,
    read,
    round_slots,
    spent_usd,
    text,
)

if TYPE_CHECKING:
    from testing_harness.scenarios import Scenario
    from testing_harness.voice_plan import Planned

# Round readers its callers take from here too.
__all__ = [
    "assumed",
    "call_costs",
    "evidence",
    "judged",
    "lines",
    "placed",
    "recordings",
    "round_slots",
    "spent_usd",
]

SCORECARD, RECORDINGS = "scorecard.json", "recordings"
PASS, INCOMPLETE, NOT_RUN, NOT_JUDGED = "pass", "incomplete", "not run", "not judged"
FAIL = voice_scores.FAIL
SCORED = frozenset({"pass", "fail", "incomplete"})  # a scenario's statuses in scorecard.json
EVENTS = {"silence": "silence", "barge_in": "interruption"}  # an extra's voice event, in words
END_STATES = frozenset({"escalated", "contained", "either", "unknown"})
# What a finding about how a call sounded is about, said once under a result with a call in it.
TEST_LINE = (
    "A finding about the voice, an interruption or dead air is about the test line these calls "
    "came in on, which may differ from the line the AVA's callers reach."
)
_CONVERSATION = re.compile(r"[\w.-]{1,64}")
# The heading of a scenario's fails the call's Genesys timeline does not confirm (voice_quotes),
# and of the code checks it could not make (voice_experience).
UNVERIFIED_HEADING = "Not confirmed by the call's Genesys timeline, never a fail on its own"


def _conversation(found: dict) -> str | None:
    value = text(found.get("genesys_conversation_id"))
    return value if value and _CONVERSATION.fullmatch(value) else None


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


# --- one call's findings ------------------------------------------------------------------------


def _assertion_findings(scenario: dict, judge: dict | None, skip: set[str]) -> list[str]:
    """Each assertion the judge failed (and each must it could not exercise), in the words of the
    scenario file; a verdict on an assertion the file does not hold is not reported, nor a fail
    whose quote was not found at its turn (`skip`, by "<id> <kind>": it is unverified)."""
    written = {
        text(a.get("id")): a for a in scenario.get("assertions") or [] if isinstance(a, dict)
    }
    out = []
    for verdict in (judge or {}).get("assertions") or []:
        own = written.get(text(obj(verdict).get("id")))
        if own is None or own.get("id") is None:
            continue
        said, kind = verdict.get("verdict"), own.get("kind")
        if said == "fail" and f"{own['id']} {kind}" not in skip:
            out.append(f"{own['id']} {kind}: {own.get('text')}")
        elif said == "not_exercised" and kind == "must":
            out.append(f"{own['id']} must not exercised: {own.get('text')}")
    return out


def _gate_findings(scored: dict) -> list[str]:
    return [
        voice_limits.finding(key, obj(gate))
        for key, gate in obj(scored.get("metric_gates")).items()
        if key in METRIC_LABELS and obj(gate).get("pass") is False
    ]


def _outcome_findings(scored: dict) -> list[str]:
    outcome = obj(scored.get("outcome"))
    expected, observed = text(outcome.get("expected")), text(outcome.get("observed"))
    if outcome.get("pass") is not False or not {expected, observed} <= END_STATES:
        return []
    return [f"the call ended {observed}, not {expected}"]


def _untried(scenario: dict, scored: dict) -> str | None:
    """For a voice-only extra whose gate reads "not exercised": the event that never happened."""
    if not obj(scenario.get("source")).get("extra"):
        return None
    gates = obj(scored.get("metric_gates"))
    for assertion in scenario.get("assertions") or []:
        gate = text(obj(assertion).get("metric_gate"))
        if gate and obj(gates.get(gate)).get("value") == NOT_EXERCISED:
            events = [e for e in scenario.get("voice_events") or [] if isinstance(e, dict)]
            return EVENTS.get(text(events[0].get("type")) if events else None, "voice event")
    return None


def _attempt(scenario: dict, slot: str, round_dir: Path, scored: dict, ctx: dict) -> dict:
    """One placed call: its conversation, its checked and its judged findings (each naming where
    it was heard), whether it passed and whether it failed on judged scores only, its timing and
    its eight voice scores (None and {} when it has none), its customer experience signals
    (voice_experience), the fails whose quote was not found at their turn (voice_quotes) and
    whether those alone failed it (`heldBack`), the checks it could not make (`unchecked`), and
    how it counts in the round's roll-up (`outcome`: True passed, False failed, None neither)."""
    call = read(round_dir / CALLS / f"{slot}.json") or {}
    judge = read(round_dir / JUDGE / f"{slot}.json")
    conversation = _conversation(scored) or _conversation(call)
    untried = _untried(scenario, scored)
    golden = voice_experience.golden_of(scenario, ctx["goldens"])
    heard = ctx["heard"][slot]
    unverified = voice_quotes.unverified(scenario, judge, scored, heard.said)
    failed, unchecked = voice_experience.checks(golden, heard, ctx["greeting"])
    unreliable = _unreliable(judge)
    checked = [
        *_assertion_findings(scenario, judge, {u.what for u in unverified}),
        *_gate_findings(scored),
        *_outcome_findings(scored),
        *([f"not exercised: the {untried} did not happen on this call"] if untried else []),
        *(["the judge marked this call's evaluation unreliable"] if unreliable else []),
        *failed,
    ]
    judged = voice_scores.findings(scored)
    where = f"conversation {conversation}" if conversation else f"call {slot}"
    made = judge is not None and scored.get("status") in SCORED
    resolved = None if not made or untried or unreliable or unchecked else not checked
    heard = voice_experience.with_checks(heard, resolved, checked)
    held_back = voice_quotes.held_back(scored, unverified, checked)
    passed = scored.get("status") == PASS and untried is None and not failed and not unchecked
    lost = bool(failed) or (scored.get("status") == FAIL and not held_back)
    return {
        "conversation": conversation,
        "checked": [f"{finding} ({where})" for finding in checked],
        "judged": [f"{finding} ({where})" for finding in judged],
        "passed": passed,
        "judgedOnly": voice_scores.judged_only(scored, checked, judged),
        "timing": voice_timing.call_timing(round_dir, slot, scored, call),
        "scores": voice_scores.call_scores(scored, judge),
        "signals": voice_experience.signals(heard, ctx["greeting"]),
        "measured": heard.conversation is not None or judge is not None,
        "unverified": [f"{u.said} ({where})" for u in unverified],
        "unchecked": [f"{words} ({where})" for words in unchecked],
        "heldBack": held_back,
        "checkFailed": bool(failed),
        "untried": untried is not None,
        "outcome": True if passed else False if lost else None,
    }


def _unreliable(judge: dict | None) -> bool:
    return bool(judge) and judge.get("evaluation_reliable") is False


# --- one scenario -------------------------------------------------------------------------------


def _card(round_dir: Path) -> tuple[dict, dict] | None:
    """The scorecard's attempts by slot and scenarios by id; None when there is none."""
    card = read(round_dir / SCORECARD)
    if card is None:
        return None
    attempts = {text(a.get("slot_id")): a for a in card.get("attempts") or [] if obj(a)}
    uats = {text(u.get("uat_id")): u for u in card.get("uats") or [] if obj(u)}
    return attempts, uats


def _status(sid: str, slots: list[str], placed_slots: list[str], card, held: dict) -> str:
    """The scenario's status: not run when dropped or never dialled, not judged when one of its
    calls was not, else the scorecard's, then the code's: a pass short of its passes fails when a
    call failed a code check, is incomplete when an extra's event never happened on enough of its
    calls (or there is no scorecard), and is not judged when a check could not be made; a fail is
    not judged when its calls held back (failed on unverified quotes alone) could have made up
    the passes it lacks."""
    if sid in held["dropped"] or not placed_slots:
        return NOT_RUN
    if any(slot in held["unjudged"] for slot in slots):
        return NOT_JUDGED
    scored = (card or ({}, {}))[1].get(sid)
    status = obj(scored).get("status")
    if status == "awaiting_judgement":
        return NOT_JUDGED
    if status not in SCORED:
        return INCOMPLETE
    needed = scored.get("required_round") or scored.get("required")
    needed = needed if isinstance(needed, int) and not isinstance(needed, bool) else 1
    calls = held["calls"]
    if status == PASS and held["passes"] < needed:
        if any(c["checkFailed"] for c in calls):
            return FAIL
        if any(c["unchecked"] for c in calls) and not any(c["untried"] for c in calls):
            return NOT_JUDGED
        return INCOMPLETE
    back = sum(1 for call in calls if call["heldBack"])
    if status == FAIL and back and held["passes"] + back >= needed:
        return NOT_JUDGED
    return status


def _number(slot: dict, otherwise: int) -> int:
    """A slot's attempt number as the round plan gives it, else its place among its scenario's."""
    n = slot.get("attempt")
    return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else otherwise


def _called(scenario: dict, round_dir: Path, card, held: dict) -> tuple[list[str], list]:
    """A scenario's slots in the round plan's order, and each placed one as (its attempt number,
    _attempt's view of it), in attempt order."""
    scored = (card or ({}, {}))[0]
    slots = [s for s in round_slots(round_dir) if s.get("uat_id") == scenario.get("id")]
    calls = []
    for n, slot in enumerate(slots, 1):
        sid = slot["slot_id"]
        if sid in held["placed"]:
            call = _attempt(scenario, sid, round_dir, obj(scored.get(sid)), held)
            calls.append((_number(slot, n), call))
    return [s["slot_id"] for s in slots], calls


def _heard(round_dir: Path, plan: Planned, card, held: dict) -> dict:
    """Each placed call as the signals read it (voice_experience.heard), by slot: its checks are
    added once the round's greeting is known (_attempt)."""
    scored = (card or ({}, {}))[0]
    out = {}
    for scenario in plan.scenarios:
        golden = voice_experience.golden_of(scenario, held["goldens"])
        critical = golden is not None and golden.critical
        for slot in round_slots(round_dir):
            sid = slot["slot_id"]
            if slot.get("uat_id") != scenario.get("id") or sid not in held["placed"]:
                continue
            call = read(round_dir / CALLS / f"{sid}.json") or {}
            out[sid] = voice_experience.heard(
                round_dir, sid, scenario, obj(scored.get(sid)), call, None, critical=critical
            )
    return out


def _scenario(
    scenario: dict, plan: Planned, round_dir: Path, card, held: dict
) -> tuple[dict, list[experience.Attempt]]:
    """A scenario's entry, and its judged or measured calls as the round's roll-up counts them."""
    sid = scenario.get("id")
    source = obj(scenario.get("source"))
    slots, calls = _called(scenario, round_dir, card, held)
    placed_slots = [slot for slot in slots if slot in held["placed"]]
    passes = sum(1 for _, call in calls if call["passed"])
    mine = [call for _, call in calls]
    status = _status(sid, slots, placed_slots, card, {**held, "passes": passes, "calls": mine})
    failed = [call for _, call in calls if not call["passed"]]
    entry = {
        "id": sid,
        "golden": text(source.get("ref")),
        "title": scenario.get("title"),
        "extra": bool(source.get("extra")),
        "attempts": len(slots) or plan.attempts,
        "passed": passes,
        "status": status,
        "judgedOnly": status == FAIL and bool(failed) and all(c["judgedOnly"] for c in failed),
        "conversations": [call["conversation"] for _, call in calls if call["conversation"]],
        "findings": [found for _, call in calls for found in call["checked"]],
        "judged": [found for _, call in calls for found in call["judged"]],
        "audio": [held["audio"][slot] for slot in slots if slot in held["audio"]],
        "timing": [{"attempt": n, **call["timing"]} for n, call in calls if call["timing"]],
        "scores": [{"attempt": n, **call["scores"]} for n, call in calls if call["scores"]],
        "judge": voice_quotes.judge_stamp(round_dir, placed_slots),
        "unverified": [said for call in mine for said in [*call["unverified"], *call["unchecked"]]],
        "heldBack": [n for n, call in calls if call["heldBack"]],
        "experience": [
            {"attempt": n, "conversation": call["conversation"], "signals": call["signals"]}
            for n, call in calls
            if call["measured"]
        ],
    }
    counted = [experience.Attempt(sid, c["outcome"], c["signals"]) for c in mine if c["measured"]]
    return entry, counted


# --- the record ---------------------------------------------------------------------------------


def _calls(round_dir: Path, plan: Planned, scenarios: list[dict]) -> dict:
    return {
        "planned": len(plan.calls),
        "placed": len(placed(round_dir)),
        "judged": len(judged(round_dir)),
        "passed": sum(s["passed"] for s in scenarios),
    }


def _not_counted(round_dir: Path, plan: Planned) -> list[str]:
    """What the run spent that no figure counts: the interrupting caller's clip, which run-round
    has gpt-realtime-2.1-mini speak once (then reuses from its cache) before it dials a scenario
    with a barge-in that is not native (round-runner.js prepareFixtures)."""
    dialled = {slot.get("uat_id") for slot in round_slots(round_dir)}
    clipped = [
        s["id"]
        for s in plan.scenarios
        if s.get("id") in dialled
        and any(
            obj(event).get("type") == "barge_in" and obj(event).get("mode") != "native"
            for event in s.get("voice_events") or []
        )
    ]
    return [f"the interruption clip made once for {', '.join(clipped)}"] if clipped else []


def _bare(call: dict) -> dict:
    """A call's timing or scores as a scenario lists them, without its attempt number."""
    return {key: value for key, value in call.items() if key != "attempt"}


def _measures(scenarios: list[dict]) -> dict:
    """The round's `timing` (medians across its timed calls) and `scoreMeans` (each voice score's
    mean across its scored calls), each only when a call has one."""
    timing = voice_timing.round_timing([_bare(t) for s in scenarios for t in s["timing"]])
    means = voice_scores.means([_bare(c) for s in scenarios for c in s["scores"]])
    return {**({"timing": timing} if timing else {}), **({"scoreMeans": means} if means else {})}


def _bars(card) -> dict:
    """`scoreBars`: each voice score's bar the scorecard held (voice_scores.bars), when any."""
    found = voice_scores.bars(list(card[0].values())) if card is not None else {}
    return {"scoreBars": found} if found else {}


def _spoken(plan: Planned) -> dict:
    """The run's `language` (its scenarios' own, when they name one) and `direction`: outbound
    when a caller answers first (voice_scenarios.answered), else inbound."""
    held = [s for s in plan.scenarios if isinstance(s, dict)]
    language = next((s["language"] for s in held if isinstance(s.get("language"), str)), None)
    outbound = any(s.get("caller_speaks_first") is True for s in held)
    return {
        **({"language": language} if language else {}),
        "direction": "outbound" if outbound else "inbound",
    }


def _summary(calls: dict, cost: dict, dropped: Sequence[str]) -> str:
    held = f", {_count(len(dropped), 'scenario')} dropped for the cap" if dropped else ""
    return (
        f"{calls['passed']} of {_count(calls['placed'], 'call')} passed{held}; "
        f"{cost['actualUsd']:.2f} USD of a {cost['capUsd']:.2f} USD cap"
    )


def evidence(
    round_dir: Path,
    plan: Planned,
    *,
    estimate: Estimate,
    cap_usd: float,
    prices: dict,
    unjudged: Sequence[str],
    dropped: Sequence[str],
    report: str | None,
    reason: str | None,
    extra_judge_usd: float = 0.0,
    recordings: str | None = None,
    audio: Mapping[str, str] | None = None,
    why: Mapping[str, str] | None = None,
    judging_only: Sequence[str] | None = None,
    goldens: Mapping[str, Scenario] | None = None,
) -> tuple[dict, bool]:
    """The Voice test record's evidence and whether the run passed: only when nothing was dropped
    or left unjudged, nothing stopped it (`reason` is None) and every scenario passed. `round` is
    the round's id. `judging_only`, for a run that placed no call and only judged these calls an
    earlier run of the round left (voice-judge), is kept as `judgingOnly`, and the cost is then
    that judging alone (voice_rounds.money_of): the round's calls are the earlier run's. A round
    where some calls were judged keeps their verdicts: each scenario whose calls were all judged
    has the scorecard's status, the others read "not judged". `why` says why each call was left
    unjudged (an error code or this tool's own words, voice_spend), kept in `unjudgedWhy` for
    the calls `unjudged` names. `extra_judge_usd` is judging spent on calls whose judging failed,
    so no judge file holds it (round-judge's own answer said what it cost). `recordings` is the
    folder holding the round's
    recordings from the project folder (recordings()), named only when it holds one. `audio` is
    each call's listenable copy by slot (voice_audio.publish): each scenario lists its calls'
    copies in attempt order, any path but one in the visible folder left out. Each scenario also
    lists its calls' `timing` and `scores` in attempt order, each with its attempt number, only
    for the calls that have them. `goldens` are the golden scenarios the voice scenarios were
    written from, by id (voice_plan.goldens): their `withinTurns`, `firstReplyActs` and
    `critical` are checked and counted here (voice_experience), and each scenario carries its
    calls' customer experience signals; the evidence carries the round's roll-up (`experience`)
    and each critical scenario's n of m and pass^k (`critical`)."""
    card = _card(round_dir)
    held = {
        "placed": set(placed(round_dir)),
        "unjudged": set(unjudged),
        "dropped": set(dropped),
        "audio": {k: v for k, v in (audio or {}).items() if AUDIO_PATH.fullmatch(str(v))},
        "goldens": dict(goldens or {}),
    }
    held["heard"] = _heard(round_dir, plan, card, held)
    uat_of = {slot["slot_id"]: str(slot.get("uat_id")) for slot in round_slots(round_dir)}
    held["greeting"] = voice_experience.greeting(
        [(uat_of.get(slot, slot), heard) for slot, heard in held["heard"].items()]
    )
    made = [_scenario(s, plan, round_dir, card, held) for s in plan.scenarios]
    scenarios = [entry for entry, _ in made]
    attempts = [attempt for _, mine in made for attempt in mine]
    critical = voice_experience.critical_ids(plan.scenarios, held["goldens"])
    rolled = voice_experience.round_of(attempts, critical)
    calls = _calls(round_dir, plan, scenarios)
    cost = money_of(
        round_dir,
        estimate,
        cap_usd,
        prices,
        extra_judge_usd=extra_judge_usd,
        not_counted=[] if judging_only is not None else _not_counted(round_dir, plan),
        judging_only=judging_only,
    )
    model = text(obj((read(round_dir / PLAN) or {}).get("tester")).get("model"))
    named = {slot: why[slot] for slot in unjudged if isinstance((why or {}).get(slot), str)}
    out = {
        "summary": _summary(calls, cost, dropped),
        "version": plan.version,
        "round": round_dir.name,
        **({"judgingOnly": list(judging_only)} if judging_only is not None else {}),
        "caller": model if model == prices.get("callerModel") else None,
        "attempts": plan.attempts,
        "calls": calls,
        "scenarios": scenarios,
        **_measures(scenarios),
        "experience": rolled,
        "critical": rolled["critical"],
        **_bars(card),
        **_spoken(plan),
        "cost": cost,
        "dropped": list(dropped),
        "unjudged": list(unjudged),
        **({"unjudgedWhy": named} if named else {}),
        "report": report,
        **({"recordings": recordings} if recordings else {}),
        "setEdited": plan.edited,
        **({"reason": reason} if reason is not None else {}),
    }
    clean = not dropped and not unjudged and reason is None
    return out, clean and bool(scenarios) and all(s["status"] == PASS for s in scenarios)


def _scenario_lines(scenario: dict) -> list[str]:
    """A scenario's line, and under one that did not pass its checked findings, then its judged
    ones under their heading. An older record may have no `judged`: its findings, both
    kinds in one list, are printed as they always were."""
    head = f"  {scenario['id']}"
    head += f" ({scenario['golden']})" if scenario.get("golden") else ""
    head += ", voice-only extra" if scenario["extra"] else ""
    status = scenario["status"]
    counted = (
        "" if status == NOT_RUN else f", {scenario['passed']} of {scenario['attempts']} passed"
    )
    only = " (on judged scores only)" if scenario.get("judgedOnly") is True else ""
    shown = [f"{head}: {status}{counted}{only}"]
    if status == PASS:
        return shown
    judged = scenario.get("judged") or []
    heading = [f"    {voice_scores.JUDGED_HEADING}:"] if judged else []
    checked = [f"    {f}" for f in scenario["findings"]]
    unverified = scenario.get("unverified") or []
    held = [f"    {UNVERIFIED_HEADING}:"] if unverified else []
    return [
        *shown,
        *checked,
        *heading,
        *(f"      {f}" for f in judged),
        *held,
        *(f"      {f}" for f in unverified),
    ]


def _experience_lines(evidence: dict) -> list[str]:
    """The round's customer experience on one line, then each critical scenario's n of m; none
    for a record made before them, or a round no call of which was measured or judged."""
    rolled = evidence.get("experience")
    if not isinstance(rolled, dict) or not rolled.get("conversations"):
        return []
    line = f"Customer experience (measured in code): {voice_experience.said(rolled)}"
    return [line, *voice_experience.critical_lines(rolled)]


def _held_back(evidence: dict) -> list[str]:
    cost = evidence["cost"]
    out = []
    if evidence["dropped"]:
        out.append(f"  dropped for the cap: {', '.join(evidence['dropped'])}")
    if evidence["unjudged"]:
        out.append(_not_judged(evidence))
    if cost.get("assumedCalls"):
        calls = _count(cost["assumedCalls"], "call")
        limit = f"{cost['callSecondsLimit']:.0f} s limit"
        out.append(f"  {calls} with no recorded length counted at the {limit}")
    return out


def _judging_only(evidence: dict) -> list[str]:
    """For a run that only judged calls an earlier run of the round left: how many it judged."""
    own = evidence.get("judgingOnly")
    if not own:
        return []
    now = len([slot for slot in own if slot not in evidence["unjudged"]])
    left = f"the {_count(len(own), 'call')} round {evidence['round']} had left unjudged"
    return [f"  judging only: {now} of {left} judged now; no call placed"]


def _not_judged(evidence: dict) -> str:
    """How many of the placed calls were judged, then the round and each call left unjudged in
    it, with why, when the record says (an older record says neither)."""
    why = evidence.get("unjudgedWhy") or {}
    named = [f"{slot} ({why[slot]})" if slot in why else slot for slot in evidence["unjudged"]]
    calls = evidence["calls"]
    judged = f"{calls['judged']} of {_count(calls['placed'], 'call')} judged"
    where = f" in round {evidence['round']}" if evidence.get("round") else ""
    return f"  {judged}; not judged{where}: {', '.join(named)}"


def recordings(
    round_dir: Path, project_folder: Path, audio: Mapping[str, str] | None = None
) -> tuple[str, int] | None:
    """Where the round's recordings are, by the path from the project folder, and how many calls
    it holds a recording of; None when there is none. The visible folder of the listenable copies
    (`audio`, voice_audio.publish) when one was made; else the round's own folder, where the
    runner saves each call's two-sided WAV (live-call-session.js,
    recordings/<slot>.live-stereo.wav). Nothing deletes either: not this tool, not voice-cleanup.
    Only names are listed; no file is read."""
    copies = [str(path) for path in (audio or {}).values() if AUDIO_PATH.fullmatch(str(path))]
    if copies:
        return PurePosixPath(copies[0]).parent.as_posix(), len(copies)
    folder = round_dir / RECORDINGS
    try:
        calls = {path.name.split(".")[0] for path in folder.iterdir() if path.is_file()}
    except OSError:
        return None
    if not calls:
        return None
    try:
        shown = folder.relative_to(project_folder).as_posix()
    except ValueError:
        shown = folder.as_posix()
    return shown, len(calls)


def _formats(evidence: dict) -> str:
    """The recordings' format as the result line says it: the copies' ("mp3", "wav", "mp3 and
    wav"), or the runner's own WAV when no copy was made."""
    copies = [p for s in evidence["scenarios"] for p in s.get("audio") or []]
    found = sorted({PurePosixPath(str(p)).suffix.lstrip(".") for p in copies}) or ["wav"]
    return " and ".join(found)


def lines(evidence: dict, status: str, recorded: int = 0, spent: str | None = None) -> list[str]:
    """The result, each scenario (under one that did not pass, its checked findings, then its
    judged ones under their heading, then its unverified ones under theirs, each with its
    conversation), what was held back, what a finding about how a call sounded is about
    (TEST_LINE, when a scenario ran), the round's customer experience and each critical
    scenario's n of m (a record that has them), the round's timing on one line, estimate, cap and
    actual on one line, then `spent` (what voice tests have cost the project so far, voice_spent)
    when given, where the report is, and where the `recorded` calls' recordings are, when the
    evidence names their folder."""
    out = [f"Voice test {status}: {evidence['summary']}", *_judging_only(evidence)]
    if evidence.get("reason"):
        out.append(f"  stopped early: {evidence['reason']}")
    if evidence.get("setEdited"):
        out.append("  the voice files were edited by hand and are played as they are")
    for scenario in evidence["scenarios"]:
        out += _scenario_lines(scenario)
    out += _held_back(evidence)
    out += [TEST_LINE] if any(s["status"] != NOT_RUN for s in evidence["scenarios"]) else []
    out += _experience_lines(evidence)
    timed = voice_timing.line(evidence.get("timing"))
    out += [timed] if timed else []
    cost = evidence["cost"]
    missing = "; not counted: " + "; ".join(cost["notCounted"]) if cost.get("notCounted") else ""
    out.append(
        f"Estimate {cost['estimateUsd']:.2f} USD, cap {cost['capUsd']:.2f} USD, actual "
        f"{cost['actualUsd']:.2f} USD ({cost['callSeconds']:.0f} s of calls, "
        f"{cost['judgeUsd']:.2f} USD judging; prices as of {cost['pricesAsOf']}{missing})"
    )
    out += [spent] if spent else []
    report = evidence.get("report")
    out.append(f"Report: {report}" if report else "No report was written.")
    if evidence.get("recordings"):
        out.append(
            f"Recordings: {evidence['recordings']} ({_count(recorded, 'call')}, "
            f"{_formats(evidence)}; kept on this machine, not deleted by voice-cleanup)"
        )
    return out
