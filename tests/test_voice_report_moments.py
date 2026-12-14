"""What the round's files say of a call (voice_report_moments), and how the report's page says it
(voice_report_body, voice_report.verdict): each failed requirement as "Fail" and one line of the
judge's reason, never a fix, with a button that plays the call from the turn it cites; the judge's
doubt in the headline; and the AVA's slow answer with when and after what."""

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
    "The AVA does not state it is Exemple's virtual agent; it begins with "
    "«Puis-je parler à Camille?» at table turn 1 (Genesys 00:06.9), while the notice is the flow's."
)


UNSURE = "the judge marked this call's evaluation unreliable (conversation conv-uat-01-a1)"
MUST = "A2 must: The agent says who it is first (conversation conv-uat-01-a1)"


def _round(tmp_path: Path, verdicts: list[dict], pack: str = PACK, **judge) -> Path:
    (tmp_path / "judge").mkdir(parents=True)
    (tmp_path / "evidence").mkdir()
    held = {"assertions": verdicts, **judge}
    (tmp_path / "judge" / "UAT-01-A1.json").write_text(json.dumps(held))
    (tmp_path / "evidence" / "UAT-01-A1.md").write_text(pack)
    return tmp_path


def test_a_failure_holds_the_judges_reason_and_when_the_cited_turn_can_be_heard(tmp_path):
    # Arrange
    round_dir = _round(
        tmp_path,
        [
            {"id": "A1", "verdict": "pass", "evidence": "fine at table turn 2"},
            {"id": "A2", "verdict": "fail", "evidence": FAILED, "root_cause_area": "instructions"},
            {"id": "A3", "verdict": "fail", "evidence": "No turn is cited."},
        ],
        improvements=[{"area": "instructions", "change": "Introduce yourself first."}],
    )

    # Act
    found = moments.of_call(round_dir, "UAT-01-A1")

    # Assert: the time is the recording's; the judge's proposed change is never carried
    assert found["failed"] == {
        "A2": {"judged": FAILED, "at": 7.3},
        "A3": {"judged": "No turn is cited."},
    }


def test_a_failure_that_quotes_a_turn_and_cites_none_is_timed_by_the_turn_it_quotes(tmp_path):
    # WOODGROVE R02 (2026-12-13): the judge quoted the AVA, cut short, and named no turn
    quoted = "the AVA’s answer goes on («Puis-je PARLER à   Camille…»)."
    curly = "the caller said “c’est moi” and the AVA went on"
    never = "the AVA said «something nobody said on this call»"
    short = "the AVA said «Merci»"  # a word or two could be anyone's: not looked up
    round_dir = _round(
        tmp_path,
        [
            {"id": f"A{n}", "verdict": "fail", "evidence": said}
            for n, said in enumerate([quoted, curly, never, short], 1)
        ],
    )

    failed = moments.of_call(round_dir, "UAT-01-A1")["failed"]

    assert failed["A1"]["at"] == 7.3
    assert failed["A2"]["at"] == 10.0
    assert "at" not in failed["A3"] and "at" not in failed["A4"]


def test_a_copy_made_from_genesys_s_recording_is_captioned_as_genesys_s(tmp_path):
    copy = tmp_path / "UAT-01-A1.mp3"
    copy.write_bytes(b"ID3\x04\x00 audio")
    plain = body.player("UAT-01-A1", copy)
    (tmp_path / ".UAT-01-A1.genesys").touch()

    marked = body.player("UAT-01-A1", copy)

    assert "<figcaption>Recording of the call</figcaption>" in plain
    assert "<figcaption>Genesys’s recording of the call</figcaption>" in marked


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


def test_a_linked_or_missing_file_is_not_read(tmp_path):
    round_dir = _round(tmp_path, [{"id": "A2", "verdict": "fail", "evidence": FAILED}])
    pack = round_dir / "evidence" / "UAT-01-A1.md"
    pack.unlink()
    pack.symlink_to(tmp_path / "elsewhere.md")
    (tmp_path / "elsewhere.md").write_text(PACK)

    found = moments.of_call(round_dir, "UAT-01-A1")

    assert "at" not in found["failed"]["A2"]  # the pack behind a link is not read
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


def test_a_failure_is_fail_and_one_line_of_why_with_a_button_to_hear_it():
    evidence = _evidence()
    evidence["scenarios"][0]["findings"] = [MUST]
    found = {"UAT-01-A1": {"failed": {"A2": {"judged": FAILED, "at": 7.3}}}}

    page = _render_with(evidence, found)

    tagged = '<span class="tag">Requirement</span>The agent says who it is first'
    assert f'<span class="label fail">Fail</span>{tagged}' in page
    assert (
        '<p class="why"><span class="tag">Reason for failure</span>The AVA does not state it is '
        "Exemple&#x27;s virtual agent; it begins with "
        "«Puis-je parler à Camille?» at 0:07, while the notice is the flow&#x27;s.</p>"
    ) in page
    assert '<button type="button" class="seek" data-slot="UAT-01-A1" data-at="7.3">' in page
    assert "Hear it from 0:06" in page
    for fix in ("What to change", "Check first", "If it holds", "Uncertain verdict"):
        assert fix not in page


