"""What the project file and the voice folder say about voice testing in an org: the Voice setup
and Voice cleanup records of each AVA, what this project created there by id, and each AVA's
workspace config.json. The records are the truth for what the project created; config.json is a
working file of the bundled CLI that can be edited or lost, and is never trusted for a delete.
voice_setup (turning it on) and voice_teardown (removing it) both read this module; it never
reaches an org.

Voice testing is per AVA and org: each AVA has its own bot flow, inbound flow, call route and
number in the org, and only the trunk and the conversation schema are shared, owned by the setup
that created them until a cleanup records them gone.

A setup can also run through an inbound flow that is already in the org: its record then holds a
`line` ({"existing": true, "inboundFlowId", "inboundFlowName", "botFlowId", "botFlowName"}). The two
flows it names are yours: their ids are never owned here, whatever any record's `created` says.

A cleanup with --line-only (its record's `scope` is "line") removes only the test line, its call
route and the flows voice-enable made, and keeps the trunk, the number and the schema (SHARED) for
the AVA's next line. The setups before it then stand for those three alone: no line, no flow, no
route. So the AVA can go on another line with nothing else made again, and a later full cleanup
still removes the three."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from testing_harness.project import STATUS_PASS, Project, Record
from testing_harness.session import Session
from testing_harness.voice_cli import VoiceRefused
from testing_harness.voice_config import (
    BOT_FLOW,
    CALL_ROUTE,
    DID_POOL,
    INBOUND_FLOW,
    OBJECTS,
    SCHEMA,
    TRUNK,
)

VOICE_SETUP_STAGE = "Voice setup"
VOICE_CLEANUP_STAGE = "Voice cleanup"
PRODUCTION = (
    "voice testing runs in a test org only, because it adds objects to the org and its calls "
    "run the AVA's tools for real. The Monitor works in a production org."
)
TEMPLATE_LINE = {"existing": False}  # a setup record with no `line`: the bundled template's flows
# What a test line shares with the next one of the same AVA: kept by a cleanup with --line-only.
SHARED = (TRUNK, DID_POOL, SCHEMA)
LINE_SCOPE = "line"  # a Voice cleanup record's `scope` when it removed the test line alone
_LINE_GONE = "lineRemoved"  # marks a setup seen through a later --line-only cleanup
_LINE_FLOWS = {INBOUND_FLOW: "inboundFlowId", BOT_FLOW: "botFlowId"}
_LINE_OWN = (BOT_FLOW, INBOUND_FLOW, CALL_ROUTE)  # the objects that belong to one line
_LIFECYCLE = ".ava-lifecycle"  # the bundled CLI's folder of suites in a workspace
_SUITE = "voice-uat"


def is_production(project: Project, org: str) -> bool:
    """Whether `org` is a production org of the project: its purpose says so, or another org
    key of the project names the same org id with the purpose production."""
    held = project.orgs.get(org)
    if held is None:
        return False
    if held.is_production:
        return True
    return bool(held.org_id) and any(
        other.is_production and other.org_id == held.org_id
        for key, other in project.orgs.items()
        if key != org
    )


def refuse_production(project: Project, org: str) -> None:
    """VoiceRefused in a production org, or the same org as one. There is no way round it."""
    if is_production(project, org):
        raise VoiceRefused(f"org {org!r} is a production org: {PRODUCTION}")


def enabled(project: Project, ava: str, org: str) -> Record | None:
    """The AVA's latest passing Voice setup record in `org` with no Voice cleanup of its lane
    after it, else None: whether voice testing is on for this AVA there. Its evidence holds what
    was set up: `objects` and `names` by OBJECTS key, `number`, `site` and `orgId`."""
    latest = None
    for record in project.lane_records(ava, org):
        if record.stage == VOICE_CLEANUP_STAGE:
            latest = None
        elif record.stage == VOICE_SETUP_STAGE and record.status == STATUS_PASS:
            latest = record
    return latest


def line_speech(project: Project, ava: str, org: str) -> dict | None:
    """What the AVA's test line in `org` speaks and hears with, as its passing setup kept it
    (`lineSpeech`, voice_speech.line_speech: a template line's), else None (none on, or a
    line through your own flows, whose settings are not read)."""
    setup = enabled(project, ava, org)
    found = (setup.evidence or {}).get("lineSpeech") if setup is not None else None
    return dict(found) if isinstance(found, dict) else None


def set_up(project: Project, org: str) -> dict[str, list[Record]]:
    """Each AVA's Voice setup records in `org`, pass or fail, since its last passing Voice
    cleanup: the lanes a cleanup there removes. Only AVAs with one; a failed cleanup clears
    nothing, so it can run again. A passing cleanup with --line-only clears only the line: the
    setups before it stay, seen as their shared objects alone (_line_removed)."""
    out = {}
    for ava in project.avas:
        setups: list[Record] = []
        for record in project.lane_records(ava, org):
            if record.stage == VOICE_SETUP_STAGE:
                setups.append(record)
            elif record.stage == VOICE_CLEANUP_STAGE and record.status == STATUS_PASS:
                line_only = record.evidence.get("scope") == LINE_SCOPE
                setups = [_line_removed(setup) for setup in setups] if line_only else []
        if setups:
            out[ava] = setups
    return out


def _line_removed(record: Record) -> Record:
    """A setup record as a --line-only cleanup leaves it: its shared objects alone (their ids,
    names and whether it created them), no line. A new record; the project file is not changed."""
    evidence = dict(record.evidence)
    objects = evidence.get("objects") or {}
    names = evidence.get("names") or {}
    kept = {
        **{key: value for key, value in evidence.items() if key != "line"},
        "objects": {key: objects[key] for key in SHARED if key in objects},
        "names": {key: names[key] for key in SHARED if key in names},
        "created": [key for key in evidence.get("created") or [] if key in SHARED],
        _LINE_GONE: True,
    }
    return replace(record, evidence=kept)


def recorded(setups: list[Record]) -> dict[str, tuple[str, str]]:
    """The objects these setups recorded, by OBJECTS key: the latest id each named, with its
    name (the DID pool's is its number)."""
    found: dict[str, tuple[str, str]] = {}
    for record in setups:
        objects = record.evidence.get("objects") or {}
        names = record.evidence.get("names") or {}
        for key in OBJECTS:
            if objects.get(key):
                found[key] = (str(objects[key]), str(names.get(key) or objects[key]))
    return found


def flows_of(line: object) -> dict[str, str]:
    """The flows a line on an existing inbound flow names, by OBJECTS key (INBOUND_FLOW,
    BOT_FLOW) to id; none for a template line."""
    if not isinstance(line, dict) or line.get("existing") is not True:
        return {}
    return {key: str(line[field]) for key, field in _LINE_FLOWS.items() if line.get(field)}


def line_removed(record: Record) -> bool:
    """Whether a setup record stands for its shared objects alone: a --line-only cleanup came
    after it (set_up)."""
    return bool(record.evidence.get(_LINE_GONE))


def line(project: Project, ava: str, org: str) -> dict | None:
    """The line this AVA's voice testing is set up on in `org` since its last passing cleanup:
    the `line` of its latest setup record that runs through an existing flow, TEMPLATE_LINE when
    none does, None when nothing is set up (a failed setup counts when it may have made objects:
    one that holds only its line's own named flows, a dry run refused, set nothing up) or a
    --line-only cleanup removed the line and no setup came after it."""
    setups = [
        s for s in set_up(project, org).get(ava, []) if not line_removed(s) and holds_something(s)
    ]
    return line_of(setups) if setups else None


def held(record: Record) -> dict[str, str]:
    """The objects a setup record holds, by OBJECTS key to id, less the flows of the org its line
    names (used as they are, never made): what may be in the org because of that setup."""
    objects = record.evidence.get("objects") or {}
    named = flows_of(record.evidence.get("line"))
    return {
        key: str(value)
        for key, value in objects.items()
        if value and key in OBJECTS and str(value) != named.get(key)
    }


def holds_something(record: Record) -> bool:
    """Whether a setup record says something of it may be in the org: an object other than its
    line's own named flows, or something it made."""
    return bool(held(record)) or bool(record.evidence.get("created"))


def line_of(setups: list[Record]) -> dict:
    """The line these setup records of one AVA are on: the latest `line` through an existing
    flow, else TEMPLATE_LINE."""
    held = [record.evidence.get("line") for record in setups]
    existing = [dict(found) for found in held if flows_of(found)]
    return existing[-1] if existing else dict(TEMPLATE_LINE)


def existing_flows(project: Project, org: str) -> set[str]:
    """The ids of the flows already in `org` that any setup record there, cleaned up since or
    not, names as the line it runs through: yours, never created and never deleted by this tool."""
    return {
        flow_id
        for record in project.records
        if record.org == org and record.stage == VOICE_SETUP_STAGE
        for flow_id in flows_of(record.evidence.get("line")).values()
    }


def deleted(project: Project, org: str) -> set[str]:
    """The ids this project's cleanups in `org` confirmed gone (`deletedIds`), a failed cleanup's
    included: a later cleanup names them as deleted before, never as found in the org."""
    return {
        str(object_id)
        for record in project.records
        if record.org == org and record.stage == VOICE_CLEANUP_STAGE
        for object_id in record.evidence.get("deletedIds") or []
    }


def owned(project: Project, org: str) -> set[str]:
    """The ids of what this project created in `org`, as its setup records say (`created`), less
    what its cleanup records confirmed gone (`deletedIds`): never what a setup found there, and
    never a flow a setup names as the existing line it runs through (existing_flows). A
    shared trunk one AVA's setup created stays owned while another AVA of the project uses it."""
    made: set[str] = set()
    gone: set[str] = set()
    for record in project.records:
        if record.org != org:
            continue
        objects = record.evidence.get("objects") or {}
        if record.stage == VOICE_SETUP_STAGE:
            created = record.evidence.get("created") or []
            made |= {str(objects[key]) for key in created if objects.get(key)}
        elif record.stage == VOICE_CLEANUP_STAGE:
            gone |= {str(object_id) for object_id in record.evidence.get("deletedIds") or []}
    return made - gone - existing_flows(project, org)


def made_names(project: Project, ava: str, org: str) -> dict[str, str]:
    """The names of the line's own objects (bot flow, inbound flow, call route) a setup of this
    AVA made in `org` and no cleanup removed, by OBJECTS key. A later setup keeps these names:
    the bundled setup finds a bot flow by its name, and enable clears its id in config.json
    first, so a name changed here would make a second flow beside the first."""
    own = owned(project, org)
    found: dict[str, str] = {}
    for record in set_up(project, org).get(ava, []):
        objects = record.evidence.get("objects") or {}
        names = record.evidence.get("names") or {}
        for key in record.evidence.get("created") or []:
            if key not in _LINE_OWN or not names.get(key):
                continue
            if objects.get(key) and str(objects[key]) not in own:
                continue
            found[key] = str(names[key])
    return found


def unfound(project: Project, ava: str, org: str) -> set[str]:
    """The objects (OBJECTS keys) an earlier setup of this AVA made but recorded no id for: the
    bundled setup could not find it by name yet, so a later run finds it under its id."""
    return {
        key
        for record in set_up(project, org).get(ava, [])
        for key in record.evidence.get("created") or []
        if not (record.evidence.get("objects") or {}).get(key)
    }


def remains(project: Project, org: str) -> bool:
    """Whether any AVA lane of `org` still has voice objects: a setup since its last voice cleanup
    recorded one other than the flows of the org its line names (held). The project's own cleanup
    names them (it deletes none) and voice-cleanup lists them."""
    return any(held(s) for setups in set_up(project, org).values() for s in setups)


def append(
    project: Project,
    ava: str,
    session: Session,
    *,
    at: str,
    stage: str,
    passed: bool,
    evidence: dict,
) -> tuple[Project, int]:
    """The project with one more record of the AVA in the session's org, and its attempt."""
    after, record = project.append(
        ava=ava,
        org=session.org,
        stage=stage,
        passed=passed,
        evidence=evidence,
        at=at,
        actor=session.actor,
        tools=session.tools,
    )
    return after, record.attempt


def suite_dir(workspace: Path, slug: str) -> Path:
    """Where the bundled CLI keeps an AVA's suite in a workspace (suite.js resolveVoiceDir)."""
    return workspace / _LIFECYCLE / slug / _SUITE


def read_config(folder: Path) -> dict:
    data = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{folder / 'config.json'} is not a JSON object")
    return data


def write_config(folder: Path, config: dict) -> None:
    (folder / "config.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def config_org(config: dict) -> str | None:
    """The org id a suite's config.json is set up for, None when it names none."""
    genesys = config.get("genesys")
    return genesys.get("org_id") if isinstance(genesys, dict) else None
