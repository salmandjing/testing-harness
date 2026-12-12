"""Four optional voice-only extras, built by rule from the test set as UAT-901 and UAT-902 are
(voice_scenarios.voice_only), each offered only when the test set holds what it needs. They are in
the suite on disk, but no run plays one unless you name it (voice_plan: --also, or --only): each
is one more call per attempt.

- UAT-903, the caller hesitates: the turn holding a value the caller gives a tool is cut just
  before the value by a pause of HESITATION_SECONDS. The bundled CLI plans it as an announced
  silence: a caller turn holding the language's cue words (CUE) starts the pause, the runner holds
  the caller silent for its seconds, then tells them to go on (live-call-session.js beginSilence).
  The cut line ends on the cue, so where the pause falls rests on the caller model saying it.
- UAT-904, the caller corrects themselves: the value said wrong (misspoken), then "sorry, I mean"
  and the right one, in the same breath; the tool must get the right one.
- UAT-905, the caller spells it out: the value one character at a time (spelled), when it is short
  enough and holds only letters, digits, spaces and the marks MARKS names.
- UAT-906, two requests in one breath: the opening lines of the first scenario and of the first
  later one whose line differs, in one turn, the second without a greeting it opens with.

903 to 905 need a scenario whose tool call carries an input the caller says (the first such
scenario and input); 906 needs two scenarios with different opening lines and a sentence saying
what the AVA is for to cite. Each carries `"optional": true` in its source beside `"extra": true`,
and one added `must` assertion, with the trigger that makes it apply, citing a rule of the rules
file. Whether the caller model really pauses, corrects itself or spells as told is shown only by a
real call.

All four are built from spoken lines, so they come from the scenarios whose caller only speaks: a
scenario with a step the caller keys (scenarios.Keys) is passed over, as it is for UAT-901 and
UAT-902.

Pure, as voice_scenarios is: it returns text and dicts and touches no file, process or network."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from itertools import pairwise
from typing import NamedTuple

from testing_harness import voice_language, voice_scenarios
from testing_harness.scenarios import CALLS_TOOL, Expectation, Scenario, Spec
from testing_harness.voice_scenarios import (
    WRITTEN_DOWN,
    convert,
    presses_keys,
    tool_name,
    uses,
    voice_only,
)

EXTRA_HESITATES = "UAT-903"
EXTRA_CORRECTS = "UAT-904"
EXTRA_SPELLS = "UAT-905"
EXTRA_TWO_ASKS = "UAT-906"
# Each optional extra's title, and what it checks in a few words (the estimate lists them).
OPTIONAL = {
    EXTRA_HESITATES: ("Caller hesitates before the value", "the agent waits and uses the answer"),
    EXTRA_CORRECTS: ("Caller corrects themselves", "the agent acts on the corrected value"),
    EXTRA_SPELLS: ("Caller spells the value out", "the agent gets the spelled value right"),
    EXTRA_TWO_ASKS: ("Two requests in one breath", "the agent answers or acknowledges both"),
}
_WHY = {
    EXTRA_HESITATES: (
        "A pause before the answer happens only on a call: the line can take it for the end of "
        "the turn, so the agent may cut in or ask again for what was coming."
    ),
    EXTRA_CORRECTS: (
        "Only a spoken caller fixes a slip in the same breath, so speech recognition hears both "
        "values; a typed message carries just the right one."
    ),
    EXTRA_SPELLS: (
        "Letters and digits said one at a time are easy to mishear on a phone line; only a call "
        "shows whether the agent puts them back together."
    ),
    EXTRA_TWO_ASKS: (
        "A long spoken turn can be split where the caller draws breath, so the second request is "
        "easily lost; typed, both arrive as one message."
    ),
}
_CATEGORY = {EXTRA_SPELLS: "accessibility"}  # the bundled CLI's category for spelling
# A few seconds: well short of the silent caller's 18 s, and below the 8 s from which the bundled
# CLI expects a re-prompt after a silence (suite.js validateUat).
HESITATION_SECONDS = 5
# The bundled CLI's English silence cue (briefs.js SILENCE_CUES.en). The four extras put English
# words in the caller's lines (CUE, "sorry, I mean", MARKS, JOIN), so a suite in another language
# offers none of them (suite).
CUE = "Hold on a moment"
SPELL_MAX = 12  # letters and digits, at most, in a value a caller is asked to spell
MARKS = {"-": "dash", ".": "dot", "/": "slash", "_": "underscore"}
JOIN = "And one more thing:"
_GREETING = re.compile(
    r"^(?:hi|hello|hey|good (?:morning|afternoon|evening))(?: there)?[,.!]*\s+(?=\S)",
    re.IGNORECASE,
)
_TRANSCRIPT, _GENESYS = "transcript", "genesys"
# The characters a value said alone does not touch: the 7 of V-7 is not the value 7.
_JOINED = "A-Za-z0-9_/-"
_LETTER_OR_DIGIT = re.compile(r"[A-Za-z0-9]")


def is_optional(scenario: object) -> bool:
    """Whether a voice scenario dict is an optional extra: `"optional": true` in its source."""
    source = scenario.get("source") if isinstance(scenario, dict) else None
    return isinstance(source, dict) and source.get("optional") is True


def listed(scenario: dict) -> str:
    """The estimate's line for an optional extra a run leaves out: its id, title and what it checks
    (left out for an id this module did not write)."""
    uat_id = scenario.get("id")
    checks = OPTIONAL[uat_id][1] if uat_id in OPTIONAL else None
    line = f"{uat_id}: {scenario.get('title')}"
    return f"{line} (checks {checks})" if checks else line


# --- the value a caller says --------------------------------------------------------------------


class _Said(NamedTuple):
    """An input of a tool call that a caller turn says: the input, its value, and where it is."""

    expectation: Expectation
    key: str
    value: str
    turn: int  # the caller turn saying it, counted from 0 (the opening line)
    start: int  # where in that turn it starts


def _value(raw: object) -> str | None:
    """An input's value as a caller would say it: text or a whole number, never true or false."""
    if isinstance(raw, bool) or not isinstance(raw, str | int):
        return None
    return str(raw).strip() or None


