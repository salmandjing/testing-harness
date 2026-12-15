"""The Monitor's snapshot: three readings, six lamps and a status for an org's lane, with the
details folded below them, from the calls the Monitor keeps (monitor_calls). A snapshot holds
numbers and ids only: no caller's words. The conversations, the status and the folded rows are
monitor_conversations, monitor_status and monitor_details; the response time is monitor_timing;
the lane comes from the project's Monitor targets (monitor_target)."""

from __future__ import annotations

import json
import os
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from testing_harness import evidence, monitor_codes, monitor_own
from testing_harness.monitor_analytics import analytics, dated, day_counts
from testing_harness.monitor_calls import REDO, REDO_TRIES, has_ids, next_state
from testing_harness.monitor_conversations import voice_conversations
from testing_harness.monitor_details import contained_rows, details, live_calls
from testing_harness.monitor_lane import aware, day
from testing_harness.monitor_links import aws_region
from testing_harness.monitor_live import PRODUCTION, NumberLane
from testing_harness.monitor_reads import limits_lamp, page_gap_notes, status_lamp
from testing_harness.monitor_status import (
    contained,
    contained_said,
    faults,
    judged_percent,
    live_lamps,
    live_status,
    traffic,
    window_notes,
)
from testing_harness.monitor_timing import (
    P90,
    WHERE,
    duration,
    response,
    source_stats,
    timed_turns,
)
from testing_harness.project import Project

FILE = "monitor.json"
VERSION = 1
# The version of the counting rules the headlines are computed under. A snapshot says which it
# was taken under: the Snapshots row marks rows taken under other rules, a change is never
# computed across them, and a new snapshot counts every kept call again under the current ones.
RULES = 6
HISTORY_KEPT = 50  # the earlier snapshots' headlines kept, the newest
# the Contained reading's calls the AVA did not hold, beside containment on the printed line
NOT_HELD = (("guardrailExits", "ended by a guardrail"), ("dropped", "dropped"))
JUDGED_PRODUCTION = timedelta(hours=24)  # production's tiles and status judge the last day
RULES_BEHIND = (
    "Counted under an earlier version of the Monitor's counting rules; its numbers may count "
    "differently. Take a new one."
)


def source_counts(conversations: Sequence[Mapping]) -> dict[str, int]:
    """How many of the conversations came from each source."""
    return dict(Counter(c["source"] for c in conversations))


def snapshot_live(
    project: Project,
    lane: NumberLane,
    kept: Sequence[Mapping],
    *,
    taken_at: str,
    reads: Mapping | None,
    window: Mapping,
    state: Mapping | None = None,
    previous: Mapping | None = None,
    milestone: str = "on request",
) -> dict:
    """The snapshot of a lane from the kept calls. A test lane judges every kept call that
    started since the lane began; Production those of the last 24 hours (a call with no readable
    start is judged by neither and counted); the Contained row lists every kept call by day.
    `state` is the lane's read state (monitor_calls.read_state, before or after this read): its
    gaps, with this window's, are what Genesys no longer held. `reads` is what the org's lamp
    reads returned (None when none was read)."""
    taken = aware(taken_at)
    if taken is None:
        raise ValueError(f"taken_at {taken_at!r} is not a time")
    every, window = _lane_lines(lane, kept, window)
    every, own = monitor_own.left_out(every, monitor_own.own_ids(project))
    judged, before, undated = _judged(lane, every, taken)
    timed = timed_turns(judged)
    stats = source_stats(timed)
    span = _live_window(lane, window, state, every, judged, (before, undated))
    earlier = previous if _is_snapshot(previous) else None
    readings = _live_readings(lane, judged, stats, earlier)
    lamp_list = _live_lamp_list(judged, stats, reads)
    # over every kept call of the lane, not only the judged
    read = _read_of(lane, state, window)
    held = analytics(every, taken_at, project.facts, read=read)
    region = aws_region(project.orgs[lane.org].region)
    return {
        "version": VERSION,
        "rules": RULES,
        "lane": lane.kind,
        "org": lane.org,
        "region": region,  # the org's AWS region, which the links into Genesys Cloud go by
        "takenAt": taken_at,
        "milestone": milestone,
        "window": span,
        "final": None,  # a lane here is never closed: the key stays for the page that reads it
        "sources": source_counts(judged),
        "readings": readings,
        "lamps": lamp_list,
        "status": live_status(
            readings, lamp_list, judged, stats, taken, span, traffic(lane.kind, every, taken)
        ),
        "details": _live_details(region, (every, judged, taken), (timed, stats), held),
        "history": _history(earlier),
        "analytics": held,
        **({"ownLeftOut": own} if own else {}),
    }


