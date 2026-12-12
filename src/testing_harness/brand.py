"""Who callers think they phone, read from the AVA itself.

Setup used to ask for the brand before anything was known about the AVA, and first-time users
answered "test" (seen twice on 2026-12-11). An AVA's role nearly always names the company in the
first sentence: "You are Ava, BlueHeron Health's virtual assistant", "the virtual assistant for
Woodgrove Pet Clinics". Read it from there once the AVA is named; when the role names none, the
brand stays empty and the test set's own `company` names who the caller phones. Pure."""

from __future__ import annotations

import re

# A capitalised word, or one like "iPhone" or "eBay" (a lower-case letter, then a capital), never
# begun inside another word ("iPhone" is not "Phone").
_WORD = r"(?:[A-Z]|[a-z][A-Z])[\w&'-]*"
_NAME = r"(?<![\w&'-])(" + _WORD + r"(?:\s+(?:" + _WORD + r"|of|and|&|the)){0,5})"
_ROLE = r"(?:virtual |digital |AI |voice |automated |friendly |phone )*(?:assistant|agent|receptionist|concierge)"  # noqa: E501
_PATTERNS = (
    re.compile(_NAME + r"(?:'s|’s)\s+" + _ROLE),
    re.compile(_ROLE + r"\s+(?:for|at|of|with)\s+" + _NAME),
)


# Words that name who the AVA serves or what it does, not a company ("an agent for Healthcare
# members", "the Customer's agent"): a match made only of these is no brand.
_GENERIC = frozenset(
    "a an the our your their customer customers member members user users caller callers "
    "patient patients client clients guest guests healthcare health billing support sales "
    "service services company team".split()
)


def from_role(role: str | None) -> str | None:
    """The company the role names as the AVA's own, or None."""
    for pattern in _PATTERNS:
        match = pattern.search(role or "")
        if not match:
            continue
        found = re.sub(r"(?:'s|\u2019s)\Z", "", match.group(1).strip())
        found = re.sub(r"\s+(?:of|and|&|the)\Z", "", found).strip()
        if found and not all(word.lower() in _GENERIC for word in found.split()):
            return found
    return None
