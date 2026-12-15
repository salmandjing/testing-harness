"""Whether a voice call's caller stayed on its script, checked before the AVA is graded: the caller
is a model, and a call where it skipped a line or a planned event says nothing about the AVA. Such
a call is "caller off script": never an AVA result, neither passed nor failed (voice_results).

- Each line of the script (the opening line, then each "Say: ..." beat) was said: the caller's own
  words on the call (calls/<slot>.json, its transcript's tester turns) carry what the line
  carries: each number in it, however spoken ("4, 0, 2" and "four oh two" say 402), and each
  name; a line with neither, half its words. The caller speaks naturally and may paraphrase, so
  the rest of the wording is not held to. A beat where the caller keys or keeps quiet is no
  line. Only a line skipped before a later one said counts: lines after the last one said never
  came, the call having ended first (a transfer, a goodbye).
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


_SPOKEN_DIGITS = {
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9",
}  # fmt: skip


def _digits(text: str) -> str:
    """The digits a text says, a digit spoken as a word included ("four zero" is 40)."""
    words = re.findall(r"[a-z]+|\d", text.casefold())
    return "".join(_SPOKEN_DIGITS.get(w, w if w.isdigit() else "") for w in words)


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


def off_script(scenario: Mapping, call: Mapping, judge: Mapping | None) -> list[str]:
    """Why the caller went off its script on this call, in words; empty when it stayed on it.
    `call` is the call's file, `judge` its judge's verdict (None: not judged)."""
    turns = [t for t in call.get("transcript") or [] if isinstance(t, Mapping)]
    if not turns:
        return []
    mine = [str(t.get("text") or "") for t in turns if t.get("speaker") in _CALLER]
    heard = " ".join(mine)
    script = lines(scenario)
    said = [said_line(line, heard) for line in script]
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
