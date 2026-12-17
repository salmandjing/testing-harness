"""voice-enable (voice_setup): a scan that writes nothing and names everything missing in one
pass; the test line made in a test org through the bundled CLI, with the two stops it works
around retried once each, and a Voice setup record naming every object by id and which of them it
created. Refused in a production org before anything runs. The bundled CLI is a fake shaped like
its real answers (fixtures/voice/voice_kit.py); every org, id, name, key and secret is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json

import pytest
from voice_flow_kit import (
    EXISTING_ROUTE,
    MAIN_LINE,
    OWN_BOT,
    _bundled_setup_plan,
    _config,
    _enabled,
)
from voice_kit import (
    AGENTS,
    AVA_NAME,
    BOT_FLOW,
    CALL_ROUTE,
    CORE,
    DID_POOL,
    DIVISION_ID,
    ENABLE,
    END,
    EVERY_STEP_KEPT,
    IDS,
    INBOUND_FLOW,
    NAMES,
    NO_PERMISSION,
    NOT_FOUND_YET,
    NUMBER,
    OBJECTS,
    ORG_ID,
    ORG_NAME,
    OTHER_ORG_ID,
    READY,
    RETURNS_IDS,
    RETURNS_NAMES,
    SCAN,
    SCHEMA,
    SITE,
    TRUNK,
    Org_,
    _applied,
    _arg,
    _bare,
    _cleaned,
    _cli,
    _clone,
    _crash_after_saving,
    _dry,
    _enable,
    _fake,
    _launch,
    _listing,
    _out,
    _project,
    _project_folder,
    _record,
    _scan,
    _set_up,
    _written,
    node_ready,
)

from testing_harness import (
    cli_voice,
    voice_cli,
    voice_config,
    voice_retry,
    voice_setup,
    voice_state,
    voice_stops,
    voice_test,
)
from testing_harness.project import Org
from testing_harness.voice_cli import MAIN, VoiceCliError, VoiceRefused


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    _launch(monkeypatch)


@pytest.fixture
def root(tmp_path) -> Path:
    return _clone(tmp_path)


@pytest.fixture
def folder(tmp_path) -> Path:
    return _project_folder(tmp_path)


@pytest.fixture(autouse=True)
def no_secret_printed(capsys):
    """Whatever a test leaves printed holds neither the org's secret nor the OpenAI key."""
    yield
    _out(capsys)


# --- refusals ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ("voice-enable", "--ava", "orders", "--org", "test"),
        ("voice-enable", "--ava", "orders", "--org", "test", "--confirm-apply"),
        ("voice-cleanup", "--org", "test"),
        ("voice-cleanup", "--org", "test", "--confirm-delete"),
    ],
)
def test_a_production_org_is_refused_before_anything_runs(
    tmp_path, folder, root, monkeypatch, capsys, argv
):
    fake = _fake(folder)
    project = _set_up(_project(purpose="production"))
    assert _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv) == 2
    monkeypatch.setattr(cli_voice, "_session", lambda *args: pytest.fail("the org was reached"))
    assert _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv) == 2
    assert fake.calls == []
    said = _out(capsys)
    assert "org 'test' is a production org: voice testing runs in a test org only" in said
    assert "The Monitor works in a production org." in said
    assert len(_written(folder).records) == len(project.records)


# --- the scan ---------------------------------------------------------------------------------

READY_SCAN = [
    "ok: Node.js 22 or later (/opt/node/bin/node)",
    "ok: the bundled voice CLI (vendor/voice-uat)",
    "ok: the OpenAI key in openai.env: OpenAI accepts it and offers the caller and judge models",
    f"ok: the credentials reach test: {ORG_NAME} ({ORG_ID})",
    f"ok: orders calls {AVA_NAME} ({AGENTS['orders']}), ProductionReady version 3.0: the test "
    "line is made for it from the bundled template, in English (en-US)",
    "ok: test offers BYOC Cloud trunks (BYOC carrier)",
    "ok: site Example Site takes the test calls",
    "ok: the OAuth client holds the permissions voice testing needs to set the test line up, run "
    "a test and turn it off, in Home",
    "ok: the AVA takes no start values",
    "ok: the test line plays nothing before the AVA; hears callers in English (en-US) only, with "
    "the platform's default speech engine; speaks with the org's default voice (engine Example "
    "TTS); callers can talk over the AVA (barge-in on, the template's default: --barge-in off if "
    "yours is). When your production flow plays a greeting or notice first, or speaks with "
    "another voice, give them with --greeting, and --tts-engine with --tts-voice",
    f"Enabling would create in test ({ORG_NAME}):",
    "  BYOC trunk: Voice UAT - OpenAI dial-in (one for every AVA voice-tested in the org, reused "
    "when it is there)",
    "  DID pool: a fictional number from +44 20 7946 012x (nobody can dial it from outside)",
    "  conversation schema: Voice UAT Evaluation (one per org, reused when it is there)",
    "  bot flow: Voice UAT (standalone) - Acme Orders Bot (made from the bundled template: it "
    "calls the AVA and returns its exit reason)",
    "  inbound flow: Voice UAT (standalone) - Acme Orders Inbound (dial-in)",
    "  call route: Voice UAT (standalone) - Acme Orders dial-in",
    "voice-reuse names which of these the org already has: enabling reuses those.",
    "The AVA and its own line are not changed.",
    "Both sides of every test call are recorded in this org.",
    voice_test.BYOC_MINUTES,
]


