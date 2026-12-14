"""SMS testing's records in plain words: an SMS test in one line (sms_said) and what it says of
itself under it (sms_notes), and the setup, cleanup and target records in a line each. A leaf, as
voice_lines is."""

from __future__ import annotations

from testing_harness.line_parts import cap, plural, reason, texts, whole

NOT_JUDGED = "not_judged"


def sms_said(found: dict, status: str) -> str:
    """An SMS test in one plain line, from its counts, never by reading its summary: "1 of 2
    conversations passed", then the conversations not judged. A run that stopped says why first.
    Evidence that does not hold the counts reads by its summary. SMS testing spends nothing of its
    own, so no cost is said."""
    said = _counts(found) or str(found.get("summary") or "").removesuffix(".")
    if not found.get("reason"):
        return said
    why = cap(reason(found, ""))
    return f"{why}; {said}" if said else why


def _counts(found: dict) -> str | None:
    passed, failed = whole(found.get("passed")), whole(found.get("failed"))
    unjudged = whole(found.get("notJudged"))
    if None in (passed, failed, unjudged):
        return None
    total = passed + failed + unjudged
    said = f"{passed} of {total} conversation{plural(total)} passed"
    if unjudged:
        said += f", {unjudged} conversation{plural(unjudged)} not judged"
    return said


def sms_notes(found: dict) -> list[str]:
    """What an SMS test says of itself under its line: why it stopped, and each conversation not
    judged with why. None for evidence that says nothing of these."""
    notes = []
    if found.get("reason"):
        notes.append(f"stopped early: {reason(found, '')}")
    for entry in found.get("conversations") or []:
        if not isinstance(entry, dict) or entry.get("status") != NOT_JUDGED:
            continue
        named = f"{entry.get('scenarioId') or 'a scenario'}, attempt {entry.get('attempt') or '?'}"
        why = str(entry.get("why") or "").removesuffix(".")
        notes.append(f"not judged: {named}" + (f" ({why})" if why else ""))
    return notes


def setup_said(found: dict, status: str) -> str:
    """Turning SMS testing on: what it made and how the texts reach the AVA ("SMS testing on in
    test: integration X routes to message flow Y, which calls bot flow Z"); a failed one by its
    reason."""
    if status != "pass":
        return cap(reason(found, str(found.get("summary") or "SMS testing was not turned on")))
    said = str(found.get("summary") or "SMS testing on").removesuffix(".")
    integration, flow, bot = (_name(found.get(k)) for k in ("integration", "flow", "botFlow"))
    if not (integration and flow):
        return said
    own = "" if found.get("flowCreated") else " (the customer's own)"
    route = f"integration {integration} routes to message flow {flow}{own}"
    return f"{said}: {route}" + (f", which calls bot flow {bot}" if bot else "")


def cleanup_said(found: dict, status: str) -> str:
    """Turning SMS testing off: what it deleted, the conversations it ended and what it left,
    each by name."""
    said = str(found.get("summary") or "SMS cleanup").removesuffix(".")
    parts = []
    deleted = [f"{d.get('kind')} {d.get('name')}" for d in _objects(found.get("deleted"))]
    if deleted:
        parts.append("deleted the " + _and(deleted))
    ended = len(texts(found.get("ended")))
    if ended:
        parts.append(f"ended {ended} open conversation{plural(ended)}")
    left = [
        f"{d.get('kind')} {d.get('name')}" + (f" ({d['why']})" if d.get("why") else "")
        for d in _objects(found.get("left"))
    ]
    if left:
        parts.append("left the " + _and(left))
    return f"{said}: {'; '.join(parts)}" if parts else said


def target_said(found: dict, status: str) -> str:
    """The AVA already in the org that an SMS test texts: by name, id and version."""
    name = found.get("agentName") or "an AVA"
    agent = f" ({found['agentId']})" if found.get("agentId") else ""
    version = f", ProductionReady version {found['version']}" if found.get("version") else ""
    return f"Texts {name}{agent}{version}; never edited"


def _name(value: object) -> str | None:
    if not isinstance(value, dict):
        return None
    return str(value.get("name") or value.get("id") or "") or None


def _objects(value: object) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
