"""What code decides about a voice call from its Genesys record (voice_record), as an SMS test's
checked layer does (sms_checks, sms_gate): each of a scenario's expectations of the kinds a golden
test set checks (a tool with its inputs, says, neverSays, a transfer). The judge never decides
these: its verdict on them is not read, and a new suite gives them to it as `should`, context only
(voice_scenarios).

A voice scenario's assertions A1..An are its golden scenario's expectations in the test set's
order (voice_golden._finished: criterion "<id>.<n>" is assertion An), an extra's included: it
carries its golden scenario's, then its own, last. So each expectation of a checked kind decides
the assertion of its number.

- calls_tool: a call to the tool carrying each input, matched on its letters and digits alone,
  case ignored (speech recognition writes "Okafor" as "okafor" and "TT-80412" as "TT 80412"), and
  one such call came back without a fault (sms_gate).
- says: one of the AVA's replies holds the text, or one of its "|"-separated forms, as whole
  words, case and spacing ignored. The record holds the AVA's own words, its exit and transfer
  messages included.
- does_not_say: no reply holds the text (four digits or more matched as digits, however they are
  spaced: "5 1 2 3 4 5 6 7" is 51234567).
- escalates: the AVA's last exit in the record is an escalation. How soon it came (withinTurns)
  is voice_experience's.

A call whose record was not read leaves its checks to the judge: decided() returns nothing for it.
Each reason is worded from the test set and the record's codes (an exit reason, a tool fault),
never from what was said on the call, so it may be kept in a record.

Pure."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from testing_harness import sms_gate
from testing_harness.evidence import tool_faults
from testing_harness.scenarios import (
    CALLS_TOOL,
    DOES_NOT_SAY,
    ESCALATES,
    SAYS,
    Expectation,
    Scenario,
)

CHECKED_KINDS = frozenset({CALLS_TOOL, SAYS, DOES_NOT_SAY, ESCALATES})
PASS, FAIL = "pass", "fail"
_LETTERS_AND_DIGITS = re.compile(r"[\W_]+")
_ESCALATED = re.compile(r"(?i)escalat|transfer|hand.?off")


@dataclass(frozen=True)
class Decided:
    """One assertion decided in code: its id ("A3"), its expectation's kind, PASS or FAIL, and
    why it failed ("" when it passed)."""

    assertion: str
    kind: str
    verdict: str
    why: str


def checked_kind(expectation: Expectation) -> bool:
    """Whether code decides `expectation` from the record (a neverSays needs its text)."""
    if expectation.kind == DOES_NOT_SAY:
        return expectation.text is not None
    return expectation.kind in CHECKED_KINDS


def numbered(golden: Scenario) -> dict[str, Expectation]:
    """Each expectation code decides, by the id of the assertion it decides ("A<n>")."""
    out = {}
    for expectation in golden.expectations:
        number = expectation.criterion_id.rsplit(".", 1)[-1]
        if checked_kind(expectation) and number.isdigit():
            out[f"A{int(number)}"] = expectation
    return out


def golden_for(scenario: Mapping, goldens: Mapping[str, Scenario]) -> Scenario | None:
    """The golden scenario a voice scenario carries the expectations of, an extra's included."""
    source = scenario.get("source")
    ref = source.get("ref") if isinstance(source, Mapping) else None
    return goldens.get(str(ref)) if ref is not None else None


def expectations(scenario: Mapping, goldens: Mapping[str, Scenario]) -> dict[str, Expectation]:
    """Each expectation code decides for a voice scenario, by assertion id: the ones its source
    keeps (`checks`, voice_golden), else its golden scenario's (a suite written before
    2026-12-15 keeps none)."""
    source = scenario.get("source") if isinstance(scenario.get("source"), Mapping) else {}
    kept = source.get("checks")
    if isinstance(kept, Mapping) and kept:
        out = {}
        for aid, held in kept.items():
            if not isinstance(held, Mapping):
                continue
            inputs = held.get("inputs") if isinstance(held.get("inputs"), Mapping) else None
            one = Expectation(
                criterion_id=str(aid),
                kind=str(held.get("kind")),
                tool=str(held["tool"]) if held.get("tool") else None,
                inputs=dict(inputs) if inputs else None,
                text=str(held["text"]) if held.get("text") is not None else None,
            )
            if checked_kind(one):
                out[str(aid)] = one
        return out
    golden = golden_for(scenario, goldens)
    if golden is None:
        return {}
    # a suite written from an earlier test set may number its assertions otherwise: take an
    # expectation only where the assertion of its number reads as it
    texts = {
        str(a.get("id")): str(a.get("text") or "")
        for a in scenario.get("assertions") or []
        if isinstance(a, Mapping)
    }
    return {aid: e for aid, e in numbered(golden).items() if _reads_as(e, texts.get(aid, ""))}