def _lane_lines(
    lane: NumberLane, kept: Sequence[Mapping], window: Mapping
) -> tuple[list[dict], dict]:
    """The lane's kept calls as conversations, newest first, and the window with the lines left
    out for ids that are no ids (monitor_calls.has_ids: a line edited by hand) added to those the
    read refused (`refusedIds`)."""
    mine = [c for c in kept if c.get("lane") == lane.kind and c.get("org") == lane.org]
    held = [c for c in mine if has_ids(c)]
    refused = (window.get("refusedIds") or 0) + len(mine) - len(held)
    return voice_conversations(sorted(held, key=_newest_first)), {**window, "refusedIds": refused}


def _live_lamp_list(
    judged: Sequence[Mapping], stats: Sequence[Mapping], reads: Mapping | None
) -> list[dict]:
    """The six lamps: the calls' own and the two the org's reads light."""
    held = reads or {}
    limits = limits_lamp(held.get("limits", "not read"), held.get("peak", "not read"))
    return live_lamps(
        judged,
        stats,
        limits,
        status_lamp(held.get("status")),
        metrics_why=held.get("metricsWhy"),
    )


def _read_of(lane: NumberLane, state: Mapping | None, window: Mapping) -> dict:
    """What the lane read, for the analytics' spans (monitor_analytics.covered): from the lane's
    start to the end of what was wholly read (_state_after), less every gap: those Genesys no
    longer held and each span cut even at the floor (a gap with a `why`, which the window names
    in its notes rather than its `gaps`)."""
    after = _state_after(state, window)
    return {"from": lane.since, "to": after["to"], "gaps": after["gaps"]}


def _state_after(state: Mapping | None, window: Mapping) -> dict:
    """The lane's read state with this window's read (monitor_calls.next_state): `to` where the
    lane was wholly read (a cut read's state stays where it was; the command's state already
    moved each flow's point past what its read reached), `gaps` with this window's."""
    return next_state(state or {"to": None, "gaps": []}, window, bool(window.get("cut")))


def _newest_first(call: Mapping) -> tuple[bool, datetime]:
    """A lane lists its calls newest first, a call with no readable start last: the same list
    whether the calls were just read or came from the kept file. A start is read by the codes'
    rule (monitor_codes.time), as the call's row is, so a date with no time is no start here
    either."""
    started = aware(monitor_codes.time(call.get("started")))
    return (started is None, -(started or datetime.min.replace(tzinfo=UTC)).timestamp())


def _judged(lane: NumberLane, every: Sequence[Mapping], taken: datetime) -> tuple[list, int, int]:
    """The calls the tiles judge, how many started before the lane did, and how many are in no
    day: no readable start, or one after the snapshot (monitor_analytics.dated, the analytics'
    one rule). A test lane judges every call from the lane's start; Production the last 24 hours
    of them."""
    since = aware(lane.since) or datetime.min.replace(tzinfo=UTC)
    floor = max(since, taken - JUDGED_PRODUCTION) if lane.kind == PRODUCTION else since
    started, undated = dated(every, taken)
    judged = [c for c, when in started if when >= floor]
    before = sum(1 for _, when in started if when < since)
    return judged, before, len(undated)


def _live_readings(
    lane: NumberLane,
    judged: Sequence[Mapping],
    stats: Sequence[Mapping],
    earlier: Mapping | None = None,
) -> dict:
    """The three readings over the judged calls, each with its change since `earlier` (the
    snapshot before) when that one can be compared (_with_changes)."""
    lane_avas = sorted(set(lane.agents.values()))
    readings = {
        "outcome": contained(judged),
        "response": response(stats, lane_avas),
        "faults": faults(judged),
    }
    if earlier is None:
        return readings
    return _with_changes(readings, earlier, lane=lane.kind, org=lane.org)


