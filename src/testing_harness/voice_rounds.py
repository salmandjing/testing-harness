"""What a voice round's files say was placed and spent:
pure, the round folder the bundled CLI wrote in (plan.json, runner-log.jsonl, calls/<slot>.json,
judge/<slot>.json), figures out. voice_spend admits judging on spent_usd; voice_results records
money_of.

A call is money from the moment the runner starts it, whatever its file says: a call the runner
log shows started (`{"kind": "call_start", "slot": ...}`, round-runner.js dialSlot) with no call
file, or a call file with no usable usage.live_seconds, is counted at the call length limit. Judging
is counted from every judge file, a call's whose length is not known included. The actual spend is
rounded UP to the cent, so a rounding never makes an overrun look like a fit."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from pathlib import Path

from testing_harness.voice_cost import Estimate, PastCall, actual_usd

CALLS, JUDGE, PLAN, RUNNER_LOG = "calls", "judge", "plan.json", "runner-log.jsonl"
EVIDENCE = "evidence"  # evidence-pack's evidence/<slot>.md, written once a round's evidence is in
CALL_START = "call_start"
_SLOT = re.compile(r"-A\d+$")


def read(path: Path) -> dict | None:
    """A JSON object from `path`; None when it is missing, unreadable or not an object."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def amount(value: object) -> float | None:
    """A finite number of zero or more, else None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def obj(value: object) -> dict:
    return value if isinstance(value, dict) else {}


# --- what was placed ----------------------------------------------------------------------------


def round_slots(round_dir: Path) -> list[dict]:
    """The round plan's slots ({slot_id, uat_id, attempt, max_call_seconds}), in its order."""
    plan = read(round_dir / PLAN) or {}
    return [s for s in plan.get("slots") or [] if isinstance(s, dict) and text(s.get("slot_id"))]


def _ordered(round_dir: Path, slots: set[str]) -> list[str]:
    known = [s["slot_id"] for s in round_slots(round_dir) if s["slot_id"] in slots]
    return known + sorted(slots - set(known))


def placed(round_dir: Path) -> list[str]:
    """The slots with a call file, in the round plan's order: the calls that can be judged."""
    return _ordered(round_dir, {path.stem for path in (round_dir / CALLS).glob("*.json")})


def judged(round_dir: Path) -> list[str]:
    """The placed slots with a judge file."""
    return [slot for slot in placed(round_dir) if (round_dir / JUDGE / f"{slot}.json").is_file()]


def started(round_dir: Path) -> set[str]:
    """The slots the runner log shows started; an unreadable line is skipped."""
    try:
        log = (round_dir / RUNNER_LOG).read_text(encoding="utf-8")
    except OSError:
        return set()
    out = set()
    for line in log.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if obj(event).get("kind") == CALL_START and text(event.get("slot")):
            out.add(event["slot"])
    return out


# --- what was spent -----------------------------------------------------------------------------


def _priced(round_dir: Path) -> dict[str, PastCall]:
    """Each call file with its live seconds, by slot: its scenario (uat_id, else the slot's), its
    seconds and its judge cost (None while no judge file holds one)."""
    out = {}
    for path in sorted((round_dir / CALLS).glob("*.json")):
        call = read(path) or {}
        seconds = amount(obj(call.get("usage")).get("live_seconds"))
        if seconds is None:
            continue
        judge = read(round_dir / JUDGE / path.name)
        cost = amount(judge.get("judge_cost_usd")) if judge else None
        scenario = text(call.get("uat_id")) or _SLOT.sub("", path.stem)
        out[path.stem] = PastCall(scenario, seconds, cost)
    return out


def call_costs(round_dir: Path) -> list[PastCall]:
    """Every call of the round that says how long it ran: calls/<slot>.json's usage.live_seconds
    and uat_id, joined to judge/<slot>.json's judge_cost_usd (None when that file is absent). A
    call file without live seconds, or unreadable, is left out: the estimate's history."""
    return list(_priced(round_dir).values())


def assumed(round_dir: Path) -> list[str]:
    """The calls whose length is not known, counted at the call length limit: started or placed,
    with no usable live seconds."""
    return _ordered(
        round_dir, (started(round_dir) | set(placed(round_dir))) - set(_priced(round_dir))
    )


def judge_costs(round_dir: Path) -> list[float]:
    """The judge cost of every judge file of the round."""
    files = sorted((round_dir / JUDGE).glob("*.json"))
    costs = [amount((read(path) or {}).get("judge_cost_usd")) for path in files]
    return [cost for cost in costs if cost is not None]


def judge_usd_of(round_dir: Path, slots: Sequence[str]) -> float:
    """The judge cost on file of these calls: a call with no judge file, or no usable cost in it,
    adds nothing."""
    costs = [amount((read(round_dir / JUDGE / f"{slot}.json") or {}).get("judge_cost_usd"))
             for slot in slots]  # fmt: skip
    return math.fsum(cost for cost in costs if cost is not None)


def spent_usd(round_dir: Path, prices: dict, extra_judge_usd: float = 0.0) -> float:
    """The round's spend: each call at its recorded seconds, or at the call length limit when not
    known; every judge cost on file; and `extra_judge_usd`, judging that left no judge file."""
    limit = PastCall("", prices["callSecondsLimit"], None)
    calls = [PastCall(c.scenario, c.seconds, None) for c in call_costs(round_dir)]
    called = actual_usd([*calls, *[limit] * len(assumed(round_dir))], prices)
    return called + math.fsum(judge_costs(round_dir)) + extra_judge_usd


def cents(value: float) -> float:
    return round(value, 2)


def up_to_cent(value: float) -> float:
    """`value` rounded up to the cent (a billionth of a cent of float noise aside)."""
    return math.ceil(value * 100 - 1e-9) / 100


def money_of(
    round_dir: Path,
    estimate: Estimate,
    cap_usd: float,
    prices: dict,
    *,
    extra_judge_usd: float,
    not_counted: list[str],
    judging_only: Sequence[str] | None = None,
) -> dict:
    """The record's cost: estimate and cap rounded to the cent, the actual spend rounded up. For
    a run that only judged `judging_only`, calls an earlier run placed (voice-judge), only its own
    judging: those calls' judge costs on file and `extra_judge_usd`, no call and no call second."""
    if judging_only is not None:
        own = judge_usd_of(round_dir, judging_only) + extra_judge_usd
        return {
            "estimateUsd": cents(estimate.expected_usd),
            "capUsd": cents(cap_usd),
            "actualUsd": up_to_cent(own),
            "callSeconds": 0,
            "judgeUsd": cents(own),
            "pricesAsOf": prices["asOf"],
            "callSecondsLimit": prices["callSecondsLimit"],
        }
    seconds = math.fsum(c.seconds for c in call_costs(round_dir))
    unknown = len(assumed(round_dir))
    return {
        "estimateUsd": cents(estimate.expected_usd),
        "capUsd": cents(cap_usd),
        "actualUsd": up_to_cent(spent_usd(round_dir, prices, extra_judge_usd)),
        "callSeconds": int(seconds) if seconds.is_integer() else seconds,
        "judgeUsd": cents(math.fsum(judge_costs(round_dir)) + extra_judge_usd),
        "pricesAsOf": prices["asOf"],
        "callSecondsLimit": prices["callSecondsLimit"],
        **({"assumedCalls": unknown} if unknown else {}),
        **({"notCounted": not_counted} if not_counted else {}),
    }
