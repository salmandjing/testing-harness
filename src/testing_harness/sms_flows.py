"""The flows an SMS test runs through: the bot flow that carries the AVA's turns, the inbound
message flow that hands each text to it, and their names.

- **The bot flow.** The one you name with --bot-flow: found by its exact id, else its exact name
  (any case), of type bot, published, and its published version must call the AVA named for the
  test and no other (its configuration read, never assumed). It is used as it is: never created,
  changed, published or deleted.
- **The inbound message flow.** Made by sms-enable (one state: Call Bot Flow with the text as its
  input, then Disconnect), or the customer's own one named with --inbound-flow: found the same
  way, of type inboundshortmessage, published, and never one SMS testing created; used as it is.

Each check is (passed, `ok:` or `missing:` line, facts), as the scan prints it. It reads the org
through the org reads only."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping

from testing_harness import sms_only, sms_state, sms_versions
from testing_harness.harness.client import HarnessError
from testing_harness.org.sms_names import SMS_PREFIX
from testing_harness.project import Project
from testing_harness.session import Session

_BOT, _MESSAGE = "bot", "inboundshortmessage"  # the Architect flow types, as list_flows gives them
DIGITAL = "digitalbot"  # a digital bot flow: messaging only, called with Call Digital Bot Flow
_BOTS = (_BOT, DIGITAL)  # the bot flow an SMS test texts can be either
_INPUT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")  # a bot flow input's name, without Flow.
_LANGUAGE = re.compile(r"[a-z]{2}-[a-z]{2}")  # an Architect language tag: fr-ca
_CALLS_AVA = "CallAgenticVirtualAgentAction"
_LISTED = 20
DESCRIPTION = "An SMS test's entry: hands each text to the bot flow."
Check = tuple[bool, str, dict]


def _missing(what: str, fix: str) -> Check:
    return False, f"missing: {what} ({fix})", {}


def names(project: Project, ava: str, org: str) -> dict[str, str]:
    """The integration's and the message flow's names: the SMS prefix (the mark the org's SMS
    writes look for), the project, the org and the AVA keys, and what each is."""
    base = f"{SMS_PREFIX}{project.id} {org} {ava}"
    return {sms_state.INTEGRATION: f"{base} - SMS UAT", sms_state.FLOW: f"{base} - SMS Messages"}


def _q(text: str) -> str:
    """A YAML scalar for any text: a JSON string is a YAML double-quoted one."""
    return json.dumps(text)


DEFAULT_LANGUAGE = "en-us"


def refused(
    kind: str | None, inputs: Mapping[str, str], language: str | None, *, inbound_flow: bool
) -> str | None:
    """Why sms-enable's --input and --language cannot shape the message flow, or None. Checked
    before anything is written: a name or tag the flow could not take, either flag with your own
    inbound flow (used as it is), and start values for a voice bot flow (`kind` from the scan;
    None while not known), which this tool calls without them."""
    if inbound_flow and (inputs or language is not None):
        return (
            "--input and --language shape the message flow this tool creates; with --inbound-flow "
            "your own flow is used as it is: leave them out"
        )
    if language is not None and not _LANGUAGE.fullmatch(language):
        return f"--language takes an Architect language tag like fr-ca or en-us, not {language!r}"
    bad = [name for name in inputs if not _INPUT.fullmatch(name)]
    if bad:
        return (
            "--input names a bot flow input with letters, digits and _ (first_name, without "
            f"Flow.), not {bad[0]!r}"
        )
    if inputs and kind is not None and kind != DIGITAL:
        return (
            "--input gives start values to a digital bot flow; the bot flow found is a voice bot "
            "flow, which this tool calls without them: leave --input out"
        )
    return None


def message_flow(
    name: str,
    bot_name: str,
    kind: str = _BOT,
    inputs: Mapping[str, str] | None = None,
    language: str = "en-us",
) -> str:
    """The inbound message flow sms-enable creates, as create_flow's Archy YAML: each text in is
    the bot flow's input, at its latest published version; then the conversation is
    disconnected. A digital bot flow (`kind` DIGITAL) is called with Call Digital Bot Flow and
    given `inputs` (each an Architect expression by input name: '"Camille"', 'false'); the flow
    speaks `language`."""
    if not _LANGUAGE.fullmatch(language):
        raise ValueError(f"not an Architect language tag: {language!r} (fr-ca, en-us)")
    for key in inputs or {}:
        if not _INPUT.fullmatch(key):
            raise ValueError(f"not a bot flow input name: {key!r}")
    return f"""inboundShortMessage:
  name: {_q(name)}
  description: {_q(DESCRIPTION)}
  startUpRef: /inboundShortMessage/states/state[Initial State_10]
  defaultLanguage: {language}
  supportedLanguages:
    {language}:
      defaultLanguageSkill:
        noValue: true
  settingsErrorHandling:
    errorHandling:
      disconnect:
        none: true
  states:
  - state:
      name: Initial State
      refId: Initial State_10
      actions:
{_call(bot_name, kind, inputs or {})}      - disconnect:
          name: Disconnect
