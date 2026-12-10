"""What the Monitor reads of the org beside its calls: one read tried once for a lamp, said in
fixed words when it fails, and the headroom of the org's AVA turn limit.

A read that failed is said in fixed words (`failed`), never in the org read's own message:
monitor.json and the page hold numbers and ids only. The message itself goes to stderr once,
for you at the terminal."""

from __future__ import annotations

import sys

from testing_harness.harness.client import ToolInvoker

AVA_TURNS = "agentic.virtual.agents/session.turn.requests.per.minute"
HEADROOM_SHARE = 0.8  # a busiest minute past this share of the AVA turn limit lights the lamp
# How the message of a Monitor read that failed starts on stderr, its one place: nothing that
# shows a snapshot's failure on a page repeats a line that starts so.
DETAIL = "detail, for this terminal only: "


def failed(tool: str, exc: BaseException) -> str:
    """A Monitor read that failed, in fixed words: the read and the kind of failure ("the
    get_limits read failed (HarnessToolError)"). The read's own message goes to stderr once, on
    one line, and nowhere else."""
    print(f"{DETAIL}the {tool} read: {' '.join(str(exc).split())}", file=sys.stderr)
    return f"the {tool} read failed ({type(exc).__name__})"


def lamp_read(invoke: ToolInvoker, tool: str, args: dict) -> dict | str:
    """One read for a Monitor lamp, tried once: its answer, or why it failed in fixed words
    ("unavailable: the <tool> read failed (<kind>)", failed)."""
    try:
        return invoke(tool, args)
    except Exception as exc:  # advisory: a lamp's read that fails says so on its lamp
        return f"unavailable: {failed(tool, exc)}"


def headroom(cap: float, peak: dict | str) -> dict:
    """The one rule for the AVA turn limit's headroom (the Monitor's org-limits lamp reads it):
    the week's busiest minute against `cap`. Returns `read` (the busiest minute was read),
    `busiest`, `share` (of the cap; None when no busiest minute is known), `holds` (it took less
    than HEADROOM_SHARE of the cap; true when nothing was taken or nothing could be read, which
    is not a breach), `empty` (the minute counts came back empty although the day's did not:
    unknown, not zero) and `seen`, the busiest minute in words."""
    if isinstance(peak, str):
        return _room(False, None, cap, "the busiest minute could not be read")
    busiest = (peak.get("busiestMinute") or {}).get("turns")
    if busiest is None:
        empty = peak.get("busiestDay") is not None
        seen = (
            "the counts by the minute came back empty"
            if empty
            else "no AVA took a turn in the last 7 days"
        )
        return {**_room(True, None, cap, seen), "empty": empty}
    return _room(True, busiest, cap, f"the busiest minute in the last 7 days took {busiest}")


def _room(read: bool, busiest: float | None, cap: float, seen: str) -> dict:
    share = busiest / cap if busiest is not None and cap else None
    return {
        "read": read,
        "busiest": busiest,
        "share": share,
        "holds": busiest is None or busiest < HEADROOM_SHARE * cap,
        "empty": False,
        "seen": seen,
    }


def limit_number(value: float) -> str:
    """A limit in words as the Monitor says it: 200.0 is 200."""
    return f"{value:g}"
