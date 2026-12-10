"""Reading the bundled voice CLI's JSON answers (vendor/voice-uat; voice_cli returns each as a dict,
a refusal included): what a refusal says, the rows of a listing, and whether an object read by id
is gone. The main CLI prints a refusal as {"ok": false, "error": {...}} (scrub.js describeError), a
helper as {"ok": false, "error": {"status", "message", ...}} (genesys-client.js ApiError.toJSON)."""

from __future__ import annotations

import json

_TEXT = 400  # the most of a bundled command's refusal a line or a record carries
_GONE = (404, 410)  # Architect answers 410 for a deleted flow, everything else 404


def said(answer: dict) -> str:
    """What a bundled command's refusal says: its error's message, else its reason or next."""
    error = answer.get("error")
    if isinstance(error, dict):
        text = error.get("message") or error.get("code") or json.dumps(error)
    else:
        text = error or answer.get("refused") or answer.get("reason") or answer.get("next")
    return str(text or "it gave no reason")[:_TEXT]


def rows(answer: dict, key: str) -> list[dict]:
    """The rows of a listing under `key` that name an id."""
    return [row for row in answer.get(key) or [] if isinstance(row, dict) and row.get("id")]


def gone(answer: dict) -> bool:
    """Whether a read by id answered that the object is not there (deleted, or never was)."""
    error = answer.get("error")
    return not answer.get("ok") and isinstance(error, dict) and error.get("status") in _GONE
