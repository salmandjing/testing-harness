"""What the voice tests share: the bundled voice CLI as a fake shaped like its real answers,
backed by a test org (voice_org_kit.py) whose teardown reads config.json as teardown.js does, and
by a round on disk (voice_round_kit.py) for the calls and the judging; the answers of a scan and
an enable; projects whose AVAs are named for a voice test, one with a golden test set and voice
testing on; the org's environment; a fake repo holding the bundle. Every org, id, name, key and
secret is invented."""

import copy
import dataclasses
import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path

from voice_org_kit import LiveOrg
from voice_round_kit import ROUND_COMMANDS, SPOKEN, Round, RoundOnDisk

from testing_harness import (
    cli,
    cli_voice,
    voice_audio,
    voice_cli,
    voice_config,
    voice_golden,
    voice_only,
    voice_setup,
)
from testing_harness.project import Org, Person, Project, load
from testing_harness.session import Session
from testing_harness.voice_cli import MAIN, VoiceRefused, node
from testing_harness.voice_config import (
    BOT_FLOW,
    CALL_ROUTE,
    DID_POOL,
    INBOUND_FLOW,
    OBJECTS,
    SCHEMA,
    TRUNK,
)

# Built at run time so no committed line looks like a credential to a scan.
CLIENT_ID = "c7i" + "Dw" * 12
SECRET = "Gk7" + "Rz" * 18
OPENAI_KEY = "sk-" + "proj-" + "Wm4v" * 8
TEST_KEY = "sk-" + "proj-" + "Tz9q" * 8
HELPERS = ("gc-telephony", "gc-call-routing", "gc-conversation-schemas", "gc-architect")
ORG_ID = "00000000-0000-4000-8000-0000000000ab"
AT = "2026-11-17T12:00:00Z"
ACTOR = Person(name="Sam", role="tester")
TOOLS = {"testing-harness": "test"}
ORG_NAME = "Example Test Org"
ORG = {"id": ORG_ID, "name": ORG_NAME}
OTHER_ORG_ID = "99999999-0000-4000-8000-000000000099"
DIVISION_ID = "dddddddd-0000-4000-8000-0000000000d1"
SITE = {"id": "eeeeeeee-0000-4000-8000-0000000000e1", "name": "Example Site", "managed": False}
CORE = {"id": "core-site", "name": "PureCloud Voice - AWS", "managed": True, "coreSite": True}
NUMBER = "+442079460121"
AVA_NAME = "Acme Orders"
AVA_NAMES = {"orders": AVA_NAME, "returns": "Acme Returns"}
AGENTS = {
    "orders": "0a0a0a0a-0000-4000-8000-0000000000a1",
    "returns": "0a0a0a0a-0000-4000-8000-0000000000a2",
}
VERSION = "3.0"
TOOL_NAMES = ("Clock", "Visit lookup")
TOOL_KEYS = {"da:visit-lookup": "Visit lookup", "da:clock": "Clock"}  # a check's key: its name
IDS = {key: f"aaaaaaaa-0000-4000-8000-00000000000{n}" for n, key in enumerate(OBJECTS, start=1)}
NAMES = {**voice_only.planned_names(AVA_NAME), DID_POOL: NUMBER}
# A second AVA of the project: its own objects, the org's one trunk and schema.
RETURNS_NUMBER = "+442079460122"
RETURNS_IDS = {
    **{key: f"bbbbbbbb-0000-4000-8000-00000000000{n}" for n, key in enumerate(OBJECTS, start=1)},
    TRUNK: IDS[TRUNK],
    SCHEMA: IDS[SCHEMA],
}
RETURNS_NAMES = {**voice_only.planned_names("Acme Returns"), DID_POOL: RETURNS_NUMBER}
END = ("Thanks for calling. Goodbye.", "Please hold while I transfer you.")
# What `init` writes (templates/voice-uat-config.example.json after init), trimmed to the blocks
# the voice modules read or write, with two keys of the bundled code's own that must survive.
INIT = {
    "schema_version": 1,
    "tester": {"vendor": "openai", "model": "gpt-live-1.1", "mode": "dial_in"},
    "ava": {
        "slug": "orders",
        "name": "Acme Orders",
        "agent_id": "<production AVA id>",
        "mode": "test_copy",
        "test_copy": {"name": "Acme Orders - Voice UAT", "agent_id": None},
        "voice_profile": "standard",
        "timezone": None,
    },
    "genesys": {
        "mcp_server": "<harness entry name>",
        "mcp_config": None,
        "org_id": "<org id confirmed with whoami>",
        "org_name": "<org name>",
        "division": {"id": "<division id>", "name": "Home"},
        "site": {"id": "<site id>", "name": "<site name>"},
        "language": "en-us",
        "tts": {"engine": None, "voice": None, "copied_from": None},
        "stt": {"engine": None},
        "greeting": None,
        "outbound_greeting": None,
        "initial_pause_ms": 0,
        "platform_end_phrases": [],
        "bot_settings": {
            "enable_barge_in": True,
            "no_inputs_timeout_seconds": 7,
            "no_input_apology": "<the bot flow's noInputApology text>",
        },
        "trunk": {"name": "Voice UAT - OpenAI dial-in", "trunk_base_id": None, "verified": False},
        "queue": None,
        "bot_flow": {
            "id": None,
            "name": "Voice UAT - Acme Orders Bot",
            "source": "template",
            "created_by_skill": True,
        },
        "inbound_flow": {"id": None, "name": "Voice UAT - Acme Orders Inbound (dial-in)"},
        "call_route": {"id": None, "name": "Voice UAT - Acme Orders dial-in", "did_pool_id": None},
        "evaluation_store": {"mode": "api"},
        "evaluation_schema": {"id": None, "name": "Voice UAT Evaluation"},
        "number_plan": {"classification": "Voice UAT OpenAI"},
    },
    "openai": {"numbers": {"first": "+442079460110", "count": 10}, "dial_in": {"number": None}},
    "runner": {"lanes": 4},
}
# The golden test set of AVA orders: five voice scenarios, UAT-01 (s-visit-time, which uses the
# lookup), UAT-02 (s-move-escalates), UAT-03 (s-visit-fee), and the extras UAT-901 and UAT-902
# built from UAT-01. Its suite on disk also holds one optional extra, UAT-906 (UAT-01's and
# UAT-02's requests in one breath), which no run plays unless named (--also); its lookup carries
# no input the caller says, so it offers no UAT-903 to UAT-905.
ASK = "My visit code is V-7. When is my visit?"
FEE = "Is the fee the same as last time?"
THANKS = "Thanks, that is all I needed."
MOVE = "I need to move my visit to Friday."
GOLDEN = {
    "company": "Acme",
    "about": "Tells a caller when their clinic visit is and what it costs.",
    "scenarios": [
        {
            "id": "s-visit-time",
            "caller": [ASK, FEE, THANKS],
            "expect": [{"tool": "Visit lookup"}, "The agent says what the visit costs"],
        },
        {"id": "s-move-escalates", "caller": [MOVE], "expect": [{"transfers": True}]},
        {
            "id": "s-visit-fee",
            "caller": ["What is the fee for visit V-7?"],
            "expect": [{"says": "40"}],
        },
    ],
}
VOICE_IDS = ("UAT-01", "UAT-02", "UAT-03", "UAT-901", "UAT-902")
SUITE_IDS = (*VOICE_IDS, "UAT-906")
NOT_FOUND_YET = (
    "applied, but the new object could not be found by name yet; run dialin-setup again in a "
    "minute to pick it up"
)
NO_PERMISSION = (
    "Unable to perform the requested action. You are missing the following permission(s): "
    "[routing:callRoute:add:ffffffff-0000-4000-8000-0000000000f1]"
)

