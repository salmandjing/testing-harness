"""Tests for the judge of an SMS conversation (sms_judge, sms_checks, sms_gate): what is checked
kept apart from what is judged. Each expectation code can check is judged by sms_gate.judge and is
authoritative; a fresh judge judges the sentences and three results (Tools, Answer, Tone) pass or
fail from a brief, and sms-verdict takes its JSON only when it holds the schema's shape, flags a
quote the AVA never wrote, and lets no answer overrule a check (a failed tool check fails Tools,
any other failed check fails Answer, a text finding fails Tone). Pure."""

import json

import pytest

from testing_harness import sms_judge
from testing_harness.scenarios import (
    CALLS_TOOL,
    ESCALATES,
    SAYS,
    Expectation,
    Scenario,
)
from testing_harness.sms_checks import Check, TextFinding, checked, text_findings
from testing_harness.sms_judge import problems, unjudged_status, verdict_of
from testing_harness.voice_golden import JUDGED, Expect, GoldenScenario

TOOLS = {"lookup": "Clinic_Lookup"}
ESCALATION = "Let me get you to someone who can help."


def _turn(user, reply, *, calls=(), results=(), next_="WaitForInput", ava=None):
    return {
        "user": user,
        "reply": reply,
        "replies": [reply] if reply else [],
        "next": next_,
        "calls": list(calls),
        "results": list(results),
        "ms": 2000,
        **({"avaReply": ava} if ava is not None else {}),
    }


TURNS = (
    _turn("I need to move my appointment", "Hi! I'm the clinic assistant."),
    _turn(
        "Move visit V-1 please",
        "Done: you're now on Thursday at 3pm.",
        calls=[{"tool": "Clinic_Lookup", "input": {"visitId": "V-1"}}],
        results=[{"tool": "Clinic_Lookup", "output": {"slot": "Thu 3pm"}}],
    ),
)

SCENARIO = Scenario(
    id="s-move",
    turns=("I need to move my appointment", "Move visit V-1 please"),
    expectations=(
        Expectation("C1", CALLS_TOOL, tool="lookup", inputs={"visitId": "V-1"}),
        Expectation("C2", SAYS, text="Thursday"),
    ),
)


def _results(verdict="pass", **over):
    out = {r: {"verdict": verdict, "why": "fine"} for r in sms_judge.RESULTS}
    return {**out, **over}


def _answer(sentences=(), results=None, summary="moved as asked"):
    return {"sentences": list(sentences), "results": results or _results(), "summary": summary}


def _checks(scenario=SCENARIO, turns=TURNS, **kw):
    return checked(scenario, turns, tool_names=TOOLS, escalation_message=ESCALATION, **kw)


def _verdict(answer, *, scenario=SCENARIO, turns=TURNS, sentences=(), checks=None, **kw):
    return verdict_of(
        answer,
        scenario_id=scenario.id,
        checks=checks if checks is not None else _checks(scenario, turns),
        findings=text_findings(turns),
        sentences=sentences,
        turns=turns,
        judged_by=kw.get("judged_by", "judge-1"),
    )


# --- what code checks -----------------------------------------------------------------------


def test_checked_expectations_are_judged_by_the_text_gate():
    assert [(c.criterion_id, c.verdict) for c in _checks()] == [("C1", "pass"), ("C2", "pass")]


def test_a_tool_check_is_not_checked_when_the_history_was_not_read():
    first, second = _checks(read_back_reason="no session listed")
    assert first.verdict == "not_checked" and "no session listed" in first.why
    assert second.verdict == "pass"  # a says check reads the messages


def test_the_checked_layer_reads_the_avas_own_words_when_read_back():
    turns = (
        _turn("hi", "Transferring. A person will text you soon.", next_="Exit", ava=ESCALATION),
    )
    scenario = Scenario("s-esc", ("hi",), (Expectation("C3", ESCALATES),))
    assert _checks(scenario, turns)[0].verdict == "pass"


