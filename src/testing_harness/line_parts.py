"""The small pieces a record's plain line is built from (voice_lines): a count, an amount of
money, a list's texts, a plural s, a capital letter, and a run's recorded reason. A leaf: it
imports nothing of this tool."""

from __future__ import annotations

import math


def texts(value: object, keep: bool = False) -> list:
    """The items of a list, leaving out empty ones (all of them, with `keep`)."""
    if not isinstance(value, list):
        return []
    return list(value) if keep else [str(item) for item in value if item]


def whole(value: object) -> int | None:
    """A count of zero or more, else None."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def usd(value: object) -> float | None:
    """An amount of money of zero or more, else None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def plural(count: int) -> str:
    return "" if count == 1 else "s"


def cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def reason(found: dict, fallback: str) -> str:
    """A run's recorded reason, with the problems a plan listed, as one line."""
    problems = texts(found.get("problems"))
    said = str(found.get("reason") or fallback).removesuffix(".")
    return said + (f": {'; '.join(problems)}" if problems else "")
