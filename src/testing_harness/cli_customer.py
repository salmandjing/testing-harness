"""The customer report: the latest voice test and SMS test of each AVA as one HTML page and a PDF
to send the customer. Free: it reads the project file and the rounds' own files on this machine,
and reaches no org and no one else.

    customer-report   a summary first, then each AVA's voice calls and text conversations, each
                      with why it got its result and, folded away, what was said or texted
                      (nothing internal: no cost, model, recording, id, file path, score or
                      tool data)

The page goes in projects/<ID>/reports/customer-<day>.html, the PDF beside it when this machine
has Chrome or Chromium (--no-pdf: the HTML alone).

Exit codes: 0 written, 2 refused (nothing was written).
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path

from testing_harness import customer_copy, customer_page, customer_pdf, days
from testing_harness.cli import EXIT_OK, Context, Refused
from testing_harness.customer_results import WATCH

# The report's first items that frame every result after them (customer_results.glance)
FRAMING = ("a tool that failed", "tools that failed", "the version tested")

REPORTS = "reports"  # the report's folder in the project folder
WHAT = (
    "the test results to send the customer (a summary, then each voice call and text conversation "
    "with why each result was given; nothing internal)"
)


def register(commands: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    del common  # the report reads every org's records: no --org
    made = commands.add_parser(
        "customer-report",
        help="the latest voice and SMS test of each AVA as an HTML page and a PDF to send the "
        "customer: free, reads the project and its rounds",
    )
    made.add_argument("--ava", help="only this AVA (its key in the project)")
    made.add_argument(
        "--out", metavar="FILE", help="where to write the HTML (default: reports/customer-<day>)"
    )
    made.add_argument("--no-pdf", action="store_true", help="write the HTML alone")


def _default(folder: Path, day: str) -> Path:
    """projects/<ID>/reports/customer-<day>.html, its folder made when missing; refused when
    the folder is reached through a link."""
    reports = folder / REPORTS
    if reports.is_symlink():
        raise Refused(f"{reports} is a link: the report needs a real folder")
    reports.mkdir(exist_ok=True)
    return reports / f"customer-{day}.html"


def _report(ctx: Context) -> int:
    """customer-report: the page, then its PDF, and where each is."""
    project = ctx.held()
    only = ctx.args.ava
    if only is not None and only not in project.avas:
        raise Refused(f"no AVA {only!r} in the project: its AVAs are {', '.join(project.avas)}")
    folder = ctx.folder.resolve()
    payload = customer_copy.results_only(project, folder, only)
    if not payload["avas"]:
        whose = f"{only} has no" if only else "no AVA of the project has a"
        raise Refused(
            f"{whose} voice or SMS test recorded yet: voice-test runs a voice test, sms-round "
            "an SMS one"
        )
    day = days.local_today()
    out = Path(ctx.args.out) if ctx.args.out else _default(folder, day)
    try:
        customer_page.write(out, payload, day)
    except (OSError, ValueError) as exc:
        raise Refused(str(exc)) from exc
    print(f"wrote {out}: {WHAT}")
    print("no PDF: --no-pdf" if ctx.args.no_pdf else customer_pdf.said(out))
    for line in before_sending(payload):
        print(line)
    return EXIT_OK


def before_sending(payload: dict) -> list[str]:
    """What the sender must know before the report goes out, said where they will see it: each
    item the report puts first that frames every result (a tool that failed every time it was
    used, texts that reached another version), per AVA. Tell the user these, word for word."""
    out = []
    for ava in payload.get("avas") or []:
        for item in (ava.get("glance") or {}).get("lookFirst") or []:
            if item.get("status") == WATCH and item.get("title") in FRAMING:
                where = f"{ava.get('name')}, {str(item.get('test') or '').lower()}"
                out.append(f"READ BEFORE SENDING ({where}): {item.get('why')}")
    return out


COMMANDS: dict[str, Callable[[Context], int]] = {"customer-report": _report}
