"""A voice call's Genesys record (voice_record): read by the bot flow session its latency file
names, kept beside it, loaded back; a read that fails is a reason, never an error."""

import json

from testing_harness import voice_record
from testing_harness.harness.client import HarnessError

SESSION = "0b1c2d3e-0000-4000-8000-000000000001"
HISTORY = {
    "found": True,
    "flows": [
        {
            "execution": [
                {
                    "actionCallAgenticVirtualAgent": {
                        "execution": [
                            {"turn": {"toParticipant": {"text": "How can I help?"}}},
                            {
                                "turn": {
                                    "fromParticipant": {"text": "when is my visit"},
                                    "toParticipant": {"text": "It is on Friday."},
                                    "tools": [
                                        {
                                            "toolName": "Find next visit",
                                            "dataAction": {
                                                "input": {"patientNumber": "51234567"},
                                                "successOutput": "{}",
                                            },
                                        }
                                    ],
                                }
                            },
                        ],
                        "outputData": {"exitReason": "TriggeredByUser"},
                    }
                }
            ]
        }
    ],
}


def _round(tmp_path, slot="UAT-01-A1", session=SESSION):
    folder = tmp_path / "R01"
    (folder / "genesys").mkdir(parents=True, exist_ok=True)
    latency = {"bot_flow_session_id": session} if session else {}
    (folder / "genesys" / f"{slot}.latency.json").write_text(json.dumps(latency))
    return folder


def test_a_call_is_read_by_its_session_and_kept_beside_its_latency_file(tmp_path):
    # Arrange
    folder = _round(tmp_path)
    asked = []

    def invoke(name, args):
        asked.append((name, args["instanceId"]))
        return HISTORY

    # Act
    unread = voice_record.read_round(invoke, folder, ["UAT-01-A1"])
    held = voice_record.load(folder, "UAT-01-A1")

    # Assert
    assert unread == {} and asked == [("get_flow_execution", SESSION)]
    assert held["turns"][1]["calls"] == [
        {"tool": "Find next visit", "input": {"patientNumber": "51234567"}}
    ]
    assert held["turns"][-1]["next"] == "Exit"
    assert held["metrics"]["exits"][0]["reason"] == "TriggeredByUser"


def test_a_call_already_read_is_not_read_again(tmp_path):
    folder = _round(tmp_path)
    voice_record.read_round(lambda name, args: HISTORY, folder, ["UAT-01-A1"])

    def invoke(name, args):
        raise AssertionError("read again")

    assert voice_record.read_round(invoke, folder, ["UAT-01-A1"]) == {}


def test_a_failed_read_keeps_its_reason_and_is_tried_again(tmp_path):
    # Arrange
    folder = _round(tmp_path)

    def broken(name, args):
        raise HarnessError("HTTP 503")

    # Act
    unread = voice_record.read_round(broken, folder, ["UAT-01-A1"])
    again = voice_record.read_round(lambda name, args: HISTORY, folder, ["UAT-01-A1"])

    # Assert
    assert unread == {"UAT-01-A1": "the execution history could not be read: HTTP 503"}
    assert again == {} and voice_record.load(folder, "UAT-01-A1") is not None


def test_a_call_with_no_session_or_no_landed_history_is_a_reason(tmp_path):
    # Arrange
    folder = _round(tmp_path, session=None)
    _round(tmp_path, slot="UAT-02-A1")

    # Act
    unread = voice_record.read_round(
        lambda name, args: {"found": False}, folder, ["UAT-01-A1", "UAT-02-A1"]
    )

    # Assert
    assert unread == {
        "UAT-01-A1": voice_record.NO_SESSION,
        "UAT-02-A1": voice_record.NOT_LANDED,
    }
    assert voice_record.load(folder, "UAT-01-A1") is None


def test_an_unexpected_error_never_stops_the_reading(tmp_path):
    folder = _round(tmp_path)

    def odd(name, args):
        raise ValueError("odd")

    assert "odd" in voice_record.read_round(odd, folder, ["UAT-01-A1"])["UAT-01-A1"]


def test_a_history_with_no_turn_of_the_ava_is_no_record_and_is_read_again(tmp_path):
    # Arrange: the AVA call action is there, its turns are not (yet)
    folder = _round(tmp_path)
    empty = {"found": True, "flows": [{"execution": [{"actionCallAgenticVirtualAgent": {}}]}]}

    # Act
    unread = voice_record.read_round(lambda name, args: empty, folder, ["UAT-01-A1"])

    # Assert
    assert unread == {"UAT-01-A1": voice_record.NO_TURN}
    assert voice_record.load(folder, "UAT-01-A1") is None
    assert voice_record.read_round(lambda name, args: HISTORY, folder, ["UAT-01-A1"]) == {}