def _live_details(
    region: str,
    calls: tuple[Sequence[Mapping], Sequence[Mapping], datetime],
    timing: tuple[Sequence[tuple], Sequence[Mapping]],
    held: Mapping,
) -> dict:
    """The folded rows: every kept call's row, newest first, marked when judged
    (monitor_details.live_calls; the faults, tools and slowest turns of the judged calls only)
    and the Contained row by day over every kept call, built from the analytics' days (`held`:
    one count a day). `calls` is every kept call, the judged and the snapshot's time; `timing`
    the judged calls' timed turns and their stats. `cutOff` and `cutOffSince` are always empty
    (the Monitor does not know a flow's queue): the keys stay for the page that reads them."""
    every, judged, taken = calls
    timed, stats = timing
    undated = dated(every, taken)[1]
    return {
        **live_calls(every, judged, region),
        **details(judged, timed, stats, region),
        "contained": contained_rows(held["byDay"], day_counts(undated) if undated else None),
        "cutOff": 0,
        "cutOffSince": None,
    }


def _live_window(
    lane: NumberLane,
    window: Mapping,
    state: Mapping | None,
    every: Sequence[Mapping],
    judged: Sequence[Mapping],
    left: tuple[int, int],
) -> dict:
    """What the snapshot read and judged, and every part it did not. `calls` and `partial` count
    the kept calls of the lane (`judgedCalls` those the tiles judge); `gaps` are the parts
    Genesys no longer held, from the lane's read state and this window's; a span cut even at the
    floor is named in the notes (its own words), and sets the status only in the snapshot that
    found it (`unread`); `readTo` the end of what the lane wholly read (_state_after);
    `unknownCodes` the values Genesys sent that no code's list holds, kept as None (monitor_codes:
    a new Genesys value shows up as this number). What the reads left out is _window_reads'.
    `uat`, `numbers` and `unrouted` are always empty (a lane here comes from Monitor targets,
    not from phone numbers): the keys stay for the page that reads them."""
    before, undated = left
    words = _judged_words(lane)
    starts = [when for c in every if (when := aware(c["at"])) is not None]
    mine = {c for c in lane.agents.values()}
    return {
        "label": f"{words}: {len(judged)} of {len(every)} kept calls",
        "since": lane.since,
        "from": window["from"],
        "to": window["to"],
        "calls": len(every),
        "judgedCalls": len(judged),
        "latest": max(starts).isoformat() if starts else None,
        "lane": lane.kind,
        "before": before,
        "undated": undated,
        "noAva": sum(1 for c in judged if c["ava"] not in mine),
        # the lane's AVAs, the input the second count reads noAva by (monitor_recount)
        "avas": sorted(mine),
        "uat": 0,
        "judged": words,
        "numbers": [],
        "unrouted": [],
        # calls read in part (their first turns fell before a read, or the read was cut)
        "partial": sum(1 for c in every if c.get("partial")),
        "unknownCodes": sum(c.get("unknownCodes") or 0 for c in every),
        **_with_kept_as_read(_window_reads(window, state), every),
    }


def _with_kept_as_read(reads: Mapping, every: Sequence[Mapping]) -> dict:
    """What the reads left out, with the kept calls not read whole that are no longer read again
    (`keptAsRead`, monitor_calls.settled), counted and named in the notes, so each is counted for
    what it is: a call counted as it was read."""
    n = sum(1 for c in every if c.get("keptAsRead"))
    notes = [*reads["notes"], *([KEPT_AS_READ_SAID.format(n=_calls_said(n))] if n else [])]
    return {**reads, "keptAsRead": n, "notes": notes}


# the kept calls not read whole that are no longer read again (monitor_calls.REDO_TRIES, REDO)
KEPT_AS_READ_SAID = (
    f"Counted as read: {{n}} not read whole and no longer read again (read {REDO_TRIES} times, "
    f"or started over {REDO // timedelta(hours=1)} hours before)."
)


def _calls_said(n: int) -> str:
    return f"{n} kept call" if n == 1 else f"{n} kept calls"


