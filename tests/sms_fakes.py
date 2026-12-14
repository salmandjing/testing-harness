"""What the SMS command tests share: the org's tools faked over a small test org (its flows, its
Open Messaging integrations, an AVA that answers each text, the bot flow's sessions and their
histories), a fake clock, a judge's well-formed answer, and projects whose AVA is named for an SMS
test. Every org, id, name and key is invented."""

from __future__ import annotations

import copy
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from testing_harness import sms_converse, sms_ids, sms_only
from testing_harness.harness.client import HarnessError
from testing_harness.org.sms_names import SMS_PREFIX
from testing_harness.project import Org, Person, Project
from testing_harness.session import Session

PROJECT_ID = "NORTHWIND-SMS-01"
ORG_ID = "00000000-0000-4000-8000-0000000000ab"
OTHER_ORG_ID = "99999999-0000-4000-8000-000000000099"
ORG_NAME = "Example Test Org"
AT = "2026-12-11T10:00:00Z"
ACTOR = Person(name="Sam", role="tester")
TOOLS = {"testing-harness": "test"}
TARGET = "00000000-0000-4000-8000-00000000a6e1"  # the AVA an SMS test texts
TARGET_NAME = "Northwind Concierge"
BOT = "bbbbbbbb-0000-4000-8000-0000000000b1"
BOT_NAME = "Northwind Concierge Bot"
THEIRS = "cccccccc-0000-4000-8000-0000000000c1"
BASE = f"{SMS_PREFIX}{PROJECT_ID} test orders"
INTEGRATION = f"{BASE} - SMS UAT"
MESSAGE_FLOW = f"{BASE} - SMS Messages"
START = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)
REPLY = "Thanks for texting Northwind. Your visit V-7 is on Friday at 10."
END_ON = "bye now"  # a text the fake AVA ends the conversation after
HAND_OFF_ON = "a person please"  # a text the fake AVA hands to a queue
GOLDEN = {
    "company": "Northwind Clinics",
    "about": "Answers questions about clinic visits by text.",
    "scenarios": [
        {
            "id": "when",
            "title": "Asks when a visit is",
            "caller": ["Hi, when is my visit?", "It is visit V-7. Thanks, bye now"],
            "expect": ["The agent gives the visit's day", {"says": "Friday"}],
        }
    ],
}
_NAME = re.compile(r"^  name: (.+)$", re.MULTILINE)


def _gone(what: str) -> HarnessError:
    return HarnessError(f"HTTP 404 not.found: {what}")


class FakeClock:
    """A monotonic clock and a sleep that only moves it, and the wall clock from START."""

    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds

    def wall(self) -> datetime:
        return START + timedelta(seconds=self.t)

    def clock(self) -> sms_converse.Clock:
        return sms_converse.Clock(now=self.now, sleep=self.sleep, wall=self.wall)