"""


def _call(bot_name: str, kind: str, inputs: Mapping[str, str]) -> str:
    """The flow's call to the bot flow, as Archy YAML lines under its actions."""
    if kind != DIGITAL:
        return f"""      - callBotFlow:
          name: Call Bot Flow
          inputText:
            exp: Message.Message.body
          exitReason:
            noValue: true
          intent:
            noValue: true
          botFlow:
            {_q(bot_name)}:
              ver_latestPublished:
                none: true
"""
    given = "".join(
        f"                  Flow.{key}:\n                    exp: {_q(value)}\n"
        for key, value in inputs.items()
    )
    version = f"                inputs:\n{given}" if given else "                none: true\n"
    return f"""      - callDigitalBotFlow:
          name: Call Digital Bot Flow
          inputText:
            exp: Message.Message.body
          exitReason:
            noValue: true
          intent:
            noValue: true
          digitalBotFlow:
            {_q(bot_name)}:
              ver_latestPublished:
{version}"""


def aimed(project: Project, ava: str, org: str) -> tuple[str | None, str]:
    """The AVA an SMS test of `ava` is recorded against, (id, name): its SMS target; no id when
    none is named yet."""
    found = sms_only.target(project, ava, org)
    if found is None:
        return None, project.avas.get(ava, ava)
    return str(found.evidence["agentId"]), str(found.evidence["agentName"])


def _list(session: Session, flow_type: str) -> tuple[list[dict], str | None]:
    asked = {"flowType": flow_type, "pageSize": 100, "fetchAll": True}
    try:
        got = session.invoke("list_flows", asked)
    except HarnessError as exc:
        return [], str(exc)
    rows = got.get("items") if isinstance(got, Mapping) else None
    return [dict(f) for f in rows or [] if isinstance(f, Mapping) and f.get("id")], None


def _listed(session: Session, kinds: str | tuple[str, ...]) -> tuple[list[dict], str | None]:
    """The flows of each kind, in turn; the first error stops it."""
    flows: list[dict] = []
    for kind in (kinds,) if isinstance(kinds, str) else kinds:
        found, error = _list(session, kind)
        if error is not None:
            return [], error
        flows += [{**flow, "kind": kind} for flow in found]
    return flows, None


def _matches(flows: list[dict], wanted: str) -> list[dict]:
    by_id = [flow for flow in flows if flow["id"] == wanted]
    if by_id:
        return by_id[:1]
    return [f for f in flows if str(f.get("name") or "").casefold() == wanted.casefold()]


def _named(flows: list[dict]) -> str:
    more = f", and {len(flows) - _LISTED} more" if len(flows) > _LISTED else ""
    return ", ".join(f"{f.get('name')} ({f['id']})" for f in flows[:_LISTED]) + more


