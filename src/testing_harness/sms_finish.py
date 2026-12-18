"""sms-finish: the SMS test record of a round, from its plan and its conversation files, on the
AVA's records. It holds ids, counts and results; the words of the conversations stay in their
files.

Refused, with nothing recorded: a conversation still open (named with the command that closes
it), or one that took a text and was never read back (sms-read first). A conversation with no
verdict is "not judged", and its code checks still count: a failed check fails it
(sms_judge.unjudged_status). The record passes when every conversation passed, so a critical
scenario passes only when all its attempts did (pass^k). Its evidence carries the round's
`experience` (sms_experience.round_of: what the customer felt, measured in code), with "n of m"
and pass^k per critical scenario. It prints each conversation's three results, Tools, Answer and
Tone, each pass or fail with one sentence why.
Returns lines; only the command line prints."""

from __future__ import annotations

from pathlib import Path

from testing_harness import (
    experience,
    sms_experience,
    sms_files,
    sms_read,
    sms_round,
    sms_state,
    tools_down,
)
from testing_harness.project import Project
from testing_harness.session import Session
from testing_harness.sms_checks import Check
from testing_harness.sms_ids import SMS_TEST_STAGE
from testing_harness.sms_judge import unjudged_status
from testing_harness.sms_judge_prompt import RESULT_LABELS
from testing_harness.sms_state import SmsRefused

NO_VERDICT = "no verdict was given"


def summary(verdict: dict | None) -> dict | None:
    """A verdict as the record holds it: its status, its counts and its three results, no
    words. A verdict from before the results (five scores) keeps its scores."""
    if not verdict:
        return None
    checked = [c.get("verdict") for c in verdict.get("checked") or []]
    judged = [j.get("verdict") for j in verdict.get("judged") or []]
    return {
        "status": verdict.get("status"),
        "checked": {
            "pass": checked.count("pass"),
            "fail": checked.count("fail"),
            "notChecked": checked.count("not_checked"),
        },
        "judged": {
            "pass": judged.count("pass"),
            "fail": judged.count("fail"),
            "notExercised": judged.count("not_exercised"),
        },
        **_results(verdict),
    }


def _results(verdict: dict) -> dict:
    if "results" in verdict:
        held = {r.get("result"): r.get("verdict") for r in verdict.get("results") or []}
        return {"results": held, "failedResults": list(verdict.get("failedResults") or [])}
    return {
        "scores": {s.get("dimension"): s.get("score") for s in verdict.get("scores") or []},
        "belowBar": list(verdict.get("belowBar") or []),
    }


def _entry(folder: Path, path: Path, data: dict) -> dict:
    verdict = data.get("verdict")
    checks = [Check.from_dict(c) for c in data.get("checked") or []]
    status = (verdict or {}).get("status") or unjudged_status(checks)
    notes = [n for n in data.get("notes") or [] if n == sms_read.GONE]
    return {
        "scenarioId": data.get("scenarioId"),
        "attempt": data.get("attempt"),
        "conversationId": data.get("conversationId"),
        "status": status,
        "stop": data.get("stopped"),
        "file": sms_files.relative(folder, path),
        "verdict": summary(verdict),
        "judgedBy": data.get("judgedBy") if verdict else None,
        **({"why": notes[0] if notes else NO_VERDICT} if not verdict else {}),
    }


