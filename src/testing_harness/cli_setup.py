"""Setting a project up: `start`, `org`, `avas` and `status`.

`start` creates the project file. `org --add` connects a Genesys Cloud org: it makes the
credentials file's template when there is none, and once you have filled it in, reads which org
the credentials reach and records its id, name and region. `avas` lists the org's AVAs with
their ids, so you can name the one to monitor or test. `status` says where the project stands.
None of them writes to an org.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from testing_harness.cli import EXIT_FAILED, EXIT_OK, Context, Refused, now
from testing_harness.harness.client import HarnessError, McpHarnessReader
from testing_harness.project import ORG_PURPOSES, Org, Project, key_of
from testing_harness.session import (
    EXPECTED_LINES,
    credentials_path,
    load_credentials,
    org_invoker,
    whoami,
)

_TEMPLATE = "Client ID: \nClient Secret: \nRegion: \n"
_IN_FULL = 25  # how many AVAs `avas` reads in full (each costs one more read)


def register(commands: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    start = commands.add_parser("start", help="start a new project")
    start.add_argument(
        "--brand",
        default="",
        help="who the callers think they phone (left out: read from the AVA once it is named)",
    )

    org = commands.add_parser(
        "org", help="connect a Genesys Cloud org (reads which org the credentials reach)"
    )
    org.add_argument("--add", required=True, metavar="KEY", help="a short key for the org: main")
    org.add_argument(
        "--purpose",
        choices=ORG_PURPOSES,
        help="test or production: voice testing runs in a test org only; the Monitor in either",
    )

    avas = commands.add_parser("avas", parents=[common], help="list the org's AVAs and their ids")
    avas.add_argument("--name", default="", help="only AVAs whose name holds this text")

    commands.add_parser("status", help="where the project stands")


def _start(ctx: Context) -> int:
    if ctx.project is not None:
        raise Refused(f"{ctx.path} already holds project {ctx.project.id}: nothing was changed")
    project_id = key_of(ctx.path.parent.name, "project id")
    project = Project(id=project_id, brand=ctx.args.brand.strip(), created=now())
    ctx.save(project)
    who = f" for {project.brand}" if project.brand else ""
    print(f"started project {project.id}{who}: {ctx.path.resolve()}")
    print(f"next: uv run th {project.id} org --add main --purpose <test|production>")
    return EXIT_OK


def _make_template(path: Path) -> None:
    """An empty credentials file only its owner can read (never world-readable, even briefly)."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(_TEMPLATE)


def _org(ctx: Context) -> int:
    project = ctx.held()
    key = key_of(ctx.args.add, "org key")
    held = project.orgs.get(key)
    purpose = ctx.args.purpose or (held.purpose if held else None)
    if purpose is None:
        raise Refused(
            "--purpose is needed for a new org: test or production. Voice testing runs in a "
            "test org only; the Monitor reads either."
        )
    path = credentials_path(ctx.folder, key)
    if not path.exists():
        _make_template(path)
        print(f"created {path.resolve()} (readable by you only), with three empty lines:")
        print(f"  {EXPECTED_LINES}")
        print("Open it in your editor (on a Mac: open -t <that path>), fill in the three lines,")
        print("save, and run this command again. Never paste the secret into a chat.")
        return EXIT_FAILED
    region = load_credentials(ctx.folder, key)
    try:
        found = whoami(org_invoker())
    except HarnessError as exc:
        print(f"could not reach the org with {path}: {exc}")
        print("Check the Client ID, the Client Secret and the Region, and that the OAuth client")
        print("is a Client Credentials grant with a role (SETUP.md, step 2).")
        return EXIT_FAILED
    org_id, name = str(found.get("orgId") or ""), str(found.get("orgName") or "")
    if not org_id:
        print("the org did not say its id: nothing was recorded")
        return EXIT_FAILED
    if held and held.org_id and held.org_id != org_id:
        raise Refused(
            f"{key} is recorded as org {held.org_id} ({held.name}), and these credentials reach "
            f"{org_id} ({name}): use another key for another org. Nothing was changed."
        )
    ctx.save(project.with_org(key, Org(purpose=purpose, org_id=org_id, region=region, name=name)))
    print(f"org {key}: {name} ({org_id}), purpose {purpose}")
    print(f"next: uv run th {project.id} avas   (lists the org's AVAs and their ids)")
    return EXIT_OK


def _avas(ctx: Context) -> int:
    session = ctx.session()
    reader = McpHarnessReader(session.invoke)
    wanted = " ".join(ctx.args.name.split()).lower()
    every = sorted(
        reader.list_resources("ava", fetch_all=True, page_size=100),
        key=lambda item: str(item.get("name", "")).lower(),
    )
    shown = [a for a in every if wanted in str(a.get("name", "")).lower()]
    print(
        f"{session.org_name}: {len(every)} AVAs"
        + (f", {len(shown)} named like {wanted!r}" if wanted else "")
    )
    for position, ava in enumerate(shown):
        line = f"  {ava.get('name')}  {ava.get('id')}"
        if position < _IN_FULL:
            try:
                pointer = reader.get_ava(str(ava.get("id"))).get("latestProductionReadyVersion")
            except HarnessError as exc:
                line += f"  (not read: {exc})"
            else:
                version = pointer.get("version") if isinstance(pointer, dict) else pointer
                line += (
                    f"  ProductionReady version {version}"
                    if version
                    else "  no ProductionReady version"
                )
        print(line)
    if len(shown) > _IN_FULL:
        print(f"  (versions shown for the first {_IN_FULL}: narrow the list with --name)")
    print("Name the one you mean by its id, never by its name alone:")
    run = f"  uv run th {ctx.held().id}"
    print(f"{run} monitor-target --ava <key> --agent-id <id>   (to monitor it)")
    print(f"{run} voice-target --ava <key> --agent-id <id>     (to voice test it)")
    return EXIT_OK


def _latest_snapshot(folder: Path) -> str | None:
    try:
        snap = json.loads((folder / "monitor.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    taken = snap.get("takenAt") if isinstance(snap, dict) else None
    status = snap.get("status") if isinstance(snap, dict) else None
    word = status.get("word") if isinstance(status, dict) else status
    return f"{word or 'a snapshot'}, taken {taken}" if taken else None


def _status(ctx: Context) -> int:
    project = ctx.held()
    print(f"project {project.id}: {project.brand or '(brand read from the AVA once it is named)'}")
    if not project.orgs:
        print(f"  no org yet: uv run th {project.id} org --add main --purpose <test|production>")
        return EXIT_OK
    for key, org in project.orgs.items():
        print(f"  org {key}: {org.name or '(not connected)'} ({org.org_id}), {org.purpose}")
        for ava, name in project.avas.items():
            stages = sorted({r.stage for r in project.lane_records(ava, key)})
            if stages:
                print(f"    {ava}: {name}. Recorded: {', '.join(stages)}")
    if not project.avas:
        print(f"  no AVA named yet: uv run th {project.id} avas")
    snapshot = _latest_snapshot(ctx.folder)
    print(f"  Monitor: {snapshot or 'no snapshot yet (uv run th ' + project.id + ' monitor)'}")
    return EXIT_OK


COMMANDS = {"start": _start, "org": _org, "avas": _avas, "status": _status}
