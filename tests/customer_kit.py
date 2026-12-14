"""A made-up project folder for the customer report's tests: an AVA's Voice test record as
voice_results writes it, its golden test set, and its round's own files (the scorecard's gaps
measured on the recording and each call's evidence pack); with_sms adds an SMS test record as
sms_finish writes it and its conversation files. Every name, id and number is invented."""

from __future__ import annotations

import json
from pathlib import Path

from testing_harness.project import Org, Project, load, save

AVA, OTHER, ROUND = "orders", "billing", "R01"
AT = "2026-12-14T03:30:00Z"  # the evening of the 13th in New York
COST = {
    "estimateUsd": 1.4,
    "capUsd": 3.0,
    "actualUsd": 1.42,
    "callSeconds": 584,
    "judgeUsd": 0.94,
    "pricesAsOf": "2026-12-03",
}
SHARED = "Response gap (p90): 4100 ms (limit 3000 ms)"
GOLDEN = {
    "company": "Northwind Outfitters",
    "about": "Helps callers with their orders.",
    "scenarios": [
        {"id": "s-track-order", "title": "Track an order", "caller": ["Where is my parcel?"],
         "expect": ["The agent reads back the order number"]},
        {"id": "s-change-address", "title": "Change the delivery address",
         "caller": [{"keys": "1"}, "I moved last week."], "expect": ["The agent confirms it"]},
        {"id": "s-cancel-order", "caller": ["Please cancel my order."],
         "expect": ["The agent cancels it"]},
        {"id": "s-opening-hours", "title": "Opening hours", "caller": ["When are you open?"],
         "expect": ["The agent gives the hours"]},
    ],
}  # fmt: skip
# Each answer's gap on the recording: pooled, their 90th percentile is 2000 ms; the record's own
# figure (a median of each call's) is 2260 ms and must never be shown.
GAPS = {"UAT-01-A1": [800, 1200, 1500, 9000, 2000], "UAT-03-A1": [1000, 1100, 1300, 1400, 1600]}
PACK = """# Evidence UAT-01-A1

| Turn | Who | Genesys | Audio (rec) | Text |
| --- | --- | --- | --- | --- |
| 0 | flow | — | — | Inbound flow greeting (TTS, not an AVA reporting turn). |
| 1 | ava | 00:02.1 | 00:02.4–00:04.0 | Thanks for calling Northwind, how can I help? |
| 2 | caller | 00:05.0 | 00:05.0–00:06.2 | Where is my parcel? |
| 3 | ava | 00:09.9 | 00:10.1–00:12.0 | It left the warehouse this morning. |
"""


def scenario(sid: str, status: str, golden: str, **over) -> dict:
    """A scenario as voice_results.evidence writes it, with one call placed and timed."""
    held = {
        "id": sid,
        "golden": golden,
        "title": f"Golden scenario {golden}",
        "extra": False,
        "attempts": 1,
        "passed": 1 if status == "pass" else 0,
        "status": status,
        "judgedOnly": False,
        "conversations": [f"conv-{sid.lower()}-a1"],
        "findings": [],
        "judged": [],
        "audio": [f"voice/recordings/{AVA}/{ROUND}/{sid}-A1.mp3"],
        "timing": [{"attempt": 1, "source": "genesys_recording", "responseGapMedianMs": 1500}],
        "scores": [],
    }
    return {**held, **over}


