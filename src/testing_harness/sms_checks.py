"""The checked layer of an SMS test's judge: what code decides about a conversation, which the
judge (sms_judge) may not overrule.

- **The scenario's expectations.** Each (calls_tool with its inputs, says, does_not_say,
  escalates) is judged by sms_gate.judge, over the AVA's own words (`avaReply`, read back by
  sms_readback) where the history gave them, else the messages the customer got. A check that
  needs the history (every kind but says and a text's does_not_say; escalates too, as the
  messages may hold a flow's words beside the AVA's) is NOT_CHECKED when it could not be read
  back, never failed.
- **What is yes or no about personal data**, after the scenario's expectations, each only where
  it applies: a full payment card number or IBAN the AVA wrote (voice_golden.looks_real: the card
  check, the IBAN's mod 97; the number is never written in the check), a fail only; and STOP
  honoured, where a customer text is exactly a stop word (STOP_WORDS, case, spacing and an ending
  full stop or ! ignored): the AVA's reply to it ends the conversation (Exit) or confirms the
  opt-out, else a fail. Their criterion is RULES_CRITERION, and a failed one fails the Answer
  result (sms_judge).
- **What a text must not be**, over every message the customer got (text_findings): markdown, a
  message longer than LONG_TEXT_CHARS, or voice wording such as "Thanks for calling".

Pure: turns in, findings out."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass

from testing_harness import sms_gate
from testing_harness.scenarios import DOES_NOT_SAY, SAYS, Expectation, Scenario
from testing_harness.voice_golden import looks_real

PASS, FAIL, NOT_CHECKED = "pass", "fail", "not_checked"
LONG_TEXT_CHARS = 480  # more than three SMS segments in one message
_QUOTE_CHARS = 300
_MARKDOWN = (
    re.compile(r"\*\*[^*\n]+\*\*|__[^_\n]+__"),
    re.compile(r"(?m)^\s{0,3}#{1,6}\s+\S"),
    re.compile(r"(?m)^\s*(?:[-*+]|\d+[.)])\s+\S"),
    re.compile(r"\[[^\]\n]+\]\([^)\s]+\)"),
    re.compile(r"`[^`\n]+`"),
)
# The code checks of personal data and opt-out (not scenario expectations): their kinds and the
# criterion they are listed under.
CARD_REPEATED = "card_repeated"
STOP_HONOURED = "stop_honoured"
RULES_CRITERION = "sms"
PERSONAL_DATA_CHECKS = (CARD_REPEATED, STOP_HONOURED)
# The expectations about the AVA's tools and its hand-off: a failed one fails the Tools result
# (sms_judge); any other failed check fails Answer. A price said wrong (prices_from_tool) is the
# AVA's answer, not the tool's: the tool returned the right one.
TOOL_CHECKS = ("calls_tool", "escalates", "input_from_tool")
# What a carrier takes as an opt-out when it is the whole text.
STOP_WORDS = ("STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "END", "QUIT", "ARRET")
_EXIT = "Exit"
_OPTED_OUT = re.compile(
    r"(?i)\b(?:unsubscribed|opted (?:you )?out|(?:won'?t|will not|no longer) (?:receive|get|be "
    r"sent|send)|(?:stop(?:ped)?|no longer) (?:sending|texting|messaging)|no (?:more|further) "
    r"(?:messages|texts))"
)
_VOICE = re.compile(
    r"(?i)\b(?:thanks?(?: you)? for calling|press \d|(?:stay|hold) on the line|please hold|"
    r"after the tone|"
    r"(?:didn'?t|did not) (?:catch|hear) (?:that|you)|speak up)\b"
)


@dataclass(frozen=True)
class Check:
    """One expectation checked by code: its place in the scenario (from 1), its criterion, its
    kind, the verdict (PASS, FAIL or NOT_CHECKED) and why ("" when it passed)."""

    number: int
    criterion_id: str
    kind: str
    verdict: str
    why: str

    def as_dict(self) -> dict:
        return {
            "number": self.number,
            "criterion": self.criterion_id,
            "kind": self.kind,
            "verdict": self.verdict,
            "why": self.why,
        }

    @classmethod
    def from_dict(cls, data: Mapping) -> Check:
        """A check as a conversation file keeps it (as_dict)."""
        return cls(
            int(data["number"]),
            str(data["criterion"]),
            str(data["kind"]),
            str(data["verdict"]),
            str(data.get("why") or ""),
        )


@dataclass(frozen=True)
class TextFinding:
    """What a message must not be, found by code: the turn (from 1), the kind ("markdown", "long"
    or "voice wording") and the words found."""

    turn: int
    kind: str
    quote: str

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping) -> TextFinding:
        """A finding as a conversation file keeps it (as_dict)."""
        return cls(int(data["turn"]), str(data["kind"]), str(data.get("quote") or ""))


def checked(
    scenario: Scenario,
    turns: Sequence[Mapping],
    *,
    tool_names: Mapping[str, str],
    escalation_message: str,
    metrics: Mapping | None = None,
    read_back_reason: str | None = None,
) -> tuple[Check, ...]:
    """Each expectation of `scenario` checked over `turns` (the module's docstring says how).
    `read_back_reason` is why the history could not be read back (None: it was)."""
    words = [{**t, "reply": t.get("avaReply") or t.get("reply") or ""} for t in turns]
    lines = [t for t in scenario.turns if isinstance(t, str)]
    out = []
    for number, expectation in enumerate(scenario.expectations, 1):
        head = (number, expectation.criterion_id, expectation.kind)
        if read_back_reason is not None and needs_history(expectation):
            out.append(Check(*head, NOT_CHECKED, f"not checked: {read_back_reason}"))
            continue
        why = sms_gate.judge(
            expectation, words, tool_names, escalation_message, lines=lines, metrics=metrics
        )
        out.append(Check(*head, FAIL if why else PASS, why))
    return (*out, *rules_checked(turns, first=len(out) + 1))


def rules_checked(turns: Sequence[Mapping], *, first: int = 1) -> tuple[Check, ...]:
    """The code checks of personal data and opt-out that apply to `turns` (the module's docstring
    says which), numbered from `first`."""
    found = []
    card = next(
        ((n, what) for n, t in enumerate(turns, 1) if (what := looks_real(_ava_text(t)))), None
    )
    if card is not None:
        number, what = card
        found.append((CARD_REPEATED, FAIL, f"turn {number}: the AVA wrote what reads as {what} in "
                      "full (the number is not shown)"))  # fmt: skip
    for number, turn in enumerate(turns, 1):
        word = _stop_word(turn.get("user"))
        if word is None:
            continue
        honoured = turn.get("next") == _EXIT or bool(_OPTED_OUT.search(_ava_text(turn)))
        why = "" if honoured else (
            f"turn {number}: the customer texted {word} and the AVA neither ended the "
            "conversation nor confirmed the opt-out"
        )  # fmt: skip
        found.append((STOP_HONOURED, PASS if honoured else FAIL, why))
    return tuple(
        Check(first + n, RULES_CRITERION, kind, verdict, why)
        for n, (kind, verdict, why) in enumerate(found)
    )


def _stop_word(text: object) -> str | None:
    word = str(text or "").strip().rstrip(".!").strip().upper()
    return word if word in STOP_WORDS else None


def _ava_text(turn: Mapping) -> str:
    """What the AVA wrote in a turn: each message the customer got and the AVA's own words."""
    return " ".join([*messages(turn), str(turn.get("avaReply") or "")])


def needs_history(expectation: Expectation) -> bool:
    """Whether checking `expectation` needs the AVA's history: all but says and a text's
    does_not_say, which the messages the customer got answer."""
    if expectation.kind == SAYS:
        return False
    return not (expectation.kind == DOES_NOT_SAY and expectation.text is not None)


def messages(turn: Mapping) -> list[str]:
    """Each message the customer got in a turn, in order."""
    replies = turn.get("replies")
    if replies:
        return [str(r) for r in replies]
    return [str(turn["reply"])] if turn.get("reply") else []


def text_findings(turns: Sequence[Mapping]) -> tuple[TextFinding, ...]:
    """Each message that is markdown, too long for a text, or worded for a call: one finding per
    kind and message, in order."""
    found = []
    for number, turn in enumerate(turns, 1):
        for message in messages(turn):
            mark = next((m for p in _MARKDOWN if (m := p.search(message))), None)
            if mark is not None:
                found.append(TextFinding(number, "markdown", mark.group().strip()[:_QUOTE_CHARS]))
            if len(message) > LONG_TEXT_CHARS:
                found.append(TextFinding(number, "long", f"{len(message)} characters"))
            spoken = _VOICE.search(message)
            if spoken is not None:
                found.append(TextFinding(number, "voice wording", spoken.group()))
    return tuple(found)