# --- the bundled CLI, faked --------------------------------------------------------------------

STEP_ORDER = (
    "trunk",
    "inbound_host",
    "did_pool",
    "evaluation_schema",
    "bot_flow",
    "inbound_flow",
    "call_route",
)
LABEL = {
    "trunk": "BYOC trunk (inbound from OpenAI)",
    "inbound_host": "Inbound SIP address GPT-Live dials",
    "did_pool": "Dial-in number and DID pool",
    "evaluation_schema": "Evaluation schema",
    "bot_flow": "UAT bot flow (calls the AVA test copy)",
    "inbound_flow": "Inbound UAT flow (answers GPT-Live)",
    "call_route": "Call route (dial-in number to the inbound flow)",
}
STEP_OBJECT = voice_config.STEPS
HOST = "voiceuat00000000.byoc.use1.genesys.cloud"
# Where the bundled dialin-setup saves each id in config.json (config.after-enable.json).
SAVED_AT = {
    "trunk": ("genesys", "trunk", "trunk_base_id"),
    "did_pool": ("genesys", "call_route", "did_pool_id"),
    "evaluation_schema": ("genesys", "evaluation_schema", "id"),
    "bot_flow": ("genesys", "bot_flow", "id"),
    "inbound_flow": ("genesys", "inbound_flow", "id"),
    "call_route": ("genesys", "call_route", "id"),
}


