"""The Monitor's Contained and faults readings, its six lamps and its status: Healthy, Watch or
Act, one sentence on why, and where to look. Every sentence speaks only of what was read, and an
unread reading is never Healthy. The targets are advisory: they change nothing but these words."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from testing_harness import endings, evidence
from testing_harness.monitor_conversations import (
    ENDED_DROPPED,
    ENDED_ERROR,
    ENDED_GUARDRAIL,
    ENDED_HUNG_UP,
    ENDED_TRANSFERRED,
    ENDED_UNREAD,
    counted_ones,
    down_by_source,
    ending,
    exits_unread,
    read_ones,
    tool_rows,
)
from testing_harness.monitor_lane import aware, day
from testing_harness.monitor_timing import (
    LONG_TURN_MS,
    RATE_MIN,
    SLOW_SHARE_LIT,
    WHERE,
    duration,
    on_target,
    slow_share_lit,
)

FAULTS_TARGET = 0
FAULT_KINDS = frozenset({evidence.TOOL_FAILED, evidence.ERROR_EXIT})
LIT, CLEAR, UNREAD = "lit", "clear", "unread"
LIVE_LAMPS = (
    "tool-failures",
    "error-exits",
    "guardrails",
    "slow-turns",
    "org-limits",
    "genesys-status",
)
HEALTHY, WATCH, ACT = "Healthy", "Watch", "Act"
# the guardrails lamp's value is a floor (evidence.guardrail_firings)
GUARDRAILS_FLOOR = "at least: a guardrail Genesys listed without its turns counts as one firing"
STATUS_NEXT = "See status.mypurecloud.com for the incident."
FAULTS_NEXT_ACT = "Open Faults below: each failure with its call."
FAULTS_NEXT = "Open Faults below: each failure with its conversation, for the Data Action's owner."
SLOWEST_NEXT = "Open Response time below for the slowest turns."
UNREAD_NEXT = "Open Conversations below: each says how it ended, or that it was not recorded."


def faults(conversations: Sequence[Mapping]) -> dict:
    """The conversations where something broke (a tool failed or the AVA exited with an error),
    among those whose metrics were read; `unread` says how many were not, `exitsUnread` how many
    calls had no exits read (their error exits are not counted)."""
    read = read_ones(conversations)
    broken = [c for c in read if any(s.get("kind") in FAULT_KINDS for s in c["signals"])]
    return {
        "calls": len(broken),
        "of": len(read),
        "unread": _unread_count(conversations),
        # a call's tool faults come from its turns, but its error exits only from the AVA
        # aggregates: a call whose exits were not read cannot have had one counted
        "exitsUnread": exits_unread(conversations),
        "simulated": 0,  # every call here is a real one: the key stays for the page that reads it
        "target": FAULTS_TARGET,
    }


def _unread_count(conversations: Sequence[Mapping]) -> int:
    """How many conversations had no Genesys metrics read."""
    return sum(1 for c in conversations if not c["observed"])


CONTAINED_TARGET = 70  # an advisory target
RATE_MIN_CALLS = RATE_MIN  # a rate only from this many; under it, a count
NOTHING_READ = "nothing read"  # a share of nothing: no call, or none whose ending was read
ACT_ERROR_WINDOW = timedelta(hours=1)  # an error exit this recent is callers failing now
ACT_DOWN_WINDOW = timedelta(minutes=15)  # a tool failing on every call this recent is down
CONTAINED_NEXT = "Open Contained below: the calls by day and how each ended."
# containment is judged against its target only from RATE_MIN_CALLS calls
CONTAINED_JUDGED = f"the {CONTAINED_TARGET}% target is judged from {RATE_MIN_CALLS} calls"
NO_CALL_YET = "No call was read in this window yet."
# A route that stops delivering calls: on a Production lane, no call in the last hour where the
# same hour a week before had at least RATE_MIN_CALLS is Watch
TRAFFIC_LANE = "production"
TRAFFIC_SPAN = timedelta(hours=1)  # the last hour before the snapshot
TRAFFIC_WEEK = timedelta(days=7)  # set beside the same hour a week before
TRAFFIC_MIN = RATE_MIN_CALLS  # judged only when that hour had at least this many calls
TRAFFIC_SAID = "No call in the last hour; the same hour a week before had {}."
TRAFFIC_NEXT = (
    "Check that the number still reaches the AVA's flow; Over time below has the calls by day."
)


def percent(count: int, of: int) -> int | None:
    """The share as a whole percent, rounded once, half up (12.5% is 13%), as the Monitor's other
    numbers round; None of nothing."""
    if not of:
        return None
    return int((Decimal(100 * count) / Decimal(of)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def share(count: int, of: int) -> dict:
    """A share as the Monitor says it: under RATE_MIN_CALLS a count, "3 of 4", because a percent
    of a handful cannot be defended; from it a rate with its count, "75% (15 of 20)"; of nothing,
    NOTHING_READ. `rate` is the percent only from RATE_MIN_CALLS, else None."""
    if not of:
        return {"count": count, "of": of, "rate": None, "said": NOTHING_READ}
    rate = percent(count, of) if of >= RATE_MIN_CALLS else None
    said = f"{count} of {of}" if rate is None else f"{rate}% ({count} of {of})"
    return {"count": count, "of": of, "rate": rate, "said": said}


def contained(conversations: Sequence[Mapping]) -> dict:
    """The first reading: the calls whose exits were read that the AVA held: not transferred (by
    the AVA's Escalation or the bot flow's own transfer), not in error, not closed by a guardrail
    and not dropped by the bot flow, each of those named apart (`guardrailExits`, `dropped`). A
    caller who hangs up reads like one who was helped, so hang-ups count as contained and are
    named. A call whose endings were not read (`exitsRead` false: its ending is "not recorded")
    is left out of the share and counted as unread. `rate` and `said` are the share's; `value`,
    the percent the tape draws, is the rate: None under RATE_MIN_CALLS calls, so nothing judges,
    compares or prints a percent of a handful. `judged` says the rule in words."""
    counted = counted_ones(conversations)
    ended = Counter(ending(c) for c in counted)
    judged = sum(ended.values()) - ended[ENDED_UNREAD]
    texts = sum(1 for c in counted if c.get("source") == TEXT and ending(c) != ENDED_UNREAD)
    held = sum(n for said, n in ended.items() if endings.held(said))  # the one containment rule
    told = share(held, judged)
    return {
        "kind": "contained",
        "count": held,
        "of": judged,
        "value": told["rate"],
        "rate": told["rate"],
        "said": told["said"],
        "target": CONTAINED_TARGET,
        "judged": CONTAINED_JUDGED,
        "hungUp": ended[ENDED_HUNG_UP],
        "transferred": ended[ENDED_TRANSFERRED],
        "errors": ended[ENDED_ERROR],
        "guardrailExits": ended[ENDED_GUARDRAIL],
        "dropped": ended[ENDED_DROPPED],
        "unread": ended[ENDED_UNREAD] + _unread_count(conversations),
        "texts": texts,
    }


TEXT = "chat"  # a conversation's source when it is a text session (monitor_timing.SOURCE_CHAT)


def judged_percent(outcome: Mapping) -> int | None:
    """The percent the Contained reading is judged against its target and compared by: only from
    RATE_MIN_CALLS calls, else None. It reads `of`, so no percent of a handful is ever judged or
    compared."""
    return outcome.get("value") if (outcome.get("of") or 0) >= RATE_MIN_CALLS else None


def counted_noun(outcome: Mapping) -> str:
    """What the Contained reading counts, as a noun: calls, texts (Messenger and SMS sessions on
    the lane's bot flow, which are no calls), or conversations with how many of each when it
    holds both."""
    of, texts = outcome["of"], outcome.get("texts") or 0
    if not texts:
        return "call" if of == 1 else "calls"
    if texts == of:
        return "text conversation" if of == 1 else "text conversations"
    calls = of - texts
    both = f"{calls} call{'' if calls == 1 else 's'}, {texts} text{'' if texts == 1 else 's'}"
    return f"conversations ({both})"


def contained_said(outcome: Mapping) -> str:
    """Containment in the one wording the status and the printed line share: the share's words,
    "96% (22 of 23) calls contained" or "2 of 3 calls contained"; one call is one call, and texts
    are said as texts (counted_noun)."""
    return f"{share(outcome['count'], outcome['of'])['said']} {counted_noun(outcome)} contained"


def contained_words(outcome: Mapping) -> str:
    """Containment as the status says it (contained_said): from RATE_MIN_CALLS calls the rate
    with its count; under it the count and the rule, "2 of 3 calls contained (the 70% target is
    judged from 20 calls)"."""
    said = contained_said(outcome)
    return said if judged_percent(outcome) is not None else f"{said} ({CONTAINED_JUDGED})"


