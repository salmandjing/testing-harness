"""The checks for values that go into an API path (genesys.ids): a value passes only when it is
exactly an id, a plain segment or a version number; a trailing newline included."""

import pytest

from testing_harness.org.genesys.ids import data_action_id, path_id, path_segment, path_version

UUID = "1a2b3c4d-0000-4000-8000-000000000001"
ACTION = f"custom_-_{UUID}"


def test_each_check_passes_its_own_shape():
    assert path_id(UUID) == UUID
    assert path_segment("custom_-_abc-1") == "custom_-_abc-1"
    assert path_version("3.0") == "3.0"
    assert data_action_id(ACTION) == ACTION
    assert data_action_id(f"salesforce-actions_-_{UUID}")  # another family's prefix


@pytest.mark.parametrize(
    ("check", "value"),
    [
        (path_id, UUID + "\n"),
        (path_segment, "abc\n"),
        (path_version, "3.0\n"),
        (path_segment, "../flows"),
        (path_id, "not-a-uuid"),
        (path_version, "3.x"),
        (data_action_id, ACTION + "\n"),
        (data_action_id, UUID),
        (data_action_id, "custom_-_abc"),
        (data_action_id, f"../../users/{UUID}#"),
        (data_action_id, f"custom_-_{UUID}/execute"),
        (data_action_id, f"cu%73tom_-_{UUID}"),
    ],
)
def test_anything_else_is_refused_a_trailing_newline_included(check, value):
    with pytest.raises(ValueError):
        check(value)
