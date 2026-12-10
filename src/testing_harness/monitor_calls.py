"""The calls the Monitor keeps: Genesys keeps sessions and turns 10 days while an AVA runs for
weeks, so each snapshot adds the finished calls it read to `.state/monitor-calls.jsonl` in the
project folder, one line a call, numbers and ids only. Unlike monitor.json, the file cannot be
rebuilt once Genesys has dropped a call. One snapshot of a project reads and writes it at a time
(one_snapshot)."""

from __future__ import annotations

import fcntl
import json
import os
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from testing_harness import monitor_codes as codes
from testing_harness.durable import write_whole
from testing_harness.monitor_conversations import KEPT_AS_READ, no_ava
from testing_harness.monitor_lane import aware
from testing_harness.monitor_live import NumberLane
from testing_harness.project import STATE_DIR

FILE = "monitor-calls.jsonl"
STATE_FILE = "monitor-reads.json"  # where each lane's last read ended, and what it could not read
SNAPSHOT_LOCK = Path(STATE_DIR) / "locks" / "monitor.lock"  # one snapshot at a time (one_snapshot)
RETENTION = timedelta(days=10)  # Genesys keeps sessions and turns this long
# Each read starts this much before the last one ended, so a call still running at the last read
# (its early turns before that read's window: the read says turnsComplete false) is read whole
# again and replaces its partial line; a repeat is dropped.
OVERLAP = timedelta(hours=1)
# A call not read whole is read again by the next rounds (never by pulling the whole read back:
# one call that could never be read whole would pin every round's read a day back, short of
# now), each round after its flows were read to now, and only while it can still become whole:
REDO = timedelta(hours=24)  # while it started this recently: past it, Genesys has added all
# and at most this many reads that found it not whole: Genesys lists a session within a second
# of its end and its AVA aggregates within seconds of each reply, so a call three reads found not
# whole will not become whole; it is kept as it was read
REDO_TRIES = 3
# but never given up on its reads alone sooner than this after it started: a watch that reads
# every minute would spend the three reads within minutes of the call's end, sooner than a slow
# day of Genesys's analytics fills a call in
REDO_SETTLE = timedelta(minutes=30)
# a round reads again at most this span, from the earliest call to read again to the end of the
# last that started within it: one span, so the redo never takes the reads a round needs for now
REDO_SPAN = timedelta(hours=1)
TRIES = "readsNotWhole"  # a kept line's count of the reads that found it not whole
TOO_OLD, TRIED = "age", "tries"  # why a call is kept as read (KEPT_AS_READ): REDO, REDO_TRIES
NAVIGATOR_ACTION = "AgenticAskForIntentAction"  # a Navigator's turn, as Genesys names its action
# Genesys's own codes are kept only from their field's list (monitor_codes): a value off it is
# kept as None and counted (`unknownCodes`)
CALL_CODES = ("channel", "botResult")  # a re-read that loses one of these never replaces a line


def path(folder: Path) -> Path:
    return folder / STATE_DIR / FILE