def live_lamps(
    conversations: Sequence[Mapping],
    stats: Sequence[Mapping],
    limits: dict,
    genesys: dict,
    metrics_why: str | None = None,
) -> list[dict]:
    """The six lamps: the calls' own (tool failures and slow turns from the reporting turns, the
    guardrails and error exits from the aggregates, only for the calls whose exits were read),
    and the two the org reads light. `metrics_why` is why the window's metrics were not read,
    when the read said."""
    lamps = {
        "tool-failures": _tool_failures(conversations),
        "error-exits": _call_error_exits(conversations, metrics_why),
        "guardrails": _call_guardrails(conversations),
        "slow-turns": _slow_turns(stats),
        "org-limits": limits,
        "genesys-status": genesys,
    }
    return [lamps[key] for key in LIVE_LAMPS]


def _tool_failures(conversations: Sequence[Mapping]) -> dict:
    """The tool calls that did not succeed (evidence.tool_faults), over the calls whose metrics
    were read; unread, saying why, with no call to judge."""
    lamp = {"key": "tool-failures", "label": "Tool failures"}
    read = read_ones(conversations)
    if not read:
        why = (
            "no conversation had its Genesys metrics read" if conversations else "no call to judge"
        )
        return {**lamp, "value": "n/a", "state": UNREAD, "why": why}
    n = sum(1 for c in read for s in c["signals"] if s.get("kind") == evidence.TOOL_FAILED)
    out = {**lamp, "value": str(n), "state": LIT if n else CLEAR}
    unread = _unread_count(conversations)
    return {**out, "note": f"not read for {unread}"} if unread else out