def test_with_everything_in_place_the_scan_is_ready_and_names_what_it_would_create(
    tmp_path, folder, root, monkeypatch, capsys
):
    fake = _fake(folder)
    argv = ("voice-enable", "--ava", "orders", "--org", "test")
    assert _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *argv) == 0
    assert _out(capsys).splitlines() == READY_SCAN


def test_the_scan_names_each_missing_thing_in_one_pass(tmp_path, folder, root, monkeypatch, capsys):
    def no_node(*args, **kwargs):
        raise VoiceRefused("Voice testing needs Node.js 22 or later, and there is no `node`.")

    monkeypatch.setattr(voice_cli, "node", no_node)
    (root / voice_cli.OPENAI_ENV).unlink()
    second = {"id": "site-2", "name": "Second Site", "managed": False, "coreSite": False}
    answers = {**SCAN, ("gc-telephony", "list"): {"ok": True, "entities": [SITE, CORE, second]}}
    fake = _fake(folder, answers)
    project = _bare().with_ava("orders", AVA_NAME)  # a key with no AVA named for it yet
    argv = ("voice-enable", "--ava", "orders", "--org", "test")
    assert _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv) == 1
    lines = _out(capsys).splitlines()
    missing = [line for line in lines if line.startswith("missing: ")]
    assert missing[0].startswith("missing: Node.js 22 or later (Voice testing needs Node.js 22")
    assert missing[1] == (
        "missing: the OpenAI key, no usable openai.env at the repo root (put a project key from "
        "platform.openai.com in openai.env at the repo root as `API Key: sk-proj-...` (in your "
        "editor, never in a chat), then `chmod 600 openai.env`)"
    )
    assert missing[2] == (
        "missing: an AVA to call for orders in test (voice-target --ava orders --org test "
        "--agent-id <id>)"
    )
    assert missing[3] == (
        'missing: which site (rerun with --site "<one of: Example Site, Second Site>")'
    )
    assert len(missing) == 4
    assert not any(line.startswith("Enabling would create") for line in lines)  # no AVA yet
    assert lines[-1] == voice_test.BYOC_MINUTES  # the BYOC Cloud's minutes, even when not ready
    assert (MAIN, "doctor") not in fake.commands()  # no key: nothing to ask OpenAI


def test_the_scan_writes_nothing(tmp_path, folder, root, monkeypatch, capsys):
    fake = _fake(folder)
    project = _project()
    path = folder / "project.json"
    path.write_text(json.dumps(project.to_dict()))
    before, listing = path.read_text(), _listing(folder)
    argv = ("voice-enable", "--ava", "orders", "--org", "test")
    assert _cli(monkeypatch, tmp_path, folder, root, None, fake, *argv) == 0
    assert path.read_text() == before and _listing(folder) == listing
    assert fake.confirmed() == []
    _out(capsys)


def test_a_bundled_check_that_fails_is_a_missing_line_not_an_error(tmp_path, folder, root):
    crashed = VoiceCliError("gc-telephony", "trunk-types", "did not answer with JSON: boom")
    refused = {"ok": False, "error": {"message": "Wrong org: credentials reach another org"}}
    doctor = {"ok": False, "problems": ["OpenAI project does not list gpt-live-1.1"]}
    answers = {
        **SCAN,
        ("gc-telephony", "trunk-types"): crashed,
        (MAIN, "whoami"): refused,
        (MAIN, "doctor"): doctor,
    }
    ready, lines, _ = _scan(_project(), _fake(folder, answers), root, tmp_path)
    assert not ready
    assert "missing: an OpenAI key OpenAI accepts (OpenAI project does not list gpt-live-1.1)" in (
        lines
    )
    assert any(
        line.startswith("missing: credentials that reach test (Wrong org: credentials reach")
        for line in lines
    )
    assert any(
        line.startswith("missing: BYOC Cloud in test (") and "boom" in line for line in lines
    )
    assert "Enabling would create in test:" in lines  # no org name when whoami gave none


def test_a_managed_core_site_is_never_offered_and_an_unknown_site_names_the_eligible_ones(
    tmp_path, folder, root
):
    ready, lines, facts = _scan(_project(), _fake(folder), root, tmp_path)
    assert ready and facts["site"] == {"id": SITE["id"], "name": "Example Site"}
    ready, lines, _ = _scan(_project(), _fake(folder), root, tmp_path, site=CORE["name"])
    assert not ready
    assert (
        'missing: site "PureCloud Voice - AWS" (not one of test\'s own sites: rerun with --site '
        '"<one of: Example Site>")'
    ) in lines
    only_core = {**SCAN, ("gc-telephony", "list"): {"ok": True, "entities": [CORE]}}
    ready, lines, _ = _scan(_project(), _fake(folder, only_core), root, tmp_path)
    assert not ready
    assert any(line.startswith("missing: a site of test's own for the trunk") for line in lines)


