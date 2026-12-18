"""What one voice-cleanup may touch and what it did (voice_teardown runs it): the plan read
from the project's records, why a recorded object
is left, and each AVA's Voice cleanup record with its printed lines. Each object is printed as the
listing shows it, its kind, name and id ("deleted: BYOC trunk Voice UAT - OpenAI dial-in (<id>)");
the record keeps the names. The last line says what stays: the local round files and recordings,
and the scores saved on the conversations while the conversation schema is in the org."""

from __future__ import annotations

from dataclasses import dataclass

from testing_harness import voice_state
from testing_harness.project import Project, Record
from testing_harness.session import Session
from testing_harness.voice_config import LABELS, OBJECTS, SCHEMA
from testing_harness.voice_state import LINE_SCOPE, VOICE_CLEANUP_STAGE

NOT_OURS = "voice-enable found it in the org and did not create it, so voice-cleanup leaves it"
EARLIER = "already deleted by an earlier voice-cleanup of this project"
YOURS = "your existing flow, used as it is: voice-cleanup never deletes or changes it"
KEPT = "Kept: the local round files and recordings in the project's voice folder"
SCORES_GONE = "the scores saved on the conversations went with the conversation schema."
SCORES_KEPT = "the scores saved on the conversations stay while the conversation schema is there."
KEPT_FOR_LINE = (
    "kept for the AVA's next test line (--line-only): voice-enable reuses it, and voice-cleanup "
    "without --line-only removes it"
)


@dataclass(frozen=True)
class Plan:
    """What one cleanup may touch: the lanes it removes, the ids the records say the project
    owns in the org, those this cleanup may delete, the owned ids an AVA not being cleaned
    still uses (with those AVAs), the flows of the org a line runs through (`existing`: yours,
    never deletable), and with --line-only the shared objects it keeps for the next line
    (`kept`: the trunk, the number and the schema it could otherwise delete)."""

    org: str
    lanes: dict[str, list[Record]]
    owned: frozenset[str]
    deletable: frozenset[str]
    users: dict[str, tuple[str, ...]]
    existing: frozenset[str] = frozenset()
    kept: frozenset[str] = frozenset()
    line_only: bool = False
    gone_before: frozenset[str] = frozenset()  # deleted by an earlier cleanup of this project


def kept_why(plan: Plan, object_id: str) -> str | None:
    """Why this cleanup leaves a recorded object, None when it may delete it."""
    if object_id in plan.existing:
        return YOURS
    if object_id in plan.deletable:
        return None
    if object_id not in plan.owned:
        return NOT_OURS
    if object_id in plan.kept:
        return KEPT_FOR_LINE
    if object_id in plan.users:
        return (
            f"AVA {', '.join(plan.users[object_id])} of this project still uses it here: "
            f"voice-cleanup --org {plan.org} removes it once no AVA does"
        )
    return "the records do not show this cleanup may delete it"


class Fate:
    """What one cleanup did: each object's fate by id (None: gone), teardown's rows of what it
    deleted or found gone, and why teardown did not run."""

    def __init__(self, plan: Plan, fate: dict, torn: list[dict], note: str | None) -> None:
        self.plan, self.fate, self.torn, self.note = plan, fate, torn, note

    def gone(self, object_id: str) -> bool:
        return self.fate.get(object_id, "unread") is None

    def of(
        self, ava: str
    ) -> tuple[list[tuple[str, str]], list[tuple[dict, str]], list[str], list[str]]:
        """One AVA's objects: each gone (its name, and as shown: kind, name and id), each left
        (its name and why, and as shown), the ids gone, and each an earlier cleanup of this
        project already deleted (as shown): never named as left."""
        found = voice_state.recorded(self.plan.lanes[ava])
        deleted, left, ids, earlier = [], [], [], []
        for key in OBJECTS:
            if key not in found:
                continue
            object_id, name = found[key]
            shown = f"{LABELS[key]} {name} ({object_id})"
            if object_id in self.plan.gone_before:  # read as gone now too: said once, as before
                earlier.append(shown)
                continue
            if self.gone(object_id):
                deleted.append((name, shown))
                ids.append(object_id)
                continue
            why = kept_why(self.plan, object_id)
            if why is None:
                why = self.fate.get(object_id) or self.note or "voice-cleanup did not reach it"
            left.append(({"name": name, "why": why}, shown))
        recorded_ids = {object_id for object_id, _ in found.values()}
        for row in self.torn:
            if row["id"] not in recorded_ids and ava in (row.get("used_by") or [ava]):
                name = str(row.get("name") or row["id"])
                deleted.append((name, f"{row.get('what') or 'object'} {name} ({row['id']})"))
        return deleted, left, ids, earlier

    def passed(self) -> bool:
        """Whether everything this cleanup was to delete is gone (what the project did not
        create, or another AVA of it still uses, is not its to go)."""
        return all(self.gone(object_id) for object_id in self.plan.deletable)

    def schema_gone(self) -> bool:
        """Whether this cleanup deleted a conversation schema (the scores went with it)."""
        found = [voice_state.recorded(setups).get(SCHEMA) for setups in self.plan.lanes.values()]
        return any(schema and self.gone(schema[0]) for schema in found)


def record(
    project: Project, session: Session, at: str, plan: Plan, fate: Fate
) -> tuple[Project, list[str]]:
    """Each AVA's Voice cleanup record, and the lines: per AVA its result and each object deleted
    or left, then what stays."""
    org, passed, lines = plan.org, fate.passed(), []
    for ava in sorted(plan.lanes):
        deleted, left, ids, earlier = fate.of(ava)
        summary = _summary(ava, org, passed, len(deleted), len(left), plan.line_only)
        evidence = {
            "summary": summary,
            "deleted": [name for name, _ in deleted],
            "left": [item for item, _ in left],
            "deletedIds": ids,
            **({"scope": LINE_SCOPE} if plan.line_only else {}),
        }
        project, attempt = voice_state.append(
            project, ava, session, at=at, stage=VOICE_CLEANUP_STAGE, passed=passed,
            evidence=evidence,
        )  # fmt: skip
        status = "pass" if passed else "fail"
        lines.append(f"Voice cleanup attempt {attempt} for {ava} in {org}: {status}: {summary}")
        lines += [f"  deleted: {shown}" for _, shown in deleted]
        lines += [f"  left: {shown}: {item['why']}" for item, shown in left]
        lines += [f"  {EARLIER}: {shown}" for shown in earlier]
    lines.append(f"{KEPT}; {SCORES_GONE if fate.schema_gone() else SCORES_KEPT}")
    return project, lines


def _summary(ava: str, org: str, passed: bool, deleted: int, left: int, line_only: bool) -> str:
    if not passed:
        again = " --line-only" if line_only else ""
        return (
            f"Voice testing objects this project created are still in {org}: voice-cleanup "
            f"--org {org}{again} --confirm-delete again once each cause is fixed"
        )
    if line_only:
        return (
            f"Test line removed for {ava} in {org}: {deleted} deleted, {left} kept (the trunk, "
            "the number and the conversation schema stay for the next line)"
        )
    summary = f"Voice testing off for {ava} in {org}: {deleted} deleted"
    return summary + (f", {left} left that were not this cleanup's to delete" if left else "")
