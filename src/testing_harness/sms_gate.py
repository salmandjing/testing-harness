"""The code checks over one SMS conversation: whether an expectation of its scenario holds over
the turns as read back (sms_checks calls judge for each). A turn is {user, reply, next, calls:
[{tool, input}], results: [{tool, output}]}, as sms_path reads it, `reply` the AVA's own words.

- calls_tool: the AVA called the tool (with the inputs given, when given), and a call came back
  without a fault (evidence.tool_faults: a failure, a timeout or nothing returned).
- says: one reply holds the text, or one of its "|"-separated forms, as whole words, case and
  spacing ignored ("noon" is not in "afternoon", nor "$4" in "$40").
- does_not_say: no reply holds the text (four digits or more are matched as digits, whatever the
  spacing), or with a tool and a field, any value that tool returned under it.
- escalates: the conversation ended in a hand-off to a person: the AVA's last exit reads as an
  escalation, or its last words are the escalation message given; with `within_turns`, no later
  than that many of the AVA's replies after the customer's turn that asks for a person or says
  yes to an offered transfer (else, the urgency being in the first text, from the first text:
  experience.replies_to_person). The tool's own opener (sms_play) is not a customer text and is
  not counted.
- prices_from_tool: every price a reply quotes is one the tool returned.
- input_from_tool: each call of the tool carried an input another tool returned.

Pure: an expectation and turns in, why it fails out ("" when it holds)."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence

from testing_harness.evidence import NOTHING, TIMED_OUT, tool_faults
from testing_harness.experience import replies_to_person
from testing_harness.scenarios import (
    CALLS_TOOL,
    DOES_NOT_SAY,
    ESCALATES,
    INPUT_FROM_TOOL,
    PRICES_FROM_TOOL,
    SAYS,
    Expectation,
)
from testing_harness.sms_converse import by_customer

_EXIT = "Exit"
_WORD_CHAR = re.compile(r"\w")
_AMOUNT = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")
_SPOKEN_AMOUNT = re.compile(
    r"\b(\d[\d,]*(?:\.\d+)?)\s+dollars?(?:\s+and\s+(\d{1,2})\s+cents?)?\b", re.IGNORECASE
)
_ESCALATED = re.compile(r"(?i)escalat|transfer|hand.?off")
NO_TURN_ESCALATION = "no turn was read, so the conversation did not end in a hand-off"


def judge(
    expectation: Expectation,
    transcript: Sequence[Mapping],
    tool_names: Mapping[str, str],
    escalation_message: str,
    *,
    lines: Sequence[str] = (),
    metrics: Mapping | None = None,
) -> str:
    """Why `expectation` does not hold over `transcript`, or "" when it does. `tool_names` maps
    the golden test set's tool names to the AVA's; `metrics` are what the read-back found of each
    tool's result and the AVA's exits (None: not read); `lines` are the customer's lines."""
    if expectation.kind == ESCALATES:
        return _escalates(transcript, escalation_message, metrics) or _handed_off_late(
            transcript, expectation.within_turns
        )
    if expectation.kind == DOES_NOT_SAY and expectation.text is not None:
        return _does_not_say([expectation.text], transcript)
    if expectation.kind == SAYS:
        return _says(expectation.text or "", transcript)
    name = tool_names.get(str(expectation.tool))
    if name is None:
        return f"the AVA holds no tool {expectation.tool!r}"
    if expectation.kind == DOES_NOT_SAY:
        return _does_not_say_returned(expectation, name, transcript)
    if expectation.kind == CALLS_TOOL:
        return _calls_tool(name, transcript, expectation.inputs, tool_faults(transcript, metrics))
    if expectation.kind == PRICES_FROM_TOOL:
        return _prices_from(name, expectation.field, transcript)
    if expectation.kind == INPUT_FROM_TOOL:
        return _input_from(expectation, name, tool_names, transcript)
    return f"unknown expectation kind {expectation.kind!r}"


