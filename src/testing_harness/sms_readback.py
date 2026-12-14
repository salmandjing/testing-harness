"""An SMS round's conversations read back from Architect's history, once the round is played
(sms-read): found by conversation instead of by session.

list_bot_flow_calls over the round's interval names the bot flow's sessions with their
conversationId; a session's id is the bot flow's execution id, so get_flow_execution returns its
history, and sms_path reads the AVA's turns from it: each text heard, the tools with their inputs
and results, and the exit. Analytics lists a session late: a session ended by
end_message_conversation can take more than 60 s to list. So the listing is read every
LIST_PAUSE_SECONDS until every conversation's session is listed or READ_WAIT_SECONDS passed; one
still missing is a reason.

The tools, results and exit are added to the conversation's own turns, each history turn to the
conversation turn whose text it heard (matched in order, case and spacing ignored); one that heard
nothing (the AVA's own opening or a follow-up) goes with the turn before it. The conversation's
`reply`, the messages the customer got, is kept; `avaReply` is what the AVA itself said, which the
checked layer of the judge reads (sms_checks).

A session that cannot be read back is a reason (ReadBack.reason), never an AVA failure: the turns
come back as they were played."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from testing_harness import sms_path
from testing_harness.harness.client import HarnessError, ToolInvoker
from testing_harness.sms_converse import interval

HISTORY_WAIT_SECONDS = 30
LIST_PAUSE_SECONDS = 15.0
READ_WAIT_SECONDS = 900.0  # 15 minutes from the first listing (a test run took over 5)
_EXIT = "Exit"
NOT_TAKEN = "no text was taken, so there is no session to read back"
NOT_LANDED = "the session's execution history had not landed"
NO_AVA = "the conversation never reached the AVA: its execution history has no AVA call action"


@dataclass(frozen=True)
class ReadBack:
    """The conversation's turns with what the history added (as played when `reason` says why it
    could not be read), the bot flow sessions read, the AVA version they ran, the steps the
    sessions ran through, the metrics sms_path reads (None when not read) and the AVA's exit
    reason."""

    turns: tuple[dict, ...]
    session_ids: tuple[str, ...] = ()
    ava_version: str | None = None
    path: tuple[str, ...] = ()
    metrics: dict | None = None
    exit_reason: str | None = None
    reason: str | None = None


def read_round(
    invoke: ToolInvoker,
    conversations: Sequence[Mapping],
    bot_flow_id: str,
    *,
    now: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, ReadBack]:
    """Each conversation file that took a text (it has a conversationId), read back by its id:
    its turns with the tools, results and exit its bot flow session recorded, or as played with
    the reason it could not be. Waits for the listing (the module's docstring); never raises for
    a read that fails."""
    taken = [c for c in conversations if c.get("conversationId")]
    if not taken:
        return {}
    since, until = interval(taken)
    wanted = {str(c["conversationId"]) for c in taken}
    found, error = _listed(invoke, wanted, bot_flow_id, since, until, now, sleep)
    out = {}
    for held in taken:
        cid = str(held["conversationId"])
        played = tuple(held.get("turns") or ())
        if cid in found:
            out[cid] = read_back(invoke, played, found[cid])
        elif error is not None:
            out[cid] = ReadBack(
                played, reason=f"the bot flow's sessions could not be listed: {error}"
            )
        else:
            minutes = f"{READ_WAIT_SECONDS / 60:.0f} minutes"
            why = f"the bot flow listed no session for conversation {cid} within {minutes}"
            out[cid] = ReadBack(played, reason=why)
    return out


def _listed(invoke, wanted, bot_flow_id, since, until, now, sleep):
    """({conversation id: its sessions, in the order they started}, the last listing's error when
    no listing worked), listing again every LIST_PAUSE_SECONDS while one is missing, up to
    READ_WAIT_SECONDS."""
    args = {"botFlowId": bot_flow_id, "since": since, "until": until}
    started = now()
    found: dict[str, list[Mapping]] = {}
    error: str | None = None
    listed_once = False
    while True:
        try:
            listed = invoke("list_bot_flow_calls", args).get("calls") or []
        except HarnessError as exc:
            error = str(exc)
        else:
            listed_once = True
            for call in listed:
                cid = call.get("conversationId") if isinstance(call, Mapping) else None
                if cid in wanted and call.get("sessionId"):
                    found.setdefault(str(cid), [])
                    if call not in found[str(cid)]:
                        found[str(cid)].append(call)
        waited = now() - started
        if wanted <= found.keys() or waited >= READ_WAIT_SECONDS:
            break
        sleep(min(LIST_PAUSE_SECONDS, READ_WAIT_SECONDS - waited))
    ordered = {
        cid: sorted(calls, key=lambda c: str(c.get("started") or ""))
        for cid, calls in found.items()
    }
    return ordered, (None if listed_once else error)


def read_back(invoke: ToolInvoker, played: tuple[dict, ...], calls: Sequence[Mapping]) -> ReadBack:
    """One conversation's turns with what its sessions' histories add; never raises for a read
    that fails."""
    ids = tuple(str(c.get("sessionId")) for c in calls)
    version = _version(calls)
    try:
        flows = _flows(invoke, ids)
    except _Unread as exc:
        return ReadBack(played, ids, version, reason=str(exc))
    path = tuple(sms_path.path(flows))
    steps = sms_path.ava_steps(flows)
    if not steps:
        return ReadBack(played, ids, version, path, reason=NO_AVA)
    heard, metrics = sms_path.read(steps)
    exits = [e.get("reason") for e in metrics.get("exits") or [] if e.get("reason")]
    turns = merged(played, heard)
    return ReadBack(turns, ids, version, path, metrics, exits[-1] if exits else None)


class _Unread(Exception):
    """A history that could not be read: its message is the reason."""


def _version(calls: Sequence[Mapping]) -> str | None:
    versions = [t.get("agentVersion") for c in calls for t in c.get("turns") or []]
    found = [str(v) for v in versions if v is not None]
    return found[0] if found else None


def _flows(invoke: ToolInvoker, session_ids: Sequence[str]) -> list[Mapping]:
    """Every flow of each session's execution history, sessions in order."""
    flows: list[Mapping] = []
    for sid in session_ids:
        try:
            history = invoke(
                "get_flow_execution", {"instanceId": sid, "waitSeconds": HISTORY_WAIT_SECONDS}
            )
        except HarnessError as exc:
            raise _Unread(f"the execution history could not be read: {exc}") from exc
        if history.get("failedFiles") and not history.get("flows"):
            codes = ", ".join(str(f.get("statusCode")) for f in history["failedFiles"])
            raise _Unread(f"the execution history could not be downloaded (HTTP {codes})")
        if not history.get("found") or not history.get("flows"):
            raise _Unread(NOT_LANDED)
        flows += history["flows"]
    return flows


def _key(text: object) -> str:
    return " ".join(str(text or "").split()).casefold()


def merged(played: Sequence[Mapping], heard: Sequence[Mapping]) -> tuple[dict, ...]:
    """The played turns, each with the tools, results and AVA words of the history turns that go
    with it (the module's docstring says which), and Exit where the AVA ended."""
    if not played:
        return ()
    added = [{"calls": [], "results": [], "said": [], "exit": False} for _ in played]
    at, free = 0, 0
    for turn in heard:
        key = _key(turn.get("user"))
        found = next((i for i in range(free, len(played)) if _key(played[i].get("user")) == key),
                     None) if key else None  # fmt: skip
        if found is not None:
            at, free = found, found + 1
        added[at]["calls"] += turn.get("calls") or []
        added[at]["results"] += turn.get("results") or []
        added[at]["said"] += [turn["reply"]] if turn.get("reply") else []
        added[at]["exit"] = added[at]["exit"] or turn.get("next") == _EXIT
    return tuple(_with(turn, more) for turn, more in zip(played, added, strict=True))


def _with(turn: Mapping, more: Mapping) -> dict:
    ended = more["exit"] or turn.get("next") == _EXIT
    return {
        **turn,
        "calls": [*(turn.get("calls") or []), *more["calls"]],
        "results": [*(turn.get("results") or []), *more["results"]],
        "avaReply": " ".join(more["said"]),
        "next": _EXIT if ended else turn.get("next"),
    }