def test_no_byoc_carrier_trunk_type_is_missing(tmp_path, folder, root):
    pbx = {"ok": True, "trunkTypes": [{"id": "mb-2", "profile": "premises-sip"}]}
    answers = {**SCAN, ("gc-telephony", "trunk-types"): pbx}
    ready, lines, _ = _scan(_project(), _fake(folder, answers), root, tmp_path)
    assert not ready and any(line.startswith("missing: BYOC Cloud in test") for line in lines)


# --- enabling ---------------------------------------------------------------------------------


def test_enabling_records_the_six_objects_and_writes_the_config_for_a_template_line(
    tmp_path, folder, root, monkeypatch, capsys
):
    fake = _fake(folder)
    argv = ("voice-enable", "--ava", "orders", "--org", "test", "--confirm-apply")
    assert _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *argv) == 0
    record = _written(folder).records[-1]
    assert (record.stage, record.status, record.ava, record.org) == (
        "Voice setup",
        "pass",
        "orders",
        "test",
    )
    evidence = record.evidence
    assert evidence["objects"] == IDS and evidence["names"] == NAMES
    assert evidence["summary"] == (
        f"Voice testing on for orders in test: 6 objects, number {NUMBER}, site Example Site"
    )
    assert evidence["orgId"] == ORG_ID
    assert (evidence["site"], evidence["number"]) == ("Example Site", NUMBER)
    assert evidence["created"] == list(OBJECTS) and "reason" not in evidence
    config = json.loads(fake.config_path().read_text())
    assert config["genesys"]["mcp_config"] is None
    assert config["genesys"]["division"] == {"id": None, "name": "Home"}
    assert config["genesys"]["site"] == {"id": SITE["id"], "name": "Example Site"}
    assert config["genesys"]["platform_end_phrases"] == list(END)
    assert config["genesys"]["org_name"] == ORG_NAME
    assert config["ava"]["agent_id"] == AGENTS["orders"] and config["ava"]["mode"] == "direct"
    assert config["genesys"]["bot_flow"]["source"] == "template"  # no copy of any line's flow
    assert config["genesys"]["bot_flow"]["name"] == NAMES[BOT_FLOW]
    assert not (fake.config_path().parent / "genesys" / "uat-bot.yaml").exists()
    said = _out(capsys)
    assert "voice testing is on for orders in test: it spends nothing by itself." in said
    assert f"  bot flow: {NAMES[BOT_FLOW]} ({IDS[BOT_FLOW]})" in said


def test_enabling_keeps_what_the_template_line_speaks_with_and_says_it(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: barge-in off, as a production bot flow may set it (seen 2026-12-16)
    fake = _fake(folder)
    argv = ("voice-enable", "--ava", "orders", "--org", "test", "--barge-in", "off")

    # Act
    code = _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *argv, "--confirm-apply")

    # Assert
    assert code == 0
    evidence = _written(folder).records[-1].evidence
    assert evidence["lineSpeech"] == {
        "language": "en-US",
        "voice": None,
        "defaultEngine": "Example TTS",
        "sttEngine": None,
        "bargeIn": False,
        "greeting": False,
        "checked": True,
    }
    # what a voice test's record carries for its report (voice_test, voice_judge)
    assert voice_state.line_speech(_written(folder), "orders", "test") == evidence["lineSpeech"]
    assert voice_state.line_speech(_written(folder), "orders", "prod") is None
    config = json.loads(fake.config_path().read_text())
    assert config["genesys"]["bot_settings"]["enable_barge_in"] is False
    assert (
        "  the line hears callers in English (en-US) only, with the platform's default speech "
        "engine; speaks with the org's default voice (engine Example TTS); callers cannot talk "
        "over the AVA (barge-in off)"
    ) in _out(capsys).splitlines()


def test_a_speech_name_the_org_lacks_stops_the_setup_before_anything_is_written(
    tmp_path, folder, root, monkeypatch, capsys
):
    fake = _fake(folder)
    argv = ("voice-enable", "--ava", "orders", "--org", "test", "--stt-engine", "Fabrikam Ears")

    code = _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *argv, "--confirm-apply")

    assert code != 0
    assert fake.confirmed() == []  # nothing written to the org
    said = _out(capsys)
    assert 'missing: the org has no speech engine "Fabrikam Ears" (it has: Example STT)' in said


def test_the_scan_asks_the_org_for_the_named_engine_s_voices(
    tmp_path, folder, root, monkeypatch, capsys
):
    org = Org_(
        speech={
            "ttsEngines": [{"name": "Example TTS", "isDefault": True}],
            "sttEngines": [],
            "voices": [{"name": "Ada", "language": "en-US"}],
        }
    )
    argv = ("voice-enable", "--ava", "orders", "--org", "test")
    speech = ("--tts-engine", "Example TTS", "--tts-voice", "Ada")

    code = _cli(monkeypatch, tmp_path, folder, root, _project(), _fake(folder), *argv, *speech,
                org=org)  # fmt: skip

    assert code == 0, _out(capsys)
    assert ("list_speech", {"ttsEngine": "Example TTS"}) in org.asked
    assert "speaks with Example TTS, Ada" in _out(capsys)


