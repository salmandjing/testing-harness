"""The bundled voice CLI's config.json as voice-enable fills and reads it. `init` writes the file
with placeholders; `filled` sets what the dial-in path needs (the AVA, the org, the site and the
test line's speech settings, and nothing else); the bundled dialin-setup then saves each org
object's id in it as the object exists. object_ids and object_names read those six objects back
from where the bundled code saves them (lib/dialin-setup.js). Pure: dicts in, new dicts out, no
file, no org.

A line can also run through an inbound flow that is already in the org (`on_existing`): config.json
then names that flow and its bot flow by id, marked as not this tool's, so the bundled dialin-setup
keeps both as they are and creates only the rest. `hidden` takes their ids out of the config.json
the bundled teardown reads, so it cannot reach them; `shown` puts them back."""

from __future__ import annotations

import copy
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from testing_harness.voice_cli import ENTRY

TRUNK = "trunk"
DID_POOL = "didPool"
SCHEMA = "schema"
BOT_FLOW = "botFlow"
INBOUND_FLOW = "inboundFlow"
CALL_ROUTE = "callRoute"
OBJECTS = (TRUNK, DID_POOL, SCHEMA, BOT_FLOW, INBOUND_FLOW, CALL_ROUTE)
LABELS = {
    TRUNK: "BYOC trunk",
    DID_POOL: "DID pool",
    SCHEMA: "conversation schema",
    BOT_FLOW: "bot flow",
    INBOUND_FLOW: "inbound flow",
    CALL_ROUTE: "call route",
}
# dialin-setup's own key for each object's step: the `step` of each step it prints (stepView).
STEPS = {
    "trunk": TRUNK,
    "did_pool": DID_POOL,
    "evaluation_schema": SCHEMA,
    "bot_flow": BOT_FLOW,
    "inbound_flow": INBOUND_FLOW,
    "call_route": CALL_ROUTE,
}
# The bundled naming: the trunk is one per org (tester-config.js DIAL_IN_TRUNK_NAME), the schema
# one per org (dialin-setup.js planSchema), and the number the first free one of ten fictional UK
# drama numbers from +442079460120 (DEFAULT_DIAL_IN_NUMBER, SPARE_DIAL_IN_NUMBERS).
TRUNK_NAME = "Voice UAT - OpenAI dial-in"
SCHEMA_NAME = "Voice UAT Evaluation"
NUMBER_RANGE = "a fictional number from +44 20 7946 012x"
_INIT_CUT = 40  # the bundled init cuts the AVA's name to this many characters, mid-word
# A new line's flows and route are named after the AVA's whole name, cut at a word only past this
# many characters, which keeps the longest name (an existing-flow route) under 100 characters.
_NAME_CAP = 50
_TRAILING = " -\u2013\u2014,;:&/(+"  # what a cut name must not end on
# A line on a flow that is already in the org: what its bot flow's `source` says in config.json,
# and how its call route is named, apart from a template line's ("Voice UAT (standalone) - ...").
# The name starts "Voice UAT", which the bundled teardown asks of what it deletes (teardown.js:10).
EXISTING = "existing"
_EXISTING_PREFIX = "Voice UAT (existing flow) - "


@dataclass(frozen=True)
class LineSettings:
    """How the test line sounds: its language, its text-to-speech engine and voice, its
    speech-to-text engine, its greeting, whether a caller can interrupt, and how many seconds of
    silence it waits before it prompts again. None where the platform's default applies."""

    division: str | None
    language: str
    tts_engine: str | None
    tts_voice: str | None
    stt_engine: str | None
    greeting: str | None
    barge_in: bool
    no_input_seconds: int | None
    # the bot flow's re-prompt apologies in the line's language (vendor edit 11); None: English
    apologies: Mapping[str, str] | None = None


# Where config.json holds each object's id and name (a real config after enabling).
_ID_AT = {
    TRUNK: ("genesys", "trunk", "trunk_base_id"),
    DID_POOL: ("genesys", "call_route", "did_pool_id"),
    SCHEMA: ("genesys", "evaluation_schema", "id"),
    BOT_FLOW: ("genesys", "bot_flow", "id"),
    INBOUND_FLOW: ("genesys", "inbound_flow", "id"),
    CALL_ROUTE: ("genesys", "call_route", "id"),
}
_NAME_AT = {
    TRUNK: ("genesys", "trunk", "name"),
    DID_POOL: ("openai", "dial_in", "number"),
    SCHEMA: ("genesys", "evaluation_schema", "name"),
    BOT_FLOW: ("genesys", "bot_flow", "name"),
    INBOUND_FLOW: ("genesys", "inbound_flow", "name"),
    CALL_ROUTE: ("genesys", "call_route", "name"),
}
# The blocks the bundled teardown keeps when they say `reused: true` (teardown.js notOwned). It
# never deletes the DID pool and, in direct mode, the bot flow, and cannot delete a BYOC Cloud
# trunk (for_cleanup marks it kept): voice-cleanup deletes those three.
_TORN_DOWN = {
    TRUNK: ("genesys", "trunk"),
    SCHEMA: ("genesys", "evaluation_schema"),
    INBOUND_FLOW: ("genesys", "inbound_flow"),
    CALL_ROUTE: ("genesys", "call_route"),
}


