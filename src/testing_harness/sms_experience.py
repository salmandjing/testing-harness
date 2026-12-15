"""What the customer felt in an SMS conversation: the SMS adapter of experience, from a
conversation file (sms_files) as sms-read leaves it.

- **The conversation.** Each turn's customer text and time (`at`), the AVA's words (`avaReply` as
  read back, else the messages the customer got), its reply time (`ms`), the tools it called, and
  the customer's own repeat mark (`customerRepeat`, sms-turn --repeat). A hand-off is the AVA's
  Escalation exit as read back (or a queue taking the conversation), on its last turn. How it
  ended: the customer's stop (`done`, `gave-up`, `turn-limit`), a script sent whole (`done`),
  the AVA's end, the hand-off, or a script cut short.
- **resolved** reads every code check of the conversation (the scenario's expectations and the
  checks sms_checks adds), and whether the scenario expects a hand-off (an escalates
  expectation).
- **The round's greeting** (greeting_of) is read across the round's conversations.
- **firstReplyActs as a check**, when the scenario sets `firstReplyActs` (first_reply_check):
  criterion `sms`, kind `first_reply_acts`, as sms_checks names the checks it adds.
- **The tool's opener** (sms_play, through a voice bot flow) is not the customer's: the signals
  read the customer's turns only, so the first reply is the one to the customer's first text,
  while each turn they name is still the file's (the judge's and the report's numbering). Its
  reply is the AVA's greeting, which greeting_of reads.

Pure: files' data in, dicts out."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from testing_harness import experience as x
from testing_harness.scenarios import ESCALATES, Scenario
from testing_harness.sms_caller import DONE, GAVE_UP, TURN_LIMIT_REACHED
from testing_harness.sms_checks import FAIL, NOT_CHECKED, PASS, Check, TextFinding, messages
from testing_harness.sms_converse import ENDED, HANDED_OFF, by_customer
from testing_harness.sms_play import SCRIPT_DONE

FIRST_REPLY_ACTS = "first_reply_acts"
CRITERION = "sms"
_ESCALATION_EXIT = "Escalation"
_ESCALATION_EVENT = "eventAgentEscalation"
_ENDINGS = {
    DONE: x.DONE,
    SCRIPT_DONE: x.DONE,
    GAVE_UP: x.GAVE_UP,
    TURN_LIMIT_REACHED: x.TURN_LIMIT,
    ENDED: x.AVA_ENDED,
    HANDED_OFF: x.HANDED_OFF,
}


def turns_of(data: Mapping, *, opener: bool = False) -> tuple[x.Turn, ...]:
    """The conversation's turns as experience takes them: the customer's, and with `opener` the
    tool's opener too."""
    held = data.get("turns") or []
    out = []
    for turn in held if opener else by_customer(held):
        ms = turn.get("ms")
        out.append(
            x.Turn(
                customer=str(turn.get("user") or ""),
                reply=str(turn.get("avaReply") or " ".join(messages(turn))),
                customer_at=turn.get("at"),
                reply_ms=ms if isinstance(ms, int) and not isinstance(ms, bool) else None,
                tools=tuple(str(c["tool"]) for c in turn.get("calls") or [] if c.get("tool")),
                customer_repeat=turn.get("customerRepeat") is True,
            )
        )
    return tuple(out)


def handed_off(data: Mapping) -> bool:
    """Whether the conversation was handed off: the AVA's Escalation exit as read back, or a queue
    or a person taking it."""
    back = data.get("readBack") or {}
    return (
        data.get("stopped") == HANDED_OFF
        or back.get("exitReason") == _ESCALATION_EXIT
        or _ESCALATION_EVENT in (back.get("path") or [])
    )


def ending_of(data: Mapping) -> str:
    """How the conversation ended, in experience's words."""
    if handed_off(data):
        return x.HANDED_OFF
    return _ENDINGS.get(str(data.get("stopped")), x.CUT)


