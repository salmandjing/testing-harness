"""A test org for the voice fakes (fixtures/voice/voice_kit.py): the objects voice testing makes,
live by id, and the bundled teardown and the helpers' reads and deletes answered from it, deciding
as the bundled code decides. Its teardown READS each AVA's workspace config.json the way
vendor/voice-uat/aux-ava-voice-tests/scripts/lib/teardown.js does (the JS mirrored is quoted at each
step), so a test proves what the marks voice-cleanup writes into config.json actually change. Every
id and name is invented."""

import copy
import json
import re
from pathlib import Path

# teardown.js:10   const HARNESS_NAME = /^Voice UAT\b/;
HARNESS_NAME = re.compile(r"^Voice UAT\b")
# teardown.js:24-32  const LABELS = Object.freeze({ call_route: 'Call route (dial-in number to the
# inbound UAT flow)', inbound_flow: 'Inbound call flow (dial-in)', bot_flow: 'Bot flow',
# evaluation_schema: 'Conversation schema', ... trunk_base: 'BYOC trunk' });
LABELS = {
    "call_route": "Call route (dial-in number to the inbound UAT flow)",
    "inbound_flow": "Inbound call flow (dial-in)",
    "bot_flow": "Bot flow",
    "evaluation_schema": "Conversation schema",
    "trunk_base": "BYOC trunk",
}
# teardown.js:14-22  KIND_ORDER: call route first, then inbound flow, bot flow, schema, trunk last.
KIND_ORDER = ("call_route", "inbound_flow", "bot_flow", "evaluation_schema", "trunk_base")
REUSED = "reused, not created by this skill"
PRODUCTION_BOT = "production bot flow (direct mode or not imported by this skill)"
# gc-architect.js:1077, refusing a flow delete while Genesys lists a consumer (deleted or not).
USED_BY = (
    '"{name}" is used by {n} other object(s) (call routes, other flows, ...). Re-point them '
    "first, or pass --allow-consumers."
)
# generic.js:475, refusing a delete with --confirm-apply while the dependency scan lists anything.
REFERENCED = (
    "Trunk base settings {name} is still referenced ({n} reference(s), see a dry run). Detach "
    "them first, or pass --force to delete anyway."
)
# dependencies.js:120, the trunk base scan's note.
SCANNED = (
    "Trunks, outbound routes and Edge groups were scanned. Logical interface assignments appear "
    "as trunks."
)
FLOWS = "/api/v2/flows"
PATHS = {
    "did-pool": "/api/v2/telephony/providers/edges/didpools",
    "trunk-base": "/api/v2/telephony/providers/edges/trunkbasesettings",
}


def not_owned(asset: object) -> bool:
    """teardown.js:74  const notOwned = (asset) => Boolean(asset) && (asset.reused === true ||
    asset.created_by_skill === false);"""
    return (
        isinstance(asset, dict)
        and bool(asset)
        and (asset.get("reused") is True or asset.get("created_by_skill") is False)
    )


def bot_owned(config: dict) -> bool:
    """teardown.js:103-104  const bot = genesys.bot_flow; const botOwned = config.ava?.mode !==
    'direct' && bot?.created_by_skill !== false && (bot?.created_by_skill === true ||
    bot?.source === 'template');"""
    bot = (config.get("genesys") or {}).get("bot_flow") or {}
    return (
        (config.get("ava") or {}).get("mode") != "direct"
        and bot.get("created_by_skill") is not False
        and (bot.get("created_by_skill") is True or bot.get("source") == "template")
    )


def _add_step(steps: dict[str, dict], slug, kind, object_id, expected, keep) -> None:
    # teardown.js:83  if (!step.id || String(step.id).startsWith('<')) return;
    if not object_id or str(object_id).startswith("<"):
        return
    key = f"{kind}:{object_id}"
    if key in steps:
        steps[key]["slugs"].append(slug)
    else:
        steps[key] = {"kind": kind, "id": object_id, "expected": expected, "keep": keep}
        steps[key]["slugs"] = [slug]


