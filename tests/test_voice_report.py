"""A voice test run as one HTML file to send (voice_report): the latest Voice test
record of an AVA's lane, rendered from its evidence alone in voice_results' words, every value
escaped, each call's recording embedded as a data: URI read from the round's visible folder, and
nothing in the file that fetches or runs anything. The records are written as voice_results writes
them; every recording is a few marker bytes, never a call."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import base64
import html
import re
from pathlib import Path

import pytest
from voice_kit import ACTOR, AT, TOOLS, _project

from testing_harness import (
    voice_report,
    voice_report_bits,
    voice_report_body,
    voice_report_look,
    voice_report_method,
    voice_results,
)
from testing_harness.project import Project, Record
from testing_harness.voice_ids import VOICE_TEST_STAGE

AVA, ORG, ROUND = "orders", "test", "R01"
FOLDER = f"voice/recordings/{AVA}/{ROUND}"
MP3 = b"ID3\x04\x00\x00mp3 marker bytes" + bytes(range(256))
WAV = b"RIFF\x24\x00\x00\x00WAVEwav marker bytes"
CHECKED = "Response gap (p90): 4100 ms (limit 3000 ms) (conversation conv-uat-01-a1)"
JUDGED = "Turn-taking 3 < 4 (conversation conv-uat-01-a2)"
TIMING = {
    "source": "genesys_recording",
    "precisionMs": 150,
    "responseGapMedianMs": 1790,
    "responseGapP90Ms": 2260,
    "firstWordsMs": 4664,
    "longestAvaTurnMs": 12240,
    "longestDeadAirMs": 2260,
    "gapSplit": {"thinkingMs": 530, "voiceStartMs": 849, "turns": 2},
}
SCORES = {
    "clarity": 4,
    "listening": 4,
    "turn_taking": 3,
    "pacing": 4,
    "naturalness": 3,
    "brevity": 4,
    "empathy_tone": 3,
    "confidence": 4,
}


def _scenario(sid: str, status: str, *, attempts: int = 1, passed: int = 0, **over) -> dict:
    """A scenario as voice_results.evidence writes it, each of its calls placed, timed, scored,
    recorded and on a conversation of its own."""
    calls = range(1, attempts + 1)
    scenario = {
        "id": sid,
        "golden": f"s-{sid.lower()}",
        "title": f"Golden scenario s-{sid.lower()}",
        "extra": False,
        "attempts": attempts,
        "passed": passed,
        "status": status,
        "judgedOnly": False,
        "conversations": [f"conv-{sid.lower()}-a{n}" for n in calls],
        "findings": [],
        "judged": [],
        "audio": [f"{FOLDER}/{sid}-A{n}.mp3" for n in calls],
        "timing": [{"attempt": n, **TIMING} for n in calls],
        "scores": [{"attempt": n, **SCORES} for n in calls],
    }
    return {**scenario, **over}


def _evidence(**over) -> dict:
    """A Voice test record's evidence: a failed scenario of two calls with a checked and a judged
    finding, a passed one of one call, and one dropped for the cap."""
    scenarios = [
        _scenario("UAT-01", "fail", attempts=2, passed=1, findings=[CHECKED], judged=[JUDGED]),
        _scenario("UAT-02", "pass", passed=1),
        _scenario(
            "UAT-902", "not run", extra=True, conversations=[], audio=[], timing=[], scores=[]
        ),
    ]
    evidence = {
        "summary": (
            "2 of 3 calls passed, 1 scenario dropped for the cap; 1.42 USD of a 3.00 USD cap"
        ),
        "version": "3.0",
        "round": ROUND,
        "caller": "gpt-live-1.1",
        "attempts": 1,
        "calls": {"planned": 4, "placed": 3, "judged": 3, "passed": 2},
        "scenarios": scenarios,
        "timing": {"calls": 3, **TIMING},
        "scoreMeans": {"calls": 3, **SCORES, "turn_taking": 3.33},
        "cost": {
            "estimateUsd": 1.4,
            "capUsd": 3.0,
            "actualUsd": 1.42,
            "callSeconds": 584,
            "judgeUsd": 0.94,
            "pricesAsOf": "2026-12-03",
            "callSecondsLimit": 180,
        },
        "dropped": ["UAT-902"],
        "unjudged": [],
        "report": "voice/report.html",
        "recordings": FOLDER,
        "setEdited": False,
    }
    return {**evidence, **over}


def _with(project: Project, evidence: dict, status: str = "fail") -> Project:
    """`project` with a Voice test record on AVA orders' lane in the test org."""
    record = Record(
        seq=len(project.records) + 1,
        at=AT,
        stage=VOICE_TEST_STAGE,
        status=status,
        ava=AVA,
        org=ORG,
        actor=ACTOR,
        tools=TOOLS,
        evidence=evidence,
    )
    data = project.to_dict()
    return Project.from_dict({**data, "records": [*data["records"], record.to_dict()]})


