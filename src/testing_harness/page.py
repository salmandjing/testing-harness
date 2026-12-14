"""The Monitor's page: `projects/<ID>/monitor.html`, one self-contained file made from the
project file and the snapshot beside it (`monitor.json`).

Presentation only: the page draws the numbers the snapshot holds and computes none. Everything
is inlined (the styles and script under `ui/monitor/`, the two bundled fonts, the data), so the
file opens with nothing beside it and asks no network for anything. The data goes in as JSON
that cannot close or comment out the element holding it, and the script builds every element
from it as text, never as markup.

`render` never fails for want of a snapshot: with no `monitor.json`, or one that is not a
snapshot, the page says how to take the first one. It also writes a small stamp beside the page
(`monitor-stamp.js`): a page left open loads it every few seconds and reloads itself when a
newer page was written.
"""

from __future__ import annotations

import base64
import json
import re
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from urllib.parse import quote

from testing_harness.durable import write_whole
from testing_harness.project import FILE_NAME

UI = Path(__file__).resolve().parents[2] / "ui" / "monitor"
OUTPUT_NAME = "monitor.html"
STAMP_NAME = "monitor-stamp.js"
MONITOR_FILE = "monitor.json"
SNAPSHOT_VERSION = 1  # the snapshot shape this page draws
# The template's head, filled by the local server as it serves the page (serve.py).
TOKEN_MARK = '<meta name="monitor-token" content="">'
DATA_MARK = "__MONITOR_DATA__"
FONTS_MARK = "/*__FONTS__*/"
STYLES_MARK = "/*__STYLES__*/"
SCRIPT_MARK = "/*__SCRIPT__*/"
FONTS = (  # (family, file, weight range): Inter for text, Roboto Mono for code
    ("Inter", "Inter.woff2", "100 900"),
    ("Roboto Mono", "RobotoMono.woff2", "100 700"),
)
REPORTS = ("voice", "reports")  # where a voice test writes its report files
REPORT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,150}\.html")
REPORTS_SHOWN = 50
# Keys a snapshot may still carry that this page never reads: left out of the page's source.
UNREAD_KEYS = frozenset({"uat"})


def embed(payload: object) -> str:
    """The payload as JSON that cannot close or comment out the <script> element holding it."""
    text = json.dumps(payload, ensure_ascii=False)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def font_faces() -> str:
    """@font-face rules with the bundled fonts inlined, so the page needs no network."""
    rules = []
    for family, name, weight in FONTS:
        data = base64.b64encode((UI / "fonts" / name).read_bytes()).decode("ascii")
        rules.append(
            f'@font-face{{font-family:"{family}";font-style:normal;font-weight:{weight};'
            f'font-display:swap;src:url(data:font/woff2;base64,{data}) format("woff2")}}'
        )
    return "\n".join(rules)


def _parts(folder: str, suffix: str) -> str:
    """The files of `ui/monitor/<folder>` in name order, joined."""
    found = sorted((UI / folder).glob(f"*{suffix}"))
    if not found:
        raise FileNotFoundError(f"no {suffix} files under {UI / folder}")
    return "\n".join(path.read_text(encoding="utf-8").rstrip("\n") for path in found)


@cache
def shell() -> str:
    """The page with its fonts, styles and script inlined, and the data still to come."""
    template = (UI / "template.html").read_text(encoding="utf-8")
    for mark in (FONTS_MARK, STYLES_MARK, SCRIPT_MARK, DATA_MARK, TOKEN_MARK):
        if template.count(mark) != 1:
            raise ValueError(f"template.html must hold {mark} exactly once")
    styles = _parts("css", ".css")
    if "</style" in styles.lower():
        raise ValueError("a stylesheet under ui/monitor/css would close its own element")
    script = _parts("js", ".js").replace("</", "<\\/")  # never closes its own element
    for mark in (DATA_MARK, TOKEN_MARK):
        if mark in styles or mark in script:
            raise ValueError(f"{mark} belongs to template.html alone")
    page = template.replace(STYLES_MARK, styles, 1).replace(SCRIPT_MARK, script, 1)
    return page.replace(FONTS_MARK, font_faces(), 1)