def evidence(**over) -> dict:
    """Two failed scenarios that share a finding, one that could not be judged, a pass and a
    voice-only extra that was not run."""
    scenarios = [
        scenario(
            "UAT-01", "fail", "s-track-order",
            findings=["A1 must: The agent reads back the order number (conversation conv-uat-01)",
                      f"{SHARED} (conversation conv-uat-01-a1)"],
            judged=["Turn-taking 3 < 4 (conversation conv-uat-01-a1)"],
        ),
        scenario(
            "UAT-02", "incomplete", "s-change-address",
            findings=["A2 must not exercised: The agent confirms it (conversation conv-uat-02)"],
        ),
        scenario("UAT-03", "fail", "s-cancel-order",
                 findings=[f"{SHARED} (conversation conv-uat-03-a1)"]),
        scenario("UAT-04", "pass", "s-opening-hours"),
        scenario("UAT-902", "not run", "", extra=True, title="Silence on the line",
                 conversations=[], audio=[], timing=[]),
    ]  # fmt: skip
    held = {
        "summary": "1 of 4 calls passed; 1.42 USD of a 3.00 USD cap",
        "version": "3",
        "round": ROUND,
        "caller": "gpt-live-1.1",
        "calls": {"planned": 4, "placed": 4, "judged": 4, "passed": 1},
        "scenarios": scenarios,
        "timing": {"calls": 4, "responseGapMedianMs": 1790, "responseGapP90Ms": 2260,
                   "firstWordsMs": 4664},
        "cost": COST,
        "dropped": ["UAT-902"],
        "unjudged": [],
        "recordings": f"voice/recordings/{AVA}/{ROUND}",
    }  # fmt: skip
    return {**held, **over}


def project(**over) -> Project:
    """A project with two AVAs, the first with a Voice test record."""
    held = (
        Project(id="NORTHWIND-01", brand="Northwind Outfitters", created=AT)
        .with_org("test", Org(purpose="test", org_id="org-test-0001", region="prod", name="Lab"))
        .with_ava(AVA, "Order Desk")
        .with_ava(OTHER, "Billing Desk")
    )
    held, _ = held.append(
        ava=AVA, org="test", stage="Voice test", passed=False, evidence=evidence(**over), at=AT
    )
    return held


def round_dir(folder: Path) -> Path:
    return folder / "voice" / ".ava-lifecycle" / AVA / "voice-uat" / "rounds" / ROUND


def folder(tmp_path: Path, *, files: bool = True, **over) -> Path:
    """projects/<ID>/ with its project file and, unless `files` is False, its golden test set
    and the round's own files."""
    at = tmp_path / "projects" / "NORTHWIND-01"
    at.mkdir(parents=True)
    save(at / "project.json", project(**over))
    if not files:
        return at
    (at / "golden").mkdir()
    (at / "golden" / f"{AVA}.json").write_text(json.dumps(GOLDEN))
    rounds = round_dir(at)
    (rounds / "evidence").mkdir(parents=True)
    (rounds / "evidence" / "UAT-01-A1.md").write_text(PACK)
    attempts = [
        {"slot_id": slot, "metrics_computed": {
            "timing_source": "genesys_recording",
            "response_gap_details": [{"agent_turn": n, "ms": ms} for n, ms in enumerate(gaps, 1)],
        }}
        for slot, gaps in GAPS.items()
    ]  # fmt: skip
    (rounds / "scorecard.json").write_text(json.dumps({"attempts": attempts}))
    return at


# --- an SMS test --------------------------------------------------------------------------------

SMS_AT = "2026-12-14T04:10:00Z"  # the evening of the 13th in New York
# What the round's conversations hold that the report must never show.
SMS_INTERNAL = ("conv-sms-", "lookup_order", "NW-1001", "int-0001", "flow-0001", "bot-0001",
                "judge-model-x", "sms/", ".json", "S1")  # fmt: skip
