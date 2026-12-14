"""The capsule's one page: every report it carries, inside one HTML file, the latest open first and
each earlier one a tab away. A business user double-clicks it, even from inside the zip, and needs
nothing beside it: on Windows, opening a file inside a zip extracts that file alone, so the page
may not lean on any other file of the capsule.

Each report is stored in the page as a JSON string in a script element of type application/json,
with every "<" written as \\u003c, so no report can close the element or open a comment in it. A tab
parses its report only when first opened, hands it to the frame as a blob URL, and keeps that URL
for the next visit. The reports run in the frame as they would on their own (their players, their
links). Every value drawn from the project is escaped. The page fetches nothing from a network."""

from __future__ import annotations

import html
import json
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Tab:
    """One report: its label on the tab, a one-line description, and the report's own HTML."""

    label: str
    about: str
    body: str


def _data(text: str) -> str:
    return json.dumps(text, ensure_ascii=False).replace("<", "\\u003c")


STYLE = """
:root { --ink: #1b1f24; --muted: #5b6470; --line: #d9dde3; --paper: #fbfbfa; --bar: #ffffff;
  --accent: #1f5fbf; --accent-ink: #ffffff; }
@media (prefers-color-scheme: dark) {
  :root { --ink: #e8eaed; --muted: #a3abb5; --line: #3a4048; --paper: #16191d; --bar: #1d2126;
    --accent: #8db4ff; --accent-ink: #0d1a33; }
}
* { box-sizing: border-box; }
html, body { height: 100%; margin: 0; }
body { display: flex; flex-direction: column; background: var(--paper); color: var(--ink);
  font: 15px/1.45 -apple-system, "Segoe UI", Roboto, sans-serif; }
header { background: var(--bar); border-bottom: 1px solid var(--line); padding: 14px 16px 0; }
h1 { font-size: 1.25rem; margin: 0; }
.meta { color: var(--muted); margin: 2px 0 10px; font-size: 0.9rem; }
.meta a { color: var(--accent); }
[role=tablist] { display: flex; gap: 4px; overflow-x: auto; }
[role=tab] { font: inherit; color: var(--muted); background: none; border: 1px solid transparent;
  border-bottom: none; border-radius: 8px 8px 0 0; padding: 8px 14px; cursor: pointer;
  white-space: nowrap; text-align: left; }
[role=tab]:hover { color: var(--ink); background: var(--paper); }
[role=tab]:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
[role=tab][aria-selected=true] { color: var(--ink); background: var(--paper);
  border-color: var(--line); font-weight: 600; margin-bottom: -1px; }
.latest { display: inline-block; margin-left: 6px; padding: 0 6px; border-radius: 999px;
  background: var(--accent); color: var(--accent-ink); font-size: 0.75rem; font-weight: 600; }
.about { color: var(--muted); font-size: 0.85rem; padding: 8px 16px; margin: 0; }
iframe { flex: 1; width: 100%; border: 0; background: #fff; }
"""

SCRIPT = """
const tabs = [...document.querySelectorAll('[role=tab]')];
const frame = document.getElementById('view');
const about = document.getElementById('about');
const urls = {};
function show(i) {
  tabs.forEach((t, k) => { t.setAttribute('aria-selected', String(k === i));
    t.tabIndex = k === i ? 0 : -1; });
  if (!urls[i]) {
    const page = JSON.parse(document.getElementById('report-' + i).textContent);
    urls[i] = URL.createObjectURL(new Blob([page], { type: 'text/html' }));
  }
  frame.src = urls[i];
  frame.title = tabs[i].dataset.label;
  about.textContent = tabs[i].dataset.about;
}
tabs.forEach((t, i) => {
  t.addEventListener('click', () => show(i));
  t.addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    const n = (i + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length;
    tabs[n].focus(); show(n);
  });
});
show(0);
"""


LATEST = '<span class="latest">Latest</span>'


def render(title: str, meta: str, tabs: Sequence[Tab], extras: Sequence[str] = ()) -> str:
    """The page: a header with the title, a line of context and the tabs (the first is the
    latest and opens), the frame the open report shows in, and each report's data."""
    if not tabs:
        raise ValueError("a capsule page needs at least one report")
    buttons = "".join(
        f'<button role="tab" id="tab-{i}" aria-controls="view" '
        f'aria-selected="{"true" if i == 0 else "false"}" tabindex="{0 if i == 0 else -1}" '
        f'data-label="{html.escape(t.label)}" data-about="{html.escape(t.about)}">'
        f"{html.escape(t.label)}{LATEST if i == 0 else ''}"
        "</button>"
        for i, t in enumerate(tabs)
    )
    also = ""
    if extras:
        links = ", ".join(f'<a href="{html.escape(e)}">{html.escape(e)}</a>' for e in extras)
        also = f" &middot; Also in this folder: {links}"
    data = "".join(
        f'<script type="application/json" id="report-{i}">{_data(t.body)}</script>'
        for i, t in enumerate(tabs)
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{html.escape(title)}</title><style>{STYLE}</style></head><body>"
        f"<header><h1>{html.escape(title)}</h1>"
        f'<p class="meta">{html.escape(meta)}{also}</p>'
        f'<div role="tablist" aria-label="Tests">{buttons}</div></header>'
        f'<p class="about" id="about">{html.escape(tabs[0].about)}</p>'
        '<iframe id="view" role="tabpanel" aria-labelledby="tab-0"></iframe>'
        '<noscript><p class="about">This page needs JavaScript to show the reports: open it in '
        "Chrome, Edge, Safari or Firefox.</p></noscript>"
        f"{data}<script>{SCRIPT}</script></body></html>"
    )