def test_enabling_runs_init_once_and_exports_no_flow(tmp_path, folder, root):
    fake = _fake(folder)
    _enable(_project(), fake, root, folder, tmp_path)
    [init] = fake.args_of(MAIN, "init")
    assert init == (
        "--slug",
        "orders",
        "--ava-name",
        AVA_NAME,
        "--vendor",
        "openai",
        "--model",
        "gpt-live-1.1",
    )
    assert fake.args_of("gc-architect", "flow-export") == []  # no line is read or copied
    [_, applied] = fake.args_of(MAIN, "dialin-setup")
    assert applied == ("--slug", "orders", "--confirm-apply")
    again = _fake(folder)
    _enable(_project(), again, root, folder, tmp_path)  # a rerun keeps the workspace
    assert (MAIN, "init") not in again.commands()


BEFORE_ROUTE = ("trunk", "did_pool", "evaluation_schema", "bot_flow", "inbound_flow")
CREATE_ROUTE = ("gc-call-routing", "create-route")
ROUTE_MADE = {"ok": True, "dryRun": False, "response": {"id": IDS[CALL_ROUTE]}}
NOT_LISTED = (
    "the call route was created in the flows' division but the org had not listed it after 2 "
    "minutes: run voice-enable again (it resumes)"
)


class _RouteLag:
    """dialin-setup in an org whose client may create routes in one division only: its apply
    stops at the call route for the division permission; once the route is made in the flows'
    division,
    the dry run lists it only from the `polls`-th dry run on, and an apply sent before then tries
    to create it again and stops on the same permission, as the real one did."""

    def __init__(self, polls: int) -> None:
        self.polls = polls
        self.made = False
        self.dry_runs_since = 0  # dry runs answered since the route was created
        self.early_applies = 0  # applies sent while the dry run still said create

    def listed(self) -> bool:
        return self.made and self.dry_runs_since >= self.polls

    def create(self, fake, args) -> dict:
        self.made = True
        return ROUTE_MADE

    def setup(self, fake, args) -> dict:
        found = dict.fromkeys(BEFORE_ROUTE, "ok") if self.made else {}
        if "--confirm-apply" not in args:
            self.dry_runs_since += 1 if self.made else 0
            return _dry(**found, call_route="reuse" if self.listed() else "create")
        if self.listed():
            return _applied(**EVERY_STEP_KEPT)
        self.early_applies += 1 if self.made else 0
        return _applied("call_route", NO_PERMISSION, **found)


def _lagging(folder, polls: int) -> tuple:
    lag = _RouteLag(polls)
    answers = {
        **ENABLE,
        (MAIN, "dialin-setup"): lag.setup,
        CREATE_ROUTE: lag.create,
    }
    return lag, _fake(folder, answers)


def test_after_making_the_route_the_apply_waits_until_the_dry_run_lists_it(tmp_path, folder, root):
    # Arrange: the org lists the new route on the third dry run after it was made.
    lag, fake = _lagging(folder, polls=3)
    waits: list = []

    # Act
    after, lines = _enable(_project(), fake, root, folder, tmp_path, waits)

    # Assert: one enable passes, after three waits of ten seconds and three dry runs.
    record = after.records[-1]
    assert record.status == "pass" and "reason" not in record.evidence
    assert waits == [10, 10, 10]
    assert lag.early_applies == 0
    applies = [args for args in fake.args_of(MAIN, "dialin-setup") if "--confirm-apply" in args]
    assert len(applies) == 2 and len(fake.args_of(MAIN, "dialin-setup")) == 6
    assert fake.commands()[-6:] == [
        ("gc-call-routing", "create-route"),
        (MAIN, "dialin-setup"),
        (MAIN, "dialin-setup"),
        (MAIN, "dialin-setup"),
        (MAIN, "dialin-setup"),
        (MAIN, "gc-check"),
    ]
    assert [("--confirm-apply" in args) for _, _, args in fake.calls[-5:-1]] == [
        False,
        False,
        False,
        True,
    ]
    assert CALL_ROUTE in record.evidence["created"]
    assert record.evidence["objects"][CALL_ROUTE] == IDS[CALL_ROUTE]
    assert "voice testing is on for orders in test: it spends nothing by itself." in lines[-1]


def test_a_route_the_org_never_lists_is_a_fail_in_our_words_not_the_permission_error(
    tmp_path, folder, root
):
    # Arrange: the org would list the route only on the 13th dry run, past the two minutes.
    lag, fake = _lagging(folder, polls=13)
    waits: list = []

    # Act
    after, lines = _enable(_project(), fake, root, folder, tmp_path, waits)

    # Assert: twelve dry runs ten seconds apart, no apply after the route, our reason.
    record = after.records[-1]
    assert record.status == "fail"
    assert record.evidence["reason"] == NOT_LISTED
    assert NO_PERMISSION not in "\n".join(lines)
    assert waits == [10] * 12
    assert lag.early_applies == 0
    applies = [args for args in fake.args_of(MAIN, "dialin-setup") if "--confirm-apply" in args]
    assert len(applies) == 1  # the one that stopped at the route
    assert (MAIN, "gc-check") not in fake.commands()
    assert CALL_ROUTE in record.evidence["created"]
    assert lines[1] == f"  reason: {NOT_LISTED}"
    assert "voice-cleanup --org test --ava orders lists what voice-enable created" in lines[-1]


