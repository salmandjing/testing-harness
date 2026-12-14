"""voice-enable --inbound-flow: the test number pointed at an inbound call flow that is already in
the test org, instead of the template flows. The flow and its bot flow are looked up read-only,
used as they are, and never created, changed, published or deleted: enabling creates only the DID
pool and the call route (and the shared trunk and schema when the org has none), the records say
so, and voice-cleanup deletes only those. The bundled teardown is given a config.json that does
not hold the two flows' ids, so it cannot reach them. The bundled CLI and the org are fakes
(fixtures/voice); every org, id, name, key and secret is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json

import pytest
from voice_flow_kit import (
    ENABLE_ARGV,
    ENABLE_EXISTING,
    EXISTING_CREATED,
    EXISTING_FLOW_IDS,
    EXISTING_FLOWS_KEPT,
    EXISTING_IDS,
    EXISTING_LINE,
    EXISTING_NAMES,
    EXISTING_ROUTE,
    LINE,
    MAIN_LINE,
    OTHER_LINE,
    OWN_BOT,
    SCAN_EXISTING,
    _bundled_plan,
    _config,
    _consumers,
    _deleted_ids,
    _edit,
    _enabled,
    _monitored,
    _on_existing,
    _org,
    _touched,
)
from voice_kit import (
    AGENTS,
    AVA_NAME,
    BOT_FLOW,
    CALL_ROUTE,
    DID_POOL,
    ENABLE,
    IDS,
    INBOUND_FLOW,
    NAMES,
    NO_PERMISSION,
    NUMBER,
    ORG_NAME,
    SCHEMA,
    TRUNK,
    _applied,
    _cleanup,
    _cli,
    _clone,
    _dry,
    _enable,
    _fake,
    _launch,
    _listing,
    _live,
    _out,
    _project,
    _project_folder,
    _record,
    _scan,
    _session,
    _set_up,
    _written,
    node_ready,
)

from testing_harness import voice_config, voice_only, voice_setup, voice_state, voice_teardown
from testing_harness.harness.client import HarnessError
from testing_harness.voice_cli import MAIN, VoiceRefused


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
    yield
    _out(capsys)


# --- the scan -----------------------------------------------------------------------------------


def test_the_scan_names_the_existing_flow_and_what_running_it_means(tmp_path, folder, root):
    fake = _fake(folder, SCAN_EXISTING)
    org = _org()
    ready, lines, facts = _scan(_project(), fake, root, tmp_path, org=org, **LINE)
    assert ready
    main, bot = f"{MAIN_LINE['name']} ({MAIN_LINE['id']})", f"{OWN_BOT['name']} ({OWN_BOT['id']})"
    assert lines[4:7] == [
        f"ok: orders calls {AVA_NAME} ({AGENTS['orders']}), ProductionReady version 3.0: the "
        "test calls reach it through an inbound flow that is already in the org (its own "
        "language applies; the caller speaks English (en-US))",
        f"ok: inbound flow {main} is published in test: it is used as it is",
        f"ok: bot flow {bot} carries the AVA's turns (named with --bot-flow)",
    ]
    assert lines[10:] == [  # after the site and the permissions lines
        f"Enabling would create in test ({ORG_NAME}):",
        "  BYOC trunk: Voice UAT - OpenAI dial-in (one for every AVA voice-tested in the org, "
        "reused when it is there)",
        "  DID pool: a fictional number from +44 20 7946 012x (nobody can dial it from outside)",
        "  conversation schema: Voice UAT Evaluation (one per org, reused when it is there)",
        f"  call route: {EXISTING_ROUTE} (from that number to {MAIN_LINE['name']})",
        "voice-reuse names which of these the org already has: enabling reuses those.",
        "Used as they are, never changed, published or deleted:",
        f"  inbound flow: {main}",
        f"  bot flow: {bot}",
        "Before you turn it on:",
        f"  Every test call runs {MAIN_LINE['name']} for real, including its menus, its data "
        "actions and its transfers.",
        "  A call the flow transfers to a queue waits there until the call's time limit unless "
        "something answers.",
        "  The flow's own speech settings apply (its voice, its language, when a caller can "
        "interrupt): that is the point of testing through it.",
        "  A scenario must get the caller through any menu before the AVA: a spoken choice, or a "
        'keypad step ({"keys": "1"} in the test set).',
        "  A call ends when the flow hangs up or the AVA says its last words. A flow that keeps "
        "the line open after the AVA runs each call to its time limit.",
        '  A {"transfers": true} check passes when the call reaches a queue or a person in this '
        "org. Another kind of transfer may not be seen as one.",
        "  What the flow says before the AVA (a greeting, a menu) is heard and judged with the "
        "AVA's own words.",
        f"  Tool-call checks and timing are read from {OWN_BOT['name']}: a call that never "
        "reaches it, or reaches another bot flow first, has none.",
        "The AVA and the two flows are not changed.",
        "Both sides of every test call are recorded in this org.",
    ]
    assert facts["line"] == EXISTING_LINE
    assert fake.confirmed() == []  # the scan writes nothing
    assert [tool for tool, _ in org.asked] == ["list_flows", "list_bot_flows", "check_voice_access"]
    asked = dict(org.asked)["list_flows"]
    assert asked == {"flowType": "inboundcall", "pageSize": 100, "fetchAll": True}
    assert chr(0x2014) not in "\n".join(lines)  # no em dash in what you read


def test_the_scan_with_an_existing_flow_writes_nothing(tmp_path, folder, root, monkeypatch, capsys):
    fake = _fake(folder, SCAN_EXISTING)
    path = folder / "project.json"
    path.write_text(json.dumps(_project().to_dict()))
    before, listing = path.read_text(), _listing(folder)
    code = _cli(monkeypatch, tmp_path, folder, root, None, fake, *ENABLE_ARGV, org=_org())
    assert code == 0
    assert path.read_text() == before and _listing(folder) == listing
    assert fake.confirmed() == []
    said = _out(capsys)
    assert f"inbound flow: {MAIN_LINE['name']} ({MAIN_LINE['id']})" in said
    assert "Every test call runs Acme Main Line for real" in said


def test_an_exact_id_names_the_flow_and_a_name_matches_whatever_its_case(tmp_path, folder, root):
    twin = {**OTHER_LINE, "name": MAIN_LINE["id"]}  # a flow whose name is another flow's id
    org = _org(MAIN_LINE, twin, OWN_BOT)
    fake = _fake(folder, SCAN_EXISTING)
    by_id = {"inbound_flow": MAIN_LINE["id"], "bot_flow": OWN_BOT["id"]}
    _, _, facts = _scan(_project(), fake, root, tmp_path, org=org, **by_id)
    assert facts["line"] == EXISTING_LINE
    shouted = {"inbound_flow": " ACME MAIN LINE ", "bot_flow": "acme orders bot"}
    ready, _, facts = _scan(_project(), fake, root, tmp_path, org=_org(), **shouted)
    assert ready and facts["line"] == EXISTING_LINE


def test_no_flow_of_that_name_is_missing_and_lists_what_the_org_has(tmp_path, folder, root):
    fake = _fake(folder, SCAN_EXISTING)
    wanted = {"inbound_flow": "Acme Main", "bot_flow": OWN_BOT["name"]}
    ready, lines, facts = _scan(_project(), fake, root, tmp_path, org=_org(), **wanted)
    assert not ready and "line" not in facts
    assert (
        'missing: inbound flow "Acme Main" (no inbound call flow of test has that id or that '
        f"name. Its inbound call flows: {MAIN_LINE['name']} ({MAIN_LINE['id']}), "
        f"{OTHER_LINE['name']} ({OTHER_LINE['id']}). Rerun with --inbound-flow "
        '"<name or id>")'
    ) in lines
    assert not any(line.startswith("Enabling would create") for line in lines)


def test_several_flows_of_that_name_are_missing_and_listed_by_id(tmp_path, folder, root):
    twin = {**OTHER_LINE, "name": "acme main line"}
    fake = _fake(folder, SCAN_EXISTING)
    org = _org(MAIN_LINE, twin, OWN_BOT)
    ready, lines, _ = _scan(_project(), fake, root, tmp_path, org=org, **LINE)
    assert not ready
    assert (
        f'missing: inbound flow "{MAIN_LINE["name"]}" (2 inbound call flows of test have that '
        f"name: {MAIN_LINE['name']} ({MAIN_LINE['id']}), acme main line ({OTHER_LINE['id']}). "
        "Rerun with --inbound-flow <the id of the one you mean>)"
    ) in lines


@pytest.mark.parametrize(
    ("flows", "said"),
    [
        (
            ({**MAIN_LINE, "publishedVersion": None}, OWN_BOT),
            f"missing: a published version of inbound flow {MAIN_LINE['name']} "
            f"({MAIN_LINE['id']}) (a call route only sends calls to a published flow: its owner "
            "publishes it, this tool never does)",
        ),
        (
            (MAIN_LINE, {**OWN_BOT, "publishedVersion": None}),
            f"missing: a published version of bot flow {OWN_BOT['name']} ({OWN_BOT['id']}) (its "
            "owner publishes it, this tool never does)",
        ),
        (
            (MAIN_LINE, {**OWN_BOT, "type": "digitalbot"}),
            f"missing: a bot flow for phone calls ({OWN_BOT['name']} ({OWN_BOT['id']}) is a "
            'digitalbot flow, and a call runs a flow of type bot: rerun with --bot-flow "<name '
            'or id>")',
        ),
    ],
)
def test_a_flow_that_cannot_take_a_call_is_missing(tmp_path, folder, root, flows, said):
    fake = _fake(folder, SCAN_EXISTING)
    ready, lines, _ = _scan(_project(), fake, root, tmp_path, org=_org(*flows), **LINE)
    assert not ready and said in lines


def test_a_flow_read_that_fails_is_a_missing_line_not_an_error(tmp_path, folder, root):
    def broken(tool: str, args: dict) -> dict:  # as the org reads fail (org/dispatch.py)
        raise HarnessError(f"{tool}: the org did not answer")

    fake = _fake(folder, SCAN_EXISTING)
    session = _session(broken, tmp_path)
    ready, lines, _ = voice_setup.scan(
        _project(), "orders", session, fake, root=root, site=None, **LINE
    )
    assert not ready
    assert (
        f'missing: inbound flow "{MAIN_LINE["name"]}" (the inbound call flows of test could not '
        "be read: list_flows: the org did not answer)"
    ) in lines
    assert any(line.startswith("missing: the bot flow that carries") for line in lines)


def test_without_bot_flow_the_one_flow_of_the_monitor_target_is_used_and_said(
    tmp_path, folder, root
):
    project = _monitored(_project(), OWN_BOT)
    fake = _fake(folder, SCAN_EXISTING)
    ready, lines, facts = _scan(
        project, fake, root, tmp_path, org=_org(), inbound_flow=MAIN_LINE["id"]
    )
    assert ready and facts["line"] == EXISTING_LINE
    assert (
        f"ok: bot flow {OWN_BOT['name']} ({OWN_BOT['id']}) carries the AVA's turns (taken from "
        "the Monitor target of orders, which holds this one flow)"
    ) in lines


@pytest.mark.parametrize(
    ("monitored", "why"),
    [
        (None, "orders has no Monitor target in test"),
        (
            (OWN_BOT, {"id": "b-2", "name": "Second Bot"}),
            f"the Monitor target of orders holds 2 bot flows: {OWN_BOT['name']} "
            f"({OWN_BOT['id']}), Second Bot (b-2)",
        ),
        ("another AVA", "the Monitor target of orders is for another AVA (0a0a-other)"),
    ],
)
def test_without_bot_flow_and_without_one_monitored_flow_it_asks_for_bot_flow(
    tmp_path, folder, root, monitored, why
):
    project = _project()
    if monitored == "another AVA":
        project = _monitored(project, OWN_BOT, agent="0a0a-other")
    elif monitored:
        project = _monitored(project, *monitored)
    fake = _fake(folder, SCAN_EXISTING)
    ready, lines, facts = _scan(
        project, fake, root, tmp_path, org=_org(), inbound_flow=MAIN_LINE["id"]
    )
    assert not ready and "line" not in facts
    assert (
        f"missing: the bot flow that carries {AVA_NAME}'s turns ({why}: rerun with --bot-flow "
        '"<name or id>")'
    ) in lines


def test_a_bot_flow_past_a_cut_listing_is_asked_for_by_its_name(tmp_path, folder, root):
    class Many(type(_org())):
        """An org with more bot flows than one listing reads: only a listing by name holds it."""

        def _listed(self, tool: str, args: dict) -> dict:
            if tool == "list_bot_flows" and not args.get("name"):
                return {"flows": [], "truncated": True}
            return super()._listed(tool, args)

    org = Many(flows=(MAIN_LINE, OWN_BOT))
    fake = _fake(folder, SCAN_EXISTING)
    ready, _, facts = _scan(_project(), fake, root, tmp_path, org=org, **LINE)
    assert ready and facts["line"] == EXISTING_LINE
    asked = [ask for ask in org.asked if ask[0] == "list_bot_flows"]
    assert asked[-1] == ("list_bot_flows", {"name": OWN_BOT["name"]})


def test_a_bot_flow_the_inbound_flow_does_not_call_itself_is_noted_not_refused(
    tmp_path, folder, root
):
    answers = {**SCAN_EXISTING, ("gc-architect", "flow-dependencies"): _consumers(None, OTHER_LINE)}
    ready, lines, _ = _scan(_project(), _fake(folder, answers), root, tmp_path, org=_org(), **LINE)
    assert ready
    assert (
        f"note: {MAIN_LINE['name']} does not call {OWN_BOT['name']} itself (the org lists "
        f"{OTHER_LINE['name']} as calling it). If the test calls reach it another way, go on; if "
        "they never reach it, every tool-call check fails and no timing is read"
    ) in lines
    unread = {**SCAN_EXISTING, ("gc-architect", "flow-dependencies"): {"ok": False, "error": "x"}}
    ready, lines, _ = _scan(_project(), _fake(folder, unread), root, tmp_path, org=_org(), **LINE)
    assert ready and any(
        line.startswith("note: what calls Acme Orders Bot could not") for line in lines
    )


def test_a_flow_this_projects_voice_enable_created_is_not_an_existing_flow(tmp_path, folder, root):
    # Arrange: AVA returns has a template line; its inbound flow is named for AVA orders
    project = _set_up(_project(avas=("orders", "returns")), ava="returns")
    made = {"id": IDS[INBOUND_FLOW], "name": NAMES[INBOUND_FLOW], "type": "inboundcall"}
    org = _org({**made, "publishedVersion": "1.0"}, OWN_BOT)
    wanted = {"inbound_flow": IDS[INBOUND_FLOW], "bot_flow": OWN_BOT["id"]}

    # Act
    ready, lines, _ = _scan(
        project, _fake(folder, SCAN_EXISTING), root, tmp_path, org=org, **wanted
    )

    # Assert
    assert not ready
    assert any(
        line.startswith("missing: an inbound flow of your own (")
        and "this project's voice-enable created" in line
        for line in lines
    )


# --- enabling -----------------------------------------------------------------------------------


def test_enabling_creates_only_the_number_and_the_route_and_records_the_existing_line(
    tmp_path, folder, root, monkeypatch, capsys
):
    fake = _fake(folder, ENABLE_EXISTING)
    argv = (*ENABLE_ARGV, "--confirm-apply")
    assert _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *argv, org=_org()) == 0
    record = _written(folder).records[-1]
    assert (record.stage, record.status) == ("Voice setup", "pass")
    found = record.evidence
    assert found["line"] == EXISTING_LINE
    assert found["created"] == list(EXISTING_CREATED)  # no bot flow, no inbound flow
    assert found["objects"] == EXISTING_IDS and found["names"][CALL_ROUTE] == EXISTING_ROUTE
    assert found["summary"] == (
        f"Voice testing on for orders in test through the existing inbound flow "
        f"{MAIN_LINE['name']}: number {NUMBER}, site Example Site"
    )
    said = _out(capsys)
    yours = "your existing flow, used as it is: voice-cleanup never deletes it"
    assert f"  inbound flow: {MAIN_LINE['name']} ({MAIN_LINE['id']}; {yours})" in said
    assert f"  bot flow: {OWN_BOT['name']} ({OWN_BOT['id']}; {yours})" in said
    assert f"  call route: {EXISTING_ROUTE} ({IDS[CALL_ROUTE]})" in said
    # only the bundled setup wrote, and nothing named either existing flow in a write of its own
    assert {(skill, command) for skill, command, _ in fake.confirmed()} == {(MAIN, "dialin-setup")}
    assert voice_state.owned(_written(folder), "test") == {IDS[key] for key in EXISTING_CREATED}


def test_enabling_hands_the_bundled_setup_both_flows_by_id_marked_as_not_its_own(
    tmp_path, folder, root
):
    seen = []

    def dry(fake, args) -> dict:
        seen.append(_config(folder))  # config.json as the bundled dialin-setup reads it
        return _dry(ids=EXISTING_IDS, names=EXISTING_NAMES, **EXISTING_FLOWS_KEPT)

    applied = _applied(ids=EXISTING_IDS, names=EXISTING_NAMES, **EXISTING_FLOWS_KEPT)
    fake = _fake(folder, {**ENABLE_EXISTING, (MAIN, "dialin-setup"): [dry, applied]})
    _enable(_project(), fake, root, folder, tmp_path, org=_org(), **LINE)
    genesys = seen[0]["genesys"]
    assert genesys["inbound_flow"] == {
        "id": MAIN_LINE["id"],
        "name": MAIN_LINE["name"],
        "reused": True,
        "created_by_skill": False,
    }
    assert genesys["bot_flow"] == {
        "id": OWN_BOT["id"],
        "name": OWN_BOT["name"],
        "source": "existing",
        "created_by_skill": False,
    }
    assert genesys["call_route"]["name"] == EXISTING_ROUTE
    assert seen[0]["ava"]["mode"] == "direct" and seen[0]["ava"]["agent_id"] == AGENTS["orders"]
    # the flow's own settings apply: no template re-prompt time is claimed for it
    assert genesys["bot_settings"]["no_inputs_timeout_seconds"] is None
    assert genesys["platform_end_phrases"]  # the AVA's own last words still end a call
    after = _config(folder)["genesys"]  # and the marks stay once the setup is recorded
    assert after["inbound_flow"]["reused"] is True
    assert after["bot_flow"]["created_by_skill"] is False


def test_a_trunk_and_schema_the_org_already_has_are_not_created(tmp_path, folder, root):
    shared = {"trunk": "reuse", "evaluation_schema": "reuse", **EXISTING_FLOWS_KEPT}
    runs = [
        _dry(ids=EXISTING_IDS, names=EXISTING_NAMES, **shared),
        _applied(ids=EXISTING_IDS, names=EXISTING_NAMES, **shared),
    ]
    fake = _fake(folder, {**ENABLE_EXISTING, (MAIN, "dialin-setup"): runs})
    project, lines = _enable(_project(), fake, root, folder, tmp_path, org=_org(), **LINE)
    assert project.records[-1].evidence["created"] == [DID_POOL, CALL_ROUTE]
    assert any("BYOC trunk" in line and "already in the org" in line for line in lines)


@pytest.mark.parametrize(
    "plan",
    [
        {"bot_flow": "ok", "inbound_flow": "create"},  # the flow is gone: dialin-setup would
        {"bot_flow": "create", "inbound_flow": "ok"},  # import the template under its name
        {"bot_flow": "ok", "inbound_flow": "reuse"},
    ],
)
def test_a_dry_run_that_would_not_keep_both_flows_as_they_are_applies_nothing(
    tmp_path, folder, root, plan
):
    dry = _dry(ids=EXISTING_IDS, names=EXISTING_NAMES, **plan)
    fake = _fake(folder, {**ENABLE_EXISTING, (MAIN, "dialin-setup"): [dry]})
    project, lines = _enable(_project(), fake, root, folder, tmp_path, org=_org(), **LINE)
    record = project.records[-1]
    assert record.status == "fail" and record.evidence["created"] == []
    assert fake.confirmed() == []
    assert "instead of keeping" in record.evidence["reason"]
    assert "nothing was applied" in record.evidence["reason"]
    assert lines[-1] == "  nothing was created in test"


def test_a_dry_run_that_names_another_flow_id_applies_nothing(tmp_path, folder, root):
    other = {**EXISTING_IDS, INBOUND_FLOW: OTHER_LINE["id"]}
    dry = _dry(ids=other, names=EXISTING_NAMES, **EXISTING_FLOWS_KEPT)
    fake = _fake(folder, {**ENABLE_EXISTING, (MAIN, "dialin-setup"): [dry]})
    project, _ = _enable(_project(), fake, root, folder, tmp_path, org=_org(), **LINE)
    assert project.records[-1].status == "fail" and fake.confirmed() == []


# --- a dry run refused through flows already in the org sets nothing up ---------------------------


def _refused_dry_run(folder, root, tmp_path):
    """An enable through the existing flow whose dry run is refused before any write: its record
    holds the two named flows' ids (config.json names them) and nothing else."""
    dry = _dry(ids=EXISTING_IDS, names=EXISTING_NAMES, bot_flow="ok", inbound_flow="create")
    fake = _fake(folder, {**ENABLE_EXISTING, (MAIN, "dialin-setup"): [dry]})
    project, _ = _enable(_project(), fake, root, folder, tmp_path, org=_org(), **LINE)
    record = project.records[-1]
    assert record.status == "fail" and record.evidence["created"] == []
    held = {key: value for key, value in record.evidence["objects"].items() if value}
    assert held == {INBOUND_FLOW: MAIN_LINE["id"], BOT_FLOW: OWN_BOT["id"]}
    return project


