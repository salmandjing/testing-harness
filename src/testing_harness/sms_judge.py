"""The verdict on an SMS conversation: what is checked kept apart from what is judged.

- **Checked, by code, authoritative** (sms_checks, at sms-read): each expectation code can check
  (sms_gate); a full card number or IBAN written back and STOP honoured; and what a text must not
  be (markdown, too long, voice wording).
- **Judged, by a fresh judge, against the golden test set's numbered rules**, from the brief
  sms-read writes (sms_judge_prompt.judge_brief): each sentence expectation, and three results,
  Tools, Answer and Tone (RESULTS), each pass, fail or not_exercised with the AVA's words quoted
  at their turn for a fail; and whether the customer kept to its script (customerOk). sms-verdict
  takes its JSON answer only when it holds SCHEMA's shape (problems lists what does not), so a
  malformed answer is asked again, never guessed at.
- **A quote is checked at its turn**: in what the AVA wrote at the turn given (each message and
  its own words), spacing, case and the quote marks around it ignored, curly quotes read as
  straight, an ellipsis standing for words left out. A fail whose quote is not there is a quote
  problem (quote_problems): sms-verdict sends it back once, then keeps it `unverified`, and an
  unverified fail never decides the status alone. An answer without customerOk is held only to
  the turns it gives.
- **No answer overrules a check**: a failed check on a tool or a hand-off (TOOL_CHECKS) fails
  Tools, any other failed check and a failed sentence fail Answer, and a text finding fails Tone,
  whatever the judge answered (`forced_by` says why).

A conversation fails when a check fails or a result fails (forced, or on a quote found at its
turn); when the customer went off script (customerOk false) it is not judged, never blamed on the
AVA; an unverified fail alone leaves it not judged; else it passes when something passed and is
not judged when nothing did. One with no verdict still fails on a failed check (unjudged_status).
Pure."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from testing_harness.sms_checks import (
    FAIL,
    NOT_CHECKED,
    PASS,
    TOOL_CHECKS,
    Check,
    TextFinding,
    messages,
)
from testing_harness.sms_judge_prompt import NOT_EXERCISED, RESULTS, SCHEMA
from testing_harness.voice_golden import JUDGED, GoldenScenario

__all__ = [
    "OFF_SCRIPT",
    "RESULTS",
    "SCHEMA",
    "SmsVerdict",
    "problems",
    "quote_problems",
    "sentences_of",
    "unjudged_status",
    "verdict_of",
]

NOT_JUDGED = "not_judged"
OFF_SCRIPT = "the customer went off script"
_QUOTE_CHARS = 300
_VERDICTS = (PASS, FAIL, NOT_EXERCISED)
_TOP = ("sentences", "results", "summary")
_TOP_KEYS = ("customerOk", *_TOP)
_SENTENCE_KEYS = ("id", "verdict", "quote", "why")
_SENTENCE_ALLOWED = (*_SENTENCE_KEYS, "turn")
_RESULT_KEYS = ("verdict", "why")
_RESULT_ALLOWED = (*_RESULT_KEYS, "turn", "quote")
_CUSTOMER_KEYS = ("ok", "why")
_STRAIGHT = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})
_AROUND = "\"'`«» "
_ENDS = _AROUND + ".,;:!?…"  # set aside at the ends of a quote and of each part around "..."
_ELLIPSIS = re.compile(r"\.\.\.|…")


@dataclass(frozen=True)
class Judged:
    """One sentence judged: its id (S1 on), the sentence, the verdict (PASS, FAIL or
    NOT_EXERCISED), the AVA's words quoted and the turn they are from (None: not given), whether
    those words are there (at that turn; anywhere the AVA wrote when no turn was given), whether
    it is a fail whose quote was not found at its turn (unverified), and why."""

    id: str
    sentence: str
    verdict: str
    quote: str
    quote_found: bool
    why: str
    turn: int | None = None
    unverified: bool = False

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "sentence": self.sentence,
            "verdict": self.verdict,
            "turn": self.turn,
            "quote": self.quote,
            "quoteFound": self.quote_found,
            "unverified": self.unverified,
            "why": self.why,
        }


@dataclass(frozen=True)
class Result:
    """One of the three results (RESULTS): its verdict (PASS, FAIL or NOT_EXERCISED), failed
    whatever the judge said where code says so (`forced_by` names each reason), with the quote it
    rests on, the quote's turn, whether the quote is there, whether it is a fail of the judge's
    own whose quote was not found at its turn (unverified), and the judge's why."""

    name: str
    verdict: str
    quote: str
    why: str
    forced_by: tuple[str, ...] = ()
    turn: int | None = None
    quote_found: bool = False
    unverified: bool = False

    def as_dict(self) -> dict:
        return {
            "result": self.name,
            "verdict": self.verdict,
            "turn": self.turn,
            "quote": self.quote,
            "quoteFound": self.quote_found,
            "unverified": self.unverified,
            "why": self.why,
            "forcedBy": list(self.forced_by),
        }


