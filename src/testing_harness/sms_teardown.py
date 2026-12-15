"""sms-cleanup: what sms-enable created in a test org,
removed from its records only, never by a name found in the org. Without --confirm-delete it is
the listing and writes nothing; with it, for each AVA set up since its last SMS cleanup (or the one
--ava names), in order:

1. the conversations its SMS tests name are ended, any still open (end_message_conversation reads
   each first and sends nothing for one that has ended), MAX_ENDED of the latest at most, while
   the integration they came through is still there;
2. the integration, by its id, once a live read shows it under the name the record holds
   (delete_open_messaging_integration takes its route off first);
3. the inbound message flow, only when the setup created it (the customer's own one named with
   --inbound-flow is never touched), by its id after a live read.

A read that answers 404 or 410 is gone, not an error, and counts as removed. A delete the org
refuses is tried once and left, with why: never looped on. One SMS cleanup record per AVA, passed
when nothing is left; a failed one clears nothing, so it can run again. An interrupt after a
write is recorded, then stops the command (voice_stops.Stopped)."""

from __future__ import annotations

import re

from testing_harness import sms_state, voice_stops
from testing_harness.harness.client import HarnessError
from testing_harness.project import Project, Record
from testing_harness.session import Session
from testing_harness.sms_ids import SMS_CLEANUP_STAGE, SMS_TEST_STAGE
from testing_harness.sms_state import FLOW, INTEGRATION

MAX_ENDED = 20
LABELS = {INTEGRATION: "Open Messaging integration", FLOW: "inbound message flow"}
# A read the org answered 404 or 410, by the status its error puts first (after the tool's name).
_NOT_THERE = re.compile(r"^(?:[a-z_]+: )?(?:HTTP )?(?:404|410)\b")
_NOTHING = "no SMS testing objects are recorded in {org}{only}: nothing to remove"


def not_there(exc: BaseException) -> bool:
    """Whether a read the org refused answered 404 or 410: the object is gone."""
    return bool(_NOT_THERE.match(str(exc)))


def _targets(project: Project, org: str, ava: str | None) -> dict[str, list[Record]]:
    found = sms_state.set_up(project, org)
    return {k: v for k, v in found.items() if ava is None or k == ava}


def _objects(setups: list[Record]) -> dict[str, dict]:
    """The latest id of each kind these setups created."""
    found: dict[str, dict] = {}
    for record in setups:
        found.update(sms_state.held(record))
    return found


def _theirs(setups: list[Record]) -> dict | None:
    """The customer's own message flow the latest setup routed to, if it named one."""
    for record in reversed(setups):
        if not record.evidence.get("flowCreated") and record.evidence.get(FLOW):
            return dict(record.evidence[FLOW])
    return None


def _conversations(project: Project, ava: str, org: str, first: Record) -> list[str]:
    """The conversation ids the AVA's SMS tests since its first setup here name, latest last,
    MAX_ENDED at most."""
    return _named(project, ava, org, first)[-MAX_ENDED:]


def _named(project: Project, ava: str, org: str, first: Record) -> list[str]:
    """Every conversation id the AVA's SMS tests since its first setup here name, latest last."""
    ids: list[str] = []
    for record in project.lane_records(ava, org):
        if record.seq <= first.seq or record.stage != SMS_TEST_STAGE:
            continue
        for held in record.evidence.get("conversations") or []:
            cid = held.get("conversationId") if isinstance(held, dict) else None
            if cid and cid not in ids:
                ids.append(str(cid))
    return ids


def _live_integrations(session: Session) -> dict[str, dict]:
    listed = session.invoke("list_open_messaging_integrations", {}).get("integrations") or []
    return {str(i.get("id")): i for i in listed if isinstance(i, dict)}


def _live_flow(session: Session, flow_id: str) -> dict | None:
    """The flow read by its id; None when the org answers it is gone."""
    try:
        return session.invoke("get_flow", {"flowId": flow_id})
    except HarnessError as exc:
        if not_there(exc):
            return None
        raise