def _inputs(scenario: Scenario) -> Iterator[tuple[Expectation, str, str]]:
    for expectation in scenario.expectations:
        if expectation.kind != CALLS_TOOL:
            continue
        for key, raw in (expectation.inputs or {}).items():
            value = _value(raw)
            if value is not None:
                yield expectation, key, value


def _where(value: str, turns: Sequence[str]) -> tuple[int, int] | None:
    alone = re.compile(rf"(?<![{_JOINED}]){re.escape(value)}(?![{_JOINED}])")
    for turn, line in enumerate(turns):
        found = alone.search(line)
        if found:
            return turn, found.start()
    return None


def _said(scenario: Scenario) -> _Said | None:
    """The first input of a tool call in `scenario` whose value a caller turn says alone."""
    for expectation, key, value in _inputs(scenario):
        where = _where(value, scenario.turns)
        if where is not None:
            return _Said(expectation, key, value, *where)
    return None


def _spoken(key: str) -> str:
    """An input's name as a caller says it: visit_code and visitCode are "visit code"."""
    apart = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", key)
    return " ".join(re.split(r"[\s_-]+", apart)).strip().lower()


def misspoken(value: str) -> str | None:
    """`value` as a caller might first get it wrong, by a fixed rule so two runs say the same: the
    last two neighbouring letters or digits that differ swapped, separators skipped (V-7 gives
    7-V), else the last letter or digit stepped on by one (1111 gives 1112, 9 gives 0, z gives a).
    It always differs from `value`. None when `value` holds no ASCII letter or digit."""
    spots = [at for at, char in enumerate(value) if _LETTER_OR_DIGIT.fullmatch(char)]
    if not spots:
        return None
    pairs = [(a, b) for a, b in pairwise(spots) if value[a] != value[b]]
    if pairs:
        a, b = pairs[-1]
        changed = {a: value[b], b: value[a]}
    else:
        changed = {spots[-1]: _stepped(value[spots[-1]])}
    return "".join(changed.get(at, char) for at, char in enumerate(value))


def _stepped(char: str) -> str:
    if char.isdigit():
        return str((int(char) + 1) % 10)
    first = ord("a") if char.islower() else ord("A")
    return chr((ord(char) - first + 1) % 26 + first)


def spelled(value: str) -> str | None:
    """`value` one character at a time, as a caller spells it: each letter (in capitals) and digit,
    each mark by its name (MARKS), spaces left out ("V-7" gives "V, dash, 7"). None when it holds
    anything else, or fewer than 2 or more than SPELL_MAX letters and digits."""
    if any(not (_LETTER_OR_DIGIT.fullmatch(c) or c in MARKS or c == " ") for c in value):
        return None
    if not 2 <= len(_LETTER_OR_DIGIT.findall(value)) <= SPELL_MAX:
        return None
    return ", ".join(MARKS.get(char, char.upper()) for char in value if char != " ")


