"""Tests for the end of an SMS round (sms_read, sms_verdict, sms_finish, sms_report): the round read
back once every conversation is closed, its checks kept and a judge brief written; a judge's
answer checked and kept; the round recorded with each conversation's three results; and the
report, one HTML file. The org is faked; the round is played already, on disk."""

import json

import pytest

from sms_support import (
    AVA,
    ORG,
    ROUND,
    Clock,
    FakeOrg,
    answer,
    commands,
    played_round,
    project,
    session,
    turn,
)
from testing_harness import sms_files, sms_finish, sms_read, sms_report, sms_verdict
from testing_harness.project import Record
from testing_harness.sms_state import SmsRefused


def _read(tmp_path, org=None):
    org = org or FakeOrg()
    clock = Clock()
    return read_lines(tmp_path, org, clock)


def read_lines(tmp_path, org, clock):
    return sms_read.read(
        project(), AVA, session(org), folder=tmp_path, round_id=ROUND, commands=commands(),
        now=clock.now, sleep=clock.sleep,
    )  # fmt: skip


def _verdict(tmp_path, given, **more):
    file = tmp_path / "answer.json"
    file.write_text(json.dumps(given), encoding="utf-8")
    return sms_verdict.take(
        AVA, ORG, folder=tmp_path, round_id=ROUND, scenario="s-move", attempt=1,
        answer_file=file, judged_by="sonnet", accept_unverified=more.get("accept", False),
    )  # fmt: skip


def _finish(tmp_path, held=None):
    return sms_finish.finish(
        held or project(), AVA, session(FakeOrg()), folder=tmp_path, round_id=ROUND,
        commands=commands(), at="2026-12-11T11:00:00Z",
    )  # fmt: skip


def _data(tmp_path) -> dict:
    return sms_files.load(sms_files.file_of(tmp_path, AVA, ROUND, "s-move", 1))


def test_read_is_refused_while_a_conversation_is_open(tmp_path):
    played_round(tmp_path, state="open")
    with pytest.raises(SmsRefused, match="still open"):
        _read(tmp_path)


def test_read_adds_the_tools_checks_and_writes_a_judge_brief(tmp_path):
    played_round(tmp_path)
    lines = _read(tmp_path)
    data = _data(tmp_path)
    assert data["readBack"]["reason"] is None and data["readBack"]["sessionIds"] == ["sess-1"]
    assert data["turns"][1]["calls"] == [{"tool": "lookup", "input": {"visitId": "V-1"}}]
    verdicts = {c["kind"]: c["verdict"] for c in data["checked"]}
    assert verdicts == {"says": "pass", "calls_tool": "pass"}
    brief = sms_files.judge_brief_of(tmp_path, AVA, ROUND, "s-move", 1)
    assert brief.is_file() and "The agent confirms the new day" in brief.read_text()
    assert any("judge brief" in line for line in lines)
    assert "uv run th NORTHWIND-SMS-01 sms-finish" in lines[-1]


def test_a_session_never_listed_is_a_reason_and_its_tool_check_is_not_made(tmp_path):
    played_round(tmp_path)
    lines = _read(tmp_path, FakeOrg(listed=False))
    data = _data(tmp_path)
    assert "listed no session" in data["readBack"]["reason"]
    verdicts = {c["kind"]: c["verdict"] for c in data["checked"]}
    assert verdicts == {"says": "pass", "calls_tool": "not_checked"}
    assert any("not read back yet" in line for line in lines)


def test_a_verdict_is_taken_and_the_round_recorded_with_its_three_results(tmp_path):
    played_round(tmp_path)
    _read(tmp_path)
    said = _verdict(tmp_path, answer())
    assert any("pass" in line for line in said)
    after, lines = _finish(tmp_path)
    record = after.records[-1]
    assert record.stage == "SMS test" and record.status == "pass"
    assert record.evidence["passed"] == 1 and record.evidence["judgedBy"] == ["sonnet"]
    shown = "\n".join(lines)
    assert "Tools: pass" in shown and "Answer: pass" in shown and "Tone: pass" in shown