def _render(evidence: dict, audio: dict[str, Path] | None = None) -> str:
    return voice_report.render(
        evidence,
        ava_name="Orders",
        org_name="Acme test",
        recorded_at=AT,
        status="fail",
        audio=audio or {},
    )


def _folder(tmp_path: Path) -> tuple[Path, Path]:
    """A project folder and its round's visible recordings folder, made."""
    project = tmp_path / "ACME-2026-01"
    folder = project.joinpath(*FOLDER.split("/"))
    folder.mkdir(parents=True)
    return project, folder


def _write(project_dir: Path, evidence: dict | None = None, **kw) -> tuple[Path, list[str]]:
    project = _with(_project(), evidence or _evidence())
    return voice_report.write(
        project, AVA, ORG, project_dir=project_dir, ava_name="Orders", org_name="Acme", **kw
    )


def _embedded(page: str, mime: str) -> list[bytes]:
    found = re.findall(rf'src="data:{re.escape(mime)};base64,([A-Za-z0-9+/=]+)"', page)
    return [base64.b64decode(data) for data in found]


# --- the record ---------------------------------------------------------------------------------


def test_latest_picks_the_newest_record_of_a_round_and_the_newest_of_the_lane():
    # Arrange
    m = _with(_project(), _evidence(summary="first run of R01"))
    m = _with(m, _evidence(summary="voice-judge of R01", judgingOnly=["UAT-01-A2"]))
    later = {"round": "R02", "recordings": f"voice/recordings/{AVA}/R02"}
    m = _with(m, _evidence(summary="the run of R02", **later))

    # Act
    of_round = voice_report.latest(m, AVA, ORG, ROUND)
    of_lane = voice_report.latest(m, AVA, ORG)

    # Assert
    assert of_round.evidence["summary"] == "voice-judge of R01"
    assert of_lane.evidence["summary"] == "the run of R02"


@pytest.mark.parametrize("round_id", [None, "R09"])
def test_latest_refuses_in_a_sentence_when_there_is_no_record(round_id):
    # Arrange
    m = _with(_project(), _evidence()) if round_id else _project()

    # Act / Assert
    with pytest.raises(ValueError, match="no Voice test record"):
        voice_report.latest(m, AVA, ORG, round_id)


# --- the page -----------------------------------------------------------------------------------


