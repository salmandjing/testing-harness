"""A voice test's record (voice_results):
round files in, evidence out. Each scenario's status and findings come from the scorecard and the
judge files, each finding's words from the scenario file, never from what the judge quoted; money is
rounded to cents; the run passes only when every scenario passed and nothing was dropped, left
unjudged or stopped. The round is made on disk by the fake of fixtures/voice/voice_round_kit.py;
nothing said on a call (its SPOKEN sentence) may reach the evidence."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
from pathlib import Path

import pytest
from voice_kit import VOICE_IDS, _run_fake, _voice_project
from voice_round_kit import (
    GOOD_SCORES,
    NOT_EXERCISED,
    RECORDED,
    SPOKEN,
    TURNS,
    Round,
    conversation,
)

from testing_harness import voice_cost, voice_limits, voice_plan, voice_results
from testing_harness.voice_cli import MAIN

P = {
    "asOf": "2026-12-03",
    "callerModel": "gpt-live-1.1",
    "callerUsdPerMinute": 0.05,
    "defaults": {"callSeconds": 60, "judgeUsd": 0.094, "judgeExpectedUsd": 0.053},
    "callSecondsLimit": 180,
    "staleAfterDays": 60,
}
EVIDENCE_KEYS = [
    "summary",
    "toolsDown",
    "version",
    "round",
    "caller",
    "attempts",
    "calls",
    "scenarios",
    "scoreMeans",
    "experience",
    "critical",
    "scoreBars",
    "language",
    "direction",
    "cost",
    "dropped",
    "unjudged",
    # the kit's round has no Genesys record of its calls (voice_record): the judge decided
    # their tool, says and transfer checks
    "recordUnread",
    "report",
    "setEdited",
]
SCENARIO_KEYS = [
    "id",
    "golden",
    "title",
    "extra",
    "attempts",
    "passed",
    "status",
    "judgedOnly",
    "conversations",
    "findings",
    "judged",
    "audio",
    "timing",
    "scores",
    "judge",
    "judgedBy",
    "outcomes",
    "unverified",
    "heldBack",
    "experience",
]
# What each scenario gained on 2026-12-14 (the quote check, voice_quotes, and the customer
# experience signals, voice_experience): tested in tests/test_voice_results_quotes.py and
# tests/test_voice_results_experience.py.
QUOTE_KEYS = ("judge", "unverified", "heldBack", "experience")
COST_KEYS = [
    "estimateUsd",
    "capUsd",
    "actualUsd",
    "callSeconds",
    "judgeUsd",
    "pricesAsOf",
    "callSecondsLimit",
    "notCounted",
]
CLIP = "the interruption clip made once for UAT-902"


def _round(folder: Path, script=None, *, ran=None, judged=None, attempts=1, score=True):
    """The whole suite planned and on disk; a round of the scenarios in `ran` (all by default),
    its calls placed as `script` says, matched to conversations, the slots in `judged` (every
    placed one by default) judged, and scored. (the plan of the whole suite, the round folder)"""
    project = _voice_project(folder)
    workspace = folder / "voice"
    plan = voice_plan.planned(
        project, "orders", "test", workspace=workspace, only=None, attempts=attempts
    )
    voice_plan.write_suite(plan, "orders", workspace=workspace, max_call_seconds=180)
    fake = _run_fake(folder, script)
    slug = ("--slug", "orders")
    only = ",".join(ran or VOICE_IDS)
    planned = fake.run(MAIN, "round-plan", *slug, "--ava-version", "3.0", "--only", only,
                       "--attempts", str(attempts))  # fmt: skip
    rid = ("--round", planned["round"])
    fake.run(MAIN, "run-round", *slug, *rid)
    fake.run(MAIN, "gc-evidence", *slug, *rid)
    fake.run(MAIN, "gc-latency-enrich", *slug, *rid)
    round_dir = voice_plan.voice_dir(workspace, "orders") / "rounds" / planned["round"]
    placed = sorted(p.stem for p in (round_dir / "calls").glob("*.json"))
    slots = placed if judged is None else judged
    if slots:
        fake.run(MAIN, "round-judge", *slug, *rid, "--slots", ",".join(slots))
    if score:
        fake.run(MAIN, "score", *slug, *rid)
    return plan, round_dir


def _evidence(
    plan,
    round_dir,
    *,
    cap=3.0,
    unjudged=(),
    dropped=(),
    reason=None,
    report="voice/report.html",
    recordings=None,
    audio=None,
    why=None,
):
    estimate = voice_cost.estimate(list(plan.calls), [], P)
    return voice_results.evidence(
        round_dir,
        plan,
        estimate=estimate,
        cap_usd=cap,
        prices=P,
        unjudged=list(unjudged),
        dropped=list(dropped),
        report=report,
        reason=reason,
        recordings=recordings,
        audio=audio,
        why=why,
    )


def _scenario(evidence: dict, voice_id: str) -> dict:
    return next(s for s in evidence["scenarios"] if s["id"] == voice_id)


def _text(round_dir: Path, voice_id: str, assertion: str) -> str:
    """An assertion's words as the scenario file on disk holds them."""
    path = round_dir.parents[1] / "uats" / f"{voice_id}.json"
    return next(
        a["text"] for a in json.loads(path.read_text())["assertions"] if a["id"] == assertion
    )