def _reads_as(expectation: Expectation, text: str) -> bool:
    """Whether an assertion's words are those of the expectation (voice_scenarios._claim)."""
    said = text.casefold()
    if expectation.kind == ESCALATES:
        return "transfer" in said
    if expectation.kind == CALLS_TOOL:
        return f"uses {str(expectation.tool).casefold()}" in said
    if expectation.kind == SAYS:
        return said.startswith("the agent says") and all(
            f.strip().casefold() in said
            for f in str(expectation.text or "").split("|")
            if f.strip()
        )
    return (
        said.startswith("the agent does not say") and str(expectation.text or "").casefold() in said
    )


def decided(
    scenario: Mapping, expected: Mapping[str, Expectation], record: Mapping | None
) -> dict[str, Decided]:
    """Each of the scenario's assertions code decides (`expected`, expectations()) over the
    call's `record`, by id; empty when there is no record."""
    if record is None:
        return {}
    turns = [t for t in record.get("turns") or [] if isinstance(t, Mapping)]
    metrics = record.get("metrics") if isinstance(record.get("metrics"), Mapping) else {}
    written = {str(a.get("id")) for a in scenario.get("assertions") or [] if isinstance(a, Mapping)}
    out = {}
    for aid, expectation in expected.items():
        if aid not in written:
            continue
        why = _why(expectation, turns, metrics)
        out[aid] = Decided(aid, expectation.kind, FAIL if why else PASS, why)
    return out


def _why(expectation: Expectation, turns: Sequence[Mapping], metrics: Mapping) -> str:
    if expectation.kind == CALLS_TOOL:
        return _calls_tool(expectation, turns, metrics)
    if expectation.kind == SAYS:
        text = expectation.text or ""
        said = any(sms_gate.said_forms(text, _reply(t)) for t in turns)
        return "" if said else f"the AVA never said {_quoted(text)}"
    if expectation.kind == DOES_NOT_SAY:
        text = expectation.text or ""
        for number, turn in enumerate(turns, 1):
            if sms_gate._does_not_say([text], [{"reply": _reply(turn)}]):
                return f"the AVA said {_quoted(text)} in its reply {number}"
        return ""
    return _escalates(turns, metrics)


def _reply(turn: Mapping) -> str:
    return str(turn.get("reply") or "")


def _quoted(text: str) -> str:
    forms = [" ".join(f.split()) for f in text.split("|") if f.strip()]
    return " or ".join(f'"{form}"' for form in forms) or '""'


def loose(value: object) -> str:
    """A value as an input is matched: its letters and digits alone, case ignored."""
    return _LETTERS_AND_DIGITS.sub("", str(value)).casefold()


def _calls_tool(expectation: Expectation, turns: Sequence[Mapping], metrics: Mapping) -> str:
    name = str(expectation.tool)
    inputs = dict(expectation.inputs or {})
    calls = [c for t in turns for c in t.get("calls") or [] if c.get("tool") == name]
    if not calls:
        return f"{name} was never called"
    wanted = {key: loose(value) for key, value in inputs.items()}
    held = [{**t, "calls": [_loosened(c) for c in t.get("calls") or []]} for t in turns]
    loosened = dataclasses.replace(expectation, inputs=wanted or None)
    why = sms_gate.judge(loosened, held, {name: name}, "", metrics=metrics)
    if not why:
        return ""
    if why.startswith(f"{name} was never called with"):
        given = " and ".join(f"{key} {value}" for key, value in inputs.items())
        return f"{name} was called, never with {given}"
    faults = [f for f in tool_faults(held, metrics) if f.get("tool") == name]
    said = "; ".join(sms_gate.fault_said(f) for f in faults)
    return f"{name} was called, and no call came back without a fault" + (
        f" ({said})" if said else ""
    )


def _loosened(call: Mapping) -> dict:
    given = call.get("input") if isinstance(call.get("input"), Mapping) else {}
    return {**call, "input": {key: loose(value) for key, value in given.items()}}


def _escalates(turns: Sequence[Mapping], metrics: Mapping) -> str:
    exits = [str(e.get("reason") or "") for e in metrics.get("exits") or [] if e.get("reason")]
    if exits and _ESCALATED.search(exits[-1]):
        return ""
    if not turns:
        return "the record holds no turn, so the call did not end in a transfer"
    how = f"its exit was {exits[-1]}" if exits else "no exit was recorded"
    return f"the call did not end in a transfer: {how}"


def findings(scenario: Mapping, found: Mapping[str, Decided]) -> list[str]:
    """Each assertion code failed, in the words of the scenario file ("A1 must: <its text>")."""
    written = {
        str(a.get("id")): a for a in scenario.get("assertions") or [] if isinstance(a, Mapping)
    }
    return [
        f"{aid} must: {written[aid].get('text')}"
        for aid, one in found.items()
        if one.verdict == FAIL and aid in written
    ]


def left_to_judge(judge: Mapping | None, found: Mapping[str, Decided]) -> dict | None:
    """The judge's verdict without its verdicts on the assertions code decided."""
    if judge is None:
        return None
    rows = [
        row
        for row in judge.get("assertions") or []
        if not (isinstance(row, Mapping) and str(row.get("id")) in found)
    ]
    return {**judge, "assertions": rows}