def _step(key, action, result=None, reason=None, *, with_id=True, ids=IDS, names=NAMES) -> dict:
    name = HOST if key == "inbound_host" else names[STEP_OBJECT[key]]
    step = {"step": key, "label": LABEL[key], "action": action, "name": name}
    step["detail"] = f"{LABEL[key]}: what it does"
    if with_id and key in STEP_OBJECT:
        step["id"] = ids[STEP_OBJECT[key]]
    return {
        **step,
        **({"result": result} if result else {}),
        **({"reason": reason} if reason else {}),
    }


def _dry(ids=IDS, names=NAMES, **actions) -> dict:
    """dialin-setup's dry run: every object to create unless `actions` says otherwise."""
    steps = []
    for key in STEP_ORDER:
        action = actions.get(key, "set" if key == "inbound_host" else "create")
        steps.append(_step(key, action, with_id=action in ("ok", "reuse"), ids=ids, names=names))
    ok = all(step["action"] != "blocked" for step in steps)
    number = names[DID_POOL]
    return {"ok": ok, "dryRun": True, "org": ORG, "dial_in_number": number, "steps": steps}


def _applied(stop=None, reason=None, *, saved=False, ids=IDS, names=NAMES, **kept) -> dict:
    """An apply run: each step made (or `kept` with that action) up to `stop`, which failed (after
    its write and with its id saved when `saved`, as a verify that failed)."""
    steps = []
    for at, key in enumerate(STEP_ORDER):
        if stop is not None and at > STEP_ORDER.index(stop):
            steps.append(_step(key, "create", with_id=False, ids=ids, names=names))
        elif key == stop:
            steps.append(
                _step(key, "create", "failed", reason, with_id=saved, ids=ids, names=names)
            )
        elif key == "inbound_host":
            steps.append(_step(key, "set", "saved", with_id=False, ids=ids, names=names))
        elif key in kept:
            steps.append(_step(key, kept[key], "kept", ids=ids, names=names))
        else:
            steps.append(_step(key, "create", "created", ids=ids, names=names))
    answer = {"ok": stop is None, "dryRun": False, "org": ORG, "dial_in_number": names[DID_POOL]}
    answer["steps"] = steps
    if stop is None:
        return {**answer, "gc_check": {"ready": True, "errors": 0, "failing": []}}
    return {**answer, "stopped_at": stop, "next": f"Stopped at {stop}: {reason}"}


EVERY_STEP_KEPT = {key: "ok" for key in STEP_OBJECT}
READY = {"ok": True, "org": ORG, "ready": True, "errors": 0, "warnings": 0, "checks": []}
SCAN = {
    (MAIN, "doctor"): {"ok": True, "problems": [], "warnings": []},
    (MAIN, "whoami"): {"ok": True, "entry": voice_cli.ENTRY, "region": "us_east_1", "org": ORG},
    ("gc-telephony", "trunk-types"): {
        "ok": True,
        "trunkTypes": [
            {"id": "mb-1", "name": "BYOC Carrier", "profile": "byoc-carrier"},
            {"id": "mb-2", "name": "External SIP", "profile": "premises-sip"},
        ],
    },
    ("gc-telephony", "list"): {"ok": True, "entities": [SITE, CORE]},
}


def _exported(flow_id, name) -> dict:
    flow = {"id": flow_id, "name": name, "division.id": DIVISION_ID, "division.name": "Flows"}
    return {"ok": True, "dryRun": False, "flow": flow, "format": "yaml"}


ENABLE = {
    **SCAN,
    (MAIN, "init"): {"ok": True, "created": ["config.json", "suite.json"]},
    # asked only when the call route must go in the flows' division: the inbound flow's export
    ("gc-architect", "flow-export"): _exported(IDS[INBOUND_FLOW], NAMES[INBOUND_FLOW]),
    (MAIN, "dialin-setup"): [_dry(), _applied()],
    (MAIN, "gc-check"): READY,
}


def _instances(trunk_name: str) -> list[dict]:
    """The two trunk instances Genesys makes for a BYOC Cloud trunk, as the trunk base's
    dependency scan lists them (dependencies.js:101)."""
    uuids = ("cccccccc-0000-4000-8000-0000000000c1", "cccccccc-0000-4000-8000-0000000000c2")
    return [
        {"type": "trunk", "id": f"t-{n}", "name": f"{trunk_name} Trunk {uuid}", "edge": None}
        for n, uuid in enumerate(uuids, start=1)
    ]