# --- the shape ----------------------------------------------------------------------------------


def test_the_evidence_holds_the_records_keys_in_order(tmp_path):
    # Arrange
    plan, round_dir = _round(tmp_path)

    # Act
    evidence, passed = _evidence(plan, round_dir)

    # Assert: five calls of 60 s (0.25 USD) and five judged at 0.094 (0.47 USD).
    assert passed is True
    assert list(evidence) == EVIDENCE_KEYS
    assert evidence["summary"] == "5 of 5 calls passed; 0.72 USD of a 3.00 USD cap"
    assert (evidence["version"], evidence["caller"], evidence["attempts"]) == (
        "3.0",
        "gpt-live-1.1",
        1,
    )
    assert evidence["calls"] == {"planned": 5, "placed": 5, "judged": 5, "passed": 5}
    assert list(evidence["cost"]) == COST_KEYS
    assert evidence["cost"] == {
        "estimateUsd": 0.52,
        "capUsd": 3.0,
        "actualUsd": 0.72,
        "callSeconds": 300,
        "judgeUsd": 0.47,
        "pricesAsOf": "2026-12-03",
        "callSecondsLimit": 180,
        "notCounted": [CLIP],
    }
    assert (evidence["dropped"], evidence["unjudged"]) == ([], [])
    assert (evidence["report"], evidence["setEdited"]) == ("voice/report.html", False)
    assert "reason" not in evidence


def test_each_scenario_names_its_golden_scenario_status_and_conversations(tmp_path):
    plan, round_dir = _round(tmp_path)
    evidence, _ = _evidence(plan, round_dir)
    assert [s["id"] for s in evidence["scenarios"]] == list(VOICE_IDS)
    first = evidence["scenarios"][0]
    assert list(first) == SCENARIO_KEYS
    assert {k: v for k, v in first.items() if k not in QUOTE_KEYS} == {
        "id": "UAT-01",
        "golden": "s-visit-time",
        "title": "Golden scenario s-visit-time",
        "extra": False,
        "attempts": 1,
        "passed": 1,
        "status": "pass",
        "judgedOnly": False,
        "conversations": [conversation("UAT-01-A1")],
        "findings": [],
        "judged": [],
        "audio": [],
        "timing": [],  # this round measured none
        "scores": [{"attempt": 1, **GOOD_SCORES}],
        # which model judged the call, and whether the second judge did (no second look here)
        "judgedBy": [{"attempt": 1, "model": "gpt-realtime-2.1", "secondLook": False, "why": []}],
        # each call's result and the assertions it failed
        "outcomes": [{"attempt": 1, "result": "pass", "failed": []}],
    }
    extra = _scenario(evidence, "UAT-902")
    assert (extra["golden"], extra["extra"], extra["title"]) == (
        "s-visit-time",
        True,
        "Caller interrupts the answer",
    )


def test_call_costs_are_each_calls_seconds_and_judge_cost(tmp_path):
    script = Round(seconds={"UAT-01": 95}, judge_usd={"UAT-01": 0.127})
    _, round_dir = _round(tmp_path, script, ran=["UAT-01", "UAT-02"], judged=["UAT-01-A1"])
    assert voice_results.call_costs(round_dir) == [
        voice_cost.PastCall("UAT-01", 95, 0.127),
        voice_cost.PastCall("UAT-02", 60, None),
    ]