@dataclass(frozen=True)
class SmsVerdict:
    """A conversation's verdict (the module's docstring says how `status` is reached), why it is
    not a plain pass or fail where that needs saying (`reason`), the judge's word on the customer
    (None: an answer from before it was asked), who judged it (the name sms-verdict was given) and
    the version of the judge (`judge`: model, promptSha, rulesSha)."""

    scenario_id: str
    status: str
    checked: tuple[Check, ...]
    text_findings: tuple[TextFinding, ...]
    judged: tuple[Judged, ...]
    results: tuple[Result, ...]
    summary: str
    judged_by: str | None
    customer_ok: Mapping | None = None
    reason: str | None = None
    judge: Mapping | None = None

    @property
    def failed_results(self) -> tuple[str, ...]:
        return tuple(r.name for r in self.results if r.verdict == FAIL)

    @property
    def unverified(self) -> tuple[str, ...]:
        """Each sentence id and result kept with a quote not found at its turn."""
        return tuple(
            [j.id for j in self.judged if j.unverified]
            + [r.name for r in self.results if r.unverified]
        )

    def as_dict(self) -> dict:
        """The verdict as JSON-ready data, keys as a conversation file keeps them."""
        return {
            "scenario": self.scenario_id,
            "status": self.status,
            "reason": self.reason,
            "customerOk": dict(self.customer_ok) if self.customer_ok is not None else None,
            "checked": [c.as_dict() for c in self.checked],
            "textFindings": [f.as_dict() for f in self.text_findings],
            "judged": [j.as_dict() for j in self.judged],
            "results": [r.as_dict() for r in self.results],
            "failedResults": list(self.failed_results),
            "unverified": list(self.unverified),
            "summary": self.summary,
            "judgedBy": self.judged_by,
            "judge": dict(self.judge) if self.judge is not None else None,
        }


def sentences_of(scenario: GoldenScenario) -> tuple[str, ...]:
    """A golden test set scenario's sentence expectations: what only the judge judges."""
    return tuple(e.text for e in scenario.expect if e.kind == JUDGED)


def unjudged_status(checks: Sequence[Check]) -> str:
    """A conversation with no verdict: failed when a check failed, else not judged."""
    return FAIL if any(c.verdict == FAIL for c in checks) else NOT_JUDGED


# --- the answer's shape ----------------------------------------------------------------------


def problems(answer: object, sentences: Sequence[str]) -> list[str]:
    """What is wrong with a judge's answer against SCHEMA and the sentences it was given (S1 to
    Sn, each judged once); an empty list when nothing is. customerOk and each turn may be left
    out (an answer from before they were asked); given, they hold their shape."""
    if not isinstance(answer, Mapping):
        return ["the answer is not a JSON object: give one object with customerOk, sentences, "
                "results and summary"]  # fmt: skip
    found = _keys(answer, _TOP, _TOP_KEYS, "the answer")
    if "summary" in answer and not isinstance(answer["summary"], str):
        found.append("summary is not a string")
    if "customerOk" in answer:
        found += _customer_problems(answer["customerOk"])
    if "sentences" in answer:
        found += _sentence_problems(answer["sentences"], len(sentences))
    if "results" in answer:
        found += _result_problems(answer["results"])
    return found


