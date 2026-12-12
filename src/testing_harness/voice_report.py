"""One voice test run as a single HTML file to send: the latest Voice test record of an AVA in
an org, led by its result. What did not pass comes first, each requirement it failed with the turn
the judge cites as Genesys Cloud recorded it, the judge's reason and a button that plays the call
from there (voice_report_body, voice_report_moments); then what passed, one line each; then the
run's facts in a footer. Each call's recording is embedded as a data: URI so the file opens with
nothing beside it.

The page is drawn from the record's evidence, in voice_results' words where they exist: nothing is
judged, computed or rounded again. The quoted turns are read at report time from the round's own
files on this machine, never from the record, which holds nothing said on a call. A call is one the
evidence names by the runner's slot id, <scenario>-A<attempt> (round-plan.js; voice_test refuses
any other). Every value is escaped. The file has its own look (voice_report_look) and fetches
nothing from a network; its one script is the player's, the Method dialog's and the jump to a
moment, which reads no evidence. A recording is read only from the round's visible folder
(voice_audio), only when it is a regular file of MAX_RECORDING_BYTES or less, never a link.
Nothing here reaches an org or OpenAI, prints, or writes but the report."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath

from testing_harness import (
    voice_audio,
    voice_cli,
    voice_language,
    voice_only,
    voice_results,
    voice_state,
)
from testing_harness import voice_report_body as body
from testing_harness import voice_report_look as look
from testing_harness import voice_report_method as method
from testing_harness import voice_report_moments as moments
from testing_harness.project import Project, Record
from testing_harness.voice_ids import VOICE_TEST_STAGE
from testing_harness.voice_report_bits import (  # NO_RECORDING: its words, for callers
    MB,
    NO_RECORDING,
    NOT_RUN,
    badge,
    bead,
    calls_of,
    count,
    e,
    number,
    objects,
    plain,
    texts,
    unfit,
    when,
)
from testing_harness.voice_rounds import amount, obj, text
from testing_harness.voice_unrecorded import record_of

REPORTS = ("voice", "reports")  # the default report's folder in the project folder
# What voice_results.lines reads of a record, checked before anything is shown.
NEEDED = ("summary", "calls", "scenarios", "cost", "dropped", "unjudged")
COST = ("estimateUsd", "capUsd", "actualUsd", "callSeconds", "judgeUsd", "pricesAsOf")
HEAD = (
    '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
    '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
    '<meta name="color-scheme" content="light dark">\n'
)


def latest(project: Project, ava: str, org: str, round_id: str | None = None) -> Record:
    """The latest Voice test record of the AVA's lane in `org` (of round `round_id` when given;
    voice-judge appends a newer record for the same round, and the newest one wins).
    Raises ValueError with a plain sentence when there is none."""
    if round_id is not None:
        found = record_of(project, ava, org, round_id)
        if found is None:
            raise ValueError(f"no Voice test record of {ava} in {org} names round {round_id}")
        return found
    held = [r for r in project.lane_records(ava, org) if r.stage == VOICE_TEST_STAGE]
    if not held:
        raise ValueError(f"{ava} has no Voice test record in {org}")
    return held[-1]


def _check(evidence: dict) -> None:
    """Refuse evidence that is not a voice test's as voice_results writes it: a key it reads is
    missing, or a figure of its cost is no number."""
    cost = obj(evidence.get("cost"))
    bad = [k for k in COST if k not in cost or (k != "pricesAsOf" and amount(cost[k]) is None)]
    missing = [key for key in NEEDED if key not in evidence] + [f"cost.{k}" for k in bad]
    if missing:
        raise ValueError(f"the record's evidence is not a voice test's: no {', '.join(missing)}")


def _round_of(evidence: dict) -> str | None:
    """The record's round: its `round`, else the folder of its recordings' copies (an older record
    names no round)."""
    paths = [p for s in objects(evidence.get("scenarios")) for p in texts(s.get("audio"))]
    copies = [PurePosixPath(p).parent.name for p in paths if voice_audio.AUDIO_PATH.fullmatch(p)]
    return text(evidence.get("round")) or (copies[0] if copies else None)


def _recordings(
    project_dir: Path, ava: str, round_id: str, slots: Sequence[str]
) -> tuple[dict[str, Path], list[str], dict[str, str]]:
    """Each call's copy in the round's visible folder (the mp3 before the WAV) that goes in the
    file, the calls with none, and each one left out with why. A slot id that may not name a file
    has none, and none is looked for in a folder that resolves out of the project folder."""
    named = voice_audio.visible_folder(ava, round_id)
    folder = project_dir.joinpath(*named.split("/")) if named else None
    if folder is None or not folder.resolve().is_relative_to(project_dir.resolve()):
        return {}, list(slots), {}
    safe = [s for s in slots if voice_audio.SAFE_ID.fullmatch(s)]
    held = {s: [folder / f"{s}{x}" for x in (voice_audio.MP3, voice_audio.WAV)] for s in safe}
    paths = {s: p for s, each in held.items() if (p := next(filter(os.path.lexists, each), None))}
    why = {slot: unfit(path) for slot, path in paths.items()}
    found = {slot: paths[slot] for slot, said in why.items() if said is None}
    left = {slot: f"{said} ({paths[slot].name})" for slot, said in why.items() if said}
    return found, [slot for slot in slots if slot not in paths], left


def _hero(ava_name: str, recorded_at: str, evidence: dict) -> str:
    """The page's header: the brand bar with the Method button, the AVA's name, when the run was,
    and the language and the direction of its calls. Where it ran (org, round, version) is in the
    footer: a reader comes for the result, which the dock under the header says."""
    language = plain(evidence.get("language"))
    said = [
        f'<time datetime="{e(recorded_at)}">{e(when(recorded_at))}</time>',
        e(voice_language.name(language)) if language else "",
        "the AVA places the call" if evidence.get("direction") == "outbound" else "",
    ]
    at = f"<span>{' · '.join(x for x in said if x)}</span>"
    return (
        '<div class="hero"><header class="appbar"><div class="wrap"><div class="mark">'
        f"<span>AVA Testing Harness</span></div>{method.opener()}</div></header>"
        '<div class="head"><div class="wrap"><div class="doctitle"><p>Voice test report</p>'
        f'<h1>{e(ava_name)}</h1></div><p class="docline">{at}</p></div></div></div>'
    )


def verdict(evidence: dict) -> str:
    """The result in plain sentences: how many calls passed, the scenarios the cap left out, and
    what was not met, the requirements the judge was unsure of said apart. No money: the cost is
    in the footer."""
    calls = obj(evidence.get("calls"))
    passed, placed = number(calls.get("passed")), number(calls.get("placed"))
    if placed is None or passed is None:
        said = "The result could not be counted."
    elif placed == 0:
        said = "No call was placed."
    else:
        said = f"{passed} of {count(placed, 'call')} passed."
    dropped = len(texts(evidence.get("dropped")))
    if dropped:
        said += f" {count(dropped, 'scenario')} not run, to stay under the cap."
    held = body.requirements(evidence)
    sure, unsure = [r for r, doubt in held if not doubt], [r for r, doubt in held if doubt]
    if sure:
        said += f" Not met: {_some(sure)}."
    if unsure:
        said += f" Not met, though the judge was unsure: {_some(unsure)}."
    missed = [
        plain(s.get("title")) or plain(s.get("id")) or "a scenario"
        for s in objects(evidence.get("scenarios"))
        if s.get("status") not in ("pass", NOT_RUN)
    ]
    if missed and not held:
        said += f" Didn't pass: {_some(missed, ', ')}."
    return said


def _some(named: list[str], between: str = "; ") -> str:
    """The first two, and how many more."""
    more = f" and {len(named) - 2} more" if len(named) > 2 else ""
    return between.join(named[:2]) + more


def _dock(evidence: dict, status: str, scenarios: Sequence[dict]) -> str:
    """The result, floating over the header's edge: the verdict and one bead for each scenario,
    in its status's colour, that leads to it."""
    beads = []
    for index, scenario in enumerate(scenarios, 1):
        state = plain(scenario.get("status")) or "no result recorded"
        named = f"{plain(scenario.get('title')) or plain(scenario.get('id')) or index}: {state}"
        beads.append(
            f'<li><a class="bead {bead(state)}" href="#scenario-{index}" title="{e(named)}">'
            f'<span class="sr">{e(named)}</span></a></li>'
        )
    return (
        '<nav class="dock wrap" aria-label="Result and scenarios"><div class="glass">'
        f'{badge(status)}<p class="said">{e(verdict(evidence))}</p>'
        f'<div class="beads-wrap"><span class="beads-label">Scenarios</span>'
        f'<ul class="beads">{"".join(beads)}</ul></div></div></nav>'
    )


