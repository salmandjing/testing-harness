"""Which AVA version an SMS test's texts reached.

A round names the version it expects: the AVA's ProductionReady version when sms-target set the
test up. Each conversation's read-back names the version its session actually ran
(readBack.avaVersion). A bot flow can reach an older version than the one published, so a report
names what the texts reached and says so when it is not what was expected. Pure."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation


def is_number(version: str) -> bool:
    """Whether a version is a number ("41.0"), not a word such as "latest"."""
    try:
        Decimal(version)
    except InvalidOperation:
        return False
    return True


def same(version: str) -> str:
    """A version as it compares: "3", "3.0" and "3.00" are one version."""
    try:
        return format(Decimal(version).normalize(), "f")
    except InvalidOperation:
        return version


def reached(files: Iterable[Mapping]) -> dict[str, int]:
    """Each version the conversations' sessions ran, with how many ran it, in first-seen order
    and as first written ("3" and "3.0" are one); a conversation never read back counts for
    none."""
    counts: dict[str, int] = {}
    named: dict[str, str] = {}  # each version as it compares, by how it was first written
    for data in files:
        back = data.get("readBack") if isinstance(data, Mapping) else None
        version = back.get("avaVersion") if isinstance(back, Mapping) else None
        if isinstance(version, str | int | float) and str(version).strip():
            written = str(version).strip()
            key = named.setdefault(same(written), written)
            counts[key] = counts.get(key, 0) + 1
    return counts


def _joined(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def label(expected: object, counts: Mapping[str, int]) -> str | None:
    """The version a report names: what the texts reached ("41.0", "41.0 and 42.0"), else the
    expected one; None when there is neither."""
    if counts:
        return _joined(list(counts))
    held = str(expected or "").strip()
    return held or None


def note(expected: object, counts: Mapping[str, int]) -> str | None:
    """One sentence when what the texts reached is not the expected version; None when it is, when
    nothing was read back, or when no version was expected."""
    held = str(expected or "").strip()
    if not held or not counts or [same(v) for v in counts] == [same(held)]:
        return None
    if len(counts) == 1:
        only = next(iter(counts))
        return (
            f"The texts reached version {only} of the AVA, though version {held} was its ready "
            f"version when the test was set up, so version {held} was not tested."
        )
    each = [
        f"version {v} in {n} conversation{'' if n == 1 else 's'}"
        if i == 0
        else f"version {v} in {n}"
        for i, (v, n) in enumerate(counts.items())
    ]
    return (
        f"The texts reached {_joined(each)}; version {held} was the AVA's ready version when the "
        "test was set up."
    )