def _keys(item: Mapping, wanted: Sequence[str], allowed: Sequence[str], what: str) -> list[str]:
    missing = [k for k in wanted if k not in item]
    extra = sorted(str(k) for k in item if k not in allowed)
    return [f"{what} has no {k}" for k in missing] + [f"{what} has an extra key {k}" for k in extra]


def _customer_problems(given: object) -> list[str]:
    if not isinstance(given, Mapping):
        return ['customerOk is not an object: give {"ok": true or false, "why": "one sentence"}']
    found = _keys(given, _CUSTOMER_KEYS, _CUSTOMER_KEYS, "customerOk")
    if "ok" in given and not isinstance(given["ok"], bool):
        found.append(f"customerOk has ok {given['ok']!r}: it is true or false")
    if "why" in given and not isinstance(given["why"], str):
        found.append("customerOk: why is not a string")
    return found


def _turn_problem(item: Mapping, what: str) -> list[str]:
    turn = item.get("turn")
    if turn is None or (isinstance(turn, int) and not isinstance(turn, bool) and turn >= 1):
        return []
    return [f"{what} has turn {turn!r}: a whole number from 1 (the Turn numbers), or null"]


def _sentence_problems(items: object, count: int) -> list[str]:
    if not isinstance(items, list):
        return ["sentences is not a list"]
    wanted = [f"S{n}" for n in range(1, count + 1)]
    found, seen = [], []
    for number, item in enumerate(items, 1):
        if not isinstance(item, Mapping):
            found.append(f"sentences item {number} is not an object")
            continue
        sid = str(item.get("id"))
        what = f"sentence {sid}" if "id" in item else f"sentences item {number}"
        found += _keys(item, _SENTENCE_KEYS, _SENTENCE_ALLOWED, what)
        if "id" in item and sid not in wanted:
            known = ", ".join(wanted) or "none: give an empty list"
            found.append(f"sentence {sid} is not one asked for (the ids are {known})")
        elif sid in seen:
            found.append(f"sentence {sid} is given twice")
        seen.append(sid)
        if "verdict" in item and item["verdict"] not in _VERDICTS:
            found.append(
                f"{what} has verdict {item['verdict']!r}: it is one of {', '.join(_VERDICTS)}"
            )
        found += [f"{what}: {k} is not a string" for k in ("quote", "why")
                  if k in item and not isinstance(item[k], str)]  # fmt: skip
        found += _turn_problem(item, what)
    found += [f"{sid} has no verdict" for sid in wanted if sid not in seen]
    return found


def _result_problems(given: object) -> list[str]:
    if not isinstance(given, Mapping):
        return ["results is not an object: give tools, answer and tone"]
    found = _keys(given, RESULTS, RESULTS, "results")
    for name in RESULTS:
        if name not in given:
            continue
        item, what = given[name], f"result {name}"
        if not isinstance(item, Mapping):
            found.append(f"{what} is not an object")
            continue
        found += _keys(item, _RESULT_KEYS, _RESULT_ALLOWED, what)
        if "verdict" in item and item["verdict"] not in _VERDICTS:
            found.append(
                f"{what} has verdict {item['verdict']!r}: it is one of {', '.join(_VERDICTS)}"
            )
        found += [f"{what}: {k} is not a string" for k in ("quote", "why")
                  if k in item and not isinstance(item[k], str)]  # fmt: skip
        found += _turn_problem(item, what)
    return found


# --- the quotes at their turns ---------------------------------------------------------------


def code_failed(checks: Sequence[Check], findings: Sequence[TextFinding]) -> frozenset[str]:
    """The results code already fails, whatever the judge says (_forces): Tools on a failed tool
    or hand-off check, Answer on any other failed check, Tone on a text finding."""
    forced = _forces(checks, findings, ())
    return frozenset(name for name, why in forced.items() if why)