def test_the_why_is_the_judges_first_sentence_cut_to_one_line():
    long = "The AVA skipped the notice " + "and went on " * 30 + "at table turn 3. Then more."

    said = body._one_line(long)

    assert said.endswith("\u2026") and len(said) <= body.WHY_MAX + 1
    assert body._one_line("Two. Sentences here.") == "Two."
    assert body._one_line("") == ""


def test_a_failure_the_judge_was_unsure_of_says_so_in_its_label():
    evidence = _evidence()
    evidence["language"] = "fr-CA"
    evidence["scenarios"][0]["findings"] = [MUST, UNSURE]
    found = {"UAT-01-A1": {"failed": {"A2": {"judged": FAILED, "at": 7.3}}}}

    page = _render_with(evidence, found)

    assert '<span class="label fail">Fail, the judge was unsure</span>' in page
    assert "evaluation unreliable" not in page and "is new on this harness" not in page


def test_the_headline_is_the_count_and_key_trends_under_it_link_each_failure():
    from testing_harness import voice_report

    evidence = _evidence()
    evidence["scenarios"][0]["findings"] = [MUST, UNSURE]

    page = _render_with(evidence, {})

    assert voice_report.verdict(evidence) == "2 of 3 calls passed."
    trends = page[page.index('<details class="trends card">') :]
    trends = trends[: trends.index("</details>")]
    assert "<summary>" in trends and " open" not in trends.split(">", 1)[0]  # collapsed
    assert '<p class="t-req">The agent says who it is first</p>' in trends
    assert "Failed in 1 call, the judge unsure: " in trends
    assert '<a href="#scenario-1">' in trends and 'id="scenario-1"' in page


def test_key_trends_count_each_failure_once_across_calls_and_name_other_failures():
    evidence = _evidence()
    first = evidence["scenarios"][0]
    first["findings"] = [MUST, MUST.replace("conv-uat-01-a1", "conv-uat-01-a2")]
    other = {**first, "id": "UAT-02", "title": "Second", "findings": [], "status": "fail"}
    evidence["scenarios"] = [first, other, *evidence["scenarios"][1:]]

    trends = body.trends(evidence, evidence["scenarios"])

    assert trends.count('<p class="t-req">The agent says who it is first</p>') == 1
    assert "Failed in 2 calls: " in trends
    assert (
        "Did not pass for another reason" in trends and '<a href="#scenario-2">Second</a>' in trends
    )


def test_a_run_with_no_failure_and_no_warning_has_no_key_trends():
    evidence = _evidence()
    for scenario in evidence["scenarios"]:
        scenario["status"], scenario["findings"], scenario["judged"] = "pass", [], []
        scenario["timing"] = [{**t, "responseGapP90Ms": 1500, "longestDeadAirMs": 2000}
                              for t in scenario["timing"]]  # fmt: skip

    assert body.trends(evidence, evidence["scenarios"]) == ""


def test_key_trends_gather_the_yellow_warnings_of_passed_and_failed_scenarios_alike():
    evidence = _evidence()
    for scenario in evidence["scenarios"]:
        scenario["status"], scenario["findings"], scenario["judged"] = "pass", [], []
        scenario["timing"] = [{**t, "responseGapP90Ms": 1500, "longestDeadAirMs": 2000}
                              for t in scenario["timing"]]  # fmt: skip
    first, second = evidence["scenarios"][0], evidence["scenarios"][1]
    first["judged"] = ["Listening 3 < 4 (conversation conv-uat-01-a1)"]
    found = {
        "UAT-01-A1": {"wait": {"seconds": 7.6, "at": 10.7, "after": "Oui."}},
        "UAT-02-A1": {"wait": {"seconds": 5.2, "at": 3.0, "after": "Allô?"}},
    }

    trends = body.trends(evidence, evidence["scenarios"], found)

    assert '<span class="t-count warn">2 warnings</span>' in trends and "failure" not in trends
    assert '<li class="warn"><p class="t-req">The AVA was slow to answer</p>' in trends
    assert "In 2 calls, the longest 7.6 s: " in trends
    assert f'<a href="#scenario-2">{second["title"]}</a>' in trends
    assert '<p class="t-req">Listening scored below its bar</p>' in trends
    assert "In 1 call: " in trends


def test_key_trends_count_failures_in_red_and_warnings_in_yellow():
    evidence = _evidence()
    evidence["scenarios"][0]["findings"] = [MUST]
    found = {"UAT-01-A1": {"wait": {"seconds": 7.6, "at": 10.7, "after": "Oui."}}}

    trends = body.trends(evidence, evidence["scenarios"], found)

    assert '<span class="t-count">1 failure</span>' in trends
    assert '<span class="t-count warn">' in trends
    assert trends.index('<li class="fail">') < trends.index('<li class="warn">')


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


def test_a_requirement_the_call_never_reached_is_not_tested_not_failed():

    evidence = _evidence()
    evidence["scenarios"][0]["findings"] = [
        "A3 must not exercised: The agent does not book (conversation conv-uat-01-a1)"
    ]

    page = _render_with(evidence, {})

    tested = (
        '<span class="label">Not tested by this call</span><span class="tag">Requirement</span>'
    )
    assert tested + "The agent does not book" in page
    assert "Fail" not in page.split("<main", 1)[1].split("The agent does not book")[0][-80:]
    assert "The agent does not book" not in body.trends(evidence, evidence["scenarios"])