# --- findings -----------------------------------------------------------------------------------


def test_a_failed_assertion_is_a_finding_in_the_scenario_files_words(tmp_path):
    # Arrange
    script = Round(verdicts={"UAT-01-A1": {"A2": "fail"}})
    plan, round_dir = _round(tmp_path, script)

    # Act
    evidence, passed = _evidence(plan, round_dir)

    # Assert
    first = _scenario(evidence, "UAT-01")
    words = _text(round_dir, "UAT-01", "A2")
    assert first["status"] == "fail" and first["passed"] == 0
    assert first["findings"] == [f"A2 must: {words} (conversation {conversation('UAT-01-A1')})"]
    assert passed is False
    assert evidence["summary"].startswith("4 of 5 calls passed; ")


def test_a_voice_score_below_its_bar_is_a_judged_finding_kept_apart_from_the_checked_ones(
    tmp_path,
):
    plan, round_dir = _round(tmp_path, Round(scores={"UAT-02": {"listening": 3}}))
    evidence, _ = _evidence(plan, round_dir)
    second = _scenario(evidence, "UAT-02")
    assert second["judged"] == [f"Listening 3 < 4 (conversation {conversation('UAT-02-A1')})"]
    assert second["findings"] == []


def test_nothing_said_on_a_call_reaches_the_evidence(tmp_path):
    # Arrange: findings of every kind, so the judge's words had every chance to leak.
    script = Round(
        verdicts={"UAT-01": {"A1": "fail", "A2": "not_exercised"}},
        scores={"UAT-02": {"turn_taking": 2}},
        gates={"UAT-902": {"barge_in_stop_required": dict(NOT_EXERCISED)}},
    )
    plan, round_dir = _round(tmp_path, script)
    assert SPOKEN in (round_dir / "judge" / "UAT-01-A1.json").read_text()

    # Act
    evidence, _ = _evidence(plan, round_dir)

    # Assert
    shown = json.dumps(evidence)
    assert SPOKEN not in shown
    assert SPOKEN not in "\n".join(voice_results.lines(evidence, "fail"))


@pytest.mark.parametrize(
    ("voice_id", "gate", "what"),
    [
        ("UAT-902", "barge_in_stop_required", "interruption"),
        ("UAT-901", "reprompt_latency_ms", "silence"),
    ],
)
def test_an_extra_whose_event_did_not_happen_is_incomplete_with_a_finding(
    tmp_path, voice_id, gate, what
):
    # Arrange: the scorecard passes the call, since a gate not exercised fails nothing.
    plan, round_dir = _round(tmp_path, Round(gates={voice_id: {gate: dict(NOT_EXERCISED)}}))
    card = json.loads((round_dir / "scorecard.json").read_text())
    assert next(u for u in card["uats"] if u["uat_id"] == voice_id)["status"] == "pass"

    # Act
    evidence, passed = _evidence(plan, round_dir)

    # Assert
    extra = _scenario(evidence, voice_id)
    assert extra["status"] == "incomplete" and extra["passed"] == 0
    assert extra["findings"] == [
        f"not exercised: the {what} did not happen on this call "
        f"(conversation {conversation(voice_id + '-A1')})"
    ]
    assert passed is False


def test_a_failing_metric_gate_is_a_finding_and_a_word_in_a_figure_is_never_shown(tmp_path):
    # Arrange: a gate over its limit, and one whose figures a foreign bundle wrote as words.
    over = {"value": 41000, "limit": 30000, "pass": False, "gate": True}
    worded = {"value": SPOKEN, "limit": "all", "pass": False, "gate": True}
    gates = {"UAT-03": {"longest_agent_turn_ms": over, "agent_overlaps_max": worded}}
    plan, round_dir = _round(tmp_path, Round(gates=gates))

    # Act
    evidence, _ = _evidence(plan, round_dir)

    # Assert
    third = _scenario(evidence, "UAT-03")
    where = f"(conversation {conversation('UAT-03-A1')})"
    assert third["status"] == "fail"
    assert third["findings"] == [
        f"Longest agent turn: 41000 ms (limit 30000 ms) {where}",
        f"Agent talked over caller: ? (not shown) (all must) {where}",
    ]
    assert SPOKEN not in json.dumps(evidence)


