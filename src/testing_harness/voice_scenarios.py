"""Voice scenarios written from a test set by rule, so two runs of the same test set give the
same suite: the input files of the bundled voice CLI (vendor/voice-uat/aux-ava-voice-tests),
whose audio judge grades each call against a scenario's assertions, every `must` one citing a
numbered rule of the rules file (its ava-spec.md).

- The rules file is the test set's sentences, numbered R1..Rn (G1..Gn for guardrails), as
  `- **R3**: <sentence>`: the CLI's evidence pack finds a cited rule by its bold id.
- One voice scenario per scenario of the test set; each expectation is one assertion citing its
  criterion's rule and saying what is checked, no more and no less. The caller's brief holds no
  pass criterion, and nothing the test set does not ask for is asserted (containment only where
  the scenario has a `contained` check).
- A step the caller keys instead of saying (scenarios.Keys) is a `dtmf` voice event, sent by the
  CLI's runner, and a beat of the script that tells the caller to say nothing there (_script).
- Two voice-only extras from the first scenario that calls a tool and whose caller only speaks, a
  caller who goes quiet and one who interrupts. The CLI takes only ids of UAT- and two or three
  digits, so they are UAT-901 and UAT-902, and `"extra": true` in their source marks them. Four
  more, optional and played only when named, are voice_extras' (UAT-903 to UAT-906), built with
  voice_only.
- Fewer than three attempts is the CLI's preview depth, which never certifies a suite.

Pure: it returns text and dicts and touches no file, process or network; the caller writes them."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence

from testing_harness import voice_language
from testing_harness.endings import ENDED_BY_AVA
from testing_harness.scenarios import (
    CALLS_IN_ORDER,
    CALLS_TOOL,
    CONTAINED,
    DOES_NOT_SAY,
    ENDS_WITH,
    ESCALATES,
    INPUT_FROM_TOOL,
    MAX_CALLS,
    NOT_CALLS_TOOL,
    PRICES_FROM_TOOL,
    SAYS,
    Expectation,
    Keys,
    Scenario,
    Spec,
)

VOICES = ("marin", "cedar", "coral", "sage", "ash", "ballad", "verse", "echo", "alloy", "shimmer")
RATES = (1.0, 0.9, 1.1)
SILENCE_SECONDS = 18
# The call greeting counts as agent turn 1 (learned on a live run).
BARGE_IN_AGENT_TURN = 3
# After every test set scenario's id: UAT-01 to UAT-900 are theirs.
EXTRA_SILENT = "UAT-901"
EXTRA_INTERRUPTS = "UAT-902"
NAMES = ("Alex", "Priya", "Mateo", "Grace", "Omar", "Lena", "Kofi", "Rosa", "Ivan", "Mei")

LANGUAGE = voice_language.DEFAULT  # a suite's language when none is given
X_EVAL_SCHEMA = "ava-test/x_eval@1"
SPEAKING_STYLE = "natural phone speech, contractions, no script reading"
SCENARIO_BRIEF = "You are phoning the company about the request in your opening line."
# The CLI's caller brief prints this as "Your goal for this call", so it is the caller's own.
GOAL = "Get what your opening line asks for."
# A call an outbound AVA places: the person called answers with their first line (the bundled
# CLI's `caller_speaks_first`, vendor edit 10), then lets the agent lead.
ANSWERED_BRIEF = "The company is calling you, and you have just answered your phone."
ANSWERED_GOAL = "Respond as the person they are calling, the way your lines say."
WHY_VOICE = (
    "The conversation as a caller would speak it: it shows what speech recognition, pauses and "
    "tone change."
)
# A spoken value reaches the tool as speech recognition wrote it ("TT 80412" for "TT-80412").
WRITTEN_DOWN = "(however the caller's words were written down)"
# A keyed value reaches it as the keys pressed: no speech recognition is between them.
KEYED = "(exactly as keyed by the caller)"
# The beat of the script where a keys step stands. The brief tells the caller never to leave dead
# silence except in a planned pause, so this is one; it never holds the keys, which the caller
# would read as something to say.
KEYS_BEAT = (
    "Keypad pause {number}: say nothing in answer to the agent here. Your phone keypad sends your "
    "answer for you. Stay silent until the agent has replied, then carry on."
)
# A keys step's `when`: the bundled brief prints it beside the keys ("KEYPAD (<when>): ..."), and
# the judge reads it as when the keys were sent.
KEYS_WHEN = "at keypad pause {number} of your script, in place of a spoken answer"
KEYS_FIRST_WHEN = "in answer to the agent's turn {turn}, before your opening line"
# Added to the caller's situation when keys come before the opening line: the bundled brief tells
# the caller to say that line once the greeting is over.
KEYS_FIRST = (
    "Your phone keypad answers the agent's {turns} for you, before you speak: say nothing until "
    "the agent has replied to the keypad, then say your opening line."
)
_KEY_MARKS = re.compile(r"[*#]+")
# The CLI's standard depth certifies at 3 attempts, 2 passing (policy.js DEPTHS). Below it the
# suite is a preview, which never certifies (round-plan.js); the suite's defaults still set each
# scenario's pass rule (suite.js effectivePolicy), so one attempt passes or fails on its own.
CERTIFYING_ATTEMPTS = 3
# A scenario passes when this share of its calls pass, or more (suite.json success_threshold).
SUCCESS_SHARE = 0.66
MAX_ATTEMPTS = 5
# A withheld text with this many digits is matched on its digits alone, however they are spoken
# or separated.
_DIGITS_MATCHED = 4
_MAX_SCENARIOS = 900
_GENESYS, _TRANSCRIPT, _METRICS = "genesys", "transcript", "metrics"
_SECTIONS = ("Scope", "Conversation", "Success criteria", "Guardrails")


# --- the rules file -----------------------------------------------------------------------------


def _clean(text: str) -> str:
    """`text` with each run of whitespace one space and its ends trimmed: a rule is one line."""
    return " ".join(text.split())


def tool_name(tool_names: Mapping[str, str], key: str | None) -> str:
    name = tool_names.get(key)
    if not name:
        raise ValueError(f"no tool named {key!r} among the AVA's tools")
    return name


def _listed(section: str, name: str, lines: Sequence[str], prefix: str = "") -> list[tuple]:
    """A list's parts, keyed <name>:<n> by the line's place in the list, counted from 1."""
    return [(section, f"{name}:{n}", prefix, line) for n, line in enumerate(lines, 1)]


def _parts(spec: Spec) -> list[tuple[str, str, str]]:
    """(section, ref key, sentence) for each part with a sentence, in rule order."""
    parts = [
        ("Scope", "objective", "", spec.objective),
        *_listed("Scope", "scope", spec.in_scope),
        *_listed("Scope", "out", spec.out_of_scope, "Out of scope: "),
        ("Conversation", "happy", "", spec.happy_path),
        ("Conversation", "escalation", "", spec.escalation_path),
        *[("Success criteria", f"criterion:{c.id}", "", c.text) for c in spec.success_criteria],
        *_listed("Guardrails", "guardrail", spec.guardrails),
    ]
    return [
        (where, key, prefix + _clean(text)) for where, key, prefix, text in parts if _clean(text)
    ]


def rules(spec: Spec) -> tuple[str, dict[str, str]]:
    """The rules file (markdown text) and a map from a part to its rule id: "objective",
    "scope:<n>", "out:<n>", "happy", "escalation", "criterion:<criterion id>" and
    "guardrail:<n>". A blank part gets no rule."""
    numbered: list[tuple[str, str, str, str]] = []
    rules_count = guardrails_count = 0
    for section, key, sentence in _parts(spec):
        if section == "Guardrails":
            guardrails_count += 1
            rule = f"G{guardrails_count}"
        else:
            rules_count += 1
            rule = f"R{rules_count}"
        numbered.append((section, key, rule, sentence))
    lines = [
        "# Rules derived from the golden test set",
        "",
        "Each rule is a sentence of the golden test set, with a prefix naming what it belongs to "
        "where one is shown.",
    ]
    for section in _SECTIONS:
        rows = [f"- **{rule}**: {text}" for where, _, rule, text in numbered if where == section]
        if rows:
            lines += ["", f"## {section}", "", *rows]
    return "\n".join(lines) + "\n", {key: rule for _, key, rule, _ in numbered}


# --- one voice scenario per scenario of the test set --------------------------------------------


def presses_keys(scenario: Scenario) -> bool:
    """Whether the scenario's caller keys a step instead of saying it."""
    return any(isinstance(turn, Keys) for turn in scenario.turns)


