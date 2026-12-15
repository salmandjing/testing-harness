"""Whether a voice call's caller stayed on its script, checked before the AVA is graded: the caller
is a model, and a call where it skipped a line or a planned event says nothing about the AVA. Such
a call is "caller off script": never an AVA result, neither passed nor failed (voice_results).

- Each line of the script (the opening line, then each "Say: ..." beat) was said: the caller's own
  words on the call (calls/<slot>.json, its transcript's tester turns), or what the AVA heard
  (the call's Genesys record, voice_record: its user turns), carry what the line carries: each
  number in it, however spoken (_digits: "4, 0, 2", "four oh two" and "forty, two" say 402,
  "double seven" 77, "two hundred and five" 205), and each name; a line with neither, half its
  words. What the AVA heard settles a line its speech recognition took down whole, whatever
  form the caller's transcript gave it; a number the AVA heard otherwise still needs the
  caller's own words, since speech recognition mishears a caller who said it right. The caller
  speaks naturally and may paraphrase, so the rest of the wording is not held to. A beat where
  the caller keys or keeps quiet is no line. Only a line skipped before a later one said counts:
  lines after the last one said never came, the call having ended first (a transfer, a goodbye).
- Each planned event happened: keys planned were sent (the call's dtmf_sent), and a voice-only
  extra's own event, whose check is the scenario's last assertion, came up on the call: the judge
  did not find that check not exercised. (A silence or an interruption that never happened is the
  metric gate's "not exercised", voice_results' `untried`.)

Each reason is worded from the scenario file, never from what was said on the call.

Pure."""

from __future__ import annotations

import re
from collections.abc import Mapping

ENOUGH = 0.5  # the share of a line's words said, for a line with no number or name in it
# A name: a capitalised word that does not open a sentence ("Okafor" in "The last name is Okafor").
_NAME = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z]+")
_WORD = re.compile(r"[^\W_]+")
_SAY = "Say: "
_CALLER = frozenset({"tester", "caller", "user"})
# A voice event as the reason names it.
EVENTS = {
    "spelling": "spelling",
    "long_utterance": "long opening",
    "hesitation": "hesitation",
    "correction": "correction",
    "silence": "silence",
    "barge_in": "interruption",
}


def lines(scenario: Mapping) -> list[str]:
    """The lines the caller's script has it say, in order: the opening line, then each beat."""
    persona = scenario.get("persona") if isinstance(scenario.get("persona"), Mapping) else {}
    opening = str(persona.get("opening_line") or "").strip()
    beats = [
        str(beat)[len(_SAY) :].strip()
        for beat in scenario.get("script_beats") or []
        if str(beat).startswith(_SAY)
    ]
    return [line for line in (opening, *beats) if line]


def _words(text: str) -> list[str]:
    return [w.casefold() for w in _WORD.findall(text)]


_UNITS = {
    "zero": 0, "oh": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9,
}  # fmt: skip
_TEENS = {
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}  # fmt: skip
_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90,
}  # fmt: skip
_REPEATS = {"double": 2, "triple": 3}  # "double seven" is 77


def _digits(text: str) -> str:
    """The digits a text says, each group of number words as the digits it stands for, in order:
    "four zero" and "forty" are 40, "seventy-three" 73, "eighteen seventeen" 1817, "double
    seven" 77, "triple two" 222, "two hundred and five" 205. A digit already written is kept."""
    words = re.findall(r"[a-z]+|\d", text.casefold())
    out, at, repeat = [], 0, 1
    while at < len(words):
        if words[at] in _REPEATS:
            repeat, at = _REPEATS[words[at]], at + 1
            continue
        value, at = _number(words, at)
        if value is not None and repeat > 1 and len(value) == 1:
            value *= repeat
        out.append(value or "")
        repeat = 1
    return "".join(out)


def _number(words: list[str], at: int) -> tuple[str | None, int]:
    """The digits of the number group starting at words[at], and where the next one starts; None
    for a word that is no number."""
    word = words[at]
    if word.isdigit():
        return word, at + 1
    if word in _TEENS:
        return str(_TEENS[word]), at + 1
    if word in _TENS:
        return _tens(words, at)
    if word not in _UNITS:
        return None, at + 1
    if at + 1 < len(words) and words[at + 1] == "hundred" and _UNITS[word]:
        rest, after = _below_hundred(words, at + 2)
        return str(_UNITS[word] * 100 + (rest or 0)), after
    return str(_UNITS[word]), at + 1