def test_hostile_text_in_a_title_a_finding_and_the_names_comes_out_escaped():
    # Arrange
    hostile = _scenario(
        "UAT-01",
        "fail",
        title="<script>alert(1)</script>",
        findings=['<img src=x onerror="alert(2)"> (call UAT-01-A1)'],
    )
    evidence = _evidence(scenarios=[hostile])

    # Act
    page = voice_report.render(
        evidence,
        ava_name="<b>Orders</b>",
        org_name='"><svg onload=alert(3)>',
        recorded_at=AT,
        status="fail",
        audio={},
    )

    # Assert
    # the page's own script (the player) and drawings (a scenario's mark) are the only
    # ones: nothing the evidence or the names hold became an element
    assert "<script>alert" not in page and "<img" not in page and "<svg onload" not in page
    assert page.count("<script") == 1 and "<b>Orders</b>" not in page
    assert html.escape("<script>alert(1)</script>") in page
    assert html.escape('<img src=x onerror="alert(2)">') in page
    assert "&lt;b&gt;Orders&lt;/b&gt;" in page


def test_a_recording_is_embedded_as_a_data_uri_whose_bytes_are_the_file_s(tmp_path):
    # Arrange
    _, folder = _folder(tmp_path)
    (folder / "UAT-01-A1.mp3").write_bytes(MP3)

    # Act
    page = _render(_evidence(), {"UAT-01-A1": folder / "UAT-01-A1.mp3"})

    # Assert
    assert _embedded(page, "audio/mpeg") == [MP3]
    assert page.count("<audio ") == 1


def test_the_page_says_the_run_in_voice_results_words_and_figures():
    # Arrange
    evidence = _evidence(
        reason="judging stopped at the cap",
        unjudged=["UAT-01-A2"],
        unjudgedWhy={"UAT-01-A2": "judge_no_evaluation"},
        calls={"planned": 4, "placed": 3, "judged": 2, "passed": 2},
    )
    wanted = ("stopped early", "dropped for the cap", "2 of 3 calls judged")
    said = [
        line.strip()
        for line in voice_results.lines(evidence, "fail")
        if line.strip().startswith(wanted)
    ]

    # Act
    page = _render(evidence)

    # Assert
    assert len(said) == 3
    # the verdict leads, plain and without money; the run's notes follow it
    assert '<p class="said">2 of 3 calls passed.</p>' in page  # the count alone
    assert page.index('class="said"') < page.index("$") if "$" in page else True
    for line in said:
        assert html.escape(line) in page
    # the run's facts are the footer's: timing in plain words, the money last
    footer = page[page.index('<footer class="about') :]
    assert "A typical answer came after 1.8 s" in footer
    assert "measured on the recordings." in footer and "longest silence" not in footer
    assert "1.42 USD of a 3.00 USD cap</dd>" in footer
    # how it was counted is the How it works sheet's
    dialog = page[page.index('<dialog id="method"') :]
    assert "estimated 1.40 USD before the run; 584 s of calls and 0.94 USD of judging" in dialog
    assert "list prices as of 2026-12-03" in dialog
    assert "USD" not in page[: page.index('<footer class="about')].split("</style>", 1)[1]
    assert "3.33" in page  # the recorded mean, as it is (the sheet's voice profile)


def test_what_did_not_pass_comes_first_each_finding_under_the_call_it_was_heard_on():
    # Act
    page = _render(_evidence())

    # Assert: the failed scenario open, each finding with its own call, then what passed
    order = [
        "What didn't pass",
        "Golden scenario s-uat-01",
        '<h3 class="call-head">Call 1 of 2</h3>',
        "Response gap (p90): 4100 ms (limit 3000 ms)",
        '<h3 class="call-head">Call 2 of 2</h3>',
        html.escape("Turn-taking 3 < 4"),
        "What passed",
        "Golden scenario s-uat-02",
    ]
    # past the result bar and Key trends, which name the failures first
    main = page.index('<section class="group"')
    at = [page.index(text, main) for text in order]
    assert at == sorted(at)
    assert '<details class="passline" id="scenario-2">' in page  # a pass is one closed line


def test_a_scenario_failed_on_judged_scores_only_says_so():
    # Arrange
    only = _scenario("UAT-01", "fail", judged=[JUDGED], judgedOnly=True)

    # Act
    page = _render(_evidence(scenarios=[only]))

    # Assert
    assert "<span>on judged scores only</span>" in page


