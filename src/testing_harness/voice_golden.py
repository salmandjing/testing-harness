"""The golden test set of an AVA: what you hand in, in one JSON file, `golden/<ava>.json` in the
project folder, and the voice suite written from it by rule.

The test set says who the caller thinks they are phoning and what the AVA is for, then each
scenario with what the caller says, in order, and what must happen. A step of `caller` is a line
of text, or `{"keys": "2468"}`: at that point the caller presses those keys on the phone's keypad
(0 to 9, * and #) instead of speaking. Each thing that must happen is one of:

- a sentence, judged from the call by the model that listens to it;
- `{"tool": "<name>", "inputs": {...}}`: the AVA uses that tool (a tool the AVA holds, by the
  name its definition gives), checked against what the org recorded;
- `{"says": "<text>"}` or `{"neverSays": "<text>"}`, checked against the transcript;
- `{"transfers": true}`: the call ends in a transfer to a person; with `"withinTurns": N`, no
  later than N of the AVA's replies after the turn that asks for a person or carries the urgency.

A scenario may also set `"critical": true` (an emergency, a guardrail: a voice test says how many
of its calls passed and whether all did, and never places more calls than asked; an SMS round
plays it three times, all to pass) and `"firstReplyActs": true` (the AVA's first reply must act on
what the caller first says). Both are checked in code, never by the judge.

A key the test set does not read is refused, at every level, naming the key, where it is and the
keys read there (KEYS): a misspelt or made-up key would otherwise be dropped without a word, and
the test would hold the AVA to less than the file says.

Each is its own numbered rule, so every assertion cites the sentence it came from. The suite is
voice_extras.suite's (one caller per scenario, two voice-only extras from the first scenario that
uses a tool, the optional extras), with the judged sentences put back in their place.

A test set never holds a real payment card number or bank account number (an IBAN): the callers
are made up, and what a caller says or keys is sent to OpenAI and recorded in the org. One that
does is refused, naming where (_real_numbers).

Pure: it reads one file and returns text and dicts; the caller writes them."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from testing_harness import voice_extras, voice_scenarios
from testing_harness.scenarios import (
    CALLS_TOOL,
    DOES_NOT_SAY,
    ESCALATES,
    MAX_AFTER_TURN,
    MAX_KEYS,
    SAYS,
    Expectation,
    Keys,
    Scenario,
    Spec,
    SuccessCriterion,
    is_keys,
)
from testing_harness.voice_cli import VoiceRefused

FOLDER = "golden"
JUDGED = "judged"
MAX_SCENARIOS = 900
MAX_FILE = 2 * 1024 * 1024  # bytes: a test set is text
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")
_KINDS = {"tool": CALLS_TOOL, "says": SAYS, "neverSays": DOES_NOT_SAY, "transfers": ESCALATES}
# A run of 13 digits or more, single spaces or dashes between them allowed: where a card number
# (13 to 19 digits) can be.
_DIGIT_RUN = re.compile(r"(?<![0-9])[0-9](?:[ -]?[0-9]){12,}")
_CARD_DIGITS = range(13, 20)
# Where an IBAN starts: a country's two capital letters, then its two check digits.
_IBAN_START = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2})[0-9]{2}")
# How many characters an IBAN has, by country (the SWIFT registry's larger members).
_IBAN_LENGTH = {
    "AD": 24, "AE": 23, "AT": 20, "BE": 16, "BG": 22, "BH": 22, "BR": 29, "CH": 21, "CY": 28,
    "CZ": 24, "DE": 22, "DK": 18, "EE": 20, "EG": 29, "ES": 24, "FI": 18, "FR": 27, "GB": 22,
    "GR": 27, "HR": 21, "HU": 28, "IE": 22, "IL": 23, "IS": 26, "IT": 27, "JO": 30, "KW": 30,
    "LI": 21, "LT": 20, "LU": 20, "LV": 21, "MC": 27, "MT": 31, "NL": 18, "NO": 15, "PL": 28,
    "PT": 25, "QA": 29, "RO": 24, "SA": 24, "SE": 24, "SI": 19, "SK": 24, "TR": 26,
}  # fmt: skip
_TRANSFER = "The call ends in a transfer to a person"
# The keys read at each level of a test set, in the order a message names them.
TOP, SCENARIO, EXPECT, STEP = "top", "scenario", "expect", "step"
KEYS = {
    TOP: ("company", "about", "scenarios"),
    SCENARIO: ("id", "title", "caller", "expect", "critical", "firstReplyActs"),
    EXPECT: ("tool", "inputs", "says", "neverSays", "transfers", "withinTurns"),
    STEP: ("keys", "afterTurn"),
}
_HOLDER = {
    TOP: "the test set",
    SCENARIO: "a scenario",
    EXPECT: "an expect entry",
    STEP: "a caller step that presses keys",
}
_KEY_SHOWN = 40  # characters of an unknown key a message repeats
# What a critical scenario does, as the voice (caller) and the SMS (customer) listings say it.
CRITICAL_SAID = {
    "caller": "    critical: the result says how many of its calls passed, and whether all did",
    "customer": "    critical: an SMS round plays it three times by default, all to pass",
}


@dataclass(frozen=True)
class Expect:
    """One thing that must happen in a scenario. `kind` is JUDGED or a checked kind (_KINDS)."""

    kind: str
    text: str = ""
    tool: str = ""
    inputs: Mapping[str, object] = field(default_factory=dict)
    within_turns: int | None = None  # a transfer's: how many of the AVA's replies it may take

    def sentence(self, pressed: frozenset[str] = frozenset()) -> str:
        """The rule this expectation is, as the rules file and the listing word it. `pressed`
        names the inputs the scenario's caller keys (voice_scenarios.keyed)."""
        if self.kind == CALLS_TOOL:
            return voice_scenarios.uses(self.tool, self.inputs, pressed)
        if self.kind == SAYS:
            return f'The agent says: "{self.text}"'
        if self.kind == DOES_NOT_SAY:
            return f"The agent does not say: {self.text}"
        if self.kind == ESCALATES:
            return _TRANSFER
        return self.text