def test_the_trunk_not_found_yet_is_tried_again_once_after_five_seconds(tmp_path, folder, root):
    retried = [_dry(), _applied("trunk", NOT_FOUND_YET), _applied(trunk="reuse")]
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): retried})
    waits: list = []
    after, _ = _enable(_project(), fake, root, folder, tmp_path, waits)
    assert len(fake.args_of(MAIN, "dialin-setup")) == 3 and waits == [5]
    record = after.records[-1]
    assert record.status == "pass"
    assert TRUNK in record.evidence["created"]  # it was made by the first run, found by the second


def test_a_second_trunk_not_found_yet_is_a_recorded_fail(tmp_path, folder, root):
    stops = [_dry(), _applied("trunk", NOT_FOUND_YET)]
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): stops})
    waits: list = []
    after, lines = _enable(_project(), fake, root, folder, tmp_path, waits)
    assert len(fake.args_of(MAIN, "dialin-setup")) == 3 and waits == [5]
    record = after.records[-1]
    assert record.status == "fail"
    # What this tool did, in its own words: the bundled "run dialin-setup again" is not ours.
    assert record.evidence["reason"] == (
        "BYOC trunk (inbound from OpenAI): made, and still not listed when this tool waited 5 "
        "seconds and ran dialin-setup again: run voice-enable again in a minute (it resumes)"
    )
    assert "voice-cleanup --org test" in "\n".join(lines)


def test_a_route_stop_that_comes_back_once_the_route_is_listed_says_what_was_done(
    tmp_path, folder, root
):
    listed = _dry(**dict.fromkeys(BEFORE_ROUTE, "ok"), call_route="reuse")
    stop = _applied("call_route", NO_PERMISSION)
    runs = [_dry(), stop, listed, stop]
    answers = {**ENABLE, (MAIN, "dialin-setup"): runs, CREATE_ROUTE: ROUTE_MADE}
    after, _ = _enable(_project(), _fake(folder, answers), root, folder, tmp_path)
    assert after.records[-1].evidence["reason"] == (
        "Call route (dial-in number to the inbound flow): this tool created it in the flows' "
        f"division and the org lists it, yet dialin-setup stopped there again: {NO_PERMISSION}"
    )


def test_the_call_route_permission_stop_creates_the_route_in_the_flows_division(
    tmp_path, folder, root
):
    listed = _dry(**dict.fromkeys(BEFORE_ROUTE, "ok"), call_route="reuse")
    runs = [_dry(), _applied("call_route", NO_PERMISSION), listed, _applied(**EVERY_STEP_KEPT)]
    answers = {**ENABLE, (MAIN, "dialin-setup"): runs, CREATE_ROUTE: ROUTE_MADE}
    fake = _fake(folder, answers)
    waits: list = []
    after, _ = _enable(_project(), fake, root, folder, tmp_path, waits)
    [route] = fake.args_of("gc-call-routing", "create-route")
    assert route == (
        "--name",
        NAMES[CALL_ROUTE],
        "--flow-id",
        IDS[INBOUND_FLOW],
        "--set-dnis",
        NUMBER,
        "--division-id",
        DIVISION_ID,
        "--confirm-apply",
    )
    assert fake.commands()[-4:] == [
        ("gc-call-routing", "create-route"),
        (MAIN, "dialin-setup"),  # the dry run that lists the new route
        (MAIN, "dialin-setup"),
        (MAIN, "gc-check"),
    ]
    assert len(fake.args_of(MAIN, "dialin-setup")) == 4 and waits == [10]
    record = after.records[-1]
    assert record.status == "pass" and CALL_ROUTE in record.evidence["created"]
    # what the create answered is kept: a later run credits the route by it, never another
    assert record.evidence["routeMade"] == {"id": IDS[CALL_ROUTE], "name": NAMES[CALL_ROUTE]}


def _route_stop_named(name: str) -> dict:
    """An apply stopped at the call route for the division permission, its step naming the route
    the bundled setup planned: the name config.json plans, or, when the org already holds a route
    of that name, the bundle's own (dialin-setup.js planRoute)."""
    stop = _applied("call_route", NO_PERMISSION)
    for step in stop["steps"]:
        if step["step"] == "call_route":
            step["name"] = name
    return stop


def _route_named(folder, tmp_path, root, stop_name: str) -> str:
    """The name this tool's own create of the call route sends, after a stop naming `stop_name`."""
    listed = _dry(**dict.fromkeys(BEFORE_ROUTE, "ok"), call_route="reuse")
    runs = [_dry(), _route_stop_named(stop_name), listed, _applied(**EVERY_STEP_KEPT)]
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): runs, CREATE_ROUTE: ROUTE_MADE})
    after, _ = _enable(_project(), fake, root, folder, tmp_path, [])
    assert after.records[-1].status == "pass"
    [route] = fake.args_of(*CREATE_ROUTE)
    return route[route.index("--name") + 1]


def test_the_route_is_created_under_the_name_config_json_plans(tmp_path, folder, root):
    assert _route_named(folder, tmp_path, root, NAMES[CALL_ROUTE]) == NAMES[CALL_ROUTE]


