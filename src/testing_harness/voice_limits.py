"""A failing metric limit as a voice test finding (voice_results): its label, its measured value
and its limit, in words read at once ("Re-prompt after caller silence: no re-prompt (limit
15000 ms)"). Pure. The bundled CLI calls these metric gates (scorecard.json's `metric_gates`).

A gate's value and limit come from the round's scorecard.json (attempts[].metric_gates), which
the bundled scoring.js copies whole from metrics.js evaluateGateLimits:

    scoring.js:87   return { ..., gates: evaluateGateLimits(metrics, policy.metricLimits) };
    scoring.js:142  verdict.metric_gates = gateResults;

and evaluateGateLimits writes only numbers and these fixed strings:

    metrics.js:563  outcome[key] = { value, limit, ... }  (a ceiling gate: numbers, or null)
    metrics.js:566  outcome.agent_overlaps_max = { value: metrics.agent_overlaps,
                      limit: limits.agent_overlaps_max, ... }  (numbers)
    metrics.js:569  { value: `${...}/${fired.length} stopped`, limit: 'all', ... }
    metrics.js:570  { value: fired.length ? 'not required' : 'not exercised',
                      limit: limits.barge_in_stop_required ? 'all' : 'off', ... }
    metrics.js:581  value: missing ? 'no re-prompt' : (worst ?? 'platform re-prompt (timeout
                      unknown)'),
    metrics.js:582  limit: repromptLimit,  (a number: limits.reprompt_latency_ms ?? 15000)
    metrics.js:589  value: 'not exercised (silence shorter than gate)',
    metrics.js:595  { value: 'not exercised', limit: repromptLimit, ... }

So exactly those strings, "N/M stopped" and finite numbers are shown; anything else is printed
as "? (not shown)", so no word said on a call can reach a record or a printed line through a
gate's figures."""

from __future__ import annotations

import math
import re

NOT_EXERCISED = "not exercised"  # a metric gate's value when its event never happened
# lib/policy.js METRIC_LABELS, as the scorecard's reasons name them.
METRIC_LABELS = {
    "response_gap_p90_ms": "Response gap (p90)",
    "max_dead_air_ms": "Longest dead air",
    "latency_p90_fail_ms": "Response gap p90 (fail gate)",
    "dead_air_fail_ms": "Longest dead air (fail gate)",
    "longest_agent_turn_ms": "Longest agent turn",
    "agent_overlaps_max": "Agent talked over caller",
    "barge_in_stop_required": "Agent stopped when interrupted",
    "reprompt_latency_ms": "Re-prompt after caller silence",
}
# The values metrics.js writes as words (lines 570, 581, 589, 595), shown as they are.
VALUES = frozenset(
    {
        "not required",
        NOT_EXERCISED,
        "no re-prompt",
        "platform re-prompt (timeout unknown)",
        "not exercised (silence shorter than gate)",
    }
)
STOPPED = re.compile(r"(\d{1,6})/(\d{1,6}) stopped")  # metrics.js:569, "0/1 stopped"
# The limits metrics.js writes as words (lines 569, 570), as a finding says them.
LIMITS = {"all": "all must", "off": "limit off"}
NOT_SHOWN = "? (not shown)"


def finding(key: str, gate: dict) -> str:
    """One failing gate: "<label>: <value> (<limit>)"; a millisecond gate's figures in ms."""
    unit = " ms" if key.endswith("_ms") else ""
    value, limit = _value(gate.get("value"), unit), _limit(gate.get("limit"), unit)
    return f"{METRIC_LABELS[key]}: {value} ({limit})"


def _number(value: object) -> str | None:
    """A finite number in its shortest form, else None (a bool is no number)."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return f"{value:g}"


def _value(value: object, unit: str) -> str:
    number = _number(value)
    if number is not None:
        return number + unit
    if not isinstance(value, str):
        return NOT_SHOWN
    stopped = STOPPED.fullmatch(value)
    if stopped:
        return f"{stopped.group(1)} of {stopped.group(2)}"
    return value if value in VALUES else NOT_SHOWN


def _limit(limit: object, unit: str) -> str:
    number = _number(limit)
    if number is not None:
        return f"limit {number}{unit}"
    words = LIMITS.get(limit) if isinstance(limit, str) else None
    return words or f"limit {NOT_SHOWN}"