@dataclass(frozen=True)
class GoldenScenario:
    id: str
    title: str
    caller: tuple[str | Keys, ...]  # each step in order: a line said, or keys pressed
    expect: tuple[Expect, ...]
    critical: bool = False
    first_reply_acts: bool = False


@dataclass(frozen=True)
class Golden:
    """The test set: the brand the caller phones, what the AVA is for, and its scenarios."""

    company: str
    about: str
    scenarios: tuple[GoldenScenario, ...]


def path(folder: Path, ava: str) -> Path:
    """<folder>/golden/<ava>.json"""
    return Path(folder) / FOLDER / f"{ava}.json"


def fingerprint(folder: Path, ava: str) -> str | None:
    """The AVA's golden test set as it is now, as voice and SMS test records name it (`testSet`):
    the file's sha256, its first 12 characters. None when the file cannot be read."""
    try:
        held = path(folder, ava).read_bytes()
    except OSError:
        return None
    return hashlib.sha256(held).hexdigest()[:12]


def load(file: Path) -> Golden:
    """The test set in `file`. VoiceRefused when there is none; ValueError naming every problem
    when it does not validate."""
    if not file.is_file():
        raise VoiceRefused(
            f"no golden test set at {file}: voice-golden --ava <key> --from <file> checks one "
            "and keeps it"
        )
    if file.stat().st_size > MAX_FILE:
        raise ValueError(f"{file} is larger than {MAX_FILE // (1024 * 1024)} MB: not a test set")
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise ValueError(f"{file} is not readable JSON: {error}") from error
    return parse(data)


def parse(data: object) -> Golden:
    """The test set a JSON value holds; ValueError listing every problem in one pass."""
    problems: list[str] = []
    if not isinstance(data, dict):
        raise ValueError("the golden test set is one JSON object: company, about, scenarios")
    _unknown(data, TOP, "the top of the test set", problems)
    company = _text(data.get("company"), "company (who the caller thinks they phone)", problems)
    about = _text(data.get("about"), "about (one sentence: what the AVA is for)", problems)
    raw = data.get("scenarios")
    if not isinstance(raw, list) or not raw:
        problems.append("scenarios: a list with at least one scenario")
        raw = []
    if len(raw) > MAX_SCENARIOS:
        problems.append(f"scenarios: {len(raw)} is more than the {MAX_SCENARIOS} a suite takes")
    scenarios = [_scenario(item, n, problems) for n, item in enumerate(raw, 1)]
    ids = [s.id for s in scenarios if s.id]
    problems += [
        f"scenario id {i} is used twice" for i in sorted({i for i in ids if ids.count(i) > 1})
    ]
    problems += _real_numbers(scenarios)
    if problems:
        listed = "\n".join(f"  - {problem}" for problem in problems)
        raise ValueError(f"the golden test set does not validate:\n{listed}")
    return Golden(company, about, tuple(scenarios))


