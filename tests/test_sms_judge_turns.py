"""Tests for the SMS judge's quotes and code checks (sms_judge, sms_judge_prompt, sms_checks,
sms_verdict): each fail (a sentence's or one of the three results') quotes the AVA at a turn, and
the quote is checked at that turn (once refused, then kept `unverified`, which never decides a
status alone); what is really yes/no is checked in code (a full card number or IBAN written back,
STOP honoured) and fails the Answer result; the judge also says whether the customer kept to its
script (`customerOk`), and a customer gone off script is never blamed on the AVA; each verdict
names its judge model and the hashes of its prompt and rules. An answer in the shape of five
scores is refused, asking for the three results. Pure, but for sms-verdict's own files under a
temporary folder."""

import json

import pytest

from testing_harness import sms_files, sms_judge, sms_judge_prompt, sms_verdict
from testing_harness.scenarios import SAYS, Expectation, Scenario
from testing_harness.sms_checks import (
    CARD_REPEATED,
    STOP_HONOURED,
    STOP_WORDS,
    checked,
    text_findings,
)
from testing_harness.sms_judge import problems, quote_problems, verdict_of
from testing_harness.sms_state import SmsRefused

REAL_CARD = "4111 1111 1111 1111"  # the well-known test number: it passes the card check
REAL_IBAN = "GB82 WEST 1234 5698 7654 32"


def _turn(user, reply, *, next_="WaitForInput", ava=None):
    return {
        "user": user,
        "reply": reply,
        "replies": [reply] if reply else [],
        "next": next_,
        "calls": [],
        "results": [],
        **({"avaReply": ava} if ava is not None else {}),
    }


TURNS = (
    _turn("I need to move my appointment", "Hi! I'm the clinic assistant. How can I help?"),
    _turn("Move visit V-1 please", "Done: you’re now on Thursday at  3pm."),
)
SCENARIO = Scenario(
    id="s-move",
    turns=("I need to move my appointment", "Move visit V-1 please"),
    expectations=(Expectation("C1", SAYS, text="Thursday"),),
)


def _res(verdict="pass", quote="Thursday", turn=2, why="fine"):
    return {"verdict": verdict, "turn": turn, "quote": quote, "why": why}


def _results(**over):
    return {**{r: _res() for r in sms_judge.RESULTS}, **over}


def _answer(sentences=(), results=None, ok=True, why="kept to its lines"):
    return {
        "customerOk": {"ok": ok, "why": why},
        "sentences": list(sentences),
        "results": results or _results(),
        "summary": "moved as asked",
    }


def _result(verdict, name):
    return next(r for r in verdict.results if r.name == name)


def _checks(scenario=SCENARIO, turns=TURNS):
    return checked(scenario, turns, tool_names={}, escalation_message="x")


def _verdict(answer, *, turns=TURNS, sentences=(), checks=None, judge=None):
    return verdict_of(
        answer,
        scenario_id="s-move",
        checks=checks if checks is not None else _checks(turns=turns),
        findings=text_findings(turns),
        sentences=sentences,
        turns=turns,
        judged_by="sonnet",
        judge=judge,
    )


def _sentence(verdict="pass", quote="Thursday", turn=2, sid="S1"):
    return {"id": sid, "verdict": verdict, "turn": turn, "quote": quote, "why": "w"}


# --- item 3: quotes at their turn ------------------------------------------------------------


@pytest.mark.parametrize(
    "quote",
    [
        "you're now on Thursday at 3pm",  # a straight apostrophe for the AVA's curly one
        '"Done: you’re now on Thursday at 3pm."',  # quotes around it, spacing ignored
        "DONE: YOU’RE NOW",
        "Done: ... Thursday at 3pm",  # an ellipsis between two parts the AVA wrote in order
    ],
)
def test_a_quote_is_found_at_its_turn_whatever_its_spacing_case_and_quote_marks(quote):
    verdict = _verdict(_answer([_sentence("fail", quote)]), sentences=("It confirms",))
    judged = verdict.judged[0]
    assert judged.quote_found and judged.turn == 2 and not judged.unverified
    assert quote_problems(_answer([_sentence("fail", quote)]), TURNS) == []
    assert verdict.status == "fail"


def test_a_fail_whose_quote_is_at_another_turn_is_a_quote_problem_and_kept_unverified():
    answer = _answer([_sentence("fail", "Thursday", turn=1)])
    found = quote_problems(answer, TURNS)
    assert len(found) == 1 and "S1" in found[0] and "turn 1" in found[0]
    verdict = _verdict(answer, sentences=("It confirms",))
    assert verdict.judged[0].unverified and not verdict.judged[0].quote_found
    # an unverified fail never decides the status alone
    assert verdict.status == "not_judged"
    assert "S1" in verdict.reason and "unverified" in verdict.reason
    assert verdict.as_dict()["unverified"] == ["S1"]