def _notes(evidence: dict, status: str) -> str:
    """voice_results.lines' own words under its first line (judging only, stopped early, edited
    by hand, dropped for the cap, not judged and why, counted at the limit): its indented lines,
    for the evidence with no scenario, report or recordings."""
    view = {**evidence, "scenarios": [], "report": None, "recordings": None}
    said = [line.strip() for line in voice_results.lines(view, status)[1:] if line[:2] == "  "]
    said = [s for s in said if not s.startswith(("Timing", "Estimate", "Spent"))]
    return f'<ul class="notes">{"".join(f"<li>{e(s)}</li>" for s in said)}</ul>' if said else ""


def render(
    evidence: dict,
    *,
    ava_name: str,
    org_name: str,
    recorded_at: str,
    status: str,
    audio: Mapping[str, Path],
    found: Mapping[str, dict] | None = None,
) -> str:
    """The whole HTML document as text. `audio` maps a call's slot id (e.g. "UAT-01-A1") to its
    recording file; a slot without one shows "no recording" in place of a player. `found` maps a
    slot to what happened at each requirement it failed (voice_report_moments). Pure apart from
    reading those files and the report's fonts (voice_report_look)."""
    _check(evidence)
    named = plain(evidence.get("round"))
    title = f"Voice test, {ava_name}" + (f", round {named}" if named else "")
    scenarios = objects(evidence["scenarios"])
    parts = [
        f"{HEAD}<title>{e(title)}</title><style>{look.fonts()}{look.style()}</style></head><body>",
        _hero(ava_name, recorded_at, evidence),
        _dock(evidence, status, scenarios),
        f'<main class="wrap">{_notes(evidence, status)}',
        body.groups(evidence, scenarios, audio, dict(found or {})),
        "</main>",
        body.about(evidence, org_name, recorded_at),
        method.dialog(evidence, ava_name, recordings=bool(audio), profile=body.profile(evidence)),
        # without the script the dialog cannot open: its text then shows at the page's end
        "<noscript><style>.method-open,.seek{display:none}#method{display:block;"
        "position:static;margin:0 auto 48px;max-height:none;box-shadow:var(--card)}"
        "</style></noscript>",
        f"<script>{look.script()}</script></body></html>\n",
    ]
    return "\n".join(parts)