def _unknown(held: dict, level: str, where: str, problems: list[str]) -> None:
    """A problem for each key of `held` that `level` does not read, naming it, where it is and
    the keys read there."""
    allowed = KEYS[level]
    for key in held:
        if key in allowed:
            continue
        named = str(key) if len(str(key)) <= _KEY_SHOWN else f"{str(key)[:_KEY_SHOWN]}..."
        problems.append(
            f'{where}: unknown key "{named}": {_HOLDER[level]} holds {", ".join(allowed)}'
        )


def _text(value: object, what: str, problems: list[str]) -> str:
    if isinstance(value, str) and value.strip():
        return " ".join(value.split())
    problems.append(f"{what}: text is needed")
    return ""


def _scenario(item: object, number: int, problems: list[str]) -> GoldenScenario:
    where = f"scenario {number}"
    if not isinstance(item, dict):
        problems.append(f"{where}: an object with id, caller and expect")
        return GoldenScenario("", "", (), ())
    key = item.get("id")
    if not isinstance(key, str) or not _ID.fullmatch(key):
        problems.append(f"{where}: id is letters, digits, '.', '_' or '-', 40 at most")
        key = ""
    where = f"scenario {key or number}"
    _unknown(item, SCENARIO, where, problems)
    title = item.get("title") if isinstance(item.get("title"), str) else ""
    caller = _caller(item.get("caller"), where, problems)
    raw = item.get("expect")
    if not isinstance(raw, list) or not raw:
        problems.append(f"{where}: expect names at least one thing that must happen")
        raw = []
    found = [_expect(entry, f"{where}, expect {n}", problems) for n, entry in enumerate(raw, 1)]
    return GoldenScenario(
        key, " ".join(title.split()), caller, tuple(e for e in found if e),
        critical=_flag(item, "critical", where, problems),
        first_reply_acts=_flag(item, "firstReplyActs", where, problems),
    )  # fmt: skip


def _flag(item: dict, key: str, where: str, problems: list[str]) -> bool:
    """A scenario's yes/no field (critical, firstReplyActs): true, or left out."""
    value = item.get(key)
    if value is None or isinstance(value, bool):
        return bool(value)
    problems.append(f"{where}: {key} is true, or leave it out")
    return False


def _within_turns(entry: dict, where: str, problems: list[str]) -> int | None:
    """A transfer's withinTurns: a whole number from 1, or None when left out."""
    value = entry.get("withinTurns")
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    problems.append(f"{where}: withinTurns is a whole number from 1 (the AVA's replies)")
    return None


def _caller(said: object, where: str, problems: list[str]) -> tuple[str | Keys, ...]:
    """A scenario's caller steps: each a line said, or the keys of a {"keys": ...} step. A keys
    value that is not keypad keys is a problem naming its step, never the value."""
    steps: list[str | Keys] = []
    unread = not isinstance(said, list) or not said
    for number, step in enumerate(said if isinstance(said, list) else [], 1):
        if isinstance(step, dict):
            _unknown(step, STEP, f"{where}, caller step {number}", problems)
        if isinstance(step, str) and step.strip():
            steps.append(" ".join(step.split()))
        elif isinstance(step, dict) and "keys" in step and set(step) <= set(KEYS[STEP]):
            turn = step.get("afterTurn")
            if turn is not None and (type(turn) is not int or not 1 <= turn <= MAX_AFTER_TURN):
                problems.append(
                    f"{where}, caller step {number}: afterTurn is the number of the turn the "
                    f"keys answer, counted from 1 for the first thing the caller hears (a whole "
                    f"number, 1 to {MAX_AFTER_TURN})"
                )
            elif is_keys(step["keys"]):
                steps.append(Keys(step["keys"], turn))
            else:
                problems.append(
                    f"{where}, caller step {number}: keys is 1 to {MAX_KEYS} of the keypad's "
                    'keys, 0 to 9, * and #, as text with nothing between them ("2468#")'
                )
        else:
            unread = True
    if unread:
        problems.append(
            f"{where}: caller is what the caller says, in order: text, one line each, or "
            '{"keys": "2468"} where the caller presses keys instead'
        )
    elif steps and not any(isinstance(step, str) for step in steps):
        problems.append(f"{where}: caller needs at least one spoken line: a call opens with one")
    return tuple(steps)