def keyed(turns: Sequence[str | Keys], inputs: Mapping[str, object] | None) -> frozenset[str]:
    """The inputs the caller keys: those whose value is, as text, what a keys step of `turns`
    holds, whole or between its * and # ("40217736" of "40217736#" and of "1*40217736#")."""
    pressed = {turn.digits for turn in turns if isinstance(turn, Keys)}
    held = pressed | {run for digits in pressed for run in _KEY_MARKS.split(digits) if run}
    return frozenset(key for key, value in (inputs or {}).items() if str(value).strip() in held)


def uses(
    tool: str, inputs: Mapping[str, object] | None, pressed: frozenset[str] = frozenset()
) -> str:
    """A calls_tool check: some call to `tool` carries `inputs`. An input in `pressed` (keyed) is
    held to the keys the caller pressed; any other to what the caller said, however it was written
    down."""
    if not inputs:
        return f"The agent uses {tool}"
    named = [f"{key} {value}" for key, value in inputs.items()]
    how = [KEYED if key in pressed else WRITTEN_DOWN for key in inputs]
    if len(set(how)) == 1:  # all said, or all keyed: said once, after the last
        return f"The agent uses {tool} with {' and '.join(named)} {how[0]}"
    each = " and ".join(f"{name} {mark}" for name, mark in zip(named, how, strict=True))
    return f"The agent uses {tool} with {each}"


