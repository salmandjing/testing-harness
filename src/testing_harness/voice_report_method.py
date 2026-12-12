"""How a voice test works, for the report (voice_report): a dialog the header's Method button
opens, printed at the end of the page.

Written for this tool, not for the bundled CLI's own setups (campaigns, webhook relays and pass
bars by emotional load are not this tool's). What can differ from run to run is read from the
record: the AVA's version, the caller model, the language and who answers first, the attempts
per scenario, the pass bars and the price date. What is said of every run is how this tool runs
one. A record from before languages, directions or bars were kept says nothing of them. Pure: it
returns text."""

from __future__ import annotations

import html
import math

from testing_harness import voice_language, voice_scenarios, voice_scores
from testing_harness.voice_rounds import amount, obj, text

TITLE = "How this test works"
NAME_ROOM = 34  # the characters a box in the call's picture holds


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _fit(name: str) -> str:
    return name if len(name) <= NAME_ROOM else name[: NAME_ROOM - 1].rstrip() + "…"


def needed(attempts: int) -> int:
    """How many of a scenario's `attempts` calls must pass (voice_scenarios.SUCCESS_SHARE)."""
    return max(1, math.ceil(voice_scenarios.SUCCESS_SHARE * attempts - 1e-9))


def _box(x: float, y: float, w: float, label: str, sub: str = "", strong: bool = False) -> str:
    tall = 44 if sub else 32
    css = "m-box strong" if strong else "m-box"
    top = y + (17 if sub else 20)
    lines = f'<text x="{x + w / 2:g}" y="{top:g}" class="m-bt">{_e(_fit(label))}</text>'
    if sub:
        lines += f'<text x="{x + w / 2:g}" y="{top + 15:g}" class="m-bs">{_e(sub)}</text>'
    full = f"<title>{_e(label)}</title>" if len(label) > NAME_ROOM else ""
    rect = f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{tall}" rx="9" class="{css}"/>'
    return f"<g>{full}{rect}{lines}</g>"


def _zone(x: float, y: float, w: float, h: float, label: str) -> str:
    return (
        f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="16" class="m-zone"/>'
        f'<text x="{x + 16:g}" y="{y + 24:g}" class="m-zt">{_e(label)}</text>'
    )


def picture(ava_name: str, version: str | None, caller: str | None, language: str | None) -> str:
    """One test call: the test line's path through the org, the caller and this tool."""
    spoken = voice_language.name(language) if language else "the AVA's language"
    ava = f"{ava_name}, version {version}" if version else ava_name
    shown = f"version {version}" if version else "the AVA under test"
    parts = [
        _zone(8, 8, 300, 274, "Genesys Cloud"),
        _box(28, 48, 260, "Fictional test number", "its own call route"),
        _box(28, 108, 260, "Inbound flow", "answers, hands over"),
        _box(28, 168, 260, "Bot flow", "calls the AVA"),
        _box(28, 220, 260, ava_name, shown, strong=True),
        '<path d="M158 92v16M158 152v16M158 212v8" class="m-step"/>',
        _zone(396, 8, 236, 112, "OpenAI"),
        _box(414, 48, 200, f"{caller or 'GPT-Live'} caller", f"lines in {spoken}", strong=True),
        _zone(396, 170, 236, 112, "This tool, on this machine"),
        _box(414, 210, 200, "Places, steers, judges", "outbound connections only"),
        '<path d="M414 70 C360 70 340 70 288 70" class="m-link"/>',
        '<text x="351" y="60" class="m-lt">SIP: the caller dials in</text>',
        '<path d="M514 92 L514 210" class="m-link"/>',
        '<text x="522" y="155" class="m-lt" text-anchor="start">Live sideband</text>',
        '<path d="M414 236 C360 236 340 242 288 242" class="m-link dash"/>',
        '<text x="351" y="232" class="m-lt">records, recordings</text>',
    ]
    return (
        '<svg class="m-pic" viewBox="0 0 640 290" role="img" aria-labelledby="m-pic-t m-pic-d">'
        '<title id="m-pic-t">One test call</title>'
        f'<desc id="m-pic-d">OpenAI\'s {_e(caller or "GPT-Live")} caller dials a fictional test '
        "number in Genesys Cloud. Its call route, inbound flow and bot flow hand the call to "
        f"{_e(ava)}. This tool steers the caller over the Live sideband and reads the "
        f"conversation's records and recording from Genesys Cloud.</desc>{''.join(parts)}</svg>"
    )


