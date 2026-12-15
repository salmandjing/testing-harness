"""sms-report: one SMS test as a single HTML file a reader opens anywhere. It wears the voice
report's look (voice_report_look: its fonts and stylesheet, inlined, no logo) with a few rules of
its own for the chat bubbles, and fetches nothing. From the round's SMS test record and its
conversation files: the run (its mode, who judged, its counts, why it stopped), then each
conversation, failures first: its verdict and, when it did not pass, why in one sentence
(sms_why) above its texts as bubbles (the customer's on the right, the AVA's on the left); under
them, how it was judged: the three results (Tools, Answer, Tone), each with its reason in a
sentence, a pass's too. A conversation that passed folds its texts and how it was judged. Every
value is escaped. Not an official Genesys product, as the page says at its foot.
Reads the project and its folder; no org. Returns lines; only the command line prints."""

from __future__ import annotations

import html
from collections.abc import Mapping, Sequence
from pathlib import Path

from testing_harness import sms_files, sms_versions, sms_why
from testing_harness import voice_report_look as look
from testing_harness.durable import write_whole
from testing_harness.project import Project, Record
from testing_harness.sms_converse import OPENER
from testing_harness.sms_ids import SMS_TEST_STAGE
from testing_harness.sms_judge_prompt import RESULT_LABELS
from testing_harness.sms_state import SmsRefused

# Who sent a turn marked OPENER (sms_play), as the thread labels it.
OPENER_WHO = "the test tool (its opener: a voice bot flow answers the first text with its greeting)"

REPORTS = "reports"
HEAD = (
    '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
    '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
    '<meta name="color-scheme" content="light dark">\n'
)
# The bubbles, on the stylesheet's own tokens, so both themes hold.
OWN = """
.sms-thread{display:grid;gap:8px;padding:4px 0}
.sms-bubble{max-width:78%;padding:9px 13px;border-radius:16px;line-height:1.4;
  overflow-wrap:anywhere;white-space:pre-wrap;box-shadow:var(--card)}
.sms-bubble.customer{justify-self:end;background-color:var(--fill);background-image:var(--thumb);
  color:var(--on-thumb);border-bottom-right-radius:4px}
.sms-bubble.ava{justify-self:start;background:var(--surface);border:1px solid var(--line);
  border-bottom-left-radius:4px}
.sms-who{font-size:11px;color:var(--muted);margin:0 6px}
.sms-who.customer{justify-self:end}
.sms-list{display:grid;gap:6px;margin:0;padding:0;list-style:none}
.sms-list li{display:grid;grid-template-columns:auto minmax(0,1fr);gap:4px 10px;align-items:start}
.sms-quote{grid-column:2;color:var(--muted);font-style:italic;overflow-wrap:anywhere}
.sms-run{padding:20px 22px;display:grid;gap:10px;margin:18px 0}
.sms-conv{margin:18px 0}
.sms-foot{margin:28px 0 18px;font-size:12px;color:var(--muted)}
"""
NOT_OFFICIAL = (
    "Not an official Genesys product. The texts are the test conversations' own; the result is "
    "advisory and certifies nothing."
)


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _tone(word: str) -> str:
    return {"pass": "pass", "fail": "fail"}.get(word, "other")


def _badge(word: object) -> str:
    shown = str(word or "not judged").replace("_", " ")
    return f'<span class="badge {_tone(str(word))}">{_e(shown)}</span>'


def _record(project: Project, ava: str, org: str, round_id: str | None) -> Record:
    found = [
        r
        for r in project.lane_records(ava, org)
        if r.stage == SMS_TEST_STAGE and (round_id is None or r.evidence.get("round") == round_id)
    ]
    if not found:
        named = f" round {round_id}" if round_id else ""
        raise SmsRefused(
            f"no SMS test{named} of {ava} in {org} is recorded: sms-finish records a round"
        )
    return found[-1]


