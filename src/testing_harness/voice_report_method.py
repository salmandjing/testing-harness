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


BOX_TALL = 46  # a box in the call's picture: its name over a one-line note
STEP = 66  # from one Genesys box's top to the next one's
ZONE_TALL = 105  # a zone holding one box under its heading
HEAD = 8  # an arrowhead's length; its line stops where the head begins
HEADINGS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


def _box(x: float, y: float, w: float, label: str, sub: str, kind: str = "") -> str:
    """One box: its name, cut to NAME_ROOM and kept whole in a title, over a note."""
    full = f"<title>{_e(label)}</title>" if len(label) > NAME_ROOM else ""
    return (
        f'<g class="{f"m-node {kind}".strip()}">{full}'
        f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{BOX_TALL}" rx="10" class="m-box"/>'
        f'<text x="{x + 14:g}" y="{y + 20:g}" class="m-bt">{_e(_fit(label))}</text>'
        f'<text x="{x + 14:g}" y="{y + 36:g}" class="m-bs">{_e(sub)}</text></g>'
    )


def _zone(x: float, y: float, w: float, h: float, label: str) -> str:
    return (
        f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="16" class="m-zone"/>'
        f'<text x="{x + 16:g}" y="{y + 27:g}" class="m-zt">{_e(label)}</text>'
    )


def _line(d: str, kind: str, tip: tuple[float, float], toward: str) -> str:
    """A connection, drawn by `d` up to its arrowhead, whose point is `tip` and which faces
    `toward` the end the call or the data goes to. The head is a plain triangle, not a marker,
    so the page references nothing by url."""
    (x, y), (dx, dy) = tip, HEADINGS[toward]
    bx, by = x - dx * HEAD, y - dy * HEAD
    corners = f"{x:g},{y:g} {bx - dy * 3.5:g},{by + dx * 3.5:g} {bx + dy * 3.5:g},{by - dx * 3.5:g}"
    return f'<path d="{d}" class="m-ln {kind}"/><polygon points="{corners}" class="m-ah {kind}"/>'


def _label(x: float, y: float, words: str, anchor: str = "middle") -> str:
    return f'<text x="{x:g}" y="{y:g}" class="m-lt" text-anchor="{anchor}">{_e(words)}</text>'


def _genesys(x: float, y: float, w: float, ava: tuple[str, str]) -> list[str]:
    """Genesys Cloud: the test line's path, top to bottom, ending at the AVA under test."""
    steps = (
        ("Fictional test number", "its own call route"),
        ("Inbound flow", "answers, hands over"),
        ("Bot flow", "calls the AVA"),
    )
    top, mid = y + 43, x + w / 2
    parts = [_zone(x, y, w, 3 * STEP + BOX_TALL + 59, "Genesys Cloud")]
    parts += [_box(x + 16, top + i * STEP, w - 32, *step) for i, step in enumerate(steps)]
    parts.append(_box(x + 16, top + 3 * STEP, w - 32, *ava, "key"))
    for i in range(3):
        end = top + (i + 1) * STEP - 1  # just above the next box
        start = top + i * STEP + BOX_TALL + 2
        parts.append(_line(f"M{mid:g} {start:g}V{end - HEAD:g}", "call", (mid, end), "down"))
    return parts


def _svg(fig: str, size: str, desc: str, parts: list[str]) -> str:
    """A drawing of the call, named without a hover tooltip and described for a screen reader."""
    css = "wide" if fig == "w" else "tall"
    return (
        f'<svg class="m-pic {css}" viewBox="0 0 {size}" role="img" aria-label="One test call" '
        f'aria-describedby="m-pic-{fig}"><desc id="m-pic-{fig}">{desc}</desc>'
        f"{''.join(parts)}</svg>"
    )


