"""Which AVA version an SMS test's texts reached (sms_versions): what each conversation's session
ran, named in place of the version the round expected, and said when the two differ."""

from testing_harness import sms_versions


def _files(*versions):
    return [{"readBack": {"avaVersion": v}} if v else {"readBack": None} for v in versions]


def test_the_versions_reached_are_counted_and_a_conversation_not_read_back_counts_for_none():
    assert sms_versions.reached([*_files("41.0", "41.0", None, "42.0"), {}]) == {
        "41.0": 2,
        "42.0": 1,
    }


def test_the_version_named_is_what_the_texts_reached_else_the_expected_one():
    assert sms_versions.label("42.0", {"41.0": 20}) == "41.0"
    assert sms_versions.label("42.0", {"41.0": 2, "42.0": 1}) == "41.0 and 42.0"
    assert sms_versions.label("42.0", {}) == "42.0"
    assert sms_versions.label(None, {}) is None


def test_texts_that_all_reached_another_version_say_the_expected_one_was_not_tested():
    assert sms_versions.note("42.0", {"41.0": 20}) == (
        "The texts reached version 41.0 of the AVA, though version 42.0 was its ready version "
        "when the test was set up, so version 42.0 was not tested."
    )


def test_texts_that_reached_several_versions_say_how_many_reached_each():
    assert sms_versions.note("42.0", {"41.0": 1, "42.0": 3}) == (
        "The texts reached version 41.0 in 1 conversation and version 42.0 in 3; version 42.0 "
        "was the AVA's ready version when the test was set up."
    )


def test_no_note_when_the_texts_reached_the_expected_version_or_nothing_was_read_back():
    assert sms_versions.note("42.0", {"42.0": 20}) is None
    assert sms_versions.note("42.0", {}) is None
    assert sms_versions.note(None, {"41.0": 3}) is None


def test_a_version_written_two_ways_is_one_version():
    assert sms_versions.reached(_files("3", "3.0")) == {"3": 2}
    assert sms_versions.note("3.0", {"3": 20}) is None
    assert sms_versions.note("42", {"41.0": 3}) is not None
