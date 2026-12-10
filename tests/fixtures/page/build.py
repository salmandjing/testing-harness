"""Build the page tests' fixtures: `uv run python tests/fixtures/page/build.py`.

Each fixture is a project folder as `th` leaves it: `project.json`, and the `monitor.json` the
Monitor's own engine writes for a set of made-up calls (no org is read, no name is a real one).
The calls are shaped as the Monitor keeps a call: ids, times and Genesys Cloud's codes, never
words. Run it again after a change to what a snapshot holds, and look at the page tests.

    healthy      Production, 28 calls in the last 24 hours: a percent, on target, lamps clear
    watch        Production: contained under target, a slow turn, a tool that failed, alerts
    act          a test org, 8 calls: two ended in an error in the last hour; lamps not read
    no-calls     Production, a snapshot that found no call
    no-snapshot  a project before its first snapshot
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from testing_harness import monitor, monitor_alerts, monitor_recount, monitor_rules
from testing_harness.monitor_conversations import voice_conversations
from testing_harness.monitor_live import PRODUCTION, TEST_LINE, NumberLane
from testing_harness.project import Org, Project, save

HERE = Path(__file__).resolve().parent
TAKEN = datetime(2026, 12, 9, 15, 30, tzinfo=UTC)
IDS = uuid.UUID("6f0c3a52-1d7e-4a8b-9a53-0c2d8e4f7b10")
TOOL = "Look up delivery"
COSTS = {"costPerPersonCall": "6.50", "costPerAvaCall": "0.40", "costCurrency": "EUR"}
LIMITS = {
    "limits": [
        {
            "namespace": "agentic.virtual.agents",
            "key": "session.turn.requests.per.minute",
            "value": 100,
            "default": 100,
        }
    ]
}
# how a call ended: Genesys Cloud's bot result, its category, and the AVA's exits
ENDINGS = {
    "finished": ("ExitRequestedByBot", "BotExit", "Exit", "TriggeredByUser"),
    "hungup": ("DisconnectRequestedByUser", "UserDisconnect", "Disconnect", "TriggeredByUser"),
    "transferred": ("ExitRequestedByUser", "UserExit", "Exit", "Escalation"),
    "error": ("ExitError", "Error", "Exit", "Error"),
    "silent": ("DisconnectSessionExpired", "SessionExpired", "Disconnect", "TriggeredByUser"),
}


def iso(when: datetime) -> str:
    return when.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def uid(kind: str, n: int) -> str:
    return str(uuid.uuid5(IDS, f"{kind}-{n}"))


def turn(at: datetime, ms: int, caller: bool, version: str, tools: list[dict]) -> dict:
    return {
        "at": iso(at),
        "ms": ms,
        "result": "SuccessCollection" if caller else None,
        "guardrails": 0,
        "version": version,
        "end": None,
        "tools": tools,
        "caller": caller,
        "navigator": False,
        "ava": "orders",
    }


def call(
    n: int,
    started: datetime,
    ending: str,
    times: tuple[tuple[int, bool], ...],
    *,
    lane: str = PRODUCTION,
    version: str = "2.1",
    tool_status: str = "Success",
    read: bool = True,
) -> dict:
    """One kept call: a greeting, then a caller turn per (ms, called a tool) pair."""
    result, category, exit_type, reason = ENDINGS[ending]
    turns = [turn(started + timedelta(milliseconds=120), 880, False, version, [])]
    at = started + timedelta(seconds=9)
    for ms, with_tool in times:
        latency = 240 + (n * 37) % 400
        used = {"name": TOOL, "type": "DataAction", "status": tool_status, "latencyMs": latency}
        turns.append(turn(at, ms, True, version, [used] if with_tool else []))
        at += timedelta(seconds=14, milliseconds=ms)
    return {
        "sessionId": uid("s", n),
        "conversationId": uid("c", n),
        "lane": lane,
        "org": "main",
        "channel": "Call",
        "botResult": result,
        "botResultCategory": category,
        "started": iso(started),
        "ended": iso(at + timedelta(seconds=6)),
        "ava": "orders",
        "versions": [version],
        "metricsRead": read,
        "turnsComplete": True,
        "exits": [{"type": exit_type, "reason": reason, "count": 1}] if read else [],
        "guardrails": [],
        "turns": turns,
        "unknownCodes": 0,
    }


def starts(count: int, days: float) -> list[datetime]:
    """`count` call starts, the newest first, over `days` days before the snapshot."""
    step = timedelta(days=days) / count
    return [
        TAKEN - timedelta(minutes=7) - step * i - timedelta(seconds=(i * 131) % 600)
        for i in range(count)
    ]


def healthy_calls() -> list[dict]:
    calls = []
    for n, started in enumerate(starts(84, 3.0)):
        ending = "transferred" if n % 9 == 4 else "hungup" if n % 7 == 3 else "finished"
        times = (
            (1150 + (n * 173) % 1300, n % 3 != 2),
            (700 + (n * 97) % 900, False),
            (1900 + (n * 211) % 1500, True),
        )[: 2 + n % 2]
        if ending == "hungup" and n % 14 == 3:
            times = ()  # the caller hung up before speaking
        version = "2.1" if started >= TAKEN - timedelta(days=2, hours=5) else "2.0"
        calls.append(call(n, started, ending, times, version=version))
    return calls


def watch_calls() -> list[dict]:
    calls = []
    for n, started in enumerate(starts(70, 2.6)):
        ending = (
            "transferred"
            if n % 3 == 1
            else "hungup"
            if n % 8 == 5
            else "silent"
            if n % 11 == 7
            else "finished"
        )
        slow = 11800 if n == 6 else 6900 if n % 6 == 2 else 0
        times = ((slow or 1500 + (n * 173) % 1900, True), (900 + (n * 97) % 1400, False))
        status = "Failure" if n in (2, 9) else "Timeout" if n == 17 else "Success"
        calls.append(call(100 + n, started, ending, times, tool_status=status, read=n != 12))
    return calls


def act_calls() -> list[dict]:
    minutes = (12, 31, 58, 95, 190, 400, 760, 1300)
    kinds = (
        "error",
        "finished",
        "error",
        "transferred",
        "finished",
        "hungup",
        "finished",
        "finished",
    )
    return [
        call(
            200 + n,
            TAKEN - timedelta(minutes=back),
            kind,
            ((2100 + n * 240, True), (1300, False)),
            lane=TEST_LINE,
            version="0.9",
            tool_status="Failure" if kind == "error" else "Success",
        )
        for n, (back, kind) in enumerate(zip(minutes, kinds, strict=True))
    ]


def org_reads(read: bool = True) -> dict:
    """What the org's lamp reads returned: its limits, its busiest minute, Genesys Cloud's
    status page; or why each was not read."""
    if not read:
        status = {"region": "us-east-1", "unread": "the status page did not answer"}
        return {"limits": "the limits read was refused (403)", "peak": {}, "status": status}
    status = {
        "region": "us-east-1",
        "status": "operational",
        "incident": False,
        "component": "Self Service & Automation",
    }
    return {"limits": LIMITS, "peak": {"busiestMinute": {"turns": 14}}, "status": status}


def project(id_: str, purpose: str, costs: bool = True) -> Project:
    name = "Harbor Lane " + ("Production" if purpose == "production" else "Sandbox")
    org = Org(
        purpose=purpose, org_id="0f3b6c1e-52a7-4d0c-9a3e-7b1c2d4e5f60", region="prod", name=name
    )
    return Project(
        id=id_,
        brand="Harbor Lane Parcel",
        created="2026-11-28T09:12:00Z",
        orgs={"main": org},
        avas={"orders": "Orders and deliveries"},
        facts=dict(COSTS) if costs else {},
    )


def rule(number: int, text: str, **options: str) -> dict:
    return {"id": f"r{number}", **monitor_rules.parse(text, **options)}


def snapshot(
    held: Project, lane: NumberLane, kept: list[dict], rules: list[dict], steps: tuple, reads: dict
) -> dict:
    """The lane's snapshot at the last of `steps` (how long before TAKEN each was taken, the
    oldest first), each taken after the one before, with its alerts and its second count, as
    `monitor` writes it."""
    previous, history = None, []
    for back in steps:
        taken = TAKEN - back
        seen = [c for c in kept if c["started"] <= iso(taken)]
        window = {
            "from": (taken - timedelta(days=9)).isoformat(),
            "to": taken.isoformat(),
            "gap": None,
        }
        snap = monitor.snapshot_live(
            held,
            lane,
            seen,
            taken_at=taken.isoformat(),
            reads=reads,
            window=window,
            previous=previous,
        )
        told = monitor_alerts.judge(snap, previous, rules, voice_conversations(seen), history)
        history = [*history, *told["new"]]
        snap = {**snap, "alerts": told}
        previous = {**snap, "recount": monitor_recount.recount(snap, seen, previous)}
    return previous


def write(name: str, held: Project, snap: dict | None) -> None:
    folder = HERE / name
    folder.mkdir(exist_ok=True)
    save(folder / "project.json", held)
    if snap is not None:
        text = json.dumps(snap, separators=(",", ":")) + "\n"
        (folder / monitor.FILE).write_text(text, encoding="utf-8")
    said = f"{snap['status']['word']}: {snap['window']['label']}" if snap else "no snapshot"
    print(f"{name}: {said}")


def main() -> None:
    flows, agents = ("flow-orders",), {"agent-orders": "orders"}
    production = NumberLane(
        kind=PRODUCTION,
        org="main",
        since=(TAKEN - timedelta(days=6)).isoformat(),
        flows=flows,
        agents=agents,
    )
    test = NumberLane(
        kind=TEST_LINE,
        org="main",
        since=(TAKEN - timedelta(days=2)).isoformat(),
        flows=flows,
        agents=agents,
    )
    steps = (timedelta(hours=30), timedelta(hours=6), timedelta(0))
    rules = [
        rule(1, "contained < 70", window="24h"),
        rule(2, "response > 4", window="24h", severity="act"),
    ]
    live = project("HARBOR-01", "production")
    write("healthy", live, snapshot(live, production, healthy_calls(), rules, steps, org_reads()))
    write("watch", live, snapshot(live, production, watch_calls(), rules, steps, org_reads()))
    sandbox = project("HARBOR-02", "test")
    write(
        "act", sandbox, snapshot(sandbox, test, act_calls(), rules[:1], steps[1:], org_reads(False))
    )
    quiet = project("HARBOR-03", "production", costs=False)
    write("no-calls", quiet, snapshot(quiet, production, [], [], steps[2:], org_reads()))
    write("no-snapshot", project("HARBOR-04", "production"), None)


if __name__ == "__main__":
    main()
