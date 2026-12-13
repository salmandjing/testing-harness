"""The voice score bars a run's record keeps (voice_scores.bars)."""

from testing_harness import voice_scores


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
