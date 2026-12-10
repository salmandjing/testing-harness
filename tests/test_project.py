import json

import pytest

from testing_harness.project import (
    STATUS_FAIL,
    STATUS_PASS,
    Org,
    Project,
    ProjectError,
    load,
    save,
)


def _project() -> Project:
    project = Project(id="ACME-01", brand="Acme Health", created="2026-01-01T00:00:00Z")
    project = project.with_org("main", Org(purpose="test", org_id="org-1", region="prod", name="A"))
    return project.with_ava("appointments", "Appointment Assistant")


def test_a_project_round_trips_through_its_file(tmp_path):
    project, _ = _project().append(
        ava="appointments",
        org="main",
        stage="Voice target",
        passed=True,
        evidence={"agentId": "a-1"},
        at="2026-01-02T00:00:00Z",
    )
    path = save(tmp_path / "ACME-01" / "project.json", project)

    assert load(path) == project


def test_append_numbers_records_and_counts_attempts_per_stage_and_lane():
    project = _project()
    project, first = project.append(
        ava="appointments", org="main", stage="Voice test", passed=False, evidence={}, at="t1"
    )
    project, second = project.append(
        ava="appointments", org="main", stage="Voice test", passed=True, evidence={}, at="t2"
    )
    project, other = project.append(
        ava="appointments", org="main", stage="Voice setup", passed=True, evidence={}, at="t3"
    )

    assert (first.seq, first.attempt, first.status) == (1, 1, STATUS_FAIL)
    assert (second.seq, second.attempt, second.status) == (2, 2, STATUS_PASS)
    assert (other.seq, other.attempt) == (3, 1)


def test_latest_returns_the_newest_passing_record_of_a_stage():
    project = _project()
    project, _ = project.append(
        ava="appointments",
        org="main",
        stage="Monitor target",
        passed=True,
        evidence={"n": 1},
        at="t1",
    )
    project, _ = project.append(
        ava="appointments",
        org="main",
        stage="Monitor target",
        passed=False,
        evidence={"n": 2},
        at="t2",
    )

    assert project.latest("appointments", "main", "Monitor target").evidence == {"n": 1}
    assert project.latest("appointments", "main", "Monitor target", passed=False).evidence == {
        "n": 2
    }
    assert project.latest("appointments", "main", "Voice setup") is None


def test_append_refuses_an_unknown_ava_or_org():
    with pytest.raises(ProjectError, match="unknown AVA key"):
        _project().append(ava="nope", org="main", stage="s", passed=True, evidence={}, at="t")
    with pytest.raises(ProjectError, match="unknown org"):
        _project().append(
            ava="appointments", org="nope", stage="s", passed=True, evidence={}, at="t"
        )


def test_append_does_not_change_the_project_it_was_called_on():
    before = _project()
    after, _ = before.append(
        ava="appointments", org="main", stage="s", passed=True, evidence={}, at="t"
    )

    assert before.records == ()
    assert len(after.records) == 1


def test_an_org_purpose_other_than_test_or_production_is_refused():
    with pytest.raises(ProjectError, match="org purpose"):
        Org(purpose="prod")


def test_only_org_names_the_single_org_and_refuses_when_there_are_several():
    project = _project()
    assert project.only_org() == "main"
    two = project.with_org("live", Org(purpose="production", org_id="org-2"))
    with pytest.raises(ProjectError, match="several orgs"):
        two.only_org()


def test_load_refuses_a_file_whose_records_were_renumbered(tmp_path):
    project, _ = _project().append(
        ava="appointments", org="main", stage="s", passed=True, evidence={}, at="t"
    )
    data = project.to_dict()
    data["records"][0]["seq"] = 7
    path = tmp_path / "project.json"
    path.write_text(json.dumps(data))

    with pytest.raises(ProjectError, match="edited by hand"):
        load(path)


def test_load_refuses_a_missing_file_and_another_schema(tmp_path):
    with pytest.raises(ProjectError, match="no project"):
        load(tmp_path / "project.json")
    path = tmp_path / "project.json"
    path.write_text(json.dumps({"schemaVersion": 99}))
    with pytest.raises(ProjectError, match="schemaVersion"):
        load(path)
