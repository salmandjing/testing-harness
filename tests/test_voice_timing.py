"""A voice test's measured timing in its record (voice_timing through voice_results): each call's
timing, pass or fail, from the Genesys trunk recording when the scorecard has it, else from the live
timeline, always with its source and precision; the gap split when the latency decomposition gives
it; the round's medians across its calls; and one printed line. A call with no measured timing has
none: nothing becomes a zero. The round is made on disk by the fake of
fixtures/voice/voice_round_kit.py, its timing in the real files' shapes with made-up values; nothing
said on a call (SPOKEN) may reach the record."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json

import pytest
from voice_round_kit import LIVE, RECORDED, SPOKEN, TURNS, Round

from test_voice_results import _evidence, _round, _scenario
from testing_harness import voice_results, voice_timing

# Each call's own figures, as recorded (made-up values; RECORDED's shape).
FIGURES = {
    "UAT-01": (1600, 2200, 2200, 4300, 12000),
    "UAT-02": (2300, 2300, 2300, 4057, 8400),
    "UAT-03": (2100, 2100, 2500, 4600, 9100),
    "UAT-901": (1900, 2000, 2000, 3300, 10300),
}
KEYS = (
    "response_gap_p50_ms",
    "response_gap_p90_ms",
    "max_dead_air_ms",
    "first_agent_words_ms",
    "longest_agent_turn_ms",
)


def _recorded(figures) -> dict:
    return {**RECORDED, **dict(zip(KEYS, figures, strict=True))}


# --- each call ---------------------------------------------------------------------------------


def test_a_call_s_timing_is_the_recording_s_with_its_source_precision_and_gap_split(tmp_path):
    # Arrange
    script = Round(timing={"UAT-01": RECORDED}, split={"UAT-01": TURNS})
    plan, round_dir = _round(tmp_path, script)

    # Act
    evidence, _ = _evidence(plan, round_dir)

    # Assert: the split is the median of the call's reliable turns (the third is not reliable)
    assert _scenario(evidence, "UAT-01")["timing"] == [
        {
            "attempt": 1,
            "source": "genesys_recording",
            "precisionMs": 150,
            "responseGapMedianMs": 1700,
            "responseGapP90Ms": 2300,
            "firstWordsMs": 4400,
            "longestAvaTurnMs": 11800,
            "longestDeadAirMs": 2300,
            "gapSplit": {"thinkingMs": 526, "voiceStartMs": 810, "turns": 2},
        }
    ]
    assert SPOKEN not in json.dumps(evidence)


def test_a_call_the_recording_did_not_time_falls_back_to_the_live_timeline(tmp_path):
    script = Round(timing={"UAT-01": RECORDED}, live={"UAT-01": LIVE, "UAT-02": LIVE})
    plan, round_dir = _round(tmp_path, script)
    evidence, _ = _evidence(plan, round_dir)
    [recorded] = _scenario(evidence, "UAT-01")["timing"]
    [live] = _scenario(evidence, "UAT-02")["timing"]
    assert (recorded["source"], recorded["precisionMs"]) == ("genesys_recording", 150)
    assert recorded["responseGapMedianMs"] == 1700  # the recording's, not the live timeline's
    assert (live["source"], live["precisionMs"]) == ("live_timeline", 400)
    assert (live["responseGapMedianMs"], live["longestAvaTurnMs"]) == (4100, 11600)
    assert "gapSplit" not in live  # no decomposition file for this call


def test_a_call_with_no_measured_timing_has_none_and_a_missing_figure_is_left_out(tmp_path):
    # Arrange: one call measured with two figures missing, and calls measured not at all
    partial = {**RECORDED, "max_dead_air_ms": None}
    del partial["first_agent_words_ms"], partial["time_to_first_agent_speech_net_ms"]
    plan, round_dir = _round(tmp_path, Round(timing={"UAT-02": partial}))

    # Act
    evidence, _ = _evidence(plan, round_dir)

    # Assert
    assert _scenario(evidence, "UAT-01")["timing"] == []
    [call] = _scenario(evidence, "UAT-02")["timing"]
    assert "longestDeadAirMs" not in call and "firstWordsMs" not in call
    assert evidence["timing"]["calls"] == 1
    assert "firstWordsMs" not in evidence["timing"]


def test_a_call_not_judged_still_has_its_timing(tmp_path):
    # the timing is measured, not judged: a call the cap left unjudged keeps it
    script = Round(timing={"UAT-02": RECORDED})
    plan, round_dir = _round(tmp_path, script, ran=["UAT-01", "UAT-02"], judged=["UAT-01-A1"])
    evidence, _ = _evidence(plan, round_dir, unjudged=["UAT-02-A1"], dropped=["UAT-03"])
    second = _scenario(evidence, "UAT-02")
    assert second["status"] == "not judged"
    assert [t["responseGapMedianMs"] for t in second["timing"]] == [1700]


def test_each_attempt_s_timing_is_listed_in_attempt_order_with_its_attempt(tmp_path):
    first, third = (
        _recorded((1000, 1100, 1100, 4000, 9000)),
        _recorded((3000, 3100, 3100, 4000, 9000)),
    )
    script = Round(timing={"UAT-01-A1": first, "UAT-01-A3": third})
    plan, round_dir = _round(tmp_path, script, ran=["UAT-01"], attempts=3)
    evidence, _ = _evidence(plan, round_dir, dropped=["UAT-02"])
    timing = _scenario(evidence, "UAT-01")["timing"]
    assert [(t["attempt"], t["responseGapMedianMs"]) for t in timing] == [(1, 1000), (3, 3000)]


# --- the round ---------------------------------------------------------------------------------


def _four(tmp_path, live=None):
    """A round of five calls, four of them timed as FIGURES says."""
    timing = {sid: _recorded(figures) for sid, figures in FIGURES.items()}
    split = {"UAT-01": TURNS, "UAT-02": TURNS[1:]}
    plan, round_dir = _round(tmp_path, Round(timing=timing, split=split, live=live or {}))
    return _evidence(plan, round_dir)[0]


def test_the_round_s_timing_is_the_median_of_its_timed_calls(tmp_path):
    # Act
    evidence = _four(tmp_path)

    # Assert: an even count takes the mean of the middle two, rounded half up as scoring.js does
    # (first words: 4057 and 4300 give 4178.5, so 4179)
    assert evidence["timing"] == {
        "calls": 4,
        "source": "genesys_recording",
        "precisionMs": 150,
        "responseGapMedianMs": 2000,
        "responseGapP90Ms": 2150,
        "firstWordsMs": 4179,
        "longestAvaTurnMs": 9700,
        "longestDeadAirMs": 2250,
        "gapSplit": {"thinkingMs": 469, "voiceStartMs": 665, "calls": 2},
    }
    assert list(evidence).index("timing") == list(evidence).index("scenarios") + 1


def test_a_round_timed_from_two_sources_says_so_at_the_coarser_precision(tmp_path):
    evidence = _four(tmp_path, live={"UAT-902": LIVE})
    assert evidence["timing"]["calls"] == 5
    assert (evidence["timing"]["source"], evidence["timing"]["precisionMs"]) == ("mixed", 400)


def test_a_round_with_no_timed_call_has_no_timing(tmp_path):
    plan, round_dir = _round(tmp_path)
    evidence, _ = _evidence(plan, round_dir)
    assert "timing" not in evidence
    assert all(s["timing"] == [] for s in evidence["scenarios"])


# --- the printed line --------------------------------------------------------------------------


def test_the_round_s_timing_is_one_line_before_the_cost(tmp_path):
    # Arrange
    evidence = _four(tmp_path)

    # Act
    lines = voice_results.lines(evidence, "pass")

    # Assert: seconds to one decimal, half up (2250 ms is 2.3 s)
    timed = [line for line in lines if line.startswith("Timing")]
    assert timed == [
        "Timing (medians of 4 calls, from the recording, to about 150 ms): response gap 2.0 s "
        "(90th percentile 2.2 s), first words 4.2 s, longest AVA turn 9.7 s, longest dead air "
        "2.3 s; split of the gap, advisory: thinking with tools 0.5 s, voice start 0.7 s."
    ]
    assert lines.index(timed[0]) == len(lines) - 3  # then the cost and the report lines


@pytest.mark.parametrize(
    ("timing", "said"),
    [
        (
            {"calls": 1, "source": "live_timeline", "precisionMs": 400, "firstWordsMs": 4040},
            "Timing (1 call, from the live timeline, to about 400 ms): first words 4.0 s.",
        ),
        (
            {"calls": 3, "source": "mixed", "responseGapMedianMs": 1950},
            "Timing (medians of 3 calls, from mixed sources): response gap 2.0 s.",
        ),
        (
            {"calls": 2, "source": "unknown", "precisionMs": 500, "responseGapP90Ms": 900},
            "Timing (medians of 2 calls, from an unknown source, to about 500 ms): response gap "
            "90th percentile 0.9 s.",
        ),
    ],
    ids=["one call", "mixed, no precision", "unknown source, p90 alone"],
)
def test_the_timing_line_names_its_calls_source_and_precision(timing, said):
    assert voice_timing.line(timing) == said


@pytest.mark.parametrize("timing", [None, {}, {"calls": 2}, "x", {"calls": 2, "firstWordsMs": "4"}])
def test_no_timing_line_without_a_figure(timing):
    assert voice_timing.line(timing) is None


@pytest.mark.parametrize(
    ("ms", "said"), [(2250, "2.3"), (2249, "2.2"), (2095, "2.1"), (0, "0.0"), (10550, "10.6")]
)
def test_seconds_are_one_decimal_rounded_half_up(ms, said):
    assert voice_timing.seconds(ms) == said


@pytest.mark.parametrize(
    ("values", "middle"),
    [([3], 3), ([4, 1, 2], 2), ([2, 1], 2), ([4057, 4300], 4179), ([], None)],
)
def test_the_median_is_scoring_js_s(values, middle):
    assert voice_timing.median(values) == middle
