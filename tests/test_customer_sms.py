"""The customer report's SMS part: an AVA's latest SMS test in the customer's words, each
conversation failures first with its three results and why, the texts of one that did not pass,
and nothing internal (no id, tool, model, file path or score)."""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from customer_kit import (
    AVA,
    CANCEL,
    HOURS,
    OTHER,
    ROUND,
    SMS_INTERNAL,
    TRACKED,
    folder,
    sms_entry,
    sms_evidence,
    with_sms,
)
from testing_harness import customer_copy, customer_sms
from testing_harness.project import load, save


@pytest.fixture
def new_york(monkeypatch):
    """This computer's clock in New York, where SMS_AT is the evening of the 13th."""
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _sms(at: Path, ava: str = AVA) -> dict | None:
    return customer_sms.sms(load(at / "project.json"), ava, at)


def test_an_ava_with_an_sms_test_fills_its_sms_slot_with_counts_version_and_local_day(
    tmp_path, new_york
):
    # Arrange
    at = with_sms(folder(tmp_path))

    # Act
    held = customer_copy.results_only(load(at / "project.json"), at)["avas"][0]["sms"]

    # Assert
    assert (held["on"], held["version"]) == ("2026-12-13", "4")
    assert (held["passed"], held["of"]) == (1, 3)
    assert held["status"] == "fail"


def test_conversations_are_failures_first_named_by_the_golden_set_with_the_first_text(tmp_path):
    # Act
    held = _sms(with_sms(folder(tmp_path)))

    # Assert
    shown = [(c["title"], c["opening"], c["status"]) for c in held["conversations"]]
    assert shown == [
        ("Track an order", "Where is my parcel?", "fail"),
        ("Cancel order", "Please cancel my order.", "not judged"),
        ("Opening hours", "When are you open?", "pass"),
    ]


def test_each_result_is_said_with_what_code_failed_it_on_first_and_no_id(tmp_path):
    # Act
    failed = _sms(with_sms(folder(tmp_path)))["conversations"][0]

    # Assert
    assert failed["results"] == [
        {"name": "Tools", "verdict": "fail",
         "why": "The AVA gave a delivery date before looking the order up."},
        {"name": "Answer", "verdict": "fail", "why": "It gave a date it never checked."},
        {"name": "Tone", "verdict": "fail",
         "why": 'Text 2 uses phone wording: "Thanks for calling".'},
    ]  # fmt: skip
    assert failed["why"] == "The AVA gave a delivery date before looking the order up."


def test_the_texts_of_a_conversation_that_did_not_pass_are_the_words_alone(tmp_path):
    # Act
    held = _sms(with_sms(folder(tmp_path)))["conversations"]

    # Assert
    assert held[0]["turns"] == [
        {"caller": "Where is my parcel?", "ava": "Hello!\nIt arrives Tuesday."},
        {"caller": "Thanks", "ava": "Thanks for calling Northwind."},
    ]
    assert held[1]["turns"] == [{"caller": "Please cancel my order.", "ava": None}]
    assert "turns" not in held[2]  # a pass shows no texts


def test_a_conversation_not_judged_says_why_and_the_test_reads_incomplete_without_a_fail(
    tmp_path,
):
    # Arrange: the record fails a round with a conversation not judged
    at = folder(tmp_path)
    with_sms(at, entries=[sms_entry(HOURS, "pass"), sms_entry(CANCEL, "not_judged")])

    # Act
    held = _sms(at)

    # Assert
    assert held["status"] == "incomplete"
    assert held["conversations"][0]["why"] == "Not judged: no verdict was given."
    assert held["conversations"][0]["results"] == []


def test_a_fail_the_judge_rested_on_a_quote_not_in_the_texts_is_not_counted(tmp_path):
    # Arrange
    verdict = {
        "results": [
            {"result": "tone", "verdict": "fail", "why": "Too formal.", "forcedBy": [],
             "unverified": True},
        ]
    }  # fmt: skip

    # Act
    held = customer_sms.results(verdict)

    # Assert
    assert held == [
        {"name": "Tone", "verdict": "not judged", "why": customer_sms.UNVERIFIED_WHY},
    ]


@pytest.mark.parametrize(
    ("found", "said"),
    [
        ("long in text 3: Our hours are", "Text 3 is long for a text message."),
        ("markdown in text 1: **Hours**", "Text 1 has formatting a phone shows as symbols."),
        ("voice wording in text 2", "Text 2 uses phone wording."),
    ],
)
def test_a_text_finding_is_said_in_the_customers_words(found, said):
    assert customer_sms.said(found) == said


def test_a_conversation_file_outside_the_projects_sms_folder_is_never_read(tmp_path):
    # Arrange: one entry names a file above the project, one a link out of the round
    at = folder(tmp_path)
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(TRACKED))
    entries = [
        sms_entry(TRACKED, "fail", file="../../outside.json"),
        sms_entry(HOURS, "fail", file=f"sms/{AVA}/{ROUND}/linked.json"),
    ]
    with_sms(at, entries=entries)
    (at / "sms" / AVA / ROUND / "linked.json").symlink_to(outside)

    # Act
    held = _sms(at)["conversations"]

    # Assert: the results stand, without reasons or texts
    assert [(c["status"], c["results"], c["turns"]) for c in held] == [("fail", [], [])] * 2