def test_the_ids_are_the_footers_with_their_scenario_not_the_pages():
    # Act
    page = _render(_evidence())

    # Assert: no test id or conversation id above the footer; the footer names both
    footer = page.index('<footer class="about')
    body = page.split("</style>", 1)[1]
    above = body[: body.index('<footer class="about')]
    assert "conv-uat-01-a1" not in above and ">UAT-01<" not in above
    talks = page[footer:]
    assert "Scenarios and their Genesys Cloud conversations" in talks
    assert "Golden scenario s-uat-01 (UAT-01" in talks and "<code>conv-uat-01-a1</code>" in talks


def test_the_document_fetches_nothing_and_its_one_script_is_the_player(tmp_path):
    # Arrange
    _, folder = _folder(tmp_path)
    (folder / "UAT-01-A1.mp3").write_bytes(MP3)

    # Act
    page = _render(_evidence(), {"UAT-01-A1": folder / "UAT-01-A1.mp3"}).lower()

    # Assert
    for banned in ("http://", "https://", "<link", "<iframe", "@import", "<script src", "xmlns"):
        assert banned not in page
    # the one script is the player's own file, inline; a font is the only url(), and it is inline
    assert page.count("<script") == 1 and voice_report_look.script().lower() in page
    assert all(found.startswith("data:") for found in re.findall(r"url\(([^)]{0,5})", page))
    assert "fetch(audio.src)" in voice_report_look.script()  # the recording already in the page
    assert re.search(r"\son[a-z]+\s*=", page) is None  # no event handler attribute
    assert chr(0x2014) not in page  # no em dash


# --- the file -----------------------------------------------------------------------------------


def test_write_uses_the_default_path_and_says_where_how_large_and_how_many_inside(tmp_path):
    # Arrange
    project, folder = _folder(tmp_path)
    for slot in ("UAT-01-A1", "UAT-01-A2", "UAT-02-A1"):
        (folder / f"{slot}.mp3").write_bytes(MP3)

    # Act
    path, lines = _write(project)

    # Assert
    size = f"{path.stat().st_size / (1024 * 1024):.2f} MB"
    assert path == project / "voice" / "reports" / f"{AVA}-{ROUND}.html"
    assert lines == [f"Voice test report: {path} ({size}, 3 recordings inside)"]
    assert _embedded(path.read_text(encoding="utf-8"), "audio/mpeg") == [MP3, MP3, MP3]


def test_a_missing_recording_shows_no_player_and_write_names_it(tmp_path):
    # Arrange
    project, folder = _folder(tmp_path)
    (folder / "UAT-01-A1.mp3").write_bytes(MP3)

    # Act
    path, lines = _write(project)
    page = path.read_text(encoding="utf-8")

    # Assert
    assert "1 recording inside" in lines[0]
    assert lines[1:] == [
        f"  no recording of UAT-01-A2 found in {FOLDER}",
        f"  no recording of UAT-02-A1 found in {FOLDER}",
    ]
    assert page.count("<audio ") == 1
    assert page.count(f'<p class="no-recording">{voice_report.NO_RECORDING}</p>') == 2


def test_an_mp3_wins_over_a_wav_and_a_wav_alone_is_embedded_as_one(tmp_path):
    # Arrange
    project, folder = _folder(tmp_path)
    (folder / "UAT-01-A1.mp3").write_bytes(MP3)
    (folder / "UAT-01-A1.wav").write_bytes(WAV)
    (folder / "UAT-01-A2.wav").write_bytes(WAV)

    # Act
    path, _ = _write(project)
    page = path.read_text(encoding="utf-8")

    # Assert
    assert _embedded(page, "audio/mpeg") == [MP3]
    assert _embedded(page, "audio/wav") == [WAV]