def filled(
    config: dict,
    *,
    agent_id: str,
    org_id: str,
    org_name: str,
    division: dict,
    site: dict,
    settings: LineSettings,
    end_phrases: Sequence[str],
) -> dict:
    """The workspace config.json `init` wrote, with everything the bundled dialin-setup needs:
    a new dict, the input untouched. The credentials path stays unset (each command gets a temp
    file, so a saved path would go stale). The caller sets where the bot flow comes from
    (voice_only.config: the bundled template)."""
    base = copy.deepcopy(dict(config))
    genesys = _block(base, "genesys")
    return {
        **base,
        "ava": {
            **_block(base, "ava"),
            "agent_id": agent_id,
            "mode": "direct",  # the published AVA itself, no test copy
            "test_copy": {"name": None, "agent_id": None},
        },
        "genesys": {
            **genesys,
            "mcp_server": ENTRY,
            "mcp_config": None,
            "org_id": org_id,
            "org_name": org_name,
            "division": {"id": division["id"], "name": division["name"]},
            "site": {"id": site["id"], "name": site["name"]},
            **_speech(settings, end_phrases),
            "queue": None,  # a transfer is announced ("Escalation reached"), not made
            "bot_flow": {
                "id": None,
                "name": _block(genesys, "bot_flow").get("name"),
                "source": "template",  # rendered by the bundled dialin-setup
                "created_by_skill": True,
            },
        },
    }


def _speech(settings: LineSettings, end_phrases: Sequence[str]) -> dict:
    """The genesys fields that set how the test line sounds, and that it ends as the AVA does."""
    return {
        "language": settings.language,
        "tts": {
            "engine": settings.tts_engine,
            "voice": settings.tts_voice,
            "copied_from": None,
        },
        "stt": {"engine": settings.stt_engine},
        "greeting": None,
        "outbound_greeting": settings.greeting,
        "platform_end_phrases": list(end_phrases),
        # They are the AVA's own exit and transfer messages, from its definition: the caller's
        # hang-up and the close point read them, and the judge hears them as the AVA's words
        # (vendor/voice-uat/README.md, edit 14).
        "end_phrases_are_ava": True,
        "bot_settings": {
            "enable_barge_in": settings.barge_in,
            "no_inputs_timeout_seconds": settings.no_input_seconds,
            "no_input_apology": None,
            "apologies": dict(settings.apologies) if settings.apologies else None,
        },
    }


def object_ids(config: dict) -> dict[str, str | None]:
    """The six org objects' ids as the bundled CLI saved them in config.json, keyed by OBJECTS:
    None for one not saved yet (or a template placeholder)."""
    return {key: _configured(_at(config, path)) for key, path in _ID_AT.items()}


def object_names(config: dict) -> dict[str, str | None]:
    """The six objects' names from config.json (the DID pool's is its number), keyed by OBJECTS:
    None where the file holds none."""
    return {key: _configured(_at(config, path)) for key, path in _NAME_AT.items()}


def planned_names(ava_name: str) -> dict[str, str]:
    """The six objects' names enabling gives a new line for an AVA of this name: the AVA's whole
    name, cut at a word only when long (the DID pool's is the fictional range its number comes
    from). A line already made keeps the names it has (voice_only.config)."""
    return _names(_short(ava_name))


def init_names(ava_name: str) -> dict[str, str]:
    """The names the bundled init writes in config.json: the AVA's name cut at 40 characters,
    mid-word (tester-config.js avaShortName). A line made before 2026-12-11 has these."""
    return _names(_bare(ava_name)[:_INIT_CUT])