def test_nothing_internal_reaches_the_sms_part(tmp_path):
    # Act
    held = json.dumps(_sms(with_sms(folder(tmp_path))))

    # Assert
    assert not [word for word in SMS_INTERNAL if word in held]


def test_an_ava_tested_by_text_alone_is_in_the_report_with_no_voice_part(tmp_path):
    # Arrange
    at = with_sms(folder(tmp_path), OTHER)

    # Act
    held = customer_copy.results_only(load(at / "project.json"), at, OTHER)["avas"]

    # Assert
    assert [(a["name"], a["voice"]) for a in held] == [("Billing Desk", None)]
    assert held[0]["glance"]["rows"][0]["said"] == "1 of 3 conversations passed"


def test_an_ava_with_no_sms_test_has_an_empty_sms_slot(tmp_path):
    # Arrange
    at = folder(tmp_path)

    # Act
    held = customer_copy.results_only(load(at / "project.json"), at)

    # Assert
    assert held["avas"][0]["sms"] is None


def test_a_scenario_the_test_set_gives_no_title_is_named_by_its_id_without_the_sms_prefix(
    tmp_path,
):
    # Arrange
    at = folder(tmp_path)
    with_sms(at, entries=[sms_entry(HOURS, "pass", scenarioId="sms-late-delivery")])

    # Act
    held = _sms(at)["conversations"]

    # Assert
    assert held[0]["title"] == "Late delivery"


def test_two_avas_of_the_same_name_are_told_apart_by_their_keys(tmp_path):
    # Arrange: a second key for the same AVA, tested by text
    at = folder(tmp_path)
    save(at / "project.json", load(at / "project.json").with_ava("orders-fr", "Order Desk"))
    with_sms(at, "orders-fr")

    # Act
    held = customer_copy.results_only(load(at / "project.json"), at)["avas"]

    # Assert
    assert [a["name"] for a in held] == ["Order Desk (orders)", "Order Desk (orders-fr)"]


def _read_back_on(at: Path, version: str) -> None:
    """Each conversation file of the round read back on `version` of the AVA, as sms-read keeps
    it."""
    for path in (at / "sms" / AVA / ROUND).glob("*.json"):
        data = json.loads(path.read_text())
        data["readBack"] = {"sessionIds": ["sess-0001"], "avaVersion": version}
        path.write_text(json.dumps(data))


def test_the_version_named_is_the_one_the_texts_reached_and_a_difference_is_to_look_at(tmp_path):
    # Arrange: the round expected version 4; every session ran version 3
    at = with_sms(folder(tmp_path))
    _read_back_on(at, "3")

    # Act
    ava = customer_copy.results_only(load(at / "project.json"), at)["avas"][0]

    # Assert
    held = ava["sms"]
    assert held["version"] == "3"
    assert held["versionNote"] == (
        "The texts reached version 3 of the AVA, though version 4 was its ready version when the "
        "test was set up, so version 4 was not tested."
    )
    row = next(r for r in ava["glance"]["rows"] if r["test"] == "Text messages")
    assert row["version"] == "3"
    assert [x["why"] for x in ava["glance"]["lookFirst"] if x["status"] == "watch"] == [
        held["versionNote"]
    ]


def test_texts_that_reached_the_expected_version_carry_no_note(tmp_path):
    # Arrange
    at = with_sms(folder(tmp_path))
    _read_back_on(at, "4")

    # Act
    held = _sms(at)

    # Assert
    assert (held["version"], held["versionNote"]) == ("4", None)


def test_a_short_second_run_updates_its_scenario_and_keeps_the_first_runs_others(tmp_path):
    # Arrange: R01 failed TRACKED and passed HOURS; R02 replays TRACKED alone, and it passes
    at = with_sms(folder(tmp_path))
    again = {**TRACKED, "verdict": {"status": "pass", "results": []}}
    (at / "sms" / AVA / "R02").mkdir(parents=True)
    (at / "sms" / AVA / "R02" / f"{TRACKED['scenarioId']}-a1.json").write_text(json.dumps(again))
    entry = sms_entry(again, "pass", file=f"sms/{AVA}/R02/{TRACKED['scenarioId']}-a1.json")
    held = load(at / "project.json")
    held, _ = held.append(
        ava=AVA, org="test", stage="SMS test", passed=True,
        evidence={**sms_evidence([entry]), "round": "R02", "mode": "scripted"},
        at="2026-12-15T10:00:00Z",
    )  # fmt: skip
    save(at / "project.json", held)

    # Act
    shown = _sms(at)

    # Assert: 2 of 3 passed across both runs, and the note says so
    assert (shown["passed"], shown["of"]) == (2, 3)
    statuses = {c["title"]: c["status"] for c in shown["conversations"]}
    assert sorted(statuses.values()) == ["not judged", "pass", "pass"]
    assert shown["spanNote"].startswith(
        "Each scenario's latest result on this version, from 2 test"
    )
    # the rerun's one conversation was scripted, the first run's two others played
    assert shown["texted"] == {"scripted": 1, "played": 2}