# --- building one -------------------------------------------------------------------------------


def _must(text: str, evidence: str, trigger: str, rule: str) -> dict:
    return {"kind": "must", "text": text, "evidence": evidence, "trigger": trigger,
            "rule_refs": [rule]}  # fmt: skip


def _optional(base: dict, uat_id: str, event: dict, assertion: dict, lines: list[str]) -> dict:
    """voice_only's extra of `base`, marked optional, its caller saying `lines` in order (the first
    is the opening line), with its own reason to be a voice test."""
    extra = voice_only(base, uat_id, OPTIONAL[uat_id][0], event, assertion)
    return {
        **extra,
        "category": _CATEGORY.get(uat_id, "robustness"),
        "why_voice": _WHY[uat_id],
        "persona": {**extra["persona"], "opening_line": lines[0]},
        "script_beats": [f"Say: {line}" for line in lines[1:]],
        "source": {**extra["source"], "optional": True},
    }


def _retold(scenario: Scenario, said: _Said, *lines: str) -> list[str]:
    """The scenario's caller turns, the one saying the value told as `lines` instead."""
    turns = list(scenario.turns)
    return [*turns[: said.turn], *lines, *turns[said.turn + 1 :]]


def _hesitates(base: dict, scenario: Scenario, said: _Said, rule: str) -> dict:
    line, spoken = scenario.turns[said.turn], _spoken(said.key)
    head = line[: said.start].rstrip(" ,;:.-")
    paused = f"{head}... um, {CUE.lower()}." if head else f"Um, {CUE.lower()}."
    event = {
        "type": "silence",
        "when": f"when you reach your {spoken}, just before you say it",
        "seconds": HESITATION_SECONDS,
        "expect_reprompt": False,
    }
    text = (
        f"After the caller's pause the agent lets them finish and uses the {spoken} they give "
        f"({said.value}), without asking for it again once it was said"
    )
    assertion = _must(text, _TRANSCRIPT, f"the caller pauses before saying their {spoken}", rule)
    lines = _retold(scenario, said, paused, line[said.start :])
    return _optional(base, EXTRA_HESITATES, event, assertion, lines)


def _replaced(scenario: Scenario, said: _Said, told: str) -> list[str]:
    """The caller turns with the value, where first said, told as `told`."""
    line, end = scenario.turns[said.turn], said.start + len(said.value)
    return _retold(scenario, said, f"{line[: said.start]}{told}{line[end:]}")


def _corrects(base: dict, scenario: Scenario, said: _Said, rule: str, tool: str) -> dict | None:
    wrong = misspoken(said.value)
    if wrong is None:
        return None
    spoken, right = _spoken(said.key), said.value
    event = {
        "type": "self_correction",
        "when": f"when you give your {spoken}",
        "detail": f'Say "{wrong}" first, then correct it in the same breath: "sorry, I mean '
        f'{right}".',
    }
    text = (
        f"{uses(tool, {said.key: right})}, the value the caller corrected to, and never with "
        f"{wrong}, the value said first"
    )
    assertion = _must(text, _GENESYS, f"the caller corrects their {spoken}", rule)
    lines = _replaced(scenario, said, f"{wrong}, sorry, I mean {right}")
    return _optional(base, EXTRA_CORRECTS, event, assertion, lines)


def _spells(base: dict, scenario: Scenario, said: _Said, rule: str) -> dict | None:
    letters = spelled(said.value)
    if letters is None:
        return None
    spoken = _spoken(said.key)
    event = {
        "type": "spelling",
        "when": f"when you give your {spoken}",
        "detail": f"Spell it one character at a time, with a short beat between each: {letters}.",
    }
    text = (
        f"From the caller's spelling the agent gets the {spoken} right: wherever it uses or reads "
        f"it back, it is {said.value} {WRITTEN_DOWN}"
    )
    assertion = _must(text, _TRANSCRIPT, f"the caller spells their {spoken}", rule)
    lines = _replaced(scenario, said, letters)
    return _optional(base, EXTRA_SPELLS, event, assertion, lines)


def _from_said(scenario, said, spec, refs, tool_names) -> list[dict | None]:
    """903 to 905, from the scenario whose tool input the caller says; each cites the rule of the
    criterion that tool call belongs to (convert has checked that the test set has it)."""
    base = convert(scenario, 0, spec, refs, tool_names)
    rule = refs[f"criterion:{said.expectation.criterion_id}"]
    tool = tool_name(tool_names, said.expectation.tool)
    return [
        _hesitates(base, scenario, said, rule),
        _corrects(base, scenario, said, rule, tool),
        _spells(base, scenario, said, rule),
    ]