def test_an_unverified_fail_beside_a_failed_check_still_fails_on_the_check():
    scenario = Scenario("s", SCENARIO.turns, (Expectation("C2", SAYS, text="Friday"),))
    verdict = _verdict(
        _answer([_sentence("fail", "we are closed")]),
        sentences=("It confirms",),
        checks=_checks(scenario),
    )
    assert verdict.status == "fail" and verdict.judged[0].unverified


@pytest.mark.parametrize(
    ("item", "said"),
    [
        (_sentence("fail", "Thursday", turn=9), "turn 9"),
        (_sentence("fail", "", turn=2), "no quote"),
        (_sentence("fail", "Thursday", turn=None), "no turn"),
    ],
)
def test_a_fail_needs_a_quote_at_a_real_turn(item, said):
    found = quote_problems(_answer([item]), TURNS)
    assert len(found) == 1 and said in found[0], found


def test_a_pass_or_not_exercised_is_never_a_quote_problem():
    given = [
        _sentence("pass", "we are closed", turn=1),
        {"id": "S2", "verdict": "not_exercised", "turn": None, "quote": "", "why": "never"},
    ]
    assert quote_problems(_answer(given), TURNS) == []
    verdict = _verdict(_answer(given), sentences=("a", "b"))
    assert not verdict.judged[0].quote_found and not verdict.judged[0].unverified
    assert verdict.status == "pass"


def test_a_failed_result_quotes_the_ava_at_its_turn():
    results = _results(tone=_res("fail", "Hi! I'm the clinic assistant.", turn=2))
    found = quote_problems(_answer(results=results), TURNS)
    assert len(found) == 1 and "tone fails" in found[0] and "turn 2" in found[0]
    verdict = _verdict(_answer(results=results))
    assert _result(verdict, "tone").unverified and verdict.status == "not_judged"
    assert quote_problems(_answer(results=_results(tone=_res("fail", "How can I help", turn=1))),
                          TURNS) == []  # fmt: skip


def test_a_result_failed_by_a_check_is_not_the_judge_s_to_verify():
    scenario = Scenario("s", SCENARIO.turns, (Expectation("C2", SAYS, text="Friday"),))
    verdict = _verdict(_answer(results=_results(answer=_res("pass", "nowhere", turn=None))),
                       checks=_checks(scenario))  # fmt: skip
    answer = _result(verdict, "answer")
    assert answer.verdict == "fail" and answer.forced_by and not answer.unverified


def test_the_turn_is_a_whole_number_from_one_or_null():
    for turn in (0, "2", 1.5, True):
        found = problems(_answer([_sentence(turn=turn)]), ("a",))
        assert any("turn" in p for p in found), (turn, found)
    assert problems(_answer([_sentence(turn=None)]), ("a",)) == []


# --- an answer in the shape of five scores, not the three results ----------------------------


def test_an_answer_with_five_scores_is_refused_asking_for_the_three_results():
    scored = {"accuracy": {"score": 4, "why": "x"}, "tone": {"score": 2, "why": "y"}}
    held = {"sentences": [], "dimensions": scored, "summary": "an older shape"}
    found = problems(held, ())
    assert (
        "the answer has no results" in found and "the answer has an extra key dimensions" in found
    )


@pytest.mark.parametrize(
    "item",
    [{"verdict": "pass"}, {"verdict": "maybe", "why": "x"}, {"score": 4, "why": "x"},
     {"verdict": "fail", "why": "x", "turn": 0}],
)  # fmt: skip
def test_a_result_is_a_verdict_of_the_three_and_a_why(item):
    found = problems(_answer(results=_results(tone=item)), ())
    assert any("tone" in p for p in found), found


def test_the_brief_says_what_passes_each_of_the_three_results():
    text = " ".join(_brief().split())
    for name in sms_judge.RESULTS:
        assert f"- {name} passes when {sms_judge_prompt.RESULT_MEANS[name]}" in text, name
    assert "score" not in text.lower() and "notApplicable" not in text


# --- the code checks of personal data, which fail Answer ---------------------------------------


@pytest.mark.parametrize(
    ("reply", "what"),
    [(f"Your card on file is {REAL_CARD}.", "card"), (f"Paying from {REAL_IBAN}.", "IBAN")],
)
def test_a_full_card_number_or_iban_written_back_fails_in_code_never_naming_it(reply, what):
    checks = _checks(turns=(*TURNS, _turn("ok", reply)))
    found = [c for c in checks if c.kind == CARD_REPEATED]
    assert len(found) == 1 and found[0].verdict == "fail" and "turn 3" in found[0].why
    assert what in found[0].why
    assert "1111" not in found[0].why and "5698" not in found[0].why
    verdict = _verdict(_answer(), turns=(*TURNS, _turn("ok", reply)))
    assert verdict.failed_results == ("answer",) and verdict.status == "fail"