def _call_error_exits(conversations: Sequence[Mapping], metrics_why: str | None) -> dict:
    """The calls that ended in error (an Error exit, or the bot flow's Error category). Exits
    come only from the aggregates, so a call whose exits were not read may still be counted by its
    category; with none counted and no exits read at all, the lamp is unread, never zero."""
    lamp = {"key": "error-exits", "label": "Error exits"}
    if not conversations:
        return {**lamp, "value": "n/a", "state": UNREAD, "why": "no call to judge"}
    errors = sum(1 for c in conversations if _has(c, evidence.ERROR_EXIT))
    unread = exits_unread(conversations)
    if conversations and unread == len(conversations) and not errors:
        why = "the window metrics were not read"
        why += f" ({metrics_why})" if metrics_why else ""
        return {**lamp, "value": "n/a", "state": UNREAD, "why": why}
    out = {**lamp, "value": str(errors), "state": LIT if errors else CLEAR}
    return {**out, "note": f"not read for {unread}"} if unread else out


def _has(conversation: Mapping, kind: str) -> bool:
    return any(s.get("kind") == kind for s in conversation["signals"])


def _call_guardrails(conversations: Sequence[Mapping]) -> dict:
    """Guardrails come from the aggregates, so only the calls whose exits were read count."""
    read = [c for c in read_ones(conversations) if c.get("exitsRead") is not False]
    lamp = {"key": "guardrails", "label": "Guardrails", "where": "on calls"}
    if not read:
        return {**lamp, "value": "n/a", "state": UNREAD, "why": "no call had its metrics read"}
    return _fired(lamp, read, f"on calls ({len(read)})")


def _fired(lamp: Mapping, read: Sequence[Mapping], note: str) -> dict:
    """A guardrails lamp over the conversations read: how often a guardrail fired
    (evidence.guardrail_firings: a category on a turn is one firing), lit when one did. `floor`
    when a guardrail was listed without its turns, so the number is at least that, said in the
    note; the status says "at least" too."""
    each = [evidence.guardrail_firings(c["metrics"], c["signals"]) for c in read]
    n, floor = sum(fired for fired, _ in each), any(at_least for _, at_least in each)
    out = {**lamp, "value": str(n), "state": LIT if n else CLEAR, "note": note}
    return {**out, "floor": True, "note": f"{note}; {GUARDRAILS_FLOOR}"} if floor else out