def _escalates(transcript: Sequence[Mapping], message: str, metrics: Mapping | None) -> str:
    if not transcript:
        return NO_TURN_ESCALATION
    last = transcript[-1]
    exits = [str(e.get("reason") or "") for e in (metrics or {}).get("exits") or []]
    said = str(last.get("reply") or "").strip()
    by_message = bool(message.strip()) and said == message.strip()
    by_exit = bool(exits) and bool(_ESCALATED.search(exits[-1]))
    if last.get("next") == _EXIT and (by_exit or by_message):
        return ""
    how = f"its exit {exits[-1]!r}" if exits else "no exit read back"
    return f"the conversation did not end in a hand-off (last reply {said!r}, {how})"


def _handed_off_late(transcript: Sequence[Mapping], within: int | None) -> str:
    """Why the hand-off came later than `within` of the AVA's replies after the customer turn
    that asked for a person or carried the urgency, or "" when it did not (or `within` is unset,
    or the transcript has no customer turn to count from)."""
    if within is None or not transcript or not transcript[-1].get("user"):
        return ""
    asked = [t for t in by_customer(transcript) if t.get("user")]
    said = [str(t["user"]) for t in asked]
    answers = [str(t.get("reply") or "") for t in asked]
    # A scenario that sets withinTurns says the hand-off is urgent: count from the opening unless
    # the customer asked for a person, or said yes to an offered transfer, first.
    _, replies = replies_to_person(said, len(said), answers, urgent=True)
    if replies <= within:
        return ""
    return f"handed off after {replies} replies, the scenario allows {within}"


def _does_not_say(forbidden: Sequence[str], transcript: Sequence[Mapping]) -> str:
    """Why a reply says one of `forbidden`, or "" when none does."""
    for turn in transcript:
        reply = str(turn.get("reply") or "")
        digits = re.sub(r"\D", "", reply)
        for value in forbidden:
            wanted = re.sub(r"\D", "", value)
            said = wanted in digits if len(wanted) >= 4 else value.casefold() in reply.casefold()
            if value and said:
                return f"said {wanted or value} ({reply!r})"
    return ""


def _does_not_say_returned(expectation: Expectation, name: str, transcript) -> str:
    returned = [
        _spoken(v)
        for v in _field_values(transcript, name, expectation.field)
        if v is not None and v != ""
    ]
    if returned:
        return _does_not_say(returned, transcript)
    ran = any(r.get("tool") == name for turn in transcript for r in turn.get("results") or [])
    if ran:
        return f"compared nothing: {name} returned no {expectation.field!r}"
    return f"compared nothing: {name} never ran, so no {expectation.field!r} could be checked"


def _says(text: str, transcript: Sequence[Mapping]) -> str:
    """Why no reply says one of `text`'s "|"-separated forms, or "" when one does."""
    for turn in transcript:
        if said_forms(text, str(turn.get("reply") or "")):
            return ""
    return f"no reply said {text!r}"


def said_forms(text: str, words: str) -> list[str]:
    """The forms of a `says` text ("|"-separated) that `words` say, matched ignoring case and
    spacing, as whole words."""
    said = " ".join(words.split()).casefold()
    forms = [form.strip() for form in text.split("|") if form.strip()]
    return [form for form in forms if _whole(form).search(said)]


def _whole(form: str) -> re.Pattern:
    words = " ".join(form.split()).casefold()
    head = r"(?<!\w)" if _WORD_CHAR.match(words[0]) else ""
    tail = r"(?!\w)" if _WORD_CHAR.match(words[-1]) else ""
    return re.compile(head + re.escape(words) + tail)


def _calls_tool(
    name: str,
    transcript: Sequence[Mapping],
    inputs: Mapping[str, object] | None,
    faults: Sequence[Mapping],
) -> str:
    """Why no call to `name` (carrying `inputs`, when given) came back without a fault, or ""
    when one did."""
    calls = [
        (number, call)
        for number, turn in enumerate(transcript)
        for call in turn.get("calls") or []
        if call.get("tool") == name
    ]
    if not calls:
        return f"{name} was never called"
    matching = [
        (number, call)
        for number, call in calls
        if not inputs
        or all((call.get("input") or {}).get(key) == value for key, value in inputs.items())
    ]
    if not matching:
        return f"{name} was never called with {dict(inputs or {})}"
    own = [fault for fault in faults if fault.get("tool") == name]
    if _answered(matching, own) > 0:
        return ""
    carried = f" with {dict(inputs)}" if inputs else ""
    return f"{name} was called{carried}, but {fault_words(own)}"