def test_a_dry_run_refused_on_an_existing_flow_leaves_the_key_free_for_any_line(
    tmp_path, folder, root
):
    project = _refused_dry_run(folder, root, tmp_path)
    other = {**EXISTING_LINE, "inboundFlowId": OTHER_LINE["id"]}

    assert voice_state.line(project, "orders", "test") is None
    assert not voice_state.remains(project, "test")
    # neither a template line nor another flow is refused: nothing was set up
    voice_only.refuse_switch(project, "orders", "test", existing=False)
    voice_only.refuse_switch(project, "orders", "test", existing=True, line=other)


# --- the call route: only the one this folder's setup made ----------------------------------------

CREATE_ROUTE = ("gc-call-routing", "create-route")
# Another folder's call route into the same inbound flow, for the same number: the bundled setup
# takes it for this one's (dialin-setup.js planNumberAndPool and planRoute: its open hours go to
# the inbound flow config.json names).
THEIRS = "ffffffff-0000-4000-8000-0000000000c9"
THEIR_NAME = "Voice UAT (existing flow) - Acme Returns dial-in cccccccc"
MINE = "aaaaaaaa-0000-4000-8000-0000000000c8"
SHARED_KEPT = {"trunk": "ok", "did_pool": "ok", "evaluation_schema": "ok", **EXISTING_FLOWS_KEPT}