def read_window(
    lane_since: str,
    last_to: str | None,
    now: datetime,
    *,
    last_read: str | None = None,
) -> dict:
    """What a snapshot reads: from just before the last read's end (or the lane's start), never
    before the lane, to now; a part more than RETENTION back cannot be read and is the gap. The
    calls not read whole are read again apart (redo_span), never by pulling this window back.
    The OVERLAP is counted back from when the last read ran (`last_read`; its end when the state
    does not say): a read that stopped at its cap well before then goes on from where it
    stopped, as a read that ran to its end starts an OVERLAP before it."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    since, last, end = _window_times(lane_since, last_to, now)
    wanted = max(last, since) if last else since
    oldest = now - RETENTION
    lost = min(oldest, end)
    gap = {"from": wanted.isoformat(), "to": lost.isoformat()} if wanted < lost else None
    ran = min(aware(last_read) or last, now) if last else None
    start = max(min(wanted, ran - OVERLAP) if ran else wanted, since, oldest)
    return {"from": min(start, end).isoformat(), "to": end.isoformat(), "gap": gap}


def _window_times(
    lane_since: str, last_to: str | None, now: datetime
) -> tuple[datetime, datetime | None, datetime]:
    """The lane's start, the last read's end and the window's end (now), each a time and never
    past the end (a clock that runs ahead never puts the window past now)."""
    since = aware(lane_since)
    if since is None:
        raise ValueError(f"the lane's start {lane_since!r} is not a date")
    last = aware(last_to) if last_to else None
    if last_to and last is None:
        raise ValueError(f"the last read's end {last_to!r} is not a date")
    end = now
    return min(since, end), (min(last, end) if last else None), end


def whole(call: Mapping) -> bool:
    """Whether a kept call was read whole: all its turns, and its AVA aggregates, which a call no
    AVA answered never has (monitor_conversations.no_ava: its session and turns are all of it)."""
    return bool(call.get("turnsComplete")) and (bool(call.get("metricsRead")) or no_ava(call))


def _why_kept(call: Mapping, now: datetime) -> str | None:
    """Why a call not read whole is no longer read again (TOO_OLD, TRIED), or None: it is read
    whole, or can still become whole. A start that is no time is too old to read again."""
    if whole(call):
        return None
    when = aware(call.get("started"))
    if when is None or when < now - REDO:
        return TOO_OLD
    tried = (codes.count(call.get(TRIES)) or 0) >= REDO_TRIES
    return TRIED if tried and when <= now - REDO_SETTLE else None


def redo_calls(kept: Sequence[Mapping], lane: NumberLane, now: datetime) -> list[Mapping]:
    """The calls of this lane a round reads again, the earliest first: not read whole (whole), not
    kept as read (KEPT_AS_READ), and able still to become whole (_why_kept)."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    calls = [
        call
        for call in kept
        if call.get("lane") == lane.kind
        and call.get("org") == lane.org
        and not whole(call)
        and not call.get(KEPT_AS_READ)
        and _why_kept(call, now) is None
        and aware(call.get("started")) <= now
    ]
    return sorted(calls, key=lambda call: aware(call["started"]))


def redo_span(calls: Sequence[Mapping], before: str) -> dict | None:
    """The one span a round reads again (REDO_SPAN): from the earliest of `calls` that started
    before `before` (the flows' reads read the rest) to just after the last of those that started
    within REDO_SPAN of it ended, so the read holds each of them whole. None when there is none."""
    first = aware(before)
    held = sorted((c for c in calls if (b := _began(c)) and first and b < first), key=_began)
    if not held:
        return None
    start = _began(held[0]).replace(microsecond=0)
    within = [c for c in held if _began(c) < start + REDO_SPAN]
    # an end that is no time, or before its start, reads as the start
    ends = [max(aware(c.get("ended")) or _began(c), _began(c)) for c in within]
    return {"from": start.isoformat(), "to": (max(ends) + timedelta(seconds=1)).isoformat()}


def _began(call: Mapping) -> datetime | None:
    """When a kept call started, or None when its start is no time."""
    return aware(call.get("started"))