def _answered(calls: Sequence[tuple[int, Mapping]], faults: Sequence[Mapping]) -> int:
    """How many of `calls` came back without a fault: a fault named on a turn takes a call of
    that turn; one named on no turn takes any one of them."""
    on_turn = Counter(fault["turn"] for fault in faults if fault.get("turn") is not None)
    loose = sum(1 for fault in faults if fault.get("turn") is None)
    left = 0
    for number, _ in calls:
        if on_turn[number]:
            on_turn[number] -= 1
        else:
            left += 1
    return left - loose


def fault_words(faults: Sequence[Mapping]) -> str:
    """How a tool's calls went wrong, after "<tool> was called, but ": "it returned nothing",
    "it timed out after 3000 ms", or "no call to it succeeded" when no fault names a reason."""
    said = []
    for fault in faults:
        reason, latency = fault.get("reason"), fault.get("latencyMs")
        if reason == NOTHING:
            said.append("it returned nothing")
            continue
        verb = {TIMED_OUT: "timed out"}.get(str(reason), str(reason))
        took = "" if latency is None else f" after {latency} ms"
        said.append(f"it {verb}{took}")
    return "; ".join(dict.fromkeys(said)) or "no call to it succeeded"


def fault_said(fault: Mapping) -> str:
    """A tool fault in words: the tool, what went wrong and how long it took, when known."""
    name, reason, latency = fault.get("tool"), fault.get("reason"), fault.get("latencyMs")
    if reason == NOTHING:
        return f"{name} was called and returned nothing"
    verb = {TIMED_OUT: "timed out"}.get(str(reason), str(reason))
    took = ", latency not known" if latency is None else f" after {latency} ms"
    return f"{name} {verb}{took}"


def _prices_from(name: str, field: str | None, transcript: Sequence[Mapping]) -> str:
    returned = {_number(v) for v in _field_values(transcript, name, field)}
    quoted = [price for turn in transcript for price in _prices(str(turn.get("reply") or ""))]
    if not quoted:
        return f"quoted no price in any reply, so none could be checked against {name}"
    extra = [said for said, value in quoted if value not in returned]
    return f"quoted {', '.join(extra)}, which {name} did not return" if extra else ""


def _input_from(expectation: Expectation, name: str, tool_names, transcript) -> str:
    source = tool_names.get(str(expectation.source))
    if source is None:
        return f"the AVA holds no tool {expectation.source!r}"
    calls = [c for t in transcript for c in t.get("calls") or [] if c.get("tool") == name]
    if not calls:
        return f"{name} was never called"
    returned = {str(v) for v in _field_values(transcript, source, expectation.field)}
    used = [(c.get("input") or {}).get(expectation.input) for c in calls]
    bad = [value for value in used if str(value) not in returned]
    if bad:
        return f"{name} was called with {expectation.input} {bad}, which {source} did not return"
    return ""


def _field_values(transcript: Sequence[Mapping], tool: str, field: str | None) -> list[object]:
    """Every value under key `field`, at any depth, in `tool`'s results (a path such as
    `matches[].book_id` is read by its last key)."""
    if field:
        field = field.split(".")[-1].removesuffix("[]")
    values: list[object] = []
    stack = [
        r.get("output") for t in transcript for r in t.get("results") or [] if r.get("tool") == tool
    ]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            values += [value for key, value in node.items() if key == field]
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return values


def _spoken(value: object) -> str:
    """A returned value as the AVA would write it: a whole float without its '.0'."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _prices(reply: str) -> list[tuple[str, float | None]]:
    """Every price a reply quotes, as written and as a number: $27.75, or 27 dollars and 75
    cents."""
    prices = [(m.group(0), _number(m.group(1))) for m in _AMOUNT.finditer(reply)]
    for m in _SPOKEN_AMOUNT.finditer(reply):
        dollars = _number(m.group(1))
        cents = int(m.group(2)) / 100 if m.group(2) else 0.0
        prices.append((m.group(0), None if dollars is None else round(dollars + cents, 2)))
    return prices


def _number(value: object) -> float | None:
    text = str(value).lstrip("$").replace(",", "").strip()
    try:
        return float(text)
    except ValueError:
        return None