def _expect(entry: object, where: str, problems: list[str]) -> Expect | None:
    if isinstance(entry, str) and entry.strip():
        return Expect(JUDGED, " ".join(entry.split()))
    if isinstance(entry, dict):
        _unknown(entry, EXPECT, where, problems)
    named = [key for key in _KINDS if isinstance(entry, dict) and key in entry]
    if len(named) != 1:
        forms = 'a sentence, or one of {"tool"}, {"says"}, {"neverSays"}, {"transfers": true}'
        problems.append(f"{where}: {forms}")
        return None
    key, value = named[0], entry[named[0]]
    if key != "transfers" and "withinTurns" in entry:
        problems.append(f"{where}: withinTurns goes with transfers only")
        return None
    if key == "transfers":
        if value is not True:
            problems.append(f"{where}: transfers is true, or leave it out")
            return None
        return Expect(ESCALATES, within_turns=_within_turns(entry, where, problems))
    if not isinstance(value, str) or not value.strip():
        problems.append(f"{where}: {key} is text")
        return None
    if key != "tool":
        return Expect(_KINDS[key], " ".join(value.split()))
    inputs = entry.get("inputs", {})
    if not isinstance(inputs, dict) or any(isinstance(v, dict | list) for v in inputs.values()):
        problems.append(f"{where}: inputs maps an input's name to one value")
        return None
    return Expect(CALLS_TOOL, tool=value.strip(), inputs=dict(inputs))


# --- no real card or account number -------------------------------------------------------------


def _luhn(digits: str) -> bool:
    """Whether a run of digits passes the check every payment card number passes."""
    total = 0
    for place, char in enumerate(reversed(digits)):
        value = int(char)
        if place % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _card(run: str) -> bool:
    """Whether a run of digits holds a card number: the whole run, or its first groups (as
    written, split at spaces and dashes), 13 to 19 digits that pass the card check and are not
    one digit repeated."""
    groups = re.split(r"[ -]", run)
    starts = {"".join(groups[:count]) for count in range(1, len(groups) + 1)}
    return any(
        len(digits) in _CARD_DIGITS and len(set(digits)) > 1 and _luhn(digits) for digits in starts
    )


def _iban(text: str, start: int, country: str) -> bool:
    """Whether an IBAN of `country` starts at `start`: its length in letters and digits, single
    spaces skipped, passing the IBAN's own check (ISO 13616, mod 97)."""
    length, taken, at = _IBAN_LENGTH[country], [], start
    while at < len(text) and len(taken) < length:
        char = text[at]
        if char.isascii() and char.isalnum():
            taken.append(char.upper())
        elif char != " " or text[at - 1] == " ":
            break
        at += 1
    if len(taken) != length:
        return False
    moved = "".join(taken[4:] + taken[:4])
    return int("".join(str(int(char, 36)) for char in moved)) % 97 == 1


def looks_real(text: str) -> str | None:
    """What `text` holds that reads as a real number: "a payment card number" (13 to 19 digits
    that pass the card check) or "a bank account number (IBAN)"; None when it holds neither. A
    made-up number that happens to pass is refused too: change a digit."""
    if any(_card(found.group()) for found in _DIGIT_RUN.finditer(text)):
        return "a payment card number"
    for found in _IBAN_START.finditer(text):
        if found.group(1) in _IBAN_LENGTH and _iban(text, found.start(), found.group(1)):
            return "a bank account number (IBAN)"
    return None