def test_a_failed_result_is_said_with_the_avas_words_at_their_turn(tmp_path):
    played_round(tmp_path)
    _read(tmp_path)
    _verdict(tmp_path, answer(verdict="fail"))
    after, lines = _finish(tmp_path)
    assert after.records[-1].status == "fail"
    assert 'turn 2: "Thursday at 3pm"' in "\n".join(lines)


def test_a_text_finding_fails_tone_whatever_the_judge_said(tmp_path):
    worded = [*played_turns(), turn("thanks", "Thanks for calling. Goodbye.", "Exit")]
    played_round(tmp_path, turns=worded)
    _read(tmp_path)
    _verdict(tmp_path, answer())
    _, lines = _finish(tmp_path)
    assert "Tone: fail" in "\n".join(lines)


def played_turns():
    from sms_support import TURNS

    return [dict(t, next="WaitForInput") for t in TURNS]


def test_a_malformed_answer_is_refused_and_nothing_kept(tmp_path):
    played_round(tmp_path)
    _read(tmp_path)
    with pytest.raises(SmsRefused, match="results"):
        _verdict(tmp_path, {"sentences": [], "summary": "x"})
    assert _data(tmp_path)["verdict"] is None


def test_a_conversation_with_no_verdict_is_not_judged_unless_a_check_failed(tmp_path):
    played_round(tmp_path)
    _read(tmp_path)
    after, lines = _finish(tmp_path)
    assert after.records[-1].evidence["notJudged"] == 1
    assert "no verdict was given" in "\n".join(lines)


def test_finish_is_refused_before_the_read(tmp_path):
    played_round(tmp_path)
    with pytest.raises(SmsRefused, match="sms-read"):
        _finish(tmp_path)


def test_a_conversation_that_took_no_text_gets_no_judge_brief(tmp_path):
    played_round(tmp_path, taken=False)
    lines = _read(tmp_path)
    assert any("no text was taken" in line for line in lines)
    assert not sms_files.judge_brief_of(tmp_path, AVA, ROUND, "s-move", 1).exists()


def test_the_report_is_one_escaped_file_with_the_results_and_no_logo(tmp_path):
    hostile = [turn("<script>alert(1)</script>", "Done: Thursday at 3pm.", "Exit")]
    played_round(tmp_path, turns=hostile)
    _read(tmp_path)
    _verdict(tmp_path, answer(sentences=1))
    after, _ = _finish(tmp_path)
    out = tmp_path / "out.html"
    path, lines = sms_report.write(
        after, AVA, ORG, folder=tmp_path, ava_name="Northwind Clinic Assistant",
        org_name="Example Test Org", out=out, round_id=ROUND,
    )  # fmt: skip
    page = path.read_text()
    assert path == out and "<script>alert" not in page and "&lt;script&gt;" in page
    assert "Not an official Genesys product" in page and "<svg" not in page
    assert "Tools" in page and "Answer" in page and "Tone" in page


def test_the_report_without_a_recorded_round_is_refused(tmp_path):
    with pytest.raises(SmsRefused, match="sms-finish"):
        sms_report.write(project(), AVA, ORG, folder=tmp_path, ava_name="x", org_name="y")


def test_the_round_report_names_the_version_the_texts_reached_and_the_one_expected():
    # Arrange
    record = Record(seq=1, at="2026-12-14T04:10:00Z", stage="SMS test", status="fail",
                    evidence={"round": "R01", "version": "4"})  # fmt: skip
    pairs = [({"scenarioId": "s1", "status": "pass"}, {"readBack": {"avaVersion": "3"}})]

    # Act
    page = sms_report.render(record.evidence, record, "Desk", "Lab", pairs)

    # Assert
    assert "<dt>Version</dt><dd>3 reached (4 expected)</dd>" in page