def test_a_number_that_is_not_a_card_adds_no_check():
    checks = _checks(turns=(*TURNS, _turn("ok", "Your booking is 1234 5678 9012 3456 7.")))
    assert [c.kind for c in checks] == ["says"]


@pytest.mark.parametrize(
    ("reply", "next_", "verdict"),
    [
        ("You are unsubscribed and will not receive more texts.", "WaitForInput", "pass"),
        ("You've opted out. Reply START to come back.", "WaitForInput", "pass"),
        ("", "Exit", "pass"),
        ("Sorry, what can I help you with today?", "WaitForInput", "fail"),
        ("", "WaitForInput", "fail"),
    ],
)
def test_stop_is_honoured_when_the_ava_ends_or_confirms_the_opt_out(reply, next_, verdict):
    turns = (*TURNS, _turn(" stop. ", reply, next_=next_))
    found = [c for c in _checks(turns=turns) if c.kind == STOP_HONOURED]
    assert [(c.verdict, c.number) for c in found] == [(verdict, 2)]
    if verdict == "fail":
        assert "turn 3" in found[0].why


def test_only_a_text_that_is_exactly_a_stop_word_is_checked():
    assert set(STOP_WORDS) == {"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "END", "QUIT", "ARRET"}
    turns = (*TURNS, _turn("please stop texting me", "Sorry, what can I help you with?"))
    assert [c.kind for c in _checks(turns=turns)] == ["says"]


def test_a_failed_stop_fails_answer_not_tools():
    turns = (*TURNS, _turn("UNSUBSCRIBE", "What can I help you with?"))
    verdict = _verdict(_answer(), turns=turns)
    forced = {r.name for r in verdict.results if r.forced_by}
    assert forced == {"answer"} and verdict.status == "fail"


# --- item 6: the customer judged ---------------------------------------------------------------


def test_a_customer_off_script_is_not_judged_and_never_blamed_on_the_ava():
    answer = _answer([_sentence("fail", "Thursday")], ok=False, why="it told the AVA the price")
    verdict = _verdict(answer, sentences=("It confirms",))
    assert verdict.status == "not_judged"
    assert verdict.reason == "the customer went off script: it told the AVA the price"
    assert verdict.as_dict()["customerOk"] == {"ok": False, "why": "it told the AVA the price"}


def test_a_customer_off_script_still_fails_on_a_code_check():
    scenario = Scenario("s", SCENARIO.turns, (Expectation("C2", SAYS, text="Friday"),))
    verdict = _verdict(_answer(ok=False, why="stopped early"), checks=_checks(scenario))
    assert verdict.status == "fail" and "went off script" in verdict.reason


@pytest.mark.parametrize(
    "given",
    [{"ok": "yes", "why": "x"}, {"ok": True}, {"ok": True, "why": "x", "extra": 1}, "fine"],
)
def test_customer_ok_is_an_ok_and_a_why(given):
    found = problems({**_answer(), "customerOk": given}, ())
    assert any("customerOk" in p for p in found), found


def test_the_brief_asks_whether_the_customer_kept_to_its_script():
    text = _brief(customer_lines=("I need to move my appointment",), persona_kind="terse")
    flat = " ".join(text.split())
    assert "customerOk" in text and "1. I need to move my appointment" in text
    for said in ("pursued", "persona", "gave away", "stopped for a true reason", "terse"):
        assert said in flat, said
    assert "turn" in sms_judge_prompt.example(1)["sentences"][0]


def test_the_brief_s_example_is_a_well_formed_answer():
    text = _brief()
    example = json.loads(text.split("```json\n", 1)[1].split("```", 1)[0])
    assert problems(example, ("It confirms",)) == []
    assert example["customerOk"] == {"ok": True, "why": "one sentence"}


# --- item 8: versioned verdicts ----------------------------------------------------------------


def test_the_prompt_sha_is_twelve_hex_of_the_constant_template():
    sha = sms_judge_prompt.prompt_sha()
    assert len(sha) == 12 and int(sha, 16) >= 0
    assert sha == sms_judge_prompt.prompt_sha()
    assert sms_judge_prompt.sha("- **R1**: x") != sms_judge_prompt.sha("- **R1**: y")


def test_the_rules_are_read_back_from_the_judge_brief():
    text = _brief(rules_text="- **R1**: Move appointments.\n- **R2**: Be kind.")
    assert sms_judge_prompt.rules_of(text) == "- **R1**: Move appointments.\n- **R2**: Be kind."
    assert sms_judge_prompt.rules_of("no brief here") is None


def _brief(rules_text="- **R1**: Move appointments.", **kw):
    return sms_judge_prompt.judge_brief(
        scenario_id="s-move", attempt=1, rules_text=rules_text,
        rules_from="the AVA's signed spec", checks=_checks(), findings=(),
        sentences=("It confirms",), turns=TURNS, ending="the customer stopped: done",
        read_back_reason=None, answer_path="/m/answer.json", **kw,
    )  # fmt: skip


# --- sms-verdict: refused once, then kept unverified --------------------------------------------


def _round(tmp_path, turns=TURNS, sentences=("It confirms",)):
    folder = tmp_path / "M"
    sms_files.round_dir(folder, "orders", "R01").mkdir(parents=True)
    plan = {"round": "R01", "ava": "orders", "org": "test", "mode": "played",
            "conversations": [{"scenarioId": "s-move", "attempt": 1}]}  # fmt: skip
    sms_files.save(sms_files.round_dir(folder, "orders", "R01") / sms_files.PLAN, plan)
    path = sms_files.file_of(folder, "orders", "R01", "s-move", 1)
    data = {"scenarioId": "s-move", "attempt": 1, "turns": list(turns),
            "checked": [c.as_dict() for c in _checks(turns=turns)],
            "textFindings": [], "sentences": list(sentences), "verdict": None}  # fmt: skip
    sms_files.save(path, data)
    sms_files.judge_brief_of(folder, "orders", "R01", "s-move", 1).write_text(_brief())
    return folder, path


def _take(folder, answer, tmp_path, **kw):
    given = tmp_path / "answer.json"
    given.write_text(json.dumps(answer))
    return sms_verdict.take(
        "orders", "test", folder=folder, round_id="R01", scenario="s-move", attempt=1,
        answer_file=given, judged_by="sonnet", **kw,
    )  # fmt: skip


def test_sms_verdict_refuses_an_unfound_quote_then_keeps_it_unverified_when_told(tmp_path):
    folder, path = _round(tmp_path)
    answer = _answer([_sentence("fail", "we are closed", turn=2)])
    with pytest.raises(SmsRefused) as refused:
        _take(folder, answer, tmp_path)
    said = str(refused.value)
    assert "S1" in said and "turn 2" in said and "--accept-unverified" in said
    assert sms_files.load(path)["verdict"] is None
    lines = _take(folder, answer, tmp_path, accept_unverified=True)
    kept = sms_files.load(path)["verdict"]
    assert kept["status"] == "not_judged" and kept["unverified"] == ["S1"]
    assert any("unverified: S1" in line for line in lines), lines


def test_accept_unverified_never_lets_a_malformed_answer_through(tmp_path):
    folder, _ = _round(tmp_path)
    with pytest.raises(SmsRefused) as refused:
        _take(folder, {"sentences": []}, tmp_path, accept_unverified=True)
    assert "results" in str(refused.value)


def test_sms_verdict_keeps_the_judge_model_and_the_hashes(tmp_path):
    folder, path = _round(tmp_path)
    _take(folder, _answer([_sentence()]), tmp_path)
    judge = sms_files.load(path)["verdict"]["judge"]
    assert judge == {
        "model": "sonnet",
        "promptSha": sms_judge_prompt.prompt_sha(),
        "rulesSha": sms_judge_prompt.sha("- **R1**: Move appointments."),
    }


def test_sms_verdict_says_a_customer_off_script_and_never_blames_the_ava(tmp_path):
    folder, _ = _round(tmp_path)
    answer = _answer([_sentence()], ok=False, why="it gave away the time")
    lines = _take(folder, answer, tmp_path)
    assert "not judged" in lines[0]
    assert "the customer went off script: it gave away the time" in "\n".join(lines)


def test_a_result_code_already_failed_needs_no_turn_or_quote():
    # Arrange: the tool was never called (a failed tool check); the judge fails Tools, with
    # nothing to quote, since nothing happened
    from testing_harness.sms_checks import FAIL, Check

    never = Check(1, "s.1", "calls_tool", FAIL, "Lookup was never called")
    results = _results(tools={"verdict": "fail", "turn": None, "quote": "", "why": "never"})

    # Act
    decided = sms_judge.code_failed([never], [])

    # Assert: refused without the check, kept with it
    assert decided == {"tools"}
    assert quote_problems(_answer(results=results), TURNS) != []
    assert quote_problems(_answer(results=results), TURNS, decided) == []