def _live(ids=IDS, names=NAMES) -> dict[str, dict]:
    """One AVA's six objects as they stand in the org once enabled, as the real org held them:
    the inbound flow is the bot flow copy's consumer (listed still once deleted), and the trunk
    is referenced by its own two trunk instances."""
    objects = {ids[key]: {"name": names[key]} for key in OBJECTS if key != DID_POOL}
    inbound = {"id": ids[INBOUND_FLOW], "name": names[INBOUND_FLOW]}
    objects[ids[BOT_FLOW]] = {**objects[ids[BOT_FLOW]], "consumers": [inbound]}
    objects[ids[TRUNK]] = {**objects[ids[TRUNK]], "references": _instances(names[TRUNK])}
    number = names[DID_POOL]
    pool = {"name": f"Voice UAT - OpenAI dial-in {number}", "start": number, "end": number}
    return {**objects, ids[DID_POOL]: pool}


class FakeVoiceCli:
    """The voice runner: each (skill, command) answers from `answers` (a list consumed in order,
    its last answer repeating; an Exception raised; a callable called with the fake and the
    arguments), else from the test org `live`, else, for a run's commands, from the round on disk
    (fixtures/voice/voice_round_kit.py) as `round_script` says. init writes a config.json shaped
    like the bundled one, flow-export the line's flow to --out, and an applying dialin-setup saves
    each id it names in config.json (and puts what it created in the org), as the bundled commands
    do."""

    def __init__(
        self,
        answers: dict,
        workspace: Path,
        live: LiveOrg | None = None,
        round_script: Round | None = None,
    ) -> None:
        self.answers = {k: list(v) if isinstance(v, list) else [v] for k, v in answers.items()}
        self.workspace = workspace
        self.live = live if live is not None else LiveOrg({})
        self.round = RoundOnDisk(workspace, round_script or Round())
        self.calls: list[tuple[str, str, tuple[str, ...]]] = []
        self.limits: list[tuple[str, int, float]] = []  # each command's timeout and grace

    def run(
        self, skill: str, command: str, *args: str, timeout: int = 600, grace: float = 10
    ) -> dict:
        self.calls.append((skill, command, args))
        self.limits.append((command, timeout, grace))
        queue = self.answers.get((skill, command))
        if not queue:
            return self._from_org(skill, command, args)
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if callable(answer):
            answer = answer(self, args)
        if isinstance(answer, Exception):
            raise answer
        if command == "init":
            self._init(args)
        if command == "flow-export":
            Path(_arg(args, "--out")).write_text("inboundCall:\n  name: stand-in\n")
        if command == "dialin-setup" and "--confirm-apply" in args:
            self.save(_arg(args, "--slug"), answer)
        return copy.deepcopy(answer)

    def _from_org(self, skill: str, command: str, args: tuple[str, ...]) -> dict:
        if skill == MAIN and command in ROUND_COMMANDS:
            return self.round.answer(command, args)
        if (skill, command) == (MAIN, "teardown"):
            return self.live.teardown(self.workspace, args)
        if (skill, command) == ("gc-architect", "flow-status"):
            return self.live.flow_status(args)
        if (skill, command) == ("gc-architect", "flow-dependencies"):
            return self.live.flow_dependencies(args)
        if (skill, command) == ("gc-telephony", "get"):
            return self.live.get(args)
        if command == "delete" and skill in ("gc-architect", "gc-telephony"):
            return self.live.delete(skill, args)
        raise AssertionError(f"the fake has no answer for {skill} {command}")

    def config_path(self, slug: str = "orders") -> Path:
        return self.workspace / ".ava-lifecycle" / slug / "voice-uat" / "config.json"

    def _init(self, args) -> None:
        path = self.config_path(_arg(args, "--slug"))
        path.parent.mkdir(parents=True, exist_ok=True)
        config = copy.deepcopy(INIT)
        name = _arg(args, "--ava-name")
        config["ava"] = {**config["ava"], "name": name}
        planned = voice_config.init_names(name)  # what init names each flow and the route
        for block, key in (
            ("bot_flow", BOT_FLOW),
            ("inbound_flow", INBOUND_FLOW),
            ("call_route", CALL_ROUTE),
        ):
            config["genesys"][block]["name"] = planned[key]
        path.write_text(json.dumps(config))

    def save(self, slug: str, answer: dict) -> None:
        """What the bundled dialin-setup saves in config.json: each id a step holds, a step that
        failed after its write included (dialin-setup.js applyPlan saves before it verifies)."""
        path = self.config_path(slug)
        config = json.loads(path.read_text())
        for step in answer.get("steps", []):
            if not step.get("id") or step["step"] not in SAVED_AT:
                continue
            *parents, last = SAVED_AT[step["step"]]
            node = config
            for key in parents:
                node = node.setdefault(key, {})
            node[last] = step["id"]
            if step["step"] == "did_pool":
                config["openai"]["dial_in"]["number"] = answer["dial_in_number"]
            if step.get("action") == "create" and step["id"] not in self.live.objects:
                number = answer["dial_in_number"]
                pool = {"start": number, "end": number} if step["step"] == "did_pool" else {}
                self.live.objects[step["id"]] = {"name": step["name"], **pool}
        path.write_text(json.dumps(config))

    def commands(self) -> list[tuple[str, str]]:
        return [(skill, command) for skill, command, _ in self.calls]

    def args_of(self, skill: str, command: str) -> list[tuple[str, ...]]:
        return [args for s, c, args in self.calls if (s, c) == (skill, command)]

    def confirmed(self) -> list[tuple[str, str, tuple[str, ...]]]:
        flags = ("--confirm-apply", "--confirm-delete")
        return [call for call in self.calls if any(flag in call[2] for flag in flags)]


