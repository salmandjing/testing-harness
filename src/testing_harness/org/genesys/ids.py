"""Checks for values that go into an API path. An id or version is put into the URL as it is,
so anything but a UUID (or a version number) is refused before the request: a value carrying
`/` or `..` could otherwise reach a different resource than the one asked for.

Every seam that builds a URL from a caller's value runs it through one of these first (AVAs,
Data Actions, flows, observability). Each family's shape is the one Genesys hands back: a UUID,
except a Data Action, whose id is `custom_-_<uuid>` (another integration family's prefix before
`_-_` is accepted). None of the shapes lets through `/`, `.`, `%`, `?` or `#`."""

from __future__ import annotations

import re

_UUID_TEXT = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_UUID = re.compile(f"^{_UUID_TEXT}$")
_VERSION = re.compile(r"^\d+(\.\d+)*$")
# custom_-_<uuid>: the family's prefix (letters, digits and -), then _-_ and the UUID.
_DATA_ACTION = re.compile(f"^[A-Za-z][A-Za-z0-9-]{{0,63}}_-_{_UUID_TEXT}$")


def path_id(value: object, what: str = "id") -> str:
    """The value, when it is a UUID; else ValueError."""
    if not isinstance(value, str) or not _UUID.fullmatch(value):
        raise ValueError(f"{what} {value!r} is not an id (a UUID)")
    return value


_SEGMENT = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def path_segment(value: object, what: str = "id") -> str:
    """The value, when it is one plain path segment (letters, digits, - and _); else ValueError.
    For ids the platform hands back whose shape is not documented as a UUID."""
    if not isinstance(value, str) or not _SEGMENT.fullmatch(value):
        raise ValueError(f"{what} {value!r} is not a plain id")
    return value


def path_version(value: object, what: str = "version") -> str:
    """The value, when it is a version number like 3 or 3.0; else ValueError."""
    if not isinstance(value, str) or not _VERSION.fullmatch(value):
        raise ValueError(f"{what} {value!r} is not a version number like 3.0")
    return value


def data_action_id(value: object, what: str = "dataActionId") -> str:
    """The value, when it is a Data Action id like custom_-_<uuid>; else ValueError."""
    if not isinstance(value, str) or not _DATA_ACTION.fullmatch(value):
        raise ValueError(f"{what} {value!r} is not a Data Action id (custom_-_<uuid>)")
    return value