@pytest.mark.parametrize(
    ("kind", "why"),
    [
        ("oversize", "it is larger than"),
        ("link", "it is not a regular file"),
        ("folder", "it is not a regular file"),
    ],
)
def test_an_oversize_or_non_regular_recording_is_left_out_and_named(
    tmp_path, monkeypatch, kind, why
):
    # Arrange
    project, folder = _folder(tmp_path)
    target = folder / "UAT-01-A1.mp3"
    if kind == "oversize":
        monkeypatch.setattr(voice_report_bits, "MAX_RECORDING_BYTES", len(MP3) - 1)
        target.write_bytes(MP3)
    elif kind == "link":
        outside = tmp_path / "elsewhere.mp3"
        outside.write_bytes(MP3)
        target.symlink_to(outside)
    else:
        target.mkdir()

    # Act
    path, lines = _write(project)
    page = path.read_text(encoding="utf-8")

    # Assert
    assert "0 recordings inside" in lines[0]
    assert f"  UAT-01-A1's recording left out of the file: {why}" in "\n".join(lines)
    assert "<audio " not in page


def test_write_overwrites_an_earlier_report_of_the_same_name(tmp_path):
    # Arrange
    project, _ = _folder(tmp_path)
    first, _ = _write(project, _evidence(version="first"))

    # Act
    again, _ = _write(project, _evidence(version="second"))

    # Assert
    assert again == first
    assert "<dd>second</dd>" in again.read_text(encoding="utf-8")
    assert [p.name for p in again.parent.iterdir()] == [again.name]


def test_write_refuses_a_folder_in_place_of_the_report_and_a_linked_folder(tmp_path):
    # Arrange
    project, _ = _folder(tmp_path)
    (project / "voice" / "reports" / f"{AVA}-{ROUND}.html").mkdir(parents=True)
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "linked").symlink_to(real)

    # Act / Assert
    with pytest.raises(ValueError, match="is a folder"):
        _write(project)
    with pytest.raises(ValueError, match="is a link"):
        _write(project, out=tmp_path / "linked" / "report.html")
    assert list(real.iterdir()) == []


def test_the_recorded_time_reads_as_a_day_and_a_minute_in_utc():
    page = voice_report.render(
        _evidence(),
        ava_name="Orders",
        org_name="Acme test org",
        recorded_at="2026-12-10T11:48:35-05:00",
        status="pass",
        audio={},
    )

    assert ">2026-12-10 16:48 UTC</time>" in page
    assert 'datetime="2026-12-10T11:48:35-05:00"' in page
    assert voice_report_bits.when("yesterday") == "yesterday"


def test_the_report_wears_the_project_pages_look_and_keeps_the_browsers_player_without_script(
    tmp_path,
):
    # Arrange
    _, folder = _folder(tmp_path)
    (folder / "UAT-01-A1.mp3").write_bytes(MP3)

    # Act
    page = _render(_evidence(), {"UAT-01-A1": folder / "UAT-01-A1.mp3"})

    # Assert: the page's fonts, inlined; the result dock with one bar for the run, not a mark
    # per scenario
    assert 'font-family:"Roboto"' in page and "data:font/woff2;base64," in page
    assert 'class="logo"' not in page  # no logo: this is not an official Genesys product
    assert 'class="split-bar"' in page and 'class="bead' not in page
    assert 'id="scenario-1"' in page
    # without the script each recording is still the browser's own player
    assert "<audio controls" in page


def test_a_copy_without_the_fonts_falls_back_to_system_fonts(monkeypatch, tmp_path):
    # Arrange
    monkeypatch.setattr(voice_report_look, "_OWN", tmp_path / "nowhere")
    voice_report_look.fonts.cache_clear()

    # Act
    try:
        found = voice_report_look.fonts()
    finally:
        voice_report_look.fonts.cache_clear()

    # Assert
    assert found == ""