def planned(ava: str, round_id: str) -> str | None:
    """Where a run's report goes, from the project folder (voice/reports/<ava>-<round>.html),
    for its record; None when the ids may not name a file."""
    if voice_audio.visible_folder(ava, round_id) is None:
        return None
    return PurePosixPath(*REPORTS, f"{ava}-{round_id}.html").as_posix()


def names(project: Project, ava: str, org: str, workspace: Path) -> tuple[str, str]:
    """The AVA's name and the org's, as the report heads them: the AVA as its Voice target
    names it, the org as the voice workspace's own config holds it since voice testing was on,
    else as the project names it."""
    aimed = voice_only.target(project, ava, org)
    ava_name = (aimed.evidence.get("agentName") if aimed else None) or project.avas.get(ava) or ava
    try:
        config = voice_state.read_config(voice_state.suite_dir(workspace, ava))
    except (OSError, ValueError):  # no workspace left: the org is named as the project names it
        config = {}
    genesys = config.get("genesys") if isinstance(config.get("genesys"), dict) else {}
    held = project.orgs.get(org)
    org_name = str(genesys.get("org_name") or "") or (held.name if held else None) or org
    return str(ava_name), org_name


def before_record(
    project: Project,
    ava: str,
    org: str,
    evidence: dict,
    *,
    workspace: Path,
    at: str,
    status: str,
) -> tuple[str | None, list[str]]:
    """The report of a run about to be recorded, from its evidence, written where planned()
    says; returns where it is from the project folder (None when it was not written, so the
    record never names a file that is not there) and the lines to print under the run's own:
    each call whose recording was left out of the file, or why the report was not written. Never
    raises: the paid run is recorded whatever happens here."""
    round_ = _round_of(evidence)
    try:
        ava_name, org_name = names(project, ava, org, workspace)
        if round_ is None:
            raise ValueError("the run names no round")
        _, lines = _written(
            evidence,
            ava,
            round_,
            project_dir=workspace.parent,
            ava_name=ava_name,
            org_name=org_name,
            recorded_at=at,
            status=status,
        )
    except Exception as error:  # noqa: BLE001 - the record comes first; say what went wrong
        said = str(error).strip()
        why = f"{type(error).__name__}: {said}" if said else type(error).__name__
        return None, [
            f"  the report was not written ({why}); voice-report --ava {ava} --org {org} "
            "writes it once the run is recorded"
        ]
    # a recording missing here is said by the run's own lines; one left out of the file is not
    return planned(ava, round_), [line for line in lines[1:] if "left out of the file" in line]


