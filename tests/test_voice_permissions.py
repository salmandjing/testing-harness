"""The voice scan checks the OAuth client's permissions for the whole voice lifecycle (setting the
test line up, a test, turning it off) before anything is written. On 2026-12-11 a setup stopped
halfway on a missing routing:callRoute:add, and another client held its call-route permissions
in one division only, so a route in the home division was invisible and its test number looked
free. The org is a fake (fixtures/voice/voice_kit.py); its answer is check_voice_access's."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))

from voice_kit import Org_, _session

from testing_harness import voice_scan
from testing_harness.harness.client import HarnessError
from testing_harness.org.permissions import grants, table, voice

STAGES = ["voice setup", "voice test", "voice cleanup"]


def _need(permission: str, stage: str) -> dict:
    return {"permissions": [permission], "tools": [stage]}


def _answer(missing=(), elsewhere=(), division="Home") -> dict:
    return {
        "permissions": {
            "ready": not missing and not elsewhere,
            "missing": list(missing),
            "elsewhere": list(elsewhere),
            "division": division,
            "unstated": ["IMPORT a flow (the Archy job creates and publishes it)"],
        }
    }


def _check(tmp_path, answer) -> tuple[bool, str]:
    ok, line, _ = voice_scan._permissions(_session(Org_(access=answer), tmp_path))
    return ok, line


def test_a_client_that_holds_everything_is_ok(tmp_path):
    ok, line = _check(tmp_path, _answer())

    assert ok and line.startswith("ok: the OAuth client holds the permissions voice testing")


def test_each_missing_permission_is_named_with_the_part_that_needs_it(tmp_path):
    # Act
    ok, line = _check(
        tmp_path,
        _answer(missing=[_need("routing:callRoute:add", "voice setup"),
                         _need("routing:callRoute:delete", "voice cleanup")]),
    )  # fmt: skip

    # Assert
    assert not ok and line.startswith("missing: ")
    assert "routing:callRoute:add (to set the test line up)" in line
    assert "routing:callRoute:delete (to turn it off)" in line


def test_a_permission_held_only_in_another_division_is_named_with_why_it_matters(tmp_path):
    # Arrange: the 2026-12-11 role, granted in one division, not the one the line goes in
    elsewhere = [{**_need("routing:callRoute:view", "voice setup"), "divisions": ["Pod2"]}]

    # Act
    ok, line = _check(tmp_path, _answer(elsewhere=elsewhere))

    # Assert
    assert not ok
    assert "routing:callRoute:view is held only in Pod2, not in Home" in line
    assert "cannot see" in line


def test_a_failed_read_of_the_permissions_stops_nothing(tmp_path):
    ok, line = _check(tmp_path, HarnessError("check_voice_access: timed out"))

    assert ok and "not checked" in line


def test_the_voice_table_covers_the_three_parts_and_claims_nothing_unstated():
    held = table.load(voice.FILE)

    needed = grants.required(held, STAGES)

    assert needed["tools"] == STAGES
    flat = {p for need in needed["needed"] for p in need["permissions"]}
    assert {"routing:callRoute:add", "routing:callRoute:view", "telephony:plugin:all"} <= flat
    assert "IMPORT a flow (the Archy job creates and publishes it)" in needed["unstated"]
