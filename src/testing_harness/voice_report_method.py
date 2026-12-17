"""How a voice test works, for the report (voice_report): a sheet the header's How it works button
opens, printed at the end of the page.

One column, read top to bottom: what the test did in a sentence and this run's facts; the call's
path from the AI caller to the AVA; how a call is graded, as one table of what is checked, who
decides it and whether it can fail the call, then the pass rule; the voice scores across the run;
what to read with care; and the cost in fine print.

Written for this tool, not for the bundled CLI's own setups (campaigns, webhook relays and pass
bars by emotional load are not this tool's). What can differ from run to run is read from the
record: the AVA's version, the caller model, the language and who answers first, the attempts per
scenario, the pass bars and the price date. A record from before languages, directions or bars
were kept says nothing of them. Pure: it returns text."""

from __future__ import annotations

import html
import math

from testing_harness import voice_language, voice_scenarios, voice_scores, voice_speech
from testing_harness.voice_rounds import amount, obj, text

TITLE = "How it works"
LEDE = (
    "An AI caller phones the AVA the way a customer would. A second model then grades each call "
    "against your test set, judging the call as the caller heard it."
)
# What is checked on a call, who decides it, and whether it can fail the call.
GRADED = (
    (
        "The caller kept to its script: each line said, each planned event done",
        "This tool, from what the caller said and did, and what the AVA heard",
        "No: a call off script is no result",
    ),
    (
        "The tools the AVA used and what it passed them, what it said or never said, and a "
        "transfer, when the test set asks",
        "This tool, from Genesys Cloud's record of the conversation",
        "Yes",
    ),
    (
        "Each other requirement in the test set (a sentence)",
        "A model reading the call turn by turn as the caller heard it, the line's greeting and "
        "the AVA's own closing words included; a second, larger model looks again when the "
        "first fails it or cannot tell",
        "Yes",
    ),
    ("Eight voice scores, 1 to 5", "A model listening to the recording", "Yes, below its bar"),
    (
        "A first reply that acts, and a transfer within so many replies, when the test set asks",
        "This tool, from Genesys Cloud's record of the conversation",
        "Yes",
    ),
    ("Timing", "Measured on the two-sided recording", "Never"),
)


# The quote check (voice_quotes), as the sheet says it.
QUOTED = (
    "A failed requirement or a score below its bar counts only when the words the judge quotes "
    "for it are what was said at the point of the call it names. One that is not is shown as "
    "Not counted and never fails a call on its own."
)


# Who judged each call, as the sheet says it.
JUDGED_BY = (
    "Each call names the model that judged it, and whether a second look did. What the record "
    "in Genesys Cloud decides is never the model's: when that record could not be read for a "
    "call, the result says so, and the model decided those checks."
)


def _mark(fails: str) -> str:
    """The class of a row's "Can fail the call" cell: a no is drawn as Never is."""
    return "m-never" if fails.startswith(("Never", "No")) else "m-yes"


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def needed(attempts: int) -> int:
    """How many of a scenario's `attempts` calls must pass (voice_scenarios.SUCCESS_SHARE)."""
    return max(1, math.ceil(voice_scenarios.SUCCESS_SHARE * attempts - 1e-9))


def _section(number: str, title: str, inner: str) -> str:
    """A numbered section of the sheet."""
    return (
        f'<section class="m-sec"><h3><span class="m-num" aria-hidden="true">{number}</span>'
        f"{_e(title)}</h3>{inner}</section>"
    )


def _facts(evidence: dict, ava_name: str, attempts: int | None) -> str:
    """This run's facts, one strip: the AVA, the caller, who speaks first, calls a scenario."""
    version, caller = text(evidence.get("version")), text(evidence.get("caller"))
    language = text(evidence.get("language"))
    spoken = f", speaking {voice_language.name(language)}" if language else ""
    rows = (
        ("AVA", f"{ava_name}, version {version}" if version else ava_name),
        ("Caller", f"{caller or 'GPT-Live'}{spoken}"),
        (
            "First to speak",
            "The person called" if evidence.get("direction") == "outbound" else "The AVA",
        ),
        ("Calls a scenario", str(attempts) if attempts else "As the run set"),
    )
    items = "".join(f"<div><dt>{_e(k)}</dt><dd>{_e(v)}</dd></div>" for k, v in rows)
    return f'<dl class="m-facts">{items}</dl>'


