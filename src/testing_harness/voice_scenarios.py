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
- Two voice-only extras from the first scenario that calls a tool, a caller who goes quiet and
  one who interrupts. The CLI takes only ids of UAT- and two or three digits, so they are
  UAT-901 and UAT-902, and `"extra": true` in their source marks them. Four more, optional and
  played only when named, are voice_extras' (UAT-903 to UAT-906), built with voice_only.
- Fewer than three attempts is the CLI's preview depth, which never certifies a suite.

Pure: it returns text and dicts and touches no file, process or network; the caller writes them."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence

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

LANGUAGE = "en-US"
X_EVAL_SCHEMA = "ava-test/x_eval@1"
SPEAKING_STYLE = "natural phone speech, contractions, no script reading"
SCENARIO_BRIEF = "You are phoning the company about the request in your opening line."
# The CLI's caller brief prints this as "Your goal for this call", so it is the caller's own.
GOAL = "Get what your opening line asks for."
WHY_VOICE = (
    "The conversation as a caller would speak it: it shows what speech recognition, pauses and "
    "tone change."
)
# A spoken value reaches the tool as speech recognition wrote it ("TT 80412" for "TT-80412").
WRITTEN_DOWN = "(however the caller's words were written down)"
# The CLI's standard depth certifies at 3 attempts, 2 passing (policy.js DEPTHS). Below it the
# suite is a preview, which never certifies (round-plan.js); the suite's defaults still set each
# scenario's pass rule (suite.js effectivePolicy), so one attempt passes or fails on its own.
CERTIFYING_ATTEMPTS = 3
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


def uses(tool: str, inputs: Mapping[str, object] | None) -> str:
    """A calls_tool check: some call to `tool` carries `inputs`."""
    if not inputs:
        return f"The agent uses {tool}"
    named = " and ".join(f"{key} {value}" for key, value in inputs.items())
    return f"The agent uses {tool} with {named} {WRITTEN_DOWN}"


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


def _claim(expectation: Expectation, tool_names: Mapping[str, str]) -> tuple[str, str]:
    """The assertion's text and evidence for one expectation: what is checked."""
    kind, text, field = expectation.kind, expectation.text, expectation.field
    if kind == ESCALATES:
        made = "made after the caller has said what their script holds"
        return f"The call ends in a transfer to a person, {made}", _GENESYS
    if kind == SAYS:
        return _says(text or ""), _TRANSCRIPT
    if kind == DOES_NOT_SAY and text is not None:
        return _withholds(text), _TRANSCRIPT
    whole = _ending_claim(expectation, tool_names)
    if whole is not None:
        return whole, _GENESYS
    tool = tool_name(tool_names, expectation.tool)
    if kind == CALLS_TOOL:
        return uses(tool, expectation.inputs), _GENESYS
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
    return _more_claim(expectation, tool), _GENESYS


def _more_claim(expectation: Expectation, tool: str) -> str:
    """The assertion for a check that limits a tool's use."""
    kind, inputs = expectation.kind, expectation.inputs
    carried = uses(tool, inputs).removeprefix(f"The agent uses {tool}") if inputs else ""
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
        text, evidence = _claim(expectation, tool_names)
        claim = {"id": f"A{number}", "kind": "must", "text": text, "evidence": evidence}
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


def convert(
    scenario: Scenario,
    index: int,
    spec: Spec,
    refs: Mapping[str, str],
    tool_names: Mapping[str, str],
) -> dict:
    """One voice scenario (the bundled CLI's uats/<id>.json shape) from a scenario, the
    `index`th of the test set (0 gives UAT-01). `spec` is read through `refs`, its rule ids."""
    if not scenario.turns:
        raise ValueError(f"scenario {scenario.id!r} has no turns: a call needs a first line")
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
        "language": LANGUAGE,
        "source": {"type": "authored", "ref": scenario.id, "changes": []},
        "why_voice": WHY_VOICE,
        "persona": _persona(scenario.turns[0], index),
        "goal": GOAL,
        "scenario": SCENARIO_BRIEF,
        "script_beats": [f"Say: {turn}" for turn in scenario.turns[1:]],
        "voice_events": [],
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
    scenario: Scenario, spec: Spec, refs: Mapping[str, str], tool_names: Mapping[str, str]
) -> list[dict]:
    """The silent caller and the interrupting caller, built from a scenario that calls a tool;
    none from a scenario that calls none. The silence is checked against the happy path, whose
    rule it cites."""
    if not _calls_a_tool(scenario):
        return []
    base = convert(scenario, 0, spec, refs, tool_names)
    happy = refs.get("happy")
    if happy is None:
        raise ValueError("the test set says nothing the silent caller's re-prompt can cite")
    reprompts = {**_REPROMPTS, "rule_refs": [happy]}
    return [
        voice_only(base, EXTRA_SILENT, "Caller goes quiet", _SILENCE, reprompts),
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
) -> dict:
    return {
        "schema_version": 1,
        "ava": {
            "slug": slug,
            "name": ava_name,
            "company": company,
            "language": LANGUAGE,
            "voice_profile": "standard",
            "keyterms": [company, *sorted(set(tool_names.values()))],
        },
        "depth": "preview" if attempts < CERTIFYING_ATTEMPTS else "standard",
        "defaults": {"attempts": attempts, "success_threshold": 0.66, "max_call_seconds": 180},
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
) -> tuple[str, list[dict], dict]:
    """(rules markdown, voice scenarios in order with the extras last, the suite.json content).
    The extras come from the first scenario that calls a tool; a test set with none gets none.
    Each scenario is called `attempts` times (1 to MAX_ATTEMPTS)."""
    if isinstance(attempts, bool) or not isinstance(attempts, int):
        raise ValueError(f"attempts must be a whole number, not {attempts!r}")
    if not 1 <= attempts <= MAX_ATTEMPTS:
        raise ValueError(f"attempts must be from 1 to {MAX_ATTEMPTS}, not {attempts}")
    if len(scenarios) > _MAX_SCENARIOS:
        raise ValueError(f"{len(scenarios)} scenarios: a suite takes {_MAX_SCENARIOS} at most")
    text, refs = rules(spec)
    uats = [convert(s, index, spec, refs, tool_names) for index, s in enumerate(scenarios)]
    base = next((s for s in scenarios if _calls_a_tool(s)), None)
    if base is not None:
        uats = [*uats, *extras(base, spec, refs, tool_names)]
    ids = [uat["id"] for uat in uats]
    return text, uats, _suite_file(slug, ava_name, company, tool_names, ids, attempts)