def test_an_escalation_is_not_checked_without_the_history():
    turns = (_turn("hi", ESCALATION, next_="Exit"),)
    scenario = Scenario("s-esc", ("hi",), (Expectation("C3", ESCALATES),))
    assert _checks(scenario, turns, read_back_reason="x")[0].verdict == "not_checked"


@pytest.mark.parametrize(
    ("reply", "kind"),
    [
        ("Thanks for calling. Goodbye.", "voice wording"),
        ("**Your visit** is moved", "markdown"),
        ("Options:\n- Monday\n- Tuesday", "markdown"),
        ("See [here](https://x.example)", "markdown"),
        ("Press 1 for billing", "voice wording"),
        ("word " * 120, "long"),
    ],
)
def test_text_findings_are_checked_in_code(reply, kind):
    found = text_findings((_turn("hi", reply),))
    assert [f.kind for f in found] == [kind]
    assert found[0].turn == 1


def test_a_plain_short_text_has_no_finding():
    assert text_findings(TURNS) == ()


def test_checks_and_findings_round_trip_through_a_file():
    check, finding = _checks()[0], TextFinding(2, "markdown", "**x**")
    assert Check.from_dict(json.loads(json.dumps(check.as_dict()))) == check
    assert TextFinding.from_dict(json.loads(json.dumps(finding.as_dict()))) == finding


# --- what sms-verdict takes -----------------------------------------------------------------


def test_a_well_formed_answer_has_no_problem():
    sentences = ("It confirms the new time",)
    given = [{"id": "S1", "verdict": "pass", "quote": "Thursday at 3pm", "why": "said"}]
    assert problems(_answer(given), sentences) == []


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ([], "a JSON object"),
        ({"results": _results(), "summary": "x"}, "sentences"),
        ({**_answer(), "extra": 1}, "extra"),
        (_answer(results=_results(tone={"verdict": "good", "why": ""})), "tone"),
        (_answer(results=_results(tone={"verdict": "pass"})), "result tone has no why"),
        (_answer(results=_results(tone={"verdict": "pass", "why": "", "score": 4})), "score"),
        (_answer(results={k: v for k, v in _results().items() if k != "tone"}), "tone"),
        ({**_answer(), "dimensions": {}}, "dimensions"),
        (_answer(summary=3), "summary"),
    ],
)
def test_a_malformed_answer_says_what_is_wrong(answer, said):
    found = problems(answer, ())
    assert found and any(said in p for p in found), found


def test_each_sentence_needs_one_verdict_of_the_three():
    sentences = ("It confirms", "It is polite")
    wrong = [
        {"id": "S1", "verdict": "maybe", "quote": "", "why": ""},
        {"id": "S1", "verdict": "pass", "quote": "", "why": ""},
        {"id": "S9", "verdict": "pass", "quote": "", "why": ""},
    ]
    found = "\n".join(problems(_answer(wrong), sentences))
    for words in ("maybe", "S1 is given twice", "S9", "S2 has no verdict"):
        assert words in found, found


def _result(verdict, name):
    return next(r for r in verdict.results if r.name == name)


def test_a_failed_check_on_what_is_said_fails_answer_whatever_the_judge_says():
    scenario = Scenario("s", SCENARIO.turns, (Expectation("C2", SAYS, text="Friday"),))
    verdict = _verdict(_answer(), scenario=scenario)
    assert verdict.status == "fail" and verdict.failed_results == ("answer",)
    assert _result(verdict, "answer").forced_by and _result(verdict, "tools").verdict == "pass"


def test_a_failed_tool_check_fails_tools():
    scenario = Scenario("s", SCENARIO.turns, (Expectation("C1", CALLS_TOOL, tool="lookup",
                                                          inputs={"visitId": "V-9"}),))  # fmt: skip
    verdict = _verdict(_answer(), scenario=scenario)
    assert verdict.status == "fail" and verdict.failed_results == ("tools",)


