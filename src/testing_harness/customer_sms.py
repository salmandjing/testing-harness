"""The customer report's SMS part (customer_copy.sms_part): an AVA's SMS result on its latest
tested version and test set, across its test runs as the voice part's is, in the words a customer
reads.

Picked by name, as the voice part is (customer_results): a conversation is named by the golden
test set's title for its scenario and the customer's first text; its result by its word and one
sentence why, with its three results (Tools, Answer, Tone) each with its own. For one that did
not pass, its texts: what the customer and the AVA wrote, never a tool's name, inputs or results.
Never a conversation, integration or flow id, a model, a file path or a score.

The record (sms_finish) holds ids, counts and results; the words are in the round's conversation
files on this machine, read only from the project's sms/ folder, never through a link out of it.
A conversation whose file is not there shows its result without the reasons and the texts."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

from testing_harness import (
    sms_experience,
    sms_files,
    sms_versions,
    sms_why,
    tools_down,
    voice_standing,
)
from testing_harness.customer_results import (
    FAIL,
    PASS,
    Names,
    failures_first,
    first_reply,
    first_sentence,
    local_day,
    plain_text,
    scenarios_status,
)
from testing_harness.project import Project, Record
from testing_harness.sms_converse import OPENER
from testing_harness.sms_ids import SMS_TEST_STAGE
from testing_harness.sms_judge_prompt import RESULT_LABELS
from testing_harness.sms_round import PLAYED, SCRIPTED
from testing_harness.voice_report_bits import objects, plain

NOT_JUDGED = "not judged"
# A fail the judge rested on a quote not found in the texts: it never decides a result alone.
UNVERIFIED_WHY = "The judge's quote for this was not found in the texts, so it is not counted."
# A text finding (sms_checks), as code words it: "voice wording in text 2: Thanks for calling".
_FINDING = re.compile(r"^(voice wording|long|markdown) in text (\d+)(?:: (.+?))?\.?$", re.I | re.S)
_FINDING_SAID = {
    "voice wording": "Text {n} uses phone wording",
    "long": "Text {n} is long for a text message",
    "markdown": "Text {n} has formatting a phone shows as symbols",
}


def latest(project: Project, key: str) -> Record | None:
    """The AVA's latest SMS test record, in any org; None when it has none."""
    found = [r for r in project.records if r.stage == SMS_TEST_STAGE and r.ava == key]
    return found[-1] if found else None


def sms(project: Project, key: str, folder: Path) -> dict | None:
    """The AVA's SMS result on its latest tested version and test set, as the voice part's
    (voice_standing.merged): each scenario's conversations from the latest test run that decided
    it, so a short rerun adds to what earlier runs found instead of hiding it. When (the latest
    run), the version its texts reached (sms_versions; a sentence when that is not the version
    the round expected), its counts, which test runs it comes from (`spanNote`), how many
    conversations were texted word for word and how many by an AI customer (`texted`), and each
    conversation failures first (title, first text, result, why, the three results with theirs
    and, when it did not pass, its texts); None for an AVA with no SMS test."""
    found = [r for r in project.records if r.stage == SMS_TEST_STAGE and r.ava == key]
    held = voice_standing.merged(found, _by_scenario)
    if held is None:
        return None
    named = Names(folder, key)
    entries = [entry for group, _ in held["scenarios"] for entry in group["entries"]]
    files = [_file(folder, entry) for entry in entries]
    shown = [_conversation(named, entry, data) for entry, data in zip(entries, files, strict=True)]
    counts = sms_versions.reached(files)
    record, runs = held["last"], held["runs"]
    ev = record.evidence
    ran = len(held["scenarios"])
    days = [local_day(r.at) or "" for r in runs]
    note = voice_standing.span_note(runs, days, ran, max(named.count(), ran))
    critical = list(dict.fromkeys(c for r in runs for c in r.evidence.get("critical") or []))
    modes = [r.evidence.get("mode") for group, r in held["scenarios"] for _ in group["entries"]]
    return {
        "on": local_day(record.at),
        "version": sms_versions.label(plain(ev.get("version")), counts),
        "versionNote": sms_versions.note(plain(ev.get("version")), counts),
        **({"spanNote": note} if note else {}),
        "status": scenarios_status(shown),
        "passed": sum(1 for c in shown if c["status"] == PASS),
        "of": len(shown),
        "conversations": failures_first(shown, lambda c: c["status"]),
        "firstReply": first_reply(sms_experience.round_of(entries, files, critical)),
        "texted": {"scripted": modes.count(SCRIPTED), "played": modes.count(PLAYED)},
        "toolsDown": tools_down.latest(runs),
    }


