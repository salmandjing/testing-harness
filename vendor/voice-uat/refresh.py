"""Rebuild vendor/voice-uat from a copy of Daniel Ondiviela's "Voice UATs" zip.

Usage: python3 -I vendor/voice-uat/refresh.py <path to the zip>

It refuses a zip with an unsafe entry (a "..", absolute or backslash path, a symlink, or two names
that differ only in case), extracts the kept files into a temporary folder and applies the three
edits there (README.md). Only then does it replace everything in this folder except README.md and
refresh.py, in place. A refusal or a failed edit leaves the current bundle untouched; a run that
stops during the replace does not. So run it on a clean git tree: `git checkout -- vendor/voice-uat`
then restores the last committed bundle, and `git clean -fd vendor/voice-uat` removes files the
run added. Standard library only; it runs nothing from the zip.
"""

import fnmatch
import json
import shutil
import stat
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
OWN_FILES = {"README.md", "refresh.py"}
LOGOS = "genesys-branding/assets/logos/flagship-primary"  # the two the HTML report embeds

# A zip entry is kept when it matches a KEEP pattern and no LEAVE_OUT pattern. In these patterns
# "*" also matches "/", so "x/scripts/*" is the whole scripts tree. Every KEEP pattern must match.
KEEP = (
    "aux-ava-voice-tests/SKILL.md",
    "aux-ava-voice-tests/dependencies.json",
    "aux-ava-voice-tests/scripts/*",
    "aux-ava-voice-tests/templates/*",
    "aux-ava-voice-tests/references/*",
    "gc-telephony/SKILL.md",
    "gc-telephony/NOTICE.md",
    "gc-telephony/scripts/*",
    "gc-telephony/references/openapi/telephony.openapi.json",
    "gc-call-routing/SKILL.md",
    "gc-call-routing/NOTICE.md",
    "gc-call-routing/scripts/*",
    "gc-call-routing/references/openapi/call-routing.openapi.json",
    "gc-conversation-schemas/SKILL.md",
    "gc-conversation-schemas/NOTICE.md",
    "gc-conversation-schemas/scripts/*",
    "gc-conversation-schemas/references/openapi/*.json",
    "gc-architect/SKILL.md",
    "gc-architect/NOTICE.md",
    "gc-architect/scripts/*",
    "gc-architect/references/openapi/architect.openapi.json",
    "genesys-branding/SKILL.md",
    f"{LOGOS}/Genesys Logo_Digital Vector-Full Color.svg",
    f"{LOGOS}/Genesys Logo_Digital Vector-Full Color White.svg",
)
LEAVE_OUT = (
    "*/tests/*",
    "aux-ava-voice-tests/legacy/*",
    "*/purecloud-platform-api-v2.json",
    "*/references/openapi/metadata.json",  # only spec-info reads one, and it copes without
    "gc-user-management/*",
    "*.ps1",
    "*/scripts/refresh-openapi.js",
    "*/scripts/rebuild-subset.js",
    "*/scripts/generate-endpoints.js",
    "*/.*",  # dot-files and dot-folders, .DS_Store among them
    "*/node_modules/*",
)
MAIN = "aux-ava-voice-tests"
BUNDLED_SKILLS = sorted({p.split("/")[0] for p in KEEP} - {MAIN})
REPORT_JS = f"{MAIN}/scripts/lib/report.js"
SHORT_LABEL_OLD = "const shortLabel = (key) => DIMENSIONS[key].label.replace(/\\s*\\(.*\\)$/, '');"
SHORT_LABEL_NEW = (
    "const shortLabel = (key) => "
    "(DIMENSIONS[key] ? DIMENSIONS[key].label.replace(/\\s*\\(.*\\)$/, '') : '');"
)
JUDGE_JS = f"{MAIN}/scripts/lib/unified-audio-judge.js"
BORDERLINE_OLD = "    if (borderlineVoice) reasons.push('borderline_voice_score');\n"
BORDERLINE_NEW = (
    "    // Testing harness: a passing score no longer sends a call to the second judge "
    "(vendor/voice-uat/README.md, edit 3).\n"
)

SESSION_JS = f"{MAIN}/scripts/lib/live-call-session.js"
# Edit 4: the Live API takes one DTMF key per event, in a field named `event`.
DTMF_EDITS = (
    (
        "    const sent = this.send({ type: 'transport.dtmf.send', digits: clean, event_id: eventId });\n",  # noqa: E501
        "    // Testing harness: the Live API takes one key per event, in a field named `event` (vendor/voice-uat/README.md, edit 4).\n    const keys = clean.split('');\n    const keyId = (n) => (n === keys.length ? eventId : `${eventId}_k${n}`);\n    const sent = this.send({ type: 'transport.dtmf.send', event: keys[0], event_id: keyId(1) });\n    keys.slice(1).forEach((key, i) => this.later(300 * (i + 1), () => this.send({ type: 'transport.dtmf.send', event: key, event_id: keyId(i + 2) })));\n",  # noqa: E501
    ),
    (
        '    if (clientEventId && this.pendingDtmf.has(clientEventId)) {\n      const waiter = this.pendingDtmf.get(clientEventId);\n',  # noqa: E501
        "    const dtmfEventId = clientEventId.replace(/_k\\d+$/, '');  // a key of a run fails its run (edit 4)\n    if (dtmfEventId && this.pendingDtmf.has(dtmfEventId)) {\n      const waiter = this.pendingDtmf.get(dtmfEventId);\n",  # noqa: E501
    ),
    (
        "String(event.digits ?? event.dtmf ?? '')",
        "String(event.event ?? event.digits ?? event.dtmf ?? '')",
    ),
)


