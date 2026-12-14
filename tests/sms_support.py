"""What the tests of an SMS round's read-back, verdicts, record and report share: a project with an
AVA named for SMS (its SMS target and setup records), its golden test set on disk, a scripted round
played already (its plan and its conversation files, closed), a fake org that lists each
conversation's bot flow session and returns its execution history, and a judge's well-formed
answer. Every org, id, name and key is invented."""

from __future__ import annotations

import json
from pathlib import Path

from testing_harness import sms_files, sms_round
from testing_harness.project import Org, Person, Project
from testing_harness.session import Session

ORG, ORG_ID = "test", "00000000-0000-4000-8000-0000000000aa"
AVA, AGENT_ID, AGENT_NAME = "clinic", "agent-clinic", "Northwind Clinic Assistant"
BOT_FLOW, INTEGRATION, FLOW = "bot-flow-1", "integration-1", "message-flow-1"
ROUND = "R01"
AT = "2026-12-11T10:30:00Z"
ACTOR = Person(name="Test Runner")
SINCE, UNTIL = "2026-12-11T10:00:00Z", "2026-12-11T10:10:00Z"
GOLDEN = {
    "company": "Northwind Clinic",
    "about": "Moves and books clinic visits by text.",
    "scenarios": [
        {
            "id": "s-move",
            "title": "Moves a visit",
            "caller": ["I need to move my appointment", "Visit V-1 to Thursday please"],
            "expect": [
                "The agent confirms the new day before the conversation ends",
                {"says": "Thursday"},
                {"tool": "lookup"},
            ],
        }
    ],
}


def project() -> Project:
    """A project with a test org, the AVA named for SMS there and SMS testing on."""
    held = Project(id="NORTHWIND-SMS-01", brand="Northwind Clinic", created=AT)
    held = held.with_org(ORG, Org(purpose="test", org_id=ORG_ID, name="Example Test Org"))
    held = held.with_ava(AVA, AGENT_NAME)
    target = {"agentId": AGENT_ID, "agentName": AGENT_NAME, "version": "3", "tools": ["lookup"],
              "orgId": ORG_ID}  # fmt: skip
    held, _ = held.append(ava=AVA, org=ORG, stage="SMS target", passed=True, evidence=target,
                          at=AT, actor=ACTOR)  # fmt: skip
    setup = {
        "orgId": ORG_ID,
        "orgName": "Example Test Org",
        "integration": {"id": INTEGRATION, "name": "SMS UAT (standalone) - integration"},
        "flow": {"id": FLOW, "name": "SMS UAT (standalone) - messages"},
        "flowCreated": True,
        "botFlow": {"id": BOT_FLOW, "name": "Clinic Bot"},
        "botFlowNamed": True,
        "routed": True,
        "created": ["integration", "flow"],
        "reason": None,
    }
    held, _ = held.append(ava=AVA, org=ORG, stage="SMS setup", passed=True, evidence=setup,
                          at=AT, actor=ACTOR)  # fmt: skip
    return held


def session(invoke) -> Session:
    return Session(
        invoke=invoke, org=ORG, org_id=ORG_ID, org_name="Example Test Org", region="prod",
        actor=ACTOR, tools={"testing-harness": "test"}, state_dir=Path("/nonexistent"),
    )  # fmt: skip


def commands() -> sms_round.Commands:
    return sms_round.Commands(project="NORTHWIND-SMS-01")


def turn(user, reply, next_="WaitForInput") -> dict:
    return {"user": user, "reply": reply, "replies": [reply] if reply else [], "next": next_,
            "calls": [], "results": [], "ms": 2100}  # fmt: skip


TURNS = [
    turn("I need to move my appointment", "Hi! I can help with that. Which visit?"),
    turn("Visit V-1 to Thursday please", "Done: you're now on Thursday at 3pm.", "Exit"),
]


