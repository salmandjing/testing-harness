"""A voice test's record in one plain line (voice_said), for any listing of the project's
records. A leaf: it imports only line_parts."""

from __future__ import annotations

from testing_harness.line_parts import cap, plural, reason, texts, usd, whole


def voice_said(found: dict, status: str) -> str:
    """A voice test in one plain line, from its counts and its cost, never by reading its summary:
    "8 of 10 calls passed, 1.42 USD of a 3.00 USD cap" (of the calls placed, as its summary
    counts them), then what it left out (calls not judged, scenarios dropped for the cap) and
    whether its scenarios were edited by hand. A run that only judged calls an earlier run of its
    round placed says so first ("judging only: ..."), its cost being that judging alone. A run that
    stopped says why first. Evidence that does not hold the counts reads by its summary."""
    said = _voice_counts(found) or str(found.get("summary") or "").removesuffix(".")
    said = f"judging only: {said}" if found.get("judgingOnly") and said else said
    if not found.get("reason"):
        return said
    why = cap(reason(found, ""))
    return f"{why}; {said}" if said else why


def _voice_counts(found: dict) -> str | None:
    calls = found.get("calls") if isinstance(found.get("calls"), dict) else {}
    cost = found.get("cost") if isinstance(found.get("cost"), dict) else {}
    passed, placed = whole(calls.get("passed")), whole(calls.get("placed"))
    spent, most = usd(cost.get("actualUsd")), usd(cost.get("capUsd"))
    if None in (passed, placed, spent, most):
        return None
    said = f"{passed} of {placed} call{plural(placed)} passed"
    said += f", {spent:.2f} USD of a {most:.2f} USD cap"
    unjudged = len(texts(found.get("unjudged")))
    if unjudged:
        said += f", {unjudged} call{plural(unjudged)} not judged"
    dropped = len(texts(found.get("dropped")))
    if dropped:
        said += f", {dropped} scenario{plural(dropped)} dropped for the cap"
    return said + (", scenarios edited by hand" if found.get("setEdited") is True else "")