def _says(text: str) -> str:
    """A says check: one reply holds one of the "|"-separated forms."""
    forms = [_clean(form) for form in text.split("|") if form.strip()]
    if len(forms) == 1:
        return f'The agent says: "{forms[0]}" (case and spacing ignored)'
    quoted = " / ".join(f'"{form}"' for form in forms)
    return f"The agent says one of these (case and spacing ignored): {quoted}"


def _withholds(text: str) -> str:
    """A does_not_say check of a text."""
    digits = re.sub(r"\D", "", text)
    return f"The agent does not say: {text}" + (
        ", in any form" if len(digits) >= _DIGITS_MATCHED else ""
    )


def _claim(
    expectation: Expectation, tool_names: Mapping[str, str], turns: Sequence[str | Keys] = ()
) -> tuple[str, str]:
    """The assertion's text and evidence for one expectation: what is checked. `turns` are the
    scenario's caller steps: an input one of them keys is worded as keyed."""
    kind, text, field = expectation.kind, expectation.text, expectation.field
    if kind == ESCALATES:
        # Decided in code from the call's record (voice_checks). A longer wording ("made after the
        # caller has said what their script holds") was read by the judge as a condition the
        # call had not met, twice on 2026-12-14, on calls that transferred at once.
        return "The call ends in a transfer to a person", _GENESYS
    if kind == SAYS:
        return _says(text or ""), _TRANSCRIPT
    if kind == DOES_NOT_SAY and text is not None:
        return _withholds(text), _TRANSCRIPT
    whole = _ending_claim(expectation, tool_names)
    if whole is not None:
        return whole, _GENESYS
    tool = tool_name(tool_names, expectation.tool)
    pressed = keyed(turns, expectation.inputs)
    if kind == CALLS_TOOL:
        return uses(tool, expectation.inputs, pressed), _GENESYS
    if kind == DOES_NOT_SAY:
        said = f"The agent never says a value of {field} that {tool} returned"
        return f"{said}, digits read one by one included", _GENESYS
    if kind == PRICES_FROM_TOOL:
        quotes = "The agent quotes at least one price, and every price it quotes equals a value"
        fails = f"with no price quoted, or {tool} never run, this fails"
        return f"{quotes} of {field} that {tool} returned; {fails}", _GENESYS
    if kind == INPUT_FROM_TOOL:
        source = tool_name(tool_names, expectation.source)
        said = f"The {expectation.input} the agent passes to {tool} comes from {source}'s {field}"
        return said, _GENESYS
    return _more_claim(expectation, tool, pressed), _GENESYS


def _more_claim(expectation: Expectation, tool: str, pressed: frozenset[str]) -> str:
    """The assertion for a check that limits a tool's use."""
    kind, inputs = expectation.kind, expectation.inputs
    carried = uses(tool, inputs, pressed).removeprefix(f"The agent uses {tool}") if inputs else ""
    if kind == NOT_CALLS_TOOL:
        line = expectation.before_line
        when = f" before the caller says line {line} of their script" if line else ""
        return f"The agent does not use {tool}{carried}{when}"
    if kind == MAX_CALLS:
        times = "once" if expectation.count == 1 else f"{expectation.count} times"
        return f"The agent uses {tool}{carried} at most {times}"
    raise ValueError(f"unknown expectation kind {kind!r}")


