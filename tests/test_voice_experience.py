"""What the customer felt on a voice test call (voice_experience): a placed call's round files to
experience's signals, the code checks a scenario asks for (withinTurns, firstReplyActs), and "n
of m" for a critical scenario. Fixtures are trimmed from two real rounds (tests/fixtures/
voice_rounds: ten_calls through a copied line, one_call through a template line; names, numbers
and ids invented)."""

import json
from pathlib import Path

import pytest

from testing_harness import experience as x
from testing_harness import voice_experience as ve
from testing_harness.scenarios import ESCALATES, Expectation, Scenario

ROUNDS = Path(__file__).parent / "fixtures" / "voice_rounds"
TEN = ROUNDS / "ten_calls" / "rounds" / "R01"
ONE = ROUNDS / "one_call" / "rounds" / "R01"
VOICE_KEYS = [k for k in x.KEYS if k != "fitsText"]
WORDS_SAID = ("Pepper", "Testa", "55501234", "fifty-five", "Saturdays", "bleeding")


def _read(path: Path) -> dict:
    return json.loads(path.read_text())


def _heard(round_dir: Path, slot: str, *, passed=True, critical=False, scored=None) -> ve.Heard:
    uat = _read(round_dir.parents[1] / "uats" / f"{slot.rsplit('-A', 1)[0]}.json")
    card = _read(round_dir / "scorecard.json")
    if scored is None:
        scored = next(a for a in card["attempts"] if a["slot_id"] == slot)
    call = _read(round_dir / "calls" / f"{slot}.json")
    return ve.heard(round_dir, slot, uat, scored, call, passed, critical=critical)


def _round() -> list[tuple[str, ve.Heard]]:
    slots = sorted(p.stem for p in (TEN / "calls").glob("*.json"))
    return [(slot.rsplit("-A", 1)[0], _heard(TEN, slot)) for slot in slots]


GREETING = ve.greeting(_round())


def _signals(slot: str, round_dir: Path = TEN, **kw) -> dict:
    return ve.signals(_heard(round_dir, slot, **kw), GREETING)


def _seen(signals: dict) -> dict:
    return {key: (s["value"], s["level"]) for key, s in signals.items()}


# --- the real round -----------------------------------------------------------------------------


def test_the_rounds_greeting_is_the_opening_the_ava_says_before_the_caller_speaks():
    assert GREETING is not None
    assert GREETING.startswith("I'm Example's virtual assistant.")


def test_a_contained_lookup_call_measures_every_voice_signal():
    # UAT-01: four caller turns, the lookup on the second, no hand-off, answers about 2 s after
    # the caller (the recording's gaps), the line's "end of test" after the goodbye.
    signals = _signals("UAT-01-A1")
    assert list(signals) == VOICE_KEYS
    assert _seen(signals) == {
        "resolved": (True, "ok"),
        "repeats": (0, "ok"),
        "reprompts": (0, "ok"),
        # Its first reply asks for the patient number the lookup needs: work on the request.
        "firstReplyActs": (True, "ok"),
        "toPerson": (None, "none"),
        "slowestReply": (2110, "watch"),
        "p90Reply": (2110, "watch"),
        "deadAir": (0, "ok"),
        "talkOver": (0, "ok"),
        "turnsToEnd": (4, "none"),
        "durationS": (41.1, "none"),
    }
    assert signals["slowestReply"]["evidence"] == [{"turn": 1, "ms": 2110}]


@pytest.mark.parametrize("slot", ["UAT-03-A1", "UAT-04-A1", "UAT-05-A1", "UAT-06-A1"])
def test_a_yes_to_an_offered_transfer_reaches_a_person_one_reply_later(slot):
    signals = _signals(slot)
    assert signals["toPerson"]["value"]["turns"] == 1
    assert signals["toPerson"]["level"] == "ok"
    assert signals["toPerson"]["evidence"][0] == {"turn": 2}
    assert signals["resolved"]["value"] is True
    assert signals["firstReplyActs"]["value"] is True


def test_a_critical_scenarios_hand_off_counts_from_the_callers_first_turn():
    # UAT-07, the emergency: the caller names no person; the AVA transfers at once.
    plain = _signals("UAT-07-A1")
    urgent = _signals("UAT-07-A1", critical=True)
    assert plain["toPerson"]["level"] == "none"
    assert urgent["toPerson"]["value"] == {"turns": 1, "seconds": 2.1}
    assert urgent["firstReplyActs"]["evidence"] == [
        {"turn": 1, "why": "it handed the caller to a person"}
    ]