def _names(short: str) -> dict[str, str]:
    return {
        TRUNK: TRUNK_NAME,
        DID_POOL: NUMBER_RANGE,
        SCHEMA: SCHEMA_NAME,
        BOT_FLOW: f"Voice UAT - {short} Bot",
        INBOUND_FLOW: f"Voice UAT - {short} Inbound (dial-in)",
        CALL_ROUTE: f"Voice UAT - {short} dial-in",
    }


def existing_route_name(ava_name: str, inbound_flow_id: str = "") -> str:
    """The call route's name for a line on a flow that is already in the org. It ends with the
    start of the inbound flow's id, so two lines for one AVA through different flows never ask
    for the same name."""
    mark = f" {inbound_flow_id[:8]}" if inbound_flow_id else ""
    return f"{_EXISTING_PREFIX}{_short(ava_name)} dial-in{mark}"


def on_existing(config: dict, *, inbound: Mapping, bot: Mapping, route_name: str) -> dict:
    """config.json for a line through flows that are already in the org (`inbound`, `bot`: each
    {"id", "name"}). Both are named by id, so the bundled dialin-setup plans each as there and
    writes neither (dialin-setup.js planFlow), and marked as not this tool's, so the bundled
    teardown keeps both (teardown.js:74 `notOwned`; the bot flow by `created_by_skill: false`).
    The call route keeps its id only when config.json was already on this inbound flow (a setup
    that resumes); else it is a new route under `route_name`. A new dict."""
    genesys = _block(config, "genesys")
    route = _block(genesys, "call_route")
    resumed = (
        _block(genesys, "bot_flow").get("source") == EXISTING
        and _block(genesys, "inbound_flow").get("id") == inbound["id"]
    )
    if not resumed:
        route = {**route, "id": None, "name": route_name}
    return {
        **copy.deepcopy(dict(config)),
        "genesys": {
            **copy.deepcopy(genesys),
            "bot_flow": {
                "id": bot["id"],
                "name": bot["name"],
                "source": EXISTING,
                "created_by_skill": False,
            },
            "inbound_flow": {
                "id": inbound["id"],
                "name": inbound["name"],
                "reused": True,
                "created_by_skill": False,
            },
            "call_route": route,
        },
    }


def off_existing(config: dict, names: Mapping[str, str]) -> dict:
    """config.json for a template line when it was last on flows already in the org: the two flows
    and the route as `init` writes them, under `names` and with no id, so the bundled setup never
    takes your flows for the template's. Any other config.json is returned as it is."""
    genesys = _block(config, "genesys")
    if _block(genesys, "bot_flow").get("source") != EXISTING:
        return config
    route = _block(genesys, "call_route")
    return {
        **config,
        "genesys": {
            **genesys,
            "bot_flow": {
                "id": None,
                "name": names[BOT_FLOW],
                "source": "template",
                "created_by_skill": True,
            },
            "inbound_flow": {"id": None, "name": names[INBOUND_FLOW]},
            "call_route": {
                "id": None,
                "name": names[CALL_ROUTE],
                "did_pool_id": route.get("did_pool_id"),
            },
        },
    }


def hidden(config: dict, ids: Collection[str]) -> dict:
    """config.json without the id of a bot flow or an inbound flow in `ids`: the bundled teardown
    plans only an object whose id config.json holds (teardown.js:83), so it cannot read, list or
    delete a flow hidden here, whatever the rest of the file says. A new dict."""
    out = copy.deepcopy(dict(config))
    for key in (BOT_FLOW, INBOUND_FLOW):
        if object_ids(out)[key] in ids:
            out = _with(out, _ID_AT[key], None)
    return out


def shown(config: dict, flows: Mapping[str, str]) -> dict:
    """config.json with the ids `hidden` took out put back (`flows`: BOT_FLOW and INBOUND_FLOW to
    their ids), only where it holds none now. A new dict."""
    out = copy.deepcopy(dict(config))
    for key in (BOT_FLOW, INBOUND_FLOW):
        if key in flows and _at(out, _ID_AT[key]) is None and _block_at(out, _ID_AT[key][:-1]):
            out = _with(out, _ID_AT[key], flows[key])
    return out


def _bare(ava_name: str) -> str:
    return re.sub(r"\s+AVA\Z", "", ava_name, flags=re.IGNORECASE)


def _short(ava_name: str) -> str:
    """The AVA's name for a new line's flow and route names: whole, without a trailing "AVA";
    past _NAME_CAP characters cut at the last word that fits, never ending on a separator, and
    cut at the cap only when there is no word to cut at."""
    name = _bare(ava_name).strip()
    if len(name) <= _NAME_CAP:
        return name
    head = name[: _NAME_CAP + 1]
    cut = head.rsplit(" ", 1)[0] if " " in head else name[:_NAME_CAP]
    return cut.rstrip(_TRAILING) or name[:_NAME_CAP]


