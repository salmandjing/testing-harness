"""The quote check and the version stamp of a voice round's judge, in this tool's Python after the
bundled judge: no edit to the bundled code, nothing paid for.

- **Quotes at their turn.** The bundled judge writes its evidence with «quotes» of what was said
  and "table turn N" citations (briefs.js, evidence-pack.js), the table being the Genesys
  authoritative timeline (genesys/<slot>.recording-timeline.json `sequence`). For each assertion
  the judge failed and each voice score the scorecard found below its bar, the quote is looked
  for in what was said at the table turn cited nearest it (the citation before it or after it),
  spacing, case and quote marks set aside and "..." read as a gap (sms_judge.found_in, the SMS
  judge's own check). What was said at a turn is the AVA's words, and, since the call is judged
  as the caller heard it, the line's own greeting before the AVA (a `flow` row holding words,
  never the placeholder note of a greeting with none). A below-bar score's quotes are its
  below_bar_evidence items (`quote` at `when`) and its voice_dimensions evidence. One quote found
  is enough; none found, none given, no turn cited, or no timeline to look in, and the fail is
  unverified: it never decides a call's status alone (voice_results). A verdict on an assertion
  the scenario file does not hold is not reported, as voice_results does not report it.
- **The timeline read.** Only an authoritative timeline holding a caller turn (said_on), as the
  customer experience signals read it (voice_experience): a call with none has no turn to look
  in.
- **What an unverified fail says.** Only the scenario file's own words (an assertion's id, kind
  and text), a score and its bar as numbers, and the table turn: never the judge's quote.
- **The stamp.** The judge model the call's judge files name (`judge_model`, else what follows
  "unified-audio-judge:" in `judged_by`), the first 12 hex of the sha256 of the bundle's
  templates/judge-prompt.md and scripts/lib/policy.js as shipped, and of the rules file the round
  judged against (the suite's ava-spec.md). Each is None when its source is missing.

Pure but for reading those files."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from testing_harness.sms_judge import found_in
from testing_harness.voice_rounds import JUDGE, obj, read, text
from testing_harness.voice_scores import DIMENSION_LABELS, shown

BUNDLE = Path(__file__).resolve().parents[2] / "vendor" / "voice-uat" / "aux-ava-voice-tests"
PROMPT_FILES = ("templates/judge-prompt.md", "scripts/lib/policy.js")
RULES = "ava-spec.md"
GENESYS, TIMELINE = "genesys", ".recording-timeline.json"
SHA_CHARS = 12
_QUOTED = re.compile(r"«([^»]*)»")
_TURN = re.compile(r"(?i)\btable turn (\d{1,3})\b")
_JUDGED_BY = "unified-audio-judge:"
_PLATFORM = "(platform "
_HEARD = ("ava", "flow")  # the far end the caller hears: the AVA, and the line before it
_NOTE = "note"  # a flow row that only notes a greeting the files hold no words of
NO_QUOTE = "no quote of the AVA's words"
NO_TURN = "its quote cites no table turn"
NO_TIMELINE = "no Genesys timeline to find its quote in"


@dataclass(frozen=True)
class Unverified:
    """One fail whose quote was not found: `what` it is ("A2 must", "Listening 3 < 4"), what the
    record says of it, and whether it is one of the reasons the scorecard gave for failing the
    call (a failed must assertion, a score below its bar)."""

    what: str
    said: str
    reason: bool


def ava_said(sequence: object) -> dict[int, str]:
    """What the caller heard at each table turn of a timeline's sequence: the AVA's words, and
    the line's greeting before it; a platform placeholder ("(platform AgentRequestedByUser)") and
    a greeting's note are no words."""
    out: dict[int, str] = {}
    for row in sequence if isinstance(sequence, list) else []:
        turn, words = obj(row).get("turn"), text(obj(row).get("text"))
        if row.get("who") not in _HEARD or not isinstance(turn, int) or isinstance(turn, bool):
            continue
        if row.get("who") == "flow" and row.get("source") == _NOTE:
            continue
        if words and not words.startswith(_PLATFORM):
            out[turn] = words
    return out


def timeline_rows(round_dir: Path, slot: str) -> tuple[dict | None, list[dict]]:
    """The call's authoritative timeline and its rows; (None, []) when it has none, it is not
    authoritative, or it holds no caller turn."""
    timeline = read(round_dir / GENESYS / f"{slot}{TIMELINE}")
    if timeline is None or not timeline.get("authoritative"):
        return None, []
    rows = [r for r in timeline.get("sequence") or [] if isinstance(r, dict)]
    return (timeline, rows) if any(r.get("who") == "caller" for r in rows) else (None, [])


def said_on(round_dir: Path, slot: str) -> dict[int, str]:
    """What the caller heard at each table turn of the call (ava_said); {} with no timeline."""
    return ava_said(timeline_rows(round_dir, slot)[1])


# --- quotes ---------------------------------------------------------------------------------------


def _cited(evidence: str) -> list[tuple[str, list[int]]]:
    """Each «quote» of `evidence` with the table turns cited nearest it, before and after."""
    turns = [(m.start(), int(m.group(1))) for m in _TURN.finditer(evidence)]
    out = []
    for match in _QUOTED.finditer(evidence):
        before = [turn for at, turn in turns if at < match.start()]
        after = [turn for at, turn in turns if at > match.end()]
        out.append((match.group(1), [*before[-1:], *after[:1]]))
    return out


