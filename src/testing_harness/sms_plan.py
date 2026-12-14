"""What an SMS round plays and what judges it. It reads the project file and the folder, never
the org.

The AVA named for the key (sms_only): its golden test set, judged against the rules it carries
(voice_scenarios.rules), each sentence it holds judged by the judge (sms_judge.sentences_of).

A round plays every scenario unless --only names its own. Each scenario is played --attempts
times, 1 to 5; without --attempts, once, and a critical scenario CRITICAL_ATTEMPTS times
(attempts_of: it passes only when all pass). A scripted round sends each scenario's caller lines
word for word, so a scenario with none is refused for it (refuse_scripted). PERSONAS are what a
played customer's brief can carry; a round gives none unless a later version assigns them
(personas)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from testing_harness import sms_caller, sms_only, voice_golden, voice_scenarios
from testing_harness.project import Project
from testing_harness.scenarios import Scenario
from testing_harness.sms_caller import Brief, brief_of
from testing_harness.sms_judge import sentences_of
from testing_harness.sms_state import SmsRefused

MAX_ATTEMPTS = voice_scenarios.MAX_ATTEMPTS
CRITICAL_ATTEMPTS = 3
PERSONAS: tuple[str, ...] = sms_caller.PERSONAS


@dataclass(frozen=True)
class Item:
    """One scenario to play: the text gate's scenario, the sentences only the judge judges, and
    what the customer is given (or the script sends)."""

    scenario: Scenario
    sentences: tuple[str, ...]
    brief: Brief


@dataclass(frozen=True)
class Plan:
    """What a run plays, and what judges it: the AVA version its bot flow reaches, the AVA's
    name, its tools by logical name, its escalation line and its rules."""

    items: tuple[Item, ...]
    attempts: int
    version: str
    agent: str
    tool_names: Mapping[str, str]
    escalation: str
    rules_text: str
    standalone: bool

    def item(self, scenario_id: str) -> Item | None:
        return next((i for i in self.items if i.scenario.id == scenario_id), None)


def attempts_of(item: Item, attempts: int | None) -> int:
    """How many times a round plays the scenario: --attempts when given, else CRITICAL_ATTEMPTS
    for a critical scenario and once for any other."""
    if attempts is not None:
        return attempts
    return CRITICAL_ATTEMPTS if item.scenario.critical else 1


def personas(count: int, *, played: bool) -> list[str | None]:
    """Each conversation's customer persona, in the plan's order: none in this version."""
    return [None] * count


def check_attempts(attempts: object) -> None:
    if isinstance(attempts, bool) or not isinstance(attempts, int):
        raise ValueError(f"--attempts is a whole number from 1 to {MAX_ATTEMPTS}, not {attempts!r}")
    if not 1 <= attempts <= MAX_ATTEMPTS:
        raise ValueError(f"--attempts is a whole number from 1 to {MAX_ATTEMPTS}, not {attempts}")


def planned(
    project: Project,
    ava: str,
    org: str,
    *,
    folder: Path,
    only: Sequence[str] | None = None,
    attempts: int = 1,
) -> Plan:
    """What a round would play (the module's docstring says what). Reads the file and the
    folder."""
    check_attempts(attempts)
    whole = _standalone(project, ava, org, folder)
    return replace(whole, items=_chosen(whole.items, only, ava), attempts=attempts)


def refuse_scripted(plan: Plan) -> None:
    """SmsRefused for a scripted round when a scenario has no caller line to send."""
    empty = [i.scenario.id for i in plan.items if not i.brief.lines]
    if empty:
        raise SmsRefused(
            f"a scripted round sends each scenario's caller lines word for word, and "
            f"{', '.join(empty)} has none: play it without --scripted, or give it lines"
        )


def _standalone(project: Project, ava: str, org: str, folder: Path) -> Plan:
    held = sms_only.required(project, ava, org).evidence
    golden = sms_only.golden(folder, ava, list(held["tools"]))
    spec, scenarios = voice_golden._as_spec(golden)
    tool_names = {tool: tool for tool in held["tools"]}
    rules_text = voice_scenarios.rules(spec)[0]
    items = tuple(
        Item(gated, sentences_of(source), brief_of(gated, goal=None, company=golden.company))
        for gated, source in zip(scenarios, golden.scenarios, strict=True)
    )
    # the escalation message the target's version holds (sms_only._evidence): a target named
    # before it was kept holds none, and its hand-offs fail their Tools check until named again
    escalation = str(held.get("escalation") or "")
    return Plan(
        items, 1, held["version"], held["agentName"], tool_names, escalation, rules_text, True
    )


def _chosen(items: tuple[Item, ...], only: Sequence[str] | None, ava: str) -> tuple[Item, ...]:
    known = {i.scenario.id: i for i in items}
    asked = list(only or [])
    unknown = [sid for sid in asked if sid not in known]
    if unknown:
        raise SmsRefused(
            f"no scenario {', '.join(unknown)} for {ava}: its scenarios are {', '.join(known)}"
        )
    if only is None:
        return items
    return tuple(known[sid] for sid in dict.fromkeys(asked))
