"""What the round's files say of a call (voice_report_moments), and how the report's page says it
(voice_report_body, voice_report.verdict): the turn Genesys recorded at a failed requirement, the
judge's reason in plain words and the change it proposes, a button that plays the call from there,
the judge's doubt first and in the headline, and the AVA's slow answer with when and after what."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json

from test_voice_report import _evidence
from testing_harness import voice_report_body as body
from testing_harness import voice_report_moments as moments

PACK = """# Evidence UAT-01-A1

| Turn | Who | Genesys | Audio (rec) | Text |
| --- | --- | --- | --- | --- |
| 0 | flow | — | — | Inbound flow legal greeting (TTS, not an AVA reporting turn). |
| 1 | ava | 00:06.9 | 00:07.3–00:08.8 | Puis-je parler à Camille? |
| 2 | caller | 00:10.6 | 00:10.0–00:10.7 | Oui, c'est moi. |
| 3 | ava | 00:17.9 | 00:18.3–00:19.0 | Merci. |

### Silence gap markers (>1.5 s)

- [SILENCE GAP: 00:00.0–00:07.3 (7.3s between table turns 0 and 1)]
- [SILENCE GAP: 00:10.7–00:18.3 (7.6s between table turns 2 and 3)]
"""
FAILED = (
    "The AVA does not state it is Exemple's virtual agent; it begins with «Puis-je parler à Camille?» "
    "at table turn 1 (Genesys 00:06.9), while the notice is the flow's."
)


CHANGE = "Introduce yourself as Exemple's virtual agent before the identity check."


def _round(tmp_path: Path, verdicts: list[dict], pack: str = PACK, **judge) -> Path:
    (tmp_path / "judge").mkdir(parents=True)
    (tmp_path / "evidence").mkdir()
    held = {"assertions": verdicts, **judge}
    (tmp_path / "judge" / "UAT-01-A1.json").write_text(json.dumps(held))
    (tmp_path / "evidence" / "UAT-01-A1.md").write_text(pack)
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
    failed = found["failed"]
    assert set(failed) == {"A2", "A3"}
    assert failed["A2"]["who"] == "ava" and failed["A2"]["said"] == "Puis-je parler à Camille?"
    assert failed["A2"]["at"] == 7.3
    assert failed["A2"]["opening"] is True  # the AVA's first turn, after the line's greeting
    assert failed["A3"] == {"judged": "No turn is cited."}


def test_the_change_is_the_judges_own_for_the_area_it_blames_and_used_once(tmp_path):
    round_dir = _round(
        tmp_path,
        [
            {"id": "A2", "verdict": "fail", "evidence": FAILED, "root_cause_area": "instructions"},
            {"id": "A3", "verdict": "fail", "evidence": "x", "root_cause_area": "instructions"},
            {"id": "A4", "verdict": "fail", "evidence": "y", "root_cause_area": None},
        ],
        improvements=[
            {"area": "tools", "change": "Gate the extra tool."},
            {"area": "instructions", "change": CHANGE},
        ],
    )

    failed = moments.of_call(round_dir, "UAT-01-A1")["failed"]

    assert failed["A2"]["change"] == CHANGE
    assert "change" not in failed["A3"] and "change" not in failed["A4"]


def test_the_slowest_answer_is_the_avas_after_a_caller_never_the_greeting(tmp_path):
    round_dir = _round(tmp_path, [])

    found = moments.of_call(round_dir, "UAT-01-A1")

    # the 7.3 s after the line's greeting is the greeting playing, not the AVA
    assert found["wait"] == {
        "seconds": 7.6,
        "at": 10.7,
        "after": "Oui, c'est moi.",
        "from": 10.0,
        "closing": True,
    }
    assert "failed" not in found and "doubt" not in found


def test_the_doubt_names_the_timeline_when_the_pack_found_it_did_not_line_up(tmp_path):
    shaky = PACK.replace("| Turn |", "**Timeline unreliable** — checks failed.\n\n| Turn |")
    timeline = moments.of_call(_round(tmp_path / "a", [], shaky), "UAT-01-A1")
    judge = moments.of_call(
        _round(tmp_path / "b", [], PACK, evaluation_reliable=False), "UAT-01-A1"
    )

    assert timeline["doubt"] == "timeline" and judge["doubt"] == "judge"


def test_a_linked_or_missing_file_is_not_read(tmp_path):
    round_dir = _round(tmp_path, [{"id": "A2", "verdict": "fail", "evidence": FAILED}])
    pack = round_dir / "evidence" / "UAT-01-A1.md"
    pack.unlink()
    pack.symlink_to(tmp_path / "elsewhere.md")
    (tmp_path / "elsewhere.md").write_text(PACK)

    found = moments.of_call(round_dir, "UAT-01-A1")

    assert "said" not in found["failed"]["A2"]  # the pack behind a link is not read
    assert "wait" not in found
    assert moments.of_call(round_dir, "../UAT-01-A1") == {}
    assert moments.of_round(None, ["UAT-01-A1"]) == {}


def test_the_judges_reason_drops_its_table_references_and_the_quote_shown_above_it():
    said = body._plainly(FAILED)
    shown = body._plainly(FAILED, "Puis-je parler à Camille?")

    assert "table turn" not in said and "Genesys" not in said
    assert "«Puis-je parler à Camille?» at 0:07, while" in said
    assert "it begins with the line above, while the notice" in shown


def test_a_slow_answer_says_when_and_after_what_and_plays_from_the_callers_turn():
    wait = {"seconds": 7.6, "at": 10.7, "after": "Oui, c'est moi.", "from": 10.0}

    page = body._flag({"longestDeadAirMs": 7700}, wait, "UAT-01-A1")

    closing = body._flag(None, {**wait, "closing": True}, "UAT-01-A1")

    assert "The AVA took 7.6 s to answer at 0:11, after the caller said" in page
    assert "The AVA took 7.6 s to give its closing line at 0:11" in closing
    assert '<button type="button" class="seek" data-slot="UAT-01-A1" data-at="10">' in page
    assert body._flag(None, {**wait, "seconds": 2.0}, "UAT-01-A1") == ""


def test_without_the_files_a_calls_timing_says_how_long_the_ava_took_but_not_where():
    assert body._flag({"longestDeadAirMs": 2000, "responseGapP90Ms": 2500}) == ""
    one = body._flag({"longestDeadAirMs": 7700, "responseGapP90Ms": 7640})
    two = body._flag({"longestDeadAirMs": 4000, "responseGapP90Ms": 4100})

    assert one == '<p class="flag">The AVA&#x27;s slowest answer took 7.7 s to start.</p>'
    assert "One of the AVA&#x27;s answers in ten took 4.1 s or more." in two


def test_the_page_quotes_the_turn_and_plays_the_call_from_just_before_it():
    evidence = _evidence()
    scenario = evidence["scenarios"][0]
    scenario["findings"] = ["A2 must: The agent says who it is first (conversation conv-uat-01-a1)"]
    said = {"who": "ava", "said": "Puis-je parler à Camille?", "at": 7.3, "change": CHANGE}
    found = {"UAT-01-A1": {"failed": {"A2": said}}}

    page = _render_with(evidence, found)

    assert "The agent says who it is first" in page
    assert "The AVA said, at 0:07" in page and "Puis-je parler à Camille?" in page
    assert '<button type="button" class="seek" data-slot="UAT-01-A1" data-at="7.3">' in page
    assert "Hear it from 0:06" in page
    assert '<p class="change"><b>What to change</b>' in page and "virtual agent before" in page


def test_a_failure_at_the_avas_first_turn_after_the_lines_greeting_forks_the_change():
    evidence = _evidence()
    evidence["scenarios"][0]["findings"] = [MUST]
    said = {"who": "ava", "said": "Puis-je parler à Camille?", "at": 7.3, "change": CHANGE}
    found = {"UAT-01-A1": {"failed": {"A2": {**said, "opening": True}}, "doubt": "timeline"}}

    page = _render_with(evidence, found)

    assert "Listen to the opening first. The test line plays its own greeting" in page
    assert "the AVA is fine and the requirement needs rewording" in page
    assert "If no greeting plays: " + CHANGE.replace("'", "&#x27;") in page
    assert "The AVA said, around 0:07" in page  # the timeline did not line up


UNSURE = "the judge marked this call's evaluation unreliable (conversation conv-uat-01-a1)"
MUST = "A2 must: The agent says who it is first (conversation conv-uat-01-a1)"


def test_an_uncertain_verdict_comes_first_in_the_call_and_the_change_is_to_check_first():
    evidence = _evidence()
    evidence["language"] = "fr-CA"
    evidence["scenarios"][0]["findings"] = [MUST, UNSURE]
    said = {"who": "ava", "said": "Puis-je parler à Camille?", "at": 7.3, "change": CHANGE}
    found = {"UAT-01-A1": {"failed": {"A2": said}, "doubt": "timeline"}}

    page = _render_with(evidence, found)

    caveat = page.index('<p class="caveat"><b>Uncertain verdict.</b>')
    assert caveat < page.index("The agent says who it is first", page.index("<main"))
    assert "did not line up" in page and "French (fr-CA) is new on this harness" in page
    assert '<p class="change check"><b>Check first</b> Listen to the moment' in page
    assert "If it holds: " + CHANGE.replace("'", "&#x27;") in page
    assert "evaluation unreliable" not in page


def test_the_headline_says_what_was_not_met_and_whether_the_judge_was_sure():
    from testing_harness import voice_report

    evidence = _evidence()
    evidence["scenarios"][0]["findings"] = [MUST, UNSURE]
    unsure = voice_report.verdict(evidence)
    evidence["scenarios"][0]["findings"] = [MUST]
    sure = voice_report.verdict(evidence)

    assert "Not met, though the judge was unsure: The agent says who it is first." in unsure
    assert "Not met: The agent says who it is first." in sure and "unsure" not in sure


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