def _window_reads(window: Mapping, state: Mapping | None) -> dict:
    """What a window's reads left out: the gaps Genesys no longer held, where the lane was wholly
    read (`readTo`), the calls not kept for their ids, whether this snapshot's reads read it all,
    and the notes that say so."""
    cut = bool(window.get("cut"))
    after = _state_after(state, window)
    gaps = after["gaps"]
    unread = list(window.get("unread") or [])
    refused = window.get("refusedIds") or 0
    others = window.get("otherAvas") or 0
    said = window_notes({"cut": cut, "unread": unread})
    return {
        "gaps": [gap for gap in gaps if not gap.get("why")],
        "readTo": after["to"],
        # calls not kept for their ids, by this read and among the kept lines (has_ids)
        "refusedIds": refused,
        # calls this read found on the lane's flows that another AVA answered: not kept
        "otherAvas": others,
        # this snapshot's reads did not read the whole window (a span cut even at the floor, or
        # reads stopped at their cap): `unread` says what, and the status names it
        "cut": cut,
        "unread": unread,
        # what the read left out, in the status's own words (the page draws those the status
        # does not already say), then the lane's earlier spans cut even at the floor
        "notes": [
            *said,
            *page_gap_notes(gaps, said),
            *_refused_notes(refused),
            *_others_notes(others),
        ],
    }


# a call whose session or conversation id is no id (monitor_calls.has_ids): named in the notes,
# never in the status
REFUSED_IDS_SAID = (
    "Not kept: {n} whose session or conversation id is not an id Genesys gives (letters, digits"
    " and hyphens, at most 64 characters)."
)


# a call another AVA answered on one of the lane's flows (monitor_calls.another_avas)
OTHER_AVAS_SAID = (
    "Not counted: {n} this read found on these flows that another AVA answered, not one this "
    "project monitors."
)


def _others_notes(others: int) -> list[str]:
    if not others:
        return []
    return [OTHER_AVAS_SAID.format(n=f"{others} call" if others == 1 else f"{others} calls")]


def _refused_notes(refused: int) -> list[str]:
    if not refused:
        return []
    return [REFUSED_IDS_SAID.format(n=f"{refused} call" if refused == 1 else f"{refused} calls")]


def _judged_words(lane: NumberLane) -> str:
    """Which calls the tiles judge, as the window says it."""
    return "the last 24 hours" if lane.kind == PRODUCTION else f"every call since {day(lane.since)}"


def _same_lane(snap: Mapping, lane: str, org: str) -> bool:
    return snap.get("lane") == lane and snap.get("org") == org


def behind(snap: Mapping | None) -> list[str]:
    """Why the page's snapshot is behind (its banner): it was taken under earlier counting
    rules. Empty when it is current, or there is none."""
    if not isinstance(snap, Mapping) or snap.get("rules", 1) == RULES:
        return []
    return [RULES_BEHIND]


def headline(snap: Mapping) -> dict:
    """A snapshot in one line of numbers, as the Snapshots row keeps it, with the rules it was
    computed under. The outcome's percent is the judged one (monitor_status.judged_percent:
    Contained's only from 20 calls), with its count, so the row says "3 of 4" where no percent
    can be defended."""
    readings = snap["readings"]
    said = readings["response"]
    out = readings["outcome"]
    return {
        "takenAt": snap["takenAt"],
        "rules": snap.get("rules", 1),
        "lane": snap["lane"],
        "org": snap["org"],
        "milestone": snap["milestone"],
        "status": snap["status"]["word"],
        "outcome": {
            "kind": out["kind"],
            "value": judged_percent(out),
            "count": out.get("count"),
            "of": out.get("of"),
        },
        "responseMs": said.get("valueMs", said.get("p90Ms")),
        "basis": said.get("basis", P90 if said.get("p90Ms") is not None else None),
        "source": said.get("source"),
        "faults": readings["faults"]["calls"],
    }