def _iso(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


class FakeSmsOrg:
    """The org's tools an SMS command calls, over a test org: a bot flow calling the AVA, what SMS
    testing creates there, and an AVA that answers each text with REPLY two seconds later. `fail`
    names tools that refuse; a text holding END_ON has the AVA end the conversation with its
    reply, and one holding HAND_OFF_ON has a queue take it; `interrupt_on` raises an interrupt from
    that tool."""

    def __init__(self, clock: FakeClock | None = None, *, fail=(), interrupt_on=None) -> None:
        self.clock = clock or FakeClock()
        self.fail = set(fail)
        self.interrupt_on = interrupt_on
        self.calls: list[tuple[str, dict]] = []
        self.flows: dict[str, dict] = {
            BOT: {"id": BOT, "name": BOT_NAME, "type": "bot", "publishedVersion": "2.0"},
            THEIRS: {
                "id": THEIRS,
                "name": "Keyword classifier",
                "type": "inboundshortmessage",
                "publishedVersion": "4.0",
            },
        }
        self.calls_ava = {BOT: [{"id": TARGET, "name": TARGET_NAME}]}
        self.configuration_error: str | None = None  # get_flow_configuration fails with it
        self.integrations: dict[str, dict] = {}
        self.conversations: dict[str, dict] = {}
        self.by_customer: dict[str, str] = {}
        pointer = {"version": "3.0"}
        self.agents = {
            TARGET: {"id": TARGET, "name": TARGET_NAME, "latestProductionReadyVersion": pointer}
        }
        self.published = {"version": "3.0", "definition": {"tools": [{"name": "lookup"}]}}

    def __call__(self, tool: str, args: dict):
        self.calls.append((tool, copy.deepcopy(args)))
        if tool == self.interrupt_on:
            raise KeyboardInterrupt
        if tool in self.fail:
            raise HarnessError(f"{tool}: refused")
        return getattr(self, tool)(args)

    def tools(self) -> list[str]:
        return [tool for tool, _ in self.calls]

    def writes(self) -> list[str]:
        made = {
            "create_open_messaging_integration",
            "create_flow",
            "route_message_recipient",
            "delete_open_messaging_integration",
            "delete_flow",
            "send_open_message",
            "end_message_conversation",
        }
        return [tool for tool in self.tools() if tool in made]

    # --- reads ---------------------------------------------------------------------------

    def whoami(self, args):
        return {"orgId": ORG_ID, "orgName": ORG_NAME}

    def list_flows(self, args):
        kind = (args.get("flowType") or "").lower()
        rows = [dict(f) for f in self.flows.values() if not kind or f["type"] == kind]
        return {"items": rows, "count": len(rows)}

    def get_flow(self, args):
        if args["flowId"] not in self.flows:
            raise _gone("no such flow")
        return dict(self.flows[args["flowId"]])

    def get_flow_configuration(self, args):
        actions = [
            {
                "__type": "CallAgenticVirtualAgentAction",
                "agenticVirtualAgentId": a["id"],
                "agenticVirtualAgentName": a["name"],
                **({"agenticVirtualAgentVersion": a["version"]} if "version" in a else {}),
            }
            for a in self.calls_ava.get(args["flowId"], [])
        ]
        if self.configuration_error:
            raise _gone(self.configuration_error)
        return {"configuration": {"states": [{"actions": actions}]}}

    def list_open_messaging_integrations(self, args):
        rows = [
            {
                "id": i["id"],
                "name": i["name"],
                "status": "Active",
                "createStatus": "Completed",
                "recipientFlow": i.get("flow"),
                "smsTestMade": i["name"].startswith(SMS_PREFIX),
            }
            for i in self.integrations.values()
        ]
        return {"integrations": rows, "count": len(rows)}

    def get_ava(self, args):
        if args["agentId"] not in self.agents:
            raise _gone("no such AVA")
        return dict(self.agents[args["agentId"]])

    def get_latest_published_version(self, args):
        return copy.deepcopy(self.published)

    # --- writes --------------------------------------------------------------------------

    def create_open_messaging_integration(self, args):
        assert args["confirm"] is True
        assert args["name"].startswith(SMS_PREFIX)
        iid = f"int-{len(self.integrations) + 1}"
        self.integrations[iid] = {"id": iid, "name": args["name"], "flow": None}
        return {"created": True, "id": iid, "name": args["name"], "createStatus": "Completed"}

    def create_flow(self, args):
        assert args["yaml"].startswith("inboundShortMessage:\n")
        name = json.loads(_NAME.search(args["yaml"]).group(1))
        assert name.startswith(SMS_PREFIX)
        fid = f"msg-{1 + sum(1 for held in self.flows if held.startswith('msg-'))}"
        self.flows[fid] = {
            "id": fid,
            "name": name,
            "type": "inboundshortmessage",
            "publishedVersion": "1.0",
            "yaml": args["yaml"],
        }
        return {"created": True, "id": fid, "name": name}

    def route_message_recipient(self, args):
        assert args["confirm"] is True
        held = self.integrations[args["integrationId"]]
        flow = self.flows[args["flowId"]] if args["flowId"] else None
        held["flow"] = {"id": flow["id"], "name": flow["name"]} if flow else None
        return {"routed": True, "flow": held["flow"]}

    def delete_open_messaging_integration(self, args):
        assert args["confirm"] is True
        held = self.integrations.get(args["integrationId"])
        if held is None:
            return {"deleted": False, "gone": True}
        assert args["confirmName"] == held["name"]
        self.integrations.pop(args["integrationId"])
        return {"deleted": True, "gone": False, "unrouted": bool(held.get("flow"))}

    def delete_flow(self, args):
        held = self.flows.get(args["flowId"])
        if held is None:
            return {"deleted": True, "gone": True}
        assert args["confirmName"] == held["name"]
        self.flows.pop(args["flowId"])
        return {"deleted": True, "gone": False}

    # --- the conversation ----------------------------------------------------------------

    def send_open_message(self, args):
        cid = self.by_customer.get(args["customerId"])
        if cid is None:
            cid = f"conv-{len(self.conversations) + 1}"
            self.by_customer[args["customerId"]] = cid
            self.conversations[cid] = {"messages": [], "ended": False, "first": self.clock.t}
        held = self.conversations[cid]
        at = self.clock.wall()
        n = len(held["messages"])
        inbound = {"id": f"{cid}-in{n}", "direction": "inbound", "text": args["text"]}
        held["messages"].append((at, inbound))
        reply = {"id": f"{cid}-out{n}", "direction": "outbound", "text": REPLY}
        held["messages"].append((at + timedelta(seconds=2), reply))
        if END_ON in args["text"]:
            held["ends_at"] = self.clock.t + 2
        if HAND_OFF_ON in args["text"]:
            held["queued_at"] = self.clock.t + 2
        return {"messageId": f"{cid}-in{n}", "conversationId": cid, "sentAt": _iso(at)}

    def get_message_conversation(self, args):
        held = self.conversations[args["conversationId"]]
        now = self.clock.wall()
        shown = [{**m, "at": _iso(t)} for t, m in held["messages"] if t <= now]
        ended = held["ended"] or self.clock.t >= held.get("ends_at", float("inf"))
        state = "disconnected" if ended else "connected"
        people = [{"purpose": "customer", "state": state}]
        if self.clock.t >= held.get("queued_at", float("inf")):
            people.append({"purpose": "acd", "state": "connected"})
        return {
            "conversationId": args["conversationId"],
            "ended": ended,
            "participants": people,
            "messages": shown,
        }

    def end_message_conversation(self, args):
        held = self.conversations[args["conversationId"]]
        already = held["ended"]
        held["ended"] = True
        return {"ended": True, "already": already}

    def list_bot_flow_calls(self, args):
        assert args["botFlowId"] == BOT
        return {
            "calls": [
                {
                    "conversationId": cid,
                    "sessionId": f"session-{cid}",
                    "started": "2026-12-11T10:00:00Z",
                    "turns": [{"agentVersion": "3.0"}],
                }
                for cid in self.conversations
            ]
        }

    def get_flow_execution(self, args):
        cid = args["instanceId"].removeprefix("session-")
        texts = [m for _, m in self.conversations[cid]["messages"]]
        entries = [
            {
                "turn": {
                    "fromParticipant": {"digital": {"text": inbound["text"]}},
                    "toParticipant": {"digitalItems": [{"text": outbound["text"]}]},
                }
            }
            for inbound, outbound in zip(texts[::2], texts[1::2], strict=False)
        ]
        call = {"executionId": "e1", "execution": entries, "outputData": {"exitReason": "UserExit"}}
        return {"found": True, "flows": [{"execution": [{"actionCallAgenticVirtualAgent": call}]}]}


def session(org, tmp_path: Path, *, org_key: str = "test", org_id: str = ORG_ID) -> Session:
    """A confirmed session in the project's test org, its reads and writes the fake org's."""
    return Session(
        invoke=org,
        org=org_key,
        org_id=org_id,
        org_name=ORG_NAME,
        region="prod",
        actor=ACTOR,
        tools=dict(TOOLS),
        state_dir=tmp_path / "state",
    )


def bare(purpose: str = "test") -> Project:
    """A project with one org, `test`, of `purpose`, and no AVA yet."""
    org = Org(purpose=purpose, org_id=ORG_ID, region="prod", name=ORG_NAME)
    return Project(id=PROJECT_ID, brand="Northwind Clinics", orgs={"test": org})


def named(project: Project, ava: str = "orders", *, tools=("lookup",)) -> Project:
    """The project with `ava` named for an SMS test of TARGET, as sms-target records it."""
    evidence = {
        "agentId": TARGET,
        "agentName": TARGET_NAME,
        "version": "3.0",
        "tools": sorted(tools),
        "orgId": ORG_ID,
    }
    after = project.with_ava(ava, TARGET_NAME)
    after, _ = after.append(
        ava=ava,
        org="test",
        stage=sms_only.SMS_TARGET_STAGE,
        passed=True,
        evidence=evidence,
        at=AT,
        actor=ACTOR,
        tools=TOOLS,
    )
    return after


def set_up(project: Project, *, status="pass", ava="orders", flow_created=True, **over) -> Project:
    """An SMS setup record, as sms-enable writes one."""
    evidence = {
        "summary": "SMS testing on in test",
        "orgId": ORG_ID,
        "orgName": ORG_NAME,
        "integration": {"id": "int-1", "name": INTEGRATION},
        "flow": {"id": "msg-1", "name": MESSAGE_FLOW}
        if flow_created
        else {"id": THEIRS, "name": "Keyword classifier"},
        "flowCreated": flow_created,
        "botFlow": {"id": BOT, "name": BOT_NAME},
        "botFlowNamed": True,
        "routed": True,
        "created": ["integration", "flow"] if flow_created else ["integration"],
        "reason": None,
        **over,
    }
    after, _ = project.append(
        ava=ava,
        org="test",
        stage=sms_ids.SMS_SETUP_STAGE,
        passed=status == "pass",
        evidence=evidence,
        at=AT,
        actor=ACTOR,
        tools=TOOLS,
    )
    return after


def org_set_up(org: FakeSmsOrg, *, flow_created=True) -> None:
    """The org as the setup record of set_up says it left it."""
    org.integrations["int-1"] = {"id": "int-1", "name": INTEGRATION, "flow": None}
    if flow_created:
        org.flows["msg-1"] = {
            "id": "msg-1",
            "name": MESSAGE_FLOW,
            "type": "inboundshortmessage",
            "publishedVersion": "1.0",
        }


def write_golden(folder: Path, ava: str = "orders", data: dict | None = None) -> Path:
    """The golden test set as a file handed in, outside the project's golden/ folder."""
    path = folder / "handed-in" / f"{ava}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(GOLDEN if data is None else data), encoding="utf-8")
    return path


def keep_golden(folder: Path, ava: str = "orders", data: dict | None = None) -> Path:
    """The golden test set kept as the project's own (golden/<ava>.json)."""
    path = folder / "golden" / f"{ava}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(GOLDEN if data is None else data), encoding="utf-8")
    return path