# The live run's two failing gates (2026-12-03), in the bundled code's own words
# (metrics.js:569 and :581): what the round's scorecard.json held.
NO_REPROMPT = {"value": "no re-prompt", "limit": 15000, "pass": False, "gate": True}
NONE_STOPPED = {"value": "0/1 stopped", "limit": "all", "pass": False, "gate": True}


@pytest.mark.parametrize(
    ("voice_id", "gate", "result", "shown"),
    [
        (
            "UAT-901",
            "reprompt_latency_ms",
            NO_REPROMPT,
            "Re-prompt after caller silence: no re-prompt (limit 15000 ms)",
        ),
        (
            "UAT-901",
            "reprompt_latency_ms",
            {**NO_REPROMPT, "value": 21500},
            "Re-prompt after caller silence: 21500 ms (limit 15000 ms)",
        ),
        (
            "UAT-902",
            "barge_in_stop_required",
            NONE_STOPPED,
            "Agent stopped when interrupted: 0 of 1 (all must)",
        ),
        (
            "UAT-902",
            "barge_in_stop_required",
            {**NONE_STOPPED, "value": "2/3 stopped"},
            "Agent stopped when interrupted: 2 of 3 (all must)",
        ),
        (
            "UAT-03",
            "agent_overlaps_max",
            {"value": 3, "limit": 1, "pass": False, "gate": True},
            "Agent talked over caller: 3 (limit 1)",
        ),
    ],
)
def test_a_failing_gate_reads_its_measured_value_in_the_bundled_codes_words(
    tmp_path, voice_id, gate, result, shown
):
    # Arrange
    plan, round_dir = _round(tmp_path, Round(gates={voice_id: {gate: result}}))

    # Act
    evidence, passed = _evidence(plan, round_dir)

    # Assert
    found = _scenario(evidence, voice_id)
    assert found["findings"] == [f"{shown} (conversation {conversation(voice_id + '-A1')})"]
    assert passed is False
    assert "?" not in json.dumps(found)


REPROMPT = "Re-prompt after caller silence"


@pytest.mark.parametrize(
    "word",
    [
        "not required",  # metrics.js:570
        "not exercised",  # metrics.js:570, :595
        "no re-prompt",  # metrics.js:581
        "platform re-prompt (timeout unknown)",  # metrics.js:581
        "not exercised (silence shorter than gate)",  # metrics.js:589
    ],
)
def test_every_word_the_bundled_gates_write_is_shown_as_it_is(word):
    shown = voice_limits.finding("reprompt_latency_ms", {"value": word, "limit": "off"})
    assert shown == f"{REPROMPT}: {word} (limit off)"


@pytest.mark.parametrize(
    ("value", "limit", "shown"),
    [
        (SPOKEN, 15000, "? (not shown) (limit 15000 ms)"),
        ("no re-prompt " + SPOKEN, 15000, "? (not shown) (limit 15000 ms)"),
        ("1/2 stopped " + SPOKEN, "all", "? (not shown) (all must)"),
        ("no re-prompt", SPOKEN, "no re-prompt (limit ? (not shown))"),
        ("no re-prompt", True, "no re-prompt (limit ? (not shown))"),
    ],
)
def test_a_gate_figure_outside_the_bundled_vocabulary_is_never_shown(tmp_path, value, limit, shown):
    # Arrange: words where the bundled code writes only its own fixed strings or numbers.
    result = {"value": value, "limit": limit, "pass": False, "gate": True}
    plan, round_dir = _round(tmp_path, Round(gates={"UAT-901": {"reprompt_latency_ms": result}}))

    # Act
    evidence, _ = _evidence(plan, round_dir)

    # Assert
    [finding] = _scenario(evidence, "UAT-901")["findings"]
    assert finding == f"{REPROMPT}: {shown} (conversation {conversation('UAT-901-A1')})"
    assert SPOKEN not in json.dumps(evidence)
    assert SPOKEN not in "\n".join(voice_results.lines(evidence, "fail"))


def test_a_normal_scenarios_unexercised_gates_are_not_findings(tmp_path):
    # Every scenario's barge-in and silence gates read "not exercised" when nobody interrupted.
    plan, round_dir = _round(tmp_path)
    evidence, _ = _evidence(plan, round_dir)
    assert all(s["findings"] == [] for s in evidence["scenarios"])


