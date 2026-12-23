"""A capsule to share: one zip a business user opens and goes straight to the latest test, with
each earlier test a tab away. Free: it reads the project folder and reaches no org and no one else.

    share   --for team (default): the AVA's voice reports (every one on this machine, or the rounds
            named with --round), as voice-report wrote them, each call's recording inside. These
            are the internal pages: cost, scores, judge, call ids.
            --for customer: the customer reports (newest first) and the latest one's PDF, never a
            voice report; the named rounds' recordings as mp3 files only with --with-recordings.

Inside the zip, one folder:

    <title> - <day>/
      Open this - <title>.html   every report inside it (share_page): the latest open, tabs for
                                 the rest; it works on its own, even opened from inside the zip
      <title> - PDF.pdf          customer only, when the latest customer report has one
      Recordings/<round>/...     customer only, with --with-recordings
      Extras/...                 the files given with --extra
      Details/MANIFEST.txt       each file's size and SHA-256

The zip goes in projects/<ID>/share/. Nothing is uploaded or sent: where it goes is the user's call
(CLAUDE.md). Every text file going in is scanned for what looks like a secret (an API key, a client
secret, a private key, a bearer token); a match refuses the capsule and is never printed. An extra
is a regular file, never a link, of a kind in EXTRA_KINDS.

Exit codes: 0 written, 2 refused (nothing was written).
"""

from __future__ import annotations

import argparse
import hashlib
import re
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from testing_harness import cli_customer, customer_copy, days, share_page
from testing_harness.cli import EXIT_OK, Context, Refused
from testing_harness.project import Project

SHARE = "share"  # the capsules' folder in the project folder
VOICE_TEST = "Voice test"  # the stage of a voice test's record
VOICE_REPORTS = ("voice", "reports")  # voice_report.REPORTS
RECORDINGS = ("voice", "recordings")  # voice_audio.FOLDER
CUSTOMER_REPORTS = "reports"  # cli_customer.REPORTS
SAFE_ID = re.compile(r"[A-Za-z0-9_-]+")  # voice_audio.SAFE_ID
CUSTOMER_PAGE = re.compile(r"customer-(\d{4}-\d{2}-\d{2})\.html")
EXTRA_KINDS = {".csv", ".html", ".json", ".md", ".pdf", ".txt", ".xlsx", ".mp3", ".wav"}
TEXT_KINDS = {".csv", ".html", ".json", ".md", ".txt"}
EXTRA_BYTES = 200 * 1024 * 1024  # an extra past this is refused: a capsule is for reading
EMAIL_BYTES = 20 * 1024 * 1024  # past this most mail servers refuse the attachment
# What looks like a secret: an OpenAI or Anthropic key, a Granola key, a client secret field,
# a private key block, a bearer token. Base64 audio holds no "-" or "_", so "sk-" cannot match it.
SECRETS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bgrn_[A-Za-z0-9]{16,}"),
    re.compile(r"client_secret\"?\s*[:=]\s*\"?[A-Za-z0-9._~-]{8,}", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{20,}"),
)
UNSAFE_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')  # what no file name may hold on any system
WHAT = {
    "team": "For your team: each voice test with its call recordings (internal: cost, scores, "
    "judge, call ids)",
    "customer": "The test results",
}


@dataclass(frozen=True)
class File:
    """A file going into the capsule as it is: where it is read from and its name in the zip."""

    source: Path
    name: str


