"""sms-verdict: a judge's answer on one conversation, checked and kept in its conversation file.
No org, no project lock: it writes that file only, under its own lock.

Refused, with the file unchanged and every problem said, so the judge can be asked again: a round
or conversation not in the plan, a conversation not read back yet (sms-read first), an answer file
that is not there or not JSON, and an answer that does not hold the schema's shape (sms_judge.
problems). Refused too, unless `accept_unverified`: a fail (a sentence's or a result's) whose quote
is not in what the AVA wrote at the turn it gives (sms_judge.quote_problems). That refusal goes
back to the same judge once; refused again for its quotes, it runs sms-verdict with
--accept-unverified, which keeps those quotes marked unverified (an unverified fail never decides
the status alone). A malformed answer is never taken, accepted or not.

A taken answer becomes the verdict (sms_judge.verdict_of): its three results, Tools, Answer and
Tone, failed where a check, a failed sentence or a text finding says so, whatever the judge said; a
customer gone off script leaving the conversation not judged, never blamed on the AVA. It names
its judge (`judge`: the --judged-by name as the model, prompt_sha, and the sha of the rules read
back from the conversation's judge brief, None when that brief is not there). A verdict given
again replaces the one before, and says so. Returns lines; only the command line prints."""

from __future__ import annotations

import json
from pathlib import Path

from testing_harness import sms_files, sms_round
from testing_harness.sms_checks import Check, TextFinding
from testing_harness.sms_judge import code_failed, problems, quote_problems, verdict_of
from testing_harness.sms_judge_prompt import prompt_sha, rules_of, sha
from testing_harness.sms_state import SmsRefused


def take(
    ava: str,
    org: str,
    *,
    folder: Path,
    round_id: str,
    scenario: str,
    attempt: int,
    answer_file: Path,
    judged_by: str | None,
    accept_unverified: bool = False,
) -> list[str]:
    """The answer in `answer_file` kept as the conversation's verdict; the lines to print."""
    plan = sms_files.load_plan(folder, ava, round_id)
    if plan.get("ava") != ava or plan.get("org") != org:
        raise SmsRefused(
            f"round {round_id} was opened for {plan.get('ava')} in {plan.get('org')}, not {ava} "
            f"in {org}"
        )
    sms_round.conversation(plan, scenario, attempt)
    path = sms_files.file_of(folder, ava, round_id, scenario, attempt)
    named = f"{scenario}, attempt {attempt}"
    answer = _answer(answer_file)
    with sms_files.conversation_lock(path):
        data = sms_files.load(path)
        if data is None or data.get("checked") is None:
            raise SmsRefused(
                f"conversation {named} of round {round_id} is not read back yet: sms-read "
                f"--ava {ava} --org {org} --round {round_id} first"
            )
        sentences = list(data.get("sentences") or [])
        found = problems(answer, sentences)
        if found:
            raise SmsRefused(
                f"the answer in {answer_file} was not kept; what is wrong:\n"
                + "\n".join(f"  - {p}" for p in found)
                + "\nFix it and run sms-verdict again."
            )
        turns = data.get("turns") or []
        checks = [Check.from_dict(c) for c in data["checked"]]
        findings = [TextFinding.from_dict(f) for f in data.get("textFindings") or []]
        unfound = quote_problems(answer, turns, code_failed(checks, findings))
        if unfound and not accept_unverified:
            raise SmsRefused(_unfound(answer_file, unfound))
        verdict = verdict_of(
            answer,
            scenario_id=scenario,
            checks=checks,
            findings=findings,
            sentences=sentences,
            turns=turns,
            judged_by=judged_by,
            judge=_judge(folder, ava, round_id, scenario, attempt, judged_by),
        )
        again = data.get("verdict") is not None
        data["verdict"] = verdict.as_dict()
        data["judgedBy"] = judged_by
        sms_files.save(path, data)
    return _said(verdict, named, round_id, judged_by, again)


def _unfound(answer_file: Path, unfound: list[str]) -> str:
    return (
        f"the answer in {answer_file} was not kept: a fail must quote "
        "the AVA's words at the turn it gives, and these do not:\n"
        + "\n".join(f"  - {p}" for p in unfound)
        + "\nSend this to the same judge to fix, once. Refused again for its quotes, run "
        "sms-verdict again with --accept-unverified: they are kept marked unverified, and an "
        "unverified fail never decides the conversation alone."
    )


def _judge(folder: Path, ava: str, round_id: str, scenario: str, attempt: int, judged_by):
    """The judge's version: the model as named, the brief's prompt_sha and its rules' sha."""
    brief = sms_files.judge_brief_of(folder, ava, round_id, scenario, attempt)
    try:
        rules = rules_of(brief.read_text(encoding="utf-8"))
    except OSError:
        rules = None
    return {
        "model": judged_by,
        "promptSha": prompt_sha(),
        "rulesSha": sha(rules) if rules is not None else None,
    }


def _answer(answer_file: Path) -> object:
    try:
        text = Path(answer_file).read_text(encoding="utf-8")
    except OSError as exc:
        raise SmsRefused(f"the answer file {answer_file} could not be read: {exc}") from exc
    try:
        return json.loads(text)
    except ValueError as exc:
        raise SmsRefused(
            f"the answer in {answer_file} is not JSON ({exc}): write one JSON object and nothing "
            "else, then run sms-verdict again"
        ) from exc


def _said(verdict, named: str, round_id: str, judged_by: str | None, again: bool) -> list[str]:
    checks = [c.verdict for c in verdict.checked]
    judged = [j.verdict for j in verdict.judged]
    unfound = [j.id for j in verdict.judged
               if j.verdict == "pass" and not j.quote_found]  # fmt: skip
    line = (
        f"verdict on {named} of round {round_id}: {verdict.status.replace('_', ' ')} (checks "
        f"{checks.count('pass')} passed, {checks.count('fail')} failed; sentences "
        f"{judged.count('pass')} passed, {judged.count('fail')} failed, "
        f"{judged.count('not_exercised')} not exercised)"
    )
    lines = [line + (f"; judged by {judged_by}" if judged_by else "")]
    if verdict.reason:
        lines.append(f"  {verdict.reason}")
    if verdict.unverified:
        lines.append(f"  kept unverified: {', '.join(verdict.unverified)}")
    lines.append(
        "  " + ", ".join(f"{r.name} {r.verdict.replace('_', ' ')}" for r in verdict.results)
    )
    forced = [r for r in verdict.results if r.forced_by]
    lines += [f"  {r.name} failed by code: {'; '.join(r.forced_by)}" for r in forced]
    if unfound:
        lines.append(f"  a pass on a quote not found where it says: {', '.join(unfound)}")
    if again:
        lines.append("  it replaces the verdict given before")
    return lines
