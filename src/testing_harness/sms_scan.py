"""The scan sms-enable runs first, and alone without --confirm-apply, as voice_scan is voice
testing's: one line per thing SMS testing needs, `ok:` or `missing:` with its fix, every check run
whatever the ones before it said, then what enabling would create in the org, by name. It reads
only: the project file and the org through its reads; nothing in the folder or the org changes.
SMS testing needs no key of its own: the customer is the golden test set's lines, and the judge a
Claude session."""

from __future__ import annotations

from collections.abc import Callable

from testing_harness import sms_flows, sms_only, sms_state
from testing_harness.harness.client import HarnessError
from testing_harness.org.tools.open_messaging import WEBHOOK_URL
from testing_harness.project import Project
from testing_harness.session import Session
from testing_harness.sms_flows import VOICE_BOT
from testing_harness.sms_state import FLOW, INTEGRATION

WEBHOOK = WEBHOOK_URL
GENESYS_COST = "What Genesys charges for the messages is not in any API this tool reads."
VOICE_BOT_NOTE = (
    "  A voice bot flow: tested on 2026-12-15, the AVA behind one answered whatever text opened a "
    "conversation with its greeting alone and never acted on that text, so a customer's first "
    'text there is lost. A scripted round sends the tool\'s own "Hi" first, marked as the '
    "tool's; a played customer says its request again."
)
_Check = tuple[bool, str, dict]


def _ok(text: str, **facts) -> _Check:
    return True, f"ok: {text}", facts


def _missing(what: str, fix: str) -> _Check:
    return False, f"missing: {what} ({fix})", {}


def scan(
    project: Project,
    ava: str,
    session: Session,
    *,
    inbound_flow: str | None = None,
    bot_flow: str | None = None,
) -> tuple[bool, list[str], dict]:
    """(ready, lines to print, facts). Reads only. `facts` carries what enabling needs: the org's
    name, the bot flow ({id, name}, and whether you named it), the customer's inbound message
    flow when named, the names to create, and `enabled`, the setup record, when it is on already."""
    org = session.org
    setup = sms_state.enabled(project, ava, org)
    if setup is not None:
        return True, [_already(ava, org, setup.evidence)], {"enabled": setup}
    names = sms_flows.names(project, ava, org)
    checks: list[Callable[[], _Check]] = [
        lambda: _org(session),
        lambda: _ava(project, ava, org),
        lambda: sms_flows.bot_check(project, session, ava, bot_flow),
    ]
    if inbound_flow is not None:
        checks.append(lambda: sms_flows.inbound_check(project, session, inbound_flow))
    checks.append(lambda: _free(session, names, made_flow=inbound_flow is None))
    ready, lines, facts = True, [], {"names": names}
    for check in checks:
        passed, said, found = check()
        ready, facts = ready and passed, {**facts, **found}
        lines.append(said)
    return ready, lines + _would_create(org, facts), facts


def _already(ava: str, org: str, held: dict) -> str:
    integration, flow = held.get(INTEGRATION) or {}, held.get(FLOW) or {}
    return (
        f"ok: SMS testing is already on for {ava} in {org}: integration {integration.get('name')} "
        f"({integration.get('id')}), message flow {flow.get('name')} ({flow.get('id')}); "
        "nothing to create"
    )


def _org(session: Session) -> _Check:
    try:
        found = session.invoke("whoami", {})
    except HarnessError as exc:
        return _missing(f"credentials that reach {session.org}", str(exc))
    name = str(found.get("orgName") or "") if isinstance(found, dict) else ""
    reached = f"the credentials reach {session.org}, a test org: {name} ({session.org_id})"
    return _ok(reached, orgName=name)


def _ava(project: Project, ava: str, org: str) -> _Check:
    """What the texts reach: the AVA named for the key (the bot flow calls it at its latest
    ProductionReady version)."""
    found = sms_only.target(project, ava, org)
    if found is None:
        fix = f"sms-target --ava {ava} --org {org} --agent-id <id>"
        return _missing(f"an AVA to text for {ava} in {org}", fix)
    held = found.evidence
    return _ok(
        f"{ava} texts {held['agentName']} ({held['agentId']}), ProductionReady version "
        f"{held['version']}"
    )


def _free(session: Session, names: dict, *, made_flow: bool) -> _Check:
    """The names enabling gives are free in the org: no integration, and no message flow when one
    is made, has one (case does not matter)."""
    taken = []
    try:
        listed = session.invoke("list_open_messaging_integrations", {}).get("integrations") or []
        held = {str(i.get("name") or "").casefold(): i.get("id") for i in listed}
        if names[INTEGRATION].casefold() in held:
            taken.append(
                f"integration {names[INTEGRATION]} ({held[names[INTEGRATION].casefold()]})"
            )
        if made_flow:
            found = session.invoke(
                "list_flows", {"flowType": "inboundshortmessage", "pageSize": 100, "fetchAll": True}
            )
            flows = {
                str(f.get("name") or "").casefold(): f.get("id") for f in found.get("items") or []
            }
            if names[FLOW].casefold() in flows:
                taken.append(f"message flow {names[FLOW]} ({flows[names[FLOW].casefold()]})")
    except HarnessError as exc:
        return _missing("names free in the org", f"the org could not be read: {exc}")
    if taken:
        fix = "left by an earlier setup this project does not record: delete it in the org first"
        return _missing(f"free names: {'; '.join(taken)} already in the org", fix)
    return _ok("the names enabling gives are free in the org")


def _would_create(org: str, facts: dict) -> list[str]:
    where = f"{org} ({facts['orgName']})" if facts.get("orgName") else org
    names = facts["names"]
    bot = facts.get("botFlow") or {}
    lines = [
        f"Enabling would create in {where}:",
        f"  Open Messaging integration: {names[INTEGRATION]} (its webhook {WEBHOOK}, a reserved "
        "domain that never acts on what it gets: the replies are read by polling)",
    ]
    theirs = facts.get("inboundFlow")
    if theirs is None:
        to = bot.get("name") or "the bot flow named with --bot-flow"
        lines.append(f"  Inbound message flow: {names[FLOW]} (hands each text to {to})")
    lines.append("  The integration's route: its texts start that message flow")
    if theirs is not None or facts.get("botFlowNamed"):
        lines.append("Used as it is, never changed, published or deleted:")
        if theirs is not None:
            lines.append(f"  Inbound message flow: {theirs['name']} ({theirs['id']})")
        if facts.get("botFlowNamed"):
            lines.append(f"  Bot flow: {bot.get('name')} ({bot.get('id')})")
    if theirs is not None:
        lines.append(
            f"  Every text runs {theirs['name']} for real; it must call {bot.get('name')}, where "
            "each conversation's tools and exit are read back."
        )
    if bot.get("kind") == VOICE_BOT:
        lines.append(VOICE_BOT_NOTE)
    return [*lines, "The AVA is not changed.", GENESYS_COST]