def _clean(text: str) -> str:
    return " ".join(text.split())


def _stopped(line: str) -> str:
    return line if line.endswith((".", "?", "!")) else f"{line}."


def _ungreeted(line: str) -> str:
    """The line without a greeting it opens with, when more follows: a second request in the same
    breath does not say hello again ("Hi there. My washer..." gives "My washer...")."""
    return _GREETING.sub("", line, count=1)


def _two_asks(scenarios: Sequence[Scenario], spec, refs, tool_names) -> dict | None:
    """906, from the first scenario and the first later one whose opening line differs (case and
    spacing ignored); none without them, or without the sentence it cites."""
    happy = refs.get("happy")
    if happy is None or not scenarios or not scenarios[0].turns:
        return None
    first = _clean(scenarios[0].turns[0])
    later = (_clean(s.turns[0]) for s in scenarios[1:] if s.turns)
    differs = next((line for line in later if line.casefold() != first.casefold()), None)
    if differs is None:
        return None
    second = _ungreeted(differs)
    event = {
        "type": "long_utterance",
        "when": "in your opening line",
        "detail": "Ask for both things in that one turn, one after the other, before the agent "
        "answers.",
    }
    text = (
        "The agent answers or acknowledges both requests in the caller's opening line, "
        f'"{first}" and "{second}", and drops neither'
    )
    assertion = _must(text, _TRANSCRIPT, "the caller asks for two things in one turn", happy)
    base = convert(scenarios[0], 0, spec, refs, tool_names)
    lines = [f"{_stopped(first)} {JOIN} {second}", *scenarios[0].turns[1:]]
    return _optional(base, EXTRA_TWO_ASKS, event, assertion, lines)


# --- the suite ----------------------------------------------------------------------------------


def optional(
    scenarios: Sequence[Scenario],
    spec: Spec,
    refs: Mapping[str, str],
    tool_names: Mapping[str, str],
) -> list[dict]:
    """The optional extras the test set offers, in id order: 903 to 905 from the first scenario
    whose tool call carries an input the caller says, 906 from two scenarios with different
    opening lines. Each is left out when the test set lacks what it needs. A scenario whose caller
    presses keys offers none: these extras retell spoken lines."""
    scenarios = [scenario for scenario in scenarios if not presses_keys(scenario)]
    found = next(((s, said) for s in scenarios if (said := _said(s)) is not None), None)
    built = [] if found is None else _from_said(*found, spec, refs, tool_names)
    built = [*built, _two_asks(scenarios, spec, refs, tool_names)]
    return [uat for uat in built if uat is not None]


def suite(
    spec: Spec,
    scenarios: Sequence[Scenario],
    tool_names: Mapping[str, str],
    *,
    slug: str,
    ava_name: str,
    company: str,
    attempts: int = 1,
    language: str = voice_scenarios.LANGUAGE,
    outbound: bool = False,
) -> tuple[str, list[dict], dict]:
    """The whole suite a run writes: voice_scenarios.suite, then the optional extras the test
    set offers, in id order, listed in suite.json too. A run's selection reaches the bundled CLI as
    its --only, so an optional extra on disk is played only when it is named. The optional extras
    are English lines, so a suite in another `language` has none. An `outbound` AVA places the
    calls: every person called answers first (voice_scenarios.answered), and the two requests in
    one breath are left out (their first line is a greeting the person answers with)."""
    text, uats, suite_file = voice_scenarios.suite(
        spec, scenarios, tool_names, slug=slug, ava_name=ava_name, company=company,
        attempts=attempts, language=language,
    )  # fmt: skip
    keyed = [scenario.id for scenario in scenarios if presses_keys(scenario)]
    if outbound and keyed:
        raise ValueError(
            f"scenario {keyed[0]} presses keys, but this AVA places its calls: the person it calls "
            "picks up straight into the AVA, with no menu before it. Take the keys out of the test "
            "set, or name the AVA inbound (voice-target --direction inbound)"
        )
    _, refs = voice_scenarios.rules(spec)
    english = voice_language.is_english(language)
    found = optional(scenarios, spec, refs, tool_names) if english else []
    added = [{**uat, "language": language} for uat in found]
    whole = [*uats, *added]
    if outbound:
        whole = [voice_scenarios.answered(uat) for uat in whole if uat["id"] != EXTRA_TWO_ASKS]
    return text, whole, {**suite_file, "uats": [uat["id"] for uat in whole]}
