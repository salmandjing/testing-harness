"""voice-reuse: what voice-enable would reuse in the org and what it would make, object by object,
before anything is made. Voice testing needs six objects; the trunk, the number and the schema are
reused whenever the org has them, and only the line's own (a bot flow that reaches the AVA with no
keypress in front, its inbound flow and the route) need making. The answer is voice-enable's own
dry run, on a scratch copy of the workspace: nothing reaches the org or the project folder. The
bundled CLI and the org are fakes (fixtures/voice/voice_kit.py); every name and id is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json

import pytest
from voice_flow_kit import (
    EXISTING_FLOWS_KEPT,
    EXISTING_IDS,
    EXISTING_NAMES,
    LINE,
    MAIN_LINE,
    OWN_BOT,
    SCAN_EXISTING,
    _org,
)
from voice_kit import (
    BOT_FLOW,
    CALL_ROUTE,
    ENABLE,
    IDS,
    NAMES,
    ORG_NAME,
    SCHEMA,
    TRUNK,
    FakeVoiceCli,
    LiveOrg,
    Org_,
    _cli,
    _clone,
    _dry,
    _launch,
    _out,
    _project,
    _project_folder,
    _session,
    _set_up,
    _workspace,
    _written,
    write_key,
)

from testing_harness import cli_voice, voice_numbers, voice_reuse
from testing_harness.harness.client import HarnessError
from testing_harness.voice_cli import MAIN
from testing_harness.voice_config import LABELS

REUSE_ARGS = ("voice-reuse", "--ava", "orders", "--org", "test")
SHARED_STEPS = {"trunk": "reuse", "did_pool": "reuse", "evaluation_schema": "reuse"}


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


class _Scratch:
    """voice-reuse's runner for its scratch workspace: one fake per run, kept to look at after."""

    def __init__(self, answers) -> None:
        self.answers, self.fakes = answers, []

    def __call__(self, workspace: Path) -> FakeVoiceCli:
        fake = FakeVoiceCli(self.answers, workspace, LiveOrg({}))
        self.fakes.append(fake)
        return fake


def _answers(dry: dict, scan=None) -> dict:
    return {**ENABLE, **(scan or {}), (MAIN, "dialin-setup"): [dry]}


def _plan(project, scratch, root, folder, tmp_path, org=None, **line):
    session = _session(org if org is not None else Org_(), tmp_path)
    return voice_reuse.plan(
        project, "orders", session, scratch, root=root, workspace=folder / "voice", site=None,
        **line,
    )  # fmt: skip


def test_an_org_with_nothing_of_voice_testing_makes_all_six_and_says_why(tmp_path, folder, root):
    # Arrange
    scratch = _Scratch(_answers(_dry()))

    # Act
    ready, lines = _plan(_project(), scratch, root, folder, tmp_path)

    # Assert
    assert ready
    made = [line for line in lines if line.startswith("  make: ")]
    assert len(made) == 6
    assert f"  make: {LABELS[BOT_FLOW]} {NAMES[BOT_FLOW]}: {voice_reuse.MADE_WHY[BOT_FLOW]}" in made
    assert "no menu or keypress in front" in voice_reuse.MADE_WHY[BOT_FLOW]
    assert "In all: 0 reused, 6 made." in lines
    assert lines[-1] == voice_reuse.NOTHING_WRITTEN


def test_the_trunk_number_and_schema_already_in_the_org_are_reused_and_left_by_cleanup(
    tmp_path, folder, root
):
    # Act
    ready, lines = _plan(_project(), _Scratch(_answers(_dry(**SHARED_STEPS))), root, folder,
                         tmp_path)  # fmt: skip

    # Assert
    assert ready
    assert f"  reuse: BYOC trunk {NAMES[TRUNK]} ({IDS[TRUNK]}): {voice_reuse.FOUND}" in lines
    assert (
        f"  reuse: conversation schema {NAMES[SCHEMA]} ({IDS[SCHEMA]}): {voice_reuse.FOUND}"
        in lines
    )
    assert "In all: 3 reused, 3 made." in lines


def test_objects_this_project_made_for_an_earlier_line_are_reused_as_its_own(
    tmp_path, folder, root
):
    # Arrange: a setup made all six; its workspace holds their ids, so the dry run finds them
    _workspace(folder)
    kept = {"trunk": "ok", "did_pool": "ok", "evaluation_schema": "ok"}
    scratch = _Scratch(_answers(_dry(**kept)))

    # Act
    _, lines = _plan(_set_up(_project()), scratch, root, folder, tmp_path)

    # Assert: the workspace was copied, not made again by init
    assert f"  reuse: BYOC trunk {NAMES[TRUNK]} ({IDS[TRUNK]}): {voice_reuse.OURS}" in lines
    assert (MAIN, "init") not in scratch.fakes[0].commands()