def _why(sources: Iterable[tuple[str, list[int]]], said: Mapping[int, str]) -> str | None:
    """None when a quote is found at one of its turns; else why not, the first reason found."""
    held = [(quote, turns) for quote, turns in sources if quote.strip(" .…")]
    if not held:
        return NO_QUOTE
    if not said:
        return NO_TIMELINE
    if not any(turns for _, turns in held):
        return NO_TURN
    for quote, turns in held:
        if any(found_in(quote, said.get(turn, "")) for turn in turns):
            return None
    cited = sorted({turn for _, turns in held for turn in turns})
    named = ", ".join(map(str, cited))
    return f"its quote is not in what the AVA said at table turn {named}"


def _assertions(scenario: Mapping, judge: Mapping, said: Mapping[int, str]) -> list[Unverified]:
    written = {
        text(a.get("id")): a for a in scenario.get("assertions") or [] if isinstance(a, dict)
    }
    out = []
    for verdict in judge.get("assertions") or []:
        own = written.get(text(obj(verdict).get("id")))
        if own is None or verdict.get("verdict") != "fail":
            continue
        why = _why(_cited(str(verdict.get("evidence") or "")), said)
        if why is not None:
            what = f"{own['id']} {own.get('kind')}"
            out.append(
                Unverified(what, f"{what}: {own.get('text')}: {why}", own.get("kind") == "must")
            )
    return out


def _below_bar(judge: Mapping, key: str) -> list[tuple[str, list[int]]]:
    """A dimension's quotes: its below_bar_evidence items (a bare quote is one quote) at their
    `when`, and the «quotes» of its voice_dimensions evidence at its timestamps."""
    out = []
    for item in judge.get("below_bar_evidence") or []:
        if obj(item).get("dimension") != key:
            continue
        quote = str(item.get("quote") or "")
        turns = [int(t) for t in _TURN.findall(str(item.get("when") or ""))]
        inner = _QUOTED.findall(quote)
        out += [(q, turns) for q in inner] if inner else [(quote, turns)]
    dimension = obj(obj(judge.get("voice_dimensions")).get(key))
    stamps = " ".join(str(s) for s in dimension.get("timestamps") or [])
    turns = [int(t) for t in _TURN.findall(stamps)]
    for quote, near in _cited(str(dimension.get("evidence") or "")):
        out.append((quote, near or turns))
    return out


def _scores(judge: Mapping, scored: Mapping, said: Mapping[int, str]) -> list[Unverified]:
    out = []
    for key, bar in obj(scored.get("voice")).items():
        if key not in DIMENSION_LABELS or obj(bar).get("pass") is not False:
            continue
        why = _why(_below_bar(judge, key), said)
        if why is not None:
            what = (
                f"{DIMENSION_LABELS[key]} {shown(bar.get('score'))} < {shown(bar.get('threshold'))}"
            )
            out.append(Unverified(what, f"{what}: {why}", True))
    return out


def unverified(
    scenario: Mapping, judge: Mapping | None, scored: Mapping, said: Mapping[int, str]
) -> list[Unverified]:
    """Each failed assertion (the scenario file's order of the judge's verdicts) and each voice
    score below its bar (the scorecard's) whose quote is not where it is cited."""
    if judge is None:
        return []
    return [*_assertions(scenario, judge, said), *_scores(judge, scored, said)]


def held_back(scored: Mapping, found: Sequence[Unverified], checked: Sequence[str]) -> bool:
    """Whether the scorecard failed the call on unverified fails alone: no checked finding stands,
    and every reason it gave is one of them (the reasons are counted, never read)."""
    reasons = scored.get("reasons")
    return (
        scored.get("status") == "fail"
        and bool(found)
        and not checked
        and isinstance(reasons, list)
        and len(reasons) == sum(u.reason for u in found)
    )


# --- the judge's version ------------------------------------------------------------------------


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:SHA_CHARS]


def prompt_sha(bundle: Path = BUNDLE) -> str | None:
    """The hash of the bundled judge's prompt template and policy as shipped; None when one is
    missing."""
    try:
        return _sha(b"".join((bundle / name).read_bytes() for name in PROMPT_FILES))
    except OSError:
        return None


def judged_by(judge: Mapping | None) -> dict | None:
    """Who judged a call: {"model", "secondLook", "why"} (the second look's reasons, the bundled
    judge's codes), None when it was not judged."""
    if not judge:
        return None
    second = judge.get("judge_escalated") is True
    reasons = judge.get("escalation_reasons") if second else None
    why = [str(r) for r in reasons or [] if isinstance(r, str)]
    return {"model": _model(judge), "secondLook": second, "why": why}


def _model(judge: Mapping) -> str | None:
    model = text(judge.get("judge_model"))
    if model:
        return model
    by = text(judge.get("judged_by")) or ""
    return by.removeprefix(_JUDGED_BY) or None if by.startswith(_JUDGED_BY) else None


def judge_stamp(round_dir: Path, slots: Sequence[str], bundle: Path = BUNDLE) -> dict | None:
    """The version of the judge of these calls: {model, promptSha, rulesSha}; None when none of
    them was judged. Several models are named in order, joined by commas."""
    judges = [read(round_dir / JUDGE / f"{slot}.json") for slot in slots]
    held = [judge for judge in judges if judge is not None]
    if not held:
        return None
    models = sorted({model for judge in held if (model := _model(judge))})
    try:
        rules = _sha((round_dir.parent.parent / RULES).read_bytes())
    except OSError:
        rules = None
    return {"model": ", ".join(models) or None, "promptSha": prompt_sha(bundle), "rulesSha": rules}
