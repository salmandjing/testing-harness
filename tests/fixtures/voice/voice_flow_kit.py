"""What the tests of a line through an existing flow share (voice-enable --inbound-flow): an
inbound call flow and a bot flow that are already in the test org, the bundled CLI's answers for a
scan and an enable on them, a project with voice testing on through them, and the bundled
teardown.js itself asked what it would do with a config.json (nothing is sent anywhere). It builds
on voice_kit.py; every org, id and name is invented."""

import json
import subprocess
from pathlib import Path

from voice_kit import (
    AGENTS,
    CALL_ROUTE,
    DID_POOL,
    IDS,
    MAIN,
    NAMES,
    READY,
    SCAN,
    SCHEMA,
    TRUNK,
    Org_,
    _applied,
    _dry,
    _enable,
    _exported,
    _fake,
    _live,
    _project,
    _record,
    _set_up,
)

from testing_harness.monitor_target import MONITOR_TARGET_STAGE
from testing_harness.voice_config import BOT_FLOW, INBOUND_FLOW

# An inbound call flow and a bot flow that are already in the org (yours, not this tool's): what
# voice-enable --inbound-flow points the test number at. Their ids are never in a `created` list.
MAIN_LINE = {
    "id": "cccccccc-0000-4000-8000-0000000000f1",
    "name": "Acme Main Line",
    "type": "inboundcall",
    "publishedVersion": "12.0",
}
OWN_BOT = {
    "id": "cccccccc-0000-4000-8000-0000000000f2",
    "name": "Acme Orders Bot",
    "type": "bot",
    "publishedVersion": "4.0",
}
OTHER_LINE = {
    "id": "cccccccc-0000-4000-8000-0000000000f3",
    "name": "Acme After Hours",
    "type": "inboundcall",
    "publishedVersion": "2.0",
}
EXISTING_ROUTE = "Voice UAT (existing flow) - Acme Orders dial-in cccccccc"
EXISTING_IDS = {**IDS, BOT_FLOW: OWN_BOT["id"], INBOUND_FLOW: MAIN_LINE["id"]}
EXISTING_NAMES = {
    **NAMES,
    BOT_FLOW: OWN_BOT["name"],
    INBOUND_FLOW: MAIN_LINE["name"],
    CALL_ROUTE: EXISTING_ROUTE,
}
EXISTING_LINE = {
    "existing": True,
    "inboundFlowId": MAIN_LINE["id"],
    "inboundFlowName": MAIN_LINE["name"],
    "botFlowId": OWN_BOT["id"],
    "botFlowName": OWN_BOT["name"],
}
EXISTING_CREATED = (TRUNK, DID_POOL, SCHEMA, CALL_ROUTE)


def _consumers(bot=None, *rows: dict) -> dict:
    """gc-architect flow-dependencies --direction consumers for the bot flow: the flows that
    call it (gc-architect.js:2482-2507)."""
    bot = OWN_BOT if bot is None else bot
    entities = [
        {"id": row["id"], "name": row["name"], "type": "INBOUNDCALLFLOW", "deleted": False}
        for row in rows
    ]
    return {
        "ok": True,
        "dryRun": False,
        "flow": {"id": bot["id"], "name": bot["name"], "type": "BOT"},
        "consumers": {"total": len(entities), "truncated": False, "entities": entities},
    }


# The bundled dialin-setup when config.json names both flows by id: it plans each as `ok` (it is
# there and published) and creates the rest (dialin-setup.js planFlow).
EXISTING_FLOWS_KEPT = {"bot_flow": "ok", "inbound_flow": "ok"}
SCAN_EXISTING = {
    **SCAN,
    ("gc-architect", "flow-dependencies"): _consumers(None, MAIN_LINE),
}
ENABLE_EXISTING = {
    **SCAN_EXISTING,
    (MAIN, "init"): {"ok": True, "created": ["config.json", "suite.json"]},
    ("gc-architect", "flow-export"): _exported(MAIN_LINE["id"], MAIN_LINE["name"]),
    (MAIN, "dialin-setup"): [
        _dry(ids=EXISTING_IDS, names=EXISTING_NAMES, **EXISTING_FLOWS_KEPT),
        _applied(ids=EXISTING_IDS, names=EXISTING_NAMES, **EXISTING_FLOWS_KEPT),
    ],
    (MAIN, "gc-check"): READY,
}


FLOWS = (MAIN_LINE, OTHER_LINE, OWN_BOT)
LINE = {"inbound_flow": MAIN_LINE["name"], "bot_flow": OWN_BOT["name"]}
EXISTING_FLOW_IDS = {MAIN_LINE["id"], OWN_BOT["id"]}
ENABLE_ARGV = (
    "voice-enable", "--ava", "orders", "--org", "test",
    "--inbound-flow", MAIN_LINE["name"], "--bot-flow", OWN_BOT["id"],
)  # fmt: skip
# The bundled teardown, from the repo root (this file is tests/fixtures/voice/voice_flow_kit.py).
TEARDOWN_JS = (
    Path(__file__).resolve().parents[3]
    / "vendor/voice-uat/aux-ava-voice-tests/scripts/lib/teardown.js"
)


def _org(*flows: dict) -> Org_:
    return Org_(flows=flows or FLOWS)


def _monitored(project, *flows: dict, agent: str = AGENTS["orders"]):
    """The project with a Monitor target for AVA orders that holds these bot flows."""
    held = [{"id": flow["id"], "name": flow["name"]} for flow in flows]
    return _record(project, MONITOR_TARGET_STAGE, agentId=agent, flows=held, since="2026-11-10")