def test_nothing_reaches_the_org_the_project_or_its_workspace(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange
    scratch = _Scratch(_answers(_dry(**SHARED_STEPS)))
    monkeypatch.setattr(cli_voice, "_runner_at", lambda session, workspace: scratch(workspace))
    before = json.dumps(_project().to_dict())

    # Act
    code = _cli(monkeypatch, tmp_path, folder, root, _project(), None, *REUSE_ARGS)

    # Assert: a dry run only; the scratch workspace is gone and the project's never made
    assert code == 0
    fake = scratch.fakes[0]
    assert fake.confirmed() == []
    assert fake.args_of(MAIN, "dialin-setup") == [("--slug", "orders")]
    assert not fake.workspace.exists()
    assert not (folder / "voice").exists()
    assert json.dumps(_written(folder).to_dict()) == before
    said = _out(capsys)
    assert "voice-enable --confirm-apply for orders in test (Example Test Org) would:" in said
    assert "In all: 3 reused, 3 made." in said


def test_through_your_own_flow_both_flows_are_reused_as_yours(tmp_path, folder, root):
    # Arrange
    dry = _dry(ids=EXISTING_IDS, names=EXISTING_NAMES, **EXISTING_FLOWS_KEPT)
    scratch = _Scratch(_answers(dry, SCAN_EXISTING))

    # Act
    ready, lines = _plan(_project(), scratch, root, folder, tmp_path, org=_org(), **LINE)

    # Assert
    assert ready
    assert f"  reuse: bot flow {OWN_BOT['name']} ({OWN_BOT['id']}): {voice_reuse.YOURS}" in lines
    assert (
        f"  reuse: inbound flow {MAIN_LINE['name']} ({MAIN_LINE['id']}): {voice_reuse.YOURS}"
        in lines
    )
    assert f"  make: call route {EXISTING_NAMES[CALL_ROUTE]}: " in "\n".join(lines)


def test_a_trunk_the_setup_would_change_is_said_as_a_change(tmp_path, folder, root):
    # Arrange: an update step names the trunk it changes by id (dialin-setup.js planTrunk)
    dry = _dry(trunk="update")
    dry["steps"] = [{**s, "id": IDS[TRUNK]} if s["step"] == "trunk" else s for s in dry["steps"]]

    # Act
    _, lines = _plan(_project(), _Scratch(_answers(dry)), root, folder, tmp_path)

    # Assert
    assert any(line.startswith(f"  change: BYOC trunk {NAMES[TRUNK]} ({IDS[TRUNK]}): ")
               for line in lines)  # fmt: skip
    assert "In all: 0 reused, 5 made, 1 changed." in lines


def test_a_plan_voice_enable_would_refuse_is_not_ready_and_says_why(tmp_path, folder, root):
    # Arrange: the number is blocked in the dry run
    dry = _dry(did_pool="blocked")

    # Act
    ready, lines = _plan(_project(), _Scratch(_answers(dry)), root, folder, tmp_path)

    # Assert
    assert not ready
    assert any(line.startswith("voice-enable would stop before it applies anything: ")
               for line in lines)  # fmt: skip


def test_without_what_the_scan_needs_nothing_is_planned(tmp_path, folder, root):
    # Arrange: no usable OpenAI key
    write_key(root, "nothing here\n")
    scratch = _Scratch(_answers(_dry()))

    # Act
    ready, lines = _plan(_project(), scratch, root, folder, tmp_path)

    # Assert
    assert not ready
    assert lines[0].startswith("missing: the OpenAI key")
    assert "voice-reuse asks the org through voice-enable's own setup" in lines[-1]
    assert (MAIN, "dialin-setup") not in scratch.fakes[0].commands()


def test_an_ava_already_on_is_not_ready_and_says_what_it_uses(tmp_path, folder, root):
    # Arrange: voice testing on; the dry run finds all six by the ids its workspace holds
    _workspace(folder)
    every = {key: "ok" for key in ("trunk", "did_pool", "evaluation_schema", "bot_flow",
                                   "inbound_flow", "call_route")}  # fmt: skip

    # Act
    ready, lines = _plan(_set_up(_project()), _Scratch(_answers(_dry(**every))), root, folder,
                         tmp_path)  # fmt: skip

    # Assert: voice-enable would refuse it, so voice-reuse says so
    assert not ready
    assert lines[0] == f"Voice testing is already on for orders in test ({ORG_NAME}); it uses:"
    assert any("voice testing is already on for orders: voice-cleanup --ava orders --line-only"
               in line for line in lines)  # fmt: skip


# The ten fictional test numbers: each line needs one of its own, so an org has room for ten
# lines. On 2026-12-11 six were taken, two by lines no project here knew of.
def _route(route_id: str, name: str, *numbers: str) -> dict:
    return {"id": route_id, "name": name, "numbers": list(numbers)}


def test_it_says_how_many_of_the_ten_test_numbers_are_free(tmp_path, folder, root):
    # Act: an org with no call route on any of them
    _, lines = _plan(_project(), _Scratch(_answers(_dry())), root, folder, tmp_path)

    # Assert
    assert voice_numbers.free_line(10, "test") in lines


def test_it_names_the_route_on_each_test_number_in_use_and_whose_it_is(tmp_path, folder, root):
    # Arrange: this project's line, another line, and a real number that is not a test number
    _workspace(folder)
    routes = [
        _route(IDS[CALL_ROUTE], NAMES[CALL_ROUTE], "+442079460120"),
        _route("route-x", "Voice UAT - Old Line dial-in", "+442079460123"),
        _route("route-r", "Main line", "+13175550100"),
    ]
    scratch = _Scratch(_answers(_dry(**SHARED_STEPS)))

    # Act
    _, lines = _plan(_set_up(_project()), scratch, root, folder, tmp_path,
                     org=Org_(routes=routes))  # fmt: skip

    # Assert
    assert voice_numbers.free_line(8, "test") in lines
    said = "\n".join(lines)
    assert (
        f"  in use: +442079460120 by call route {NAMES[CALL_ROUTE]} ({IDS[CALL_ROUTE]}): "
        f"{voice_numbers.OURS}" in said
    )
    assert (
        f"  in use: +442079460123 by call route Voice UAT - Old Line dial-in (route-x): "
        f"{voice_numbers.NOT_OURS}" in said
    )
    assert "+13175550100" not in said
    assert lines.count(voice_numbers.NOT_OURS_FIX) == 1


def test_a_failed_read_of_the_routes_still_lists_what_would_be_made(tmp_path, folder, root):
    # Arrange
    org = Org_(routes=HarnessError("list_call_routes: 403 missing permission"))

    # Act
    ready, lines = _plan(_project(), _Scratch(_answers(_dry())), root, folder, tmp_path, org=org)

    # Assert
    assert ready
    assert any(line.startswith("Test numbers: not read (") for line in lines)
    assert "In all: 0 reused, 6 made." in lines


def test_when_every_test_number_is_taken_the_refusal_says_how_to_free_one(tmp_path, folder, root):
    # Arrange: dialin-setup blocks the number, naming a --number option this tool does not have
    dry = _dry(did_pool="blocked")
    dry["steps"] = [
        {**s, "detail": "+442079460120 and every spare fictional number from +442079460120 to "
                        "+442079460129 are routed already; pick one with --number."}
        if s["step"] == "did_pool" else s
        for s in dry["steps"]
    ]  # fmt: skip

    # Act
    ready, lines = _plan(_project(), _Scratch(_answers(dry)), root, folder, tmp_path)

    # Assert
    assert not ready
    refused = next(line for line in lines if line.startswith("voice-enable would stop"))
    assert "--number" not in refused
    assert voice_numbers.ALL_TAKEN in refused


def test_a_number_on_a_route_in_a_division_these_credentials_cannot_see_is_in_use(
    tmp_path, folder, root
):
    # Arrange: no route listed holds +442079460121, but its DID is assigned to one (2026-12-11:
    # a role scoped to one division hid a route, and the setup took the number)
    sites = ENABLE[("gc-telephony", "list")]
    dids = {
        "ok": True,
        "entities": [
            {"phoneNumber": "+442079460121", "ownerType": "IVR_CONFIG",
             "owner": {"id": "ivr-hidden", "name": "Voice UAT - Elsewhere dial-in"}},
            {"phoneNumber": "+13175550100", "ownerType": "IVR_CONFIG",
             "owner": {"id": "ivr-real", "name": "Main line"}},
        ],
    }  # fmt: skip
    scratch = _Scratch({**_answers(_dry()), ("gc-telephony", "list"): [sites, dids]})

    # Act
    _, lines = _plan(_project(), scratch, root, folder, tmp_path)

    # Assert
    assert voice_numbers.free_line(9, "test") in lines
    said = "\n".join(lines)
    assert (
        "  in use: +442079460121 by call route Voice UAT - Elsewhere dial-in (ivr-hidden): "
        f"{voice_numbers.HIDDEN}" in said
    )
    assert "Main line" not in said


def test_this_projects_own_route_seen_only_by_its_did_is_said_as_its_own(tmp_path, folder, root):
    # Arrange: the project's route, not listed yet, found by its number's DID assignment
    sites = ENABLE[("gc-telephony", "list")]
    dids = {
        "ok": True,
        "entities": [
            {
                "phoneNumber": "+442079460120",
                "ownerType": "IVR_CONFIG",
                "owner": {"id": IDS[CALL_ROUTE], "name": NAMES[CALL_ROUTE]},
            }
        ],
    }
    _workspace(folder)
    scratch = _Scratch({**_answers(_dry(**SHARED_STEPS)), ("gc-telephony", "list"): [sites, dids]})

    # Act
    _, lines = _plan(_set_up(_project()), scratch, root, folder, tmp_path)

    # Assert
    said = "\n".join(lines)
    assert f"({IDS[CALL_ROUTE]}): {voice_numbers.OURS}" in said
    assert voice_numbers.NOT_OURS_FIX not in lines