def test_a_route_whose_planned_name_the_org_holds_takes_the_numbers_last_four_digits(
    tmp_path, folder, root
):
    # Arrange: the org already holds the planned name, so the bundled setup fell back to its
    # default name for the AVA
    default = voice_config.planned_names(AVA_NAME)[CALL_ROUTE]

    # Act
    named = _route_named(folder, tmp_path, root, default)

    # Assert: the planned name with the number's last four digits, as the bundle names its own
    assert named == f"{NAMES[CALL_ROUTE]} {NUMBER[-4:]}"


def test_with_no_planned_name_readable_the_route_takes_the_stopped_steps_name():
    assert voice_retry.route_name(None, "Voice UAT - X dial-in", NUMBER) == "Voice UAT - X dial-in"
    assert voice_retry.route_name("Planned", "Other", None) == "Planned"


def test_a_route_that_cannot_be_created_in_the_division_either_is_a_recorded_fail(
    tmp_path, folder, root
):
    runs = [_dry(), _applied("call_route", NO_PERMISSION)]
    refused = {"ok": False, "error": {"message": "missing routing:callRoute:add there too"}}
    answers = {**ENABLE, (MAIN, "dialin-setup"): runs, ("gc-call-routing", "create-route"): refused}
    after, _ = _enable(_project(), _fake(folder, answers), root, folder, tmp_path)
    reason = after.records[-1].evidence["reason"]
    assert reason.startswith(f"Call route (dial-in number to the inbound flow): {NO_PERMISSION}")
    assert "missing routing:callRoute:add there too" in reason
    # The create answered that it failed: it made nothing, so nothing is counted, and a route a
    # later run finds is never taken for this one's.
    assert CALL_ROUTE not in after.records[-1].evidence["created"]
    assert "routeMade" not in after.records[-1].evidence


def test_a_route_create_that_answers_as_a_dry_run_is_not_counted(tmp_path, folder, root):
    runs = [_dry(), _applied("call_route", NO_PERMISSION)]
    planned = {"ok": True, "dryRun": True, "missingConfirmations": ["--confirm-apply"]}
    answers = {**ENABLE, (MAIN, "dialin-setup"): runs, ("gc-call-routing", "create-route"): planned}
    after, _ = _enable(_project(), _fake(folder, answers), root, folder, tmp_path)
    assert CALL_ROUTE not in after.records[-1].evidence["created"]


def test_a_blocked_step_in_the_dry_run_records_a_fail_and_writes_nothing(tmp_path, folder, root):
    blocked = _dry(trunk="blocked")
    blocked["steps"][0]["detail"] = "the org has 2 sites; ask which one takes the test calls"
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): blocked})
    after, _ = _enable(_project(), fake, root, folder, tmp_path)
    record = after.records[-1]
    assert record.status == "fail"
    assert record.evidence["reason"] == "the org has 2 sites; ask which one takes the test calls"
    assert record.evidence["objects"] == dict.fromkeys(OBJECTS)
    assert fake.confirmed() == []


def test_any_other_stop_records_a_fail_naming_the_step_and_what_exists(
    tmp_path, folder, root, monkeypatch, capsys
):
    runs = [_dry(), _applied("inbound_flow", "exit 1")]
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): runs})
    argv = ("voice-enable", "--ava", "orders", "--org", "test", "--confirm-apply")
    assert _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *argv) == 1
    record = _written(folder).records[-1]
    assert record.status == "fail"
    assert record.evidence["reason"] == "Inbound UAT flow (answers GPT-Live): exit 1"
    made = {key: IDS[key] for key in (TRUNK, DID_POOL, SCHEMA, BOT_FLOW)}
    assert record.evidence["objects"] == {**dict.fromkeys(OBJECTS), **made}
    assert len(fake.args_of(MAIN, "dialin-setup")) == 2  # not a stop that a rerun fixes
    said = _out(capsys)
    assert "voice-cleanup --org test --ava orders lists what voice-enable created, and" in said


def test_gc_check_not_ready_is_a_recorded_fail(tmp_path, folder, root):
    failing = {"item": "Call route", "ok": False, "severity": "error", "detail": "lists no number"}
    unready = {**READY, "ok": False, "ready": False, "errors": 1, "checks": [failing]}
    fake = _fake(folder, {**ENABLE, (MAIN, "gc-check"): unready})
    after, _ = _enable(_project(), fake, root, folder, tmp_path)
    record = after.records[-1]
    assert record.status == "fail"
    assert record.evidence["reason"] == "gc-check is not ready: Call route: lists no number"
    assert record.evidence["objects"] == IDS


def test_a_bundled_command_that_crashes_mid_way_is_a_recorded_fail(tmp_path, folder, root):
    crash = VoiceCliError(MAIN, "dialin-setup", "did not answer with JSON (exit code 1): boom")
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): [_dry(), crash]})
    after, _ = _enable(_project(), fake, root, folder, tmp_path)
    record = after.records[-1]
    assert record.status == "fail" and "boom" in record.evidence["reason"]