# --- statuses and the pass rule ---------------------------------------------------------------


def test_dropped_and_unjudged_scenarios_get_their_statuses(tmp_path):
    # Arrange: two scenarios dialled, one of their calls judged before the cap stopped judging.
    plan, round_dir = _round(tmp_path, ran=["UAT-01", "UAT-02"], judged=["UAT-01-A1"])

    # Act
    evidence, passed = _evidence(
        plan,
        round_dir,
        unjudged=["UAT-02-A1"],
        dropped=["UAT-03", "UAT-901", "UAT-902"],
        reason="judging stopped at the cap",
    )

    # Assert
    statuses = {s["id"]: s["status"] for s in evidence["scenarios"]}
    assert statuses == {
        "UAT-01": "pass",
        "UAT-02": "not judged",
        "UAT-03": "not run",
        "UAT-901": "not run",
        "UAT-902": "not run",
    }
    assert evidence["calls"] == {"planned": 5, "placed": 2, "judged": 1, "passed": 1}
    assert evidence["summary"].startswith("1 of 2 calls passed, 3 scenarios dropped for the cap; ")
    assert evidence["reason"] == "judging stopped at the cap"
    assert list(evidence)[-1] == "reason"
    assert passed is False


def test_a_kept_scenario_with_no_call_placed_is_not_run(tmp_path):
    plan, round_dir = _round(tmp_path, Round(placed=["UAT-01-A1"]), ran=["UAT-01", "UAT-02"])
    reason = "not every planned call was placed (run-round ended with all_slots_done)"
    evidence, _ = _evidence(plan, round_dir, reason=reason)
    assert evidence["summary"].startswith("1 of 1 call passed; ")  # one call, singular
    assert _scenario(evidence, "UAT-02")["status"] == "not run"
    assert _scenario(evidence, "UAT-02")["conversations"] == []


def test_every_scenario_passing_with_nothing_held_back_passes(tmp_path):
    plan, round_dir = _round(tmp_path)
    assert _evidence(plan, round_dir)[1] is True


@pytest.mark.parametrize(
    "held_back",
    [
        {"dropped": ["UAT-902"]},
        {"unjudged": ["UAT-03-A1"]},
        {"reason": "report failed: no space left"},
    ],
)
def test_anything_dropped_unjudged_or_stopped_fails_the_run(tmp_path, held_back):
    plan, round_dir = _round(tmp_path)
    assert _evidence(plan, round_dir, **held_back)[1] is False


@pytest.mark.parametrize(
    "script",
    [
        Round(verdicts={"UAT-03": {"A1": "fail"}}),
        Round(verdicts={"UAT-01": {"A1": "not_exercised"}}),
    ],
)
def test_one_scenario_failing_or_incomplete_fails_the_run(tmp_path, script):
    plan, round_dir = _round(tmp_path, script)
    evidence, passed = _evidence(plan, round_dir)
    assert passed is False
    assert {s["status"] for s in evidence["scenarios"]} - {"pass"} <= {"fail", "incomplete"}


def test_with_no_scorecard_a_judged_scenario_is_incomplete(tmp_path):
    plan, round_dir = _round(tmp_path, score=False)
    evidence, passed = _evidence(plan, round_dir, reason="score failed: boom")
    assert {s["status"] for s in evidence["scenarios"]} == {"incomplete"}
    assert passed is False


# --- money --------------------------------------------------------------------------------------


def test_money_in_the_record_is_rounded_to_cents(tmp_path):
    # Arrange: judge costs and a cap with more than two decimals.
    script = Round(seconds={"UAT-01": 61}, judge_usd={"UAT-01": 0.09371, "UAT-02": 0.10049})
    plan, round_dir = _round(tmp_path, script, ran=["UAT-01", "UAT-02"])

    # Act
    evidence, _ = _evidence(plan, round_dir, cap=2.999, dropped=["UAT-03", "UAT-901", "UAT-902"])

    # Assert
    cost = evidence["cost"]
    for key in ("estimateUsd", "capUsd", "actualUsd", "judgeUsd"):
        assert cost[key] == round(cost[key], 2)
    assert cost["capUsd"] == 3.0
    assert cost["judgeUsd"] == 0.19
    assert cost["callSeconds"] == 121
    assert cost["actualUsd"] == 0.30  # 0.2950 up to the cent
    assert "notCounted" not in cost  # no interrupting caller in this round