def write(
    project: Project,
    ava: str,
    org: str,
    *,
    folder: Path,
    ava_name: str,
    org_name: str,
    out: Path | None = None,
    round_id: str | None = None,
) -> tuple[Path, list[str]]:
    """The report of the latest SMS test of the AVA in `org` (or of `round_id`), written to `out`
    (default: sms/reports/<ava>-<round>.html in the project folder)."""
    record = _record(project, ava, org, round_id)
    held = record.evidence
    named = str(held.get("round") or "")
    target = out or Path(folder) / sms_files.FOLDER / REPORTS / f"{ava}-{named}.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    conversations = [c for c in held.get("conversations") or [] if isinstance(c, dict)]
    files = [sms_files.load(Path(folder) / str(c.get("file") or "")) or {} for c in conversations]
    page = render(held, record, ava_name, org_name, list(zip(conversations, files, strict=True)))
    write_whole(target, page)
    return target, [f"wrote {target}: one file, nothing fetched; open it in a browser"]


def _version(expected: object, files: Sequence[Mapping]) -> str | None:
    """The version the texts reached (sms_versions), and the expected one beside it when they
    differ: "41.0 reached (42.0 expected)"."""
    counts = sms_versions.reached(files)
    named = sms_versions.label(expected, counts)
    if sms_versions.note(expected, counts) is None:
        return named
    return f"{named} reached ({str(expected).strip()} expected)"


def render(
    held: Mapping, record: Record, ava_name: str, org_name: str, pairs: Sequence[tuple[dict, dict]]
) -> str:
    """The whole document as text."""
    named = str(held.get("round") or "")
    title = f"SMS test, {ava_name}" + (f", round {named}" if named else "")
    word = record.status
    judges = [str(j) for j in held.get("judgedBy") or [] if isinstance(j, str)]
    facts = [
        ("Org", org_name),
        ("Round", named),
        ("Started", record.at),
        ("Version", _version(held.get("version"), [data for _, data in pairs])),
        ("Mode", held.get("mode")),
        ("Customer", held.get("customer")),
        ("Judged by", ", ".join(judges) or "none"),
    ]
    shown = "".join(f"<div><dt>{_e(k)}</dt><dd>{_e(v)}</dd></div>" for k, v in facts if v)
    parts = [
        f"{HEAD}<title>{_e(title)}</title><style>{look.fonts()}{look.style()}{OWN}{sms_why.STYLE}"
        "</style>",
        "</head><body>",
        '<div class="hero"><header class="appbar"><div class="wrap"><div class="mark">'
        '<span>AVA Testing Harness</span></div><p class="kind">SMS test</p></div></header>'
        '<div class="head"><div class="wrap"><div class="doctitle"><p>SMS test report</p>'
        f'<h1>{_e(ava_name)}</h1></div><dl class="docline">{shown}</dl></div></div></div>',
        f'<main class="wrap">{_run(held, word)}',
        *(
            _conversation(c, f, i)
            for i, (c, f) in enumerate(
                sms_why.failures_first(list(pairs), lambda p: p[0].get("status")), 1
            )
        ),
        f'<p class="sms-foot">{_e(NOT_OFFICIAL)}</p>',
        "</main></body></html>\n",
    ]
    return "\n".join(parts)


def _run(held: Mapping, word: str) -> str:
    rows = [
        f"{_badge(word)} {_e(held.get('summary'))}",
        f"{_e(held.get('passed'))} passed, {_e(held.get('failed'))} failed, "
        f"{_e(held.get('notJudged'))} not judged",
    ]
    if held.get("reason"):
        rows.append(f"stopped: {_e(held['reason'])}")
    body = "".join(f"<p>{row}</p>" for row in rows)
    return f'<section class="card sms-run" aria-label="The run">{body}</section>'