def _found(
    session: Session, kind: str | tuple[str, ...], wanted: str, label: str, again: str
) -> Check:
    """The one published flow of `kind` (or of any of several kinds) with this id or name, as
    facts {"flow": {...}}."""
    flows, error = _listed(session, kind)
    kind = kind if isinstance(kind, str) else " or ".join(kind)
    if error is not None:
        return _missing(label, f"the {kind} flows of {session.org} could not be read: {error}")
    found = _matches(flows, wanted)
    if len(found) != 1:
        lead = f'no {kind} flow of {session.org} has the id or the name "{wanted}"'
        if found:
            lead = f'{len(found)} {kind} flows of {session.org} are named "{wanted}": '
            lead += _named(found)
        elif flows:
            lead += f". Its {kind} flows: {_named(flows)}"
        return _missing(label, f"{lead}: {again}")
    flow = found[0]
    if not flow.get("publishedVersion"):
        return _missing(
            f"a published version of {flow.get('name')} ({flow['id']})",
            "a text reaches only a published flow: its owner publishes it, this tool never does",
        )
    return True, "", {"flow": flow}


def bot_check(project: Project, session: Session, ava: str, named: str | None) -> Check:
    """The bot flow the test's texts reach: the one named, which must call the AVA the test is
    recorded against and no other."""
    org = session.org
    if not named or not named.strip():
        return _missing(
            f"the bot flow that carries {ava}'s turns in {org}",
            'name the bot flow that calls the AVA with --bot-flow "<name or id>"',
        )
    again = 'rerun with --bot-flow "<name or id>"'
    passed, line, facts = _found(session, _BOTS, named.strip(), "the bot flow named", again)
    if not passed:
        return passed, line, facts
    flow = facts["flow"]
    held = {
        "id": str(flow["id"]),
        "name": str(flow.get("name") or ""),
        "kind": str(flow.get("kind") or _BOT),
    }
    tested = aimed(project, ava, org)
    wrong = calls_problem(session, held["id"], str(flow["publishedVersion"]), tested)
    if wrong is not None:
        return _missing(f"a bot flow that calls {tested[1]}", f"{held['name']}: {wrong}: {again}")
    said = (
        f"ok: the bot flow {held['name']} ({held['id']}) is published and calls {tested[1]}: "
        "used as it is"
    )
    return True, said, {"botFlow": held, "botFlowNamed": True}


def pinned(configuration: Mapping, agent_id: str) -> list[str]:
    """The AVA versions a bot flow version's Call Agentic Virtual Agent actions name for
    `agent_id`, each once, in order: a bot flow calls the exact version it names, never the AVA's
    latest, until it is published again with another."""
    seen: list[str] = []
    for action in _actions(configuration):
        if action.get("__type") != _CALLS_AVA:
            continue
        if str(action.get("agenticVirtualAgentId") or "") != agent_id:
            continue
        version = str(action.get("agenticVirtualAgentVersion") or "").strip()
        if version and version not in seen:
            seen.append(version)
    return seen


def version_lines(
    session: Session, setup_evidence: Mapping, tested: tuple[str | None, str], latest: str
) -> tuple[list[str], list[str]]:
    """What sms-round says of the AVA version the texts will reach, and the versions the bot
    flow's published version names. A digital bot flow runs the version it names (proven on a
    live round: every text reached it, not the newer latest), so naming an older one than
    `latest` (the AVA's latest ProductionReady version) is a warning. On a voice bot flow the
    version named may be a label only (calls run the latest), so it is a note; a name that is no
    version number ("latest") is said as it is. Two reads; nothing written, and a round is never
    refused for it."""
    agent_id, agent = tested
    bot = setup_evidence.get("botFlow") or {}
    named = f"the bot flow {bot.get('name')}"
    try:
        flow = session.invoke("get_flow", {"flowId": bot.get("id")})
        published = str(flow.get("publishedVersion") or "") if isinstance(flow, Mapping) else ""
        got = session.invoke(
            "get_flow_configuration", {"flowId": bot.get("id"), "version": published or None}
        )
    except HarnessError as exc:
        return [
            f"  which version of {agent} {named} calls could not be read ({exc}); the read-back "
            "says which version the texts reached"
        ], []
    held = got.get("configuration") if isinstance(got, Mapping) else None
    calls = pinned(held, agent_id) if isinstance(held, Mapping) and agent_id else []
    if not calls:
        return [
            f"  {named} names no version of {agent}; the read-back says which version the texts "
            "reached"
        ], []
    said = sms_versions.label(None, dict.fromkeys(calls, 1)) or ""
    where = f"{named} (published {published})" if published else named
    read_back = "the read-back says which version the texts reached"
    if not all(sms_versions.is_number(v) for v in calls):
        return [f"  {where} names {agent} version {said}; {read_back}"], calls
    if [sms_versions.same(v) for v in calls] == [sms_versions.same(latest)]:
        return [
            f"  {where} calls {agent} version {said}, its latest ProductionReady version"
        ], calls
    if bot.get("kind") != DIGITAL:
        return [
            f"  note: {where} names {agent} version {said}, not {latest}; on a voice bot flow "
            "that may be a label only (calls run the latest version), so " + read_back
        ], calls
    return [
        f"  warning: {where} calls {agent} version {said}, not {latest}, its latest "
        f"ProductionReady version: these texts test {said}. To test {latest}, the bot flow's "
        f"owner republishes it with its Call Agentic Virtual Agent actions on {latest}."
    ], calls