def _arg(args, flag: str) -> str:
    return args[args.index(flag) + 1]


def _crash_after_saving(*steps: str) -> Callable:
    """An apply answer that saves these steps' ids in config.json, as the bundled setup does
    when they are made, then crashes before it answers."""

    def answer(fake: FakeVoiceCli, args) -> Exception:
        made = _applied()
        made["steps"] = [step for step in made["steps"] if step["step"] in steps]
        fake.save(_arg(args, "--slug"), made)
        return voice_cli.VoiceCliError(MAIN, "dialin-setup", "did not answer with JSON: killed")

    return answer


# --- the org's reads and the session ----------------------------------------------------------


class Org_:
    """The org's two reads of an AVA: the AVA, then its ProductionReady version. With `flows`
    (the org's flows, each {id, name, type, publishedVersion}), its two flow listings too, as the
    org read tools answer them (org/tools/flows.py); without, a flow read fails the test."""

    def __init__(
        self,
        *,
        live: str | None = VERSION,
        tools=TOOL_NAMES,
        name=AVA_NAME,
        flows=None,
        inputs: dict | None = None,
        routes: list | None = None,
        role: str | None = None,
        tool_inputs: dict | None = None,
        access: dict | Exception | None = None,
        speech: dict | Exception | None = None,
    ) -> None:
        # what check_voice_access answers: every permission held by default
        self.access = access if access is not None else {
            "permissions": {"ready": True, "missing": [], "elsewhere": [], "division": "Home",
                            "unstated": []}
        }  # fmt: skip
        self.role = role  # the AVA's role text, which names who callers phone
        # what list_speech answers: one default engine of each kind, invented; an exception is
        # raised by the read, as a failing org read is
        self.speech = speech if speech is not None else {
            "ttsEngines": [{"name": "Example TTS", "isDefault": True}],
            "sttEngines": [{"name": "Example STT", "replacedBy": None}],
            "voices": None,
        }  # fmt: skip
        self.tool_inputs = dict(tool_inputs or {})  # tool name: the inputs the caller gives it
        self.live, self.tools, self.name, self.calls = live, tools, name, []
        # the org's call routes as list_call_routes answers them ({id, name, numbers}); none
        # by default. An exception here is raised by the read, as a failing org read is.
        self.routes = [] if routes is None else routes
        self.inputs = dict(inputs or {})  # the AVA's start inputs, name to type
        self.flows = None if flows is None else [dict(flow) for flow in flows]
        self.asked: list[tuple[str, dict]] = []

    def _listed(self, tool: str, args: dict) -> dict:
        if tool == "list_flows":
            kind = args.get("flowType")
            items = [flow for flow in self.flows if kind is None or flow["type"] == kind]
            return {"count": len(items), "total": len(items), "truncated": False, "items": items}
        flows = [flow for flow in self.flows if flow["type"] in ("bot", "digitalbot")]
        return {"flows": flows, "truncated": False}

    def __call__(self, tool: str, args: dict) -> dict:
        self.calls.append(tool)
        self.asked.append((tool, dict(args)))
        if self.flows is not None and tool in ("list_flows", "list_bot_flows"):
            return self._listed(tool, args)
        if tool == "check_voice_access":
            if isinstance(self.access, Exception):
                raise self.access
            return self.access
        if tool == "list_speech":
            if isinstance(self.speech, Exception):
                raise self.speech
            return self.speech
        if tool == "list_call_routes":
            if isinstance(self.routes, Exception):
                raise self.routes
            return {"routes": [dict(route) for route in self.routes], "count": len(self.routes)}
        pointer = {"version": self.live} if self.live else None
        if tool == "get_ava":
            return {
                "id": args["agentId"],
                "name": self.name,
                "latestProductionReadyVersion": pointer,
            }
        if tool == "get_latest_published_version":
            events = [
                {"type": "Guardrails", "message": "I can't help with that."},
                {"type": "UserExit", "message": END[0]},
                {"type": "Escalation", "message": END[1]},
            ]
            tools = [
                {
                    "name": name,
                    "inputs": [
                        {"targetName": given, "source": "User"}
                        for given in self.tool_inputs.get(name, ())
                    ]
                    + [{"targetName": "caller_phone", "source": "External"}],
                }
                for name in self.tools
            ]
            definition = {"tools": tools, "events": events}
            if self.role:
                definition["role"] = self.role
            if self.inputs:
                properties = [{"name": n, "type": k} for n, k in self.inputs.items()]
                given = {"name": "InputData", "direction": "AgentInput", "properties": properties}
                definition["types"] = [given]
            return {"version": self.live, "definition": definition,
                    "dateModified": "2026-12-08T18:26:55.897Z"}  # fmt: skip
        if tool == "whoami":
            return {"orgId": ORG_ID, "orgName": ORG_NAME}
        raise AssertionError(f"a voice command reads only the AVA: {tool} was called")