def path(ava_name: str, version: str | None, caller: str | None, language: str | None) -> str:
    """The call's path, an ordered list the stylesheet lays out left to right (top to bottom on
    a phone): the AI caller, the test number, the line's two flows and the AVA."""
    spoken = f"speaks {voice_language.name(language)}" if language else "plays the customer"
    steps = (
        (f"{caller or 'GPT-Live'} caller", spoken, "caller"),
        ("Test number", "dialled over SIP", ""),
        ("Inbound flow", "plays the line's greeting", ""),
        ("Bot flow", "hands the call over", ""),
        (ava_name, f"version {version}" if version else "the version callers reach", "ava"),
    )
    items = "".join(
        f'<li class="{kind}"><span class="m-step">{_e(name)}</span>'
        f'<span class="m-sub">{_e(sub)}</span></li>'
        for name, sub, kind in steps
    )
    return f'<ol class="m-path" aria-label="The path of one test call">{items}</ol>'


def _call(evidence: dict, ava_name: str) -> str:
    said = (
        "Each call is a real Genesys Cloud conversation on a test line that runs your AVA at the "
        "version callers reach. This tool steers the caller over a live side channel and reads "
        "Genesys Cloud's record and recording of each conversation; it only makes outbound "
        "connections."
    )
    if evidence.get("direction") == "outbound":
        said += (
            " This AVA places its calls in production: here the person it calls dials in and "
            "answers first, the way someone picks up the phone."
        )
    drawn = path(
        ava_name,
        text(evidence.get("version")),
        text(evidence.get("caller")),
        text(evidence.get("language")),
    )
    return _section("1", "The call", f'{drawn}<p class="m-lede">{_e(said)}</p>')


# What the pass rule adds: a critical scenario's own rule, and what "incomplete" means.
_CRITICAL_AND_INCOMPLETE = (
    " A critical scenario passes only when 3 of 3 calls pass, or every call when there are more. "
    "A call is neither passed nor failed when the caller left its script or a check could not be "
    "made; a scenario short of the passes it needs, with such calls that could still make them "
    "up, is incomplete, never a pass."
)


def _rule(attempts: int | None) -> str:
    if attempts == 1:
        said = "Each scenario had one call: it passes when that call does."
    elif attempts:
        said = f"Each scenario had {attempts} calls: it passes when {needed(attempts)} of them do."
    else:
        said = "A scenario passes when at least two thirds of its calls do."
    return said + _CRITICAL_AND_INCOMPLETE


def _grading(attempts: int | None) -> str:
    rows = "".join(
        f'<tr><th scope="row">{_e(what)}</th><td>{_e(who)}</td>'
        f'<td class="{_mark(fails)}">{_e(fails)}</td></tr>'
        for what, who, fails in GRADED
    )
    table = (
        '<div class="m-table-wrap"><table class="m-grade"><thead><tr>'
        '<th scope="col">What is checked</th><th scope="col">Who decides</th>'
        '<th scope="col">Can fail the call</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></div>"
    )
    passes = (
        '<p class="m-rule"><b>A call passes</b> when the caller kept to its script, every check '
        "holds, every requirement passes, every voice score meets its bar and the call ends as "
        f"the scenario expects. {_e(_rule(attempts))}</p>"
        f'<p class="m-rule">{_e(QUOTED)}</p>'
        f'<p class="m-rule">{_e(JUDGED_BY)}</p>'
    )
    return _section("2", "How a call is graded", table + passes)


def _bars_table(bars: dict) -> str:
    rows = "".join(
        f'<tr><th scope="row">{_e(label)}</th><td>{_e(voice_scores.shown(bars[key]))}</td></tr>'
        for key, label in voice_scores.DIMENSION_LABELS.items()
        if key in bars
    )
    if not rows:
        return ""
    return (
        '<table class="m-bars"><caption>Voice score bars, out of 5</caption>'
        f'<thead><tr><th scope="col">Score</th><th scope="col">Bar</th></tr></thead>'
        f"<tbody>{rows}</tbody></table>"
    )


def _scores(profile: str, bars: dict) -> str:
    table = _bars_table(bars)
    if not profile and not table:
        return ""
    said = (
        "<p class=\"m-lede\">A model's opinion from listening to each call: the run's mean for "
        "each score, against the bar it must reach.</p>"
    )
    return _section("3", "Voice scores", f'{said}<div class="m-scores">{profile}{table}</div>')