def for_teardown(config: dict, deletable: Collection[str]) -> dict:
    """config.json as the bundled teardown must read it. Of the four objects it deletes (trunk,
    schema, inbound flow, call route), only one whose id is in `deletable` (what the project's
    records say this project created, and no other AVA of it still uses) stays deletable; every
    other one is marked `reused: true`, which teardown keeps (teardown.js:74, `notOwned`). The bot
    flow is marked `created_by_skill: false`, which teardown keeps too (teardown.js:104,
    `botOwned`): voice-cleanup deletes it itself, after reading its live name. A new dict."""
    out = copy.deepcopy(dict(config))
    ids = object_ids(out)
    for key, path in _TORN_DOWN.items():
        block = _block_at(out, path)
        if not ids[key]:
            continue
        if ids[key] in deletable:
            kept = {name: value for name, value in block.items() if name != "reused"}
            owned = {"created_by_skill": True} if block.get("created_by_skill") is False else {}
            out = _with(out, path, {**kept, **owned})
        else:
            out = _with(out, path, {**block, "reused": True})
    bot = _block_at(out, ("genesys", "bot_flow"))
    if bot:
        out = _with(out, ("genesys", "bot_flow"), {**bot, "created_by_skill": False})
    return out


def for_cleanup(config: dict, deletable: Collection[str]) -> dict:
    """config.json as voice-cleanup's teardown runs read it: for_teardown's marks, and the trunk
    marked `reused: true` whatever the records say, so teardown keeps it. A BYOC Cloud trunk's
    own trunk instances count as references, and teardown's delete never sends --force, so it
    can never delete one: voice-cleanup deletes it itself
    (voice_deletes), when the records allow. A new dict."""
    out = for_teardown(config, deletable)
    if not object_ids(out)[TRUNK]:
        return out
    return _with(out, _TORN_DOWN[TRUNK], {**_block_at(out, _TORN_DOWN[TRUNK]), "reused": True})


def rebuilt(
    org_id: str, slug: str, found: Mapping[str, tuple[str, str]], deletable: Collection[str]
) -> dict:
    """A config.json made from the project's records alone, for one teardown when the workspace's
    is gone: the org, and of the objects the records hold (`found`: OBJECTS key to (id, name)) the
    ones teardown plans, marked as for_cleanup marks them. No DID pool, site, number plan or
    AVA id, so teardown plans nothing else (teardown.js teardownTargets reads only these)."""
    out: dict = {
        "schema_version": 1,
        "rebuilt": "by voice-cleanup from the project's records, for one teardown",
        "ava": {"slug": slug, "mode": "direct"},
        "genesys": {"org_id": org_id},
    }
    for key in (TRUNK, SCHEMA, INBOUND_FLOW, CALL_ROUTE, BOT_FLOW):
        if key in found:
            object_id, name = found[key]
            out = _with(_with(out, _ID_AT[key], object_id), _NAME_AT[key], name)
    return for_cleanup(out, deletable)


def forgotten(config: dict, gone: Collection[str]) -> dict:
    """config.json without the ids of the bot flow, the DID pool and the trunk once
    voice-cleanup deleted them (`gone` holds ids), as teardown forgets what it deletes, so a later
    setup never records an object that is not there. A new dict."""
    out = copy.deepcopy(dict(config))
    for key in (BOT_FLOW, DID_POOL, TRUNK):
        if object_ids(out)[key] in gone:
            out = _with(out, _ID_AT[key], None)
    return out


def _block(node: Mapping, key: str) -> dict:
    value = node.get(key)
    return dict(value) if isinstance(value, Mapping) else {}


def _block_at(node: Mapping, path: tuple[str, ...]) -> dict:
    value = _at(node, path)
    return dict(value) if isinstance(value, Mapping) else {}


def _at(node: object, path: tuple[str, ...]) -> object:
    for key in path:
        if not isinstance(node, Mapping):
            return None
        node = node.get(key)
    return node


def _with(node: Mapping, path: tuple[str, ...], value: object) -> dict:
    """`node` with `value` at `path`, every dict along the path new."""
    head, *rest = path
    if not rest:
        return {**node, head: value}
    return {**node, head: _with(_block(node, head), tuple(rest), value)}


def _configured(value: object) -> str | None:
    """A value the bundled code reads as set: text that is not a "<...>" placeholder."""
    return value if isinstance(value, str) and value and not value.startswith("<") else None