def _stopped_at_the_route(folder, route_answer):
    """An enable whose bundled route create stops on the division permission, then this tool's
    own create answers `route_answer`."""
    stop = _applied(
        "call_route", NO_PERMISSION, ids=EXISTING_IDS, names=EXISTING_NAMES, **EXISTING_FLOWS_KEPT
    )
    runs = [_dry(ids=EXISTING_IDS, names=EXISTING_NAMES, **EXISTING_FLOWS_KEPT), stop]
    return _fake(
        folder, {**ENABLE_EXISTING, (MAIN, "dialin-setup"): runs, CREATE_ROUTE: route_answer}
    )


def _first_run(folder, root, tmp_path, route_answer):
    fake = _stopped_at_the_route(folder, route_answer)
    project, _ = _enable(_project(), fake, root, folder, tmp_path, org=_org(), **LINE)
    return project, fake


def _resumed_on(project, folder, root, tmp_path, live, route_id: str, route_name: str):
    """voice-enable again, the bundled setup now planning the route `route_id` as this one's
    (reuse), as it does for any route into the same inbound flow for the number."""
    ids = {**EXISTING_IDS, CALL_ROUTE: route_id}
    names = {**EXISTING_NAMES, CALL_ROUTE: route_name}
    runs = [
        _dry(ids=ids, names=names, **SHARED_KEPT, call_route="reuse"),
        _applied(ids=ids, names=names, **SHARED_KEPT, call_route="reuse"),
    ]
    fake = _fake(folder, {**ENABLE_EXISTING, (MAIN, "dialin-setup"): runs}, live)
    resumed, _ = _enable(project, fake, root, folder, tmp_path, org=_org(), **LINE)
    return resumed, fake


