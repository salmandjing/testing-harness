"""Why an SMS conversation did not pass, in one sentence, and the two pieces of the report drawn
around it: that sentence under a card, and a fold for what a reader needs only to dig in.

The sentence is the first failed result (Tools, Answer, Tone) that decided it, as code or the
judge said why; else the judge's summary, the check code failed, or the first text finding. A
pass has no sentence. Every value is escaped. Pure: values in, text out."""

from __future__ import annotations

import html
import re

STYLE = """
.rs-why{margin:4px 0 14px;padding:10px 14px;border-radius:10px;background:var(--subtle);
  border-left:3px solid var(--fail);color:var(--ink);font-size:15px;line-height:1.45;
  overflow-wrap:anywhere}
.rs-why.other{border-left-color:var(--warn)}
details.rs-more{margin-top:12px}
details.rs-more>summary{cursor:pointer;width:fit-content;font-size:13px;font-weight:600;
  color:var(--ink)}
details.rs-more[open]>summary{margin-bottom:12px}
.rs-call{display:grid;gap:6px;margin:10px 0}
"""


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value))


def why_line(said: str | None, failed: bool) -> str:
    """The sentence under a card that did not pass, in red for a fail, amber otherwise."""
    if not said:
        return ""
    return f'<p class="rs-why{"" if failed else " other"}">{_e(said)}</p>'


def fold(summary: str, body: str) -> str:
    """`body` closed under `summary`; "" when there is nothing to fold."""
    if not body:
        return ""
    return f'<details class="rs-more"><summary>{_e(summary)}</summary>{body}</details>'


# An expectation's kind as people read it (sms_gate's kinds); any other by its own words.
CHECK_KINDS = {
    "calls_tool": "calls a tool",
    "says": "says",
    "does_not_say": "never says",
    "escalates": "hands off",
    "prices_from_tool": "prices from a tool",
    "input_from_tool": "input from a tool",
    "first_reply_acts": "the first reply",
}
_FIRST = re.compile(r"^.*?[.!?](?=\s|$)", re.S)


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


_IDENTIFIER = re.compile(r"\w*_\w*\b")  # verify_patient_identity: a name, never capitalised


def _cap(text: str) -> str:
    return text if _IDENTIFIER.match(text) else text[:1].upper() + text[1:]


def _stop(text: str) -> str:
    return text if text.endswith((".", "!", "?")) else text + "."


def first_sentence(text: object) -> str | None:
    """The first sentence of a text, capitalised and closed by a full stop; None for none."""
    held = _text(text)
    if held is None:
        return None
    found = _FIRST.match(held)
    return _cap(found.group() if found else held + ".")


def _objects(value: object) -> list[dict]:
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _check(verdict: dict) -> str | None:
    check = next((c for c in _objects(verdict.get("checked")) if c.get("verdict") == "fail"), None)
    if check is None:
        return None
    kind = str(check.get("kind") or "a check")
    named = CHECK_KINDS.get(kind, kind.replace("_", " "))
    why = _text(check.get("why"))
    return _stop(_cap(f"{named} failed" + (f": {why}" if why else "")))


def _unfit(verdict: dict) -> str | None:
    found = next(iter(_objects(verdict.get("textFindings"))), None)
    if found is None:
        return None
    kind = str(found.get("kind") or "a finding").replace("_", " ")
    said = f"{_cap(kind)} in text {found.get('turn') or '?'}"
    quote = _text(found.get("quote"))
    return f"{said}: “{quote}”." if quote and found.get("kind") != "long" else f"{said}."


def _failed_result(verdict: dict) -> str | None:
    """The first failed result (Tools, Answer, Tone) that decided it, as code or the judge said
    why: an unverified fail never decides a status, so it is passed over."""
    failed = [r for r in _objects(verdict.get("results")) if r.get("verdict") == "fail"]
    found = next((r for r in failed if r.get("unverified") is not True), None)
    if found is None:
        return None
    forced = [w for w in found.get("forcedBy") or [] if isinstance(w, str) and w]
    return first_sentence(forced[0] if forced else found.get("why"))


def _never_answered(turns: object) -> bool:
    """Whether the customer texted and no text of theirs got a reply (a turn keeps an unanswered
    text as an empty reply: "reply": "", "replies": [""])."""
    held = _objects(turns)
    asked = [t for t in held if _text(t.get("user"))]
    said = [r for t in held for r in [t.get("reply"), *(t.get("replies") or [])] if _text(r)]
    return bool(asked) and not said


def sms_why(
    status: object, verdict: dict | None, unjudged_why: object, turns: object = None
) -> str | None:
    """Why an SMS conversation did not pass; None for a pass. `status` is the conversation's
    (pass, fail, not_judged), `verdict` its file's verdict, `unjudged_why` why it went unjudged,
    `turns` its file's turns (a conversation not judged with no reason kept says the AVA never
    answered when none of the customer's texts got a reply)."""
    word = str(status or "").replace("_", " ")
    if word == "pass":
        return None
    if word == "not judged":
        why = _text((verdict or {}).get("reason")) or _text(unjudged_why)
        if why is None and _never_answered(turns):
            why = "the AVA never answered a text"
        return _stop("Not judged" + (f": {why}" if why else ""))
    if not isinstance(verdict, dict):
        return first_sentence(unjudged_why)
    judged = any(j.get("verdict") == "fail" for j in _objects(verdict.get("judged")))
    failed = _failed_result(verdict)
    if failed:
        return failed
    said = first_sentence(verdict.get("summary")) or first_sentence(verdict.get("reason"))
    if judged:
        return said or _check(verdict) or _unfit(verdict)
    return _check(verdict) or _unfit(verdict) or said


def _rank(status: object) -> int:
    word = str(status or "").replace("_", " ")
    return {"fail": 0, "pass": 2, "not run": 3}.get(word, 1)


def failures_first(items: list, status_of) -> list:
    """`items` in the order a reader wants them: failures at the top, then what neither passed nor
    failed (not judged, incomplete), then passes, then scenarios never run; within each, the run's
    own order. A new list: `items` is left as it is."""
    return sorted(items, key=lambda item: _rank(status_of(item)))