def test_a_refusal_before_any_org_write_records_nothing(tmp_path, folder, root):
    fake = _fake(folder, {**ENABLE, (MAIN, "init"): {"ok": False, "error": {"message": "no"}}})
    project = _project()
    with pytest.raises(VoiceRefused, match="init"):
        _enable(project, fake, root, folder, tmp_path)
    assert fake.confirmed() == []


def test_enabling_twice_is_refused(tmp_path, folder, root, monkeypatch, capsys):
    fake = _fake(folder)
    project = _set_up(_project())
    argv = ("voice-enable", "--ava", "orders", "--org", "test", "--confirm-apply")
    assert _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv) == 2
    assert len(_written(folder).records) == len(project.records)
    assert fake.calls == []
    said = _out(capsys)
    assert "voice testing is already on for AVA orders in test: voice-cleanup --org test " in said


def test_an_ava_whose_voice_files_serve_another_org_is_refused(tmp_path, folder, root):
    project = _project().with_org("dev", Org(purpose="test", org_id=OTHER_ORG_ID))
    project = _record(project, voice_setup.VOICE_SETUP_STAGE, status="fail", org="dev")
    fake = _fake(folder)
    with pytest.raises(VoiceRefused, match="voice-cleanup --org dev"):
        _enable(project, fake, root, folder, tmp_path)
    assert fake.calls == []


def test_an_object_found_in_the_org_is_marked_for_teardown_to_keep(tmp_path, folder, root, capsys):
    runs = [_dry(trunk="reuse"), _applied(trunk="reuse")]
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): runs})
    after, lines = _enable(_project(), fake, root, folder, tmp_path)
    record = after.records[-1]
    assert record.status == "pass" and TRUNK not in record.evidence["created"]
    config = json.loads(fake.config_path().read_text())
    assert config["genesys"]["trunk"]["reused"] is True
    assert "reused" not in config["genesys"]["inbound_flow"]
    assert (
        f"  BYOC trunk: {NAMES[TRUNK]} ({IDS[TRUNK]}; already in the org: voice-cleanup leaves it)"
        in lines
    )


def test_enabled_is_the_lanes_latest_passing_setup_until_its_voice_cleanup():
    passed = _set_up(_project())
    assert voice_setup.enabled(passed, "orders", "test") == passed.records[-1]
    assert voice_setup.enabled(_cleaned(passed), "orders", "test") is None
    assert voice_setup.enabled(_set_up(_project(), "fail"), "orders", "test") is None
    assert voice_setup.enabled(_project(), "orders", "test") is None
    assert voice_setup.enabled(_set_up(passed, "fail"), "orders", "test") == passed.records[-1]


def test_enabled_is_per_ava_lane():
    both = _project(avas=("orders", "returns"))
    one = _set_up(both)
    assert voice_setup.enabled(one, "orders", "test") is not None
    assert voice_setup.enabled(one, "returns", "test") is None
    two = _set_up(one, ava="returns", objects=RETURNS_IDS, names=RETURNS_NAMES)
    assert voice_setup.enabled(_cleaned(two, ava="orders"), "returns", "test") is not None


def test_a_second_ava_is_enabled_in_the_same_org_and_does_not_own_the_shared_objects(
    tmp_path, folder, root
):
    project = _set_up(_project(avas=("orders", "returns")))
    found = {"trunk": "reuse", "evaluation_schema": "reuse"}
    runs = [
        _dry(ids=RETURNS_IDS, names=RETURNS_NAMES, **found),
        _applied(ids=RETURNS_IDS, names=RETURNS_NAMES, **found),
    ]
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): runs})
    after, _ = _enable(project, fake, root, folder, tmp_path, ava="returns")
    record = after.records[-1]
    assert (record.ava, record.status, record.evidence["objects"]) == (
        "returns",
        "pass",
        RETURNS_IDS,
    )
    assert TRUNK not in record.evidence["created"] and SCHEMA not in record.evidence["created"]
    assert voice_setup.enabled(after, "orders", "test") is not None
    assert IDS[TRUNK] in voice_state.owned(after, "test")  # still the first AVA's setup's


def test_a_crash_after_the_bundled_setup_saved_an_id_still_records_that_object_as_created(
    tmp_path, folder, root
):
    runs = [_dry(), _crash_after_saving("trunk")]
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): runs})
    after, _ = _enable(_project(), fake, root, folder, tmp_path)
    record = after.records[-1]
    assert record.status == "fail" and "killed" in record.evidence["reason"]
    assert record.evidence["created"] == [TRUNK]
    assert record.evidence["objects"][TRUNK] == IDS[TRUNK]


def test_a_step_that_failed_after_its_write_counts_as_created(tmp_path, folder, root):
    wrong = "the trunk still reads back: inbound digest is on"
    runs = [_dry(), _applied("trunk", wrong, saved=True)]
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): runs})
    after, _ = _enable(_project(), fake, root, folder, tmp_path)
    record = after.records[-1]
    assert record.status == "fail" and record.evidence["created"] == [TRUNK]


def test_an_object_the_dry_run_found_is_never_counted_as_created(tmp_path, folder, root):
    runs = [_dry(trunk="reuse", evaluation_schema="ok"), _applied()]  # the apply says "created"
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): runs})
    after, _ = _enable(_project(), fake, root, folder, tmp_path)
    created = after.records[-1].evidence["created"]
    assert TRUNK not in created and SCHEMA not in created and BOT_FLOW in created


