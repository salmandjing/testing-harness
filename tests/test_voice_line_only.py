"""voice-cleanup --line-only: the test line removed alone (its call route and the flows
voice-enable made), the trunk, the number and the conversation schema kept for the AVA's next
line. Moving an AVA between a template line and a line through your own flow used to need a full
cleanup, which deleted the org-wide trunk and schema too (seen 2026-12-11). The kept objects stay
this project's: the next line reuses them and a later full cleanup removes them. The bundled CLI
and the org are fakes (fixtures/voice/voice_kit.py); every org, id and name is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from voice_flow_kit import EXISTING_IDS, _on_existing
from voice_kit import (
    BOT_FLOW,
    CALL_ROUTE,
    DID_POOL,
    ENABLE,
    IDS,
    INBOUND_FLOW,
    NAMES,
    SCHEMA,
    TRUNK,
    Org_,
    _applied,
    _cleaned,
    _cleanup,
    _cli,
    _clone,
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

from testing_harness import voice_cleaned, voice_only, voice_setup, voice_state
from testing_harness.voice_cli import VoiceRefused
from testing_harness.voice_teardown import cleanup

LINE = (BOT_FLOW, INBOUND_FLOW, CALL_ROUTE)
SHARED = (TRUNK, DID_POOL, SCHEMA)
KEPT_STEPS = {"trunk": "ok", "did_pool": "ok", "evaluation_schema": "ok"}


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


def _line_only(project, fake, folder, tmp_path):
    session = _session(Org_(), tmp_path)
    return cleanup(
        project, session, fake, workspace=folder / "voice", at="2026-12-11T12:00:00Z",
        sleep=[].append, line_only=True,
    )  # fmt: skip


def test_line_only_deletes_the_line_and_keeps_the_trunk_number_and_schema(tmp_path, folder):
    # Arrange
    _workspace(folder)
    fake = _fake(folder, {}, _live())

    # Act
    after, lines = _line_only(_set_up(_project()), fake, folder, tmp_path)

    # Assert: the line is gone from the org, the shared three are still there
    assert set(fake.live.objects) == {IDS[key] for key in SHARED}
    record = after.records[-1]
    assert (record.stage, record.status, record.evidence["scope"]) == (
        "Voice cleanup", "pass", "line",
    )  # fmt: skip
    assert sorted(record.evidence["deletedIds"]) == sorted(IDS[key] for key in LINE)
    kept = {item["name"]: item["why"] for item in record.evidence["left"]}
    assert set(kept) == {NAMES[key] for key in SHARED}
    assert all(why == voice_cleaned.KEPT_FOR_LINE for why in kept.values())
    assert any("Test line removed for orders in test: 3 deleted, 3 kept" in line for line in lines)


def test_after_line_only_voice_testing_is_off_and_no_line_holds_the_key(tmp_path, folder):
    # Arrange
    _workspace(folder)
    fake = _fake(folder, {}, _live())

    # Act
    after, _ = _line_only(_set_up(_project()), fake, folder, tmp_path)

    # Assert: off, on no line, yet its shared objects are still recorded as set up there
    assert voice_setup.enabled(after, "orders", "test") is None
    assert voice_state.line(after, "orders", "test") is None
    assert voice_state.remains(after, "test")
    assert voice_state.recorded(voice_state.set_up(after, "test")["orders"]) == {
        key: (IDS[key], NAMES[key]) for key in SHARED
    }
    # a template key may now move to a flow of your own without a full cleanup
    voice_only.refuse_switch(after, "orders", "test", existing=True)


def test_a_later_full_cleanup_still_removes_what_line_only_kept(tmp_path, folder):
    # Arrange
    _workspace(folder)
    fake = _fake(folder, {}, _live())
    first, _ = _line_only(_set_up(_project()), fake, folder, tmp_path)

    # Act
    after, _ = _cleanup(first, fake, folder, tmp_path)

    # Assert
    assert fake.live.objects == {}
    record = after.records[-1]
    assert record.status == "pass" and "scope" not in record.evidence
    assert sorted(record.evidence["deletedIds"]) == sorted(IDS[key] for key in SHARED)
    assert not voice_state.remains(after, "test")


def test_the_next_line_reuses_the_kept_objects_and_they_stay_this_projects(tmp_path, folder, root):
    # Arrange: a template line removed alone, then a new template line whose dry run finds the
    # trunk, the number and the schema by the ids config.json still holds
    fake = _fake(folder, {}, _live())
    _workspace(folder)
    first, _ = _line_only(_set_up(_project()), fake, folder, tmp_path)
    fake.answers = {
        **{k: list(v) if isinstance(v, list) else [v] for k, v in ENABLE.items()},
        ("aux-ava-voice-tests", "dialin-setup"): [_dry(**KEPT_STEPS), _applied(**KEPT_STEPS)],
    }

    # Act
    enabled, lines = _enable(first, fake, root, folder, tmp_path)

    # Assert: only the line was made; the kept three are not "already in the org"
    record = enabled.records[-1]
    assert record.status == "pass"
    assert sorted(record.evidence["created"]) == sorted(LINE)
    assert not any("already in the org" in line for line in lines)
    plan = voice_setup.remaining(enabled, _session(Org_(), tmp_path), fake,
                                 workspace=folder / "voice")  # fmt: skip
    assert all(f"  delete: {voice_cleaned.LABELS[key]}" in "\n".join(plan) for key in SHARED)


def test_line_only_on_your_own_flow_removes_the_route_and_never_your_flows(tmp_path, folder):
    # Arrange
    project = _on_existing()
    _workspace(folder, ids=EXISTING_IDS)
    fake = _fake(folder, {}, _live(EXISTING_IDS))

    # Act
    after, _ = _line_only(project, fake, folder, tmp_path)

    # Assert
    record = after.records[-1]
    assert record.status == "pass" and record.evidence["scope"] == "line"
    assert record.evidence["deletedIds"] == [EXISTING_IDS[CALL_ROUTE]]
    assert EXISTING_IDS[BOT_FLOW] in fake.live.objects
    assert EXISTING_IDS[INBOUND_FLOW] in fake.live.objects
    assert voice_state.line(after, "orders", "test") is None


def test_the_listing_with_line_only_says_what_it_keeps_and_why(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange
    _workspace(folder)
    fake = _fake(folder, {}, _live())

    # Act
    code = _cli(
        monkeypatch, tmp_path, folder, root, _set_up(_project()), fake,
        "voice-cleanup", "--org", "test", "--line-only",
    )  # fmt: skip

    # Assert: a listing writes nothing
    assert code == 0 and fake.confirmed() == []
    said = _out(capsys)
    assert "voice-cleanup --org test --line-only --confirm-delete would:" in said
    assert f"  delete: call route {NAMES[CALL_ROUTE]} ({IDS[CALL_ROUTE]})" in said
    assert (
        f"  keep: BYOC trunk {NAMES[TRUNK]} ({IDS[TRUNK]}): {voice_cleaned.KEPT_FOR_LINE}" in said
    )
    assert len(_written(folder).records) == len(_set_up(_project()).records)


def test_a_second_line_only_with_no_line_left_is_refused_and_records_nothing(tmp_path, folder):
    # Arrange
    _workspace(folder)
    fake = _fake(folder, {}, _live())
    first, _ = _line_only(_set_up(_project()), fake, folder, tmp_path)

    # Act / Assert
    with pytest.raises(VoiceRefused, match="no test line is set up in test"):
        _line_only(first, fake, folder, tmp_path)


def test_the_line_only_listing_never_calls_what_it_keeps_a_disagreement(
    tmp_path, folder, root, monkeypatch, capsys
):
    # Arrange: right after a fresh enable (seen 2026-12-18: the trunk and schema read as
    # "config.json disagrees" though --line-only keeps them on purpose)
    _workspace(folder)
    fake = _fake(folder, {}, _live())

    # Act
    _cli(
        monkeypatch, tmp_path, folder, root, _set_up(_project()), fake,
        "voice-cleanup", "--org", "test", "--line-only",
    )  # fmt: skip

    # Assert
    assert "disagrees" not in _out(capsys)


def test_a_route_refused_for_its_number_goes_in_the_same_run_once_the_pool_is_deleted(
    tmp_path, folder
):
    # Arrange: a line through your own flow whose number is tied to the route as its owner, so
    # teardown's delete-route is refused until the DID pool is gone (seen 2026-12-18: it took
    # a second voice-cleanup)
    project = _on_existing()
    _workspace(folder, ids=EXISTING_IDS)
    fake = _fake(folder, {}, _live(EXISTING_IDS))
    fake.live.owned_by = {EXISTING_IDS[CALL_ROUTE]: EXISTING_IDS[DID_POOL]}

    # Act
    after, lines = _cleanup(project, fake, folder, tmp_path)

    # Assert: one run, everything this project made is gone, your flows stay
    record = after.records[-1]
    assert record.status == "pass", lines
    assert EXISTING_IDS[CALL_ROUTE] not in fake.live.objects
    assert EXISTING_IDS[DID_POOL] not in fake.live.objects
    assert EXISTING_IDS[BOT_FLOW] in fake.live.objects
    assert EXISTING_IDS[INBOUND_FLOW] in fake.live.objects


def test_what_an_earlier_failed_cleanup_deleted_is_never_said_to_be_found_in_the_org(
    tmp_path, folder
):
    # Arrange: a cleanup deleted the trunk, the number and the schema, then failed on the route
    shared = [IDS[TRUNK], IDS[DID_POOL], IDS[SCHEMA]]
    project = _cleaned(_set_up(_project()), "fail", deleted_ids=shared)
    _workspace(folder)
    live = {k: v for k, v in _live().items() if k not in shared}
    fake = _fake(folder, {}, live)

    # Act
    after, lines = _cleanup(project, fake, folder, tmp_path)

    # Assert
    said = "\n".join(lines)
    assert "found it in the org" not in said
    assert said.count(voice_cleaned.EARLIER) == 3
    assert after.records[-1].status == "pass"