def render(folder: Path) -> Path | None:
    """Write `folder/monitor.html` (and its stamp) and return its path; None when the folder has
    no project file, or one that is not a project."""
    folder = Path(folder)
    project = _project(folder)
    if project is None:
        return None
    snapshot, unreadable = _snapshot(folder)
    made = datetime.now(UTC).isoformat(timespec="milliseconds")
    payload = {
        "project": project,
        "monitor": snapshot,
        "monitorUnreadable": unreadable,
        "watch": _watch(folder),
        "behind": _behind(snapshot),
        "voiceReports": voice_reports(folder),
        "generatedAt": made,
    }
    page = shell().replace(DATA_MARK, embed(payload), 1)
    target = write_whole(folder / OUTPUT_NAME, page)
    write_whole(folder / STAMP_NAME, f"window.__monitorStamp = {json.dumps(made)};\n")
    return target


def _project(folder: Path) -> dict | None:
    """What the page shows of the project: its id, who callers think they phone, and each org's
    name, purpose and region. Read as plain JSON, so a page can be made for a project file a
    newer version of the tool wrote; None when there is no file or it holds no project."""
    try:
        held = json.loads((folder / FILE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(held, dict) or not isinstance(held.get("id"), str) or not held["id"]:
        return None
    orgs = held.get("orgs") if isinstance(held.get("orgs"), dict) else {}
    return {
        "id": held["id"],
        "brand": _text(held.get("brand")),
        "orgs": {
            str(key): {name: _text(org.get(name)) for name in ("name", "purpose", "region")}
            for key, org in orgs.items()
            if isinstance(org, dict)
        },
    }


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _snapshot(folder: Path) -> tuple[object, bool]:
    """The snapshot beside the project, as it is, and whether a file is there that is not one
    (the page then says it could not be read, never "none yet")."""
    path = folder / MONITOR_FILE
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, False
    except (OSError, ValueError):
        return None, True
    drawable = (
        isinstance(held, dict)
        and held.get("version") == SNAPSHOT_VERSION
        and isinstance(held.get("status"), dict)
        and isinstance(held.get("readings"), dict)
    )
    return (_read_keys(held), False) if drawable else (None, True)


def _read_keys(value: object) -> object:
    """`value` without the keys the page never reads (UNREAD_KEYS), at any depth."""
    if isinstance(value, dict):
        return {k: _read_keys(v) for k, v in value.items() if k not in UNREAD_KEYS}
    if isinstance(value, list):
        return [_read_keys(v) for v in value]
    return value


def _engine(module: str, name: str) -> object:
    """A name of one of the Monitor's own modules, or None when this checkout has no such module
    or name: the page is made with what is there."""
    try:
        found = __import__(f"testing_harness.{module}", fromlist=[name])
    except ImportError:
        return None
    return getattr(found, name, None)


def _watch(folder: Path) -> dict | None:
    """A running watch's heartbeat as the Monitor gives it to the page (its `shown`), or None."""
    shown = _engine("monitor_heartbeat", "shown")
    if not callable(shown):
        return None
    try:
        beat = shown(folder)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return beat if isinstance(beat, dict) else None


def _behind(snapshot: dict | None) -> list[str]:
    """Why the snapshot is behind, in the Monitor's own words (its `behind`: counted under
    earlier counting rules); none when it is current, or the Monitor says nothing of it."""
    behind = _engine("monitor", "behind")
    if snapshot is None or not callable(behind):
        return []
    try:
        said = behind(snapshot)
    except (KeyError, TypeError, ValueError):
        return []
    if not isinstance(said, list):
        return []
    return [line for line in said if isinstance(line, str) and line]


def voice_reports(folder: Path) -> list[dict]:
    """The voice tests' report files under `voice/reports/`, the newest first: each one's name,
    its path from the project folder (as a link), when it was written and its size. Only plain
    files with a plain name: never a link, a dotfile or a folder."""
    home = folder.joinpath(*REPORTS)
    if (folder / REPORTS[0]).is_symlink() or home.is_symlink() or not home.is_dir():
        return []
    found = []
    for path in home.iterdir():
        if not REPORT_NAME.fullmatch(path.name) or path.is_symlink() or not path.is_file():
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        found.append(
            {
                "name": path.stem,
                "href": "/".join((*REPORTS, quote(path.name))),
                "modifiedAt": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(
                    timespec="seconds"
                ),
                "bytes": stat.st_size,
            }
        )
    newest = sorted(found, key=lambda row: (row["modifiedAt"], row["name"]), reverse=True)
    return newest[:REPORTS_SHOWN]
