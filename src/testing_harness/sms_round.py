"""sms-round: an SMS test round opened for one AVA in a test org, in one of two modes, with no
org object written and no text sent.

- **scripted**: the engine sends each scenario's caller lines word for word (sms-play), no model
  at all; a scenario with no caller line is refused for it.
- **played**: a Claude session plays the customer of each conversation, one text at a time
  (sms-turn, then sms-close), from a brief this command writes (sms_caller.customer_brief): the
  scenario's goal and lines to follow in spirit, the rules of a text, when to stop, and the exact
  command lines to run.

Each scenario is played --attempts times; without it, once, and a critical scenario three times
(sms_plan.attempts_of), all of which must pass.

Refused before anything is written: SMS testing not on for the AVA in the org, what reads as a
real card number or IBAN in a scenario (never named), a target that changed since sms-target, a
named bot flow that no longer calls the AVA. (A production org is refused by the command line
before this runs.) Then the next round's folder (R01, R02, ...) holds plan.json (sms_files) and,
in played mode, one brief per conversation. The round's plan is what every later command of the
round reads (conversation): the mode, the ids the setup recorded, and each conversation's file.

Reads the org (the checks above) and writes the round's files only. Returns lines; only the
command line prints."""

from __future__ import annotations

import shlex
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from testing_harness import sms_files, sms_flows, sms_only, sms_plan, sms_state, voice_golden
from testing_harness.project import Project
from testing_harness.session import Session
from testing_harness.sms_caller import TURN_LIMIT, customer_brief
from testing_harness.sms_flows import VOICE_BOT
from testing_harness.sms_state import SmsRefused

SCRIPTED, PLAYED = "scripted", "played"
CUSTOMER = {SCRIPTED: "the script", PLAYED: "a Claude session"}


@dataclass(frozen=True)
class Commands:
    """How a brief and the printed next steps name a command of the round: `uv run th <project>
    <command> ...`, from the tool's folder when `root` is given (a brief is run from anywhere)."""

    project: str
    root: Path | None = None

    def line(self, org: str, command: str, *flags: str, launcher: bool = True) -> str:
        """The command line, each value shell-quoted (a flag's value given as `--flag value`).
        `launcher` is kept for callers that pass it; this tool needs none."""
        head = f"cd {shlex.quote(str(self.root))} && " if self.root is not None else ""
        return head + " ".join([f"uv run th {shlex.quote(self.project)} {command}", *flags])


def flags(ava: str, org: str, round_id: str, scenario: str | None = None, attempt=None) -> list:
    out = [f"--ava {shlex.quote(ava)}", f"--org {shlex.quote(org)}", f"--round {round_id}"]
    if scenario is not None:
        out.append(f"--scenario {shlex.quote(scenario)}")
    if attempt is not None:
        out.append(f"--attempt {attempt}")
    return out


def open_round(
    project: Project,
    ava: str,
    session: Session,
    *,
    folder: Path,
    commands: Commands,
    only: Sequence[str] | None,
    attempts: int | None,
    scripted: bool,
) -> list[str]:
    """The next round, its plan and its briefs, and the lines to print."""
    setup = sms_state.same_org(project, ava, session).evidence
    plan = sms_plan.planned(project, ava, session.org, folder=folder, only=only,
                            attempts=attempts or 1)  # fmt: skip
    if scripted:
        sms_plan.refuse_scripted(plan)
    sms_only.check_current(project, ava, session)
    sms_flows.check_current(project, ava, session, setup)
    tested = sms_flows.aimed(project, ava, session.org)
    version_said, calls = sms_flows.version_lines(session, setup, tested, plan.version)
    mode = SCRIPTED if scripted else PLAYED
    org = session.org
    round_id = sms_files.next_round(folder, ava)
    attempts_by = {i.scenario.id: sms_plan.attempts_of(i, attempts) for i in plan.items}
    played = [
        (item, attempt)
        for item in plan.items
        for attempt in range(1, attempts_by[item.scenario.id] + 1)
    ]
    kinds = sms_plan.personas(len(played), played=mode == PLAYED)
    conversations = []
    for (item, attempt), persona in zip(played, kinds, strict=True):
        sid = item.scenario.id
        brief = None
        if mode == PLAYED:
            path = sms_files.brief_of(folder, ava, round_id, sid, attempt)
            at = flags(ava, org, round_id, sid, attempt)
            path.write_text(
                _customer_brief(
                    item.brief, attempt=attempt,
                    turn_command=commands.line(org, "sms-turn", *at, "--text='TEXT'"),
                    close_command=commands.line(
                        org, "sms-close", *at, "--stop STOP", "--why='WHY'"
                    ),
                    persona_kind=persona,
                ),
                encoding="utf-8",
            )  # fmt: skip
            brief = sms_files.relative(folder, path)
        conversations.append(
            {
                "scenarioId": sid,
                "attempt": attempt,
                "file": sms_files.relative(
                    folder, sms_files.file_of(folder, ava, round_id, sid, attempt)
                ),
                "brief": brief,
                "lines": list(item.brief.lines),
                "persona": persona,
            }
        )
    held = {
        "round": round_id,
        "ava": ava,
        "org": org,
        "orgId": session.org_id,
        "mode": mode,
        "customer": CUSTOMER[mode],
        "attempts": attempts or 1,
        "attemptsBy": attempts_by,
        "critical": [i.scenario.id for i in plan.items if i.scenario.critical],
        "version": plan.version,
        "testSet": voice_golden.fingerprint(folder, ava),  # voice_standing
        "agent": plan.agent,
        "standalone": plan.standalone,
        "integrationId": setup["integration"]["id"],
        "flowId": (setup.get("flow") or {}).get("id"),
        "botFlowId": setup["botFlow"]["id"],
        "botFlowKind": setup["botFlow"].get("kind"),  # sms-play opens a voice bot flow's own way
        "botFlowCalls": calls,
        "turnLimit": TURN_LIMIT,
        "scenarios": [i.scenario.id for i in plan.items],
        "conversations": conversations,
    }
    sms_files.save(sms_files.round_dir(folder, ava, round_id) / sms_files.PLAN, held)
    return _said(held, folder, commands, version_said)