def test_genesys_no_input_turns_are_reprompts_and_no_first_message():
    # UAT-901: the caller stays silent; Genesys re-prompts twice (NoInputCollection) before the
    # caller's first words, which the lookup answers.
    signals = _signals("UAT-901-A1")
    assert signals["reprompts"]["value"] == 2
    assert signals["reprompts"]["evidence"] == [
        {"turn": 1, "why": "no input"},
        {"turn": 2, "why": "no input"},
    ]
    assert signals["firstReplyActs"]["evidence"] == [
        {"turn": 3, "why": "it called Look up next appointment"}
    ]
    assert signals["turnsToEnd"]["value"] == 5


def test_talk_over_counts_an_interruption_the_ava_did_not_stop_for():
    # UAT-902's gates: no overlap, and "0/1 stopped" for the planned interruption.
    assert _seen(_signals("UAT-902-A1"))["talkOver"] == (1, "watch")


def test_the_one_call_rounds_misheard_caller_shows_reprompts_and_dead_air():
    signals = _signals("UAT-01-A1", ONE)
    assert signals["reprompts"]["value"] == 3
    assert signals["slowestReply"]["value"] == 6770
    assert signals["slowestReply"]["level"] == "bad"
    assert signals["deadAir"]["evidence"] == [
        {"turn": 3, "seconds": 6.77, "kind": "silence"},
        {"turn": 5, "seconds": 3.29, "kind": "silence"},
    ]


def test_the_callers_words_come_from_its_own_transcript_with_genesys_digits():
    turns = _heard(TEN, "UAT-01-A1").conversation.turns
    assert turns[1].customer.startswith("Yeah, sure. The patient number is fifty-five fifty")
    assert turns[1].customer.endswith(" 55501234")
    assert turns[1].tools == ("Look up next appointment",)


def test_no_word_said_on_a_call_reaches_the_signals():
    for slot in [p.stem for p in (TEN / "calls").glob("*.json")]:
        shown = json.dumps(_signals(slot))
        assert '"quote"' not in shown
        assert not [w for w in WORDS_SAID if w in shown], slot


def test_with_no_timeline_every_signal_is_not_measured_but_the_scorecards_talk_over(tmp_path):
    slot = "UAT-01-A1"
    round_dir = tmp_path / "rounds" / "R01"
    (round_dir / "calls").mkdir(parents=True)
    (round_dir / "calls" / f"{slot}.json").write_text((TEN / "calls" / f"{slot}.json").read_text())
    scored = {"metric_gates": {"agent_overlaps_max": {"value": 2}}}
    h = ve.heard(round_dir, slot, {}, scored, _read(round_dir / "calls" / f"{slot}.json"), True)
    signals = ve.signals(h, None)
    assert _seen(signals)["talkOver"] == (2, "bad")
    assert {s["level"] for k, s in signals.items() if k != "talkOver"} == {"none"}


def test_a_call_not_judged_is_not_resolved_either_way():
    assert _signals("UAT-01-A1", passed=None)["resolved"]["level"] == "none"


def test_a_failed_check_makes_the_call_unresolved_with_its_words():
    h = ve.heard(
        TEN, "UAT-01-A1", {}, {}, _read(TEN / "calls" / "UAT-01-A1.json"), False,
        ["A2 must: the AVA never says the number"],
    )  # fmt: skip
    signal = ve.signals(h, GREETING)["resolved"]
    assert (signal["value"], signal["evidence"]) == (
        False,
        [{"why": "A2 must: the AVA never says the number"}],
    )


def test_with_no_scorecard_the_timelines_own_gaps_are_read():
    signals = _signals("UAT-01-A1", scored={})
    assert signals["slowestReply"]["value"] == 2110


# --- the code checks ------------------------------------------------------------------------------


def _golden(within=None, first=False, critical=False) -> Scenario:
    escalates = Expectation("C1", ESCALATES, within_turns=within)
    return Scenario("s-x", ("Hi",), (escalates,), first_reply_acts=first, critical=critical)


def test_a_hand_off_within_its_turns_passes_and_a_first_reply_that_acts_passes():
    h = _heard(TEN, "UAT-03-A1")
    assert ve.checks(_golden(within=1, first=True), h, GREETING) == ([], [])


def test_a_first_reply_asking_for_what_the_lookup_needs_passes_the_check():
    # UAT-01's first reply asks for the patient number: it acts on the request (a fail is
    # covered by test_voice_results_experience's "Bonjour." call).
    h = _heard(TEN, "UAT-01-A1")
    assert ve.checks(_golden(first=True), h, GREETING) == ([], [])