def _round_dir(project_dir: Path, ava: str, round_id: str) -> Path | None:
    """The round's own folder, where the bundled CLI keeps its judge files and evidence packs;
    None when an id may not name a folder or the folder is not inside the project's."""
    if voice_audio.visible_folder(ava, round_id) is None:
        return None
    folder = voice_state.suite_dir(project_dir / voice_cli.WORKSPACE, ava) / "rounds" / round_id
    try:
        inside = folder.resolve().is_relative_to(project_dir.resolve())
    except OSError:
        return None
    return folder if inside and folder.is_dir() else None


def _default(project_dir: Path, ava: str, round_id: str) -> Path:
    """project_dir/voice/reports/<ava>-<round>.html, its folder made when missing; refused when
    an id may not name a file or a folder on the way is a link."""
    if voice_audio.visible_folder(ava, round_id) is None:
        raise ValueError(f"the AVA key {ava} or the round {round_id} cannot name a file")
    if not project_dir.is_dir():
        raise ValueError(f"no project folder {project_dir}")
    folder = project_dir.joinpath(*REPORTS)
    if (project_dir / REPORTS[0]).is_symlink() or folder.is_symlink():
        raise ValueError(f"{folder} is reached through a link: the report needs a real folder")
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{ava}-{round_id}.html"


def _refuse(target: Path) -> None:
    """Refuse a report whose folder is missing or a link, or that is a link or a folder."""
    parent = target.parent
    if parent.is_symlink():
        raise ValueError(f"{parent} is a link: the report is written only into a real folder")
    if not parent.is_dir():
        raise ValueError(f"no folder {parent} to write the report in")
    if target.is_symlink():
        raise ValueError(f"{target} is a link: the report is never written through one")
    if target.is_dir():
        raise ValueError(f"{target} is a folder: the report is never written over one")


def _save(target: Path, page: str) -> int:
    """Write the report under a hidden name, then move it in place, so a failed write never
    leaves half a report; its size in bytes."""
    data = page.encode("utf-8")
    part = target.with_name(f".{target.name}.part")
    try:
        part.unlink(missing_ok=True)
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "wb") as held:
            held.write(data)
        os.replace(part, target)
    finally:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
    return len(data)


def write(
    project: Project,
    ava: str,
    org: str,
    *,
    project_dir: Path,
    ava_name: str,
    org_name: str,
    out: Path | None = None,
    round_id: str | None = None,
) -> tuple[Path, list[str]]:
    """Find the record (latest), find each call's recording under
    project_dir/voice/recordings/<ava>/<round>/ (the mp3 before the WAV), render, and write the
    file, over an earlier report of the same name. Default `out`: project_dir / "voice" /
    "reports" / f"{ava}-{round}.html". Returns the path and the lines to print: where the file
    is, its size in MB, how many recordings are inside, each call whose recording was not found
    and each one left out, with why."""
    record = latest(project, ava, org, round_id)
    evidence = record.evidence
    _check(evidence)
    round_ = round_id or _round_of(evidence)
    if round_ is None:
        raise ValueError(f"the Voice test record of {ava} in {org} names no round: name one")
    return _written(
        evidence,
        ava,
        round_,
        project_dir=project_dir,
        ava_name=ava_name,
        org_name=org_name,
        recorded_at=record.at,
        status=record.status,
        out=out,
    )


def _written(
    evidence: dict,
    ava: str,
    round_: str,
    *,
    project_dir: Path,
    ava_name: str,
    org_name: str,
    recorded_at: str,
    status: str,
    out: Path | None = None,
) -> tuple[Path, list[str]]:
    """write()'s work, from the evidence itself: a run not yet recorded is written the same."""
    _check(evidence)
    target = out if out is not None else _default(project_dir, ava, round_)
    _refuse(target)
    slots = [c.slot for s in objects(evidence["scenarios"]) for c in calls_of(s, evidence)]
    found, missing, left = _recordings(project_dir, ava, round_, slots)
    page = render(
        evidence,
        ava_name=ava_name,
        org_name=org_name,
        recorded_at=recorded_at,
        status=status,
        audio=found,
        found=moments.of_round(_round_dir(project_dir, ava, round_), slots),
    )
    size = _save(target, page)
    where = voice_audio.visible_folder(ava, round_) or "the round's recordings folder"
    return target, [
        f"Voice test report: {target} ({size / MB:.2f} MB, "
        f"{count(len(found), 'recording')} inside)",
        *(f"  no recording of {slot} found in {where}" for slot in missing),
        *(f"  {slot}'s recording left out of the file: {why}" for slot, why in left.items()),
    ]


__all__ = ["NO_RECORDING", "before_record", "latest", "names", "planned", "render", "write"]
