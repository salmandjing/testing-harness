"""The tool's own test conversations, left out of the Monitor (monitor_own): the conversations a
Voice test or SMS test record names are this tool's traffic, so no reading counts them, and the
snapshot says how many were left out, texts as texts."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_monitor_live import _project
from test_monitor_voice import LANE, READS, TAKEN, WINDOW, _calls, _kept
from testing_harness import monitor, monitor_own, monitor_recount


def _tested(project, *, calls=(), texts=()):
    """The project with a Voice test record naming `calls` and an SMS test record `texts`."""
    voice = {"scenarios": [{"id": "UAT-01", "conversations": list(calls)}]}
    held, _ = project.append(
        ava="orders",
        org="test",
        stage="Voice test",
        passed=True,
        evidence=voice,
        at=TAKEN.isoformat(),
    )
    sms = {"conversations": [{"conversationId": c} for c in texts]}
    held, _ = held.append(
        ava="orders", org="test", stage="SMS test", passed=True, evidence=sms, at=TAKEN.isoformat()
    )
    return held


def _snap(project, kept):
    return monitor.snapshot_live(
        project, LANE, kept, taken_at=TAKEN.isoformat(), reads=READS, window=WINDOW
    )


def test_the_records_name_every_conversation_the_tool_made():
    held = _tested(_project(), calls=["c-a", "c-b"], texts=["c-t"])
    assert monitor_own.own_ids(held) == {"c-a", "c-b", "c-t"}


def test_a_snapshot_leaves_the_tools_own_conversations_out_and_says_how_many():
    # Arrange: four kept conversations, two of them this tool's (a call and a text)
    texted = {**_kept("t"), "channel": "Messaging"}  # how Genesys names a text session's channel
    kept = _calls(_kept("a"), _kept("b"), _kept("c"), texted)
    held = _tested(_project(), calls=["c-a"], texts=["c-t"])

    # Act
    snap = _snap(held, kept)
    plain = _snap(_project(), kept)

    # Assert
    assert snap["window"]["calls"] == plain["window"]["calls"] - 2
    assert snap["ownLeftOut"] == {"calls": 1, "texts": 1}
    assert "ownLeftOut" not in plain
    assert monitor.line(snap).endswith(
        "left out: this tool's own test traffic, 1 call and 1 text conversation"
    )


def test_texts_are_counted_as_texts_in_the_contained_wording():
    from testing_harness import monitor_status

    out = {"count": 3, "of": 4, "texts": 1}
    assert monitor_status.counted_noun(out) == "conversations (3 calls, 1 text)"
    assert monitor_status.counted_noun({**out, "texts": 4}) == "text conversations"
    assert monitor_status.counted_noun({**out, "texts": 0}) == "calls"


def test_the_second_count_leaves_the_same_traffic_out_and_agrees():
    # Arrange: a snapshot that left out the tool's own call and text
    texted = {**_kept("t"), "channel": "Messaging"}
    kept = _calls(_kept("a"), _kept("b"), _kept("c"), texted)
    held = _tested(_project(), calls=["c-a"], texts=["c-t"])
    snap = _snap(held, kept)

    # Act
    agreed = monitor_recount.recount(snap, kept, None, monitor_own.own_ids(held))
    blind = monitor_recount.recount(snap, kept, None)

    # Assert: told the same ids it agrees, the left-out counts among what it checked; without
    # them it differs, as it did after every test before
    assert agreed["differs"] == [] and agreed["agreed"] == agreed["checked"]
    assert blind["differs"]
    assert any(d["where"] == "Left out: the tool's own test texts" for d in blind["differs"])
