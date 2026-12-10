"""What a client holds, asked of Genesys itself, set against what a set of tools needs.

The table says what each tool needs (`needs`). Genesys says, for one permission, the divisions
the calling client holds it in (GET /api/v2/authorization/divisionspermitted/paged/me): every
division for a permission that is not held per division, the granted ones for one that is, none
when the client lacks it. That answer already counts the client's roles, wildcards and
conditions, so nothing about them is worked out here. All three reads need no permission, so
the check runs on a client that can do nothing else.

A need is met in one division: the one the credentials file names (`Flow division:`), or the
org's home division when it names none. Held, but only in other divisions, is its own finding
(`elsewhere`): the fix is a grant in that division or the line in the file, not a new
permission.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

from testing_harness.org.permissions.table import Table

EVERY_TOOL = "*"
_PAGE_LIMIT = 50  # pages of 100 divisions: no org comes near it
_AT_ONCE = 4  # reads in flight at a time


class AccessApi(Protocol):
    async def get_subject(self) -> dict: ...
    async def list_divisions(self, page: int) -> dict: ...
    async def divisions_permitted(self, permission: str, page: int) -> dict: ...


@dataclass(frozen=True)
class Need:
    """One thing a client must hold: a permission, or any one of several."""

    permissions: tuple[str, ...]
    tools: tuple[str, ...]

    def to_dict(self) -> dict:
        return {"permissions": list(self.permissions), "tools": list(self.tools)}


def tool_names(table: Table, tools: list[str]) -> list[str]:
    """The tools asked about, in order, once each: `["*"]` is every registered tool. ValueError
    names a tool that is not registered."""
    if list(tools) == [EVERY_TOOL]:
        return sorted(table.tools)
    unknown = sorted(set(tools) - set(table.tools))
    if unknown:
        raise ValueError(
            f'unknown tool(s) {", ".join(unknown)}: name registered tools, or ["*"] for all'
        )
    return list(dict.fromkeys(tools))


def needs(table: Table, tools: list[str]) -> list[Need]:
    """What the tools need, each need once with the tools that need it. An operation Genesys
    marks ANY is one need met by any of its permissions; it is left out when one of them is
    needed outright, since holding that one meets it."""
    found: dict[tuple[str, ...], set[str]] = {}
    for tool in tools:
        for operation in table.of(tool):
            if not operation.permissions:
                continue
            groups = (
                [operation.permissions] if operation.any else [(p,) for p in operation.permissions]
            )
            for group in groups:
                found.setdefault(tuple(sorted(group)), set()).add(tool)
    outright = {group[0] for group in found if len(group) == 1}
    return [
        Need(group, tuple(sorted(users)))
        for group, users in sorted(found.items())
        if len(group) == 1 or not outright.intersection(group)
    ]


def unstated(table: Table, tools: list[str]) -> list[str]:
    """The tools' operations no source states a permission for."""
    return sorted({op.key for tool in tools for op in table.of(tool) if not op.stated})


def required(table: Table, tools: list[str]) -> dict:
    """What a client must hold for the tools, from the table alone: no org is read."""
    names = tool_names(table, tools)
    return {
        "tools": names,
        "needed": [need.to_dict() for need in needs(table, names)],
        "unstated": unstated(table, names),
        "descriptionRead": table.read,
    }


async def _pages(read) -> list[dict]:
    items: list[dict] = []
    for page in range(1, _PAGE_LIMIT + 1):
        body = await read(page)
        items += body.get("entities") or []
        if page >= int(body.get("pageCount") or 1):
            break
    return items


async def _held(api: AccessApi, permissions: list[str]) -> dict[str, list[str]]:
    """Each permission's divisions, by name, as Genesys answers for the calling client."""
    gate = asyncio.Semaphore(_AT_ONCE)

    async def one(permission: str) -> tuple[str, list[str]]:
        async with gate:
            rows = await _pages(lambda page: api.divisions_permitted(permission, page))
        return permission, sorted(str(row.get("name")) for row in rows if row.get("name"))

    return dict(await asyncio.gather(*(one(p) for p in permissions)))


def _roles(subject: dict) -> list[dict]:
    """The client's roles, each with the divisions it is granted in."""
    by_role: dict[str, set[str]] = {}
    for grant in subject.get("grants") or []:
        role = (grant.get("role") or {}).get("name")
        division = (grant.get("division") or {}).get("name")
        if role:
            by_role.setdefault(str(role), set()).update([str(division)] if division else [])
    return [{"role": role, "divisions": sorted(where)} for role, where in sorted(by_role.items())]


async def check(api: AccessApi, table: Table, tools: list[str], division: str | None) -> dict:
    """What the calling client lacks for the tools. `division` is the one the credentials file
    names, or None. Read-only: three kinds of GET, none of which needs a permission."""
    names = tool_names(table, tools)
    wanted = needs(table, names)
    held = await _held(api, sorted({p for need in wanted for p in need.permissions}))
    rows = await _pages(api.list_divisions)
    every = sorted(str(row.get("name")) for row in rows if row.get("name"))
    home = next((str(row.get("name")) for row in rows if row.get("homeDivision")), None)

    where = {need: sorted({d for p in need.permissions for d in held[p]}) for need in wanted}
    # held somewhere, not everywhere: a permission Genesys grants per division
    per_division = [need for need in wanted if where[need] and set(where[need]) < set(every)]
    fits = sorted(set(every).intersection(*(where[need] for need in per_division)))
    known = division is None or division in every or not every
    suggested: list[str] = []
    build = division or home
    if division is None and per_division and home not in fits and fits:
        # No division named, and home does not hold them: the ones that do are the choice. Every
        # per-division need is held in each of them, so nothing is held elsewhere than there.
        suggested = fits
        build = fits[0]

    missing = [need for need in wanted if not where[need]]
    # A division the org does not have judges nothing: the line is wrong, not the client.
    judged = build if known else None
    elsewhere = [need for need in wanted if where[need] and judged and judged not in where[need]]
    reached = sorted({d for need in per_division for d in where[need]})
    named = None if len(suggested) > 1 else build
    return {
        "tools": names,
        "needed": [need.to_dict() for need in wanted],
        "missing": [need.to_dict() for need in missing],
        "elsewhere": [{**need.to_dict(), "divisions": where[need]} for need in elsewhere],
        "division": named,
        "divisionSet": division is not None,
        "divisionKnown": known,
        "suggestedDivisions": suggested,
        "divisions": every,
        "perDivision": {"needed": len(per_division), "divisions": reached},
        "roles": _roles(await api.get_subject()),
        "unstated": unstated(table, names),
        "descriptionRead": table.read,
        "ready": not missing and not elsewhere and not suggested and known,
    }