def _on_existing(project=None):
    """The project with voice testing on through the existing flow, as enabling records it."""
    return _set_up(
        _project() if project is None else project,
        created=EXISTING_CREATED,
        objects=EXISTING_IDS,
        names=EXISTING_NAMES,
        line=EXISTING_LINE,
    )


def _config(folder, slug="orders") -> dict:
    path = folder / "voice" / ".ava-lifecycle" / slug / "voice-uat" / "config.json"
    return json.loads(path.read_text())


def _edit(folder, change) -> None:
    path = folder / "voice" / ".ava-lifecycle" / "orders" / "voice-uat" / "config.json"
    config = json.loads(path.read_text())
    change(config)
    path.write_text(json.dumps(config))


def _enabled(folder, root, tmp_path, live=None):
    """Voice testing turned on through the existing flow by a real run of enable on the fakes:
    the project, and the fake whose org holds what was created and the two existing flows."""
    objects = _live(EXISTING_IDS, EXISTING_NAMES) if live is None else live
    yours = {key: objects[key] for key in EXISTING_FLOW_IDS}
    fake = _fake(folder, ENABLE_EXISTING, {**yours})
    project, _ = _enable(_project(), fake, root, folder, tmp_path, org=_org(), **LINE)
    for object_id, body in objects.items():  # the trunk's own instances, as the real org lists them
        if object_id in fake.live.objects:
            fake.live.objects[object_id] = {**fake.live.objects[object_id], **body}
    return project, fake


def _touched(fake, object_id: str) -> list[tuple]:
    """Every bundled command that wrote or deleted and named this id."""
    return [call for call in fake.confirmed() if object_id in call[2]]


def _deleted_ids(fake) -> set[str]:
    """Every id a delete was sent for, by teardown or by a helper."""
    return {
        args[args.index("--id") + 1]
        for _, command, args in fake.calls
        if command == "delete" and "--confirm-delete" in args
    } | set(fake.live.logged)


TARGETS = """
const { teardownTargets, resolveTeardown } = require(process.argv[1]);
const config = JSON.parse(process.argv[2]);
const live = JSON.parse(process.argv[3]);
const client = { request: async (method, path) => {
  if (method !== 'GET') throw new Error('only reads here');
  const id = decodeURIComponent(path.split('/').pop());
  if (!live[id]) { const gone = new Error('gone'); gone.status = 404; throw gone; }
  return { body: { id, name: live[id] } };
} };
const brief = ({ kind, id, decision }) => ({ kind, id, decision });
resolveTeardown(client, teardownTargets([{ slug: 'orders', config }]))
  .then((rows) => console.log(JSON.stringify(rows.map(brief))));
"""


def _bundled_plan(config: dict, live: dict) -> list[dict]:
    """What the bundled teardown.js itself decides for a config.json, every object read from
    `live` (id to name) and nothing sent anywhere: its teardownTargets and resolveTeardown."""
    out = subprocess.run(
        ["node", "-e", TARGETS, str(TEARDOWN_JS), json.dumps(config), json.dumps(live)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert out.returncode == 0, (out.stderr.strip().splitlines() or ["(no stderr)"])[-1]
    return json.loads(out.stdout)


# The bundled dialin-setup's own plan for a config.json (dialin-setup.js planDialInSetup), every
# read answered from `live` (flow id to its body) by a stand-in client: an org with no trunk,
# pool, schema or route yet. Nothing is validated, applied or sent anywhere.
PLAN = """
const setup = require(process.argv[1]);
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const config = JSON.parse(process.argv[2]);
const live = JSON.parse(process.argv[3]);
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'th-plan-'));
fs.writeFileSync(path.join(dir, 'config.json'), JSON.stringify(config));
const client = { request: async (method, apiPath) => {
  if (method !== 'GET') throw new Error('only reads here');
  const flow = apiPath.match(/^\\/api\\/v2\\/flows\\/(.+)$/);
  if (!flow) return { body: { entities: [], pageCount: 1 } };
  const found = live[decodeURIComponent(flow[1])];
  if (!found) { const gone = new Error('gone'); gone.status = 404; throw gone; }
  return { body: found };
} };
const probe = async () => ({ reachable: true, authorized: true, protocol: 'TLSv1.3', ms: 1 });
setup.planDialInSetup({ voiceDir: dir, client, region: 'us_east_1', org: { id: 'o' }, probe })
  .then((plan) => {
    const ids = {};
    for (const step of plan.steps) if (step.id) ids[step.key] = step.id;
    const state = { ids, files: {}, pending: new Set() };
    console.log(JSON.stringify(plan.steps.map((step) => ({
      step: step.key, action: step.action, id: step.id || null,
      write: step.sibling ? step.sibling(state).args.map(String) : null,
    }))));
  })
  .finally(() => fs.rmSync(dir, { recursive: true }));
"""
DIALIN_SETUP_JS = TEARDOWN_JS.with_name("dialin-setup.js")


def _bundled_setup_plan(config: dict, live: dict) -> dict[str, dict]:
    """What the bundled dialin-setup.js itself plans for a config.json, by step: its action, the
    id it holds and the arguments of its write (None when it writes nothing)."""
    out = subprocess.run(
        ["node", "-e", PLAN, str(DIALIN_SETUP_JS), json.dumps(config), json.dumps(live)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert out.returncode == 0, (out.stderr.strip().splitlines() or ["(no stderr)"])[-1]
    return {row["step"]: row for row in json.loads(out.stdout)}