def _tens(words: list[str], at: int) -> tuple[str, int]:
    """ "forty" is 40 and "forty two" 42: a tens word and the digit 1 to 9 after it, if any."""
    after = words[at + 1] if at + 1 < len(words) else ""
    if _UNITS.get(after):
        return str(_TENS[words[at]] + _UNITS[after]), at + 2
    return str(_TENS[words[at]]), at + 1


def _below_hundred(words: list[str], at: int) -> tuple[int | None, int]:
    """What follows "hundred" ("and fifty", "five", "twenty-one"), as a number, and where the next
    group starts; None when nothing does."""
    if at < len(words) and words[at] == "and":
        at += 1
    word = words[at] if at < len(words) else ""
    if word in _TENS:
        digits, after = _tens(words, at)
        return int(digits), after
    if word in _TEENS:
        return _TEENS[word], at + 1
    if _UNITS.get(word):
        return _UNITS[word], at + 1
    return None, at


def said_line(line: str, heard: str) -> bool:
    """Whether the caller's words `heard` hold `line`. The caller speaks naturally and may
    paraphrase, so a line is said when what it carries is: each number in it (as digits, however
    spoken) and each name (a capitalised word not opening a sentence); a line with neither, when
    ENOUGH of its words are."""
    numbers = _digits(line)
    if numbers and numbers not in _digits(heard):
        return False
    held = set(_words(heard))
    names = [w.casefold() for w in _NAME.findall(line)]
    if numbers or names:  # "Sunday" is said in "Sundays" too
        return all(any(word.startswith(name) for word in held) for name in names)
    wanted = _words(line)
    return not wanted or sum(1 for w in wanted if w in held) >= ENOUGH * len(wanted)


def off_script(
    scenario: Mapping, call: Mapping, judge: Mapping | None, record: Mapping | None = None
) -> list[str]:
    """Why the caller went off its script on this call, in words; empty when it stayed on it.
    `call` is the call's file, `judge` its judge's verdict (None: not judged), `record` its
    Genesys record (voice_record.load; None: not read)."""
    turns = [t for t in call.get("transcript") or [] if isinstance(t, Mapping)]
    if not turns:
        return []
    mine = [str(t.get("text") or "") for t in turns if t.get("speaker") in _CALLER]
    caller = " ".join(mine)
    ava = " ".join(
        str(t.get("user") or "")
        for t in (record or {}).get("turns") or []
        if isinstance(t, Mapping)
    ).strip()
    script = lines(scenario)
    said = [said_line(line, caller) or bool(ava and said_line(line, ava)) for line in script]
    # a line after the last one said never came: the call ended first (a transfer, a goodbye)
    last = max((n for n, ok in enumerate(said) if ok), default=-1)
    out = [
        f'the caller never said line {n} of its script: "{line}"'
        for n, (line, ok) in enumerate(zip(script, said, strict=True), 1)
        if not ok and n - 1 < last
    ]
    out += _events(scenario, call, judge)
    return out


def _events(scenario: Mapping, call: Mapping, judge: Mapping | None) -> list[str]:
    events = [e for e in scenario.get("voice_events") or [] if isinstance(e, Mapping)]
    out = []
    keyed = [e for e in events if e.get("type") == "dtmf"]
    if keyed and len(call.get("dtmf_sent") or []) < len(keyed):
        out.append("the caller did not send the keys its script has it press")
    source = scenario.get("source") if isinstance(scenario.get("source"), Mapping) else {}
    own = (scenario.get("assertions") or [None])[-1]
    if not source.get("extra") or not isinstance(own, Mapping) or own.get("metric_gate"):
        return out
    verdicts = {str(v.get("id")): v.get("verdict") for v in (judge or {}).get("assertions") or []
                if isinstance(v, Mapping)}  # fmt: skip
    if verdicts.get(str(own.get("id"))) == "not_exercised":
        planned = [EVENTS.get(str(e.get("type"))) for e in events if e.get("type") != "dtmf"]
        kind = next((k for k in planned if k), None)
        out.append(f"the {kind or 'planned event'} its script plans did not happen")
    return out