def test_another_folders_route_into_the_same_inbound_flow_is_never_taken_for_made_here(
    tmp_path, folder, root
):
    # Arrange: this tool's route create answers a failure
    refused = {"ok": False, "error": {"message": "missing routing:callRoute:add there too"}}
    project, first = _first_run(folder, root, tmp_path, refused)
    live = {**first.live.objects, THEIRS: {"name": THEIR_NAME}}  # another folder's route since

    # Act: resumed, the bundled setup takes the other folder's route for this one's
    resumed, fake = _resumed_on(project, folder, root, tmp_path, live, THEIRS, THEIR_NAME)
    after, _ = _cleanup(resumed, fake, folder, tmp_path)

    # Assert: a create that answered a failure made nothing, and the route found is not ours
    assert CALL_ROUTE not in project.records[-1].evidence["created"]
    record = resumed.records[-1]
    assert record.evidence["objects"][CALL_ROUTE] == THEIRS
    assert CALL_ROUTE not in record.evidence["created"]
    assert THEIRS not in voice_state.owned(resumed, "test")
    assert THEIRS not in _deleted_ids(fake) and THEIRS in fake.live.objects
    assert after.records[-1].status == "pass"


def test_a_route_an_older_record_says_was_made_unfound_is_not_credited_to_another(
    tmp_path, folder, root
):
    # Arrange: a failed setup written before this fix: the route counted as made, with no id and
    # nothing of what its create answered
    project, first = _first_run(folder, root, tmp_path, {"ok": False, "error": {"message": "x"}})
    evidence = {**project.records[-1].evidence, "created": [TRUNK, DID_POOL, SCHEMA, CALL_ROUTE]}
    older = _record(_project(), voice_setup.VOICE_SETUP_STAGE, status="fail", **evidence)
    live = {**first.live.objects, THEIRS: {"name": THEIR_NAME}}

    # Act
    resumed, _ = _resumed_on(older, folder, root, tmp_path, live, THEIRS, THEIR_NAME)

    # Assert
    assert CALL_ROUTE not in resumed.records[-1].evidence["created"]
    assert THEIRS not in voice_state.owned(resumed, "test")


