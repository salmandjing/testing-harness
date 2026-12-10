"""The Monitor's org reads for a lane, read-only: the lane's calls (list_bot_flow_calls, per flow,
in spans when a read comes back cut), their exits and guardrails (get_ava_window_metrics), the AVA
turn limit and the busiest minute (the org-limits lamp) and Genesys's status (the status lamp). A
lamp's read that fails says so on its lamp, in fixed words that name the read and the kind of
failure (org_readiness.lamp_read: the read's own message goes to stderr alone). A calls read that
fails part way keeps what was read whole before it and says where it stopped; one that read
nothing stops the snapshot (there is nothing to show)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import timedelta

from testing_harness.harness.client import HarnessError, ToolInvoker
from testing_harness.monitor_calls import merged_gaps
from testing_harness.monitor_lane import aware, moment
from testing_harness.monitor_live import NumberLane
from testing_harness.monitor_status import CLEAR, LIT, UNREAD
from testing_harness.org_readiness import AVA_TURNS, failed, headroom, lamp_read, limit_number

# A read cut at its page limit (1,000 sessions or turns) is read again in halves down to this
# span; one still cut there is a gap, named, and the read moves past it.
FLOOR = timedelta(minutes=15)
# The reads of one flow in one snapshot: halving a 10-day window to FLOOR takes 11, so every
# snapshot reaches at least one span and moves on; what is left waits for the next snapshot.
SPANS = 24
# The reads of one flow's redo in one snapshot (the calls not read whole, read again after the
# flow was read to now: monitor_calls.redo_span): its one span read whole, or halved twice when
# cut; what is left is read again by the next snapshot
REDO_SPANS = 4
PAGE_LIMIT = "page limit"  # a gap's `why`: a span at FLOOR held more than one read does
CALLS_READ = "list_bot_flow_calls"  # the read of a flow's calls


def read(
    invoke: ToolInvoker,
    lane: NumberLane,
    window: Mapping,
    region: str,
    windows: Mapping[str, Mapping] | None = None,
) -> dict:
    """Every read for one snapshot: the lane's calls and their window metrics (read_calls), then
    the lamps' reads. The calls' read raising stops it; the others are tried once each, and one
    that fails comes back as its reason in fixed words (a string, org_readiness.lamp_read).
    `region` is the org's AWS region, which Genesys's status page goes by."""
    calls = read_calls(invoke, lane, window, windows)
    status = (
        lamp_read(invoke, "get_genesys_status", {"region": region})
        if region
        else f"the project names no region for org {lane.org}: run `org --add {lane.org}` again"
    )
    return {
        **calls,
        "limits": lamp_read(invoke, "get_limits", {"limits": [AVA_TURNS]}),
        "peak": lamp_read(invoke, "get_ava_turn_peak", {}),
        "status": status,
    }


def read_calls(
    invoke: ToolInvoker,
    lane: NumberLane,
    window: Mapping,
    windows: Mapping[str, Mapping] | None = None,
) -> dict:
    """A lane's calls, each flow in its own window (`windows`, from its own read point; the
    lane's `window` for a flow not in it), then the calls to read again in the window's `redo`
    span, each flow in at most REDO_SPANS reads (never before the flows were read to now), and
    their exits and guardrails over the lane's `window`. `flows` says, for each flow, where its
    read reached and what it left (read_flow; the redo moves no point), and `failed`, in fixed
    words, when its read failed part way (what it read whole before is kept); when every flow's
    read failed before it read anything, the failure stops the snapshot. A metrics read that
    fails says why."""
    span = {"since": window["from"], "until": window["to"]}
    held = windows or {}
    found = {flow: read_flow(invoke, flow, held.get(flow, window)) for flow in lane.flows}
    errors = [got["error"] for got in found.values() if got.get("error")]
    if errors and all(got.get("error") and got["to"] is None for got in found.values()):
        raise errors[0]  # nothing was read: there is nothing to show
    calls = [call for got in found.values() for call in got["calls"]]
    read = [flow for flow, got in found.items() if not got.get("error")]
    calls += _read_again(invoke, window.get("redo"), read)
    flows = {flow: _flow_read(got) for flow, got in found.items()}
    metrics = lamp_read(invoke, "get_ava_window_metrics", {"agentIds": sorted(lane.agents), **span})
    return {
        "raw": {"calls": calls},
        "flows": flows,
        "truncated": any(got["gaps"] or got["left"] for got in flows.values()),
        "metrics": metrics if isinstance(metrics, dict) else {"sessions": {}},
        "metricsWhy": metrics if isinstance(metrics, str) else None,
    }


def _read_again(invoke: ToolInvoker, again: Mapping | None, flows: Iterable[str]) -> list:
    """The calls to read again (monitor_calls.redo_span), each flow whose read did not fail in at
    most REDO_SPANS reads. A read again that fails keeps what it read and says so on stderr alone:
    the flows were read to now already, and the calls are read again by the next snapshot."""
    if not again:
        return []
    calls: list = []
    for flow in flows:
        got = read_flow(invoke, flow, again, spans=REDO_SPANS)
        calls += got["calls"]
        if got.get("error"):
            failed(CALLS_READ, got["error"])
    return calls


def _flow_read(got: Mapping) -> dict:
    """A flow's read as the snapshot keeps it: where it reached and what it left, and when it
    failed part way, why in fixed words (org_readiness.failed; the read's own goes to stderr)."""
    out = {k: v for k, v in got.items() if k not in ("calls", "error")}
    return {**out, "failed": failed(CALLS_READ, got["error"])} if got.get("error") else out


def read_flow(invoke: ToolInvoker, flow: str, window: Mapping, spans: int | None = None) -> dict:
    """A flow's calls in `window`, read in spans, so a read cut at the page limit never keeps its
    start (a busier window would be cut again on every snapshot and its later calls never read).
    The whole window first; a span that comes back cut is halved and its first half read, down to
    FLOOR; a span still cut there is a gap (`why` PAGE_LIMIT) and the read moves past it. After a
    span read whole the next may be twice as long, so a quiet stretch after a busy one takes few
    reads. `to` is where the read reached (the end of the last span read whole or past a gap;
    None when it reached nothing), `left` where it stopped when `spans` reads (SPANS when not
    given) did not finish it, or where a read that failed stopped it (`error`, the read's
    failure). Every call a read returned is kept, a cut read's too: the merge keeps one line a
    call."""
    start = aware(window["from"]).replace(microsecond=0)  # whole seconds, as Genesys reads them
    end = aware(window["to"])
    if start >= end:  # nothing left to read: it reached the end
        return {"calls": [], "to": end.isoformat(), "gaps": [], "left": None}
    cursor, size = start, end - start
    calls: list = []
    gaps: list[dict] = []
    error: HarnessError | None = None
    for _ in range(SPANS if spans is None else spans):
        if cursor >= end:
            break
        until = min(cursor + size, end)
        span = {"since": cursor.isoformat(), "until": until.isoformat()}
        try:
            got = invoke(CALLS_READ, {"botFlowId": flow, **span})
        except HarnessError as exc:  # what was read whole before it stands
            error = exc
            break
        calls += got.get("calls") or []
        if got.get("truncated") and until - cursor > FLOOR:
            size = timedelta(seconds=(until - cursor).total_seconds() // 2)
            continue
        if got.get("truncated"):
            gaps.append({"from": span["since"], "to": span["until"], "why": PAGE_LIMIT})
        else:
            size *= 2
        cursor = until
    out = {
        "calls": calls,
        "to": cursor.isoformat() if cursor > start else None,
        "gaps": gaps,
        "left": cursor.isoformat() if cursor < end else None,
    }
    return {**out, "error": error} if error else out


def page_gap_said(gap: Mapping) -> str:
    """A span cut even at FLOOR, in words: the same sentence each snapshot, so the page says it
    once."""
    minutes = int(FLOOR.total_seconds() // 60)
    return (
        f"Calls from {moment(gap['from'])} to {moment(gap['to'])} were not all read: more came "
        f"than one read holds (its page limit), even {minutes} minutes at a time."
    )


def unread(flows: Mapping[str, Mapping]) -> list[str]:
    """What this snapshot's reads left out, in words: each span cut even at FLOOR, where the
    reads stopped when a flow's SPANS reads did not finish its window, and where a flow's read
    stopped when it failed part way (`failed`), each in the one sentence a read that did not
    reach now has."""
    gaps = merged_gaps([gap for got in flows.values() for gap in got.get("gaps") or []])
    said = [page_gap_said(gap) for gap in gaps]
    left = [got["left"] for got in flows.values() if got.get("left") and not got.get("failed")]
    if left:
        said.append(_stopped(f"after {SPANS} reads of a flow", min(left, key=aware)))
    for got in flows.values():
        if got.get("failed") and got.get("left"):
            said.append(_stopped(f"when {got['failed']}", got["left"]))
    return list(dict.fromkeys(said))


def _stopped(why: str, at: str) -> str:
    """A read that did not reach now, in words: why it stopped and where the next one goes on."""
    return f"The read stopped {why}; calls from {moment(at)} on are read by the next snapshot."


def page_gap_notes(gaps: Iterable[Mapping], said: Iterable[str]) -> list[str]:
    """The lane's earlier spans cut even at FLOOR (its read state's gaps), each in words unless
    `said` already holds it: named on the page like a gap Genesys dropped, never a status."""
    held = set(said)
    notes = [page_gap_said(g) for g in gaps if g.get("why") == PAGE_LIMIT]
    return [note for note in dict.fromkeys(notes) if note not in held]


def limits_lamp(limits: dict | str, peak: dict | str) -> dict:
    """Lit when the week's busiest minute took HEADROOM_SHARE or more of the org's AVA turn limit
    (org_readiness.headroom). Unread, saying why, when the limit or the busiest minute was not
    read."""
    lamp = {"key": "org-limits", "label": "Org limits"}
    if isinstance(limits, str) or isinstance(peak, str):
        why = limits if isinstance(limits, str) else peak
        return {**lamp, "value": "Not read", "state": UNREAD, "why": str(why)}
    named = {f"{x.get('namespace')}/{x.get('key')}": x for x in limits.get("limits") or []}
    cap = (named.get(AVA_TURNS) or {}).get("value")
    if not cap:
        why = "the org lists no AVA turn limit"
        return {**lamp, "value": "Not read", "state": UNREAD, "why": why}
    room = headroom(cap, peak)
    if room["empty"]:
        return {**lamp, "value": "Not read", "state": UNREAD, "why": room["seen"]}
    if room["busiest"] is None:
        return {**lamp, "value": "0%", "state": CLEAR, "note": room["seen"]}
    note = (
        f"busiest minute {room['busiest']} of {limit_number(cap)} AVA turns a minute, last 7 days"
    )
    state = CLEAR if room["holds"] else LIT
    return {**lamp, "value": f"{room['share']:.0%}", "state": state, "note": note}


NO_STATUS = "no status was read"


def status_lamp(status: dict | str | None) -> dict:
    """Lit on an incident in the org's region's AVA component; unread, with why, otherwise."""
    lamp = {"key": "genesys-status", "label": "Genesys status"}
    read = isinstance(status, Mapping) and status.get("status") and not status.get("unread")
    if not read:
        held = status.get("unread") if isinstance(status, Mapping) else status
        return {**lamp, "value": "Not read", "state": UNREAD, "why": str(held or NO_STATUS)}
    word = str(status.get("status") or "unknown").replace("_", " ")
    state = LIT if status.get("incident") else CLEAR
    return {**lamp, "value": word.capitalize(), "state": state, "note": status.get("component")}