def register(commands: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    del common  # the capsule reads the project folder only: no --org
    made = commands.add_parser(
        "share",
        help="one zip to hand someone: opens on the latest test, earlier ones in tabs (team: "
        "voice reports with recordings; customer: customer reports); free, uploads nothing",
    )
    made.add_argument("--ava", required=True, help="the AVA's key in the project")
    made.add_argument(
        "--round", action="append", default=[], metavar="ID",
        help="only these rounds (R07); repeat it or separate with commas. Team default: every "
        "voice report of the AVA on this machine",
    )  # fmt: skip
    made.add_argument(
        "--for", dest="audience", choices=("team", "customer"), default="team",
        help="team: the voice reports (internal); customer: the customer reports",
    )  # fmt: skip
    made.add_argument(
        "--with-recordings", action="store_true",
        help="customer only: add the named rounds' recordings as mp3 files",
    )  # fmt: skip
    made.add_argument(
        "--extra", action="append", default=[], metavar="FILE",
        help="a file of your own to add (csv, xlsx, pdf, md, txt, html, json, mp3, wav)",
    )  # fmt: skip
    made.add_argument("--title", help="the page's and the folder's title")
    made.add_argument("--out", metavar="FILE", help="where to write the zip")


def _rounds(given: list[str]) -> list[str]:
    rounds = [part.strip() for value in given for part in value.split(",") if part.strip()]
    for round_id in rounds:
        if not SAFE_ID.fullmatch(round_id):
            raise Refused(f"{round_id!r} is not a round id (letters, digits, - and _ only)")
    return list(dict.fromkeys(rounds))


def _order(round_id: str) -> tuple[int, str]:
    digits = re.sub(r"\D", "", round_id)
    return (int(digits) if digits else -1, round_id)


def _regular(path: Path, what: str) -> Path:
    if path.is_symlink():
        raise Refused(f"{what} {path} is a link: the capsule takes regular files only")
    if not path.is_file():
        raise Refused(f"{what} {path} is not a file")
    return path


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _stamp(stamp: datetime) -> str:
    return f"{stamp:%b} {stamp.day}, {stamp:%H:%M}"


def _ran(project: Project, ava: str, round_id: str) -> str | None:
    """When the round's test ran, in local time: its first Voice test record (a later voice-judge
    of the round adds another); None when the project holds none."""
    for record in project.records:
        if (
            record.ava == ava
            and record.stage == VOICE_TEST
            and record.evidence.get("round") == round_id
        ):
            try:
                return _stamp(datetime.fromisoformat(record.at.replace("Z", "+00:00")).astimezone())
            except ValueError:
                return None
    return None


def _team(project: Project, folder: Path, ava: str, rounds: list[str]) -> list[share_page.Tab]:
    reports = folder.joinpath(*VOICE_REPORTS)
    if not rounds:
        prefix = f"{ava}-"
        rounds = [
            p.stem[len(prefix) :]
            for p in reports.glob(f"{ava}-*.html")
            if SAFE_ID.fullmatch(p.stem[len(prefix) :])
        ]
        if not rounds:
            raise Refused(
                f"no voice report for {ava} on this machine: make one first with "
                f"`uv run th <ID> voice-report --ava {ava} --round <R>`"
            )
    tabs = []
    for round_id in sorted(rounds, key=_order, reverse=True):
        page = reports / f"{ava}-{round_id}.html"
        if not page.is_file():
            raise Refused(
                f"no voice report for {ava} {round_id}: make it first with "
                f"`uv run th <ID> voice-report --ava {ava} --round {round_id}`"
            )
        body = _read(_regular(page, "the voice report"))
        calls = body.count("<audio")
        count = f"{calls} call{'s' if calls != 1 else ''}"
        ran = _ran(project, ava, round_id)
        when = ran or _stamp(datetime.fromtimestamp(page.stat().st_mtime))
        said = f"run {ran}" if ran else f"report made {when}"
        about = f"Test {round_id}, {said}: {count}, each recording plays here"
        tabs.append(share_page.Tab(f"{round_id} · {when} · {count}", about, body))
    return tabs


def _customer(folder: Path) -> tuple[list[share_page.Tab], Path | None]:
    pages = sorted(
        (p for p in folder.joinpath(CUSTOMER_REPORTS).glob("customer-*.html")
         if CUSTOMER_PAGE.fullmatch(p.name)),
        reverse=True,
    )  # fmt: skip
    if not pages:
        raise Refused("no customer report yet: make it first with `uv run th <ID> customer-report`")
    tabs = []
    for page in pages:
        day = CUSTOMER_PAGE.fullmatch(page.name).group(1)  # type: ignore[union-attr]
        body = _read(_regular(page, "the customer report"))
        tabs.append(share_page.Tab(f"Results of {day}", f"The test results as of {day}", body))
    pdf = pages[0].with_suffix(".pdf")
    return tabs, (pdf if pdf.is_file() and not pdf.is_symlink() else None)


def _recordings(folder: Path, ava: str, rounds: list[str]) -> list[File]:
    if not rounds:
        raise Refused("--with-recordings needs the rounds whose recordings to add (--round)")
    files = []
    for round_id in rounds:
        held = folder.joinpath(*RECORDINGS, ava, round_id)
        found = sorted(p for p in held.glob("*.mp3") if p.is_file() and not p.is_symlink())
        if not found:
            raise Refused(f"no recordings for {ava} {round_id} in {held}")
        files += [File(p, f"Recordings/{round_id}/{p.name}") for p in found]
    return files


def _extras(given: list[str]) -> list[File]:
    files = []
    for value in given:
        path = _regular(Path(value).expanduser(), "the extra file")
        if path.suffix.lower() not in EXTRA_KINDS:
            raise Refused(
                f"{path.name}: the capsule does not take {path.suffix or 'this'} files "
                f"(it takes {', '.join(sorted(EXTRA_KINDS))})"
            )
        if path.stat().st_size > EXTRA_BYTES:
            raise Refused(f"{path.name} is larger than {EXTRA_BYTES // 2**20} MB")
        files.append(File(path, f"Extras/{path.name}"))
    names = [f.name for f in files]
    if len(names) != len(set(names)):
        raise Refused("two extra files share a name: rename one")
    return files


def _scan(named: list[tuple[str, str]]) -> None:
    """Refuse when a text holds what looks like a secret; never print the match."""
    for name, text in named:
        if any(pattern.search(text) for pattern in SECRETS):
            raise Refused(
                f"{name} holds what looks like a secret (an API key, client secret, private key "
                "or token): take it out, then share again"
            )


def _texts(files: list[File]) -> list[tuple[str, str]]:
    return [
        (f.source.name, _read(f.source)) for f in files if f.source.suffix.lower() in TEXT_KINDS
    ]


def _digest(source: Path | bytes) -> tuple[int, str]:
    if isinstance(source, bytes):
        return len(source), hashlib.sha256(source).hexdigest()
    digest = hashlib.sha256()
    with source.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return source.stat().st_size, digest.hexdigest()


def _safe_name(text: str) -> str:
    return re.sub(r"\s+", " ", UNSAFE_NAME.sub(" ", text)).strip(" .") or "Test results"


def _out(ctx: Context, folder: Path, ava: str, audience: str, day: str) -> Path:
    if ctx.args.out:
        out = Path(ctx.args.out).expanduser()
        return out if out.suffix == ".zip" else out.with_name(out.name + ".zip")
    share = folder / SHARE
    if share.is_symlink():
        raise Refused(f"{share} is a link: the capsule needs a real folder")
    return share / f"{ava}-{audience}-{day}.zip"


def _share(ctx: Context) -> int:
    """share: the capsule's zip, what is in it, and where it is."""
    project = ctx.held()
    ava, audience = ctx.args.ava, ctx.args.audience
    if ava not in project.avas:
        raise Refused(f"no AVA {ava!r} in the project: its AVAs are {', '.join(project.avas)}")
    folder = ctx.folder.resolve()
    rounds = _rounds(ctx.args.round)
    day = days.local_today()
    title = ctx.args.title or f"{project.avas[ava]} test results"
    pdf, files = None, []
    if audience == "team":
        tabs = _team(project, folder, ava, rounds)
    else:
        tabs, pdf = _customer(folder)
        if ctx.args.with_recordings:
            files += _recordings(folder, ava, rounds)
    files += _extras(ctx.args.extra)
    _scan([(t.label, t.body) for t in tabs] + _texts(files))
    top = _safe_name(f"{title} - {day}")
    extras = [f.name for f in files if f.name.startswith("Extras/")]
    page = share_page.render(title, f"{WHAT[audience]} · {day}", tabs, extras).encode()
    entries: list[tuple[str, Path | bytes]] = [(f"Open this - {_safe_name(title)}.html", page)]
    if pdf is not None:
        entries.append((f"{_safe_name(title)} - PDF.pdf", pdf))
    entries += [(f.name, f.source) for f in files]
    manifest = "bytes\tsha256\tfile\n" + "".join(
        "{}\t{}\t{}\n".format(*_digest(source), name) for name, source in entries
    )
    out = _out(ctx, folder, ava, audience, day)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as capsule:
            for name, source in entries:
                if isinstance(source, bytes):
                    capsule.writestr(f"{top}/{name}", source)
                else:
                    capsule.write(source, f"{top}/{name}")
            capsule.writestr(f"{top}/Details/MANIFEST.txt", manifest)
    except OSError as exc:
        out.unlink(missing_ok=True)
        raise Refused(str(exc)) from exc
    size = out.stat().st_size
    print(f"wrote {out} ({size / 2**20:.1f} MB)")
    print(
        f"  opens on: {tabs[0].label}"
        + (f", {len(tabs) - 1} earlier in tabs" if len(tabs) > 1 else "")
    )
    for name, _ in entries[1:]:
        print(f"  also: {name}")
    if audience == "team":
        print("  these voice reports are internal: for a customer, use --for customer")
    if size > EMAIL_BYTES:
        print(
            f"  too large for most email ({EMAIL_BYTES // 2**20} MB limit): put it on your "
            "company file share (OneDrive, SharePoint, Google Drive) and send the link"
        )
    if audience == "customer":
        for line in cli_customer.before_sending(customer_copy.results_only(project, folder, None)):
            print(line)
    print("nothing was uploaded or sent: where it goes is your call")
    return EXIT_OK


COMMANDS: dict[str, Callable[[Context], int]] = {"share": _share}
