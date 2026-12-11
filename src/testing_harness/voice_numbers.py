"""The ten fictional test numbers a test line can take, and the call route on each one in use.

Each test line needs a number of its own, and the bundled dialin-setup takes the first free one of
ten fictional UK drama numbers, +442079460120 to +442079460129, in a one-number DID pool of its
own (dialin-setup.js SPARE_DIAL_IN_NUMBERS). So an org has room for ten test lines, across every
project that tests in it, and a line left behind by a project no longer here holds its number
until someone removes it (seen 2026-12-11: six of ten taken, two by lines no project here knew).
voice-reuse names each number in use with its route, and whether this project made it.

Reads the org's call routes only; writes nothing."""

from __future__ import annotations

import re
from collections.abc import Collection

from testing_harness.harness.client import HarnessError
from testing_harness.session import Session

NUMBERS = tuple(f"+44207946012{digit}" for digit in range(10))
_RANGE = f"{NUMBERS[0]} to {NUMBERS[-1]}"
OURS = "this project's line: voice-cleanup removes it"
NOT_OURS = "not this project's: another project's line, or one left behind"
NOT_OURS_FIX = (
    "  A line that is not this project's is removed by the project that made it (voice-cleanup), "
    "or by a person in Genesys Cloud."
)
ALL_TAKEN = (
    f"all ten fictional test numbers ({_RANGE}) are on call routes already, and each test line "
    "needs one of its own: voice-reuse names the route on each. Removing a line no longer needed "
    "frees its number (voice-cleanup in the project that made it)"
)
# dialin-setup's way out names a --number option this tool does not have
_NUMBER_OPTION = re.compile(r";?\s*pick (?:another fictional number|one) with --number.*\Z", re.S)


def free_line(free: int, org: str) -> str:
    return (
        f"Test numbers: {free} of the 10 fictional numbers ({_RANGE}) are free in {org}; each "
        "test line takes one."
    )


def said(session: Session, owned: Collection[str]) -> list[str]:
    """How many of the ten numbers are free in the session's org, then the route on each one in
    use and whether it is this project's (`owned`: the ids it made). A failed read says so and
    stops nothing."""
    try:
        answer = session.invoke("list_call_routes", {})
    except HarnessError as exc:
        return [f"Test numbers: not read ({exc})"]
    taken: dict[str, dict] = {}
    for route in answer.get("routes") or []:
        if not isinstance(route, dict):
            continue
        for number in route.get("numbers") or []:
            if number in NUMBERS:
                taken.setdefault(number, route)
    lines = [free_line(len(NUMBERS) - len(taken), session.org)]
    for number in sorted(taken):
        route = taken[number]
        whose = OURS if route.get("id") in owned else NOT_OURS
        lines.append(
            f"  in use: {number} by call route {route.get('name') or '(no name)'} "
            f"({route.get('id')}): {whose}"
        )
    if any(route.get("id") not in owned for route in taken.values()):
        lines.append(NOT_OURS_FIX)
    return lines


def blocked_reason(detail: str) -> str:
    """dialin-setup's reason for a blocked number, without the --number way out this tool does
    not offer; when every test number is taken, how to free one."""
    if "every spare fictional number" in detail:
        return ALL_TAKEN
    return _NUMBER_OPTION.sub("", detail).rstrip(" ;.") or detail