def _by_scenario(record: Record) -> list[dict]:
    """The record's conversations by scenario, in order, as voice_standing.merged takes them:
    {"id", "status", "entries"}. A scenario fails when one of its conversations did, passes when
    every one did, and is undecided otherwise."""
    held: dict[str, list[Mapping]] = {}
    for entry in objects(record.evidence.get("conversations")):
        if entry.get("scenarioId"):
            held.setdefault(str(entry["scenarioId"]), []).append(entry)
    out = []
    for sid, group in held.items():
        statuses = [str(e.get("status") or "") for e in group]
        status = FAIL if FAIL in statuses else PASS if set(statuses) == {PASS} else NOT_JUDGED
        out.append({"id": sid, "status": status, "entries": group})
    return out


def _conversation(named: Names, entry: Mapping, data: Mapping) -> dict:
    scenario = str(entry.get("scenarioId") or "")
    status = str(entry.get("status") or "").replace("_", " ")
    verdict = data.get("verdict") if isinstance(data.get("verdict"), dict) else None
    why = sms_why.sms_why(status, verdict, entry.get("why"), data.get("turns"))
    shown = {
        "title": named.title(scenario),
        "opening": named.opening(scenario),
        "status": status,
        "why": said(why) if why else None,
        "results": results(verdict),
    }
    if status != PASS:
        shown["turns"] = texts(data.get("turns"))
    return shown


def _file(folder: Path, entry: Mapping) -> dict:
    """The conversation's file when it is a .json under the project's sms/ folder, reached with
    no link out of it; else {}."""
    ref = str(entry.get("file") or "")
    root = Path(folder) / sms_files.FOLDER
    if not ref.endswith(".json") or root.is_symlink() or not root.is_dir():
        return {}
    target = Path(folder) / ref
    try:
        resolved = target.resolve(strict=True)
    except OSError:
        return {}
    if target.is_symlink() or not resolved.is_relative_to(root.resolve()):
        return {}
    return sms_files.load(resolved) or {}


def results(verdict: Mapping | None) -> list[dict]:
    """Tools, Answer and Tone, each with its word and why: what code failed it on first, else the
    judge's sentence. A fail of the judge's own on a quote not found in the texts (unverified) is
    not judged, as it is for the conversation's own result. [] for no verdict."""
    out = []
    for item in objects(verdict.get("results")) if isinstance(verdict, Mapping) else []:
        name = RESULT_LABELS.get(str(item.get("result")))
        if name is None:
            continue
        forced = [w for w in item.get("forcedBy") or [] if isinstance(w, str) and w]
        word = str(item.get("verdict") or "").replace("_", " ")
        if word == FAIL and item.get("unverified") is True and not forced:
            out.append({"name": name, "verdict": NOT_JUDGED, "why": UNVERIFIED_WHY})
            continue
        out.append(
            {"name": name, "verdict": word, "why": said(forced[0] if forced else item.get("why"))}
        )
    return out


def said(text: object) -> str | None:
    """An SMS reason as a customer reads it: a text finding in words (with the phone wording it
    used), else its first sentence, with no id of a conversation."""
    held = plain_text(text)
    found = _FINDING.match(held)
    if not found:
        return first_sentence(held)
    kind, number, quote = found.group(1).lower(), found.group(2), found.group(3)
    base = _FINDING_SAID[kind].format(n=number)
    if kind == "voice wording" and quote and quote.strip():
        return f'{base}: "{quote.strip()}".'
    return base + "."


def texts(turns: object) -> list[dict]:
    """The texts as the customer reads them: what the customer wrote and what the AVA wrote back
    (its replies to one text joined), never what a tool was sent or returned. The tool's own
    opener (sms_play) is marked `opener`, so the page names the tool as its sender."""
    out = []
    for turn in objects(turns):
        own = turn.get("replies") or [turn.get("reply")]
        replies = [r.strip() for r in own if isinstance(r, str) and r.strip()]
        user = turn.get("user")
        shown = {"caller": user if isinstance(user, str) else None,
                 "ava": "\n".join(replies) or None}  # fmt: skip
        out.append({**shown, OPENER: True} if turn.get(OPENER) is True else shown)
    return out
