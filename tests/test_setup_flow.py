"""Setup with fewer questions (2026-12-11, two first-time users): the project's brand comes from
the AVA once it is named, not from a question asked before anything is known; and naming an AVA
reads back what it is about, when it was published, and what each tool asks the caller for, so
the test set can ask for those values. The org is a fake (fixtures/voice/voice_kit.py)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))

from dataclasses import replace

import pytest
from voice_kit import AT, Org_, _project, _session

from testing_harness import brand, cli
from testing_harness.project import load
from testing_harness.voice_only import name

AGENT = "aaaaaaaa-0000-4000-8000-0000000000a1"


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("You are Ava, CareFirst Health's virtual assistant on the phone.", "CareFirst Health"),
        (
            "You are the virtual assistant for Woodgrove Pet Clinics. Be kind.",
            "Woodgrove Pet Clinics",
        ),
        (
            "You are Max, the voice agent at Contoso Bank & Trust, helping callers.",
            "Contoso Bank & Trust",
        ),
        ("You help callers move appointments.", None),
        ("You are an agent for Healthcare members.", None),
        ("You are the Customer's agent for billing.", None),
        ("You are the assistant for Acme's customers.", "Acme"),
        (
            "You are iA Financial Group's virtual agent (« l'agent virtuel » in French).",
            "iA Financial Group",
        ),
        ("You are the voice agent for eBay Motors.", "eBay Motors"),
        ("You are Kai, the assistant of nA Travel.", "nA Travel"),
        ("", None),
    ],
)
def test_the_brand_is_read_from_the_avas_role(role, expected):
    assert brand.from_role(role) == expected


def test_a_project_starts_without_a_brand(tmp_path):
    # Act
    code = cli.main([str(tmp_path / "ASCENSION" / "project.json"), "start"])

    # Assert
    assert code == 0
    assert load(tmp_path / "ASCENSION" / "project.json").brand == ""


def test_naming_an_ava_fills_the_brand_from_its_role_when_none_was_given(tmp_path):
    # Arrange
    org = Org_(role="You are Ava, CareFirst Health's virtual assistant on the phone.")
    project = replace(_project(), brand="")

    # Act
    after, lines = name(project, "reschedule", _session(org, tmp_path), AGENT, at=AT)

    # Assert
    assert after.brand == "CareFirst Health"
    assert any(
        "callers think they phone CareFirst Health (from its role)" in line for line in lines
    )


def test_a_brand_already_given_is_kept(tmp_path):
    org = Org_(role="You are Ava, CareFirst Health's virtual assistant.")

    after, _ = name(replace(_project(), brand="Acme"), "a", _session(org, tmp_path), AGENT, at=AT)

    assert after.brand == "Acme"


def test_naming_an_ava_says_what_each_tool_asks_the_caller_for_and_when_it_was_published(
    tmp_path,
):
    # Arrange: the test set needs a test value for each thing a caller gives a tool (2026-12-11:
    # "does it have my SSN verification so it can run this properly?")
    org = Org_(tools=("verify_patient", "find_slots"),
               tool_inputs={"verify_patient": ("last_name", "ssn_last_four")})  # fmt: skip

    # Act
    _, lines = name(replace(_project(), brand="Acme"), "a", _session(org, tmp_path), AGENT, at=AT)

    # Assert
    said = "\n".join(lines)
    assert "  what callers give its tools: verify_patient (last_name, ssn_last_four)" in said
    assert "published 2026-12-08" in said