def test_the_route_this_tool_made_is_credited_when_a_later_run_finds_it(tmp_path, folder, root):
    # Arrange: this tool's create made the route, and the org never listed it in that run
    made = {"ok": True, "dryRun": False, "response": {"id": MINE, "name": EXISTING_ROUTE}}
    project, first = _first_run(folder, root, tmp_path, made)
    live = {**first.live.objects, MINE: {"name": EXISTING_ROUTE}}

    # Act: resumed, the bundled setup finds it
    resumed, _ = _resumed_on(project, folder, root, tmp_path, live, MINE, EXISTING_ROUTE)

    # Assert
    assert project.records[-1].evidence["routeMade"] == {"id": MINE, "name": EXISTING_ROUTE}
    assert CALL_ROUTE in resumed.records[-1].evidence["created"]
    assert MINE in voice_state.owned(resumed, "test")


def test_the_route_this_tool_made_does_not_lend_its_credit_to_another_found_later(
    tmp_path, folder, root
):
    made = {"ok": True, "dryRun": False, "response": {"id": MINE, "name": EXISTING_ROUTE}}
    project, first = _first_run(folder, root, tmp_path, made)
    live = {**first.live.objects, MINE: {"name": EXISTING_ROUTE}, THEIRS: {"name": THEIR_NAME}}

    resumed, _ = _resumed_on(project, folder, root, tmp_path, live, THEIRS, THEIR_NAME)

    assert CALL_ROUTE not in resumed.records[-1].evidence["created"]
    assert THEIRS not in voice_state.owned(resumed, "test")