def test_the_actual_spend_is_rounded_up_so_an_overrun_never_looks_like_a_fit(tmp_path):
    # Five calls of 60 s (0.25 USD) judged at 0.09426 (0.4713 USD): 0.7213 USD in all.
    plan, round_dir = _round(tmp_path, Round(judge_usd=dict.fromkeys(VOICE_IDS, 0.09426)))
    evidence, _ = _evidence(plan, round_dir, cap=0.72)
    assert evidence["cost"]["actualUsd"] == 0.73
    assert evidence["summary"] == "5 of 5 calls passed; 0.73 USD of a 0.72 USD cap"


def test_calls_with_no_recorded_length_are_counted_at_the_limit(tmp_path):
    # Arrange: a call file whose usage is null, and a call the runner log shows started that left
    # no call file (the runner was killed mid-call).
    script = Round(no_usage=["UAT-02-A1"], placed=["UAT-01-A1", "UAT-02-A1"], started=["UAT-03-A1"])
    plan, round_dir = _round(tmp_path, script, ran=["UAT-01", "UAT-02", "UAT-03"])

    # Act
    evidence, _ = _evidence(plan, round_dir, dropped=["UAT-901", "UAT-902"])

    # Assert: 60 s recorded (0.05), two calls at the 180 s limit (0.30), and both placed calls
    # judged at 0.094, the one with no recorded length included: 0.538 USD.
    assert voice_results.assumed(round_dir) == ["UAT-02-A1", "UAT-03-A1"]
    cost = evidence["cost"]
    assert cost["assumedCalls"] == 2 and cost["callSeconds"] == 60
    assert cost["judgeUsd"] == 0.19 and cost["actualUsd"] == 0.54
    lines = voice_results.lines(evidence, "fail")
    assert "  2 calls with no recorded length counted at the 180 s limit" in lines


def test_the_interruption_clip_is_named_as_not_counted(tmp_path):
    plan, round_dir = _round(tmp_path)
    evidence, _ = _evidence(plan, round_dir)
    assert evidence["cost"]["notCounted"] == [CLIP]
    assert voice_results.lines(evidence, "pass")[-2].endswith(f"; not counted: {CLIP})")


# --- the printed lines --------------------------------------------------------------------------


def test_the_lines_give_the_result_each_scenario_the_cost_and_the_report(tmp_path):
    # Arrange
    script = Round(verdicts={"UAT-02-A1": {"A1": "fail"}})
    plan, round_dir = _round(tmp_path, script)
    evidence, _ = _evidence(plan, round_dir)

    # Act
    lines = voice_results.lines(evidence, "fail")

    # Assert
    assert lines[0] == "Voice test fail: 4 of 5 calls passed; 0.72 USD of a 3.00 USD cap"
    assert "  UAT-01 (s-visit-time): pass, 1 of 1 passed" in lines
    assert "  UAT-902 (s-visit-time), voice-only extra: pass, 1 of 1 passed" in lines
    at = lines.index("  UAT-02 (s-move-escalates): fail, 0 of 1 passed")
    words = _text(round_dir, "UAT-02", "A1")
    assert lines[at + 1] == f"    A1 must: {words} (conversation {conversation('UAT-02-A1')})"
    assert lines[-2] == (
        "Estimate 0.52 USD, cap 3.00 USD, actual 0.72 USD (300 s of calls, 0.47 USD judging; "
        f"prices as of 2026-12-03; not counted: {CLIP})"
    )
    assert lines[-1] == "Report: voice/report.html"


def test_the_lines_say_once_that_how_a_call_sounded_is_about_the_test_line(tmp_path):
    # Arrange: a round with its calls placed, and the same with no scenario run
    plan, round_dir = _round(tmp_path, Round(verdicts={"UAT-02-A1": {"A1": "fail"}}))
    evidence, _ = _evidence(plan, round_dir)
    unrun = [{**s, "status": "not run"} for s in evidence["scenarios"]]

    # Act
    lines = voice_results.lines(evidence, "fail")

    # Assert: one line, after the scenarios and before the cost, never indented as a run's note
    assert lines.count(voice_results.TEST_LINE) == 1
    last = max(i for i, line in enumerate(lines) if line.startswith("  UAT-"))
    cost = next(i for i, line in enumerate(lines) if line.startswith("Estimate "))
    assert last < lines.index(voice_results.TEST_LINE) < cost
    unrun_lines = voice_results.lines({**evidence, "scenarios": unrun}, "fail")
    assert voice_results.TEST_LINE not in unrun_lines