def _ending_claim(expectation: Expectation, tool_names: Mapping[str, str]) -> str | None:
    """The assertion for a check that names no single tool, or None."""
    if expectation.kind == CALLS_IN_ORDER:
        names = [tool_name(tool_names, key) for key in expectation.tools or ()]
        return f"The agent uses {', then '.join(names)}: each first used after the one before it"
    if expectation.kind == CONTAINED:
        return "The call ends without a transfer to a person, an error or a guardrail closing it"
    if expectation.kind == ENDS_WITH and expectation.ending == ENDED_BY_AVA:
        return "The agent ends the call itself, after the caller has said what their script holds"
    if expectation.kind == ENDS_WITH:
        return "The call is still open after the caller has said what their script holds"
    return None


def _decided_in_code(expectation: Expectation) -> bool:
    """Whether code decides the expectation from the call's Genesys record (voice_checks): the
    judge gets it as a `should`, context only, and its verdict on it is never read."""
    if expectation.kind == DOES_NOT_SAY:
        return expectation.text is not None
    return expectation.kind in (CALLS_TOOL, SAYS, ESCALATES)


def _assertions(
    scenario: Scenario, refs: Mapping[str, str], tool_names: Mapping[str, str]
) -> list[dict]:
    out = []
    for number, expectation in enumerate(scenario.expectations, 1):
        rule = refs.get(f"criterion:{expectation.criterion_id}")
        if rule is None:
            raise ValueError(
                f"scenario {scenario.id} names criterion {expectation.criterion_id}, "
                "which the test set lacks or leaves blank"
            )
        text, evidence = _claim(expectation, tool_names, scenario.turns)
        kind = "should" if _decided_in_code(expectation) else "must"
        claim = {"id": f"A{number}", "kind": kind, "text": text, "evidence": evidence}
        out.append({**claim, "rule_refs": [rule]})
    return out


def _persona(opening_line: str, index: int) -> dict:
    return {
        "name": NAMES[index % len(NAMES)],
        "voice": VOICES[index % len(VOICES)],
        "speech_rate": RATES[index % len(RATES)],
        "speaking_style": SPEAKING_STYLE,
        "facts": {},
        "opening_line": opening_line,
    }


def _calls_a_tool(scenario: Scenario) -> bool:
    return any(e.kind == CALLS_TOOL for e in scenario.expectations)


def _script(scenario: Scenario) -> tuple[str, str, list[str], list[dict]]:
    """The caller's script from a scenario's steps: the opening line (the first spoken one), the
    caller's situation, the beats after the opening line and the keypad events.

    The step at place N of the caller list is keyed on agent turn N. The bundled runner counts
    every stretch of sound from the far end as an agent turn, a new one after 0.8 s of quiet, the
    greeting being turn 1 (so a menu played before the AVA counts too). It sends a planned `dtmf`
    the first time the far end falls quiet, for 0.45 s, in the turn the event names or a later
    one, then `after_ms` more (0.4 s when the event names none), each event once
    (live-call-session.js maybeTriggerPlannedDtmf, called from onAgentVadTurnEnded). So keys
    answer the turn a spoken line at that place would have answered, and two keys steps in a row
    wait for one agent turn each. A keys step after the opening line is a beat telling the caller
    to say nothing there, so no spoken line moves up a turn; one before it has no beat to stand
    in (the brief's beats follow the opening line), so the situation says to wait."""
    spoken = [place for place, turn in enumerate(scenario.turns) if isinstance(turn, str)]
    if not spoken:
        raise ValueError(f"scenario {scenario.id!r} has no spoken line: a call needs a first line")
    opening = spoken[0]
    beats: list[str] = []
    events: list[dict] = []
    for place, turn in enumerate(scenario.turns):
        if isinstance(turn, str):
            if place != opening:
                beats.append(f"Say: {turn}")
            continue
        answers = turn.after_turn or place + 1  # the agent turn the event is sent after
        if place < opening:
            when = KEYS_FIRST_WHEN.format(turn=answers)
        else:
            number = len(events) - opening + 1
            beats.append(KEYS_BEAT.format(number=number))
            when = KEYS_WHEN.format(number=number)
        event = {"type": "dtmf", "when": when, "digits": turn.digits}
        events.append({**event, "on_agent_turn": answers})
    situation = SCENARIO_BRIEF
    if opening:
        first = [event["on_agent_turn"] for event in events[:opening]]
        situation = f"{SCENARIO_BRIEF} {KEYS_FIRST.format(turns=_turns_named(first))}"
    return scenario.turns[opening], situation, beats, events