def test_a_price_said_that_is_not_the_tools_fails_answer_and_never_tools():
    # the lookup returned the right fee, the AVA said another: the AVA's failure, not the tool's
    wrong = Check(1, "C1", "prices_from_tool", "fail", "the price in the reply (45 USD) is not 40")
    looked_up = Check(2, "C1", "calls_tool", "pass", "")

    forces = sms_judge._forces((wrong, looked_up), (), ())

    assert forces == {"tools": [], "answer": [wrong.why], "tone": []}


def test_a_text_finding_fails_tone_and_the_conversation():
    turns = (*TURNS, _turn("thanks", "Thanks for calling. Goodbye.", next_="Exit"))
    verdict = _verdict(_answer(), turns=turns)
    tone = _result(verdict, "tone")
    assert tone.verdict == "fail" and tone.forced_by == (
        "voice wording in text 3: Thanks for calling",
    )
    assert verdict.status == "fail"
    assert verdict.text_findings[0].quote == "Thanks for calling"


def test_sentences_are_judged_with_the_avas_words_and_a_quote_never_written_is_flagged():
    given = [
        {"id": "S1", "verdict": "pass", "quote": "now on Thursday at 3pm", "why": "moved"},
        {"id": "S2", "verdict": "fail", "quote": "we are closed", "why": "x"},
        {"id": "S3", "verdict": "not_exercised", "quote": "", "why": "never asked"},
    ]
    verdict = _verdict(_answer(given), sentences=("It confirms", "It is polite", "It offers"))
    assert [(j.id, j.verdict, j.quote_found) for j in verdict.judged] == [
        ("S1", "pass", True),
        ("S2", "fail", False),
        ("S3", "not_exercised", False),
    ]
    # An answer from before turns (no customerOk): S2's fail cites no turn, so it is kept
    # unverified and never decides the status alone (experience-signals.md, "The judge", 3).
    assert verdict.judged[1].unverified
    assert verdict.status == "not_judged" and "S2" in verdict.reason


def test_a_result_the_judge_fails_on_its_quote_fails_the_conversation():
    results = _results(tone={"verdict": "fail", "turn": 1, "quote": "Hi!", "why": "curt"})
    verdict = _verdict({**_answer(results=results), "customerOk": {"ok": True, "why": "kept"}})
    assert verdict.failed_results == ("tone",) and verdict.status == "fail"


def test_a_failed_sentence_fails_answer():
    given = [{"id": "S1", "verdict": "fail", "turn": 2, "quote": "Thursday at 3pm", "why": "late"}]
    verdict = _verdict(_answer(given), sentences=("It confirms on time",))
    assert _result(verdict, "answer").forced_by == ("late",) and verdict.status == "fail"


def test_not_exercised_results_do_not_fail():
    verdict = _verdict(_answer(results=_results(tools={"verdict": "not_exercised", "why": "none"})))
    assert verdict.status == "pass" and verdict.failed_results == ()


def test_nothing_passed_is_not_judged():
    scenario = Scenario("s", SCENARIO.turns, (SCENARIO.expectations[0],))
    checks = _checks(scenario, read_back_reason="no history")
    assert _verdict(_answer(), scenario=scenario, checks=checks).status == "not_judged"


def test_a_conversation_with_no_verdict_still_fails_on_a_failed_check():
    scenario = Scenario("s", SCENARIO.turns, (Expectation("C2", SAYS, text="Friday"),))
    assert unjudged_status(_checks(scenario)) == "fail"
    assert unjudged_status(_checks()) == "not_judged"


def test_the_verdict_serializes_for_the_file_and_names_who_judged():
    given = [{"id": "S1", "verdict": "pass", "quote": "Done", "why": "ok"}]
    data = _verdict(_answer(given), sentences=("It confirms",)).as_dict()
    assert json.loads(json.dumps(data)) == data
    assert data["scenario"] == "s-move" and data["status"] == "pass"
    assert data["judgedBy"] == "judge-1"
    assert data["checked"][0] == {"number": 1, "criterion": "C1", "kind": "calls_tool",
                                  "verdict": "pass", "why": ""}  # fmt: skip
    assert data["judged"][0]["quoteFound"] is True
    assert [r["result"] for r in data["results"]] == ["tools", "answer", "tone"]
    assert data["failedResults"] == [] and "scores" not in data
    assert "usage" not in data and "model" not in data