def settled(kept: Sequence[Mapping], now: datetime) -> list[dict]:
    """The kept calls with each one not read whole that is no longer read again marked, with why
    (KEPT_AS_READ: TOO_OLD or TRIED), so the snapshot counts it for what it is: a call counted as
    it was read. A call read whole carries no mark (pure)."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    out = []
    for call in kept:
        held = {k: v for k, v in call.items() if k != KEPT_AS_READ}
        why = None if whole(call) else call.get(KEPT_AS_READ) or _why_kept(call, now)
        out.append({**held, KEPT_AS_READ: why} if why else held)
    return out


def call_lines(raw: Mapping, metrics: Mapping, *, lane: NumberLane) -> list[dict]:
    """Each finished call or chat the read found, as kept: its channel and bot result and each
    turn's codes too, so a call's timeline and how it ended can be told, each code only from its
    field's list (monitor_codes) and the values refused counted in `unknownCodes`. A session with
    no conversation (a text session played against the bot flow) and a call not yet ended are not
    kept. A call whose ids are not ids (monitor_codes.ident) is not kept: refused_ids counts
    it. Nor is a call another AVA answered (another_avas): left_to_others counts those."""
    sessions = metrics.get("sessions") or {}
    return [
        _line(call, sessions.get(call["sessionId"]), lane)
        for call in _finished(raw)
        if has_ids(call) and not another_avas(call, lane)
    ]


def another_avas(call: Mapping, lane: NumberLane) -> bool:
    """Whether another AVA than the project's answered the call: some turn names an agent, and
    none of them is one of the lane's. A bot flow can call several AVAs; such a call is not this
    project's, so it is not kept (its turns would count in the response time and the faults, and
    its ending is never read). A call no AVA answered (the caller hung up first, or a Navigator
    handled it alone: a Navigator's own turns are not an AVA's) is kept, as before."""
    turns = [t for t in call.get("turns") or [] if isinstance(t, Mapping)]
    named = [t.get("agentId") for t in turns if t.get("actionType") != NAVIGATOR_ACTION]
    agents = {a for a in named if isinstance(a, str) and a}
    return bool(agents) and not (agents & set(lane.agents))


def left_to_others(raw: Mapping, lane: NumberLane) -> int:
    """How many finished calls of a read another AVA answered (another_avas), for the notes."""
    return sum(1 for call in _finished(raw) if has_ids(call) and another_avas(call, lane))


def _finished(raw: Mapping) -> list[Mapping]:
    """The calls a read found that can be kept: ended, with a session and a conversation."""
    calls = [c for c in raw.get("calls") or [] if isinstance(c, Mapping)]
    return [c for c in calls if c.get("sessionId") and c.get("conversationId") and c.get("ended")]


def has_ids(call: Mapping) -> bool:
    """Whether a call's session and conversation ids are ids (monitor_codes.ident): a call or a
    kept line that fails is never kept."""
    return all(codes.ident(call.get(key)) for key in ("sessionId", "conversationId"))


def refused_ids(raw: Mapping) -> int:
    """How many calls of a read call_lines refused for their ids, for the snapshot's notes."""
    return sum(1 for call in _finished(raw) if not has_ids(call))


def _line(call: Mapping, held: Mapping | None, lane: NumberLane) -> dict:
    """One call as kept, from the read's call and its session in the AVA aggregates (`held`,
    None when they had none)."""
    turns = call.get("turns") or []
    own, n_call = codes.call(call)
    exits, n_exits = codes.exits((held or {}).get("exits") or [])
    guards, n_guards = codes.guardrails((held or {}).get("guardrails") or [])
    kept = [_turn(t, lane) for t in turns]
    return {
        "sessionId": call["sessionId"],
        "conversationId": call["conversationId"],
        "lane": lane.kind,
        "org": lane.org,
        **own,
        "ava": next((ava for t in turns if (ava := _ava(t, lane))), None),
        "versions": _versions(turns, lane),
        "metricsRead": held is not None,
        "turnsComplete": call.get("turnsComplete") is True,
        "exits": exits,
        "guardrails": guards,
        "turns": [t for t, _ in kept],
        "unknownCodes": n_call + n_exits + n_guards + sum(n for _, n in kept),
    }


def _ava(turn: Mapping, lane: NumberLane) -> str | None:
    """The project's AVA key for the turn's agent, None for any other (a Navigator's)."""
    agent = turn.get("agentId")
    return lane.agents.get(agent) if isinstance(agent, str) else None


def _versions(turns: Sequence[Mapping], lane: NumberLane) -> list[str]:
    """The versions of the lane's own AVAs the call reached (not a Navigator's), numeric order."""
    found = {
        version
        for t in turns
        if t.get("agentVersion") and _ava(t, lane) and (version := codes.version(t["agentVersion"]))
    }
    return sorted(found, key=version_key)


def version_key(version: str) -> tuple:
    """The one version order: numeric part by part (9.0 before 10.0), a version that is no number
    after every numbered one."""
    try:
        return (0, tuple(int(p) for p in version.split(".")), version)
    except ValueError:
        return (1, (), version)


def _turn(turn: Mapping, lane: NumberLane) -> tuple[dict, int]:
    """A turn as kept: when and how long, whose, and Genesys's codes for it (its ask-action
    result, how the session ended on it, its guardrail count), each tool with its type and status,
    every one by its field's rule (monitor_codes.turn), and how many values it refused."""
    sent = {
        "at": turn.get("at"),
        "ms": turn.get("ms"),
        "result": turn.get("result"),
        "end": turn.get("end"),
        "guardrails": turn.get("guardrails"),
        "version": turn.get("agentVersion"),
    }
    held, refused = codes.turn(sent, turn.get("tools") or [])
    whose = {
        "caller": bool(turn.get("callerSpoke")),
        "navigator": turn.get("actionType") == NAVIGATOR_ACTION,
        "ava": _ava(turn, lane),
    }
    return {**held, **whose}, refused