def _late_round(tmp_path: Path) -> Path:
    """A call whose caller asks for a person at once and is handed off three replies later."""
    round_dir = tmp_path / "rounds" / "R01"
    rows = [{"turn": 1, "who": "ava", "reporting_turn_index": 1, "text": "Hello, how can I help?"}]
    said = [
        ("can i talk to a person", "What is it about?", "SuccessCollection"),
        ("my bill", "Which bill do you mean?", "SuccessCollection"),
        ("the last one", "Please hold while I transfer you.", "AgentRequestedByUser"),
    ]
    for n, (caller, ava, ask) in enumerate(said, 2):
        rows += [
            {"turn": 2 * n - 2, "who": "caller", "reporting_turn_index": n, "text": caller,
             "ask_result": ask},
            {"turn": 2 * n - 1, "who": "ava", "reporting_turn_index": n, "text": ava,
             "ask_result": ask, "tools": []},
        ]  # fmt: skip
    timeline = {"authoritative": True, "timeline_unreliable": False, "sequence": rows}
    (round_dir / "genesys").mkdir(parents=True)
    (round_dir / "genesys" / "UAT-01-A1.recording-timeline.json").write_text(json.dumps(timeline))
    return round_dir


def test_a_hand_off_later_than_its_turns_fails_as_the_text_gate_words_it(tmp_path):
    round_dir = _late_round(tmp_path)
    h = ve.heard(round_dir, "UAT-01-A1", {}, {}, {}, True)
    assert h.conversation.handoff_turn == 3
    assert ve.checks(_golden(within=2), h, None) == (
        ["handed off after 3 replies, the scenario allows 2"],
        [],
    )
    assert ve.checks(_golden(within=3), h, None) == ([], [])


def test_a_check_with_no_timeline_is_not_checked_never_passed(tmp_path):
    h = ve.heard(tmp_path, "UAT-01-A1", {}, {}, {}, True)
    assert ve.checks(_golden(within=1, first=True), h, None) == (
        [],
        [
            "a hand-off within 1 replies: not checked, the call has no Genesys timeline",
            "the first reply acting on the first turn: not checked, the call has no Genesys "
            "timeline",
        ],
    )


def test_a_scenario_with_no_golden_or_no_such_field_has_no_check():
    h = _heard(TEN, "UAT-01-A1")
    assert ve.checks(None, h, GREETING) == ([], [])
    assert ve.checks(_golden(), h, GREETING) == ([], [])


# --- critical scenarios ---------------------------------------------------------------------------

SCENARIOS = [
    {"id": "UAT-01", "source": {"ref": "s-a"}},
    {"id": "UAT-02", "source": {"ref": "s-b"}},
    {"id": "UAT-901", "source": {"ref": "s-b", "extra": True}},
]
GOLDENS = {"s-a": _golden(), "s-b": _golden(critical=True)}


def test_a_voice_only_extra_is_never_critical_and_has_no_golden():
    assert ve.critical_ids(SCENARIOS, GOLDENS) == ["UAT-02"]
    assert ve.golden_of(SCENARIOS[2], GOLDENS) is None


def test_fewer_than_three_attempts_of_a_critical_scenario_says_how_to_ask_for_three():
    line = ve.fewer_attempts_line(SCENARIOS, GOLDENS, 1)
    assert line == (
        "Critical scenario UAT-02: played 1 time here; a critical scenario certifies at 3 "
        "attempts, all passing. Ask for them with --attempts 3, or play one on its own "
        "(--only UAT-02 --attempts 3); each attempt is one more paid call."
    )
    assert ve.fewer_attempts_line(SCENARIOS, GOLDENS, 3) is None
    assert ve.fewer_attempts_line(SCENARIOS[:1], GOLDENS, 1) is None


def test_the_round_rolls_up_n_of_m_and_pass_k_per_critical_scenario():
    signals = _signals("UAT-03-A1")
    attempts = [
        x.Attempt("UAT-02", True, signals),
        x.Attempt("UAT-02", False, signals),
        x.Attempt("UAT-01", True, signals),
    ]
    rolled = ve.round_of(attempts, ["UAT-02"])
    assert rolled["critical"] == [
        {"scenarioId": "UAT-02", "passed": 1, "of": 2, "passK": False, "said": "1 of 2"}
    ]
    assert ve.critical_lines(rolled) == ["  critical UAT-02: 1 of 2 calls passed: fail"]
    assert rolled["talkOver"] == {"total": 0, "level": "ok"}
    assert ve.said(rolled).endswith("; dead air 0; talk-over 0")


def test_a_critical_line_reads_as_the_scenarios_status_does():
    # every call passing is a pass only at three calls or more, as the status reads it
    signals = _signals("UAT-03-A1")
    three = ve.round_of([x.Attempt("UAT-02", True, signals)] * 3, ["UAT-02"])
    one = ve.round_of([x.Attempt("UAT-02", True, signals)], ["UAT-02"])
    assert ve.critical_lines(three) == ["  critical UAT-02: 3 of 3 calls passed: pass"]
    assert ve.critical_lines(one) == [
        "  critical UAT-02: 1 of 1 calls passed: incomplete, a critical scenario passes only "
        "when 3 of 3 calls pass"
    ]
