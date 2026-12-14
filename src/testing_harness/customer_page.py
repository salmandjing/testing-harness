"""The customer report's page: one self-contained HTML file from the allow-listed payload
(customer_copy), drawn by ui/customer/customer.js with the Monitor's own look (its base styles and
the two bundled fonts, inlined) and the report's own styles. The data goes in as JSON that cannot
close the element holding it, and the script builds every element from it as text, never as
markup. The file fetches nothing from a network."""

from __future__ import annotations

import os
from pathlib import Path

from testing_harness import page
from testing_harness.durable import write_whole

UI = Path(__file__).resolve().parents[2] / "ui" / "customer"
BASE_CSS = page.UI / "css" / "10-base.css"  # the Monitor's tokens, type, bar and buttons
MARKS = {
    "/*__FONTS__*/": lambda: page.font_faces(),
    "/*__BASE__*/": lambda: BASE_CSS.read_text(encoding="utf-8"),
    "/*__STYLES__*/": lambda: (UI / "customer.css").read_text(encoding="utf-8"),
    "/*__SCRIPT__*/": lambda: (UI / "customer.js").read_text(encoding="utf-8"),
}
DATA_MARK = "__CUSTOMER_DATA__"


def render(payload: dict, made_on: str) -> str:
    """The whole page as text: the template with its styles, script and fonts inlined and the
    payload, with the day it was made, as its data."""
    held = (UI / "template.html").read_text(encoding="utf-8")
    for mark, part in MARKS.items():
        held = held.replace(mark, part(), 1)
    return held.replace(DATA_MARK, page.embed({"report": payload, "madeOn": made_on}), 1)


def refuse(target: Path) -> str | None:
    """Why the report may not be written at `target`, or None: its folder must be a real one
    and the file neither a link nor a folder."""
    parent = target.parent
    if parent.is_symlink():
        return f"{parent} is a link: the report is written only into a real folder"
    if not parent.is_dir():
        return f"no folder {parent} to write the report in"
    if target.is_symlink():
        return f"{target} is a link: the report is never written through one"
    if target.is_dir():
        return f"{target} is a folder: the report is never written over one"
    return None


def write(target: Path, payload: dict, made_on: str) -> Path:
    """Write the page whole at `target` (refuse() first); its path."""
    why = refuse(target)
    if why:
        raise ValueError(why)
    write_whole(target, render(payload, made_on))
    os.chmod(target, 0o644)
    return target