def _session(org, tmp_path, *, org_id: str = ORG_ID) -> Session:
    return Session(
        invoke=org,
        org="test",
        org_id=org_id,
        org_name=ORG_NAME,
        region="prod",
        actor=ACTOR,
        tools=TOOLS,
        state_dir=tmp_path,
    )


# --- the project ------------------------------------------------------------------------------


def _record(project: Project, stage: str, status: str = "pass", org: str = "test", **ev):
    """The project with one more record, as a command appends one."""
    after, _ = project.append(
        ava=ev.pop("ava", "orders"),
        org=org,
        stage=stage,
        passed=status == "pass",
        evidence=ev,
        at=AT,
        actor=ACTOR,
        tools=TOOLS,
    )
    return after


def _bare(purpose: str = "test") -> Project:
    """A project with its org and no AVA named yet."""
    return Project(
        id="ACME-2026-01", brand="Acme", orgs={"test": Org(purpose=purpose, org_id=ORG_ID)}
    )


def _aimed(
    project: Project,
    ava: str,
    *,
    version: str = VERSION,
    tools=TOOL_NAMES,
    inputs: dict | None = None,
) -> Project:
    """The project with `ava` named for a voice test, as voice-target records it (`inputs`: the
    AVA's start inputs, name to type)."""
    named = project.with_ava(ava, AVA_NAMES[ava])
    return _record(
        named,
        voice_only.VOICE_TARGET_STAGE,
        ava=ava,
        agentId=AGENTS[ava],
        agentName=AVA_NAMES[ava],
        version=version,
        tools=sorted(tools),
        endPhrases=list(END),
        orgId=ORG_ID,
        inputs=dict(inputs or {}),
    )


def _project(purpose: str = "test", *, avas=("orders",)) -> Project:
    """A project whose AVAs are each named for a voice test in its org."""
    project = _bare(purpose)
    for ava in avas:
        project = _aimed(project, ava)
    return project


def _set_up(
    project,
    status="pass",
    *,
    created=OBJECTS,
    objects=None,
    ava="orders",
    names=None,
    org_id=ORG_ID,
    **more,
) -> Project:
    """A Voice setup record, as enable writes one (`more`: further evidence, as `line`)."""
    names = dict(NAMES if names is None else names)
    return _record(
        project,
        voice_setup.VOICE_SETUP_STAGE,
        status=status,
        ava=ava,
        summary="Voice testing on in test",
        orgId=org_id,
        site=SITE["name"],
        number=names[DID_POOL],
        objects=dict(IDS if objects is None else objects),
        names=names,
        created=list(created),
        **more,
    )