def traffic(lane: str, conversations: Sequence[Mapping], taken_at: datetime) -> dict | None:
    """How many of a Production lane's kept calls started in the last hour, and in the same hour
    a week before, each by its start (`at`); None on any other lane. A call with no readable
    start counts in neither. An hour the lane did not read holds no call, so it can only keep the
    check from judging, never make it say the calls stopped."""
    if lane != TRAFFIC_LANE:
        return None
    hour = taken_at - TRAFFIC_SPAN
    return {
        "lastHour": _started_in(conversations, hour),
        "weekBefore": _started_in(conversations, hour - TRAFFIC_WEEK),
    }


def _started_in(conversations: Sequence[Mapping], start: datetime) -> int:
    end = start + TRAFFIC_SPAN
    return sum(1 for c in conversations if (when := aware(c.get("at"))) and start <= when < end)


def _traffic_issue(counts: Mapping | None, notes: Sequence[str]) -> tuple[str, str] | None:
    """Watch's sentence when no call came in the last hour though the same hour a week before had
    at least TRAFFIC_MIN; None otherwise, and when the read left something out (it says so)."""
    if not counts or notes or counts["lastHour"] or counts["weekBefore"] < TRAFFIC_MIN:
        return None
    return TRAFFIC_SAID.format(counts["weekBefore"]), TRAFFIC_NEXT


def live_status(
    readings: Mapping,
    lamp_list: Sequence[Mapping],
    conversations: Sequence[Mapping],
    stats: Sequence[Mapping],
    taken_at: datetime,
    window: Mapping | None = None,
    counts: Mapping | None = None,
) -> dict:
    """Healthy, Watch or Act: Act when callers fail now (an error exit in the last hour, a tool
    failing on every call of at least two callers in the last 15 minutes, an incident in the
    region), Watch for a reading off target, a lit lamp, calls whose endings were not read, or no
    call read yet, Healthy otherwise. Nothing read is never Healthy. The `window` says what the
    read left out (a read cut at its page limit, a read that stopped): Watch, named. `counts`
    (traffic) are a Production lane's calls in the last hour and the same hour a week before:
    none now where that hour had at least TRAFFIC_MIN is Watch, said first."""
    lamp = {x["key"]: x for x in lamp_list}
    notes = window_notes(window or {})
    if not conversations:
        return {"word": WATCH, "why": " ".join([_none_said(window or {}), *notes]), "next": None}
    act = _act(lamp, conversations, taken_at)
    if act:
        return act
    issues = _issues(readings, lamp, conversations, stats)
    if lamp["error-exits"]["state"] == LIT:  # an error exit, none in the last hour: Watch
        n = int(lamp["error-exits"]["value"])
        said = f"The AVA ended {_count(n, 'call')} with an error, none in the last hour."
        issues.insert(0, (said, FAULTS_NEXT))
    stopped = _traffic_issue(counts, notes)
    if stopped:
        issues.insert(0, stopped)
    out = readings["outcome"]
    if not out["of"]:
        said = (
            f"No call's ending was read ({_count(len(conversations), 'call')}): containment and "
            "error exits are not known."
        )
        issues.insert(0, (said, UNREAD_NEXT))
    issues += [(note, None) for note in notes]
    if lamp["org-limits"]["state"] == LIT:
        said = f"The busiest minute took {lamp['org-limits']['value']} of the org's AVA turn limit."
        issues.append((said, "Raise the limit before more traffic (a Genesys support request)."))
    if issues and out["of"] and judged_percent(out) is None:  # a count: said, never judged
        issues.append((f"{contained_words(out)}.", None))
    if not issues:
        return {
            "word": HEALTHY,
            "why": _healthy_calls(readings, conversations, stats),
            "next": None,
        }
    where = next((n for _, n in issues if n), None)
    return {"word": WATCH, "why": " ".join(s for s, _ in issues), "next": where}


CUT_SAID = "The read stopped at its page limit; not every call in this window was read."


def window_notes(window: Mapping) -> list[str]:
    """What the read left out, in words: what the snapshot's reads left (`unread`, the reads' own
    sentences: a span cut even at the floor, reads stopped at their cap, a read that failed part
    way), or a cut read alone."""
    unread = [str(note) for note in window.get("unread") or [] if note]
    if window.get("cut") and not unread:
        return [CUT_SAID]
    return unread


def _none_said(window: Mapping) -> str:
    """Why there is no call to judge: none was kept, or none falls in the window."""
    kept = window.get("calls") or 0
    if not kept:
        return NO_CALL_YET
    latest = aware(window.get("latest"))
    if window.get("lane") == "production":
        last = f", the latest on {day(latest.isoformat())}" if latest else ""
        return f"No call in the last 24 hours ({kept} kept{last})."
    return f"No kept call ({kept}) is dated from the lane's start."