def merged(
    kept: Sequence[Mapping], new: Sequence[Mapping], *, tried: bool = True
) -> tuple[list[dict], int]:
    """The kept calls with the new ones added, one line a session. A kept call takes a new read of
    it that holds more (its metrics, or all its turns, where the kept line lacked them); any other
    repeat is dropped. Each call this read found that is still not whole counts one more read
    (TRIES, once a round, carried across a replaced line), unless `tried` is false: a read whose
    AVA aggregates failed told nothing of whether Genesys would add to it. Returns the lines and
    how many calls were new."""
    out = [dict(c) for c in kept]
    where = {c["sessionId"]: i for i, c in enumerate(out)}
    added = 0
    for call in new:
        at = where.get(call["sessionId"])
        if at is None:
            where[call["sessionId"]] = len(out)
            out.append(dict(call))
            added += 1
        elif _better(out[at], call):
            out[at] = {**call, **_carried(out[at])}
    if tried:
        for session in dict.fromkeys(call["sessionId"] for call in new):
            line = out[where[session]]
            if not whole(line):
                out[where[session]] = {**line, TRIES: (codes.count(line.get(TRIES)) or 0) + 1}
    return out, added


def _carried(held: Mapping) -> dict:
    """What a kept line keeps when a better read replaces it: its reads and its mark."""
    return {k: held[k] for k in (TRIES, KEPT_AS_READ) if held.get(k) is not None}


def _better(held: Mapping, read: Mapping) -> bool:
    """Whether a new read of a kept call replaces it. The later read holds what Genesys has now
    (an ending its aggregates did not have yet when the call was first read), so it wins unless
    it holds less: its metrics or its whole turns lost, fewer turns, or fewer exits."""
    keeps = (read.get("metricsRead") or not held.get("metricsRead")) and (
        read.get("turnsComplete") or not held.get("turnsComplete")
    )
    # a line with no codes gains them from a re-read; one that drops a code the kept line holds
    # loses something and does not replace it
    codes = all(read.get(key) is not None for key in CALL_CODES if held.get(key) is not None)
    return bool(
        keeps
        and codes
        and len(read.get("turns") or []) >= len(held.get("turns") or [])
        and _exit_count(read) >= _exit_count(held)
    )


def _exit_count(call: Mapping) -> int:
    return sum(int(e.get("count") or 0) for e in call.get("exits") or [] if isinstance(e, Mapping))


def read(folder: Path) -> list[dict]:
    """The kept calls, or [] before the first. A line that is not a call stops the read, naming
    it: the file is written whole, so a broken line means someone changed it."""
    held = path(folder)
    if not held.is_file():
        return []
    calls = []
    for number, text in enumerate(held.read_text(encoding="utf-8").splitlines(), start=1):
        if not text.strip():
            continue
        try:
            call = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"{held} line {number} is not a kept call: {exc}") from None
        if not isinstance(call, dict) or not call.get("sessionId"):
            raise ValueError(f"{held} line {number} is not a kept call")
        calls.append(call)
    return calls


def write(folder: Path, calls: Sequence[Mapping]) -> Path:
    """Write the kept calls whole, oldest first, through a temp file beside it."""
    ordered = sorted(calls, key=lambda c: str(c.get("started") or ""))
    text = "".join(json.dumps(call, sort_keys=True) + "\n" for call in ordered)
    return _write_whole(path(folder), text)


def _write_whole(target: Path, text: str) -> Path:
    """Write `text` to `target` whole and on disk (durable): the file cannot be rebuilt, so a
    reader never sees half of it, a failure leaves none and a power loss leaves the old one or the
    new one."""
    target.parent.mkdir(parents=True, exist_ok=True)
    return write_whole(target, text)


@contextmanager
def one_snapshot(folder: Path) -> Iterator[None]:
    """One snapshot of the project in `folder` at a time, from before its read state is loaded
    until the snapshot is written: `monitor`, a `--watch` round and the page's Refresh share the
    kept calls and the read state, so a second waits for the first and says so on stderr. A lock
    of its own under `.state/`: an advisory flock the system releases however its holder
    ends."""
    lock = folder / SNAPSHOT_LOCK
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(
                "another snapshot of this project is running: this one waits for it",
                file=sys.stderr,
            )
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing it lets the lock go