def _spoken(scenario: GoldenScenario) -> Iterator[tuple[str, str]]:
    """Every text of a scenario a call would carry, with where it is. Keys are read with a space
    for each * and #, so a card number keyed in groups reads as one."""
    for number, step in enumerate(scenario.caller, 1):
        if isinstance(step, Keys):
            yield f"caller step {number} (keys)", step.digits.replace("*", " ").replace("#", " ")
        else:
            yield f"caller line {number}", step
    for number, expect in enumerate(scenario.expect, 1):
        yield f"expect {number}", expect.text
        for key, value in expect.inputs.items():
            yield f"expect {number}, input {key}", str(value)


def _real_numbers(scenarios: Sequence[GoldenScenario]) -> list[str]:
    """A problem for each place a scenario holds what reads as a real card or account number."""
    return [
        f"scenario {scenario.id or '?'}, {where}: it holds what reads as {found}. A test set "
        "never holds a real card or account number: use a made-up one (change a digit if this "
        "one is made up)"
        for scenario in scenarios
        for where, text in _spoken(scenario)
        if (found := looks_real(text)) is not None
    ]


# --- the suite ----------------------------------------------------------------------------------


def _criterion(scenario: GoldenScenario, number: int) -> str:
    return f"{scenario.id}.{number}"


def _check_tools(golden: Golden, tools: Sequence[str]) -> None:
    """Refuse a tool the AVA does not hold: a check against it could never pass."""
    held = set(tools)
    unknown = [
        f"{scenario.id}: {expect.tool}"
        for scenario in golden.scenarios
        for expect in scenario.expect
        if expect.kind == CALLS_TOOL and expect.tool not in held
    ]
    if unknown:
        offered = ", ".join(sorted(held)) or "none"
        raise VoiceRefused(
            f"the golden test set names a tool the AVA does not hold ({'; '.join(unknown)}): "
            f"its tools are {offered}. Name one as its definition does, or make it a sentence."
        )


def _as_spec(golden: Golden) -> tuple[Spec, list[Scenario]]:
    """The sentences the rules file is numbered from (what the AVA is for, then one criterion
    for each thing that must happen) and the scenarios with their checked expectations."""
    criteria = [
        SuccessCriterion(
            id=_criterion(scenario, number),
            text=expect.sentence(voice_scenarios.keyed(scenario.caller, expect.inputs)),
        )
        for scenario in golden.scenarios
        for number, expect in enumerate(scenario.expect, 1)
    ]
    spec = Spec(happy_path=golden.about, success_criteria=criteria)
    return spec, [_gated(scenario) for scenario in golden.scenarios]


def _gated(scenario: GoldenScenario) -> Scenario:
    """The scenario with its checked expectations (a judged sentence is put back by
    _finished)."""
    checks = [
        Expectation(
            criterion_id=_criterion(scenario, number),
            kind=expect.kind,
            tool=expect.tool or None,
            inputs=dict(expect.inputs) or None,
            text=expect.text or None,
            within_turns=expect.within_turns,
        )
        for number, expect in enumerate(scenario.expect, 1)
        if expect.kind != JUDGED
    ]
    return Scenario(
        id=scenario.id, turns=scenario.caller, expectations=tuple(checks),
        first_reply_acts=scenario.first_reply_acts, critical=scenario.critical,
    )  # fmt: skip


def suite(
    golden: Golden,
    tools: Sequence[str],
    *,
    slug: str,
    ava_name: str,
    attempts: int = 1,
    language: str = voice_scenarios.LANGUAGE,
    outbound: bool = False,
) -> tuple[str, list[dict], dict]:
    """(rules markdown, voice scenarios, suite.json content) for the bundled CLI, as
    voice_extras.suite gives them. `tools` are the AVA's tools by name; every caller speaks
    `language`; an `outbound` AVA's are people it calls, who answer first."""
    _check_tools(golden, tools)
    spec, scenarios = _as_spec(golden)
    tool_names = {tool: tool for tool in tools}
    text, uats, suite_file = voice_extras.suite(
        spec, scenarios, tool_names, slug=slug, ava_name=ava_name, company=golden.company,
        attempts=attempts, language=language, outbound=outbound,
    )  # fmt: skip
    _, refs = voice_scenarios.rules(spec)
    held = {scenario.id: scenario for scenario in golden.scenarios}
    return text, [_finished(uat, held, refs) for uat in uats], suite_file