def _act(lamp: Mapping, conversations: Sequence[Mapping], taken_at: datetime) -> dict | None:
    """Act's sentences, or None: callers failing now."""
    recent = [c for c in read_ones(conversations) if _since(c, taken_at - ACT_ERROR_WINDOW)]
    errors = sum(1 for c in recent if _has(c, evidence.ERROR_EXIT))
    lately = read_ones([c for c in conversations if _since(c, taken_at - ACT_DOWN_WINDOW)])
    down = down_by_source(lately)  # callers failing now, not one caller
    why = [_down_said(down, lately, "in the last 15 minutes")] if down else []
    if errors:
        why.append(f"The AVA ended {_count(errors, 'call')} with an error in the last hour.")
    incident = lamp["genesys-status"]["state"] == LIT
    if incident:
        said = lamp["genesys-status"]["value"].lower()
        why.append(f"Genesys reports {said} for AVAs in the region.")
    if not why:
        return None
    where = STATUS_NEXT if incident and not (down or errors) else FAULTS_NEXT_ACT
    return {"word": ACT, "why": " ".join(why), "next": where}


def _since(conversation: Mapping, start: datetime) -> bool:
    when = aware(conversation.get("at"))
    return when is not None and when >= start


def _healthy_calls(
    readings: Mapping, conversations: Sequence[Mapping], stats: Sequence[Mapping]
) -> str:
    out = readings["outcome"]
    timed = readings["response"].get("valueMs") is not None
    said = (
        _healthy_timing(stats, _untimed(conversations, stats)) if timed else "Turns were not timed."
    )
    unread = out.get("unread") or 0
    unsaid = f" {_unread_calls(unread)}" if unread else ""
    return f"{contained_words(out)}, and nothing failed in what was read.{unsaid} {said}"


def _unread_calls(n: int) -> str:
    return "1 call's ending was not read." if n == 1 else f"{n} calls' endings were not read."


def _slow_turns(stats: Sequence[Mapping]) -> dict:
    """The share of timed turns over their limit (3 s, or 6 s when the turn called a tool), per
    source, said as a share (a count under RATE_MIN_CALLS turns): it lights when a source is off
    target by the one rule (monitor_timing.on_target: its share over 5% from 20 turns, or any
    turn over 10 s at any n). The value is the highest share, with the source it is of; the note
    gives each other source's, so no share is said twice (none with one source)."""
    if not stats:
        return {
            "key": "slow-turns",
            "label": "Slow turns",
            "value": "n/a",
            "state": UNREAD,
            "why": "no turn was timed",
        }
    worst = max(stats, key=lambda s: s["slowShare"])
    lit = any(not on_target(s) for s in stats)
    others = [s for s in stats if s is not worst]
    note = ", ".join(f"{WHERE[s['source']]} {share(s['slow'], s['turns'])['said']}" for s in others)
    return {
        "key": "slow-turns",
        "label": "Slow turns",
        "value": share(worst["slow"], worst["turns"])["said"],
        "source": worst["source"],
        "valueWhere": WHERE[worst["source"]],
        "state": LIT if lit else CLEAR,
        **({"note": note} if note else {}),
    }


def _down_said(down: Mapping[str, Sequence[str]], read: Sequence[Mapping], within: str = "") -> str:
    """'A failed on every tool call on a call.' for each source with a tool down, and when
    (`within`: 'in the last 15 minutes') where the reading is of a recent stretch."""
    when = f" {within}" if within else ""
    return " ".join(
        f"{_names(names)} {_fault_verb(read, names, source)} on every tool call "
        f"{WHERE[source]}{when}."
        for source, names in down.items()
    )


def _fault_verb(
    read: Sequence[Mapping], names: Sequence[str] | None = None, source: str | None = None
) -> str:
    """What the tool faults did, from their reasons (evidence.tool_faults): 'timed out' when every
    one answered too late, 'failed or timed out' when some did, else 'failed'."""
    late = [
        f["reason"] == evidence.TIMED_OUT
        for c in read
        if source is None or c["source"] == source
        for f in c["faults"]
        if names is None or (f.get("tool") or "a tool") in names
    ]
    if late and all(late):
        return "timed out"
    return "failed or timed out" if any(late) else "failed"


