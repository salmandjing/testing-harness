"""A chat on a lane's flow: a kept session Genesys called Messaging is a chat, never a voice
call. It is judged as a call is (how it ended, its faults) and timed as its own source, never
pooled with the calls."""

from test_monitor_live import _project
from test_monitor_voice import ESCALATED, LANE, READS, TAKEN, WINDOW, _calls, _kept
from testing_harness import evidence, monitor, monitor_conversations, monitor_timing


def _chat(session="s-1", **kw):
    return {**_kept(session, **kw), "channel": "Messaging"}


def _one(call):
    (c,) = monitor_conversations.voice_conversations([call])
    return c


def test_a_kept_line_on_the_messaging_channel_is_a_chat():
    c = _one(_chat())
    assert (c["source"], c["stage"], c["channel"]) == ("chat", "Chat", "Messaging")


def test_a_line_with_no_channel_or_the_call_channel_stays_a_voice_call():
    for call in (_kept(), {**_kept(), "channel": "Call"}):
        c = _one(call)
        assert (c["source"], c["stage"]) == ("voice", "Voice call")


def test_the_chat_source_is_named_timed_and_placed_after_voice():
    assert monitor_timing.SOURCE_LABELS["chat"] == "Chat (Messenger)"
    assert monitor_timing.SOURCE_ORDER[:2] == ("voice", "chat")
    assert monitor_timing.WHERE["chat"] == "in a chat"
    assert monitor_timing.CLOCK_WORDS["chat"].startswith("in a chat, Genesys's reporting turns")


def test_a_chats_turns_are_timed_on_their_own_and_never_pooled_with_a_calls():
    convs = monitor_conversations.voice_conversations([_kept("a"), _chat("b", ms=900)])
    stats = monitor_timing.source_stats(monitor_timing.timed_turns(convs))
    assert [(s["source"], s["turns"], s["medianMs"]) for s in stats] == [
        ("voice", 1, 1330),
        ("chat", 1, 900),
    ]
    only_chat = monitor_timing.source_stats(monitor_timing.timed_turns(convs[1:]))
    said = monitor_timing.response(only_chat, ["deliveries"])
    assert (said["source"], said["clockWords"]) == ("chat", monitor_timing.CLOCK_WORDS["chat"])


def test_a_chat_ends_as_a_live_call_does():
    def ended(**kw):
        return monitor_conversations.ending(_one(_chat(**kw)))

    assert ended() == "contained"
    assert ended(exits=ESCALATED) == "transferred"
    assert ended(category="Error") == "error"
    assert ended(exits=[], category="UserDisconnect") == "hung up"
    assert ended(read=False) == "not recorded"


def test_a_chat_the_bot_flow_ended_in_error_is_an_error_exit():
    kinds = [s["kind"] for s in _one(_chat(category="Error"))["signals"]]
    assert kinds == [evidence.ERROR_EXIT]


def test_a_number_lanes_snapshot_counts_its_chats_beside_its_calls_and_times_them_apart():
    snap = monitor.snapshot_live(
        _project(),
        LANE,
        _calls(_kept("a"), _chat("b", exits=ESCALATED, ms=4000, tools=[])),
        taken_at=TAKEN.isoformat(),
        reads=READS,
        window=WINDOW,
    )
    assert snap["sources"] == {"voice": 1, "chat": 1}
    out = snap["readings"]["outcome"]
    assert (out["count"], out["of"], out["transferred"]) == (1, 2, 1)
    rows = snap["details"]["response"]["sources"]
    assert [(r["source"], r["turns"]) for r in rows] == [("voice", 1), ("chat", 1)]
    (lamp,) = [x for x in snap["lamps"] if x["key"] == "slow-turns"]
    # the value says the worst source's share, the note only the others' (said once each)
    assert (lamp["value"], lamp["valueWhere"], lamp["note"]) == (
        "1 of 1",
        "in a chat",
        "on a call 0 of 1",
    )
    assert "in a chat" in snap["status"]["why"]