def _who() -> str:
    rows = (
        (
            "Checked and measured",
            "Each tool the AVA must use, from what Genesys Cloud recorded of the conversation; "
            "words it must or must never say, from the transcript; whether the call ended with "
            "a person.",
        ),
        (
            "Judged from the call",
            "Each sentence of the test set, by a model that reads the conversation turn by turn "
            "as Genesys Cloud recorded it, and cites the turn.",
        ),
        (
            voice_scores.JUDGED_HEADING,
            "Eight scores from 1 to 5, by a model listening to the recording. A score below its "
            "bar fails the call, and a call that failed on these alone says so.",
        ),
        (
            "Timing",
            "Measured on the two-sided recording of each call. Reported, never a reason to fail.",
        ),
    )
    items = "".join(f"<div><dt>{_e(k)}</dt><dd>{_e(v)}</dd></div>" for k, v in rows)
    return (
        f'<section class="m-card"><h3>Who decides what</h3><dl class="m-who">{items}</dl></section>'
    )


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


def _passes(attempts: int | None, bars: dict) -> str:
    if attempts == 1:
        rule = "Each scenario had one call: it passes when that call does."
    elif attempts:
        rule = f"Each scenario had {attempts} calls: it passes when {needed(attempts)} of them do."
    else:
        rule = "A scenario passes when at least two thirds of its calls do."
    return (
        '<section class="m-card"><h3>When a call passes</h3><ol class="m-four">'
        "<li>Every check holds</li><li>Every judged sentence passes</li>"
        "<li>Every voice score meets its bar</li><li>It ends as the scenario expects</li></ol>"
        f'<p class="small">{_e(rule)} Timing never fails a call.</p>{_bars_table(bars)}</section>'
    )


def _is_not(evidence: dict, attempts: int | None, language: str | None, recordings: bool) -> str:
    prices = text(obj(evidence.get("cost")).get("pricesAsOf"))
    one = attempts == 1
    said = [
        "Calls reach the AVA through the test line voice testing set up. Its voice, greeting "
        "and speech settings can differ from your production line's, so a finding about how a "
        "call sounds may be about the line, not the AVA.",
        "Not a certification. Models judge and score each call, and their verdicts vary from "
        "call to call"
        + (": one call a scenario is indicative." if one else "; repeated calls steady them."),
        "Every call is a real Genesys Cloud conversation"
        + (", listed with its id." if _conversations(evidence) else "."),
        "Costs are computed from call seconds and token counts at list prices"
        + (f" as of {prices}" if prices else "")
        + ". The OpenAI dashboard has the bill.",
    ]
    if recordings:
        said.append("The recordings are inside this file: share it as you would the calls.")
    doubt = voice_language.unproven(language) if language else None
    if doubt:
        said.insert(1, doubt[0].upper() + doubt[1:] + ".")
    items = "".join(f"<li>{_e(s)}</li>" for s in said)
    return (
        '<section class="m-card wide"><h3>What this report is, and is not</h3>'
        f'<ul class="m-is">{items}</ul></section>'
    )


def _conversations(evidence: dict) -> bool:
    """Whether any scenario lists a conversation id."""
    return any(
        isinstance(s, dict) and s.get("conversations") for s in evidence.get("scenarios") or []
    )


def dialog(evidence: dict, ava_name: str, *, recordings: bool = False) -> str:
    """The Method dialog, closed until the header's button opens it; `recordings` says whether
    the file holds any call's recording."""
    language = text(evidence.get("language"))
    outbound = evidence.get("direction") == "outbound"
    attempts = amount(evidence.get("attempts"))
    count = int(attempts) if attempts else None
    version, caller = text(evidence.get("version")), text(evidence.get("caller"))
    said = (
        "The caller dials a fictional test number, and the call runs through the test line's "
        "flows to the AVA, at the version callers reach. This tool steers the caller, then "
        "checks and judges each call from its recording and what Genesys Cloud recorded."
    )
    if outbound:
        said += (
            " This AVA places its calls in production: here the person it calls dials in and "
            "answers first, the way someone picks up the phone."
        )
    bars = obj(evidence.get("scoreBars"))
    return (
        '<dialog id="method" class="sheet" aria-labelledby="method-title">'
        '<div class="sheet-head"><div><p class="m-eyebrow">Method</p>'
        f'<h2 id="method-title">{_e(TITLE)}</h2></div>'
        '<button type="button" class="sheet-close" data-close aria-label="Close">'
        '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 5l10 10M15 5L5 15"/></svg>'
        "</button></div>"
        '<div class="sheet-body">'
        f'<section class="m-card wide"><h3>One test call</h3>'
        f'<div class="m-pic-wrap" tabindex="0" role="group" aria-label="One test call, scrolls '
        f'sideways on a narrow screen">{picture(ava_name, version, caller, language)}</div>'
        f'<p class="small">{_e(said)}</p></section>'
        f"{_who()}{_passes(count, bars)}{_is_not(evidence, count, language, recordings)}"
        "</div></dialog>"
    )


def opener() -> str:
    """The header's button that opens the dialog."""
    return (
        '<button type="button" class="kind method-open" data-open="method" '
        'aria-haspopup="dialog" aria-controls="method">'
        '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7.5"/>'
        '<path d="M10 9v5M10 6.2v.1"/></svg><span>Method</span></button>'
    )