def _cleaned(project, status="pass", ava="orders", deleted_ids=()) -> Project:
    return _record(
        project,
        voice_setup.VOICE_CLEANUP_STAGE,
        status=status,
        ava=ava,
        deleted=[],
        left=[],
        deletedIds=list(deleted_ids),
        summary="x",
    )


def _golden_file(folder: Path, data: dict | None = None, ava: str = "orders") -> Path:
    """The AVA's golden test set, kept in the project folder as voice-golden keeps it."""
    file = voice_golden.path(folder, ava)
    file.parent.mkdir(exist_ok=True)
    file.write_text(json.dumps(GOLDEN if data is None else data))
    return file


def _as_golden(scenarios) -> dict:
    """A golden test set holding these scenarios (scenarios.Scenario), each check written as a
    test set writes it: a tool by the name the AVA gives it, a transfer, a text said; any other
    check as a sentence judged from the call."""
    kinds = {"says": "says", "does_not_say": "neverSays"}
    held = []
    for scenario in scenarios:
        expect: list = []
        for check in scenario.expectations:
            if check.kind == "calls_tool":
                named = {"tool": TOOL_KEYS[check.tool]}
                expect.append({**named, "inputs": dict(check.inputs)} if check.inputs else named)
            elif check.kind == "escalates":
                expect.append({"transfers": True})
            elif check.kind in kinds and check.text:
                expect.append({kinds[check.kind]: check.text})
            else:
                expect.append(f"The agent meets the {check.kind} check of {check.criterion_id}")
        held.append({"id": scenario.id, "caller": list(scenario.turns), "expect": expect})
    return {**GOLDEN, "scenarios": held}


def _voice_project(
    folder: Path | None = None, *, enabled: bool = True, golden=None, purpose="test", scenarios=None
):
    """AVA orders named for a voice test in the test org, with voice testing on there unless
    `enabled` is False. With `folder`, its golden test set is kept in the project folder: GOLDEN,
    or `golden`, or one holding `scenarios` (_as_golden)."""
    project = _project(purpose)
    if scenarios is not None:
        golden = _as_golden(scenarios)
    if folder is not None:
        _golden_file(folder, golden)
    return _set_up(project) if enabled else project


def _workspace(folder, *, org_id=ORG_ID, slug="orders", ids=IDS, names=NAMES) -> Path:
    """The AVA's config.json as an enable left it (every id saved, in this org), without the
    marks voice-cleanup writes."""
    path = folder / voice_cli.WORKSPACE / ".ava-lifecycle" / slug / "voice-uat" / "config.json"
    path.parent.mkdir(parents=True)
    config = copy.deepcopy(INIT)
    config["ava"]["mode"] = "direct"
    config["genesys"]["org_id"] = org_id
    config["genesys"]["bot_flow"] = {"name": names[BOT_FLOW], "source": "template"}
    config["genesys"]["bot_flow"]["created_by_skill"] = True
    for step, (*parents, last) in SAVED_AT.items():
        node = config
        for key in parents:
            node = node[key]
        node[last] = ids[STEP_OBJECT[step]]
    config["openai"]["dial_in"]["number"] = names[DID_POOL]
    path.write_text(json.dumps(config))
    return path


# --- the environment and the calls ------------------------------------------------------------


def _launch(monkeypatch) -> None:
    """The org's credentials in the environment, with a node on the path and no ffmpeg (each
    recording is copied as its WAV, whatever this machine has installed)."""
    monkeypatch.setenv("GENESYS_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("GENESYS_CLIENT_SECRET", SECRET)
    monkeypatch.setenv("AVA_HABITAT", "prod")
    monkeypatch.delenv(voice_only.FLOW_DIVISION, raising=False)
    monkeypatch.setattr(voice_cli, "node", lambda *args, **kwargs: "/opt/node/bin/node")
    monkeypatch.setattr(voice_audio, "converter", lambda: None)


def _clone(tmp_path) -> Path:
    """A repo root with the bundled CLI's entry point and an owner-only openai.env."""
    clone = tmp_path / "clone"
    script = clone / "vendor" / "voice-uat" / MAIN / "scripts" / "voice-uat.js"
    script.parent.mkdir(parents=True)
    script.write_text("// stand-in\n")
    key = clone / voice_cli.OPENAI_ENV
    key.write_text(f"API Key: {OPENAI_KEY}\n")
    key.chmod(0o600)
    return clone


def write_key(root: Path, text: str, mode: int = 0o600) -> Path:
    path = root / "openai.env"
    path.write_text(text)
    path.chmod(mode)
    return path


def make_clone(tmp_path: Path) -> Path:
    """A fake repo root: the bundle's five scripts (empty) and an owner-only openai.env."""
    clone = tmp_path / "clone"
    scripts = clone / "vendor" / "voice-uat" / MAIN / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "voice-uat.js").write_text("")
    for helper in HELPERS:
        folder = clone / "vendor" / "voice-uat" / helper / "scripts"
        folder.mkdir(parents=True)
        (folder / f"{helper}.js").write_text("")
    write_key(clone, f"API Key: {TEST_KEY}\n")
    return clone