def test_a_flow_the_apply_made_under_your_flows_name_is_recorded_as_made_and_the_setup_fails(
    tmp_path, folder, root
):
    # Arrange: the flow vanished after the dry run, and the apply imported a template in its place
    stray = {**EXISTING_IDS, INBOUND_FLOW: "dddddddd-0000-4000-8000-0000000000d9"}
    runs = [
        _dry(ids=EXISTING_IDS, names=EXISTING_NAMES, **EXISTING_FLOWS_KEPT),
        _applied(ids=stray, names=EXISTING_NAMES, bot_flow="ok"),
    ]
    fake = _fake(folder, {**ENABLE_EXISTING, (MAIN, "dialin-setup"): runs})

    # Act
    project, _ = _enable(_project(), fake, root, folder, tmp_path, org=_org(), **LINE)

    # Assert: what the apply made is this project's to clean up; your flow's id never is
    record = project.records[-1]
    assert record.status == "fail" and "did not keep" in record.evidence["reason"]
    assert INBOUND_FLOW in record.evidence["created"]
    owned = voice_state.owned(project, "test")
    assert stray[INBOUND_FLOW] in owned and not owned & EXISTING_FLOW_IDS


def test_a_failed_setup_resumes_with_the_same_flow_and_says_so(tmp_path, folder, root):
    stopped = _applied(
        "call_route", "boom", ids=EXISTING_IDS, names=EXISTING_NAMES, **EXISTING_FLOWS_KEPT
    )
    runs = [_dry(ids=EXISTING_IDS, names=EXISTING_NAMES, **EXISTING_FLOWS_KEPT), stopped]
    fake = _fake(folder, {**ENABLE_EXISTING, (MAIN, "dialin-setup"): runs})
    project, lines = _enable(_project(), fake, root, folder, tmp_path, org=_org(), **LINE)
    assert project.records[-1].status == "fail"
    assert "with the same --inbound-flow" in lines[-1]
    again = _fake(folder, ENABLE_EXISTING, fake.live.objects)
    project, _ = _enable(project, again, root, folder, tmp_path, org=_org(), **LINE)
    assert project.records[-1].status == "pass"
    assert not voice_state.owned(project, "test") & EXISTING_FLOW_IDS


# --- one kind of line at a time -----------------------------------------------------------------


@pytest.mark.parametrize("confirm", [(), ("--confirm-apply",)])
def test_a_key_on_a_template_line_is_not_moved_to_an_existing_flow(
    tmp_path, folder, root, monkeypatch, capsys, confirm
):
    fake = _fake(folder, ENABLE_EXISTING)
    org = _org()
    project = _set_up(_project())
    argv = (*ENABLE_ARGV, *confirm)
    assert _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv, org=org) == 2
    assert fake.calls == [] and org.asked == []
    assert len(_written(folder).records) == len(project.records)
    said = _out(capsys)
    assert "is set up on a template test line" in said
    assert "voice-cleanup --org test --ava orders --line-only --confirm-delete first" in said


@pytest.mark.parametrize("confirm", [(), ("--confirm-apply",)])
def test_a_key_on_an_existing_flow_is_not_moved_to_a_template_line(
    tmp_path, folder, root, monkeypatch, capsys, confirm
):
    fake = _fake(folder)
    argv = ("voice-enable", "--ava", "orders", "--org", "test", *confirm)
    assert _cli(monkeypatch, tmp_path, folder, root, _on_existing(), fake, *argv) == 2
    assert fake.calls == []
    said = _out(capsys)
    assert f"runs through the existing inbound flow {MAIN_LINE['name']} ({MAIN_LINE['id']})" in said
    assert "voice-cleanup --org test --ava orders --line-only --confirm-delete first" in said


def test_a_key_on_an_existing_flow_is_not_moved_to_another_flow(tmp_path, folder, root):
    fake = _fake(folder, SCAN_EXISTING)
    other = {"inbound_flow": OTHER_LINE["id"], "bot_flow": OWN_BOT["id"]}
    with pytest.raises(VoiceRefused, match="runs through the existing inbound flow Acme Main"):
        _scan(_on_existing(), fake, root, tmp_path, org=_org(), **other)
    assert fake.confirmed() == []


def test_a_failed_template_setup_is_not_resumed_on_an_existing_flow(tmp_path, folder, root):
    # A template setup that made its inbound flow before the org listed it: resumed on an
    # existing flow, that flow's id would be read as the one this project made.
    objects = {**IDS, INBOUND_FLOW: None, CALL_ROUTE: None}
    project = _set_up(_project(), status="fail", objects=objects)
    fake = _fake(folder, ENABLE_EXISTING)
    with pytest.raises(VoiceRefused, match="is set up on a template test line"):
        _enable(project, fake, root, folder, tmp_path, org=_org(), **LINE)
    assert fake.calls == []


def test_after_a_cleanup_the_key_can_take_the_other_kind_of_line(tmp_path, folder, root):
    # Arrange: on an existing flow, then cleaned up; config.json still names your two flows
    project, fake = _enabled(folder, root, tmp_path)
    project, _ = _cleanup(project, fake, folder, tmp_path)
    assert project.records[-1].status == "pass"
    seen = []

    def dry(fake, args) -> dict:
        seen.append(_config(folder)["genesys"])
        return _dry()

    template = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): [dry, _applied()]})

    # Act: a template line for the same key
    project, _ = _enable(project, template, root, folder, tmp_path)

    # Assert: the bundled setup is given the template's own names and neither of your flows
    assert project.records[-1].status == "pass" and "line" not in project.records[-1].evidence
    assert seen[0]["bot_flow"] == {
        "id": None,
        "name": NAMES[BOT_FLOW],
        "source": "template",
        "created_by_skill": True,
    }
    assert seen[0]["inbound_flow"] == {"id": None, "name": NAMES[INBOUND_FLOW]}
    assert seen[0]["call_route"]["name"] == NAMES[CALL_ROUTE]
    assert seen[0]["call_route"]["id"] is None


