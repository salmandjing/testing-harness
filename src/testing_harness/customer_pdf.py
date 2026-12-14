"""The customer report as a PDF beside its HTML (`customer-report`): Chrome or Chromium on this
machine prints the HTML headless, in its own profile so a browser you have open is never touched,
with the page's print look, every fold of evidence open, and no browser header or footer (they
would name the file's path, and with it your folders). With no such browser the report stays HTML
only, and the command says how to save it as a PDF from the browser."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

# Where Chrome and Chromium live on a Mac, then the names they go by on a PATH.
APPS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)
NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")
# How long the print may take, and how long the page's script may run before it prints.
TIMEOUT_S = 120
# The page opens every fold of evidence for a print (ui/customer/customer.js): a PDF cannot be
# clicked.
PRINT = "#print"
RENDER_MS = 5000
BY_HAND = "open the HTML and use Save as PDF"


def browser() -> str | None:
    """The Chrome or Chromium to print with, or None when there is none."""
    for app in APPS:
        if Path(app).is_file():
            return app
    for name in NAMES:
        found = shutil.which(name)
        if found:
            return found
    return None


def write(html: Path, exe: str | None = None) -> Path | None:
    """Print `html` to the PDF beside it (same name, .pdf) and return its path; None when no
    browser is found. ValueError, with why, when the browser ran and wrote no PDF."""
    exe = exe or browser()
    if exe is None:
        return None
    pdf = html.with_suffix(".pdf")
    part = pdf.with_name(pdf.name + ".part")
    with tempfile.TemporaryDirectory(prefix="customer-pdf-") as profile:
        args = [
            exe,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-pdf-header-footer",
            f"--user-data-dir={profile}",
            f"--virtual-time-budget={RENDER_MS}",
            f"--print-to-pdf={part}",
            html.resolve().as_uri() + PRINT,
        ]
        try:
            subprocess.run(args, capture_output=True, timeout=TIMEOUT_S, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            part.unlink(missing_ok=True)
            raise ValueError(f"the browser could not print the PDF: {exc}") from exc
    if not part.is_file() or part.stat().st_size == 0:
        part.unlink(missing_ok=True)
        raise ValueError("the browser ran but wrote no PDF")
    os.replace(part, pdf)
    return pdf


def said(html: Path) -> str:
    """The PDF beside the report, said in one line: where it is, or why there is none and how
    to save one from the HTML."""
    try:
        pdf = write(html)
    except ValueError as exc:
        return f"no PDF: {exc}; {BY_HAND}"
    if pdf is None:
        return f"no PDF: no Chrome or Chromium on this machine to print it; {BY_HAND}"
    return f"wrote {pdf}: the same report as a PDF"
