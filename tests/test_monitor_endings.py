"""How a call ended, in six kinds: one rule, ending_detail, refines `ending` without changing it,
for a call or a chat. A line kept before the bot result was kept falls back to its category."""

import json

from test_monitor_voice import ERRORED, ESCALATED, _captured, _kept
from testing_harness import monitor_calls, monitor_conversations
from testing_harness.monitor_conversations import ending, ending_detail

GREETING_ONLY = [
    {"at": "2026-11-25T10:00:01.000Z", "ms": 900, "caller": False, "navigator": False, "tools": []}
]


def _one(call):
    (c,) = monitor_conversations.voice_conversations([call])
    return c


def _call(bot_result=None, *, greeting_only=False, **kw):
    line = {**_kept(**kw), "botResult": bot_result}
    return {**line, "turns": GREETING_ONLY} if greeting_only else line


def _detail(*args, **kw):
    return ending_detail(_one(_call(*args, **kw)))


def test_the_bot_flow_ending_a_contained_call_is_finished_with_the_ava():
    assert _detail("ExitRequestedByBot") == "finished with the AVA"


def test_a_hang_up_is_before_or_after_speaking_by_its_caller_turns():
    hung = {"exits": [], "category": "UserDisconnect"}
    assert _detail("DisconnectRequestedByUser", greeting_only=True, **hung) == (
        "hung up before speaking"
    )
    assert _detail("DisconnectRequestedByUser", **hung) == "hung up after speaking"


def test_a_session_that_expired_went_silent_whether_ending_says_contained_or_hung_up():
    assert _detail("DisconnectSessionExpired", category="UserExit") == "went silent"
    expired_hang_up = {"exits": [], "category": "UserDisconnect"}
    assert _detail("DisconnectSessionExpired", **expired_hang_up) == "went silent"


def test_transferred_error_and_not_recorded_are_as_ending_says():
    assert _detail("ExitRequestedByUser", exits=ESCALATED, category="UserExit") == "transferred"
    assert _detail("ExitRequestedByBot", exits=ERRORED) == "error"
    assert _detail("ExitRequestedByBot", read=False) == "not recorded"


def test_a_contained_call_none_of_the_above_ended_another_way():
    assert _detail("ExitRequestedByUser", category="UserExit") == "contained, ended another way"


def test_a_line_kept_before_the_bot_result_falls_back_to_its_category():
    def old(**kw):
        line = _kept(**kw)
        assert "botResult" not in line
        return ending_detail(_one(line))

    assert old() == "finished with the AVA"
    assert old(exits=[], category="UserDisconnect") == "hung up after speaking"
    assert old(category="UserExit") == "contained, ended another way"
    greeting = {**_kept(exits=[], category="UserDisconnect"), "turns": GREETING_ONLY}
    assert ending_detail(_one(greeting)) == "hung up before speaking"


def test_the_real_calls_end_as_ending_said_and_their_details_split_them():
    data, lane = _captured()
    kept = monitor_calls.call_lines(data["calls"], data["metrics"], lane=lane)
    convs = monitor_conversations.voice_conversations(kept)
    by_session = {c["sessionId"][:4]: (ending(c), ending_detail(c)) for c in convs}
    assert by_session == {
        "847c": ("hung up", "hung up before speaking"),
        "2dcb": ("contained", "finished with the AVA"),
        "51f4": ("transferred", "transferred"),
        "3adc": ("contained", "finished with the AVA"),
    }


def test_a_conversation_keeps_its_bot_result_channel_and_length():
    c = _one({**_call("ExitRequestedByBot"), "channel": "Call"})
    assert (c["botResult"], c["channel"], c["durationMs"]) == ("ExitRequestedByBot", "Call", 90000)
    for odd in ({"ended": None}, {"started": None}, {"ended": "2026-11-25T09:59:00.000Z"}):
        assert _one({**_kept(), **odd})["durationMs"] is None, odd


def test_each_turn_of_a_conversation_keeps_its_codes_for_the_timeline():
    data, lane = _captured()
    kept = monitor_calls.call_lines(data["calls"], data["metrics"], lane=lane)
    convs = monitor_conversations.voice_conversations(kept)
    (c,) = [x for x in convs if x["sessionId"].startswith("2dcb")]
    greeting, asked, last = c["turns"]
    assert (greeting["spanMs"], greeting["ms"], greeting["result"]) == (1093, None, None)
    assert (asked["ava"], asked["version"], asked["result"], asked["guardrails"]) == (
        "orders",
        "1.0",
        "SuccessCollection",
        0,
    )
    assert asked["tools"] == [
        {"name": "Look up delivery", "type": "DataAction", "status": "Success", "latencyMs": 52}
    ]
    assert last["end"] == {"type": "Exit", "reason": "TriggeredByFlow"}
    assert (last["at"], last["navigator"]) == ("2026-11-27T19:25:33.712Z", False)


def test_a_line_kept_before_the_codes_reads_them_as_not_recorded():
    c = _one(_kept())
    assert (c["botResult"], c["channel"], c["source"]) == (None, None, "voice")
    for turn in c["turns"]:
        assert all(turn[k] is None for k in ("result", "end", "guardrails", "ava", "version"))
    # its tool's type was not kept either: read as None (monitor_codes.tool)
    assert c["turns"][1]["tools"] == [
        {"name": "Order status", "type": None, "status": "Success", "latencyMs": 68}
    ]


def test_ending_detail_never_changes_the_line_it_reads():
    line = _call("ExitRequestedByBot")
    before = json.dumps(line, sort_keys=True)
    ending_detail(_one(line))
    assert json.dumps(line, sort_keys=True) == before