def _untimed(conversations: Sequence[Mapping], stats: Sequence[Mapping]) -> int:
    """Caller turns the org did not time: the conversations' less the ones the sources timed."""
    spoken = sum(1 for c in conversations for t in c["turns"] if evidence.is_caller_turn(t))
    return spoken - sum(s["turns"] for s in stats)


def _healthy_timing(stats: Sequence[Mapping], untimed: int = 0) -> str:
    """Healthy's last sentences: how many turns each source timed that were on time, how long the
    slowest took where a turn was over its limit (never hidden by being rare), and how many caller
    turns were not timed at all (the sentence never speaks for them)."""
    sentences = []
    on_time = [
        f"{s['turns']} turn{'' if s['turns'] == 1 else 's'} timed {WHERE[s['source']]}"
        for s in stats
        if not s["slow"]
    ]
    if on_time:
        sentences.append(f"On time: {_names(on_time)}.")
    slow = [f"{duration(s['slowestMs'])} {WHERE[s['source']]}" for s in stats if s["slow"]]
    if slow:
        sentences.append(f"The slowest turn took {_names(slow)}.")
    if untimed:
        was = "was" if untimed == 1 else "were"
        sentences.append(f"{untimed} caller turn{'' if untimed == 1 else 's'} {was} not timed.")
    return " ".join(sentences)


def _failed_where(conversations: Sequence[Mapping]) -> tuple[list[str], list[str]]:
    """The tools with a failed call (evidence.tool_faults) and the sources where they failed."""
    names = sorted({name for (name, _), row in tool_rows(conversations).items() if row["failed"]})
    sources = sorted(
        {
            c["source"]
            for c in read_ones(conversations)
            if any(s.get("kind") == evidence.TOOL_FAILED for s in c["signals"])
        }
    )
    return names, [WHERE[s] for s in sources]


def _issues(
    readings: Mapping, lamp: Mapping, conversations: Sequence[Mapping], stats: Sequence[Mapping]
) -> list[tuple]:
    """What makes the status Watch, in the order it is said: (sentence, where to look). Response
    time is judged by one rule (monitor_timing.on_target), source by source."""
    found = []
    if lamp["tool-failures"]["state"] == LIT:
        names, where = _failed_where(conversations)
        n = int(lamp["tool-failures"]["value"])
        verb = _fault_verb(read_ones(conversations))
        said = f"{_names(names) if names else 'A tool'} {verb} {_times(n)}"
        found.append((f"{said} ({_names(where)})." if where else f"{said}.", FAULTS_NEXT))
    out = readings["outcome"]
    judged = judged_percent(out)  # Contained only from 20 calls: a count is never judged
    if judged is not None and judged < out["target"]:
        found.append(_outcome_issue(out))
    for s in stats:
        if s["slowestMs"] > LONG_TURN_MS:
            found.append((_long_said(s), SLOWEST_NEXT))
    if lamp["guardrails"]["state"] == LIT:
        n = int(lamp["guardrails"]["value"])
        where = lamp["guardrails"].get("where", "on calls")
        times = f"at least {_times(n)}" if lamp["guardrails"].get("floor") else _times(n)
        found.append((f"A guardrail fired {times} {where}.", "Open Faults below for where."))
    for s in stats:
        if slow_share_lit(s):  # a share judged from 20 turns (monitor_timing.slow_share_lit)
            said = f"More than {SLOW_SHARE_LIT:.0%} of turns {WHERE[s['source']]} were slow."
            found.append((said, SLOWEST_NEXT))
    return found


def _outcome_issue(out: Mapping) -> tuple[str, str]:
    held = share(out["count"], out["of"])["said"]
    said = f"{held} {counted_noun(out)} were contained, under the {out['target']}% target."
    return said, CONTAINED_NEXT


def _long_said(stat: Mapping) -> str:
    """How many turns took over LONG_TURN_MS in a source, and the slowest one's time."""
    where, slowest = WHERE[stat["source"]], duration(stat["slowestMs"])
    if stat["overLong"] == 1:
        return f"One turn took {slowest} {where}."
    over = f"over {LONG_TURN_MS // 1000} s"
    return f"{stat['overLong']} turns took {over} {where}, the slowest {slowest}."


def _names(names: Sequence[str]) -> str:
    """'A', 'A and B', 'A, B and C'."""
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else "s")