def finish(
    project: Project,
    ava: str,
    session: Session,
    *,
    folder: Path,
    round_id: str,
    commands: sms_round.Commands,
    at: str,
) -> tuple[Project, list[str]]:
    """The round's SMS test record, appended, and the lines to print."""
    plan = sms_files.load_plan(folder, ava, round_id)
    sms_round.same_org(plan, ava, session)
    held = sms_read.conversations(folder, plan)
    sms_read.refuse_open(plan, held, commands, "sms-finish records a round")
    unread = [d for _, _, d in held if d.get("checked") is None]
    if unread:
        named = ", ".join(f"{d['scenarioId']}, attempt {d['attempt']}" for d in unread)
        raise SmsRefused(
            f"round {round_id} is not read back yet ({named}): sms-read --ava {ava} --org "
            f"{session.org} --round {round_id} first"
        )
    entries = [_entry(folder, path, data) for _, path, data in held]
    statuses = [e["status"] for e in entries]
    judges = list(dict.fromkeys(e["judgedBy"] for e in entries if e["judgedBy"]))
    evidence = {
        "round": round_id,
        "mode": plan["mode"],
        "customer": plan.get("customer") or sms_round.CUSTOMER[plan["mode"]],
        "judgedBy": judges,
        "version": plan.get("version"),
        "testSet": plan.get("testSet"),
        "attempts": plan.get("attempts"),
        "integrationId": plan.get("integrationId"),
        "flowId": plan.get("flowId"),
        "botFlowId": plan.get("botFlowId"),
        "scenarios": list(plan.get("scenarios") or []),
        "critical": list(plan.get("critical") or []),
        "conversations": entries,
        "passed": statuses.count("pass"),
        "failed": statuses.count("fail"),
        "notJudged": statuses.count("not_judged"),
        "reason": None,
    }
    files = [data for _, _, data in held]
    evidence["experience"] = sms_experience.round_of(entries, files, evidence["critical"])
    evidence["toolsDown"] = tools_down.found(tools_down.from_sms(data) for data in files)
    passed = bool(entries) and evidence["passed"] == len(entries)
    evidence["summary"] = (
        f"SMS test round {round_id}: {evidence['passed']} passed, {evidence['failed']} failed, "
        f"{evidence['notJudged']} not judged"
    )
    after, _ = sms_state.append(
        project, ava, session, at=at, stage=SMS_TEST_STAGE, passed=passed, evidence=evidence
    )
    again = sms_files.record_of(project, ava, session.org, round_id) is not None
    word = "pass" if passed else "fail"
    lines = [
        f"SMS test of {ava} in {session.org}, round {round_id}: {word} ({evidence['passed']} "
        f"passed, {evidence['failed']} failed, {evidence['notJudged']} not judged)",
        *(f"  {line}" for line in tools_down.lines(evidence["toolsDown"], "conversations")),
        f"  {plan['mode']}: the customer was {evidence['customer']}; judged by "
        f"{', '.join(judges) or 'none'}",
        f"  customer experience: {experience.said(evidence['experience'])}",
        *sms_experience.critical_lines(evidence["experience"]),
    ]
    for entry, (_, _, data) in zip(entries, held, strict=True):
        lines += conversation_lines(entry, data)
    if again:
        lines.append(f"  round {round_id} was recorded before: the report shows the latest record")
    lines += [
        f"  each conversation: {sms_files.FOLDER}/{ava}/{round_id}/",
        f"  sms-report --ava {ava} --org {session.org} --round {round_id} writes it as one HTML "
        "file",
    ]
    return after, lines


def conversation_lines(entry: dict, data: dict) -> list[str]:
    """One conversation as sms-finish says it: its status, then each of its three results with
    one sentence why (a fail quoting the AVA at its turn), or why it is not judged."""
    lines = [f"  {entry['scenarioId']}, attempt {entry['attempt']}: {entry['status']}"]
    verdict = data.get("verdict") or {}
    if not verdict:
        failed = [c for c in data.get("checked") or [] if c.get("verdict") == "fail"]
        said = "; ".join(str(c.get("why") or "") for c in failed if c.get("why"))
        why = entry.get("why") or NO_VERDICT
        return [*lines, f"    {why}" + (f"; a check failed: {said}" if said else "")]
    if verdict.get("reason"):
        lines.append(f"    {verdict['reason']}")
    for result in verdict.get("results") or []:
        label = RESULT_LABELS.get(str(result.get("result")), str(result.get("result")))
        lines.append(f"    {label}: {result.get('verdict')}, {_why(result)}")
    return lines


def _why(result: dict) -> str:
    """A result's one sentence: each check that forced a fail, else the judge's why with the AVA's
    words quoted at their turn when it failed. A fail code forced stands on its checks, so the
    judge's quote is not put beside it: it may be from the turn of another check."""
    forced = [str(f) for f in result.get("forcedBy") or [] if f]
    if forced:
        return "; ".join(forced)
    why = str(result.get("why") or "no reason given")
    quote, turn = str(result.get("quote") or ""), result.get("turn")
    if result.get("verdict") == "fail" and quote and turn:
        return f'{why} (turn {turn}: "{quote}")'
    return why