# --- cleanup ------------------------------------------------------------------------------------


def test_the_listing_keeps_both_existing_flows_and_deletes_nothing(
    tmp_path, folder, root, monkeypatch, capsys
):
    project, fake = _enabled(folder, root, tmp_path)
    before = len(fake.calls)
    argv = ("voice-cleanup", "--org", "test")
    assert _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv) == 0
    said = _out(capsys)
    why = "your existing flow, used as it is: voice-cleanup never deletes or changes it"
    assert f"  keep: inbound flow {MAIN_LINE['name']} ({MAIN_LINE['id']}): {why}" in said
    assert f"  keep: bot flow {OWN_BOT['name']} ({OWN_BOT['id']}): {why}" in said
    assert f"  delete: DID pool {NUMBER} ({IDS[DID_POOL]})" in said
    assert f"  delete: call route {EXISTING_ROUTE} ({IDS[CALL_ROUTE]})" in said
    assert f"  delete: BYOC trunk {NAMES[TRUNK]} ({IDS[TRUNK]})" in said
    assert "disagrees" not in said  # the bundled teardown's own plan deletes neither flow
    assert [call for call in fake.calls[before:] if "--confirm-delete" in call[2]] == []
    assert EXISTING_FLOW_IDS <= set(fake.live.objects)


def test_cleanup_deletes_the_number_and_the_route_and_never_the_existing_flows(
    tmp_path, folder, root
):
    project, fake = _enabled(folder, root, tmp_path)
    read = []  # config.json each time the bundled teardown reads it
    torn = fake.live.teardown

    def teardown(workspace, args):
        read.append(_config(folder)["genesys"])
        return torn(workspace, args)

    fake.live.teardown = teardown

    after, lines = _cleanup(project, fake, folder, tmp_path)

    record = after.records[-1]
    assert record.status == "pass"
    assert set(record.evidence["deletedIds"]) == {IDS[key] for key in EXISTING_CREATED}
    assert set(fake.live.objects) == EXISTING_FLOW_IDS  # all that is left is yours
    # no delete was ever sent for either flow, by the bundled teardown or by a helper
    assert not _deleted_ids(fake) & EXISTING_FLOW_IDS
    for flow_id in EXISTING_FLOW_IDS:
        assert _touched(fake, flow_id) == []
    # and the bundled teardown could not have reached them: its config.json held neither id
    assert read and all(
        seen["inbound_flow"]["id"] is None and seen["bot_flow"]["id"] is None for seen in read
    )
    why = "your existing flow, used as it is: voice-cleanup never deletes or changes it"
    assert f"  left: inbound flow {MAIN_LINE['name']} ({MAIN_LINE['id']}): {why}" in lines
    assert f"  left: bot flow {OWN_BOT['name']} ({OWN_BOT['id']}): {why}" in lines
    assert f"  deleted: call route {EXISTING_ROUTE} ({IDS[CALL_ROUTE]})" in lines
    assert voice_state.enabled(after, "orders", "test") is None


def test_a_trunk_and_schema_this_project_did_not_create_are_kept(tmp_path, folder, root):
    project, fake = _enabled(folder, root, tmp_path)
    found = project.records[-1]
    evidence = {**found.evidence, "created": [DID_POOL, CALL_ROUTE]}
    project = _record(_project(), "Voice setup", **evidence)

    after, _ = _cleanup(project, fake, folder, tmp_path)

    assert set(after.records[-1].evidence["deletedIds"]) == {IDS[DID_POOL], IDS[CALL_ROUTE]}
    assert set(fake.live.objects) == EXISTING_FLOW_IDS | {IDS[TRUNK], IDS[SCHEMA]}


def test_a_config_edited_to_call_the_existing_flows_its_own_still_deletes_neither(
    tmp_path, folder, root
):
    # Arrange: both flows carry a Voice UAT name live, and config.json was edited by hand so that
    # the bundled teardown, left to itself, would delete them (teardown.js teardownTargets)
    live = _live(EXISTING_IDS, EXISTING_NAMES)
    live[MAIN_LINE["id"]] = {"name": "Voice UAT - Acme Main Line"}
    live[OWN_BOT["id"]] = {**live[OWN_BOT["id"]], "name": "Voice UAT - Acme Orders Bot"}
    project, fake = _enabled(folder, root, tmp_path, live)

    def own(config: dict) -> None:
        config["ava"]["mode"] = "test_copy"
        config["genesys"]["inbound_flow"] = {"id": MAIN_LINE["id"], "name": "x"}
        config["genesys"]["bot_flow"] = {"id": OWN_BOT["id"], "source": "template"}
        config["genesys"]["bot_flow"]["created_by_skill"] = True

    _edit(folder, own)
    alone = fake.live.teardown(folder / "voice", ("--slug", "orders"))
    assert {row["id"] for row in alone["would_delete"]} >= EXISTING_FLOW_IDS  # the danger is real

    # Act
    after, _ = _cleanup(project, fake, folder, tmp_path)

    # Assert
    assert after.records[-1].status == "pass"
    assert EXISTING_FLOW_IDS <= set(fake.live.objects)
    assert not _deleted_ids(fake) & EXISTING_FLOW_IDS