def _add_trunk_steps(steps: dict[str, dict], slug: str, genesys: dict) -> None:
    # teardown.js:108  for (const assets of [{ trunk: genesys.trunk, ... },
    #                    ...Object.values(genesys.vendor_assets || {})]) ... add trunk_base
    for assets in [{"trunk": genesys.get("trunk")}, *(genesys.get("vendor_assets") or {}).values()]:
        trunk = (assets or {}).get("trunk") or {}
        keep = REUSED if not_owned(trunk) else None
        _add_step(steps, slug, "trunk_base", trunk.get("trunk_base_id"), trunk.get("name"), keep)


def _add_config_steps(steps: dict[str, dict], slug: str, config: dict) -> None:
    genesys = config.get("genesys") or {}
    for kind in ("call_route", "inbound_flow"):  # teardown.js:91-94
        asset = genesys.get(kind) or {}
        keep = REUSED if not_owned(asset) else None
        _add_step(steps, slug, kind, asset.get("id"), asset.get("name"), keep)
    bot = genesys.get("bot_flow") or {}
    keep = None if bot_owned(config) else PRODUCTION_BOT  # teardown.js:105
    _add_step(steps, slug, "bot_flow", bot.get("id"), bot.get("name"), keep)
    schema = genesys.get("evaluation_schema") or {}  # teardown.js:106
    keep = REUSED if not_owned(schema) else None
    _add_step(steps, slug, "evaluation_schema", schema.get("id"), schema.get("name"), keep)
    _add_trunk_steps(steps, slug, genesys)


def targets(entries: list[tuple[str, dict]]) -> tuple[list[dict], list[dict]]:
    """teardown.js:77-133 teardownTargets: the candidate steps from the configs (ids only) and the
    objects always kept. A step met twice keeps its first slug's keepReason (teardown.js:84-86:
    `if (steps.has(key)) steps.get(key).slugs.push(slug); else steps.set(key, ...)`). Site routing
    (teardown.js:108-117) is left out: these tests' orgs have no site routes or number plans."""
    steps: dict[str, dict] = {}
    keep_always: list[dict] = []
    for slug, config in entries:
        _add_config_steps(steps, slug, config)
        genesys = config.get("genesys") or {}
        pool = (genesys.get("call_route") or {}).get("did_pool_id")
        if pool:  # teardown.js:95-102: the DID pool is always kept
            number = ((config.get("openai") or {}).get("dial_in") or {}).get("number")
            keep_always.append({"what": "did_pool", "name": number, "id": pool, "reason": "pool"})
    return list(steps.values()), keep_always


