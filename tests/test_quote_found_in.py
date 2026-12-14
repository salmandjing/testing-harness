"""The quote check's matcher (sms_judge.found_in, used by SMS and voice): a judge's quote is found
in what the AVA said when its words are there in order, spacing, case, quote marks and the
punctuation at the ends of a quote (or of each part around "...") set aside."""

import pytest

from testing_harness.sms_judge import found_in

SAID = "Je comprends. Quel jour vous conviendrait pour cet appel?"


@pytest.mark.parametrize(
    "quote",
    [
        "Quel jour vous conviendrait?",  # shortened, with the question mark kept
        "«Quel jour vous conviendrait ?»",
        "Je comprends... pour cet appel.",
        "quel jour vous conviendrait pour cet appel",
    ],
)
def test_a_shortened_quote_is_found_whatever_punctuation_closes_it(quote):
    assert found_in(quote, SAID)


@pytest.mark.parametrize(
    "quote",
    [
        "Quel jour vous convient?",  # words the AVA did not say
        "pour cet appel... Quel jour",  # its words out of order
        "?",
    ],
)
def test_a_quote_whose_words_are_not_there_in_order_is_not_found(quote):
    assert not found_in(quote, SAID)