def quote_problems(
    answer: Mapping, turns: Sequence[Mapping], decided: frozenset[str] = frozenset()
) -> list[str]:
    """Each fail (a sentence's or a result's) in a well-formed answer whose quote is not in what
    the AVA wrote at the turn it gives, said for the judge to fix; an empty list when none. An
    answer without customerOk (from before turns were asked) is held only to the turns it gives.
    A result code already fails (`decided`, code_failed) needs no quote: its fail stands on the
    check, and a fail for something that never happened (a tool never called, no hand-off) has
    no turn to quote (13 of 24 answers were refused for that on 2026-12-14)."""
    strict = "customerOk" in answer
    found = []
    for item in answer.get("sentences") or []:
        if item.get("verdict") == FAIL:
            found += _at_turn(item, f"{item.get('id')} fails", turns, strict=strict)
    for name in RESULTS:
        item = answer["results"][name]
        if item.get("verdict") == FAIL and name not in decided:
            found += _at_turn(item, f"{name} fails", turns, strict=strict)
    return found


def _at_turn(item: Mapping, what: str, turns: Sequence[Mapping], *, strict: bool) -> list[str]:
    turn, quote = item.get("turn"), str(item.get("quote") or "")
    if turn is None:
        said = f"{what} with no turn: give the turn of the AVA's reply your quote is from"
        return [said] if strict else []
    if turn > len(turns):
        return [f"{what} on turn {turn}: the conversation has {len(turns)} turns"]
    if not _key(quote):
        return [f"{what} with no quote: quote the AVA's exact words at turn {turn} that decide it"]
    if not found_in(quote, ava_text(turns[turn - 1])):
        return [
            f"{what} on a quote that is not in what the AVA wrote at turn {turn} ({quote!r}): "
            "quote its exact words from the turn that decides it, with that turn's number"
        ]
    return []


def ava_text(turn: Mapping) -> str:
    """What the AVA wrote in one turn: each message the customer got and the AVA's own words."""
    return " ".join([*messages(turn), str(turn.get("avaReply") or "")])


def found_in(quote: str, text: str) -> bool:
    """Whether `quote` is in `text` (the module's docstring says how it is read). The punctuation
    at the ends of the quote, and of each part around "...", is set aside: a judge that shortens
    "Quel jour vous conviendrait pour cet appel?" to «Quel jour vous conviendrait?» quotes words
    the AVA said."""
    pieces = [p for p in (_key(p).strip(_ENDS) for p in _ELLIPSIS.split(_key(quote))) if p]
    if not pieces:
        return False
    said, at = _key(text), 0
    for piece in pieces:
        at = said.find(piece, at)
        if at < 0:
            return False
        at += len(piece)
    return True


def _key(text: str) -> str:
    return " ".join(text.translate(_STRAIGHT).split()).casefold().strip(_AROUND)


def _quoted(item: Mapping, turns: Sequence[Mapping]) -> tuple[str, int | None, bool]:
    """(the quote, cut; its turn; whether it is there: at its turn, or anywhere without one)."""
    quote = str(item.get("quote") or "")[:_QUOTE_CHARS]
    turn = item.get("turn")
    if turn is None:
        return quote, None, found_in(quote, " ".join(ava_text(t) for t in turns))
    inside = 1 <= turn <= len(turns)
    return quote, turn, inside and found_in(quote, ava_text(turns[turn - 1]))


# --- the verdict -----------------------------------------------------------------------------


def verdict_of(
    answer: Mapping,
    *,
    scenario_id: str,
    checks: Sequence[Check],
    findings: Sequence[TextFinding],
    sentences: Sequence[str],
    turns: Sequence[Mapping],
    judged_by: str | None,
    judge: Mapping | None = None,
) -> SmsVerdict:
    """The verdict from a well-formed answer (problems found none), the checks and text findings
    sms-read made, the sentences the judge was given and the turns as read back. A quote problem
    (quote_problems) is kept, marked unverified: sms-verdict decides whether to take it."""
    judged = _judged(answer, sentences, turns)
    results = _results(answer, checks, findings, judged, turns)
    customer_ok = answer.get("customerOk")
    status, reason = _status(checks, judged, results, customer_ok)
    return SmsVerdict(
        scenario_id, status, tuple(checks), tuple(findings), judged, results,
        str(answer.get("summary") or ""), judged_by, customer_ok, reason, judge,
    )  # fmt: skip