def _conversation(entry: dict, data: dict, index: int) -> str:
    """A conversation: its head; one that did not pass says why in one sentence (sms_why) and
    shows its texts and how it was judged, open; one that passed folds it all."""
    verdict = data.get("verdict") if isinstance(data.get("verdict"), dict) else {}
    status = str(entry.get("status") or "")
    head = (
        f'<div class="scenario-head"><span>{index}</span><h2 id="conversation-{index}">'
        f"{_e(entry.get('scenarioId'))}, attempt {_e(entry.get('attempt'))}</h2>"
        f"{_badge(status)}</div>"
    )
    # what the record and the file keep, never the read-back's reason (the texts already say
    # when the AVA's tools could not be read back)
    unjudged = entry.get("why") or data.get("unjudgedWhy")
    said = sms_why.sms_why(status, data.get("verdict"), unjudged, data.get("turns"))
    texts = _thread(data.get("turns") or [], index)
    held = _results(verdict) or _checks(verdict) + _findings(verdict)
    how = f'<h3 class="label">How it was judged</h3>{held}' if held else ""
    ended = f"<p>ended: {_e(data.get('ending'))}</p>"
    if status == "pass":
        body = sms_why.fold("The texts and how it was judged", ended + texts + how)
    else:
        body = sms_why.why_line(said, status == "fail") + ended + texts + how
    return f'<section class="card scenario sms-conv">{head}{body}</section>'


def _bubble_id(index: int, turn: int, side: str) -> str:
    """The id of a conversation's text at a turn: the customer's, or the AVA's first reply."""
    return f"conversation-{index}-turn-{turn}-{side}"


def _thread(turns: Sequence, index: int) -> str:
    bubbles = []
    for number, turn in enumerate((t for t in turns if isinstance(t, dict)), 1):
        who = OPENER_WHO if turn.get(OPENER) is True else "customer"
        bubbles.append(f'<p class="sms-who customer">{who}</p>')
        bubbles.append(
            f'<p class="sms-bubble customer" id="{_bubble_id(index, number, "customer")}">'
            f"{_e(turn.get('user'))}</p>"
        )
        replies = turn.get("replies") or ([turn["reply"]] if turn.get("reply") else [])
        for k, reply in enumerate(replies):
            named = f' id="{_bubble_id(index, number, "ava")}"' if k == 0 else ""
            bubbles.append('<p class="sms-who">AVA</p>')
            bubbles.append(f'<p class="sms-bubble ava"{named}>{_e(reply)}</p>')
        for call in turn.get("calls") or []:
            name = call.get("tool") if isinstance(call, dict) else call
            bubbles.append(f'<p class="sms-who">tool: {_e(name)}</p>')
    return f'<div class="sms-thread" aria-label="The conversation">{"".join(bubbles)}</div>'


def _items(rows: list[str], heading: str) -> str:
    if not rows:
        return ""
    return f'<h3 class="label">{_e(heading)}</h3><ul class="sms-list">{"".join(rows)}</ul>'


def _results(verdict: dict) -> str:
    """The three results, each with its reason: what code failed it by first, else the judge's."""
    rows = []
    for item in verdict.get("results") or []:
        if not isinstance(item, dict):
            continue
        forced = [w for w in item.get("forcedBy") or [] if isinstance(w, str) and w]
        why = (forced[0] if forced else str(item.get("why") or "")).strip()
        name = RESULT_LABELS.get(str(item.get("result")), str(item.get("result") or "?"))
        said = f": {_e(why[:1].upper() + why[1:])}" if why else ""
        rows.append(f"<li>{_badge(item.get('verdict'))}<span>{_e(name)}{said}</span></li>")
    return f'<ul class="sms-list">{"".join(rows)}</ul>' if rows else ""


def _checks(verdict: dict) -> str:
    rows = [
        f"<li>{_badge(c.get('verdict'))}<span>{_e(c.get('criterion'))} ({_e(c.get('kind'))})"
        f"{': ' + _e(c.get('why')) if c.get('why') else ''}</span></li>"
        for c in verdict.get("checked") or []
        if isinstance(c, dict)
    ]
    return _items(rows, "Checked, by code")


def _findings(verdict: dict) -> str:
    rows = [
        f"<li>{_badge('fail')}<span>{_e(f.get('kind'))} in turn {_e(f.get('turn'))}</span>"
        f'<span class="sms-quote">"{_e(f.get("quote"))}"</span></li>'
        for f in verdict.get("textFindings") or []
        if isinstance(f, dict)
    ]
    return _items(rows, "What a text must not be")