def test_a_golden_scenarios_sentences_are_its_judged_expectations():
    golden = GoldenScenario(
        id="g1",
        title="Move",
        caller=("hi",),
        expect=(Expect(JUDGED, text="It is polite"), Expect(SAYS, text="Thursday")),
    )
    assert sms_judge.sentences_of(golden) == ("It is polite",)


# --- the judge's brief ----------------------------------------------------------------------


def test_the_judge_brief_holds_all_a_fresh_judge_needs():
    from testing_harness import sms_judge_prompt

    turns = (*TURNS, _turn("thanks", "Thanks for calling. Goodbye.", next_="Exit"))
    text = sms_judge_prompt.judge_brief(
        scenario_id="s-move", attempt=2, rules_text="- **R1**: Move appointments.",
        rules_from="the AVA's signed spec", checks=_checks(turns=turns),
        findings=text_findings(turns), sentences=("It confirms the new time",), turns=turns,
        ending="the customer stopped: done", read_back_reason=None,
        answer_path="/m/sms/orders/R01/verdict-s-move-a2.json",
    )  # fmt: skip
    assert "s-move, attempt 2" in text
    assert "R1" in text and "the AVA's signed spec" in text
    assert "Expectation 1 (calls_tool, criterion C1): pass" in text
    assert "Turn 3: voice wording: 'Thanks for calling'" in text
    assert "never contradict them" in text
    assert "S1. It confirms the new time" in text
    assert "Customer: Move visit V-1 please" in text and "AVA: Done: you're now on" in text
    assert "tool Clinic_Lookup called with" in text
    assert "How it ended: the customer stopped: done" in text
    for name in sms_judge.RESULTS:
        assert f"- {name} passes when" in text
    assert "score" not in text.lower()
    assert "/m/sms/orders/R01/verdict-s-move-a2.json" in text
    # The judge writes its answer only: the session that started it runs sms-verdict.
    assert "run no command" in text and "sms-verdict --" not in text
    example = json.loads(text.split("```json\n", 1)[1].split("```", 1)[0])
    assert problems(example, ("It confirms the new time",)) == []


def test_a_brief_without_the_history_says_so():
    from testing_harness import sms_judge_prompt

    text = sms_judge_prompt.judge_brief(
        scenario_id="s", attempt=1, rules_text="r", rules_from="the golden test set", checks=(),
        findings=(), sentences=(), turns=TURNS, ending="", read_back_reason="no session listed",
        answer_path="a.json",
    )  # fmt: skip
    assert "its history could not be read back (no session listed)" in text
    assert "(none: give an empty list)" in text and "(nothing)" in text


def test_please_hold_is_call_wording_in_a_text():
    """ "Please hold while I transfer you." is call wording in a text."""
    turns = (_turn("I want a person", "Please hold while I transfer you.", next_="Exit"),)
    assert [f.quote for f in text_findings(turns)] == ["Please hold"]


def test_a_check_that_could_not_be_made_never_lets_a_conversation_pass():
    """A lookup whose tool call was never seen must not pass on its one says-check: a check not
    made leaves the conversation not judged."""
    from testing_harness import sms_judge
    from testing_harness.sms_checks import NOT_CHECKED, PASS, Check

    checks = (
        Check(1, "c-time", "says", PASS, ""),
        Check(2, "c-time", "calls_tool", NOT_CHECKED, "not checked: no session listed"),
    )
    status, reason = sms_judge._status(checks, (), (), None)
    assert status == sms_judge.NOT_JUDGED
    assert reason == "check 2 (calls_tool) could not be made, so this conversation is not a pass"
    failed = (*checks, Check(3, "c-x", "says", sms_judge.FAIL, "said the wrong time"))
    assert sms_judge._status(failed, (), (), None)[0] == sms_judge.FAIL