def _line(evidence: dict) -> str:
    """What the test line speaks and hears with, as its setup kept it (`lineSpeech`, a template
    line's), and why that matters; else the general caution (a line through your own flows)."""
    line = evidence.get("lineSpeech")
    if not isinstance(line, dict):
        return (
            "The test line's voice, greeting and speech settings can differ from your production "
            "line's, so a finding about how a call sounds may be about the line, not the AVA."
        )
    return (
        f"The test line {voice_speech.said(line)}. A production line set otherwise can hear and "
        "sound different, so a finding about how a call sounds, or a request the AVA never "
        "heard, may be about the line, not the AVA."
    )


def _care(evidence: dict, attempts: int | None, number: str) -> str:
    varies = "Models judge and score each call, and their verdicts vary from call to call"
    said = [
        _line(evidence),
        varies
        + (
            ": one call a scenario is indicative, not a certification."
            if attempts == 1
            else "; repeated calls steady them. It is not a certification."
        ),
        "Every call is a real Genesys Cloud conversation"
        + (", listed with its id in the report's footer." if _conversations(evidence) else "."),
    ]
    language = text(evidence.get("language"))
    doubt = voice_language.unproven(language) if language else None
    if doubt:
        said.insert(1, doubt[0].upper() + doubt[1:] + ".")
    items = "".join(f"<li>{_e(s)}</li>" for s in said)
    return _section(number, "Read it with care", f'<ul class="m-care">{items}</ul>')


def _cost(cost: dict, prices: str | None) -> str:
    """How the footer's cost was counted: the estimate, the call seconds and the judging, at list
    prices, and what was left out."""
    figures = [amount(cost.get(k)) for k in ("estimateUsd", "callSeconds", "judgeUsd")]
    said = "Costs are computed from call seconds and token counts at list prices" + (
        f" as of {prices}" if prices else ""
    )
    if None not in figures:
        estimate, seconds, judging = figures
        said += (
            f": estimated {estimate:.2f} USD before the run; {seconds:.0f} s of calls and "
            f"{judging:.2f} USD of judging"
        )
    held = [str(n) for n in cost.get("notCounted") or [] if isinstance(n, str) and n]
    said += ". Not counted: " + "; ".join(held) if held else ""
    return said + ". The OpenAI dashboard has the bill."


def _fine(evidence: dict, recordings: bool) -> str:
    cost = obj(evidence.get("cost"))
    said = [_cost(cost, text(cost.get("pricesAsOf")))]
    if recordings:
        said.append("The recordings are inside this file: share it as you would the calls.")
    return f'<div class="m-fine">{"".join(f"<p>{_e(s)}</p>" for s in said)}</div>'


def _conversations(evidence: dict) -> bool:
    """Whether any scenario lists a conversation id."""
    return any(
        isinstance(s, dict) and s.get("conversations") for s in evidence.get("scenarios") or []
    )


def dialog(evidence: dict, ava_name: str, *, recordings: bool = False, profile: str = "") -> str:
    """The How it works sheet, closed until the header's button opens it; `recordings` says
    whether the file holds any call's recording, `profile` is the run's voice-score drawing."""
    held = amount(evidence.get("attempts"))
    attempts = int(held) if held else None
    scores = _scores(profile, obj(evidence.get("scoreBars")))
    return (
        '<dialog id="method" class="sheet" aria-labelledby="method-title">'
        f'<div class="sheet-head"><h2 id="method-title">{_e(TITLE)}</h2>'
        '<button type="button" class="sheet-close" data-close aria-label="Close">'
        '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 5l10 10M15 5L5 15"/></svg>'
        "</button></div>"
        '<div class="sheet-body">'
        f'<p class="m-lead">{_e(LEDE)}</p>{_facts(evidence, ava_name, attempts)}'
        f"{_call(evidence, ava_name)}{_grading(attempts)}{scores}"
        f"{_care(evidence, attempts, '4' if scores else '3')}{_fine(evidence, recordings)}"
        "</div></dialog>"
    )


def opener() -> str:
    """The header's button that opens the sheet."""
    return (
        '<button type="button" class="kind method-open" data-open="method" '
        'aria-haspopup="dialog" aria-controls="method">'
        '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7.5"/>'
        f'<path d="M10 9v5M10 6.2v.1"/></svg><span>{TITLE}</span></button>'
    )