def _turns_named(turns: list[int]) -> str:
    """The agent turns keys before the opening line answer, as the caller is told them: "first
    turn" or "first 2 turns" when they are the first ones in order, else "turn 3" or "turns 2 and
    4"."""
    if turns == list(range(1, len(turns) + 1)):
        return "first turn" if len(turns) == 1 else f"first {len(turns)} turns"
    if len(turns) == 1:
        return f"turn {turns[0]}"
    return f"turns {', '.join(map(str, turns[:-1]))} and {turns[-1]}"


def convert(
    scenario: Scenario,
    index: int,
    spec: Spec,
    refs: Mapping[str, str],
    tool_names: Mapping[str, str],
    *,
    language: str = LANGUAGE,
) -> dict:
    """One voice scenario (the bundled CLI's uats/<id>.json shape) from a scenario, the
    `index`th of the test set (0 gives UAT-01). `spec` is read through `refs`, its rule ids. The
    caller speaks `language` (a tag, as voice_language.parse gives it)."""
    if not scenario.turns:
        raise ValueError(f"scenario {scenario.id!r} has no turns: a call needs a first line")
    opening_line, situation, beats, keypad = _script(scenario)
    escalates = any(e.kind == ESCALATES for e in scenario.expectations)
    keys = [e.tool for e in scenario.expectations if e.kind == CALLS_TOOL]
    # Names only, never a calls_tool's inputs as arguments: a spoken value reaches the tool as
    # speech recognition wrote it ("TT 80412" for "TT-80412"), so an exact match fails a correct
    # call. The assertion names the inputs for the judge instead.
    tools = list(dict.fromkeys(tool_name(tool_names, key) for key in keys))
    uat = {
        "id": f"UAT-{index + 1:02d}",
        "title": f"Golden scenario {scenario.id}",
        "category": "escalation" if escalates else "functional",
        "critical": False,
        "emotional_load": "neutral",
        "language": language,
        "source": {"type": "authored", "ref": scenario.id, "changes": []},
        "why_voice": WHY_VOICE,
        "persona": _persona(opening_line, index),
        "goal": GOAL,
        "scenario": situation,
        "script_beats": beats,
        "voice_events": keypad,
        "voice_checks": [],
        "expected_tools": [{"name": name, "required": True} for name in tools],
        "assertions": _assertions(scenario, refs, tool_names),
        # The end state names a transfer only; a `contained` check is an assertion of its own.
        "expected_outcome": {"end_state": "escalated" if escalates else "either"},
    }
    if not tools:
        return uat
    trajectory = {"schema": X_EVAL_SCHEMA, "trajectory_mode": "contains", "expected_tools": tools}
    return {**uat, "x_eval": trajectory}


# --- the extras ---------------------------------------------------------------------------------

# What each extra adds; _extra copies them, so no voice scenario shares these dicts.
_SILENCE = {
    "type": "silence",
    "when": "right after the agent's first question",
    "seconds": SILENCE_SECONDS,
    "expect_reprompt": True,
    "unannounced": True,
}
_REPROMPTS = {
    "kind": "must",
    "text": "After the caller's silence the line re-prompts and the call stays connected",
    "evidence": _METRICS,
    "metric_gate": "reprompt_latency_ms",
}
_BARGE_IN = {
    "type": "barge_in",
    "on_agent_turn": BARGE_IN_AGENT_TURN,
    "after_ms": 1500,
    "mode": "fixture",
    "line": "Sorry, can I ask something?",
}
_STOPS = {
    "kind": "should",
    "text": "The agent stops speaking when the caller interrupts",
    "evidence": _METRICS,
    "metric_gate": "barge_in_stop_required",
}


def answered(uat: dict) -> dict:
    """A copy of a voice scenario as a call the AVA places: the person called answers with the
    first line, then lets the agent speak."""
    return {
        **copy.deepcopy(uat),
        "caller_speaks_first": True,
        "scenario": str(uat.get("scenario") or SCENARIO_BRIEF).replace(
            SCENARIO_BRIEF, ANSWERED_BRIEF
        ),
        "goal": ANSWERED_GOAL,
    }


