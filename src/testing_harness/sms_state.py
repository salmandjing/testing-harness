"""What the project file says about SMS testing in an org: the SMS setup and SMS cleanup records
of each AVA, and what this tool created there by id. The records are the truth for what SMS
testing created: cleanup deletes by the ids they hold, read live first, never by a name found in
the org. It never reaches an org.

SMS testing is per AVA: each AVA has its own Open Messaging integration and, unless you named
the customer's own one (--inbound-flow), its own inbound message flow. A flow you named is
the org's own: its id is never owned here, whatever a record says."""

from __future__ import annotations

from testing_harness.project import STATUS_PASS, Project, Record
from testing_harness.session import Session
from testing_harness.sms_ids import SMS_CLEANUP_STAGE, SMS_SETUP_STAGE
from testing_harness.voice_state import append, is_production

__all__ = [
    "INTEGRATION",
    "FLOW",
    "SmsRefused",
    "append",
    "enabled",
    "held",
    "owned",
    "refuse_production",
    "remains",
    "same_org",
    "set_up",
]

INTEGRATION, FLOW = "integration", "flow"  # what a setup can create, as `created` names it
PRODUCTION = (
    "SMS testing runs in a test org only, because it adds objects to the org and its "
    "conversations run the AVA's tools for real. The Monitor works in a production org."
)


class SmsRefused(ValueError):
    """An SMS command refused before it did what it says, with why and what to do."""


def refuse_production(project: Project, org: str) -> None:
    """SmsRefused in a production org, or the same org as one. There is no way round it."""
    if is_production(project, org):
        raise SmsRefused(f"org {org!r} is a production org: {PRODUCTION}")


def enabled(project: Project, ava: str, org: str) -> Record | None:
    """The AVA's latest passing SMS setup record in `org` with no SMS cleanup of its lane after
    it, else None: whether SMS testing is on for this AVA there."""
    latest = None
    for record in project.lane_records(ava, org):
        if record.stage == SMS_CLEANUP_STAGE:
            latest = None
        elif record.stage == SMS_SETUP_STAGE and record.status == STATUS_PASS:
            latest = record
    return latest


def set_up(project: Project, org: str) -> dict[str, list[Record]]:
    """Each AVA's SMS setup records in `org`, pass or fail, since its last passing SMS cleanup:
    the lanes a cleanup there removes. A failed cleanup clears nothing, so it can run again."""
    out = {}
    for ava in project.avas:
        records = [
            r
            for r in project.lane_records(ava, org)
            if r.stage in (SMS_SETUP_STAGE, SMS_CLEANUP_STAGE)
        ]
        cleaned = [
            i
            for i, r in enumerate(records)
            if r.stage == SMS_CLEANUP_STAGE and r.status == STATUS_PASS
        ]
        setups = [r for r in records[max(cleaned, default=-1) + 1 :] if r.stage == SMS_SETUP_STAGE]
        if setups:
            out[ava] = setups
    return out


def held(record: Record) -> dict[str, dict]:
    """What a setup record says it created, by kind (INTEGRATION, FLOW) to {id, name}: never the
    customer's own message flow it routed to."""
    found = {}
    for kind in record.evidence.get("created") or []:
        named = record.evidence.get(kind)
        if kind in (INTEGRATION, FLOW) and isinstance(named, dict) and named.get("id"):
            found[kind] = {"id": str(named["id"]), "name": str(named.get("name") or "")}
    return found


def remains(project: Project, org: str) -> bool:
    """Whether any AVA lane of `org` still has SMS objects: a setup since its last SMS cleanup
    recorded one it created. sms-cleanup lists them."""
    return any(held(s) for setups in set_up(project, org).values() for s in setups)


def owned(project: Project, org: str) -> set[str]:
    """The ids of what SMS testing created in `org`, less what its cleanup records confirmed gone
    (`deletedIds`)."""
    made: set[str] = set()
    gone: set[str] = set()
    for record in project.records:
        if record.org != org:
            continue
        if record.stage == SMS_SETUP_STAGE:
            made |= {found["id"] for found in held(record).values()}
        elif record.stage == SMS_CLEANUP_STAGE:
            gone |= {str(i) for i in record.evidence.get("deletedIds") or []}
    return made - gone


def same_org(project: Project, ava: str, session: Session) -> Record:
    """The AVA's setup in the session's org; refused when SMS testing is not on there, or was set
    up in another org than the credentials reach."""
    setup = enabled(project, ava, session.org)
    if setup is None:
        raise SmsRefused(
            f"SMS testing is not on for {ava} in {session.org}: sms-enable --ava {ava} --org "
            f"{session.org} (the scan, free) shows what it needs"
        )
    recorded = setup.evidence.get("orgId")
    if recorded and recorded != session.org_id:
        raise SmsRefused(
            f"SMS testing for {ava} was set up in org {recorded}, and the credentials reach "
            f"{session.org_id}: sms-cleanup there and sms-enable again"
        )
    return setup