def _status(
    checks: Sequence[Check],
    judged: Sequence[Judged],
    results: Sequence[Result],
    customer_ok: Mapping | None,
) -> tuple[str, str | None]:
    off = None
    if customer_ok is not None and customer_ok.get("ok") is False:
        off = f"{OFF_SCRIPT}: {customer_ok.get('why') or 'no reason given'}"
    if any(c.verdict == FAIL for c in checks):
        return FAIL, off
    if off is not None:
        return NOT_JUDGED, off
    if any(r.verdict == FAIL and not r.unverified for r in results):
        return FAIL, None
    unmade = [c for c in checks if c.verdict == NOT_CHECKED]
    if unmade:
        # A check that could not be made (the session not read back) never becomes a pass: else a
        # lookup whose tool call was never seen could pass.
        named = ", ".join(f"check {c.number} ({c.kind})" for c in unmade)
        return NOT_JUDGED, f"{named} could not be made, so this conversation is not a pass"
    unverified = [j.id for j in judged if j.unverified] + [r.name for r in results if r.unverified]
    if unverified:
        return NOT_JUDGED, (
            f"{', '.join(unverified)} failed on a quote not found at its turn (unverified), "
            "which never decides the result alone"
        )
    verdicts = [c.verdict for c in checks] + [j.verdict for j in judged]
    verdicts += [r.verdict for r in results]
    return (PASS if PASS in verdicts else NOT_JUDGED), None


def _judged(data: Mapping, sentences: Sequence[str], turns: Sequence[Mapping]) -> tuple:
    given = {str(i.get("id")): i for i in data.get("sentences") or [] if isinstance(i, Mapping)}
    out = []
    for number, sentence in enumerate(sentences, 1):
        item = given[f"S{number}"]
        quote, turn, found = _quoted(item, turns)
        verdict = item["verdict"]
        unverified = verdict == FAIL and not (turn is not None and found)
        why = str(item["why"])
        out.append(Judged(f"S{number}", sentence, verdict, quote, found, why, turn, unverified))
    return tuple(out)


def _forces(
    checks: Sequence[Check], findings: Sequence[TextFinding], judged: Sequence[Judged]
) -> dict[str, list[str]]:
    """What fails each result whatever the judge said: failed checks, failed sentences (on a
    quote found at their turn) and text findings, each said in a sentence."""
    failed = [c for c in checks if c.verdict == FAIL]
    said = [c.why or f"check {c.number} ({c.kind}, {c.criterion_id}) failed" for c in failed]
    tools = [w for c, w in zip(failed, said, strict=True) if c.kind in TOOL_CHECKS]
    other = [w for c, w in zip(failed, said, strict=True) if c.kind not in TOOL_CHECKS]
    sentences = [j.why or f"{j.id} failed: {j.sentence}" for j in judged
                 if j.verdict == FAIL and not j.unverified]  # fmt: skip
    texts = [_finding(f) for f in findings]
    return {"tools": tools, "answer": other + sentences, "tone": texts}


def _finding(found: TextFinding) -> str:
    said = f"{found.kind.replace('_', ' ')} in text {found.turn}"
    return f"{said}: {found.quote}" if found.quote else said


def _results(
    data: Mapping,
    checks: Sequence[Check],
    findings: Sequence[TextFinding],
    judged: Sequence[Judged],
    turns: Sequence,
) -> tuple:
    """Each result as the judge gave it, failed where code says so."""
    forces = _forces(checks, findings, judged)
    out = []
    for name in RESULTS:
        item = data["results"][name]
        own = str(item["verdict"])
        forced = tuple(forces[name])
        quote, turn, found = _quoted(item, turns)
        unverified = not forced and own == FAIL and not (turn is not None and found)
        verdict = FAIL if forced else own
        why = str(item.get("why") or "")
        out.append(Result(name, verdict, quote, why, forced, turn, found, unverified))
    return tuple(out)