def matches(name: str, patterns: tuple[str, ...]) -> bool:
    """Whether a zip entry name matches any of the patterns."""
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)


def is_kept(name: str) -> bool:
    """Whether a zip entry belongs in the bundle."""
    return matches(name, KEEP) and not matches(name, LEAVE_OUT)


def safe_parts(name: str) -> tuple[str, ...]:
    """The entry's path parts; stops on an absolute path, a backslash or a '..' part."""
    path = PurePosixPath(name)
    if path.is_absolute() or "\\" in name or ".." in path.parts:
        sys.exit(f"Refused: the zip holds an unsafe entry name: {name!r}")
    return path.parts


def check_entries(infos: list[zipfile.ZipInfo]) -> None:
    """Stops on an unsafe name, a symlink, or two names that differ only in case."""
    seen: dict[str, str] = {}
    for info in infos:
        safe_parts(info.filename)
        if stat.S_ISLNK(info.external_attr >> 16):
            sys.exit(f"Refused: the zip entry {info.filename!r} is a symlink")
        key = info.filename.rstrip("/").casefold()
        if key in seen:
            sys.exit(f"Refused: the zip entries {seen[key]!r} and {info.filename!r} collide")
        seen[key] = info.filename


def extract_kept(zip_path: Path, dest: Path) -> None:
    """Write every kept file entry under dest; stops when a KEEP pattern matched nothing."""
    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        check_entries(infos)
        kept = [i for i in infos if not i.is_dir() and is_kept(i.filename)]
        for pattern in KEEP:
            if not any(matches(i.filename, (pattern,)) for i in kept):
                sys.exit(f"Stopped: nothing in the zip matches the kept pattern {pattern!r}")
        for info in kept:
            target = dest.joinpath(*safe_parts(info.filename))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(info))


def trim_dependencies(root: Path) -> None:
    """Edit 1: dependencies.json lists only the bundled skills and no not_dependencies."""
    path = root / MAIN / "dependencies.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        sys.exit(f"Stopped at edit 1 (dependencies.json): not valid JSON ({error})")
    skills = manifest.get("skills") if isinstance(manifest, dict) else None
    if not isinstance(skills, list) or not all(isinstance(e, dict) for e in skills):
        sys.exit("Stopped at edit 1 (dependencies.json): no list of skill entries under 'skills'")
    for skill in BUNDLED_SKILLS:
        count = sum(1 for entry in skills if entry.get("skill") == skill)
        if count != 1:
            sys.exit(f"Stopped at edit 1 (dependencies.json): {skill} is listed {count} times")
    manifest["skills"] = [e for e in skills if e.get("skill") in BUNDLED_SKILLS]
    manifest["not_dependencies"] = []
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def guard_short_label(root: Path) -> None:
    """Edit 2: report.js no longer stops on a judge note tagged with an unknown dimension."""
    path = root / REPORT_JS
    text = path.read_bytes().decode("utf-8")
    count = text.count(SHORT_LABEL_OLD)
    if count != 1:
        sys.exit(f"Stopped at edit 2 (report.js shortLabel): the line occurs {count} times")
    path.write_bytes(text.replace(SHORT_LABEL_OLD, SHORT_LABEL_NEW).encode("utf-8"))


def keep_passing_calls_at_one_judging(root: Path) -> None:
    """Edit 3: a call whose scores all reach their bars is not judged a second time for a 3."""
    path = root / JUDGE_JS
    text = path.read_bytes().decode("utf-8")
    count = text.count(BORDERLINE_OLD)
    if count != 1:
        sys.exit(
            f"Stopped at edit 3 (unified-audio-judge.js): the borderline line occurs {count} times"
        )
    path.write_bytes(text.replace(BORDERLINE_OLD, BORDERLINE_NEW).encode("utf-8"))


def send_one_dtmf_key_per_event(root: Path) -> None:
    """Edit 4: live-call-session.js sends each DTMF key as its own event, in the field `event`."""
    path = root / SESSION_JS
    text = path.read_bytes().decode("utf-8")
    for old, new in DTMF_EDITS:
        count = text.count(old)
        if count != 1:
            sys.exit(
                f"Stopped at edit 4 (live-call-session.js DTMF): a line occurs {count} times: "
                f"{old.strip()[:60]}"
            )
        text = text.replace(old, new)
    path.write_bytes(text.encode("utf-8"))


def replace_bundle(source: Path) -> None:
    """Remove the old bundle (all but OWN_FILES), copy the new one in, set its permissions."""
    if HERE.name != "voice-uat" or HERE.parent.name != "vendor":
        sys.exit(f"Stopped: refresh.py must live in vendor/voice-uat, not {HERE}")
    for child in HERE.iterdir():
        if child.name in OWN_FILES:
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    shutil.copytree(source, HERE, dirs_exist_ok=True)  # also copies the temp folder's 0700
    for path in (HERE, *HERE.rglob("*")):
        path.chmod(0o755 if path.is_dir() else 0o644)


def main(argv: list[str]) -> None:
    if len(argv) != 2 or not Path(argv[1]).is_file():
        sys.exit("Usage: python3 -I vendor/voice-uat/refresh.py <path to the Voice UATs zip>")
    work = Path(tempfile.mkdtemp(prefix="voice-uat-refresh-"))
    try:
        extract_kept(Path(argv[1]), work)
        trim_dependencies(work)
        guard_short_label(work)
        keep_passing_calls_at_one_judging(work)
        send_one_dtmf_key_per_event(work)
        replace_bundle(work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    files = [p for p in HERE.rglob("*") if p.is_file()]
    print(f"vendor/voice-uat: {len(files)} files, {sum(p.stat().st_size for p in files)} bytes")


if __name__ == "__main__":
    main(sys.argv)
