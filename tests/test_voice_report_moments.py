"""What happened at a failed requirement (voice_report_moments), and how the report's page says it
(voice_report_body): the turn Genesys recorded, the judge's reason in plain words, a button that
plays the call from there, and timing only when it is out of range."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json

from test_voice_report import _evidence, _render
from testing_harness import voice_report_body as body
from testing_harness import voice_report_moments as moments

PACK = """# Evidence UAT-01-A1

| Turn | Who | Genesys | Audio (rec) | Text |
| --- | --- | --- | --- | --- |
| 0 | flow | — | — | Inbound flow legal greeting (TTS, not an AVA reporting turn). |
| 1 | ava | 00:06.9 | 00:07.3–00:08.8 | Puis-je parler à Camille? |
| 2 | caller | 00:10.6 | 00:10.0–00:10.7 | Oui, c'est moi. |
"""
FAILED = (
    "The AVA does not state it is Exemple's virtual agent; it begins with «Puis-je parler à Camille?» "
    "at table turn 1 (Genesys 00:06.9), while the notice is the flow's."
)


def _round(tmp_path: Path, verdicts: list[dict]) -> Path:
    (tmp_path / "judge").mkdir()
    (tmp_path / "evidence").mkdir()
    (tmp_path / "judge" / "UAT-01-A1.json").write_text(json.dumps({"assertions": verdicts}))
    (tmp_path / "evidence" / "UAT-01-A1.md").write_text(PACK)
    return tmp_path


def test_the_moment_is_the_cited_turn_as_genesys_recorded_it(tmp_path):
    # Arrange
    round_dir = _round(
        tmp_path,
        [
            {"id": "A1", "verdict": "pass", "evidence": "fine at table turn 2"},
            {"id": "A2", "verdict": "fail", "evidence": FAILED},
            {"id": "A3", "verdict": "fail", "evidence": "No turn is cited."},
        ],
    )

    # Act
    found = moments.of_call(round_dir, "UAT-01-A1")

    # Assert: the quote is the table's row, not the judge's words; its time the recording's
    assert set(found) == {"A2", "A3"}
    assert found["A2"]["who"] == "ava" and found["A2"]["said"] == "Puis-je parler à Camille?"
    assert found["A2"]["at"] == 7.3
    assert found["A3"] == {"judged": "No turn is cited."}


def test_a_linked_or_missing_file_is_not_read(tmp_path):
    round_dir = _round(tmp_path, [{"id": "A2", "verdict": "fail", "evidence": FAILED}])
    pack = round_dir / "evidence" / "UAT-01-A1.md"
    pack.unlink()
    pack.symlink_to(tmp_path / "elsewhere.md")
    (tmp_path / "elsewhere.md").write_text(PACK)

    found = moments.of_call(round_dir, "UAT-01-A1")

    assert "said" not in found["A2"]  # the pack behind a link is not read
    assert moments.of_call(round_dir, "../UAT-01-A1") == {}
    assert moments.of_round(None, ["UAT-01-A1"]) == {}


def test_the_judges_reason_drops_its_table_references_for_the_time():
    said = body._plainly(FAILED)

    assert "table turn" not in said and "Genesys" not in said
    assert "«Puis-je parler à Camille?» at 0:07, while" in said


def test_a_calls_timing_is_said_only_out_of_range_and_one_gap_once():
    assert body._flag({"longestDeadAirMs": 2000, "responseGapP90Ms": 2500}) == ""
    one = body._flag({"longestDeadAirMs": 7700, "responseGapP90Ms": 7640})
    two = body._flag({"longestDeadAirMs": 9000, "responseGapP90Ms": 4100})

    assert one == '<p class="flag">A silence of 7.7 s at one point.</p>'
    assert "One answer in ten took 4.1 s or more." in two


def test_the_page_quotes_the_turn_and_plays_the_call_from_just_before_it():
    evidence = _evidence()
    scenario = evidence["scenarios"][0]
    scenario["findings"] = ["A2 must: The agent says who it is first (conversation conv-uat-01-a1)"]
    found = {"UAT-01-A1": {"A2": {"who": "ava", "said": "Puis-je parler à Camille?", "at": 7.3}}}

    page = _render_with(evidence, found)

    assert "The agent says who it is first" in page
    assert "The AVA said, at 0:07" in page and "Puis-je parler à Camille?" in page
    assert '<button type="button" class="seek" data-slot="UAT-01-A1" data-at="7.3">' in page
    assert "Hear it from 0:06" in page


def test_an_uncertain_verdict_is_a_caveat_not_a_failure():
    evidence = _evidence()
    unsure = "the judge marked this call's evaluation unreliable (conversation conv-uat-01-a1)"
    evidence["scenarios"][0]["findings"] = [unsure]

    page = _render(evidence)

    assert '<p class="caveat"><b>Uncertain verdict.</b>' in page
    assert "evaluation unreliable" not in page


def _render_with(evidence: dict, found: dict) -> str:
    from testing_harness import voice_report

    return voice_report.render(
        evidence,
        ava_name="Orders",
        org_name="Acme test",
        recorded_at="2026-12-12T08:02:00Z",
        status="fail",
        audio={},
        found=found,
    )
