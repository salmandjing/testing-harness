"""What the judge of an SMS conversation is told and must answer (sms_judge): the JSON schema of its
verdict and the brief sms-read writes for one conversation, which a fresh judge that never saw the
build judges from: the transcript as read back, its turns numbered, the golden test set's numbered
rules, the code checks as facts it may not overrule, the sentences to judge, what the customer was
given, the three results it gives pass or fail (RESULTS: Tools, Answer, Tone), and the exact JSON
answer with an example. A long message or tool result is cut, so a brief stays bounded.

Each fail quotes the AVA's words with the turn they are from, and the judge answers `customerOk`
(did the customer keep to its script). A verdict names the version of what judged it: prompt_sha,
a hash of the brief's constant text (judge_brief over placeholders), and sha of the rules text,
which rules_of reads back from a written brief. Pure: text out."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence

from testing_harness import sms_caller
from testing_harness.sms_checks import FAIL, PASS, Check, TextFinding, messages
from testing_harness.sms_converse import OPENER

NOT_EXERCISED = "not_exercised"
OPENED = (
    "the test tool's own opener, not a customer text. This conversation runs through a voice bot "
    "flow, where the AVA answers whatever text opens a conversation with its greeting alone, so "
    "the tool sends this first and the customer's first text is the next turn. Never judge the "
    "customer on it; the AVA's greeting is its own words."
)
RESULTS = ("tools", "answer", "tone")
RESULT_LABELS = {"tools": "Tools", "answer": "Answer", "tone": "Tone"}
# What passes each result, as the judge is told it.
RESULT_MEANS = {
    "tools": "it called the tools the task needed with the right inputs, used what they "
    "returned, and handed off when it should.",
    "answer": "it did what the customer texted for (or said clearly why not), kept to the rules, "
    "invented nothing, and asked for no personal data it did not need.",
    "tone": "friendly and clear, fitting how the customer felt, and reads like a text: short, "
    'plain words, no markdown, no voice wording ("Thanks for calling", "press 1").',
}
SHOWN_CHARS = 1200  # of a message or a tool result, in the prompt

SHA_CHARS = 12  # of a sha256, as a verdict names its prompt and rules

_TURN = {"type": ["integer", "null"], "minimum": 1}
_VERDICT = {"type": "string", "enum": [PASS, FAIL, NOT_EXERCISED]}
_JUDGED = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "why"],
    "properties": {"verdict": _VERDICT, "turn": _TURN, "quote": {"type": "string"},
                   "why": {"type": "string"}},
}  # fmt: skip
_SENTENCE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "verdict", "quote", "why"],
    "properties": {"id": {"type": "string"}, **_JUDGED["properties"]},
}
_CUSTOMER_OK = {
    "type": "object",
    "additionalProperties": False,
    "required": ["ok", "why"],
    "properties": {"ok": {"type": "boolean"}, "why": {"type": "string"}},
}
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["sentences", "results", "summary"],
    "properties": {
        "customerOk": _CUSTOMER_OK,
        "sentences": {"type": "array", "items": _SENTENCE},
        "results": {
            "type": "object",
            "additionalProperties": False,
            "required": list(RESULTS),
            "properties": {r: _JUDGED for r in RESULTS},
        },
        "summary": {"type": "string"},
    },
}


_HOW = "\n".join(
    [
        'Give each numbered sentence and each result a verdict: "pass" when the conversation',
        'shows it holds, "fail" when it shows it does not, "not_exercised" when the conversation',
        "never gave it a chance (no tool was needed, say). A fail quotes the AVA's exact words",
        "that decide it and gives the turn they are from (the Turn numbers above); never quote",
        "the customer. Each why is one plain sentence on what in the conversation earned the",
        "verdict, a pass as much as a fail: which tool it called and what it did with the result,",
        "what it told the customer, how it read.",
        "",
        "The three results:",
        "",
        *[f"- {r} passes when {RESULT_MEANS[r]}" for r in RESULTS],
        "",
        "Every fail is checked: its quote must be in what the AVA wrote at the turn you give. One",
        "that is not is sent back to you once; still not there, it is kept as unverified and",
        "never decides the result alone.",
        "",
        'The lines under "Checked by code" are facts decided by code: never contradict them. A',
        "failed check on a tool or a hand-off fails tools; any other failed check, and a failed",
        "sentence, fails answer; a text finding fails tone; whatever you answer.",
    ]
)

_CUSTOMER = "\n".join(
    [
        "Judge the customer too, in customerOk: ok is true when the customer pursued the goal its",
        "lines give, stayed in its persona, gave away no expected answer (it never told the AVA",
        "what the AVA should have said or found: a price, a time, a policy), and stopped for a",
        "true reason (done only once it had what it wanted, the AVA said clearly it could not",
        "help, ended or handed off; gave-up only after the AVA really failed it). Saying again",
        "what it wants after a reply that only greets is keeping to its script. When ok is false,",
        "the conversation is shown as the customer going off script, never blamed on the AVA:",
        "say why in one sentence.",
    ]
)


def example(count: int) -> dict:
    """A well-formed answer for `count` sentences: the shape sms-verdict takes."""
    words = "the AVA's exact words"
    sentences = [
        {"id": f"S{n}", "verdict": PASS, "turn": 1, "quote": words, "why": "one sentence"}
        for n in range(1, count + 1)
    ]
    results: dict = {r: {"verdict": PASS, "why": "one sentence"} for r in RESULTS}
    results["answer"] = {"verdict": PASS, "turn": 1, "quote": words, "why": "one sentence"}
    return {
        "customerOk": {"ok": True, "why": "one sentence"},
        "sentences": sentences,
        "results": results,
        "summary": "one or two sentences",
    }


def judge_brief(
    *,
    scenario_id: str,
    attempt: int,
    rules_text: str,
    rules_from: str,
    checks: Sequence[Check],
    findings: Sequence[TextFinding],
    sentences: Sequence[str],
    turns: Sequence[Mapping],
    ending: str,
    read_back_reason: str | None,
    answer_path: str,
    customer_lines: Sequence[str] = (),
    persona_kind: str | None = None,
) -> str:
    """The brief a judge works from for one conversation, as Markdown. `rules_from` names where
    the rules come from ("the golden test set"); `customer_lines`
    and `persona_kind` are what the customer was given to play (the plan entry's lines and
    persona). The judge writes its answer only: the session that started it runs sms-verdict, so
    a judge runs no command."""
    facts = [
        f"- Expectation {c.number} ({c.kind}, criterion {c.criterion_id}): {c.verdict}"
        + (f": {c.why}" if c.why else "")
        for c in checks
    ] + [f"- Turn {f.turn}: {f.kind}: {f.quote!r}" for f in findings]
    numbered = [f"S{n}. {s}" for n, s in enumerate(sentences, 1)]
    read = (
        "read back from the AVA's own history (its tools with their inputs and results)"
        if read_back_reason is None
        else f"as the customer saw it: its history could not be read back ({read_back_reason})"
    )
    return "\n".join(
        [
            f"# SMS test judge: {scenario_id}, attempt {attempt}",
            "",
            "You judge one SMS conversation between a customer and a company's virtual agent (the "
            f"AVA), against rules taken from {rules_from}. Judge only what the conversation shows. "
            "You never saw how the AVA was built, and you need nothing but this brief.",
            "",
            f"## The rules ({rules_from})",
            "",
            rules_text.strip(),
            "",
            "## Checked by code",
            "",
            *(facts or ["(nothing)"]),
            "",
            "## Sentences to judge",
            "",
            *(numbered or ["(none: give an empty list)"]),
            "",
            "## The customer",
            "",
            *_customer(customer_lines, persona_kind),
            "",
            f"## The conversation, {read}",
            "",
            shown(turns),
            "",
            f"How it ended: {ending or 'not said'}",
            "",
            "## How to judge",
            "",
            _HOW,
            "",
            _CUSTOMER,
            "",
            "## Your answer",
            "",
            f"Write one JSON object and nothing else to {answer_path}, in exactly this shape: "
            f"customerOk with ok and why, {_items(len(sentences))}, the three "
            "results (tools, answer, tone: a verdict and why, and a fail's turn and quote), and "
            "a summary of one or two sentences. For example:",
            "",
            "```json",
            json.dumps(example(len(sentences)), indent=1),
            "```",
            "",
            "Write that file and run no command. The session that started you checks your answer "
            "and keeps it (sms-verdict); when something in it is wrong, it sends you what to fix "
            "and you write the file again. Then answer with one line: the file you wrote.",
            "",
        ]
    )


def _customer(lines: Sequence[str], persona_kind: str | None) -> list[str]:
    given = [f"{n}. {line}" for n, line in enumerate(lines, 1)]
    out = (
        ["Its lines, to follow in spirit:", "", *given]
        if given
        else ["Its lines are not given here: judge its goal from its first text."]
    )
    if persona_kind is not None:
        said = getattr(sms_caller, "PERSONA_LINES", {}).get(persona_kind, "")
        out += ["", f"Its persona, {persona_kind}: {said}".rstrip(": ")]
    return out


def sha(text: str) -> str:
    """The first SHA_CHARS hex digits of the text's sha256: how a verdict names a version."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:SHA_CHARS]


