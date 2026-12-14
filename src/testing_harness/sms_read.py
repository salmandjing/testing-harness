"""sms-read: an SMS round's conversations read back, checked and briefed for their judges, once
every conversation of the round is closed. It reads the org and writes the round's files only: no
text is sent, and the project's lock is not taken.

1. **Refused while a conversation is open** (not texted yet, texting, or handed off and not yet
   closed): each is named with the command that closes it (in a scripted round, the sms-play
   that plays it). Nothing is read.
2. **The read-back** (sms_readback.read_round), once for the whole round, waiting for analytics to
   list every session. A conversation read back whole before is not read again; one that was not
   (its reason) is, so sms-read can run again later.
3. **The code checks** (sms_checks) and the text findings, kept in each conversation file with the
   sentences its judge judges; with them, where the scenario sets firstReplyActs, that check
   (sms_experience.first_reply_check), and what the customer felt, measured in code
   (`experience`), against the round's greeting.
4. **A judge brief per conversation not yet judged** (sms_judge_prompt.judge_brief): the transcript
   as read back, the rules, the checks as facts, the sentences, the results and the answer's
   shape, and the exact sms-verdict line. A conversation that took no text, or whose scenario is
   no longer in the golden test set, is not briefed: it is not judged, and its checks still
   count.

Returns lines; only the command line prints."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from testing_harness import sms_experience, sms_files, sms_plan, sms_round
from testing_harness.project import Project
from testing_harness.session import Session
from testing_harness.sms_checks import checked, text_findings
from testing_harness.sms_judge_prompt import judge_brief
from testing_harness.sms_play import CLOSED, fresh
from testing_harness.sms_readback import NOT_TAKEN, ReadBack, read_round
from testing_harness.sms_state import SmsRefused

_READ = ("ended", CLOSED)  # the states nothing is open in Genesys in
GONE = "its scenario is no longer in the golden test set: not judged"
NOTHING_TO_JUDGE = "no text was taken: nothing to judge, no judge brief"
_RULES_FROM = "the golden test set"


def conversations(folder: Path, plan: dict) -> list[tuple[dict, Path, dict]]:
    """Each conversation of the plan: (its entry, its file's path, its data, fresh when the file
    is not there yet)."""
    out = []
    for held in plan["conversations"]:
        sid, attempt = held["scenarioId"], held["attempt"]
        path = sms_files.file_of(folder, plan["ava"], plan["round"], sid, attempt)
        out.append((held, path, sms_files.load(path) or fresh(plan, sid, attempt)))
    return out


def refuse_open(plan: dict, held: list[tuple[dict, Path, dict]], commands, what: str) -> None:
    """SmsRefused naming each conversation still open, with the command that closes it."""
    still = [(entry, data) for entry, _, data in held if data["state"] not in _READ]
    if not still:
        return
    ava, org, round_id = plan["ava"], plan["org"], plan["round"]
    lines = []
    for entry, data in still:
        at = sms_round.flags(ava, org, round_id, entry["scenarioId"], entry["attempt"])
        if plan["mode"] == sms_round.SCRIPTED and data.get("customerId") is None:
            fix = commands.line(org, "sms-play", *at)
        else:
            fix = commands.line(org, "sms-close", *at, "--stop gave-up", "--why '...'")
        state = "not texted yet" if not data["turns"] else data["state"]
        lines.append(f"  {entry['scenarioId']}, attempt {entry['attempt']} ({state}): {fix}")
    raise SmsRefused(
        f"{what} once every conversation of round {round_id} is closed; still open:\n"
        + "\n".join(lines)
    )


def read(
    project: Project,
    ava: str,
    session: Session,
    *,
    folder: Path,
    round_id: str,
    commands: sms_round.Commands,
    now: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> list[str]:
    """The round read back, checked and briefed; the lines to print."""
    plan = sms_files.load_plan(folder, ava, round_id)
    sms_round.same_org(plan, ava, session)
    held = conversations(folder, plan)
    refuse_open(plan, held, commands, "sms-read reads a round back")
    waiting = [data for _, _, data in held if _unread(data)]
    backs = read_round(session.invoke, waiting, plan["botFlowId"], now=now, sleep=sleep)
    whole = sms_plan.planned(project, ava, session.org, folder=folder,
                             attempts=int(plan.get("attempts") or 1))  # fmt: skip
    lines = [f"SMS round {round_id} of {ava} in {session.org}, read back:"]
    taken = []
    for _, path, data in held:
        with sms_files.conversation_lock(path):
            data = sms_files.load(path) or data
            if _unread(data):
                _taken(data, backs.get(str(data.get("conversationId"))))
                sms_files.save(path, data)
        taken.append(data)
    greeting = sms_experience.greeting_of(taken)
    for entry, path, data in held:
        with sms_files.conversation_lock(path):
            data = sms_files.load(path) or data
            item = whole.item(entry["scenarioId"])
            lines.append(_checked(data, item, whole, plan, folder, entry, greeting))
            sms_files.save(path, data)
    finish = sms_round.flags(ava, session.org, round_id)
    waiting = [d for d in taken if (d.get("readBack") or {}).get("reason") not in (None, NOT_TAKEN)]
    if waiting:
        again = commands.line(session.org, "sms-read", *finish)
        lines.append(
            f"{len(waiting)} not read back yet: Genesys had not listed their sessions. Their "
            "checks stay not made and they cannot pass. Run it again in a few minutes, it keeps "
            f"what it read: {again}"
        )
    lines.append(
        "Next: a fresh judge (a Claude session that never saw this test) judges each "
        "conversation from its judge brief and writes its answer; sms-verdict keeps each "
        "answer, then: "
        f"{commands.line(session.org, 'sms-finish', *finish, launcher=False)}"
    )
    return lines


def _judge_extra(entry: dict) -> dict:
    """The customer's lines and persona, which the judge's brief shows it."""
    return {"customer_lines": list(entry.get("lines") or []), "persona_kind": entry.get("persona")}


def _unread(data: dict) -> bool:
    back = data.get("readBack")
    return back is None or bool(back.get("reason"))


def _taken(data: dict, back: ReadBack | None) -> None:
    if back is None:  # no text was taken
        data["readBack"] = {"sessionIds": [], "avaVersion": None, "path": [], "metrics": None,
                            "exitReason": None, "reason": NOT_TAKEN}  # fmt: skip
        return
    data["turns"] = list(back.turns)
    data["readBack"] = {
        "sessionIds": list(back.session_ids),
        "avaVersion": back.ava_version,
        "path": list(back.path),
        "metrics": back.metrics,
        "exitReason": back.exit_reason,
        "reason": back.reason,
    }


def _checked(data, item, whole, plan, folder, entry, greeting) -> str:
    """The conversation's checks, findings and experience kept, and its judge brief written; its
    line. `entry` is its plan entry, `greeting` the round's."""
    named = f"  {data['scenarioId']}, attempt {data['attempt']}"
    back = data["readBack"] or {}
    reason = back.get("reason")
    said = (
        f"read back (session {', '.join(back.get('sessionIds') or [])}, version "
        f"{back.get('avaVersion')})"
        if reason is None
        else f"not read back: {reason}"
    )
    if item is None:
        data["checked"], data["textFindings"], data["sentences"] = [], [], []
        data["experience"] = None
        data.setdefault("notes", []).append(GONE)
        return f"{named}: {said}; {GONE}"
    turns = data["turns"]
    checks = checked(item.scenario, turns, tool_names=whole.tool_names,
                     escalation_message=whole.escalation, metrics=back.get("metrics"),
                     read_back_reason=reason)  # fmt: skip
    first = sms_experience.first_reply_check(item.scenario, data, greeting, len(checks) + 1)
    checks = (*checks, first) if first else checks
    findings = text_findings(turns)
    data["experience"] = sms_experience.experience_of(
        data, item.scenario, checks, findings, greeting
    )
    data["checked"] = [c.as_dict() for c in checks]
    data["textFindings"] = [f.as_dict() for f in findings]
    data["sentences"] = list(item.sentences)
    verdicts = [c.verdict for c in checks]
    counts = (
        f"checks {verdicts.count('pass')} passed, {verdicts.count('fail')} failed, "
        f"{verdicts.count('not_checked')} not checked; {len(findings)} text finding"
        f"{'' if len(findings) == 1 else 's'}"
    )
    if data.get("verdict"):
        return f"{named}: {said}; {counts}; judged already"
    if not turns:
        return f"{named}: {said}; {counts}; {NOTHING_TO_JUDGE}"
    sid, attempt = data["scenarioId"], data["attempt"]
    brief = sms_files.judge_brief_of(folder, plan["ava"], plan["round"], sid, attempt)
    answer = sms_files.answer_of(folder, plan["ava"], plan["round"], sid, attempt)
    brief.write_text(
        judge_brief(
            scenario_id=sid, attempt=attempt, rules_text=whole.rules_text,
            rules_from=_RULES_FROM, checks=checks,
            findings=findings, sentences=item.sentences, turns=turns,
            ending=str(data.get("ending") or ""), read_back_reason=reason,
            answer_path=str(answer), **_judge_extra(entry),
        ),
        encoding="utf-8",
    )  # fmt: skip
    return f"{named}: {said}; {counts}; judge brief {brief}"