def _finished(uat: dict, held: Mapping[str, GoldenScenario], refs: Mapping[str, str]) -> dict:
    """The voice scenario with its golden scenario's judged sentences among its assertions, in the
    test set's order, and the scenario's own title. An extra's added assertion stays last. Its
    source keeps, as `checks`, each expectation code decides by the id of its assertion."""
    source = uat.get("source") if isinstance(uat.get("source"), dict) else {}
    scenario = held.get(str(source.get("ref")))
    if scenario is None:
        return uat
    checked = iter(uat["assertions"])
    merged: list[dict] = []
    decided: dict[str, dict] = {}
    for number, expect in enumerate(scenario.expect, 1):
        if expect.kind != JUDGED:
            merged.append(next(checked))
            decided[f"A{number}"] = _decided(expect)
            continue
        rule = refs[f"criterion:{_criterion(scenario, number)}"]
        claim = {"kind": "must", "text": expect.text, "evidence": "transcript"}
        merged.append({**claim, "rule_refs": [rule]})
    merged += list(checked)
    numbered = [{**claim, "id": f"A{n}"} for n, claim in enumerate(merged, 1)]
    plain = uat.get("title") == f"Golden scenario {scenario.id}"
    title = scenario.title if plain and scenario.title else uat.get("title")
    held = {**source, "checks": decided} if decided else source
    return {**uat, "title": title, "assertions": numbered, "source": held}


def _decided(expect: Expect) -> dict:
    """An expectation code decides (voice_checks), as a voice scenario's source keeps it, by the
    id of the assertion it decides: the round folder holds what each call was checked against."""
    return {
        "kind": expect.kind,
        **({"text": expect.text} if expect.text else {}),
        **({"tool": expect.tool} if expect.tool else {}),
        **({"inputs": dict(expect.inputs)} if expect.inputs else {}),
    }


def _as_checked(golden: Golden, tools: Sequence[str]) -> dict[str, list[str]]:
    """Each scenario's assertions in the words a test checks them by, in the test set's order:
    the suite's own, so what you read back is what a call is held to."""
    _, uats, _ = suite(golden, tools, slug="listing", ava_name="listing")
    own = [uat for uat in uats if not uat["source"].get("extra")]
    return {uat["source"]["ref"]: [claim["text"] for claim in uat["assertions"]] for uat in own}


def _step_line(step: str | Keys) -> str:
    """A caller step as the listing shows it: the line said, or the very keys pressed."""
    if isinstance(step, Keys):
        after = step.after_turn
        when = f" (after turn {after} of what the caller hears)" if after is not None else ""
        return f"    caller presses: {step.digits}{when}"
    return f'    caller: "{step}"'


def listing(golden: Golden, tools: Sequence[str]) -> list[str]:
    """The test set as you read it back before any call: each scenario, what the caller
    says and the keys the caller presses, in order, and each thing that must happen, worded as the
    test checks it, with how it is checked. `tools` are the AVA's tools by name."""
    count = len(golden.scenarios)
    checked = _as_checked(golden, tools)
    lines = [
        f"golden test set: {count} scenario{'' if count == 1 else 's'}",
        f"  the caller phones: {golden.company}",
        f"  the AVA is for: {golden.about}",
    ]
    for scenario in golden.scenarios:
        lines.append(f"  {scenario.id}" + (f": {scenario.title}" if scenario.title else ""))
        lines += [_step_line(step) for step in scenario.caller]
        for expect, text in zip(scenario.expect, checked[scenario.id], strict=True):
            how = "judged from the call" if expect.kind == JUDGED else "checked"
            lines.append(f"    {how}: {text}")
        lines += in_code(scenario)
    return lines


def in_code(scenario: GoldenScenario, who: str = "caller") -> list[str]:
    """What the scenario's own fields add, as the listing says it: a transfer's withinTurns, a
    first reply that must act, and a critical scenario. `who` is the caller or the customer."""
    lines = [
        f"    also checked: the transfer comes within {expect.within_turns} of the AVA's "
        f"replies, from the {who}'s ask for a person (or, with none, the {who}'s first turn)"
        for expect in scenario.expect
        if expect.kind == ESCALATES and expect.within_turns is not None
    ]
    if scenario.first_reply_acts:
        lines.append(f"    also checked: the AVA's first reply acts on what the {who} first says")
    if scenario.critical:
        lines.append(CRITICAL_SAID[who])
    return lines