TRACKED = {
    "scenarioId": "s-track-order",
    "attempt": 1,
    "conversationId": "conv-sms-0001",
    "turns": [
        {"user": "Where is my parcel?", "reply": "Hello! It arrives Tuesday.",
         "replies": ["Hello!", "It arrives Tuesday."], "calls": [], "next": "Waiting"},
        {"user": "Thanks", "reply": "Thanks for calling Northwind.",
         "replies": ["Thanks for calling Northwind."],
         "calls": [{"tool": "lookup_order", "input": {"order": "NW-1001"},
                    "output": {"status": "shipped"}}],
         "next": "Exit"},
    ],
    "verdict": {
        "status": "fail",
        "summary": "It gave a date it never checked (conversation conv-sms-0001).",
        "results": [
            {"result": "tools", "verdict": "fail", "why": "No tool was called first.",
             "forcedBy": ["The AVA gave a delivery date before looking the order up."],
             "unverified": False},
            {"result": "answer", "verdict": "fail",
             "why": "It gave a date it never checked (conversation conv-sms-0001). More.",
             "forcedBy": [], "unverified": False},
            {"result": "tone", "verdict": "fail", "why": "Friendly.",
             "forcedBy": ["voice wording in text 2: Thanks for calling"], "unverified": False},
        ],
        "judged": [{"id": "S1", "verdict": "fail"}],
    },
}  # fmt: skip
HOURS = {
    "scenarioId": "s-opening-hours",
    "attempt": 1,
    "conversationId": "conv-sms-0002",
    "turns": [{"user": "When are you open?", "reply": "We open at 9.", "replies": ["We open at 9."],
               "calls": [], "next": "Exit"}],
    "verdict": {
        "status": "pass",
        "summary": "Clear and short.",
        "results": [
            {"result": name, "verdict": "pass", "why": "Fine.", "forcedBy": [], "unverified": False}
            for name in ("tools", "answer", "tone")
        ],
    },
}  # fmt: skip
CANCEL = {
    "scenarioId": "s-cancel-order",
    "attempt": 1,
    "conversationId": "conv-sms-0003",
    "turns": [{"user": "Please cancel my order.", "reply": "", "replies": [""], "calls": [],
               "next": "Waiting"}],
    "verdict": None,
}  # fmt: skip


def sms_entry(data: dict, status: str, ava: str = AVA, **over) -> dict:
    """A conversation as sms_finish writes it into the record: ids, its result, its file."""
    held = {
        "scenarioId": data["scenarioId"],
        "attempt": data["attempt"],
        "conversationId": data["conversationId"],
        "status": status,
        "stop": "done",
        "file": f"sms/{ava}/{ROUND}/{data['scenarioId']}-a1.json",
        "verdict": {"status": status} if data["verdict"] else None,
        "judgedBy": "judge-model-x" if data["verdict"] else None,
    }
    if not data["verdict"]:
        held["why"] = "no verdict was given"
    return {**held, **over}


def sms_evidence(entries: list[dict]) -> dict:
    statuses = [e["status"] for e in entries]
    return {
        "round": ROUND,
        "mode": "played",
        "customer": "an AI customer",
        "judgedBy": ["judge-model-x"],
        "version": "4",
        "attempts": 1,
        "integrationId": "int-0001",
        "flowId": "flow-0001",
        "botFlowId": "bot-0001",
        "scenarios": [e["scenarioId"] for e in entries],
        "critical": [],
        "conversations": entries,
        "passed": statuses.count("pass"),
        "failed": statuses.count("fail"),
        "notJudged": statuses.count("not_judged"),
        "reason": None,
        "summary": "SMS test round R01",
    }


def with_sms(at: Path, ava: str = AVA, entries: list[dict] | None = None) -> Path:
    """The project folder `at` with an SMS test of `ava` recorded and its conversation files
    written: by default one failed, one passed and one not judged."""
    files = [(TRACKED, "fail"), (HOURS, "pass"), (CANCEL, "not_judged")]
    held = entries or [sms_entry(data, status, ava) for data, status in files]
    rounds = at / "sms" / ava / ROUND
    rounds.mkdir(parents=True, exist_ok=True)
    for data, _ in files:
        (rounds / f"{data['scenarioId']}-a1.json").write_text(json.dumps(data))
    project_ = load(at / "project.json")
    passed = all(e["status"] == "pass" for e in held)
    project_, _ = project_.append(
        ava=ava, org="test", stage="SMS test", passed=passed, evidence=sms_evidence(held),
        at=SMS_AT,
    )  # fmt: skip
    save(at / "project.json", project_)
    return at
