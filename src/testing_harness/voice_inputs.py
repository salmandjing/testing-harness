"""The AVA's start values on a template test line. An AVA can take inputs when a flow calls it (a
lead's id, a caller's name), the way a production bot flow passes them. The bundled template bot
flow passed none, so such an AVA was always reached without them. voice-enable --input NAME=VALUE
now gives one, and the template bot flow passes it to the AVA as a literal of the input's own type
(vendor/voice-uat/README.md, edit 6).

Which inputs the AVA takes, and their types, are read from its ProductionReady version when it is
named (voice-target): the properties of the one type in its definition with direction
`AgentInput`. A value is checked against its input's type before anything reaches the org. A line
through an inbound flow already in the org takes none: that flow passes its own. Pure: dicts in,
dicts out, no file, no org."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence

from testing_harness.voice_cli import VoiceRefused

AGENT_INPUT = "AgentInput"
SCALARS = ("string", "integer", "number", "boolean")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_INTEGER = re.compile(r"[+-]?[0-9]+\Z")  # ASCII digits only: no "1_0", no other scripts
_NUMBER = re.compile(r"[+-]?[0-9]+(\.[0-9]+)?\Z")  # no exponent, no NaN, no infinity
_DIGITS = 15  # a number with more significant digits does not survive as a float
_SAFE_INTEGER = 2**53 - 1  # the largest integer JavaScript keeps exactly
_ARTICLE = {"integer": "an integer", "array": "an array", "object": "an object"}
_Check = tuple[bool, str, dict]


def offered(definition: Mapping) -> dict[str, str]:
    """The AVA's start inputs, name to type: a scalar, or what a named type is ("object",
    "array", "unknown"). Empty when the AVA takes none."""
    types = [t for t in definition.get("types") or [] if isinstance(t, Mapping)]
    named = {t.get("name"): t for t in types}
    found: dict[str, str] = {}
    for held in types:
        if held.get("direction") != AGENT_INPUT:
            continue
        for prop in held.get("properties") or []:
            if isinstance(prop, Mapping) and prop.get("name"):
                found[str(prop["name"])] = _kind(named, prop.get("type"))
    return found


def _kind(named: Mapping, type_name: object) -> str:
    if type_name in (*SCALARS, "array", "object"):
        return str(type_name)
    held = named.get(type_name)
    kind = held.get("type") if isinstance(held, Mapping) else None
    return str(kind) if kind in (*SCALARS, "array", "object") else "unknown"


def parsed(pairs: Sequence[str] | None) -> dict[str, str]:
    """--input NAME=VALUE pairs as {name: value}, the value as typed (it may hold "=" or be
    empty). Refused: a pair with no "=" or no name, a name that is not one, a name given twice."""
    given: dict[str, str] = {}
    for pair in pairs or ():
        name, sep, value = pair.partition("=")
        name = name.strip()
        if not sep or not name:
            raise VoiceRefused(f"--input {pair!r}: give it as NAME=VALUE, such as lead_id=1234")
        if not _NAME.match(name):
            raise VoiceRefused(f"--input {pair!r}: {name!r} is not an input name")
        if name in given:
            raise VoiceRefused(f"--input: {name} is given twice")
        given[name] = value
    return given


def check(target: Mapping, given: Mapping[str, str]) -> _Check:
    """The scan's line for the AVA's start values on a template line: `ok:` with the values the
    test line passes (facts {"inputs": {name: {kind, value}}}), or `missing:` with its fix."""
    takes = target.get("inputs")
    if not isinstance(takes, Mapping):  # named before its inputs were read
        if given:
            return _missing(
                "the AVA's start inputs, to check --input against",
                "run voice-target again for this AVA: it reads only, and now reads its inputs",
            )
        return _ok("the AVA's start inputs were not read when it was named (voice-target again "
                   "reads them)", {})  # fmt: skip
    typed: dict[str, dict] = {}
    for name, text in given.items():
        if name not in takes:
            listed = ", ".join(takes) or "none"
            return _missing(
                f"the AVA takes no start value {name} (it takes: {listed})",
                "fix the name in --input, or leave it out",
            )
        value, problem = _typed(name, takes[name], text)
        if problem is not None:
            return _missing(problem, "fix the value in --input, or leave it out")
        typed[name] = {"kind": takes[name], "value": value}
    return _ok(_said(takes, typed), typed)


def _typed(name: str, kind: str, text: str) -> tuple[object, str | None]:
    """(the value as its input's type, None), or (None, why it is refused). Only a value that
    reaches the AVA exactly as typed passes: the bundled renderer drops quotes and line breaks
    from a string, fills in any {{...}}, and prints a number the way JavaScript does, and a
    NaN or an infinity would make config.json unreadable to the bundled CLI."""
    if kind == "string":
        return _string(name, text)
    if kind == "boolean":
        if text.strip().lower() in ("true", "false"):
            return text.strip().lower() == "true", None
        return None, f"{name} is a boolean: true or false, not {text!r}"
    if kind == "integer":
        return _integer(name, text.strip())
    if kind == "number":
        if not _NUMBER.match(text.strip()) or len(re.sub(r"\D", "", text)) > _DIGITS:
            return None, f"{name} is a number: plain digits such as 12.5, not {text!r}"
        return float(text.strip()), None
    return None, f"{name} is {_ARTICLE.get(kind, kind)}, which --input cannot set"


def _string(name: str, text: str) -> tuple[object, str | None]:
    if '"' in text:
        return None, f"{name} cannot hold \" (the test line's bot flow drops it)"
    if any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in text):
        return None, f"{name} holds a control character or a line break, which it cannot hold"
    if text != text.strip():
        return None, f"{name} starts or ends with a space, which the bot flow drops"
    if "{{" in text:
        return None, f"{name} cannot hold {{{{ (the bundled renderer reads it as a placeholder)"
    return text, None


def _integer(name: str, text: str) -> tuple[object, str | None]:
    if not _INTEGER.match(text):
        return None, f"{name} is an integer: plain digits, not {text!r}"
    value = int(text)
    if abs(value) > _SAFE_INTEGER:
        return None, (
            f"{name} is too large to pass exactly ({text}): an id this long belongs in an input "
            "of type string"
        )
    if text.lstrip("+-") != str(abs(value)):
        return None, f"{name}={text} would reach the AVA as {value}: give {value}"
    return value, None


def _said(takes: Mapping[str, str], typed: Mapping[str, dict]) -> str:
    if not takes:
        return "the AVA takes no start values"
    listed = ", ".join(takes)
    if not typed:
        return (
            f"the AVA takes {len(takes)} start values ({listed}); the test line passes none, so "
            "each call starts without them (--input NAME=VALUE passes one; give each one its "
            "calls need)"
        )
    passed = ", ".join(f"{name}={held['value']}" for name, held in typed.items())
    rest = [name for name in takes if name not in typed]
    left = f"; not passed: {', '.join(rest)}" if rest else ""
    return (
        f"the test line passes the AVA {len(typed)} of its {len(takes)} start values "
        f"({passed}){left}"
    )


def _ok(text: str, typed: dict) -> _Check:
    return True, f"ok: {text}", {"inputs": typed}


def _missing(what: str, fix: str) -> _Check:
    return False, f"missing: {what} ({fix})", {}
