"""voice-cleanup (voice_setup). The
project's records are the truth for what it created: before the bundled teardown may delete
anything, each workspace config.json is re-marked from them and teardown's dry run is compared with
them id by id; a config.json that disagrees refuses the cleanup with nothing deleted, and one that
is gone is rebuilt from the records. The bot flow copy, the DID pool and the trunk are deleted by
id only when they match what was recorded exactly. Per AVA: cleaning one leaves the shared trunk
and schema to the AVA still using them. The fake bundled CLI answers from a test org that behaves
as the real one did on 2026-12-03 (a BYOC trunk referenced by its own instances, a deleted consumer
still listed) and whose teardown reads config.json as teardown.js does
(fixtures/voice/voice_org_kit.py); every org, id, name, key and secret is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
from pathlib import Path

import pytest
from voice_flow_kit import (
    EXISTING_CREATED,
    EXISTING_FLOW_IDS,
    EXISTING_IDS,
    EXISTING_LINE,
    EXISTING_NAMES,
    _on_existing,
)
from voice_kit import (
    BOT_FLOW,
    CALL_ROUTE,
    DID_POOL,
    ENABLE,
    IDS,
    INBOUND_FLOW,
    NAMES,
    NUMBER,
    OBJECTS,
    OTHER_ORG_ID,
    RETURNS_IDS,
    RETURNS_NAMES,
    SCHEMA,
    TRUNK,
    Org_,
    _arg,
    _cleaned,
    _cleanup,
    _cli,
    _clone,
    _crash_after_saving,
    _dry,
    _enable,
    _fake,
    _launch,
    _live,
    _out,
    _project,
    _project_folder,
    _session,
    _set_up,
    _workspace,
    _written,
)
from voice_org_kit import LABELS

from testing_harness import voice_config, voice_setup, voice_state
from testing_harness.voice_cli import MAIN, VoiceCliError, VoiceRefused

FOREIGN = "ffffffff-0000-4000-8000-0000000000aa"  # a Voice UAT trunk this project never made
DELETE = voice_setup.DELETE_FLAGS
FORCE, ALLOW = "--force", "--allow-consumers"
FLOW = ("--resource", "flow", "--id", IDS[BOT_FLOW])
POOL = ("--resource", "did-pool", "--id", IDS[DID_POOL])
TRUNK_BASE = ("--resource", "trunk-base", "--id", IDS[TRUNK])
CONSUMERS = ("--flow-id", IDS[BOT_FLOW], "--direction", "consumers")
SOMEONE = {"id": "ffffffff-0000-4000-8000-0000000000bb", "name": "Someone's inbound flow"}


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


def _suite(folder, slug="orders") -> Path:
    return folder / "voice" / ".ava-lifecycle" / slug / "voice-uat"


def _config(folder, slug="orders") -> dict:
    return json.loads((_suite(folder, slug) / "config.json").read_text())


def _edit(folder, change, slug="orders") -> None:
    config = _config(folder, slug)
    change(config)
    (_suite(folder, slug) / "config.json").write_text(json.dumps(config))


def _deletes(fake, resource: str) -> list[tuple[str, ...]]:
    """The gc-telephony deletes sent for one resource (did-pool, trunk-base)."""
    return [args for args in fake.args_of("gc-telephony", "delete") if resource in args]


def _sent(fake, skill: str, flag: str) -> bool:
    return any(flag in args for s, _, args in fake.calls if s == skill)


# --- the listing ------------------------------------------------------------------------------


def test_the_listing_deletes_and_records_nothing(tmp_path, folder, root, monkeypatch, capsys):
    _workspace(folder)
    fake = _fake(folder, {}, _live())
    path = folder / "project.json"
    path.write_text(json.dumps(_set_up(_project()).to_dict()))
    before = path.read_text()
    argv = ("voice-cleanup", "--org", "test")
    assert _cli(monkeypatch, tmp_path, folder, root, None, fake, *argv) == 0
    assert path.read_text() == before and fake.confirmed() == []
    assert fake.args_of(MAIN, "teardown") == [("--slug", "orders")]
    said = _out(capsys)
    assert f"  delete: BYOC trunk {NAMES[TRUNK]} ({IDS[TRUNK]})" in said
    assert f"  delete: bot flow {NAMES[BOT_FLOW]} ({IDS[BOT_FLOW]})" in said
    assert f"  delete: DID pool {NUMBER} ({IDS[DID_POOL]})" in said
    assert len(fake.live.objects) == 6


def test_the_listing_names_what_config_json_would_have_teardown_delete_against_the_records(
    tmp_path, folder, root, monkeypatch, capsys
):
    _workspace(folder)
    fake = _fake(folder, {}, _live())
    project = _set_up(_project(), created=[key for key in OBJECTS if key != TRUNK])
    argv = ("voice-cleanup", "--org", "test")
    assert _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv) == 0
    said = _out(capsys)
    assert f"  keep: BYOC trunk {NAMES[TRUNK]} ({IDS[TRUNK]}): voice-enable found it" in said
    assert f"config.json disagrees with the records about BYOC trunk {NAMES[TRUNK]}" in said


def test_the_listing_still_answers_when_teardown_does_not(
    tmp_path, folder, root, monkeypatch, capsys
):
    _workspace(folder)
    crash = VoiceCliError(MAIN, "teardown", "did not answer with JSON: boom")
    fake = _fake(folder, {(MAIN, "teardown"): crash}, _live())
    argv = ("voice-cleanup", "--org", "test")
    assert _cli(monkeypatch, tmp_path, folder, root, _set_up(_project()), fake, *argv) == 0
    assert "  teardown gave no plan (did not answer with JSON: boom)" in _out(capsys)


def test_nothing_set_up_lists_nothing_to_remove(tmp_path, folder, root, monkeypatch, capsys):
    fake = _fake(folder, {}, _live())
    argv = ("voice-cleanup", "--org", "test")
    assert _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *argv) == 0
    assert fake.calls == []
    assert "nothing to remove in test: no Voice setup is recorded there" in _out(capsys)


# --- deleting what the records own ------------------------------------------------------------


def test_cleanup_deletes_through_teardown_then_the_bot_flow_copy_the_pool_and_the_trunk_by_id(
    tmp_path, folder, root, monkeypatch, capsys
):
    _workspace(folder)
    fake = _fake(folder, {}, _live())
    argv = ("voice-cleanup", "--org", "test", "--confirm-delete")
    assert _cli(monkeypatch, tmp_path, folder, root, _set_up(_project()), fake, *argv) == 0
    assert fake.calls == [
        (MAIN, "teardown", ("--slug", "orders")),
        (MAIN, "teardown", ("--slug", "orders", "--confirm-delete")),
        ("gc-architect", "flow-status", ("--flow-id", IDS[BOT_FLOW])),
        ("gc-architect", "flow-dependencies", CONSUMERS),
        ("gc-architect", "delete", (*FLOW, ALLOW)),
        ("gc-architect", "delete", (*FLOW, ALLOW, *DELETE)),
        ("gc-telephony", "get", POOL),
        ("gc-telephony", "delete", POOL),
        ("gc-telephony", "delete", (*POOL, *DELETE)),
        ("gc-telephony", "get", TRUNK_BASE),
        ("gc-telephony", "delete", TRUNK_BASE),
        ("gc-telephony", "delete", (*TRUNK_BASE, FORCE, *DELETE)),
        (MAIN, "teardown", ("--slug", "orders", "--verify")),
    ]
    assert fake.live.objects == {}
    record = _written(folder).records[-1]
    assert (record.stage, record.status, record.ava) == ("Voice cleanup", "pass", "orders")
    assert sorted(record.evidence["deleted"]) == sorted(NAMES.values())
    assert sorted(record.evidence["deletedIds"]) == sorted(IDS.values())
    assert record.evidence["left"] == []
    assert voice_setup.enabled(_written(folder), "orders", "test") is None
    ids = voice_config.object_ids(_config(folder))
    assert ids[BOT_FLOW] is None and ids[DID_POOL] is None and ids[TRUNK] is None  # forgotten
    assert "Voice cleanup attempt 1 for orders in test: pass" in _out(capsys)


KEPT = "Kept: the local round files and recordings in the project's voice folder"
SCORES_GONE = "the scores saved on the conversations went with the conversation schema."
SCORES_KEPT = "the scores saved on the conversations stay while the conversation schema is there."


def test_each_deleted_object_is_printed_with_its_kind_and_id_as_the_listing_shows_it(
    tmp_path, folder
):
    # Arrange
    _workspace(folder)
    fake = _fake(folder, {}, _live())

    # Act
    _, lines = _cleanup(_set_up(_project()), fake, folder, tmp_path)

    # Assert: each line in the listing's form; then what stays on this machine, and the scores.
    assert [line for line in lines if line.startswith("  deleted: ")] == [
        f"  deleted: {voice_config.LABELS[key]} {NAMES[key]} ({IDS[key]})" for key in OBJECTS
    ]
    assert f"  deleted: BYOC trunk Voice UAT - OpenAI dial-in ({IDS[TRUNK]})" in lines
    assert lines[-1] == f"{KEPT}; {SCORES_GONE}"


def test_each_object_left_is_printed_with_its_kind_and_id_and_why(tmp_path, folder):
    # Arrange: the trunk and the schema were in the org before voice-enable.
    _workspace(folder)
    fake = _fake(folder, {}, _live())
    mine = [key for key in OBJECTS if key not in (TRUNK, SCHEMA)]

    # Act
    after, lines = _cleanup(_set_up(_project(), created=mine), fake, folder, tmp_path)

    # Assert: the record keeps names; the printed lines add the kind and the id.
    assert [item["name"] for item in after.records[-1].evidence["left"]] == [
        NAMES[TRUNK],
        NAMES[SCHEMA],
    ]
    left = [line for line in lines if line.startswith("  left: ")]
    assert left[0] == (
        f"  left: BYOC trunk {NAMES[TRUNK]} ({IDS[TRUNK]}): voice-enable found it in the org and "
        "did not create it, so voice-cleanup leaves it"
    )
    assert left[1].startswith(f"  left: conversation schema {NAMES[SCHEMA]} ({IDS[SCHEMA]}): ")
    assert lines[-1] == f"{KEPT}; {SCORES_KEPT}"


def test_an_object_the_setup_found_in_the_org_is_kept_by_teardown_through_the_marks(
    tmp_path, folder
):
    # Without the marks voice-cleanup writes, teardown would list this hand-made trunk.
    _workspace(folder)
    fake = _fake(folder, {}, _live())
    mine = [key for key in OBJECTS if key != TRUNK]
    after, _ = _cleanup(_set_up(_project(), created=mine), fake, folder, tmp_path)
    assert list(fake.live.objects) == [IDS[TRUNK]]
    assert _config(folder)["genesys"]["trunk"]["reused"] is True
    record = after.records[-1]
    assert record.status == "pass"
    [left] = record.evidence["left"]
    assert left["name"] == NAMES[TRUNK]
    assert "voice-enable found it in the org and did not create it" in left["why"]


def test_a_config_that_names_an_object_the_records_do_not_hold_refuses_with_nothing_deleted(
    tmp_path, folder
):
    _workspace(folder)
    trunk = {"trunk_base_id": FOREIGN, "name": "Voice UAT - Someone's dial-in"}
    _edit(folder, lambda config: config["genesys"].update(vendor_assets={"x": {"trunk": trunk}}))
    live = {**_live(), FOREIGN: {"name": "Voice UAT - Someone's dial-in"}}
    fake = _fake(folder, {}, live)
    with pytest.raises(
        VoiceRefused, match="config.json disagrees with the project's records"
    ) as no:
        _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert FOREIGN in str(no.value) and LABELS["trunk_base"] in str(no.value)
    assert fake.confirmed() == [] and fake.live.objects == live


def test_a_config_set_up_for_another_org_refuses_with_nothing_deleted(tmp_path, folder):
    _workspace(folder, org_id=OTHER_ORG_ID)
    fake = _fake(folder, {}, _live())
    with pytest.raises(VoiceRefused, match="config.json disagrees with the project's records"):
        _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert fake.calls == []


@pytest.mark.parametrize("shape", ["no voice folder", "no config.json in it"])
def test_a_missing_config_is_rebuilt_from_the_records_for_one_teardown(tmp_path, folder, shape):
    if shape == "no config.json in it":
        _workspace(folder).unlink()
    fake = _fake(folder, {}, _live())
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert fake.live.objects == {}  # teardown deleted what the records hold, this module the rest
    assert after.records[-1].status == "pass"
    assert not (_suite(folder) / "config.json").exists()  # the rebuilt one does not outlive it
    assert (folder / "voice").exists() == (shape == "no config.json in it")


def test_a_bot_flow_renamed_to_another_voice_uat_name_is_left(tmp_path, folder):
    _workspace(folder)
    live = _live()
    live[IDS[BOT_FLOW]] = {"name": "Voice UAT - Someone Else Bot"}
    fake = _fake(folder, {}, live)
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert ("gc-architect", "delete") not in fake.commands()
    assert IDS[BOT_FLOW] in fake.live.objects
    record = after.records[-1]
    assert record.status == "fail"
    [left] = record.evidence["left"]
    assert left["name"] == NAMES[BOT_FLOW] and "the name recorded at setup" in left["why"]


def test_a_did_pool_holding_another_number_is_left(tmp_path, folder):
    _workspace(folder)
    live = _live()
    live[IDS[DID_POOL]] = {**live[IDS[DID_POOL]], "end": "+442079460125"}
    fake = _fake(folder, {}, live)
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert _deletes(fake, "did-pool") == []
    [left] = after.records[-1].evidence["left"]
    assert left["name"] == NUMBER and "+442079460125" in left["why"]


def _plan(path: str, before: dict) -> dict:
    return {
        "ok": True,
        "dryRun": True,
        "plan": {"method": "DELETE", "path": path, "before": before},
    }


@pytest.mark.parametrize(
    "plan",
    [
        _plan("/api/v2/flows/someone-else", {"id": IDS[BOT_FLOW], "name": NAMES[BOT_FLOW]}),
        _plan(f"/api/v2/flows/{IDS[BOT_FLOW]}", {"id": "someone-else", "name": NAMES[BOT_FLOW]}),
        _plan(f"/api/v2/flows/{IDS[BOT_FLOW]}", {"id": IDS[BOT_FLOW], "name": "Voice UAT - x"}),
    ],
    ids=["path", "id", "name"],
)
def test_a_flow_delete_whose_dry_run_names_anything_else_stops_before_it(tmp_path, folder, plan):
    _workspace(folder)
    fake = _fake(folder, {("gc-architect", "delete"): plan}, _live())
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert len(fake.args_of("gc-architect", "delete")) == 1  # the dry run only
    assert IDS[BOT_FLOW] in fake.live.objects and after.records[-1].status == "fail"


def test_a_pool_delete_whose_dry_run_names_another_object_stops_before_it(tmp_path, folder):
    _workspace(folder)
    other = {"id": "pool-0", "startPhoneNumber": NUMBER, "endPhoneNumber": NUMBER}
    plan = _plan("/api/v2/telephony/didpools/pool-0", other)
    fake = _fake(folder, {("gc-telephony", "delete"): plan}, _live())
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert _deletes(fake, "did-pool") == [POOL]  # the dry run only
    assert IDS[DID_POOL] in fake.live.objects and after.records[-1].status == "fail"


def test_an_org_key_that_points_at_another_org_now_refuses_before_anything_is_read(
    tmp_path, folder
):
    _workspace(folder)
    fake = _fake(folder, {}, {})  # every object would read as gone: that must not count
    with pytest.raises(VoiceRefused, match="now points at another org"):
        _cleanup(_set_up(_project(), org_id=OTHER_ORG_ID), fake, folder, tmp_path)
    assert fake.calls == []


def test_cleanup_and_its_listing_refuse_a_production_org_themselves(tmp_path, folder):
    fake = _fake(folder, {}, _live())
    project = _set_up(_project(purpose="production"))
    with pytest.raises(VoiceRefused, match="is a production org"):
        _cleanup(project, fake, folder, tmp_path)
    with pytest.raises(VoiceRefused, match="is a production org"):
        voice_setup.remaining(project, _session(Org_(), tmp_path), fake, workspace=folder / "voice")
    assert fake.calls == []


def test_an_object_already_gone_counts_as_deleted(tmp_path, folder):
    _workspace(folder)
    live = {k: v for k, v in _live().items() if k not in (IDS[CALL_ROUTE], IDS[BOT_FLOW])}
    fake = _fake(folder, {}, live)
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert ("gc-architect", "delete") not in fake.commands()
    record = after.records[-1]
    assert record.status == "pass" and sorted(record.evidence["deleted"]) == sorted(NAMES.values())


def test_a_crash_mid_setup_is_cleaned_up_by_what_the_records_say_was_made(tmp_path, folder, root):
    runs = [_dry(), _crash_after_saving("trunk")]
    fake = _fake(folder, {**ENABLE, (MAIN, "dialin-setup"): runs})
    project, _ = _enable(_project(), fake, root, folder, tmp_path)
    assert list(fake.live.objects) == [IDS[TRUNK]]
    after, _ = _cleanup(project, fake, folder, tmp_path)
    assert fake.live.objects == {} and after.records[-1].status == "pass"
    assert after.records[-1].evidence["deletedIds"] == [IDS[TRUNK]]


def test_a_failed_setup_is_cleaned_up_too_by_what_it_recorded(tmp_path, folder):
    _workspace(folder)
    partial = {key: IDS[key] for key in (TRUNK, DID_POOL)}
    project = _set_up(_project(), "fail", created=[TRUNK, DID_POOL], objects=partial)
    fake = _fake(folder, {}, {k: v for k, v in _live().items() if k in partial.values()})
    after, _ = _cleanup(project, fake, folder, tmp_path)
    assert ("gc-architect", "flow-status") not in fake.commands()  # no bot flow was recorded
    assert fake.live.objects == {} and after.records[-1].status == "pass"


def test_cleanup_with_nothing_set_up_is_refused(tmp_path, folder, root, monkeypatch, capsys):
    fake = _fake(folder, {}, _live())
    for project in (_project(), _cleaned(_set_up(_project()))):
        with pytest.raises(VoiceRefused, match="nothing was set up in test"):
            _cleanup(project, fake, folder, tmp_path)
    assert fake.calls == []
    argv = ("voice-cleanup", "--org", "test", "--confirm-delete")
    assert _cli(monkeypatch, tmp_path, folder, root, _project(), fake, *argv) == 2
    assert "nothing was set up in test" in _out(capsys)


def test_a_failed_cleanup_can_run_again(tmp_path, folder):
    _workspace(folder)
    project = _cleaned(_set_up(_project()), "fail")
    after, _ = _cleanup(project, _fake(folder, {}, _live()), folder, tmp_path)
    assert after.records[-1].status == "pass"


def test_teardown_runs_only_for_the_avas_set_up_in_this_org(tmp_path, folder):
    _workspace(folder)
    _workspace(folder, org_id=OTHER_ORG_ID, slug="elsewhere")
    fake = _fake(folder, {}, _live())
    _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert {_arg(args, "--slug") for args in fake.args_of(MAIN, "teardown")} == {"orders"}


def test_a_crash_after_teardown_is_a_recorded_fail_that_keeps_what_was_deleted(tmp_path, folder):
    _workspace(folder)
    crash = VoiceCliError("gc-architect", "flow-status", "did not answer with JSON: boom")
    fake = _fake(folder, {("gc-architect", "flow-status"): crash}, _live())
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    record = after.records[-1]
    assert record.status == "fail"
    assert NAMES[TRUNK] in record.evidence["deleted"] and NUMBER in record.evidence["deleted"]
    [left] = record.evidence["left"]
    assert left["name"] == NAMES[BOT_FLOW] and "boom" in left["why"]


# --- the trunk, which the bundled teardown never can delete -----------------------------------


def test_the_fake_teardown_fails_on_a_byoc_trunk_as_the_real_one_did(folder):
    # 2026-12-03: a BYOC Cloud trunk's own instances count as references, and teardown's sibling
    # delete never sends --force, so teardown answers ok false with the trunk failed.
    _workspace(folder)
    fake = _fake(folder, {}, _live())
    answer = fake.run(MAIN, "teardown", "--slug", "orders", "--confirm-delete")
    [failed] = answer["failed"]
    assert answer["ok"] is False and failed["id"] == IDS[TRUNK]
    assert "is still referenced (2 reference(s), see a dry run)" in failed["reason"]
    assert IDS[TRUNK] in fake.live.objects


def test_cleanup_deletes_the_trunk_itself_with_force_when_only_its_own_instances_reference_it(
    tmp_path, folder
):
    _workspace(folder)
    fake = _fake(folder, {}, _live())
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert [call for call in fake.calls if "trunk-base" in call[2]] == [
        ("gc-telephony", "get", TRUNK_BASE),
        ("gc-telephony", "delete", TRUNK_BASE),
        ("gc-telephony", "delete", (*TRUNK_BASE, FORCE, *DELETE)),
    ]
    assert _config(folder)["genesys"]["trunk"]["reused"] is True  # teardown was told to keep it
    assert IDS[TRUNK] not in fake.live.objects
    record = after.records[-1]
    assert record.status == "pass" and record.evidence["left"] == []
    assert NAMES[TRUNK] in record.evidence["deleted"]
    assert IDS[TRUNK] in record.evidence["deletedIds"]


OUTBOUND = {"type": "outbound-route", "id": "route-x", "name": "Someone's route", "site": "Site"}
ELSE = {"type": "trunk", "id": "t-9", "name": "Voice UAT - Someone Else Trunk c9", "edge": None}


@pytest.mark.parametrize("foreign", [OUTBOUND, ELSE], ids=["outbound route", "another's trunk"])
def test_a_trunk_anything_else_references_is_left_named_and_force_is_never_sent(
    tmp_path, folder, foreign
):
    _workspace(folder)
    live = _live()
    live[IDS[TRUNK]]["references"].append(foreign)
    fake = _fake(folder, {}, live)
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert _deletes(fake, "trunk-base") == [TRUNK_BASE]  # the dry run only
    assert not _sent(fake, "gc-telephony", FORCE)
    assert IDS[TRUNK] in fake.live.objects
    record = after.records[-1]
    assert record.status == "fail"
    [left] = record.evidence["left"]
    assert left["name"] == NAMES[TRUNK] and foreign["name"] in left["why"]


def test_a_trunk_nothing_references_is_deleted_without_force(tmp_path, folder):
    _workspace(folder)
    live = _live()
    live[IDS[TRUNK]] = {"name": NAMES[TRUNK]}
    fake = _fake(folder, {}, live)
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert _deletes(fake, "trunk-base") == [TRUNK_BASE, (*TRUNK_BASE, *DELETE)]
    assert IDS[TRUNK] not in fake.live.objects and after.records[-1].status == "pass"


def test_a_trunk_renamed_since_setup_is_left(tmp_path, folder):
    _workspace(folder)
    live = _live()
    live[IDS[TRUNK]] = {**live[IDS[TRUNK]], "name": "Voice UAT - Someone's dial-in"}
    fake = _fake(folder, {}, live)
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert _deletes(fake, "trunk-base") == []
    assert IDS[TRUNK] in fake.live.objects
    [left] = after.records[-1].evidence["left"]
    assert left["name"] == NAMES[TRUNK] and "the name recorded at setup" in left["why"]


# --- a consumer Genesys still lists a moment after it was deleted -----------------------------


def _confirmed_teardowns(fake) -> list[tuple[str, ...]]:
    return [args for args in fake.args_of(MAIN, "teardown") if "--confirm-delete" in args]


def test_teardown_runs_again_while_genesys_still_lists_a_just_deleted_consumer(tmp_path, folder):
    _workspace(folder)
    fake = _fake(folder, {}, _live())
    fake.live.busy = {IDS[INBOUND_FLOW]: 1}  # its call route, deleted a moment before, is listed
    waits: list[float] = []
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path, waits=waits)
    assert _confirmed_teardowns(fake) == [("--slug", "orders", "--confirm-delete")] * 2
    assert waits == [15]
    assert fake.live.objects == {}
    record = after.records[-1]
    assert record.status == "pass" and record.evidence["left"] == []
    assert sorted(record.evidence["deletedIds"]) == sorted(IDS.values())


def test_teardown_gives_up_after_three_runs_and_records_what_is_left(tmp_path, folder):
    _workspace(folder)
    fake = _fake(folder, {}, _live())
    fake.live.busy = {IDS[INBOUND_FLOW]: 99}
    waits: list[float] = []
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path, waits=waits)
    assert len(_confirmed_teardowns(fake)) == 3 and waits == [15, 15]
    record = after.records[-1]
    assert record.status == "fail"
    left = {item["name"]: item["why"] for item in record.evidence["left"]}
    assert "is used by 1 other object(s)" in left[NAMES[INBOUND_FLOW]]
    assert IDS[INBOUND_FLOW] in left[NAMES[BOT_FLOW]]  # its consumer, the inbound flow, is live
    assert not _sent(fake, "gc-architect", ALLOW)
    assert NAMES[CALL_ROUTE] in record.evidence["deleted"]


def test_the_bot_flow_copy_whose_only_consumer_is_the_deleted_inbound_flow_is_deleted(
    tmp_path, folder
):
    _workspace(folder)
    fake = _fake(folder, {}, _live())
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert fake.args_of("gc-architect", "flow-dependencies") == [CONSUMERS]
    assert fake.args_of("gc-architect", "delete") == [(*FLOW, ALLOW), (*FLOW, ALLOW, *DELETE)]
    assert IDS[BOT_FLOW] not in fake.live.objects and after.records[-1].status == "pass"


@pytest.mark.parametrize("alive", [True, False], ids=["live consumer", "deleted one of another id"])
def test_a_bot_flow_copy_used_by_anything_else_is_left_and_consumers_are_never_allowed(
    tmp_path, folder, alive
):
    _workspace(folder)
    live = _live()
    live[IDS[BOT_FLOW]]["consumers"].append(SOMEONE)
    if alive:
        live[SOMEONE["id"]] = {"name": SOMEONE["name"]}
    fake = _fake(folder, {}, live)
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert not _sent(fake, "gc-architect", ALLOW)
    assert IDS[BOT_FLOW] in fake.live.objects
    record = after.records[-1]
    assert record.status == "fail"
    [left] = record.evidence["left"]
    assert left["name"] == NAMES[BOT_FLOW] and SOMEONE["id"] in left["why"]


def test_a_bot_flow_copy_nothing_uses_is_deleted_without_allowing_consumers(tmp_path, folder):
    _workspace(folder)
    live = _live()
    live[IDS[BOT_FLOW]] = {"name": NAMES[BOT_FLOW]}
    fake = _fake(folder, {}, live)
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert fake.args_of("gc-architect", "flow-dependencies") == [CONSUMERS]
    assert fake.args_of("gc-architect", "delete") == [FLOW, (*FLOW, *DELETE)]
    assert after.records[-1].status == "pass"


def test_a_bot_flow_copy_whose_consumers_cannot_be_read_is_left(tmp_path, folder):
    _workspace(folder)
    unread = {"ok": False, "error": {"status": 403, "message": "missing dependencyTracking:view"}}
    fake = _fake(folder, {("gc-architect", "flow-dependencies"): unread}, _live())
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert ("gc-architect", "delete") not in fake.commands()
    record = after.records[-1]
    assert record.status == "fail"
    [left] = record.evidence["left"]
    assert "consumers could not be read" in left["why"] and "dependencyTracking:view" in left["why"]


def test_a_flow_delete_whose_dry_run_lists_another_consumer_stops_before_it(tmp_path, folder):
    _workspace(folder)
    plan = _plan(f"/api/v2/flows/{IDS[BOT_FLOW]}", {"id": IDS[BOT_FLOW], "name": NAMES[BOT_FLOW]})
    plan["plan"]["consumers"] = [{**SOMEONE, "type": "INBOUNDCALLFLOW", "deleted": False}]
    fake = _fake(folder, {("gc-architect", "delete"): plan}, _live())
    after, _ = _cleanup(_set_up(_project()), fake, folder, tmp_path)
    assert fake.args_of("gc-architect", "delete") == [(*FLOW, ALLOW)]  # the dry run only
    assert IDS[BOT_FLOW] in fake.live.objects and after.records[-1].status == "fail"


# --- per AVA ----------------------------------------------------------------------------------


def _two(folder):
    """Two AVAs enabled in one org: orders made the trunk and schema, returns found them."""
    project = _set_up(_project(avas=("orders", "returns")))
    own = [key for key in OBJECTS if key not in (TRUNK, SCHEMA)]
    project = _set_up(project, ava="returns", objects=RETURNS_IDS, names=RETURNS_NAMES, created=own)
    _workspace(folder)
    _workspace(folder, slug="returns", ids=RETURNS_IDS, names=RETURNS_NAMES)
    return project, {**_live(), **_live(RETURNS_IDS, RETURNS_NAMES)}


def test_cleaning_one_ava_leaves_the_shared_objects_and_the_other_lane_enabled(tmp_path, folder):
    project, live = _two(folder)
    fake = _fake(folder, {}, live)
    after, _ = _cleanup(project, fake, folder, tmp_path, ava="orders")
    assert set(fake.live.objects) == set(_live(RETURNS_IDS, RETURNS_NAMES))  # the shared ones stay
    assert not any("trunk-base" in args for _, _, args in fake.calls)  # never read, never deleted
    record = after.records[-1]
    assert (record.ava, record.status) == ("orders", "pass")
    left = {item["name"]: item["why"] for item in record.evidence["left"]}
    assert set(left) == {NAMES[TRUNK], NAMES[SCHEMA]}
    assert all("AVA returns of this project still uses it" in why for why in left.values())
    assert voice_setup.enabled(after, "returns", "test") is not None
    assert voice_setup.enabled(after, "orders", "test") is None


def test_cleaning_the_org_removes_every_ava_and_the_shared_objects(tmp_path, folder):
    project, live = _two(folder)
    fake = _fake(folder, {}, live)
    first, _ = _cleanup(project, fake, folder, tmp_path, ava="orders")
    after, _ = _cleanup(first, fake, folder, tmp_path)  # the trunk and schema are orders' still
    assert fake.live.objects == {} and after.records[-1].status == "pass"
    assert voice_setup.enabled(after, "returns", "test") is None


def test_cleaning_the_whole_org_at_once_removes_both_lanes(tmp_path, folder):
    project, live = _two(folder)
    fake = _fake(folder, {}, live)
    after, _ = _cleanup(project, fake, folder, tmp_path)
    assert fake.live.objects == {}
    assert _deletes(fake, "trunk-base") == [TRUNK_BASE, (*TRUNK_BASE, FORCE, *DELETE)]  # once
    assert [(r.ava, r.status) for r in after.records[-2:]] == [
        ("orders", "pass"),
        ("returns", "pass"),
    ]


def test_cleaning_the_ava_that_found_the_shared_objects_leaves_them_to_their_owner(
    tmp_path, folder
):
    project, live = _two(folder)
    fake = _fake(folder, {}, live)
    after, _ = _cleanup(project, fake, folder, tmp_path, ava="returns")
    assert set(fake.live.objects) == set(_live())
    assert _config(folder, "returns")["genesys"]["trunk"]["reused"] is True
    assert after.records[-1].status == "pass"


# --- secrets ----------------------------------------------------------------------------------


# --- a line through flows already in the org: what the records own -----------------------------


def test_an_existing_flows_id_is_never_owned_whatever_a_record_says():
    # a record that wrongly lists both flows as created: their ids are still not this project's
    wrong = _set_up(
        _project(),
        created=(*EXISTING_CREATED, BOT_FLOW, INBOUND_FLOW),
        objects=EXISTING_IDS,
        names=EXISTING_NAMES,
        line=EXISTING_LINE,
    )
    assert voice_state.owned(wrong, "test") == {IDS[key] for key in EXISTING_CREATED}
    assert voice_state.existing_flows(wrong, "test") == EXISTING_FLOW_IDS
    assert voice_state.existing_flows(_set_up(_project()), "test") == set()


def test_the_line_a_key_is_set_up_on_is_read_from_its_records():
    assert voice_state.line(_project(), "orders", "test") is None
    assert voice_state.line(_set_up(_project()), "orders", "test") == {"existing": False}
    assert voice_state.line(_on_existing(), "orders", "test") == EXISTING_LINE
    assert voice_state.line(_cleaned(_on_existing()), "orders", "test") is None


def test_no_command_prints_the_orgs_secret_or_the_openai_key(
    tmp_path, folder, root, monkeypatch, capsys
):
    fake = _fake(folder, ENABLE, {})
    runs = [
        ("voice-enable", "--ava", "orders", "--org", "test"),
        ("voice-enable", "--ava", "orders", "--org", "test", "--confirm-apply"),
        ("voice-cleanup", "--org", "test"),
        ("voice-cleanup", "--org", "test", "--ava", "orders", "--confirm-delete"),
    ]
    project = _project()
    for argv in runs:
        _cli(monkeypatch, tmp_path, folder, root, project, fake, *argv)
        project = None  # each command after the first reads what the one before wrote
        assert _out(capsys).strip()
    assert [r.stage for r in _written(folder).records[-2:]] == ["Voice setup", "Voice cleanup"]
    assert fake.live.objects == {}  # what enable made, cleanup removed