def read(folder: Path) -> dict | None:
    """The snapshot beside the project, or None when there is none or it is not one."""
    try:
        held = json.loads((folder / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return held if _is_snapshot(held) else None


def write(folder: Path, snap: Mapping) -> Path:
    """Write monitor.json whole, through a temp file of its own beside it, so the page or a reader
    never sees half a snapshot, two runs never share a temp file, and a failure leaves none."""
    target = folder / FILE
    descriptor, temporary = tempfile.mkstemp(dir=folder, prefix=f".{FILE}.", suffix=".partial")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(snap, indent=2) + "\n")
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return target


def line(snap: Mapping) -> str:
    """What `monitor` prints: the status, then the three readings."""
    readings = snap["readings"]
    out, said, broke = readings["outcome"], readings["response"], readings["faults"]
    if said.get("valueMs") is not None:
        word = "p90" if said.get("basis") == P90 else "slowest turn"
        where = WHERE.get(said.get("source"), "")
        timed = f"{word} {duration(said['valueMs'])} ({where}, n {said.get('turns')})"
    else:
        timed = "not timed"
    unread = f", not read for {broke['unread']}" if broke.get("unread") else ""
    first = _contained_said(out) + _not_held(out)
    if out.get("unread"):
        first += f", endings not read for {out['unread']}"
    faults_said = f"faults {broke['calls']} of {broke['of']} calls{unread}"
    if broke.get("exitsUnread"):
        faults_said += f", error exits not read for {broke['exitsUnread']}"
    status = snap["status"]
    told = f"{status['word']}: {status['why']}\n  {first} · response {timed} · {faults_said}"
    left = monitor_own.said(snap.get("ownLeftOut") or {})
    return told + (f"\n  {left}" if left else "")


def _not_held(out: Mapping) -> str:
    """The calls the AVA did not hold though neither transferred nor in error, as the printed
    line names them after containment: ", 2 ended by a guardrail, 1 dropped"; nothing when there
    are none."""
    held = [(out.get(key), words) for key, words in NOT_HELD]
    return "".join(f", {n} {words}" for n, words in held if isinstance(n, int) and n)


def _contained_said(out: Mapping) -> str:
    """Containment as the printed line says it: the status's own words (contained_said), a count
    under 20 calls, a rate from 20."""
    return contained_said(out) if out["of"] else "containment not read"


def _is_snapshot(value: object) -> bool:
    """A snapshot this version wrote: the fields `headline` and the changes read are all there."""
    if not isinstance(value, Mapping) or value.get("version") != VERSION:
        return False
    if any(key not in value for key in ("lane", "org", "milestone", "takenAt")):
        return False
    state, readings = value.get("status"), value.get("readings")
    if not isinstance(state, Mapping) or not isinstance(state.get("word"), str):
        return False
    if not isinstance(readings, Mapping) or not all(
        isinstance(readings.get(key), Mapping) for key in ("outcome", "response", "faults")
    ):
        return False
    return (
        "kind" in readings["outcome"]
        and "value" in readings["outcome"]
        and "calls" in readings["faults"]
    )


def _history(earlier: Mapping | None) -> list[dict]:
    if earlier is None:
        return []
    kept = earlier.get("history")
    return [*(kept if isinstance(kept, list) else []), headline(earlier)][-HISTORY_KEPT:]


def _with_changes(readings: Mapping, earlier: Mapping, *, lane: str, org: str) -> dict:
    """The readings with each one's change since the snapshot before, and which one that was: only
    when that one read the same lane and org under the same rules (else the numbers mean other
    things). The outcome compares its judged percent (monitor_status.judged_percent): none under
    20 calls on either side, in points or in counts."""
    if not _same_lane(earlier, lane, org) or earlier.get("rules", 1) != RULES:
        return dict(readings)
    before = earlier["readings"]
    since = {"at": earlier.get("takenAt"), "milestone": earlier.get("milestone")}
    out, said, broke = readings["outcome"], readings["response"], readings["faults"]
    was_out, was_said, was_broke = before["outcome"], before["response"], before["faults"]
    now_pct, was_pct = judged_percent(out), judged_percent(was_out)
    if (
        evidence.is_timed(now_pct)
        and evidence.is_timed(was_pct)
        and was_out.get("kind") == out["kind"]
    ):
        out = {**out, "change": now_pct - was_pct, "since": since}
    if (
        evidence.is_timed(said.get("valueMs"))
        and evidence.is_timed(was_said.get("valueMs"))
        and said.get("source") == was_said.get("source")
        and said.get("basis") == was_said.get("basis")
    ):
        said = {**said, "change": said["valueMs"] - was_said["valueMs"], "since": since}
    both_read = bool(broke.get("of")) and bool(was_broke.get("of"))  # no change from nothing read
    if (
        both_read
        and evidence.is_timed(broke["calls"])
        and evidence.is_timed(was_broke.get("calls"))
    ):
        broke = {**broke, "change": broke["calls"] - was_broke["calls"], "since": since}
    return {"outcome": out, "response": said, "faults": broke}
