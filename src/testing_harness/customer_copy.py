"""The customer report's payload (`customer-report`): each AVA's latest voice test and the summary
it opens with, built by an allow list. Every value is picked by name from the project and the
round's own files (customer_results); nothing is copied whole and then trimmed, so a field added
to a record later stays out of the report until a function here or there names it. Never an org,
a cost or a cap, a model, a person, a recording, a conversation or customer id, a file path, a
score's figures or tool data.

Each AVA has an `sms` slot for its latest SMS test, which the page draws when it is filled and
leaves out when it is None. SMS testing fills it (sms_part); until then it is None."""

from __future__ import annotations

from pathlib import Path

from testing_harness import customer_results
from testing_harness.project import Project


def results_only(project: Project, folder: Path, only: str | None = None) -> dict:
    """The report: the brand the callers phone, and each AVA (or `only` that one) with a test
    to show, its voice and SMS tests and its summary."""
    keys = [only] if only else list(project.avas)
    avas = []
    for key in keys:
        held = {
            "name": project.avas.get(key) or key,
            "voice": customer_results.voice(project, key, folder),
            "sms": sms_part(project, key, folder),
        }
        if held["voice"] is None and held["sms"] is None:
            continue
        avas.append({**held, "glance": customer_results.glance(held)})
    return {"customer": project.brand or None, "only": "results", "avas": avas}


def sms_part(project: Project, key: str, folder: Path) -> dict | None:
    """The AVA's latest SMS test in the shape the page draws (on, version, status, passed, of,
    conversations, firstReply; each conversation its title, opening, status, why, results and
    turns); None while this tool has no SMS testing, and for an AVA with no SMS test."""
    del project, key, folder  # read once SMS testing records its tests in the project
    return None