def test_an_apply_that_fails_with_no_reason_is_a_recorded_fail(tmp_path, folder, root):
    silent = {"ok": False, "dryRun": False, "org": {"id": ORG_ID}, "steps": []}
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): [_dry(), silent]})
    after, _ = _enable(_project(), fake, root, folder, tmp_path)
    record = after.records[-1]
    assert record.status == "fail"
    assert record.evidence["reason"] == "dialin-setup: dialin-setup gave no reason"
    assert (MAIN, "gc-check") not in fake.commands()


def test_enable_and_the_scan_refuse_a_production_org_themselves(tmp_path, folder, root):
    fake = _fake(folder)
    with pytest.raises(VoiceRefused, match="is a production org"):
        _enable(_project(purpose="production"), fake, root, folder, tmp_path)
    with pytest.raises(VoiceRefused, match="is a production org"):
        _scan(_project(purpose="production"), fake, root, tmp_path)
    assert fake.calls == []


def test_a_test_org_that_is_the_same_org_as_a_production_one_is_refused(tmp_path, folder, root):
    project = _project().with_org("live", Org(purpose="production", org_id=ORG_ID))
    fake = _fake(folder)
    with pytest.raises(VoiceRefused, match="org 'test' is a production org"):
        _enable(project, fake, root, folder, tmp_path)
    assert voice_state.is_production(project, "test")
    assert not voice_state.is_production(_project(), "test")
    assert fake.calls == []


def _interrupted_after_saving(*steps: str):
    """An apply answer that saves these steps' ids in config.json, as the bundled setup does when
    they are made, then is interrupted (Ctrl-C, a terminate, a closed terminal)."""

    def answer(fake, args):
        made = _applied()
        made["steps"] = [step for step in made["steps"] if step["step"] in steps]
        fake.save(_arg(args, "--slug"), made)
        raise KeyboardInterrupt

    return answer


def test_an_interrupt_during_the_apply_records_what_it_created_so_cleanup_owns_it(
    tmp_path, folder, root
):
    # Without the record, the next enable would find the trunk and number as already in the
    # org, and cleanup would leave them: a trunk open to OpenAI's addresses, nothing to remove it.
    runs = [_dry(), _interrupted_after_saving("trunk", "did_pool")]
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): runs})
    with pytest.raises(voice_stops.Stopped) as stopped:
        _enable(_project(), fake, root, folder, tmp_path)
    assert isinstance(stopped.value.__cause__, KeyboardInterrupt)
    after = stopped.value.project
    record = after.records[-1]
    assert (record.stage, record.status) == ("Voice setup", "fail")
    assert record.evidence["reason"].startswith("interrupted (KeyboardInterrupt) during the apply")
    assert record.evidence["created"] == [TRUNK, DID_POOL]
    assert {IDS[TRUNK], IDS[DID_POOL]} <= voice_state.owned(after, "test")
    assert "gc-check" not in [command for _, command, _ in fake.calls]  # nothing run after it
    assert any(
        "voice-cleanup --org test --ava orders lists" in line for line in stopped.value.report
    )


def test_the_command_writes_the_interrupted_setup_then_exits_2(
    tmp_path, folder, root, monkeypatch, capsys
):
    runs = [_dry(), _interrupted_after_saving("trunk")]
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): runs})
    argv = ("voice-enable", "--ava", "orders", "--org", "test", "--confirm-apply")
    assert _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *argv) == 2
    record = _written(folder).records[-1]
    assert (record.stage, record.status, record.evidence["created"]) == (
        "Voice setup",
        "fail",
        [TRUNK],
    )
    assert "stopped: the voice setup was interrupted after it asked the org" in _out(capsys)


# --- a line through flows already in the org, as the bundled setup itself plans it -------------


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_the_bundled_setup_itself_writes_neither_flow_and_routes_the_number_to_yours(
    tmp_path, folder, root
):
    _enabled(folder, root, tmp_path)
    config = _config(folder)
    for block in ("trunk", "evaluation_schema", "call_route"):  # as before anything was made
        config["genesys"][block] = {**config["genesys"][block], "id": None, "trunk_base_id": None}
    body = {"type": "inboundcall", "publishedVersion": {"id": "12.0"}}
    live = {
        MAIN_LINE["id"]: {**MAIN_LINE, **body},
        OWN_BOT["id"]: {**OWN_BOT, **body, "type": "bot"},
    }

    plan = _bundled_setup_plan(config, live)

    assert (plan["bot_flow"]["action"], plan["bot_flow"]["write"]) == ("ok", None)
    assert (plan["inbound_flow"]["action"], plan["inbound_flow"]["write"]) == ("ok", None)
    route = plan["call_route"]["write"]
    assert route[:5] == ["create-route", "--name", EXISTING_ROUTE, "--flow-id", MAIN_LINE["id"]]
    # a flow that is gone is planned as a create under its name: what voice-enable never applies
    gone = _bundled_setup_plan(config, {OWN_BOT["id"]: live[OWN_BOT["id"]]})
    assert gone["inbound_flow"]["action"] == "create"