class LiveOrg:
    """The org's objects by id ({"name": ...}; a DID pool also {"start", "end"}; a flow may list
    its `consumers` as {"id", "name"} rows, which Genesys keeps listing once deleted; a trunk may
    list its `references` as the dependency scan reports them), and what the bundled commands
    answer about them. `busy` holds how many teardown --confirm-delete runs fail on an object
    still listed as consumed by one deleted a moment before (the real org's lag)."""

    def __init__(self, objects: dict[str, dict]) -> None:
        self.objects = copy.deepcopy(objects)
        self.logged: list[str] = []  # what teardown deleted: its teardown-log.json
        self.busy: dict[str, int] = {}
        # a call route whose number is tied to it by ownership, by route id to the DID pool id:
        # delete-route refuses it while that pool is in the org (gc-call-routing.js:839-855),
        # and teardown unroutes only the numbers the route's own dnis lists
        self.owned_by: dict[str, str] = {}

    def teardown(self, workspace: Path, args: tuple[str, ...]) -> dict:
        slugs = args[args.index("--slug") + 1].split(",")
        paths = {s: workspace / ".ava-lifecycle" / s / "voice-uat" / "config.json" for s in slugs}
        missing = [slug for slug, path in paths.items() if not path.is_file()]
        if missing:  # teardown.js:69
            return {"ok": False, "error": {"code": "NO_CONFIG", "message": f"No config: {missing}"}}
        entries = [(slug, json.loads(path.read_text())) for slug, path in paths.items()]
        if "--verify" in args:
            if not self.logged:
                return {"ok": False, "error": {"code": "NO_TEARDOWN_LOG", "message": "no log"}}
            still = [{"id": i, "what": "x"} for i in self.logged if i in self.objects]
            return {"ok": not still, "all_gone": not still, "still_present": still}
        steps, keep_always = targets(entries)
        rows = sorted(map(self._resolve, steps), key=lambda r: KIND_ORDER.index(r["kind"]))
        if "--confirm-delete" not in args:
            return self._plan(rows, keep_always)
        return self._torn(rows, entries, paths)

    def _resolve(self, step: dict) -> dict:
        """teardown.js:182-213 resolveTeardown: gone, kept (keepReason, or a live name that is not
        a Voice UAT one: `if (!HARNESS_NAME.test(name || ''))`), else delete."""
        body = self.objects.get(step["id"])
        name = body["name"] if body else step["expected"]
        row = {"kind": step["kind"], "what": LABELS[step["kind"]], "id": step["id"], "name": name}
        row["used_by"] = step["slugs"]
        if body is None:
            return {**row, "decision": "already_gone"}
        if step["keep"]:
            return {**row, "decision": "keep", "reason": step["keep"]}
        if not HARNESS_NAME.match(name or ""):
            return {**row, "decision": "keep", "reason": f'live name "{name}" is not a Voice UAT'}
        return {**row, "decision": "delete"}

    @staticmethod
    def _plan(rows: list[dict], keep_always: list[dict]) -> dict:
        def pick(decision):
            return [r for r in rows if r["decision"] == decision]

        return {
            "ok": True,
            "dryRun": True,
            "would_delete": pick("delete"),
            "already_gone": pick("already_gone"),
            "keep": [*pick("keep"), *keep_always],
            "blocked": [],
        }

    def _refused(self, row: dict) -> str | None:
        """Why the sibling delete teardown runs for a row fails (teardown.js siblingCommand sends
        the three confirmations and never --force or --allow-consumers), None when it applies."""
        if self.busy.get(row["id"], 0) > 0:
            self.busy[row["id"]] -= 1
            return USED_BY.format(name=row["name"], n=1)
        pool = self.owned_by.get(row["id"])
        if row["kind"] == "call_route" and pool in self.objects:
            number = self.objects[pool].get("start")
            return (
                f"Refusing to delete a route that still has inbound numbers ({number}); "
                "unroute first."
            )
        references = self.objects[row["id"]].get("references") or []
        if row["kind"] == "trunk_base" and references:
            return REFERENCED.format(name=row["name"], n=len(references))
        return None

    def _torn(self, rows: list[dict], entries: list, paths: dict) -> dict:
        deleted, failed = [], []
        for row in (r for r in rows if r["decision"] == "delete"):
            why = self._refused(row)
            if why is not None:  # voice-uat.js:1019: the failed row, with status and code
                failed.append({**row, "reason": why, "status": None, "code": None})
                continue
            self.objects.pop(row["id"])
            self.logged.append(row["id"])
            deleted.append(row)
        already = [r for r in rows if r["decision"] == "already_gone"]
        gone = {r["id"] for r in deleted + already}
        for slug, config in entries:  # teardown.js:340-360 decommissionConfig
            genesys = config.get("genesys") or {}
            for kind in ("call_route", "inbound_flow", "bot_flow", "evaluation_schema"):
                if (genesys.get(kind) or {}).get("id") in gone:
                    genesys[kind]["id"] = None
            if (genesys.get("trunk") or {}).get("trunk_base_id") in gone:
                genesys["trunk"]["trunk_base_id"] = None
            paths[slug].write_text(json.dumps(config))
        return {
            "ok": not failed,  # voice-uat.js:1014
            "deleted": deleted,
            "already_gone": already,
            "kept": [r for r in rows if r["decision"] == "keep"],
            "failed": failed,
        }

    def flow_status(self, args: tuple[str, ...]) -> dict:
        flow_id = args[args.index("--flow-id") + 1]
        body = self.objects.get(flow_id)
        if body is None:
            return {"ok": False, "error": {"status": 410, "message": "architect.flow.deleted"}}
        return {"ok": True, "flow": {"id": flow_id, "name": body["name"], "type": "BOT"}}

    def consumers(self, body: dict) -> list[dict]:
        """A flow's consumers as dependency tracking lists them (gc-architect.js:103
        DEPENDENCY_FIELDS): a deleted one still listed, with `deleted` true."""
        return [
            {
                "id": row["id"],
                "name": row["name"],
                "type": row.get("type", "INBOUNDCALLFLOW"),
                "deleted": row["id"] not in self.objects,
                "version": "1.0",
                "updated": False,
            }
            for row in body.get("consumers") or []
        ]

    def flow_dependencies(self, args: tuple[str, ...]) -> dict:
        """gc-architect.js:2482-2507 flow-dependencies --direction consumers."""
        flow_id = args[args.index("--flow-id") + 1]
        body = self.objects.get(flow_id)
        if body is None:
            return {"ok": False, "error": {"status": 410, "message": "architect.flow.deleted"}}
        rows = self.consumers(body)
        return {
            "ok": True,
            "dryRun": False,
            "flow": {"id": flow_id, "name": body["name"], "type": "BOT"},
            "objectType": "BOTFLOW",
            "version": "1.0",
            "consumers": {"total": len(rows), "truncated": False, "entities": rows},
        }

    def get(self, args: tuple[str, ...]) -> dict:
        """gc-telephony get --resource did-pool|trunk-base --id: its summary (generic.js:280)."""
        object_id = args[args.index("--id") + 1]
        body = self.objects.get(object_id)
        if body is None:
            return {"ok": False, "error": {"status": 404, "message": "not found"}}
        summary = {"id": object_id, "name": body["name"], "state": "active"}
        if "start" in body:
            summary = {**summary, "startPhoneNumber": body["start"], "endPhoneNumber": body["end"]}
        return {"ok": True, "dryRun": False, "summary": summary}

    def delete(self, skill: str, args: tuple[str, ...]) -> dict:
        """A helper's delete: its plan without the confirmations, the delete with them; refused,
        even as a dry run, for a flow with a consumer listed and no --allow-consumers
        (gc-architect.js:1076), and with --confirm-apply for a trunk with references and no
        --force (generic.js:474)."""
        object_id = args[args.index("--id") + 1]
        body = self.objects.get(object_id)
        if body is None:
            return {"ok": False, "error": {"status": 404, "message": "not found"}}
        plan, refused = self._delete_plan(skill, args, object_id, body)
        if refused is not None:
            return {"ok": False, "error": {"name": "Error", "message": refused}}
        if "--confirm-delete" not in args:
            return {"ok": True, "dryRun": True, "plan": plan}
        self.objects.pop(object_id)
        return {"ok": True, "dryRun": False, "plan": plan}

    def _delete_plan(self, skill, args, object_id, body) -> tuple[dict, str | None]:
        before = {"id": object_id, "name": body["name"]}
        if "start" in body:
            before = {**before, "startPhoneNumber": body["start"], "endPhoneNumber": body["end"]}
        if skill == "gc-architect":
            consumers = self.consumers(body)
            if consumers and "--allow-consumers" not in args:
                return {}, USED_BY.format(name=body["name"], n=len(consumers))
            plan = {"method": "DELETE", "path": f"{FLOWS}/{object_id}", "before": before}
            return {**plan, "consumers": consumers}, None
        resource = args[args.index("--resource") + 1]
        plan = {"method": "DELETE", "path": f"{PATHS[resource]}/{object_id}", "before": before}
        if resource != "trunk-base":
            return plan, None
        references = body.get("references") or []
        scan = {"applicable": True, "references": references, "unreadable": [], "truncated": False}
        if references and "--confirm-apply" in args and "--force" not in args:
            return {}, REFERENCED.format(name=body["name"], n=len(references))
        return {**plan, "dependencies": {**scan, "note": SCANNED}}, None
