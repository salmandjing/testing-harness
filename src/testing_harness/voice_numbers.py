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
from testing_harness.voice_cli import VoiceCliError, VoiceRefused, VoiceRunner

NUMBERS = tuple(f"+44207946012{digit}" for digit in range(10))
_RANGE = f"{NUMBERS[0]} to {NUMBERS[-1]}"
OURS = "this project's line: voice-cleanup removes it"
NOT_OURS = "not this project's: another project's line, or one left behind"
HIDDEN = (
    "not this project's, in a division these credentials cannot see (found by the number's DID "
    "assignment): another project's line, or one left behind"
)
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


def said(session: Session, owned: Collection[str], cli: VoiceRunner | None = None) -> list[str]:
    """How many of the ten numbers are free in the session's org, then the route on each one in
    use and whether it is this project's (`owned`: the ids it made). With `cli`, the numbers'
    DID assignments too: Genesys lists only the routes in divisions the credentials' roles cover,
    and a DID's assignment is org-wide (seen 2026-12-11). A failed read says so and stops
    nothing."""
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
    note = _hidden(cli, taken) if cli is not None else None
    lines = [free_line(len(NUMBERS) - len(taken), session.org)]
    for number in sorted(taken):
        route = taken[number]
        whose = OURS if route.get("id") in owned else HIDDEN if route.get("hidden") else NOT_OURS
        lines.append(
            f"  in use: {number} by call route {route.get('name') or '(no name)'} "
            f"({route.get('id')}): {whose}"
        )
    if any(route.get("id") not in owned for route in taken.values()):
        lines.append(NOT_OURS_FIX)
    return lines + ([note] if note else [])


def _hidden(cli: VoiceRunner, taken: dict[str, dict]) -> str | None:
    """Adds to `taken` each test number whose DID is assigned to a route the listing did not
    show; returns why the DIDs could not be read, or None."""
    try:
        answer = cli.run("gc-telephony", "list", "--resource", "did", "--all")
    except (VoiceRefused, VoiceCliError) as exc:
        return f"  The numbers' DID assignments were not read ({exc}): a route in another division may hold one."  # noqa: E501
    for did in answer.get("entities") or []:
        if not isinstance(did, dict) or did.get("phoneNumber") not in NUMBERS:
            continue
        owner = did.get("owner") if isinstance(did.get("owner"), dict) else {}
        owner_id = owner.get("id") or did.get("owner.id")
        if did.get("ownerType") != "IVR_CONFIG" or not owner_id:
            continue
        if did["phoneNumber"] not in taken:
            name = owner.get("name") or did.get("owner.name")
            taken[did["phoneNumber"]] = {"id": owner_id, "name": name, "hidden": True}
    return None


def blocked_reason(detail: str) -> str:
    """dialin-setup's reason for a blocked number, without the --number way out this tool does
    not offer; when every test number is taken, how to free one."""
    if "every spare fictional number" in detail:
        return ALL_TAKEN
    return _NUMBER_OPTION.sub("", detail).rstrip(" ;.") or detail
