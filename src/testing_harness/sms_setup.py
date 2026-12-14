"""sms-enable --confirm-apply: SMS testing turned on for one AVA in a test org. In order, through
the org's guarded SMS writes: the Open Messaging integration, the inbound message flow calling the
bot flow (unless you named the customer's own with --inbound-flow, used as it is), then the
integration's route to that flow. An SMS setup record holds every id; the records, never names,
drive cleanup.

- Refused before anything is written: a production org (cli_sms), an AVA set up already (said,
  nothing written: it is idempotent), an earlier setup that left objects in the org (sms-cleanup
  first), and anything the scan finds missing.
- A write the org refuses ends the setup with a failed record naming what was made, so
  sms-cleanup can remove it. An interrupt (or a fault) after a write is recorded the same way,
  then stops the command (voice_stops.Stopped).

Returns lines; only the command line prints."""

from __future__ import annotations

from collections.abc import Mapping

from testing_harness import sms_flows, sms_scan, sms_state, voice_stops
from testing_harness.harness.client import HarnessError
from testing_harness.project import Project
from testing_harness.session import Session
from testing_harness.sms_ids import SMS_SETUP_STAGE
from testing_harness.sms_state import FLOW, INTEGRATION, SmsRefused


def enable(
    project: Project,
    ava: str,
    session: Session,
    *,
    at: str,
    inbound_flow: str | None = None,
    bot_flow: str | None = None,
    inputs: Mapping[str, str] | None = None,
    language: str | None = None,
) -> tuple[Project, list[str]]:
    """SMS testing on for `ava` in the session's org, and its SMS setup record. `inputs` and
    `language` (None: en-us) shape the message flow it creates for a digital bot flow
    (sms_flows.message_flow); a flow named with --inbound-flow is used as it is. Either refused
    (sms_flows.refused) before anything is written."""
    org = session.org
    inputs = dict(inputs or {})
    _refuse_shape(None, inputs, language, inbound_flow)
    if sms_state.enabled(project, ava, org) is None and any(
        sms_state.held(s) for s in sms_state.set_up(project, org).get(ava, [])
    ):
        raise SmsRefused(
            f"an earlier SMS setup of {ava} in {org} left objects there: sms-cleanup --org {org} "
            f"--ava {ava} lists them and, with --confirm-delete, removes them; then enable again"
        )
    ready, lines, facts = sms_scan.scan(
        project, ava, session, inbound_flow=inbound_flow, bot_flow=bot_flow
    )
    if facts.get("enabled") is not None:
        return project, lines
    if not ready:
        missing = "\n".join(f"  {line}" for line in lines if line.startswith("missing:"))
        raise SmsRefused(f"SMS testing needs what the scan names first:\n{missing}")
    _refuse_shape(facts["botFlow"].get("kind"), inputs, language, inbound_flow)
    evidence = {
        "summary": "",
        "orgId": session.org_id,
        "orgName": facts.get("orgName"),
        INTEGRATION: None,
        FLOW: facts.get("inboundFlow"),
        "flowCreated": False,
        "botFlow": facts["botFlow"],
        "botFlowNamed": bool(facts.get("botFlowNamed")),
        "routed": False,
        "inputs": inputs,
        "language": language or sms_flows.DEFAULT_LANGUAGE,
        "created": [],
        "reason": None,
    }
    try:
        _apply(session, facts, evidence)
    except HarnessError as exc:
        evidence["reason"] = f"the org refused: {exc}"
    except BaseException as exc:  # an interrupt, a terminate or a hang-up, a fault
        evidence["reason"] = voice_stops.stopped_reason(exc, "while turning SMS testing on")
        after, said = _recorded(project, ava, session, at, evidence)
        raise voice_stops.Stopped(evidence["reason"], after, said) from exc
    return _recorded(project, ava, session, at, evidence)


def _refuse_shape(
    kind: object, inputs: Mapping[str, str], language: str | None, inbound_flow: str | None
) -> None:
    """SmsRefused when --input or --language cannot shape the message flow (sms_flows.refused)."""
    why = sms_flows.refused(
        str(kind) if kind else None, inputs, language, inbound_flow=inbound_flow is not None
    )
    if why:
        raise SmsRefused(why)


def _apply(session: Session, facts: dict, evidence: dict) -> None:
    """The writes, each recorded in `evidence` as soon as the org answers it."""
    names = facts["names"]
    made = session.invoke(
        "create_open_messaging_integration", {"name": names[INTEGRATION], "confirm": True}
    )
    evidence[INTEGRATION] = {"id": str(made["id"]), "name": names[INTEGRATION]}
    evidence["created"].append(INTEGRATION)
    if made.get("note"):
        evidence["note"] = str(made["note"])
    if evidence[FLOW] is None:
        bot = facts["botFlow"]
        yaml_text = sms_flows.message_flow(
            names[FLOW],
            bot["name"],
            str(bot.get("kind") or "bot"),
            evidence.get("inputs") or {},
            str(evidence.get("language") or sms_flows.DEFAULT_LANGUAGE),
        )
        flow = session.invoke("create_flow", {"yaml": yaml_text})
        if not flow.get("id"):
            raise HarnessError("create_flow answered no flow id")
        evidence[FLOW] = {"id": str(flow["id"]), "name": names[FLOW]}
        evidence["flowCreated"] = True
        evidence["created"].append(FLOW)
    asked = {
        "integrationId": evidence[INTEGRATION]["id"],
        "flowId": evidence[FLOW]["id"],
        "confirm": True,
    }
    session.invoke("route_message_recipient", asked)
    evidence["routed"] = True


def _recorded(
    project: Project, ava: str, session: Session, at: str, evidence: dict
) -> tuple[Project, list[str]]:
    org = session.org
    passed = evidence["reason"] is None
    integration, flow = evidence[INTEGRATION] or {}, evidence[FLOW] or {}
    if passed:
        evidence["summary"] = f"SMS testing on in {org}"
        lines = [
            f"SMS testing is on for {ava} in {org}: integration {integration['name']} "
            f"({integration['id']}) routes to message flow {flow['name']} ({flow['id']}), which "
            f"calls {evidence['botFlow']['name']}",
            f"next: sms-round --ava {ava} --org {org} --scripted opens a round",
        ]
    else:
        made = ", ".join(f"{kind} {evidence[kind]['id']}" for kind in evidence["created"])
        evidence["summary"] = f"SMS setup in {org} stopped: {evidence['reason']}"
        lines = [
            f"SMS testing was not turned on for {ava} in {org}: {evidence['reason']}",
            f"  made before it stopped: {made or 'nothing'}"
            + (
                f"; sms-cleanup --org {org} --ava {ava} --confirm-delete removes it (ask first)"
                if made
                else ""
            ),
        ]
    after, _ = sms_state.append(
        project, ava, session, at=at, stage=SMS_SETUP_STAGE, passed=passed, evidence=evidence
    )
    return after, lines