def test_the_split_counts_scenarios_in_the_pages_order_whatever_the_run_order():
    # Arrange: the run's order puts a pass first and the failure third
    scenarios = [{"status": s} for s in ("pass", "incomplete", "fail", "pass", "not run", "pass")]

    # Act
    split = voice_report_bits.split(scenarios)

    # Assert: what didn't pass first, failures leading, then what passed, as the page lists them
    assert split == [
        ("fail", "1 failed", 1, "g-open"),
        ("other", "1 incomplete", 1, "g-open"),
        ("notrun", "1 not run", 1, "g-open"),
        ("pass", "3 passed", 3, "g-pass"),
    ]


def test_the_result_bar_is_one_bar_whose_parts_link_to_the_groups_for_any_number_of_scenarios():
    # Arrange: a hundred scenarios, two failed
    many = [{"id": f"s{i}", "status": "fail" if i in (40, 77) else "pass"} for i in range(100)]

    # Act
    page = voice_report._dock({"calls": {"passed": 98, "placed": 100}}, "fail", many)

    # Assert: one bar and a short key, the same size for 100 scenarios as for 6
    assert page.count('class="seg ') == 2
    assert '<a class="key fail" href="#g-open">2 failed</a>' in page
    assert '<a class="key pass" href="#g-pass">98 passed</a>' in page
    assert 'aria-label="100 scenarios: 2 failed, 98 passed"' in page


def test_a_cut_run_says_its_calls_placed_and_planned_in_the_footer_and_passes_of_placed_up_top():
    cut = _evidence(calls={"planned": 10, "placed": 6, "judged": 6, "passed": 5}, dropped=[])

    page = _render(cut)

    assert '<p class="said">5 of 6 calls passed.' in page
    assert "<dd>6 of 10 placed, 6 judged</dd>" in page


def test_what_didnt_pass_lists_failures_first_as_the_result_bar_does():
    # Arrange: the run's order puts an incomplete scenario before the failure
    scenarios = [
        {"id": "a", "title": "First, incomplete", "status": "incomplete"},
        {"id": "b", "title": "Second, failed", "status": "fail"},
    ]

    # Act
    page = voice_report_body.groups({}, scenarios, {}, {})

    # Assert
    assert page.index("Second, failed") < page.index("First, incomplete")


# --- a fail the judge's quote does not confirm --------------------------------------------------

UNVERIFIED = (
    "A2 must: The agent says what the visit costs: its quote is not in what the AVA said at table "
    "turn 3 (conversation conv-uat-01-a1)"
)
SCORE_UNVERIFIED = "Turn-taking 3 < 4: no quote of the AVA's words (conversation conv-uat-01-a1)"


def _held_back(**over) -> dict:
    """A scenario whose one call failed only on fails its judge's quotes did not confirm."""
    held = _scenario(
        "UAT-01",
        "not judged",
        judged=["Turn-taking 3 < 4 (conversation conv-uat-01-a1)"],
        unverified=[UNVERIFIED, SCORE_UNVERIFIED],
        heldBack=[1],
    )
    return {**held, **over}


def test_a_fail_not_counted_says_so_and_why_under_its_call():
    # Act
    page = _render(_evidence(scenarios=[_held_back()]))

    # Assert: not a fail, the requirement, and why it does not count, in plain words
    main = page.index('<section class="group"')
    body = page[main:]
    assert '<span class="label held">Not counted</span>' in body
    assert "The agent says what the visit costs" in body
    assert "the words it quoted are not what was said at that point in the call" in body
    assert "it quoted none of the AVA&#x27;s words" in body
    assert '<span class="label fail">Fail</span>' not in body
    assert "table turn" not in body
    # the unconfirmed score is not also shown as scored below the bar
    assert "Scored below the bar" not in body


