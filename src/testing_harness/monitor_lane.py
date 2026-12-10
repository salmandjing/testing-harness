"""The times the Monitor reads and says: a kept call's start, a snapshot's time, the length of a
call and the days and moments its notes name. One way to read a time, so two times always
compare."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


def instant(text: object) -> datetime | None:
    """The time a text holds, or None when it is no date."""
    try:
        return datetime.fromisoformat(text)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        return None


def aware(text: object) -> datetime | None:
    """`instant`, with a time that has no zone read as UTC, so two times always compare. None
    when the text is no date."""
    when = instant(text)
    if when is not None and when.tzinfo is None:
        return when.replace(tzinfo=UTC)
    return when


def span_ms(start: object, end: object) -> int | None:
    """Whole milliseconds from `start` to `end`, or None when either is no time or `end` comes
    first: a call's length and a turn's place in it are never guessed. Rounded once, half up, as
    the Monitor's other numbers are, in whole microseconds (round() on a float goes half to
    even: 1000.5 ms would be 1000)."""
    began, ended = aware(start), aware(end)
    if began is None or ended is None or ended < began:
        return None
    return ((ended - began) // timedelta(microseconds=1) + 500) // 1000


def day(at: object) -> str:
    """'23 Nov 2026' (the time's own day), or the text itself when it is no date."""
    when = instant(at)
    return f"{when.day} {when:%b %Y}" if when else str(at)


def moment(at: object) -> str:
    """'26 Nov 2026 10:00 UTC': a time a note names (what a read left out), in UTC as the
    Contained row's days are; the text itself when it is no time."""
    when = aware(at)
    if when is None:
        return str(at)
    when = when.astimezone(UTC)
    return f"{when.day} {when:%b %Y %H:%M} UTC"
