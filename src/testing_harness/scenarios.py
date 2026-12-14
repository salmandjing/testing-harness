"""What a test scenario is made of, as the voice test reads it: what the caller says or keys, in
order, the checks over the call, and the numbered sentences (rules) each check cites.

A golden test set (voice_golden) is turned into these, and voice_scenarios writes the bundled
voice CLI's files from them. Nothing here runs or judges anything: these are plain values.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

# The kinds of check an expectation can be. A golden test set uses the first four; the others
# are worded for a call by voice_scenarios when a scenario built in code carries one.
CALLS_TOOL = "calls_tool"  # the AVA uses a tool (with these inputs)
SAYS = "says"  # one reply holds the text (or one of its "|"-separated forms)
DOES_NOT_SAY = "does_not_say"  # no reply holds the text, or a value a tool returned
ESCALATES = "escalates"  # the call ends in a transfer to a person
PRICES_FROM_TOOL = "prices_from_tool"  # every price said is one a tool returned
INPUT_FROM_TOOL = "input_from_tool"  # an input passed to a tool came from another tool's result
NOT_CALLS_TOOL = "not_calls_tool"  # the AVA does not use a tool (before a caller line)
MAX_CALLS = "max_calls"  # the AVA uses a tool at most this many times
CALLS_IN_ORDER = "calls_in_order"  # the AVA uses these tools, each after the one before
CONTAINED = "contained"  # the call ends with no transfer, error or guardrail closing it
ENDS_WITH = "ends_with"  # how the call ends: by the AVA, or still open
KINDS = (
    CALLS_TOOL,
    SAYS,
    DOES_NOT_SAY,
    ESCALATES,
    PRICES_FROM_TOOL,
    INPUT_FROM_TOOL,
    NOT_CALLS_TOOL,
    MAX_CALLS,
    CALLS_IN_ORDER,
    CONTAINED,
    ENDS_WITH,
)


MAX_KEYS = 32  # the most keys one step presses (the bundled CLI sends no more in one go)
MAX_AFTER_TURN = 40  # a keys step's `afterTurn`: no call has more turns than this
_KEYS = re.compile(rf"[0-9*#]{{1,{MAX_KEYS}}}")


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def is_keys(value: object) -> bool:
    """Whether `value` is what a keys step presses: text of 1 to MAX_KEYS of the keypad's keys,
    0 to 9, * and #, with nothing between them."""
    return isinstance(value, str) and _KEYS.fullmatch(value) is not None


@dataclass(frozen=True)
class Keys:
    """A caller step that presses keys on the phone's keypad (DTMF) instead of speaking."""

    digits: str
    # The far end's turn the keys answer, counted from 1 (the first thing the caller hears),
    # when the step's place in the script is not it: a flow that greets or plays a menu before
    # the AVA speaks adds turns the script does not show. None: the step's place decides.
    after_turn: int | None = None

    def __post_init__(self) -> None:
        if not is_keys(self.digits):
            raise ValueError(f"keys is 1 to {MAX_KEYS} of the keypad's keys: 0 to 9, * and #")
        turn = self.after_turn
        if turn is not None and (type(turn) is not int or not 1 <= turn <= MAX_AFTER_TURN):
            raise ValueError(f"afterTurn is a whole number from 1 to {MAX_AFTER_TURN}")


@dataclass(frozen=True)
class Expectation:
    """One check over a call, citing the criterion it belongs to. `tool` and `source` are tool
    names; `inputs` (calls_tool) are input values a call must carry; `field` names a result
    field (prices_from_tool, input_from_tool) and `input` the call's input (input_from_tool);
    `tools` (calls_in_order), `count` (max_calls), `ending` (ends_with) and `before_line`
    (not_calls_tool) belong to the kinds named. `within_turns` (escalates) is how many of the
    AVA's replies the hand-off may take from the turn that asks for a person or carries the
    urgency."""

    criterion_id: str
    kind: str
    tool: str | None = None
    inputs: Mapping[str, object] | None = None
    field: str | None = None
    input: str | None = None
    source: str | None = None
    text: str | None = None
    tools: tuple[str, ...] | None = None
    count: int | None = None
    ending: str | None = None
    before_line: int | None = None
    within_turns: int | None = None


@dataclass(frozen=True)
class Scenario:
    """A scenario: what the caller says or keys (Keys), in order, and the expectations over the
    call. `first_reply_acts` makes the AVA's first reply acting on the first thing said a check;
    `critical` marks an emergency or a guardrail, whose attempts must all pass."""

    id: str
    turns: tuple[str | Keys, ...]
    expectations: tuple[Expectation, ...]
    first_reply_acts: bool = False
    critical: bool = False


@dataclass(frozen=True)
class SuccessCriterion:
    """One thing that must happen, as a sentence, under the id its checks cite."""

    id: str
    text: str

    def __post_init__(self) -> None:
        if not _is_text(self.id):
            raise ValueError("a criterion needs an id: its checks cite it")
        if not _is_text(self.text):
            raise ValueError(f"criterion {self.id!r} needs text: the sentence a call is held to")


@dataclass(frozen=True)
class Spec:
    """The sentences a suite's rules file is numbered from: what the AVA is for, what is in and
    out of scope, how a call should go, when it hands over to a person, each criterion and each
    guardrail. A blank part gets no rule."""

    objective: str = ""
    in_scope: list[str] = field(default_factory=list)
    out_of_scope: list[str] = field(default_factory=list)
    happy_path: str = ""
    escalation_path: str = ""
    guardrails: list[str] = field(default_factory=list)
    success_criteria: list[SuccessCriterion] = field(default_factory=list)

    def __post_init__(self) -> None:
        for name in ("objective", "happy_path", "escalation_path"):
            if getattr(self, name) is None:
                object.__setattr__(self, name, "")
        for name in ("in_scope", "out_of_scope", "guardrails"):
            held = getattr(self, name) or []
            if not isinstance(held, list) or not all(isinstance(item, str) for item in held):
                raise ValueError(f"{name} is a list of text")
            object.__setattr__(self, name, list(held))
        object.__setattr__(self, "success_criteria", list(self.success_criteria or []))
