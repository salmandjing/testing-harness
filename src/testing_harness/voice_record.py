"""A voice call's Genesys record: what the AVA heard and said, each tool it called with its inputs
and result, and how it ended, read from the bot flow's execution history as an SMS test reads a
text session (sms_readback, sms_path).

Each call's genesys/<slot>.latency.json (written by the bundled CLI) names the bot flow session
the call ran (`bot_flow_session_id`); get_flow_execution returns that session's history, and
sms_path reads the AVA's turns from it unchanged: a voice call's history holds each line heard
with its reply. It is kept as genesys/<slot>.record.json beside the latency file, so a round can
be scored again with no org: {"sessionId", "turns", "metrics"} when read, {"sessionId", "reason"}
when not. A history stays readable after its bot flow is deleted (a test line, 2026-12-14).

What it holds was said on the call: it stays in the round folder, like the call's transcript, and
never reaches a record (voice_checks words what it decides without it). Values come back as the
AVA's speech recognition wrote them, lower-cased.

read_round never raises: a call it cannot read keeps the reason, and its checks are left to the
judge (voice_checks)."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path

from testing_harness import sms_path
from testing_harness.harness.client import HarnessError, ToolInvoker

GENESYS = "genesys"
SUFFIX = ".record.json"
HISTORY_WAIT_SECONDS = 30
NO_SESSION = "the call's Genesys timing names no bot flow session"
NOT_LANDED = "the bot flow's execution history had not landed"
NO_AVA = "the bot flow's execution history has no AVA call action"
NO_TURN = "the bot flow's execution history holds no turn of the AVA"


def path(round_dir: Path, slot: str) -> Path:
    return round_dir / GENESYS / f"{slot}{SUFFIX}"


def _session(round_dir: Path, slot: str) -> str | None:
    try:
        found = json.loads((round_dir / GENESYS / f"{slot}.latency.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    sid = found.get("bot_flow_session_id") if isinstance(found, dict) else None
    return sid if isinstance(sid, str) and sid else None


def read_one(invoke: ToolInvoker, session_id: str) -> dict:
    """One session's record, or {"reason"} saying why it could not be read."""
    try:
        history = invoke(
            "get_flow_execution", {"instanceId": session_id, "waitSeconds": HISTORY_WAIT_SECONDS}
        )
    except HarnessError as exc:
        return {"reason": f"the execution history could not be read: {exc}"}
    if not isinstance(history, Mapping):
        return {"reason": "the execution history read back was not an object"}
    if history.get("failedFiles") and not history.get("flows"):
        codes = ", ".join(str(f.get("statusCode")) for f in history["failedFiles"])
        return {"reason": f"the execution history could not be downloaded (HTTP {codes})"}
    if not history.get("found") or not history.get("flows"):
        return {"reason": NOT_LANDED}
    steps = sms_path.ava_steps(history["flows"])
    if not steps:
        return {"reason": NO_AVA}
    turns, metrics = sms_path.read(steps)
    if not turns:  # a history cut short decides nothing: read it again next time
        return {"reason": NO_TURN}
    return {"turns": turns, "metrics": metrics}


def read_round(invoke: ToolInvoker, round_dir: Path, slots: Iterable[str]) -> dict[str, str]:
    """Each call of `slots` with no record read yet, read and kept (path()); the reason for each
    one that could not be read, by slot (kept too, and tried again on the next read). Never
    raises."""
    unread: dict[str, str] = {}
    for slot in slots:
        if load(round_dir, slot) is not None:
            continue
        sid = _session(round_dir, slot)
        try:
            found = {"reason": NO_SESSION} if sid is None else read_one(invoke, sid)
        except Exception as exc:  # noqa: BLE001 - a read never stops the record
            found = {"reason": f"the execution history could not be read: {exc}"}
        if "reason" in found:
            unread[slot] = str(found["reason"])
        try:
            path(round_dir, slot).write_text(
                json.dumps({"sessionId": sid, **found}, indent=1), "utf-8"
            )
        except OSError as exc:
            unread[slot] = f"the record could not be kept: {exc}"
    return unread


def load(round_dir: Path, slot: str) -> dict | None:
    """A call's kept record when it was read ({"turns", "metrics"}), else None."""
    try:
        found = json.loads(path(round_dir, slot).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if (
        not isinstance(found, dict)
        or not isinstance(found.get("turns"), list)
        or not found["turns"]
    ):
        return None
    return {"turns": found["turns"], "metrics": found.get("metrics") or {}}