def _wide(ava: tuple[str, str], caller: tuple[str, str], desc: str) -> str:
    """Side by side: Genesys Cloud on the left, the caller over this tool on the right."""
    parts = [
        *_genesys(1, 1, 298, ava),
        _zone(453, 1, 306, ZONE_TALL, "OpenAI"),
        _box(469, 44, 274, *caller, "strong"),
        _zone(453, 199, 306, ZONE_TALL, "This tool, on this machine"),
        _box(469, 242, 274, "Places, steers, judges", "outbound connections only"),
        _line("M467 67H293", "call", (285, 67), "left"),
        _label(376, 58, "SIP: the caller dials in"),
        _line("M716 240V99", "side", (716, 91), "up"),
        _label(704, 156, "Live sideband", "end"),
        _line("M286 265H459", "read", (467, 265), "right"),
        _label(376, 256, "records, recordings"),
    ]
    return _svg("w", "760 306", desc, parts)


def _tall(ava: tuple[str, str], caller: tuple[str, str], desc: str) -> str:
    """Stacked for a phone: the caller, then Genesys Cloud, then this tool; the sideband runs
    up the right-hand edge."""
    parts = [
        _zone(1, 1, 278, ZONE_TALL, "OpenAI"),
        _box(17, 44, 246, *caller, "strong"),
        *_genesys(1, 156, 278, ava),
        _zone(1, 509, 278, ZONE_TALL, "This tool, on this machine"),
        _box(17, 552, 246, "Places, steers, judges", "outbound connections only"),
        _line("M140 92V190", "call", (140, 198), "down"),
        _label(150, 136, "SIP: the caller dials in", "start"),
        _line("M230 445V543", "read", (230, 551), "down"),
        _label(220, 488, "records, recordings", "end"),
        _line("M265 575H300a10 10 0 0 0 10-10V77a10 10 0 0 0-10-10H273", "side", (265, 67), "left"),
        '<rect x="302" y="279" width="16" height="84" rx="4" class="m-lbg"/>',
        '<text x="310" y="321" dy=".35em" class="m-lt" text-anchor="middle" '
        'transform="rotate(-90 310 321)">Live sideband</text>',
    ]
    return _svg("t", "340 616", desc, parts)


def picture(ava_name: str, version: str | None, caller: str | None, language: str | None) -> str:
    """One test call: the test line's path through the org, the caller and this tool. Drawn
    twice, side by side and stacked; the stylesheet shows the one that fits the screen."""
    spoken = voice_language.name(language) if language else "the AVA's language"
    ava = f"{ava_name}, version {version}" if version else ava_name
    shown = f"version {version}" if version else "the AVA under test"
    desc = (
        f"OpenAI's {_e(caller or 'GPT-Live')} caller dials a fictional test number in Genesys "
        f"Cloud. Its call route, inbound flow and bot flow hand the call to {_e(ava)}. This tool "
        "steers the caller over the Live sideband and reads the conversation's records and "
        "recording from Genesys Cloud."
    )
    boxes = (ava_name, shown), (f"{caller or 'GPT-Live'} caller", f"lines in {spoken}")
    return _wide(*boxes, desc) + _tall(*boxes, desc)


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
        f'<p class="m-note">{_e(rule)} Timing never fails a call.</p>{_bars_table(bars)}</section>'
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
        _cost(obj(evidence.get("cost")), prices),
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


def _conversations(evidence: dict) -> bool:
    """Whether any scenario lists a conversation id."""
    return any(
        isinstance(s, dict) and s.get("conversations") for s in evidence.get("scenarios") or []
    )


def dialog(evidence: dict, ava_name: str, *, recordings: bool = False, profile: str = "") -> str:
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
        f'<div class="m-pic-wrap">{picture(ava_name, version, caller, language)}</div>'
        f'<p class="m-lede">{_e(said)}</p></section>'
        + (
            '<section class="m-card wide m-profile"><h3>Voice scores across the run</h3>'
            f'{profile}<p class="m-lede">The eight voice scores, out of 5: a model\'s opinion '
            "from listening to each call, against the bar each must reach.</p></section>"
            if profile
            else ""
        )
        + f"{_who()}{_passes(count, bars)}{_is_not(evidence, count, language, recordings)}"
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