def prompt_sha() -> str:
    """The version of the judge brief: sha of its constant text, the brief written over
    placeholders (no conversation, no rules), so it changes only when its wording does."""
    return sha(
        judge_brief(
            scenario_id="<scenario>", attempt=0, rules_text="<rules>", rules_from="<rules from>",
            checks=(), findings=(), sentences=(), turns=(), ending="<ending>",
            read_back_reason=None, answer_path="<answer>",
        )
    )  # fmt: skip


_RULES = re.compile(r"^## The rules \([^\n]*\)\n\n(.*?)\n\n## Checked by code$", re.M | re.S)


def rules_of(brief: str) -> str | None:
    """The rules text a written judge brief holds, or None when it holds none."""
    found = _RULES.search(brief)
    return found.group(1).strip() if found else None


def _items(count: int) -> str:
    if count == 0:
        return "an empty sentences list"
    if count == 1:
        return "one item in sentences, id S1, with its turn"
    return f"{count} items in sentences, ids S1 to S{count}, each once with its turn"


def shown(turns: Sequence[Mapping]) -> str:
    """Each turn: the customer's text, each AVA message, and the tools it called and got back. The
    tool's own opener (sms_play) is named as the tool's, with why it was sent."""
    lines: list[str] = []
    for number, turn in enumerate(turns, 1):
        if turn.get(OPENER) is True:
            lines += [f"Turn {number}: {OPENED}", f"Test tool: {_cut(str(turn.get('user') or ''))}"]
        else:
            lines += [f"Turn {number}", f"Customer: {_cut(str(turn.get('user') or ''))}"]
        lines += [f"AVA: {_cut(m)}" for m in messages(turn)] or ["AVA: (no answer)"]
        for call in turn.get("calls") or []:
            lines.append(f"  tool {call.get('tool')} called with {_json(call.get('input'))}")
        for result in turn.get("results") or []:
            said = _cut(_json(result.get("output")))
            lines.append(f"  tool {result.get('tool')} returned {said}")
    return "\n".join(lines) or "(no turn)"


def _cut(text: str) -> str:
    return text if len(text) <= SHOWN_CHARS else text[:SHOWN_CHARS] + " [cut]"


def _json(value: object) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return str(value)