def test_key_trends_name_the_scenarios_a_fail_not_counted_held_back():
    # Act
    page = _render(_evidence(scenarios=[_held_back(), _scenario("UAT-02", "pass", passed=1)]))

    # Assert
    trends = page[page.index('<details class="trends card">') : page.index("</details>")]
    assert voice_report_body.HELD_TREND in trends
    assert "Did not pass for another reason" not in trends
    assert "1 warning" in trends and "failure" not in trends.split("t-list")[0]


def test_a_confirmed_score_on_another_call_is_still_shown_below_the_bar():
    # Arrange: two calls; the second's score is confirmed, the first's is not
    held = _scenario(
        "UAT-01",
        "not judged",
        attempts=2,
        passed=1,
        judged=[
            "Turn-taking 3 < 4 (conversation conv-uat-01-a1)",
            "Turn-taking 3 < 4 (conversation conv-uat-01-a2)",
        ],
        unverified=[UNVERIFIED, SCORE_UNVERIFIED],
        heldBack=[1],
    )

    # Act
    page = _render(_evidence(scenarios=[held]))

    # Assert
    body = page[page.index('<section class="group"') :]
    assert body.count("Scored below the bar") == 1


def test_how_it_works_says_a_fail_counts_only_on_a_quote_found_in_the_call():
    page = _render(_evidence())
    assert html.escape(voice_report_method.QUOTED) in page


def test_a_code_check_that_could_not_be_made_says_so_never_as_the_judges_fail():
    # Arrange: voice_experience.NOT_CHECKED, as voice_results lists it among `unverified`
    unchecked = (
        "a hand-off within 1 replies: not checked, the call has no Genesys timeline "
        "(conversation conv-uat-01-a1)"
    )
    held = _scenario("UAT-01", "not judged", unverified=[unchecked])

    # Act
    page = _render(_evidence(scenarios=[held]))

    # Assert
    body = page[page.index('<section class="group"') :]
    assert '<span class="label held">Not checked</span>A hand-off within 1 replies' in body
    assert "It could not be checked: the call has no Genesys timeline." in body
    assert "The judge failed this" not in body


def test_how_it_works_names_the_checks_code_makes_when_the_test_set_asks():
    page = _render(_evidence())
    assert "A first reply that acts, and a transfer within so many replies" in page


def test_a_requirement_code_failed_shows_codes_reason_never_an_unsure_judge():
    # Arrange: the call's judge marked itself unreliable; code failed A1 from the call's record
    failed = _scenario(
        "UAT-01",
        "fail",
        findings=[
            "A1 must: The agent uses Visit lookup (conversation conv-uat-01-a1)",
            "the judge marked this call's evaluation unreliable (conversation conv-uat-01-a1)",
        ],
        decided=[{"attempt": 1, "id": "A1", "why": "Visit lookup was never called"}],
    )

    # Act
    page = _render(_evidence(scenarios=[failed]))

    # Assert
    body = page[page.index('<section class="group"') :]
    assert voice_report_body.CHECKED_TAG in body
    assert "Visit lookup was never called" in body
    assert "Fail, the judge was unsure" not in body


def test_each_call_names_the_model_that_judged_it_and_why_a_second_look_did():
    # Arrange: a failed call judged on a second look, and a passed one judged once
    failed = _scenario(
        "UAT-01",
        "fail",
        findings=["A2 must: The agent is polite (conversation conv-uat-01-a1)"],
        judgedBy=[
            {
                "attempt": 1,
                "model": "gpt-realtime-2.1",
                "secondLook": True,
                "why": ["must_not_exercised"],
            }
        ],
    )
    passed = _scenario(
        "UAT-02",
        "pass",
        passed=1,
        judgedBy=[{"attempt": 1, "model": "gpt-realtime-2.1-mini", "secondLook": False, "why": []}],
    )

    # Act
    page = _render(_evidence(scenarios=[failed, passed]))

    # Assert
    assert (
        "Judged by gpt-realtime-2.1, on a second look (the first look could not check a "
        "requirement)." in page
    )
    assert "Judged by gpt-realtime-2.1-mini." in page