def calls_problem(
    session: Session, flow_id: str, version: str, tested: tuple[str | None, str]
) -> str | None:
    """Why a bot flow's published version may not carry a test of the AVA `tested` names, in
    plain words; None when it calls that AVA and no other."""
    agent_id, agent_name = tested
    if agent_id is None:
        return f"which AVA it should call is not known yet: sms-target names {agent_name}"
    try:
        got = session.invoke("get_flow_configuration", {"flowId": flow_id, "version": version})
    except HarnessError as exc:
        return f"its published version {version} could not be read ({exc}): it is never assumed"
    held = got.get("configuration") if isinstance(got, Mapping) else None
    if not isinstance(held, Mapping):
        return "the org answered no configuration for its published version"
    called = {
        str(a.get("agenticVirtualAgentId") or ""): a.get("agenticVirtualAgentName")
        for a in _actions(held)
        if a.get("__type") == _CALLS_AVA
    }
    if not called:
        return "it calls no AVA"
    others = {i: n for i, n in called.items() if i != agent_id}
    if others:
        named = ", ".join(f"{n or 'an AVA'} ({i or 'no id'})" for i, n in others.items())
        return f"it calls {named}, not only {agent_name} ({agent_id})"
    return None


def _actions(node: object) -> Iterator[Mapping]:
    if isinstance(node, Mapping):
        if "__type" in node:
            yield node
        for value in node.values():
            yield from _actions(value)
    elif isinstance(node, list):
        for item in node:
            yield from _actions(item)


def inbound_check(project: Project, session: Session, named: str) -> Check:
    """The customer's own inbound message flow named by --inbound-flow: published, of the org's
    own (never one SMS testing created), used as it is."""
    again = 'rerun with --inbound-flow "<name or id>"'
    label = f'inbound message flow "{named.strip()}"'
    passed, line, facts = _found(session, _MESSAGE, named.strip(), label, again)
    if not passed:
        return passed, line, facts
    flow = facts["flow"]
    shown = f"{flow.get('name')} ({flow['id']})"
    if str(flow["id"]) in sms_state.owned(project, session.org):
        return _missing(label, f"{shown} is a flow sms-enable created, not the org's own: {again}")
    said = f"ok: inbound message flow {shown} is published in {session.org}: used as it is"
    return True, said, {"inboundFlow": {"id": str(flow["id"]), "name": str(flow.get("name"))}}


def check_current(project: Project, ava: str, session: Session, setup_evidence: dict) -> None:
    """Refuse a test through a bot flow you named that no longer calls the AVA the test is
    recorded against, and no other (edited, unpublished or gone since sms-enable). One read of
    the flow and one of its version; nothing written."""
    if not setup_evidence.get("botFlowNamed"):
        return
    bot = setup_evidence.get("botFlow") or {}
    try:
        flow = session.invoke("get_flow", {"flowId": bot.get("id")})
    except HarnessError as exc:
        wrong = f"it could not be read ({exc})"
    else:
        version = flow.get("publishedVersion") if isinstance(flow, Mapping) else None
        tested = aimed(project, ava, session.org)
        wrong = (
            calls_problem(session, str(bot.get("id")), str(version), tested)
            if version
            else "it has no published version"
        )
    if wrong is not None:
        raise sms_state.SmsRefused(
            f"the bot flow {bot.get('name')} ({bot.get('id')}) no longer carries this test: "
            f"{wrong}. Nothing was texted."
        )
