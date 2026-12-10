"""What voice tests have cost so far (voice_spent): from a project's Voice test records, the
spend in all and in the current calendar month, with the runs and the calls placed. Every figure
is each run's own, at list prices, never the bill; a run with no usable figure is counted and
named, never taken as zero. Every record here is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ast
from datetime import date

import pytest
from voice_kit import OTHER_ORG_ID, _cleaned, _project, _set_up

from testing_harness import voice_lines, voice_spent
from testing_harness.project import Org, Person, Project
from testing_harness.voice_ids import VOICE_TEST_STAGE

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "testing_harness"
NOW = date(2026, 12, 4)
DECEMBER = "2026-12-02T12:00:00Z"
NOVEMBER = "2026-11-18T12:00:00Z"
BILL = "Computed at list prices, not the bill."
HEAD = "Spent on voice tests in this project so far"
NO_FIGURE = object()  # a run whose record holds no cost at all


def _voice_run(
    project: Project,
    usd: object = 0.73,
    *,
    placed: object = 6,
    who: str | None = "Sam",
    at: str = DECEMBER,
    ava: str = "orders",
    org: str = "test",
) -> Project:
    """`project` with one more Voice test record, as voice-test appends one: its counts and its
    cost (`usd` its actualUsd, NO_FIGURE for a record with no cost)."""
    cost = {"estimateUsd": 0.86, "capUsd": 1.80}
    if usd is not NO_FIGURE:
        cost["actualUsd"] = usd
    evidence = {
        "summary": "invented",
        "calls": {"planned": placed, "placed": placed, "judged": placed, "passed": 0},
        "cost": cost,
    }
    after, _ = project.append(
        ava=ava,
        org=org,
        stage=VOICE_TEST_STAGE,
        passed=False,
        evidence=evidence,
        at=at,
        actor=Person(name=who, role="tester") if who is not None else None,
        tools={"testing-harness": "test"},
    )
    return after


def _spent(project: Project) -> voice_spent.Spent:
    return voice_spent.spent(voice_spent.runs(project), NOW)


# --- the totals ---------------------------------------------------------------------------------


def test_only_voice_test_records_count_with_their_cost_runs_and_calls_placed():
    # Arrange: the lane's own runs, a setup and a cleanup cost nothing and are not counted.
    project = _set_up(_project())
    project = _voice_run(project, 0.73, placed=6)
    project = _voice_run(project, 1.70, placed=16)
    project = _cleaned(project)

    # Act
    spent = _spent(project)

    # Assert
    assert spent.so_far == voice_spent.Tally(usd=pytest.approx(2.43), runs=2, calls=22)
    assert spent.so_far.unpriced == 0


def test_this_month_is_the_calendar_month_of_now():
    project = _voice_run(_project(), 1.70, placed=16, at=NOVEMBER)
    project = _voice_run(project, 0.73, placed=6, at=DECEMBER)

    spent = _spent(project)

    assert spent.month == "2026-12"
    assert (spent.this_month.usd, spent.this_month.runs, spent.this_month.calls) == (0.73, 1, 6)
    assert spent.so_far.runs == 2
    assert voice_spent.spent(voice_spent.runs(project), date(2026, 11, 30)).this_month.usd == 1.70


@pytest.mark.parametrize(
    "unusable",
    [NO_FIGURE, None, "0.73", True, -0.5, float("nan"), float("inf"), 1e308],
    ids=["no figure", "null", "text", "a bool", "below zero", "nan", "infinite", "absurd"],
)
def test_a_run_with_no_usable_cost_is_counted_and_named_never_taken_as_zero(unusable):
    project = _voice_run(_voice_run(_project(), 0.73), unusable, placed=4)

    spent = _spent(project)

    assert (spent.so_far.runs, spent.so_far.calls, spent.so_far.unpriced) == (2, 10, 1)
    assert spent.so_far.usd == 0.73
    assert "1 run with no recorded cost" in voice_spent.project_line(
        project, NOW, ava="orders", org="test"
    )


def test_a_run_with_no_actor_is_one_by_unknown():
    project = _voice_run(_voice_run(_project(), 0.25, who="Ada"), 0.10, who=None)

    assert [run.who for run in voice_spent.runs(project)] == ["Ada", voice_spent.UNKNOWN]


def test_nothing_is_rounded_inside_and_the_sentence_rounds_to_cents():
    project = _voice_run(_voice_run(_voice_run(_project(), 0.333), 0.333), 0.333)

    spent = _spent(project)

    assert spent.so_far.usd == pytest.approx(0.999, abs=1e-12)
    assert ": 1.00 USD in 3 runs (18 calls); 1.00 USD this month." in voice_spent.project_line(
        project, NOW, ava="orders", org="test"
    )


# --- the project's line -------------------------------------------------------------------------


def test_the_project_line_says_the_spend_so_far_and_this_month_at_list_prices():
    project = _voice_run(_project(), 1.70, placed=16, at=NOVEMBER)
    project = _voice_run(project, 0.73, placed=6)

    said = voice_spent.project_line(project, NOW, ava="orders", org="test")

    assert said == f"{HEAD}: 2.43 USD in 2 runs (22 calls); 0.73 USD this month. {BILL}"


def test_with_no_voice_test_yet_the_line_says_so_in_a_few_words():
    project = _cleaned(_set_up(_project()))

    assert (
        voice_spent.project_line(project, NOW, ava="orders", org="test") == f"{HEAD}: nothing yet."
    )


def test_with_none_this_month_the_line_says_none():
    project = _voice_run(_project(), 0.73, at=NOVEMBER)

    said = voice_spent.project_line(project, NOW, ava="orders", org="test")

    assert said == f"{HEAD}: 0.73 USD in 1 run (6 calls); none this month. {BILL}"


def test_runs_with_no_recorded_cost_alone_are_named_and_never_read_as_zero():
    project = _voice_run(_voice_run(_project(), NO_FIGURE, placed=6), None, placed=2, at=NOVEMBER)

    said = voice_spent.project_line(project, NOW, ava="orders", org="test")

    assert said == (
        f"{HEAD}: 2 runs (8 calls) with no recorded cost; 1 run with no recorded cost this month. "
        f"{BILL}"
    )
    assert "0.00" not in said


def test_the_line_says_it_covers_every_ava_and_org_when_more_than_this_one_could_count():
    one = _voice_run(_project(), 0.73)
    two_avas = _voice_run(_project(avas=("orders", "returns")), 0.73)
    second_org = _project().with_org("other", Org(purpose="test", org_id=OTHER_ORG_ID))
    other_org = _voice_run(second_org, 0.73, org="other")

    plain, *scoped = (
        voice_spent.project_line(m, NOW, ava="orders", org="test")
        for m in (one, two_avas, other_org)
    )

    assert plain.startswith(f"{HEAD}: ")
    for said in scoped:
        assert said.startswith(f"{HEAD} (every AVA and org): 0.73 USD in 1 run (6 calls)")


# --- who reads it -------------------------------------------------------------------------------


def test_only_the_voice_commands_read_the_totals():
    readers = sorted(
        str(path.relative_to(PACKAGE))
        for path in PACKAGE.rglob("*.py")
        if path.name != "voice_spent.py"
        and any(
            (isinstance(node, ast.ImportFrom) and "voice_spent" in (node.module or ""))
            or (
                isinstance(node, ast.ImportFrom | ast.Import)
                and any(alias.name.endswith("voice_spent") for alias in node.names)
            )
            for node in ast.walk(ast.parse(path.read_text()))
        )
    )
    assert readers == ["voice_test.py"]


# --- a record in one line -----------------------------------------------------------------------


def test_a_voice_test_record_reads_in_one_plain_line():
    evidence = {
        "calls": {"placed": 10, "passed": 8},
        "cost": {"actualUsd": 1.42, "capUsd": 3.0},
        "unjudged": ["UAT-03-A1"],
        "dropped": ["UAT-902"],
    }

    assert voice_lines.voice_said(evidence, "fail") == (
        "8 of 10 calls passed, 1.42 USD of a 3.00 USD cap, 1 call not judged, 1 scenario dropped "
        "for the cap"
    )
    assert voice_lines.voice_said({**evidence, "judgingOnly": ["UAT-03-A1"]}, "fail").startswith(
        "judging only: 8 of 10 calls passed"
    )
    stopped = voice_lines.voice_said({**evidence, "reason": "interrupted during run-round"}, "fail")
    assert stopped.startswith("Interrupted during run-round; 8 of 10 calls passed")
    assert voice_lines.voice_said({"summary": "its own words."}, "pass") == "its own words"
