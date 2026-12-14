"""The customer report's payload (`customer-report`): each AVA's latest voice test and latest SMS
test and the summary it opens with, built by an allow list. Every value is picked by name from
the project and the round's own files (customer_results, customer_sms); nothing is copied whole
and then trimmed, so a field added to a record later stays out of the report until a function
here or there names it. Never an org, a cost or a cap, a model, a person, a recording, a
conversation or customer id, a file path, a score's figures or tool data.

Each AVA has an `sms` slot for its latest SMS test, which the page draws when it is filled and
leaves out when it is None (an AVA with no SMS test)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from testing_harness import customer_results, customer_sms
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
        avas.append({**held, "key": key, "glance": customer_results.glance(held)})
    return {"customer": project.brand or None, "only": "results", "avas": _told_apart(avas)}


def _told_apart(avas: list[dict]) -> list[dict]:
    """The AVAs as the report names them: by name, with the project's key after it when another
    AVA in the report has the same name (two lanes of one AVA, French and English); new dicts."""
    counts = Counter(a["name"] for a in avas)
    return [
        {**{k: v for k, v in a.items() if k != "key"},
         "name": f"{a['name']} ({a['key']})" if counts[a["name"]] > 1 else a["name"]}
        for a in avas
    ]  # fmt: skip


def sms_part(project: Project, key: str, folder: Path) -> dict | None:
    """The AVA's latest SMS test in the shape the page draws (on, version, status, passed, of,
    conversations, firstReply; each conversation its title, opening, status, why, results and,
    when it did not pass, turns); None for an AVA with no SMS test."""
    return customer_sms.sms(project, key, folder)