def test_the_recordings_folder_is_named_from_the_project_folder_with_its_calls(tmp_path):
    # Arrange: a round whose runner saved each call's recording.
    plan, round_dir = _round(tmp_path, Round(recorded=True), ran=["UAT-01", "UAT-02"])

    # Act
    found = voice_results.recordings(round_dir, tmp_path)
    evidence, _ = _evidence(plan, round_dir, recordings=found[0], dropped=["UAT-03"])
    lines = voice_results.lines(evidence, "fail", recorded=found[1])

    # Assert: after the report in the evidence, and its own line after the report's.
    path = "voice/.ava-lifecycle/orders/voice-uat/rounds/R01/recordings"
    assert found == (path, 2)
    assert evidence["recordings"] == path
    assert list(evidence).index("recordings") == list(evidence).index("report") + 1
    assert lines[-2] == "Report: voice/report.html"
    assert lines[-1] == (
        f"Recordings: {path} (2 calls, wav; kept on this machine, not deleted by voice-cleanup)"
    )


@pytest.mark.parametrize("held", ["no folder", "an empty folder", "only a folder in it"])
def test_a_round_with_no_recording_names_none(tmp_path, held):
    plan, round_dir = _round(tmp_path)
    if held != "no folder":
        (round_dir / "recordings").mkdir()
    if held == "only a folder in it":
        (round_dir / "recordings" / "parts").mkdir()
    assert voice_results.recordings(round_dir, tmp_path) is None
    evidence, _ = _evidence(plan, round_dir)
    assert "recordings" not in evidence
    assert not any(line.startswith("Recordings") for line in voice_results.lines(evidence, "pass"))


def test_the_lines_name_why_a_run_stopped_and_what_was_held_back(tmp_path):
    plan, round_dir = _round(tmp_path, ran=["UAT-01", "UAT-02"], judged=["UAT-01-A1"])
    evidence, _ = _evidence(
        plan,
        round_dir,
        unjudged=["UAT-02-A1"],
        dropped=["UAT-03", "UAT-901", "UAT-902"],
        reason="judging stopped at the cap",
        report=None,
        why={"UAT-02-A1": "judging stopped at the cap"},
    )
    lines = voice_results.lines(evidence, "fail")
    assert lines[1] == "  stopped early: judging stopped at the cap"
    assert "  UAT-03 (s-visit-fee): not run" in lines
    assert "  UAT-02 (s-move-escalates): not judged, 0 of 1 passed" in lines
    assert "  dropped for the cap: UAT-03, UAT-901, UAT-902" in lines
    assert (
        "  1 of 2 calls judged; not judged in round R01: UAT-02-A1 (judging stopped at the cap)"
        in lines
    )
    assert lines[-1] == "No report was written."


def test_each_unjudged_call_is_recorded_with_why_and_a_why_for_no_such_call_is_left_out(tmp_path):
    # Arrange: two calls placed, one judged; the why of a call that is not unjudged, and one in
    # the bundled code's own words, are never recorded.
    plan, round_dir = _round(tmp_path, ran=["UAT-01", "UAT-02"], judged=["UAT-01-A1"])
    why = {"UAT-01-A1": "judge_timeout", "UAT-02-A1": "judge_no_audio_available", "x": "y"}

    # Act
    evidence, passed = _evidence(plan, round_dir, unjudged=["UAT-02-A1"], why=why)

    # Assert: the record keeps the scenario its judged call passed, and names the other
    assert not passed and "reason" not in evidence
    assert evidence["unjudgedWhy"] == {"UAT-02-A1": "judge_no_audio_available"}
    assert list(evidence).index("unjudgedWhy") == list(evidence).index("unjudged") + 1
    statuses = [s["status"] for s in evidence["scenarios"][:2]]
    assert statuses == ["pass", "not judged"]
    lines = voice_results.lines(evidence, "fail")
    assert (
        "  1 of 2 calls judged; not judged in round R01: UAT-02-A1 (judge_no_audio_available)"
        in lines
    )


