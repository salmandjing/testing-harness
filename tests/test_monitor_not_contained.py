"""Contained counts only the calls the AVA held: a call that a guardrail closed has its own ending;
a call the bot flow dropped (it could not recognise the caller, it disconnected the call, or the
session expired) is dropped; the bot flow's own transfer is a transfer. None of them is contained,
only a call the AVA finished cleanly is finished with the AVA, and only those count as money saved.
A hang-up stays contained, and the second count counts each of them the same way."""

from test_monitor_live import _project
from test_monitor_recount import _agrees, _snap
from test_monitor_voice import LANE, READS, TAKEN, WINDOW, _calls, _kept, _live
from testing_harness import (
    monitor,
    monitor_analytics,
    monitor_recount,
    monitor_status,
)
from testing_harness.monitor_conversations import ending, ending_detail, voice_conversations
from testing_harness.monitor_value import value

GUARDRAIL_EXIT = [{"type": "Exit", "reason": "Guardrails", "count": 1}]
COSTS = {"costPerPersonCall": "6.50", "costPerAvaCall": "0.40"}


def _ended(**kw):
    (c,) = voice_conversations([_kept(**kw)])
    return ending(c), ending_detail(c)


DROPS = ("RecognitionFailure", "BotDisconnect", "SessionExpired")


def _mixed(finished=10, guarded=4, dropped=DROPS):
    """Calls the AVA finished, calls a guardrail closed, and one call for each way the bot flow
    drops one, each with ids of its own."""
    return _calls(
        *(_kept(f"f{n}") for n in range(finished)),
        *(_kept(f"g{n}", exits=GUARDRAIL_EXIT) for n in range(guarded)),
        *(_kept(f"d{n}", exits=[], category=kind) for n, kind in enumerate(dropped)),
    )


def test_a_guardrail_exit_is_its_own_ending_never_contained_or_finished():
    assert _ended(exits=GUARDRAIL_EXIT) == ("ended by a guardrail", "ended by a guardrail")
    hung = _ended(exits=GUARDRAIL_EXIT, category="UserDisconnect")
    assert hung == ("ended by a guardrail", "ended by a guardrail")


def test_a_call_the_bot_flow_dropped_is_dropped_named_by_what_genesys_says_happened():
    assert _ended(exits=[], category="RecognitionFailure") == ("dropped", "recognition failed")
    assert _ended(exits=[], category="BotDisconnect") == ("dropped", "disconnected by the bot flow")
    assert _ended(exits=[], category="SessionExpired") == ("dropped", "went silent")


def test_the_bot_flows_own_transfer_counts_with_the_transfers():
    assert _ended(exits=[], category="Transfer") == ("transferred", "transferred")


def test_a_hang_up_stays_contained_and_a_clean_finish_is_finished_with_the_ava():
    assert _ended(exits=[], category="UserDisconnect") == ("hung up", "hung up after speaking")
    assert _ended() == ("contained", "finished with the AVA")


def test_contained_leaves_them_out_and_names_them():
    calls = voice_conversations(
        [
            _kept("a"),
            _kept("g", exits=GUARDRAIL_EXIT),
            _kept("r", exits=[], category="RecognitionFailure"),
            _kept("t", exits=[], category="Transfer"),
            _kept("h", exits=[], category="UserDisconnect"),
        ]
    )
    out = monitor_status.contained(calls)
    assert (out["count"], out["of"], out["hungUp"], out["transferred"]) == (2, 5, 1, 1)
    assert (out["guardrailExits"], out["dropped"], out["errors"], out["unread"]) == (1, 1, 0, 0)


def test_twenty_calls_a_third_closed_by_a_guardrail_or_dropped_are_not_healthy():
    state, _ = _live(_mixed(finished=13, guarded=4))
    assert state["word"] == "Watch"
    assert "65% (13 of 20) calls were contained, under the 70% target." in state["why"]


def test_only_the_calls_the_ava_finished_count_as_saved():
    kpis = monitor_analytics.kpis(voice_conversations(_mixed(finished=13, guarded=4)))
    assert kpis["calls"] == 20 and kpis["finished"]["count"] == 13
    saved = value(kpis, COSTS)
    assert (saved["finished"], saved["saved"]) == (13, "76.50")  # 13 x 6.50 - 20 x 0.40


def test_each_new_ending_has_its_share_and_why_the_ava_did_not_finish_names_it():
    kpis = monitor_analytics.kpis(voice_conversations(_mixed()))
    told = {k: kpis[k]["count"] for k in ("guardrail", "recognitionFailed", "botDisconnected")}
    assert told == {"guardrail": 4, "recognitionFailed": 1, "botDisconnected": 1}
    # the bot flow's category tells an expired session on a line that kept no bot result
    assert (kpis["silent"]["count"], kpis["silent"]["of"], kpis["silent"]["notRecorded"]) == (
        1,
        17,
        0,
    )
    why = monitor_analytics.why_not(voice_conversations(_mixed()))
    assert why["details"][0] == {"detail": "ended by a guardrail", "count": 4}
    assert {row["detail"] for row in why["details"]} == {
        "ended by a guardrail",
        "recognition failed",
        "disconnected by the bot flow",
        "went silent",
    }


def test_a_day_counts_them_apart_from_contained():
    (day,) = monitor_analytics.by_day(
        [(c, TAKEN) for c in voice_conversations(_mixed(finished=3, guarded=1))]
    )
    told = (day["calls"], day["contained"]["count"], day["guardrail"], day["dropped"])
    assert told == (7, 3, 1, 3)


def _snapshot(kept):
    return monitor.snapshot_live(
        _project(), LANE, kept, taken_at=TAKEN.isoformat(), reads=READS, window=WINDOW
    )


def test_the_contained_row_and_the_printed_line_name_them():
    snap = _snapshot(_mixed(finished=3, guarded=1))
    (row,) = snap["details"]["contained"]
    assert (row["contained"], row["guardrail"], row["dropped"], row["transferred"]) == (3, 1, 3, 0)
    assert "3 of 7 calls contained, 1 ended by a guardrail, 3 dropped" in monitor.line(snap)


def test_the_counting_rules_are_bumped_and_the_second_count_agrees_on_every_new_ending():
    assert monitor.RULES == monitor_recount.RULES == 6
    kept = _calls(
        *_mixed(finished=12, guarded=3),
        _kept("t", exits=[], category="Transfer"),
        _kept("h", exits=[], category="UserDisconnect"),
        {**_kept("s", exits=[], category="UserExit"), "botResult": "DisconnectSessionExpired"},
    )
    snap = _snap(LANE, kept, TAKEN.isoformat())
    assert snap["readings"]["outcome"]["guardrailExits"] == 3
    _agrees(snap, kept)