def _customer_brief(brief, *, persona_kind: str | None, **kw) -> str:
    """The customer's brief, with its persona (None renders none)."""
    return customer_brief(brief, persona_kind=persona_kind, **kw)


def _said(plan: dict, folder: Path, commands: Commands, version_said: list[str]) -> list[str]:
    ava, org, round_id, mode = plan["ava"], plan["org"], plan["round"], plan["mode"]
    count = len(plan["conversations"])
    scenarios, attempts = len(plan["scenarios"]), plan["attempts"]
    by = plan.get("attemptsBy") or {}
    more = [f"{sid}: {n} attempts" for sid, n in by.items() if n != attempts]
    critical = f"; critical {', '.join(more)}" if more else ""
    lines = [
        f"SMS round {round_id} of {ava} in {org}: {mode}, {count} conversation"
        f"{'' if count == 1 else 's'} ({scenarios} scenario{'' if scenarios == 1 else 's'} x "
        f"{attempts} attempt{'' if attempts == 1 else 's'}{critical}), {plan['agent']} version "
        f"{plan['version']}",
        *version_said,
        f"  plan: {folder / sms_files.FOLDER / ava / round_id / sms_files.PLAN}",
    ]
    for held in plan["conversations"]:
        named = f"  {held['scenarioId']}, attempt {held['attempt']}"
        if held["brief"]:
            persona = f" ({held['persona']} customer)" if held.get("persona") else ""
            lines.append(f"{named}: brief {folder / held['brief']}{persona}")
        else:
            many = len(held["lines"])
            after = ' after the tool\'s own "Hi"' if plan.get("botFlowKind") == VOICE_BOT else ""
            lines.append(
                f"{named}: {many} line{'' if many == 1 else 's'}, sent word for word{after}"
            )
    read = commands.line(org, "sms-read", *flags(ava, org, round_id))
    if mode == PLAYED:
        lines.append(
            "Each conversation: a Claude session plays the customer from its brief (sms-turn, then "
            f"sms-close). Once every one is closed: {read}"
        )
    else:
        lines.append(f"Next: {commands.line(org, 'sms-play', *flags(ava, org, round_id))}")
        lines.append(f"Then: {read}")
    lines.append("Nothing was written to the org.")
    return lines


def conversation(plan: dict, scenario: str, attempt: int) -> dict:
    """The plan's entry for one conversation, or SmsRefused naming the round's conversations."""
    for held in plan.get("conversations") or []:
        if held.get("scenarioId") == scenario and held.get("attempt") == attempt:
            return held
    named = "; ".join(
        f"{c.get('scenarioId')}, attempt {c.get('attempt')}"
        for c in plan.get("conversations") or []
    )
    raise SmsRefused(
        f"round {plan.get('round')} has no conversation {scenario}, attempt {attempt}: its "
        f"conversations are {named or 'none'}"
    )


def same_org(plan: dict, ava: str, session: Session) -> None:
    """SmsRefused when the round was opened for another AVA or org than the command names."""
    if plan.get("ava") != ava or plan.get("org") != session.org:
        raise SmsRefused(
            f"round {plan.get('round')} was opened for {plan.get('ava')} in {plan.get('org')}, "
            f"not {ava} in {session.org}"
        )
    if plan.get("orgId") and plan["orgId"] != session.org_id:
        raise SmsRefused(
            f"round {plan.get('round')} was opened in org {plan['orgId']}, and the credentials "
            f"reach {session.org_id}"
        )
