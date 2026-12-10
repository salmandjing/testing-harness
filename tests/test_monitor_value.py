"""Value: two figures you record with `facts`. From a person's call and an AVA's call, per
window: saved = the calls the AVA finished at a person's cost, less every call at an AVA's, and
what each 1 spent on the AVA would have cost with a person. Exact decimals rounded half up, no
currency unless one is recorded, and the command that records a figure that is missing."""

from testing_harness.monitor_status import share
from testing_harness.monitor_value import value

COSTS = {"costPerPersonCall": "6.50", "costPerAvaCall": "0.40"}


def _kpis(finished, calls):
    return {"calls": calls, "finished": share(finished, calls)}


def test_saved_is_the_finished_calls_at_a_persons_cost_less_every_call_at_an_avas():
    assert value(_kpis(15, 23), COSTS) == {
        "personCost": "6.50",
        "avaCost": "0.40",
        "currency": None,
        "finished": 15,
        "calls": 23,
        "saved": "88.30",  # 15 x 6.50 = 97.50, less 23 x 0.40 = 9.20
        "perUnit": "10.6",  # 97.50 / 9.20 = 10.597...
        "formula": (
            "Saved = 15 calls the AVA finished x 6.50 a person's call - 23 calls x 0.40 an AVA's "
            "call = 88.30. For each 1 spent on the AVA, the calls it finished would have cost 10.6 "
            "with a person."
        ),
    }


def test_saved_rounds_half_up_to_cents_and_per_unit_to_one_place():
    out = value(_kpis(21, 21), {"costPerPersonCall": "0.225", "costPerAvaCall": "0.1"})
    assert out["saved"] == "2.63"  # 4.725 - 2.1 = 2.625: a float rounds it to even, 2.62
    assert out["perUnit"] == "2.3"  # 2.25: to even it would be 2.2


def test_saved_less_than_nothing_keeps_its_sign_and_is_said_in_plain_words():
    """Never "Saved = -1.50"."""
    out = value(_kpis(1, 20), COSTS)
    assert (out["saved"], out["perUnit"]) == ("-1.50", "0.8")  # 6.50 against 20 x 0.40 = 8.00
    assert out["formula"] == (
        "The AVA's calls cost 1.50 more than the calls it finished would have cost a person (20 "
        "calls x 0.40 an AVA's call, against 1 call the AVA finished x 6.50 a person's call). For "
        "each 1 spent on the AVA, the calls it finished would have cost 0.8 with a person."
    )
    assert "Saved =" not in out["formula"]


def test_per_unit_is_not_given_when_the_avas_calls_cost_nothing():
    free = value(_kpis(3, 20), {"costPerPersonCall": "5", "costPerAvaCall": "0"})
    assert (free["saved"], free["perUnit"]) == ("15.00", None)
    assert "For each" not in free["formula"]


def test_under_20_calls_there_is_no_estimate_only_the_calls_of_the_20_it_needs():
    """No estimate from 9 calls."""
    assert value(_kpis(2, 9), COSTS) == {
        "personCost": "6.50",
        "avaCost": "0.40",
        "currency": None,
        "calls": 9,
        "tooFew": {"calls": 9, "of": 20},
        "said": "too few calls for an estimate (9 of 20)",
    }
    assert value(_kpis(0, 0), COSTS)["said"] == "too few calls for an estimate (0 of 20)"


def test_a_figure_no_estimate_can_use_is_said_never_raised_and_never_echoed():
    huge = "9" * 29
    out = value(_kpis(20, 20), {"costPerPersonCall": huge, "costPerAvaCall": "0.40"})
    assert out == {
        "unusable": ["costPerPersonCall"],
        "said": "the cost figures cannot be used",
        "how": "facts --cost-per-person-call <number>",
    }
    words = value(_kpis(20, 20), {**COSTS, "costCurrency": "pounds of gold"})
    assert (words["unusable"], words["said"]) == (
        ["costCurrency"],
        "the cost figures cannot be used",
    )
    assert "gold" not in str(words)
    # an arithmetic the decimals cannot hold is caught, never a crash of the snapshot
    big = value(_kpis(10**30, 10**30), COSTS)
    assert (big["unusable"], big["said"]) == ([], "the cost figures cannot be used")


def test_with_a_cost_missing_the_value_names_it_and_the_command_that_records_it():
    assert value(_kpis(1, 2), {}) == {
        "missing": ["costPerPersonCall", "costPerAvaCall"],
        "how": "facts --cost-per-person-call <number> --cost-per-ava-call <number>",
    }
    assert value(_kpis(1, 2), {"costPerAvaCall": "0.40"}) == {
        "missing": ["costPerPersonCall"],
        "how": "facts --cost-per-person-call <number>",
    }


def test_no_currency_is_said_unless_one_is_recorded():
    bare = value(_kpis(15, 23), COSTS)
    assert bare["currency"] is None
    assert not any(sign in bare["formula"] for sign in "$€£")
    named = value(_kpis(15, 23), {**COSTS, "costCurrency": "EUR"})
    assert named["currency"] == "EUR"
    assert named["formula"] == (
        "Saved = 15 calls the AVA finished x 6.50 EUR a person's call - 23 calls x 0.40 EUR an "
        "AVA's call = 88.30 EUR. For each 1 EUR spent on the AVA, the calls it finished would have "
        "cost 10.6 EUR with a person."
    )


def test_the_value_never_changes_what_it_was_given():
    given, account = _kpis(15, 23), dict(COSTS)
    before = (repr(given), repr(account))
    value(given, account)
    assert (repr(given), repr(account)) == before


def test_one_call_is_said_as_one_call():
    formula = value(_kpis(1, 20), {**COSTS, "costPerPersonCall": "10"})["formula"]
    assert formula.startswith("Saved = 1 call the AVA finished x 10 a person's call - 20 calls x")
