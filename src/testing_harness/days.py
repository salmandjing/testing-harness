"""The day a record says something happened, on your calendar. The records keep their times in
UTC; a day is the record's time in this computer's time zone, so a test run in the evening counts
on the day you ran it."""

from __future__ import annotations

from datetime import UTC, datetime


def local_day(at: str) -> str:
    """The day of a record's time `at` in this computer's time zone. A time without a zone is
    UTC, as the records keep theirs; text that is no time keeps its first ten characters."""
    try:
        moment = datetime.fromisoformat(at)
    except ValueError:
        return at[:10]
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone().date().isoformat()


def local_today() -> str:
    """Today in this computer's time zone, as local_day counts a record's day."""
    return datetime.now().astimezone().date().isoformat()
