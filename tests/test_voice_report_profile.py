"""The report's voice profile (voice_report_radar), its bar ticks, and its Method dialog
(voice_report_method): drawn and said only from what the record holds, and one report a run."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import re

import pytest

from test_voice_report import SCORES, _evidence, _render
from testing_harness import voice_report_method, voice_report_radar, voice_scores

BARS = dict.fromkeys(SCORES, 4) | {"pacing": 3, "brevity": 3}
MEANS = {"calls": 3, **SCORES, "turn_taking": 3.33}


def _polygons(svg: str, css: str) -> list[str]:
    return re.findall(rf'<polygon points="([^"]+)" class="{css}"/>', svg)


# --- the voice profile --------------------------------------------------------------------------


def test_the_profile_draws_the_means_the_bars_and_each_call_and_says_every_value():
    calls = [SCORES, {**SCORES, "clarity": 5}]

    svg = voice_report_radar.svg(MEANS, BARS, calls)

    assert len(_polygons(svg, "rd-mean")) == 1
    assert len(_polygons(svg, "rd-bar")) == 1
    assert len(_polygons(svg, "rd-call")) == 2
    assert 'role="img"' in svg and "<title" in svg
    described = re.search(r"<desc[^>]*>(.*?)</desc>", svg).group(1)
    assert described.startswith("Means across 3 scored calls, out of 5: Clarity 4 (bar 4)")
    assert "Turn-taking 3.33 (bar 4, below it)" in described


def test_a_mean_below_its_bar_marks_its_label_and_dot_and_the_legend_says_so():
    svg = voice_report_radar.svg(MEANS, BARS, [SCORES])
    legend = voice_report_radar.legend(MEANS, BARS, [SCORES])

    assert re.search(r'class="rd-label low">Turn-taking<', svg)
    assert svg.count('class="rd-dot low"') == 3  # turn-taking, naturalness, empathy below 4
    assert "Mean below its bar" in legend
    assert "Each call" not in legend  # one call outlines nothing


def test_a_missing_score_is_left_out_never_drawn_as_one():
    means = {k: v for k, v in MEANS.items() if k != "pacing"}

    svg = voice_report_radar.svg(means, BARS, [SCORES])

    assert ">Pacing<" not in svg
    assert len(_polygons(svg, "rd-mean")[0].split()) == 7


def test_fewer_than_three_scores_draw_nothing():
    assert voice_report_radar.svg({"calls": 1, "clarity": 4, "pacing": 3}, {}, []) == ""
    assert voice_report_radar.legend({"calls": 1, "clarity": 4}, {}, []) == ""


def test_a_record_without_bars_draws_no_bar_and_a_call_missing_a_score_no_outline():
    partial = {k: v for k, v in SCORES.items() if k != "brevity"}

    svg = voice_report_radar.svg(MEANS, {}, [SCORES, partial])

    assert _polygons(svg, "rd-bar") == []
    assert _polygons(svg, "rd-call") == []  # one full call is not worth an outline
    assert "Pass bar" not in voice_report_radar.legend(MEANS, {}, [SCORES, partial])


def test_a_score_off_the_scale_is_clamped_to_it():
    high = {**MEANS, "clarity": 9}

    first = _polygons(voice_report_radar.svg(high, {}, []), "rd-mean")[0].split()[0]

    assert first == f"0.0,{-voice_report_radar.RADIUS:.1f}"  # the top of the outer ring


# --- the report ---------------------------------------------------------------------------------


def test_the_scores_across_the_run_are_drawn_in_the_method_dialog_not_on_the_page():
    page = _render(_evidence(scoreBars=BARS))

    dialog = page[page.index('<dialog id="method"') :]
    assert "Voice scores</h3>" in dialog and 'class="radar"' in dialog
    assert 'class="radar"' not in page[: page.index('<dialog id="method"')]
    assert 'class="meters"' not in page


def test_a_record_from_before_bars_still_draws_its_profile_without_a_bar():
    body = _render(_evidence()).split("</style>", 1)[1]  # past the stylesheet

    assert 'class="radar"' in body and 'class="rd-bar"' not in body


def test_the_header_opens_the_method_dialog_and_no_kind_label_is_left():
    page = _render(_evidence())

    assert 'data-open="method"' in page and 'aria-haspopup="dialog"' in page
    assert '<dialog id="method" class="sheet" aria-labelledby="method-title">' in page
    assert '<p class="kind">' not in page


# --- the method ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("attempts", "needed"), [(1, 1), (2, 2), (3, 2), (4, 3), (5, 4)])
def test_a_scenario_needs_two_thirds_of_its_calls(attempts, needed):
    assert voice_report_method.needed(attempts) == needed


def test_the_method_says_this_runs_language_direction_bars_and_rule():
    evidence = _evidence(scoreBars=BARS, language="fr-CA", direction="outbound", attempts=3)

    said = voice_report_method.dialog(evidence, "Orders")

    assert "speaks French (fr-CA)" in said and "speaking French (fr-CA)" in said
    assert "French (fr-CA) is unproven here" in said
    assert "the person it calls dials in and answers first" in said
    assert "Each scenario had 3 calls: it passes when 2 of them do." in said
    assert "A critical scenario passes only when 3 of 3 calls pass" in said
    assert "is incomplete, never a pass" in said
    assert "<caption>Voice score bars, out of 5</caption>" in said
    assert "as of 2026-12-03" in said and "version 3.0" in said and "gpt-live-1.1" in said


def test_the_method_of_an_inbound_english_run_says_neither_and_never_the_bundled_setups():
    said = voice_report_method.dialog(_evidence(language="en-US"), "Orders")

    assert "answers first" not in said and "unproven" not in said
    assert "Each scenario had one call: it passes when that call does." in said
    lowered = said.lower()
    assert not any(word in lowered for word in ("campaign", "webhook", "emotional load"))


def test_the_call_is_drawn_as_five_stops_from_the_caller_to_the_ava():
    drawn = voice_report_method.path("Orders", "3.0", "gpt-live-1.1", "en-US")

    stops = re.findall(r'<span class="m-step">([^<]*)</span>', drawn)
    assert stops == ["gpt-live-1.1 caller", "Test number", "Inbound flow", "Bot flow", "Orders"]
    assert "plays the line&#x27;s greeting" in drawn and "version 3.0" in drawn
    assert drawn.startswith('<ol class="m-path" aria-label="The path of one test call">')


def test_the_sheet_reads_in_numbered_sections_and_grades_in_one_table():
    said = voice_report_method.dialog(_evidence(scoreBars=BARS), "Orders", profile="<svg/>")

    titles = re.findall(r'<span class="m-num" aria-hidden="true">(\d)</span>([^<]*)</h3>', said)
    assert titles == [
        ("1", "The call"),
        ("2", "How a call is graded"),
        ("3", "Voice scores"),
        ("4", "Read it with care"),
    ]
    assert said.count('<tr><th scope="row">') == 6 + len(BARS)  # six graded rows, the bars
    assert '<td class="m-never">Never</td>' in said  # timing never fails a call
    assert "as the caller heard it, the line&#x27;s greeting and the AVA&#x27;s own closing" in said
    assert "This tool, from Genesys Cloud&#x27;s record of the conversation" in said
    assert "a call off script is no result" in said
    assert "Each call names the model that judged it" in said
    assert said.index('class="m-lead"') < said.index('class="m-facts"') < said.index("m-path")


def test_without_scores_the_care_section_is_numbered_three():
    said = voice_report_method.dialog(_evidence(), "Orders")

    assert '<span class="m-num" aria-hidden="true">3</span>Read it with care' in said
    assert "Voice scores</h3>" not in said


def test_the_care_section_says_what_the_test_line_speaks_and_hears_with():
    # 2026-12-16: a line that heard only French and kept only the end of what a caller said over
    # the AVA lost requests, and nothing on the report said how the line was set
    line = {
        "language": "fr-CA",
        "voice": None,
        "defaultEngine": "Example TTS",
        "sttEngine": "Deepgram Flux",
        "bargeIn": False,
        "greeting": False,
        "checked": True,
    }

    said = voice_report_method.dialog({**_evidence(), "lineSpeech": line}, "Orders")

    assert (
        "The test line hears callers in French (fr-CA) only, with Deepgram Flux; speaks with the "
        "org&#x27;s default voice (engine Example TTS); callers cannot talk over the AVA "
        "(barge-in off)."
    ) in said
    assert "a request the AVA never heard, may be about the line, not the AVA" in said
    assert "voice, greeting and speech settings can differ" not in said


def test_without_the_line_s_speech_the_care_section_keeps_its_general_caution():
    said = voice_report_method.dialog(_evidence(), "Orders")

    assert "voice, greeting and speech settings can differ from your production" in said


def test_the_sheet_and_its_button_are_named_how_it_works():
    page = _render(_evidence())

    assert '<h2 id="method-title">How it works</h2>' in page
    assert "<span>How it works</span></button>" in page
    assert ">Method<" not in page


# --- the record ---------------------------------------------------------------------------------


def test_a_bar_is_kept_only_when_every_call_held_the_same_one():
    # Arrange: clarity's bar differs between the calls (a caller's emotional load raises it)
    attempts = [
        {"voice": {"clarity": {"threshold": 4}, "pacing": {"threshold": 3}}},
        {"voice": {"clarity": {"threshold": 4.5}, "unknown": {"threshold": 9}}},
        {"voice": {"pacing": {"threshold": "high"}}},
    ]

    # Act / Assert: no single clarity bar to draw a call against; pacing's is the one held
    assert voice_scores.bars(attempts) == {"pacing": 3}
    assert voice_scores.bars([]) == {}


def test_the_method_claims_recordings_and_ids_only_when_the_file_holds_them():
    bare = _evidence(scenarios=[{"id": "UAT-01", "conversations": []}])

    without = voice_report_method.dialog(bare, "Orders")
    held = voice_report_method.dialog(_evidence(), "Orders", recordings=True)

    assert "recordings are inside" not in without and "listed with its id" not in without
    assert "recordings are inside this file" in held and "listed with its id" in held


def test_without_the_script_the_method_shows_at_the_end_and_its_button_is_hidden():
    page = _render(_evidence())

    fallback = re.search(r"<noscript>(.*?)</noscript>", page).group(1)
    assert ".method-open,.seek{display:none}" in fallback and "#method{display:block" in fallback
    assert ".method-open[hidden]{display:none}" in page  # no dialog support: the script hides it