def played_round(folder: Path, *, turns=None, taken: bool = True, state: str = "closed") -> Path:
    """A scripted round of one conversation, played and closed, on disk: the golden test set,
    the plan and the conversation file. Returns the conversation file's path."""
    golden = folder / "golden" / f"{AVA}.json"
    golden.parent.mkdir(parents=True, exist_ok=True)
    golden.write_text(json.dumps(GOLDEN), encoding="utf-8")
    here = sms_files.round_dir(folder, AVA, ROUND)
    here.mkdir(parents=True, exist_ok=True)
    path = sms_files.file_of(folder, AVA, ROUND, "s-move", 1)
    plan = {
        "round": ROUND, "ava": AVA, "org": ORG, "orgId": ORG_ID, "mode": "scripted",
        "customer": "the golden test set's lines, sent word for word", "attempts": 1,
        "attemptsBy": {}, "critical": [], "version": "3", "agent": AGENT_NAME,
        "standalone": True, "integrationId": INTEGRATION, "flowId": FLOW,
        "botFlowId": BOT_FLOW, "turnLimit": 12, "scenarios": ["s-move"],
        "conversations": [{"scenarioId": "s-move", "attempt": 1,
                           "file": sms_files.relative(folder, path), "brief": None,
                           "lines": GOLDEN["scenarios"][0]["caller"], "persona": None}],
    }  # fmt: skip
    sms_files.save(here / sms_files.PLAN, plan)
    data = {
        "scenarioId": "s-move", "attempt": 1, "round": ROUND, "mode": "scripted",
        "customerId": "cust-1" if taken else None,
        "conversationId": "conv-1" if taken else None,
        "started": SINCE if taken else None, "ended": UNTIL if taken else None, "state": state,
        "stopped": "script done", "customerStop": None, "why": None, "ending": "ended by the AVA",
        "turns": list(TURNS if turns is None else turns) if taken else [], "notes": [],
        "readBack": None, "checked": None, "textFindings": None, "sentences": None,
        "verdict": None, "judgedBy": None,
    }  # fmt: skip
    sms_files.save(path, data)
    return path


def _entry(heard, said, tools=()) -> dict:
    turn_ = {
        "toParticipant": {"digitalItems": [{"text": said}], "dateTime": "2026-12-11T10:00:03Z"}
    }
    if heard is not None:
        turn_["fromParticipant"] = {"digital": {"text": heard}, "dateTime": "2026-12-11T10:00:01Z"}
    if tools:
        turn_["tools"] = list(tools)
    return {"turn": turn_}


LOOKUP = {
    "toolName": "lookup",
    "dataAction": {"input": {"visitId": "V-1"}, "successOutput": '{"slot": "Thu 3pm"}'},
    "startDateTime": "2026-12-11T10:00:04Z",
    "endDateTime": "2026-12-11T10:00:05Z",
}


def history(tools=(LOOKUP,)) -> dict:
    """The bot flow session's execution history: the AVA's two turns, the lookup on the second."""
    steps = [
        _entry("I need to move my appointment", "Hi! I can help with that. Which visit?"),
        _entry("Visit V-1 to Thursday please", "Done: you're now on Thursday at 3pm.", tools),
    ]
    action = {"executionId": "e1", "execution": steps, "outputData": {"exitReason": "UserExit"}}
    return {"found": True, "flows": [{"execution": [{"actionCallAgenticVirtualAgent": action}]}]}


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


class FakeOrg:
    """Lists conversation conv-1's session (unless `listed` is False) and returns `history`."""

    def __init__(self, *, listed: bool = True, history_=None) -> None:
        self.listed, self.history = listed, history_ or history()
        self.asked: list[str] = []

    def __call__(self, tool: str, args: dict) -> dict:
        self.asked.append(tool)
        if tool == "list_bot_flow_calls":
            calls = [
                {
                    "sessionId": "sess-1",
                    "conversationId": "conv-1",
                    "started": "2026-12-11T10:00:01Z",
                    "turns": [{"agentVersion": "3"}],
                }
            ]
            return {"calls": calls if self.listed else []}  # fmt: skip
        if tool == "get_flow_execution":
            return self.history
        raise AssertionError(f"an SMS read calls no {tool}")


def answer(sentences: int = 1, verdict: str = "pass") -> dict:
    """A judge's well-formed answer: every sentence and result `verdict`, a fail quoting the AVA
    at turn 2."""

    def item(**more):
        quote = {"turn": 2, "quote": "Thursday at 3pm"} if verdict == "fail" else {}
        return {"verdict": verdict, "why": "one sentence", **quote, **more}

    return {
        "customerOk": {"ok": True, "why": "kept to its lines"},
        "sentences": [item(id=f"S{n}") | {"quote": item().get("quote", "")}
                      for n in range(1, sentences + 1)],
        "results": {r: item() for r in ("tools", "answer", "tone")},
        "summary": "moved the visit as asked",
    }  # fmt: skip