def node_ready() -> bool:
    """Whether Node 22 or newer is on the PATH, for the tests that run the bundled CLI."""
    if shutil.which("node") is None:
        return False
    try:
        node()
    except VoiceRefused:
        return False
    return True


def _project_folder(tmp_path, *, golden: bool = True) -> Path:
    """A project folder, with AVA orders' golden test set kept in it unless `golden` is False."""
    project_folder = tmp_path / "ACME-2026-01"
    project_folder.mkdir()
    if golden:
        _golden_file(project_folder)
    return project_folder


# A voice test's progress line, stamped with the time since the run began (voice_progress).
PROGRESS = re.compile(r"\[\d+:\d{2}\] ")


def _out(capsys) -> str:
    """What the test printed, holding neither secret, the OpenAI key nor a word said on a call.
    A voice test's progress lines are checked with the rest and must be on stderr only; they are
    then left out of what is returned, so a test reads the result as it was printed before them."""
    said = capsys.readouterr()
    text = said.out + said.err
    for secret in (CLIENT_ID, SECRET, OPENAI_KEY, SPOKEN):
        assert secret not in text
    assert not any(PROGRESS.match(line) for line in said.out.splitlines())
    err = [line for line in said.err.splitlines(keepends=True) if not PROGRESS.match(line)]
    return said.out + "".join(err)


def _fake(folder, answers=None, live=None, round_script=None) -> FakeVoiceCli:
    answers = ENABLE if answers is None else answers
    workspace = folder / voice_cli.WORKSPACE
    return FakeVoiceCli(answers, workspace, LiveOrg(live or {}), round_script)


def _run_fake(folder, round_script=None, **answers) -> FakeVoiceCli:
    """The voice runner of a voice test: every round command answered from the round on disk as
    `round_script` says, unless `answers` (keyed by the main CLI's command) says otherwise."""
    keyed = {(MAIN, command.replace("_", "-")): answer for command, answer in answers.items()}
    return _fake(folder, keyed, round_script=round_script)


def _scan(project, fake, root, tmp_path, site=None, *, org=None, **line):
    """The scan; `line` holds the existing flow options (inbound_flow, bot_flow), when any."""
    session = _session(org if org is not None else Org_(), tmp_path)
    return voice_setup.scan(project, "orders", session, fake, root=root, site=site, **line)


def _enable(project, fake, root, folder, tmp_path, waits=None, *, ava="orders", org=None, **line):
    session = _session(org if org is not None else Org_(), tmp_path)
    sleep = (waits if waits is not None else []).append
    return voice_setup.enable(
        project,
        ava,
        session,
        fake,
        root=root,
        workspace=folder / voice_cli.WORKSPACE,
        site=None,
        at=AT,
        sleep=sleep,
        **line,
    )


def _cleanup(project, fake, folder, tmp_path, *, ava=None, org_id=ORG_ID, waits=None):
    session = _session(Org_(), tmp_path)
    if org_id != ORG_ID:
        session = dataclasses.replace(session, org_id=org_id)
    workspace = folder / voice_cli.WORKSPACE
    return voice_setup.cleanup(
        project,
        session,
        fake,
        workspace=workspace,
        at=AT,
        ava=ava,
        sleep=(waits if waits is not None else []).append,
    )


def _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv, org=None) -> int:
    """One command line run on the project in `folder`, with the bundled CLI and the org faked."""
    path = folder / "project.json"
    if project is not None:
        path.write_text(json.dumps(project.to_dict()))
    reads = org if org is not None else Org_()
    monkeypatch.setattr(cli_voice, "_runner", lambda ctx, session: fake)
    monkeypatch.setattr(cli_voice, "_session", lambda ctx, key: _session(reads, tmp_path / "state"))
    monkeypatch.setattr(cli_voice, "ROOT", root)
    monkeypatch.setattr(cli, "now", lambda: AT)
    return cli.main([str(path), *argv])


def _written(folder) -> Project:
    return load(folder / "project.json")


def _listing(folder) -> list[str]:
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*"))