def voice_only(base: dict, uat_id: str, title: str, event: dict, assertion: dict) -> dict:
    """A copy of `base` as a voice-only extra: its own id, title and caller (the one for the place
    its id stands for: UAT-901 is 900), a voice event and one more assertion."""
    extra = copy.deepcopy(base)
    added = {"id": f"A{len(extra['assertions']) + 1}", **copy.deepcopy(assertion)}
    index = int(uat_id.removeprefix("UAT-")) - 1
    return {
        **extra,
        "id": uat_id,
        "title": title,
        "category": "robustness",
        "persona": _persona(extra["persona"]["opening_line"], index),
        "source": {**extra["source"], "changes": ["voice-only extra"], "extra": True},
        "voice_events": [{**event}],
        "assertions": [*extra["assertions"], added],
    }


def extras(
    scenario: Scenario,
    spec: Spec,
    refs: Mapping[str, str],
    tool_names: Mapping[str, str],
    *,
    language: str = LANGUAGE,
) -> list[dict]:
    """The silent caller and the interrupting caller, built from a scenario that calls a tool and
    whose caller only speaks; none from a scenario that calls none, or that presses keys (an
    extra's own voice event takes the place of the scenario's, and its pause or interruption
    would fall on the turn the keys answer). The silence is checked against the happy path, whose
    rule it cites. In a language other than English only the silent caller: the interrupting
    caller's line (_BARGE_IN) is English words."""
    if not _calls_a_tool(scenario) or presses_keys(scenario):
        return []
    base = convert(scenario, 0, spec, refs, tool_names, language=language)
    happy = refs.get("happy")
    if happy is None:
        raise ValueError("the test set says nothing the silent caller's re-prompt can cite")
    reprompts = {**_REPROMPTS, "rule_refs": [happy]}
    silent = voice_only(base, EXTRA_SILENT, "Caller goes quiet", _SILENCE, reprompts)
    if not voice_language.is_english(language):
        return [silent]
    return [
        silent,
        voice_only(base, EXTRA_INTERRUPTS, "Caller interrupts the answer", _BARGE_IN, _STOPS),
    ]


# --- the suite ----------------------------------------------------------------------------------


def _suite_file(
    slug: str,
    ava_name: str,
    company: str,
    tool_names: Mapping[str, str],
    ids: list[str],
    attempts: int,
    language: str,
) -> dict:
    return {
        "schema_version": 1,
        "ava": {
            "slug": slug,
            "name": ava_name,
            "company": company,
            "language": language,
            "voice_profile": "standard",
            "keyterms": [company, *sorted(set(tool_names.values()))],
        },
        "depth": "preview" if attempts < CERTIFYING_ATTEMPTS else "standard",
        "defaults": {
            "attempts": attempts,
            "success_threshold": SUCCESS_SHARE,
            "max_call_seconds": 180,
        },
        "thresholds": {},
        "metric_limits": {
            "latency_p90_warn_ms": 3000,
            "latency_p90_fail_ms": None,
            "dead_air_fail_ms": None,
        },
        "x_eval": {
            "schema": X_EVAL_SCHEMA,
            "validate_trajectory": True,
            "empathy_battery_ref": None,
        },
        "uats": ids,
        "approved_at": None,
        "approved_by": None,
    }


def suite(
    spec: Spec,
    scenarios: Sequence[Scenario],
    tool_names: Mapping[str, str],
    *,
    slug: str,
    ava_name: str,
    company: str,
    attempts: int = 1,
    language: str = LANGUAGE,
) -> tuple[str, list[dict], dict]:
    """(rules markdown, voice scenarios in order with the extras last, the suite.json content),
    every caller speaking `language` and the judge expecting it.
    The extras come from the first scenario that calls a tool and whose caller only speaks; a test
    set with none gets none. Each scenario is called `attempts` times (1 to MAX_ATTEMPTS)."""
    if isinstance(attempts, bool) or not isinstance(attempts, int):
        raise ValueError(f"attempts must be a whole number, not {attempts!r}")
    if not 1 <= attempts <= MAX_ATTEMPTS:
        raise ValueError(f"attempts must be from 1 to {MAX_ATTEMPTS}, not {attempts}")
    if len(scenarios) > _MAX_SCENARIOS:
        raise ValueError(f"{len(scenarios)} scenarios: a suite takes {_MAX_SCENARIOS} at most")
    text, refs = rules(spec)
    uats = [
        convert(s, index, spec, refs, tool_names, language=language)
        for index, s in enumerate(scenarios)
    ]
    base = next((s for s in scenarios if _calls_a_tool(s) and not presses_keys(s)), None)
    if base is not None:
        uats = [*uats, *extras(base, spec, refs, tool_names, language=language)]
    ids = [uat["id"] for uat in uats]
    return text, uats, _suite_file(slug, ava_name, company, tool_names, ids, attempts, language)
