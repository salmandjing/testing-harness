"""Counts under 20, rates from 20: one function, monitor_status.share, says a share as "3 of 4"
under 20 and "75% (15 of 20)" from 20, and the Monitor's sentences about containment use it."""

from test_monitor_live import _project
from test_monitor_voice import ESCALATED, LANE, READS, TAKEN, WINDOW, _calls, _kept, _voice
from testing_harness import monitor, monitor_status
from testing_harness.monitor_status import RATE_MIN_CALLS, share


def test_under_20_a_share_is_a_count_and_from_20_a_rate_with_its_count():
    assert RATE_MIN_CALLS == 20
    assert share(3, 4) == {"count": 3, "of": 4, "rate": None, "said": "3 of 4"}
    assert share(19, 19)["said"] == "19 of 19"
    assert share(15, 20) == {"count": 15, "of": 20, "rate": 75, "said": "75% (15 of 20)"}


def test_a_share_of_nothing_says_nothing_was_read():
    assert share(0, 0) == {"count": 0, "of": 0, "rate": None, "said": "nothing read"}


def test_a_rate_is_rounded_once_half_up():
    assert [share(n, 40)["rate"] for n in (1, 5, 15)] == [3, 13, 38]


def _many(contained, transferred):
    return [_kept(f"c{i}") for i in range(contained)] + [
        _kept(f"t{i}", exits=ESCALATED) for i in range(transferred)
    ]


def test_the_contained_reading_carries_its_share_beside_its_value():
    out = monitor_status.contained(_voice(*_many(2, 1)))
    assert (out["value"], out["rate"], out["said"]) == (None, None, "2 of 3")
    out = monitor_status.contained(_voice(*_many(15, 5)))
    assert (out["value"], out["rate"], out["said"]) == (75, 75, "75% (15 of 20)")


def _snap(kept):
    return monitor.snapshot_live(
        _project(),
        LANE,
        _calls(*kept),
        taken_at=TAKEN.isoformat(),
        reads=READS,
        window=WINDOW,
    )


def test_under_20_calls_the_status_says_containment_as_a_count():
    healthy = _snap(_many(2, 0))["status"]["why"]
    judged = "(the 70% target is judged from 20 calls)"
    assert healthy.startswith(f"2 of 2 calls contained {judged}, and nothing failed")
    low = _snap(_many(1, 2))["status"]  # judged only from 20 calls: no Watch from a count
    assert low["word"] == "Healthy"
    assert low["why"].startswith(f"1 of 3 calls contained {judged}")
    assert "33%" not in low["why"]


def test_from_20_calls_the_status_says_containment_as_a_rate_with_its_count():
    healthy = _snap(_many(20, 0))["status"]["why"]
    assert healthy.startswith("100% (20 of 20) calls contained, and nothing failed")
    watch = _snap(_many(10, 10))["status"]["why"]
    assert "50% (10 of 20) calls were contained, under the 70% target." in watch


def test_the_printed_line_says_containment_as_a_count_under_20_and_a_rate_from_20():
    assert "  2 of 3 calls contained ·" in monitor.line(_snap(_many(2, 1)))
    assert "  75% (15 of 20) calls contained ·" in monitor.line(_snap(_many(15, 5)))
    assert "containment not read" in monitor.line(_snap([_kept("a", read=False)]))


def test_a_snapshot_under_rules_4_is_behind_gives_no_change_and_keeps_its_rules_in_history():
    """A snapshot taken under earlier counting rules is behind: no change is computed against
    it, and its row in the history keeps the rules it was taken under."""
    assert monitor.RULES == 6
    earlier = {**_snap(_many(2, 1)), "rules": 4}
    snap = monitor.snapshot_live(
        _project(),
        LANE,
        _calls(*_many(2, 1)),
        taken_at=TAKEN.isoformat(),
        reads=READS,
        window=WINDOW,
        previous=earlier,
    )
    assert all("change" not in snap["readings"][k] for k in ("outcome", "response", "faults"))
    assert snap["history"][-1]["rules"] == 4
    assert monitor.RULES_BEHIND in monitor.behind(earlier)
    assert monitor.behind(snap) == []


def test_a_headline_keeps_containment_as_its_share_says_it_so_the_snapshots_row_can():
    """The Snapshots row draws earlier snapshots from their headlines alone: a headline keeps
    the share's count and its judged percent (none under 20 calls), so 1 of 1 call never reads
    100% there."""
    headline = monitor.headline(_snap(_many(2, 1)))
    assert headline["outcome"] == {"kind": "contained", "value": None, "count": 2, "of": 3}
    full = monitor.headline(_snap(_many(15, 5)))["outcome"]
    assert full == {"kind": "contained", "value": 75, "count": 15, "of": 20}