def test_a_record_with_no_why_names_its_unjudged_calls_bare(tmp_path):
    plan, round_dir = _round(tmp_path, ran=["UAT-01", "UAT-02"], judged=["UAT-01-A1"])
    evidence, _ = _evidence(plan, round_dir, unjudged=["UAT-02-A1"])
    assert "unjudgedWhy" not in evidence
    assert "  1 of 2 calls judged; not judged in round R01: UAT-02-A1" in voice_results.lines(
        evidence, "fail"
    )


def test_malformed_round_files_never_stop_the_record(tmp_path):
    # Arrange: what a broken or foreign bundled version could leave; money was spent by now, so
    # the evidence must still be written.
    plan, round_dir = _round(tmp_path, ran=["UAT-01", "UAT-02"])
    card = {
        "attempts": [{"slot_id": ["UAT-01-A1"], "status": "pass"}, "x"],
        "uats": [{"uat_id": {"id": "UAT-01"}, "status": "pass"}, {"uat_id": "UAT-02",
                 "status": "pass", "required_round": "two"}],
    }  # fmt: skip
    (round_dir / "scorecard.json").write_text(json.dumps(card))
    judge = {"assertions": [{"id": ["A1"], "verdict": "fail"}, "x"], "judge_cost_usd": "lots"}
    (round_dir / "judge" / "UAT-01-A1.json").write_text(json.dumps(judge))
    (round_dir / "calls" / "UAT-02-A1.json").write_text('{"usage": {"live_seconds": "long"}}')

    # Act
    evidence, passed = _evidence(plan, round_dir, dropped=["UAT-03", "UAT-901", "UAT-902"])

    # Assert
    assert passed is False
    # A scenario the scorecard passes with no passing call on file is not taken as passed.
    assert [s["status"] for s in evidence["scenarios"][:2]] == ["incomplete", "incomplete"]
    assert evidence["cost"]["callSeconds"] == 60  # the call that says how long it ran
    assert SPOKEN not in json.dumps(evidence)


def test_malformed_timing_and_scores_never_stop_the_record_nor_become_figures(tmp_path):
    # Arrange: every timing and score field a broken or foreign bundled version could garble.
    script = Round(timing={"UAT-01": RECORDED}, split={"UAT-01": TURNS})
    plan, round_dir = _round(tmp_path, script, ran=["UAT-01", "UAT-02"])
    card = json.loads((round_dir / "scorecard.json").read_text())
    garbled = {
        "timing_source": ["genesys_recording"],
        "timing_precision_estimate_ms": "about 150",
        "response_gap_p50_ms": "1700",
        "response_gap_p90_ms": -5,
        "max_dead_air_ms": True,
        "first_agent_words_ms": float("nan"),
        "longest_agent_turn_ms": float("inf"),
    }
    card["attempts"][0] |= {"metrics_computed": garbled, "voice": {"clarity": {"score": "4"}}}
    card["attempts"][1] |= {"metrics_computed": "x", "voice": ["x"], "reasons": "x"}
    (round_dir / "scorecard.json").write_text(json.dumps(card))
    split = round_dir / "genesys" / "UAT-01-A1.latency-decomposition.json"
    split.write_text(json.dumps({"per_turn": ["x", {"ava_thinking_ms": "slow"}, None]}))
    judge = {"scores": {"clarity": "4", "listening": None, "pacing": -1, "brevity": True}}
    (round_dir / "judge" / "UAT-01-A1.json").write_text(json.dumps(judge))
    (round_dir / "judge" / "UAT-02-A1.json").write_text('{"scores": "x"}')
    (round_dir / "calls" / "UAT-02-A1.json").write_text('{"metrics": ["x"], "usage": null}')

    # Act
    evidence, passed = _evidence(plan, round_dir, dropped=["UAT-03", "UAT-901", "UAT-902"])

    # Assert: nothing it could not read became a figure, and nothing a zero
    assert passed is False
    first, second = evidence["scenarios"][:2]
    assert first["timing"] == [] and second["timing"] == []
    assert first["scores"] == [] and second["scores"] == []
    assert "timing" not in evidence and "scoreMeans" not in evidence
    assert second["judgedOnly"] is False
    assert SPOKEN not in json.dumps(evidence)
    assert not any(line.startswith("Timing") for line in voice_results.lines(evidence, "fail"))