def test_a_missing_config_is_rebuilt_without_the_existing_flows(tmp_path, folder, root):
    project, fake = _enabled(folder, root, tmp_path)
    config = folder / "voice" / ".ava-lifecycle" / "orders" / "voice-uat" / "config.json"
    config.unlink()
    read = []
    torn = fake.live.teardown

    def teardown(workspace, args):
        read.append(json.loads(config.read_text())["genesys"])
        return torn(workspace, args)

    fake.live.teardown = teardown

    after, _ = _cleanup(project, fake, folder, tmp_path)

    assert after.records[-1].status == "pass" and not config.exists()
    assert read and all("inbound_flow" not in seen and "bot_flow" not in seen for seen in read)
    assert set(fake.live.objects) == EXISTING_FLOW_IDS


def test_a_cleanup_that_refuses_leaves_config_json_naming_the_flows_again(tmp_path, folder, root):
    # Arrange: config.json names a trunk the records do not hold, so cleanup refuses
    project, fake = _enabled(folder, root, tmp_path)
    foreign = "ffffffff-0000-4000-8000-0000000000aa"
    fake.live.objects[foreign] = {"name": "Voice UAT - Someone's dial-in"}
    trunk = {"trunk_base_id": foreign, "name": "Voice UAT - Someone's dial-in"}
    _edit(folder, lambda config: config["genesys"].update(vendor_assets={"x": {"trunk": trunk}}))

    # Act
    with pytest.raises(VoiceRefused, match="disagrees with the project's records"):
        _cleanup(project, fake, folder, tmp_path)

    # Assert: nothing deleted, and voice testing can go on (gc-check reads both ids)
    genesys = _config(folder)["genesys"]
    assert genesys["inbound_flow"]["id"] == MAIN_LINE["id"]
    assert genesys["bot_flow"]["id"] == OWN_BOT["id"]
    assert _deleted_ids(fake) == set()


@pytest.mark.parametrize("stop", [KeyboardInterrupt, OSError])
def test_a_cleanup_stopped_part_way_through_its_configs_puts_the_flow_ids_back(
    tmp_path, folder, root, monkeypatch, stop
):
    # Arrange: two keys through the same flow; orders' config.json is hidden first, then the one
    # rebuilt for returns (whose file is gone) stops the cleanup: an interrupt, or a fault
    project, fake = _enabled(folder, root, tmp_path)
    both = _set_up(
        project.with_ava("returns", "Acme Returns"),
        ava="returns",
        created=EXISTING_CREATED,
        objects=EXISTING_IDS,
        names=EXISTING_NAMES,
        line=EXISTING_LINE,
    )

    def stopped(*args, **kwargs):
        raise stop("stopped while rebuilding returns' config.json")

    monkeypatch.setattr(voice_teardown, "_rebuild", stopped)

    # Act
    with pytest.raises(stop):
        _cleanup(both, fake, folder, tmp_path)

    # Assert: nothing deleted, and orders' config.json names both flows again
    genesys = _config(folder)["genesys"]
    assert genesys["inbound_flow"]["id"] == MAIN_LINE["id"]
    assert genesys["bot_flow"]["id"] == OWN_BOT["id"]
    assert _deleted_ids(fake) == set()


def test_cleaning_one_key_keeps_what_another_key_on_the_same_flow_still_uses(
    tmp_path, folder, root
):
    # AVA returns runs through the same flow, on the route and number AVA orders made
    project, fake = _enabled(folder, root, tmp_path)
    shared = _set_up(
        project.with_ava("returns", "Acme Returns"),
        ava="returns",
        created=(),
        objects=EXISTING_IDS,
        names=EXISTING_NAMES,
        line=EXISTING_LINE,
    )

    after, lines = _cleanup(shared, fake, folder, tmp_path, ava="orders")

    assert _deleted_ids(fake) == set()
    assert any("AVA returns of this project still uses it here" in line for line in lines)
    assert voice_state.enabled(after, "returns", "test") is not None


# --- config.json, as the bundled teardown itself reads it ---------------------------------------


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_the_bundled_teardown_itself_keeps_both_flows_as_enabling_leaves_config_json(
    tmp_path, folder, root
):
    _enabled(folder, root, tmp_path)
    # every object live under a Voice UAT name: only the marks in config.json can keep a flow
    live = {object_id: f"Voice UAT - {key}" for key, object_id in EXISTING_IDS.items()}

    rows = {row["id"]: row for row in _bundled_plan(_config(folder), live)}

    assert rows[MAIN_LINE["id"]]["decision"] == "keep"
    assert rows[OWN_BOT["id"]]["decision"] == "keep"
    assert rows[IDS[CALL_ROUTE]]["decision"] == "delete"


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_the_bundled_teardown_itself_cannot_reach_a_flow_voice_cleanup_hid(tmp_path, folder, root):
    project, _ = _enabled(folder, root, tmp_path)
    # the worst config.json: edited to call both flows this tool's own, in a mode that deletes
    config = _config(folder)
    config["ava"]["mode"] = "test_copy"
    config["genesys"]["inbound_flow"] = {"id": MAIN_LINE["id"], "name": "x"}
    config["genesys"]["bot_flow"] = {"id": OWN_BOT["id"], "created_by_skill": True}
    live = {object_id: f"Voice UAT - {key}" for key, object_id in EXISTING_IDS.items()}
    assert {
        row["id"] for row in _bundled_plan(config, live) if row["decision"] == "delete"
    } >= EXISTING_FLOW_IDS

    # Act: config.json as voice-cleanup hands it to the bundled teardown
    deletable = voice_state.owned(project, "test")
    handed = voice_config.hidden(
        voice_config.for_cleanup(config, deletable), voice_state.existing_flows(project, "test")
    )

    # Assert: the bundled teardown plans nothing for either flow, and deletes only the route
    rows = _bundled_plan(handed, live)
    assert not {row["id"] for row in rows} & EXISTING_FLOW_IDS
    assert [row["id"] for row in rows if row["decision"] == "delete"] == [
        IDS[CALL_ROUTE],
        IDS[SCHEMA],
    ]