def conversation_of(
    data: Mapping,
    scenario: Scenario | None,
    checks: Sequence[Check],
    findings: Sequence[TextFinding],
) -> x.Conversation:
    """The conversation file as experience takes it, with its code checks and text findings."""
    turns = turns_of(data)
    verdicts = [c.verdict for c in checks]
    passed = False if FAIL in verdicts else None if NOT_CHECKED in verdicts else True
    problems = tuple(
        f"check {c.number} ({c.kind}) failed: {c.why}" for c in checks if c.verdict == FAIL
    )
    expected = scenario is not None and any(e.kind == ESCALATES for e in scenario.expectations)
    return x.Conversation(
        channel=x.SMS,
        turns=turns,
        ending=ending_of(data),
        handoff_turn=len(turns) if turns and handed_off(data) else None,
        handoff_expected=expected,
        urgent=bool(scenario is not None and scenario.critical),
        checks_passed=passed if turns else None,
        check_problems=problems,
        ended_at=data.get("ended"),
        text_findings=tuple(f.as_dict() for f in findings),
    )


def greeting_of(conversations: Sequence[Mapping]) -> str | None:
    """The round's greeting (experience.greeting_of) from its conversation files: each one's first
    reply, the opener's when the tool sent one (the AVA's greeting)."""
    held = [
        (str(d.get("scenarioId")), x.Conversation(x.SMS, turns_of(d, opener=True), x.CUT))
        for d in conversations
    ]
    return x.greeting_of(held)


def experience_of(
    data: Mapping,
    scenario: Scenario | None,
    checks: Sequence[Check],
    findings: Sequence[TextFinding],
    greeting: str | None,
) -> dict:
    """The conversation's signals, as its file keeps them (`experience`), each turn they name
    numbered as the file numbers it."""
    made = x.signals(conversation_of(data, scenario, checks, findings), greeting=greeting)
    held = data.get("turns") or []
    return _numbered_on_file(made, len(held) - len(by_customer(held)))


def _numbered_on_file(made: dict, by: int) -> dict:
    """`made` with each evidence turn moved on by `by`, the opener turns turns_of leaves out;
    fitsText's turns are the text findings', already numbered on the file."""
    if not by:
        return made
    return {
        key: signal
        if key == "fitsText"
        else {**signal, "evidence": [_moved(e, by) for e in signal.get("evidence") or []]}
        for key, signal in made.items()
    }


def _moved(evidence: object, by: int) -> object:
    turn = evidence.get("turn") if isinstance(evidence, Mapping) else None
    if not isinstance(turn, int) or isinstance(turn, bool):
        return evidence
    return {**evidence, "turn": turn + by}


def first_reply_check(
    scenario: Scenario, data: Mapping, greeting: str | None, number: int
) -> Check | None:
    """The firstReplyActs check, numbered `number`, when the scenario sets firstReplyActs; None
    when it does not. Not checked when no text was taken."""
    if not scenario.first_reply_acts:
        return None
    turns = turns_of(data)
    handoff = len(turns) if turns and handed_off(data) else None
    signal = x.first_reply_acts(turns, greeting, handoff_turn=handoff)
    if signal["level"] == x.NONE:
        return Check(number, CRITERION, FIRST_REPLY_ACTS, NOT_CHECKED, "not checked: no reply")
    if signal["value"]:
        return Check(number, CRITERION, FIRST_REPLY_ACTS, PASS, "")
    why = f"the first reply did not act on the first message: {signal['evidence'][0]['why']}"
    return Check(number, CRITERION, FIRST_REPLY_ACTS, FAIL, why)


_PASSED = {"pass": True, "fail": False}


def round_of(entries: Sequence[Mapping], files: Sequence[Mapping], critical: Sequence[str]) -> dict:
    """The round's roll-up (experience.roll_up) from the record's conversation entries (their
    status) and the conversation files (their `experience`), in the same order."""
    attempts = [
        x.Attempt(
            str(entry.get("scenarioId")),
            _PASSED.get(str(entry.get("status"))),
            data.get("experience") or {},
        )
        for entry, data in zip(entries, files, strict=True)
    ]
    return x.roll_up(attempts, critical=critical, channel=x.SMS)


def critical_lines(rolled: Mapping) -> list[str]:
    """Each critical scenario's n of m and pass^k, in words."""
    word = {True: "pass", False: "fail", None: "not judged yet"}
    return [
        f"  critical {c['scenarioId']}: {c['said']} attempts passed (pass^{c['of']}: "
        f"{word[c['passK']]})"
        for c in rolled.get("critical") or []
    ]