def listing(project: Project, session: Session, *, ava: str | None = None) -> list[str]:
    """What --confirm-delete would end, delete and keep, read live. Writes nothing."""
    org = session.org
    targets = _targets(project, org, ava)
    if not any(_objects(s) for s in targets.values()):
        return [_NOTHING.format(org=org, only=f" for {ava}" if ava else "")]
    live = _live_integrations(session)
    lines = []
    for key, setups in targets.items():
        objects = _objects(setups)
        lines.append(f"SMS testing objects of {key} in {org}:")
        named = _named(project, key, org, setups[0])
        if named and INTEGRATION in objects and objects[INTEGRATION]["id"] in live:
            some = f"the latest {MAX_ENDED} of " if len(named) > MAX_ENDED else ""
            earlier = len(named) - MAX_ENDED
            unread = (
                f" (the {earlier} before them are not read: a round ends each conversation as it "
                "plays it, so only a round cut short leaves one open)"
                if earlier > 0
                else ""
            )
            lines.append(
                f"  would end first: any still open of {some}the "
                f"{_count(len(named), 'conversation')} its SMS tests name{unread}"
            )
        for kind, held in objects.items():
            there = held["id"] in live if kind == INTEGRATION else _live_flow(session, held["id"])
            verb = "would delete" if there else "already gone"
            lines.append(f"  {verb}: {LABELS[kind]} {held['name']} ({held['id']})")
        theirs = _theirs(setups)
        if theirs is not None:
            lines.append(f"  kept, the org's own: {LABELS[FLOW]} {theirs['name']} ({theirs['id']})")
    return [*lines, f"sms-cleanup --org {org} --confirm-delete removes them (ask first)"]


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def cleanup(
    project: Project,
    session: Session,
    *,
    at: str,
    ava: str | None = None,
) -> tuple[Project, list[str]]:
    """What sms-enable created, removed, and one SMS cleanup record per AVA."""
    org = session.org
    targets = {k: v for k, v in _targets(project, org, ava).items() if _objects(v)}
    if not targets:
        return project, [_NOTHING.format(org=org, only=f" for {ava}" if ava else "")]
    after, lines = project, []
    for key, setups in targets.items():
        done = {"deleted": [], "gone": [], "left": [], "ended": [], "notes": [], "reason": None}
        try:
            _remove(after, session, key, setups, done)
        except BaseException as exc:  # an interrupt, a terminate or a hang-up, a fault
            done["reason"] = voice_stops.stopped_reason(exc, "while removing SMS testing objects")
            stopped, said = _recorded(after, key, session, at, done)
            raise voice_stops.Stopped(done["reason"], stopped, [*lines, *said]) from exc
        after, said = _recorded(after, key, session, at, done)
        lines += said
    return after, lines


def _remove(project: Project, session: Session, ava: str, setups, done: dict) -> None:
    objects = _objects(setups)
    integration = objects.get(INTEGRATION)
    try:
        live = _live_integrations(session)
    except HarnessError as exc:  # never a delete on what could not be read live
        why = f"the org's integrations could not be read: {exc}"
        if integration is not None:
            done["left"].append({"kind": INTEGRATION, **integration, "why": why})
        integration = None
        live = {}
    if integration is not None:
        there = live.get(integration["id"])
        if there is not None:
            _end(
                session,
                integration["id"],
                _conversations(project, ava, session.org, setups[0]),
                done,
            )
        _integration(session, integration, there, done)
    if FLOW in objects:
        _flow(session, objects[FLOW], done)


def _end(session: Session, integration_id: str, talks: list[str], done: dict) -> None:
    for cid in talks:
        asked = {"integrationId": integration_id, "conversationId": cid, "confirm": True}
        try:
            answer = session.invoke("end_message_conversation", asked)
        except HarnessError as exc:
            done["notes"].append(f"conversation {cid} was not ended: {exc}")
            continue
        if not answer.get("already"):
            done["ended"].append(cid)


def _integration(session: Session, held: dict, there: dict | None, done: dict) -> None:
    shown = {"kind": INTEGRATION, **held}
    if there is None:
        done["gone"].append(shown)
        return
    if there.get("name") != held["name"]:
        why = f"renamed to {there.get('name')!r} since it was made: not proven the same, left"
        done["left"].append({**shown, "why": why})
        return
    asked = {"integrationId": held["id"], "confirmName": held["name"], "confirm": True}
    try:
        answer = session.invoke("delete_open_messaging_integration", asked)
    except HarnessError as exc:
        done["left"].append({**shown, "why": f"the org refused: {exc}"})
        return
    done["gone" if answer.get("gone") else "deleted"].append(shown)


def _flow(session: Session, held: dict, done: dict) -> None:
    shown = {"kind": FLOW, **held}
    try:
        there = _live_flow(session, held["id"])
    except HarnessError as exc:
        done["left"].append({**shown, "why": f"it could not be read: {exc}"})
        return
    if there is None:
        done["gone"].append(shown)
        return
    if there.get("name") != held["name"]:
        why = f"renamed to {there.get('name')!r} since it was made: not proven the same, left"
        done["left"].append({**shown, "why": why})
        return
    try:
        answer = session.invoke("delete_flow", {"flowId": held["id"], "confirmName": held["name"]})
    except HarnessError as exc:
        done["left"].append({**shown, "why": f"the org refused: {exc}"})
        return
    done["gone" if answer.get("gone") else "deleted"].append(shown)


def _recorded(
    project: Project, ava: str, session: Session, at: str, done: dict
) -> tuple[Project, list[str]]:
    org = session.org
    passed = not done["left"] and done["reason"] is None
    removed = [*done["deleted"], *done["gone"]]
    evidence = {
        **done,
        "deletedIds": [item["id"] for item in removed],
        "summary": (
            f"SMS testing removed from {org}"
            if passed
            else f"SMS cleanup in {org} left {_count(len(done['left']), 'object')}"
        ),
    }
    after, _ = sms_state.append(
        project, ava, session, at=at, stage=SMS_CLEANUP_STAGE, passed=passed, evidence=evidence
    )
    lines = [f"SMS cleanup of {ava} in {org}:"]
    lines += [f"  ended: conversation {cid}" for cid in done["ended"]]
    lines += [f"  deleted: {LABELS[i['kind']]} {i['name']} ({i['id']})" for i in done["deleted"]]
    lines += [f"  already gone: {LABELS[i['kind']]} {i['name']} ({i['id']})" for i in done["gone"]]
    lines += [
        f"  left: {LABELS[i['kind']]} {i['name']} ({i['id']}): {i['why']}" for i in done["left"]
    ]
    lines += [f"  note: {note}" for note in done["notes"]]
    return after, lines