# ---- where each lane's read stands (beside the calls, never in monitor.json) ----


def state_path(folder: Path) -> Path:
    return folder / STATE_DIR / STATE_FILE


def _key(lane: NumberLane) -> str:
    return f"{lane.kind}:{lane.org}"


def _states(folder: Path) -> dict:
    held = state_path(folder)
    if not held.is_file():
        return {}
    try:
        states = json.loads(held.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{held} is not the Monitor's read state: {exc}") from None
    if not isinstance(states, dict) or not all(_is_state(v) for v in states.values()):
        raise ValueError(f"{held} is not the Monitor's read state")
    return states


def _is_state(value: object) -> bool:
    return (
        isinstance(value, dict)
        and (value.get("to") is None or isinstance(value["to"], str))
        and (value.get("read") is None or isinstance(value["read"], str))
        and isinstance(value.get("gaps"), list)
        and all(_is_gap(g) for g in value["gaps"])
        and (value.get("flows") is None or _is_points(value["flows"]))
    )


def _is_points(flows: object) -> bool:
    """Each flow's own point: {flow: {to, read}}, both times."""
    return isinstance(flows, dict) and all(
        isinstance(flow, str)
        and isinstance(point, dict)
        and isinstance(point.get("to"), str)
        and isinstance(point.get("read"), str)
        for flow, point in flows.items()
    )


def _is_gap(gap: object) -> bool:
    """A part not read: from, to, and why when it is not Genesys's retention (a span cut even at
    the floor)."""
    return (
        isinstance(gap, dict)
        and bool(gap.get("from"))
        and bool(gap.get("to"))
        and (gap.get("why") is None or isinstance(gap["why"], str))
    )


def read_state(folder: Path, lane: NumberLane) -> dict:
    """The lane's read state: where its last read ended (`to`, None before the first), when that
    read ran (`read`), the parts not read (`gaps`) and each flow's own point (`flows`: {flow:
    {to, read}}; flow_point). A file that is not one stops the read, naming it."""
    held = _states(folder).get(_key(lane))
    return _copy(held) if held else _fresh()


def write_state(folder: Path, lane: NumberLane, state: Mapping) -> Path:
    """Keep the lane's state beside the other lanes', the file written whole."""
    states = {**_states(folder), _key(lane): _copy(state)}
    return _write_whole(state_path(folder), json.dumps(states, indent=2) + "\n")


def forget_state(folder: Path, lane: NumberLane) -> bool:
    """Drop the lane's read state, so its next snapshot reads every flow from the lane's start
    again (kept calls are told apart by session id, so none is kept twice). True when there was
    one. For a lane whose start moved earlier: its flows' read points lie after the new start,
    and the span between would be claimed and never read."""
    states = _states(folder)
    if _key(lane) not in states:
        return False
    del states[_key(lane)]
    _write_whole(state_path(folder), json.dumps(states, indent=2) + "\n")
    return True


def _copy(state: Mapping) -> dict:
    """A lane's state as kept: `read` and `flows` only when it has them."""
    ran = {"read": state["read"]} if state.get("read") else {}
    flows = state.get("flows")
    points = {"flows": {f: dict(p) for f, p in flows.items()}} if flows is not None else {}
    return {"to": state["to"], **ran, "gaps": [dict(g) for g in state["gaps"]], **points}


def flow_point(state: Mapping, flow: str) -> tuple[str | None, str | None]:
    """Where `flow`'s last read ended and when it ran: each flow has its own point, so a flow
    that could not be read is read from where it stopped while the others move on. A state that
    holds one point a lane gives it to every flow. A flow new to a state with points per flow
    has none, so it is read from the lane's start."""
    flows = state.get("flows")
    if not isinstance(flows, Mapping):
        return state.get("to"), state.get("read")
    held = flows.get(flow) or {}
    return held.get("to"), held.get("read")


def windows(
    lane: NumberLane, state: Mapping, now: datetime, *, redo: Sequence[Mapping] = ()
) -> tuple[dict, dict[str, dict]]:
    """A snapshot's windows: the lane's span (its window metrics read, the snapshot's from and
    to), and each flow's own window from its point (flow_point, read_window), never pulled back
    by a call to read again: those (`redo`, redo_calls) are read apart, after, in the one span
    `redo` names (redo_span, None when there is none). The span starts at the earliest of them
    all. Its gap is None: each flow's window names its own."""
    flows = {}
    for flow in lane.flows:
        to, ran = flow_point(state, flow)
        flows[flow] = read_window(lane.since, to, now, last_read=ran)
    point, ran = state.get("to"), state.get("read")
    lane_window = read_window(lane.since, point, now, last_read=ran)
    start = min([lane_window["from"], *(w["from"] for w in flows.values())], key=_when)
    again = redo_span(redo, start)
    start = min(start, again["from"], key=_when) if again else start
    return {"from": start, "to": lane_window["to"], "gap": None, "redo": again}, flows


def _fresh() -> dict:
    return {"to": None, "gaps": []}


def next_state(state: Mapping, window: Mapping, cut: bool) -> dict:
    """The state after a read of `window` (pure). A normal read moves `to` to the window's end; a
    cut read (the read stopped at its page limit) leaves it where it was, so the next read
    starts from the same point and nothing between is skipped. Either way the window's gap (the
    part past Genesys's retention) is added, merged with any gap it overlaps or repeats."""
    gaps = [dict(g) for g in state.get("gaps") or []]
    if window.get("gap"):
        gaps.append(dict(window["gap"]))
    return {"to": state.get("to") if cut else window["to"], "gaps": merged_gaps(gaps)}


def after_read(
    state: Mapping, windows: Mapping[str, Mapping], flows: Mapping[str, Mapping], *, ran: str
) -> dict:
    """The lane's state after its flows' reads in spans, run at `ran` (pure). Each flow's point
    moves to where its read reached, never back; a flow not read this time keeps its own point, so
    when it can be read again it is read from there. `read` is when the read that moved a point ran
    (read_window's OVERLAP). The lane's `to` is the earliest point, so a reader that knows one point
    a lane reads from there, never later. Each window's gap (past Genesys's retention) and each span
    cut even at the floor join the gaps. Before any flow was read the state stays as it was."""
    points = {f: dict(p) for f, p in (state.get("flows") or {}).items()}
    for flow, got in flows.items():
        was, read = flow_point(state, flow)
        to = _later(was, got.get("to"))
        if to is not None:
            points[flow] = {"to": to, "read": ran if to != was else (read or was)}
    gaps = merged_gaps(
        [
            *(state.get("gaps") or []),
            *(w["gap"] for w in windows.values() if w.get("gap")),
            *(gap for got in flows.values() for gap in got.get("gaps") or []),
        ]
    )
    if not points:
        return {**_copy(state), "gaps": gaps}
    earliest = min((p["to"] for p in points.values()), key=_when)
    return {"to": earliest, "gaps": gaps, "flows": points}


def _later(one: str | None, other: str | None) -> str | None:
    """The later of two times, either None."""
    if one is None or other is None:
        return other if one is None else one
    return other if _when(other) > _when(one) else one


def _when(text: object) -> datetime:
    return aware(text) or datetime.min.replace(tzinfo=UTC)


def merged_gaps(gaps: Sequence[Mapping]) -> list[dict]:
    """The gaps in time order, any of one kind that overlap or touch made one: Genesys's
    retention's (no `why`) and the spans cut even at the floor (`why`) stay apart, since the page
    says each in its own words."""
    out: list[dict] = []
    for why in dict.fromkeys(g.get("why") for g in gaps):
        out += _merged_kind([g for g in gaps if g.get("why") == why], why)
    return sorted(out, key=lambda g: (_when(g["from"]), g.get("why") or ""))


def _merged_kind(gaps: Sequence[Mapping], why: str | None) -> list[dict]:
    out: list[dict] = []
    for gap in sorted(gaps, key=lambda g: _when(g["from"])):
        last = out[-1] if out else None
        if last is None or _when(gap["from"]) > _when(last["to"]):
            out.append({"from": gap["from"], "to": gap["to"], **({"why": why} if why else {})})
        elif _when(gap["to"]) > _when(last["to"]):
            last["to"] = gap["to"]
    return out
