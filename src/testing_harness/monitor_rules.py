"""The Monitor's alert rules: the Monitor's settings, kept beside the kept calls in
`.state/monitor-rules.json` and written only by the `alerts` command, whole (as monitor_calls
writes its files). A rule is a condition on one reading over a window of kept calls: "contained <
70" over the last 24 hours. Each refusal says why in plain words, so you never guess what a rule
will judge. Rules are advisory: none changes a reading or the status word."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from testing_harness.monitor_calls import _write_whole as write_whole
from testing_harness.monitor_conversations import DETAIL_FINISHED, DETAIL_HUNG_UP_BEFORE
from testing_harness.monitor_status import RATE_MIN_CALLS
from testing_harness.project import STATE_DIR

FILE = "monitor-rules.json"
VERSION = 1
# what each metric reads, as a percent of its calls (or tool calls, or turns), in seconds, or a
# count; and how a condition says it
PERCENT = ("contained", "finished", "transferred", "abandoned", "tool-failures", "slow-turns")
SECONDS = ("response",)
COUNTS = ("errors", "faults", "calls")
METRICS = (*PERCENT, *SECONDS, *COUNTS)
METRIC_WORDS = {
    "contained": "contained",
    "finished": DETAIL_FINISHED,  # how a call ended, in the Monitor's one set of words
    "transferred": "transferred",
    "abandoned": DETAIL_HUNG_UP_BEFORE,
    "tool-failures": "tool calls failed",
    "slow-turns": "turns over their limit",
    "response": "response",
    "errors": "calls ended in error",
    "faults": "calls with a fault",
    "calls": "calls",
}
OPS = {"<": "under", "<=": "at most", ">": "over", ">=": "at least"}
WINDOWS = {"1h": timedelta(hours=1), "24h": timedelta(hours=24), "7d": timedelta(days=7)}
WINDOW_WORDS = {"1h": "the last hour", "24h": "the last 24 hours", "7d": "the last 7 days"}
SEVERITIES = ("watch", "act")
COOLDOWN_MINUTES = 60  # a rule that fired waits this long before it fires again
NAME_MAX = 80
RULE = re.compile(r"\s*([A-Za-z][\w-]*)\s*([<>=!]+)\s*(\S+)\s*")
ASK = '--add takes "<metric> <op> <value>", like "contained < 70"'


def path(folder: Path) -> Path:
    return folder / STATE_DIR / FILE


def empty() -> dict:
    return {"version": VERSION, "next": 1, "rules": []}


def parse(
    text: str,
    *,
    window: str | None = None,
    severity: str | None = None,
    min_calls: str | int | None = None,
    cooldown: str | int | None = None,
    name: str | None = None,
) -> dict:
    """A rule from `alerts --add` and its options, every part checked: the metric is one the
    Monitor reads, the value a number in its metric's range, the window one offered. A percent
    rule judges from its minimum calls (RATE_MIN_CALLS unless given); a count or seconds rule has
    none. The name is the condition in words unless one is given."""
    found = RULE.fullmatch(text or "")
    if not found:
        raise ValueError(f"{ASK}: got {text!r}")
    metric, op, given = found.groups()
    if metric not in METRICS:
        raise ValueError(f"unknown metric {metric!r}: the metrics are {', '.join(METRICS)}")
    if op not in OPS:
        raise ValueError(f"the op is one of {', '.join(OPS)}: got {op!r}")
    rule = {
        "metric": metric,
        "op": op,
        "value": _value(metric, given),
        "window": _window(window),
        "severity": _severity(severity),
        "minCalls": _min_calls(metric, min_calls),
        "cooldown": _cooldown(cooldown),
    }
    return {**rule, "name": _name(name, rule)}


def _value(metric: str, given: str) -> int | float:
    """The threshold as a number: a percent may end in %, seconds in s; a percent is 0 to 100, a
    count a whole number of 0 or more, seconds 0 or more."""
    text = given
    if metric in PERCENT and text.endswith("%"):
        text = text[:-1]
    if metric in SECONDS and text.endswith("s"):
        text = text[:-1]
    try:
        number = Decimal(text)
    except InvalidOperation:
        number = None
    if number is None or not number.is_finite():
        raise ValueError(f"{given!r} is not a number")
    if metric in PERCENT and not 0 <= number <= 100:
        raise ValueError(f"a percent is from 0 to 100: got {given}")
    if metric in COUNTS and (number < 0 or number != number.to_integral_value()):
        raise ValueError(f"a count is a whole number of 0 or more: got {given}")
    if metric in SECONDS and number < 0:
        raise ValueError(f"seconds are 0 or more: got {given}")
    return int(number) if number == number.to_integral_value() else float(number)


def _window(window: str | None) -> str:
    offered = ", ".join(list(WINDOWS)[:-1]) + f" or {list(WINDOWS)[-1]}"
    if window is None:
        raise ValueError(f"--add needs --window: {offered}")
    if window not in WINDOWS:
        raise ValueError(f"--window {window} is not offered: {offered}")
    return window


def _severity(severity: str | None) -> str:
    if severity is None:
        return SEVERITIES[0]
    if severity not in SEVERITIES:
        raise ValueError(f"--severity is watch or act: got {severity!r}")
    return severity


def _min_calls(metric: str, given: str | int | None) -> int | None:
    """A percent rule's minimum: a rate from RATE_MIN_CALLS values unless you say another.
    Seconds and counts take none: the Response reading has its own rule (a p90 from 20 turns,
    else the slowest), and a count is judged from no call at all."""
    if metric not in PERCENT:
        if given is not None:
            kind = "in seconds" if metric in SECONDS else "a count"
            raise ValueError(f"--min-calls is for a percent rule: {metric} is {kind}")
        return None
    if given is None:
        return RATE_MIN_CALLS
    number = _whole(given)
    if number is None or number < 1:
        raise ValueError(f"--min-calls is a whole number of calls, at least 1: got {given!r}")
    return number


def _cooldown(given: str | int | None) -> int:
    if given is None:
        return COOLDOWN_MINUTES
    number = _whole(given)
    if number is None or number < 0:
        raise ValueError(f"--cooldown is whole minutes, 0 or more: got {given!r}")
    return number


def _whole(given: str | int) -> int | None:
    try:
        return int(str(given).strip())
    except ValueError:
        return None


def _name(name: str | None, rule: Mapping) -> str:
    """Your words for the rule (one line, NAME_MAX at most), else its condition."""
    if name is None:
        return condition(rule)
    said = name.strip()
    if not said:
        raise ValueError("--name needs words")
    if any(ch in said for ch in "\r\n") or not said.isprintable():
        raise ValueError("--name is one line of plain words")
    if len(said) > NAME_MAX:
        raise ValueError(f"--name is at most {NAME_MAX} characters")
    return said


def condition(rule: Mapping) -> str:
    """The condition in words: "contained under 70%", "response over 3 s", "calls under 1"."""
    value = rule["value"]
    unit = "%" if rule["metric"] in PERCENT else " s" if rule["metric"] in SECONDS else ""
    return f"{METRIC_WORDS[rule['metric']]} {OPS[rule['op']]} {value}{unit}"


def window_words(window: str) -> str:
    return WINDOW_WORDS.get(window, str(window))


def described(rule: Mapping) -> str:
    return f"{condition(rule)} over {window_words(rule['window'])}"


def _same(one: Mapping, other: Mapping) -> bool:
    return all(one[key] == other[key] for key in ("metric", "op", "value", "window"))


def add(held: Mapping, rule: Mapping, at: str) -> tuple[dict, dict]:
    """The rules with `rule` added under the next id (r1, r2, ...; an id is never given twice, so
    a new rule never inherits a removed one's firings), and the rule as added. One that says what
    a rule already says is refused, whatever its name, severity, minimum or cooldown."""
    for kept in held["rules"]:
        if _same(kept, rule):
            raise ValueError(
                f"rule {kept['id']} already says that: {described(kept)}. Remove it first "
                f"(alerts --remove {kept['id']}) to change its severity, minimum, cooldown or name"
            )
    number = int(held["next"])
    new = {"id": f"r{number}", **rule, "added": at}
    return {**held, "next": number + 1, "rules": [*held["rules"], new]}, new


def remove(held: Mapping, rule_id: str) -> tuple[dict, dict]:
    """The rules without `rule_id`, and the rule removed; an id that is not there is refused,
    naming the ones that are."""
    found = [r for r in held["rules"] if r["id"] == rule_id]
    if not found:
        ids = [r["id"] for r in held["rules"]]
        there = f"the rules are {', '.join(ids)}" if ids else "there are no rules yet"
        raise ValueError(f"no rule {rule_id!r}: {there}")
    return {**held, "rules": [r for r in held["rules"] if r["id"] != rule_id]}, found[0]


def read(folder: Path) -> dict:
    """The rules, or none before the first. A file that is not the rules stops the read, naming
    it: only the `alerts` command writes it, whole, so a broken one means someone changed it."""
    held = path(folder)
    if not held.is_file():
        return empty()
    try:
        rules = json.loads(held.read_text(encoding="utf-8"))
    except ValueError:
        rules = None
    if not _is_rules(rules):
        raise ValueError(f"{held} is not the Monitor's alert rules: remove it or fix it")
    return rules


def write(folder: Path, held: Mapping) -> Path:
    """Write the rules whole, through a temp file beside them (monitor_calls' writer)."""
    return write_whole(path(folder), json.dumps(held, indent=2) + "\n")


def _is_rules(value: object) -> bool:
    return (
        isinstance(value, dict)
        and value.get("version") == VERSION
        and isinstance(value.get("next"), int)
        and isinstance(value.get("rules"), list)
        and all(_is_rule(r) for r in value["rules"])
    )


def _is_rule(rule: object) -> bool:
    if not isinstance(rule, dict):
        return False
    number = rule.get("value")
    return (
        isinstance(rule.get("id"), str)
        and rule.get("metric") in METRICS
        and rule.get("op") in OPS
        and isinstance(number, int | float)
        and not isinstance(number, bool)
        and rule.get("window") in WINDOWS
        and rule.get("severity") in SEVERITIES
        and isinstance(rule.get("cooldown"), int)
        and (rule.get("minCalls") is None or isinstance(rule.get("minCalls"), int))
        and isinstance(rule.get("name"), str)
    )
