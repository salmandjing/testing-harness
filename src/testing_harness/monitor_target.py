"""What the Monitor reads: a Monitor target names one AVA of an org and the bot flows that carry
its calls. `monitor-target` records it (it reads the org and writes nothing there), and the lane
the Monitor reads in an org is built from the latest target of each AVA key there: the flows are
the targets' flows together, and the lane begins at the earliest target's start.

The flows are the ones you name, or the ones found: each bot flow of the org is read over the
last days, and a flow is kept when a turn of one of its calls was answered by the AVA."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta

from testing_harness.harness.client import HarnessError, McpHarnessReader, ToolInvoker
from testing_harness.monitor_lane import aware
from testing_harness.monitor_live import PRODUCTION, TEST_LINE, NumberLane
from testing_harness.project import Project, Record

MONITOR_TARGET_STAGE = "Monitor target"
DISCOVERY_SPAN = timedelta(days=7)  # how far back a flow's calls are read to find the AVA in them
DISCOVERY_FLOWS = 80  # the most flows one discovery reads: beyond it, name the flow with --flow
LISTED = 20  # the most flows a refusal lists
FLOWS_READ = "list_bot_flows"
CALLS_READ = "list_bot_flow_calls"


class TargetRefused(ValueError):
    """The target cannot be settled: the message says why and what to do. Nothing was recorded."""


# --- the lane, from the targets -------------------------------------------------------------


def targets(project: Project, org: str) -> dict[str, Record]:
    """Each AVA key's Monitor target in `org`: its latest passing record, so running
    `monitor-target` again for a key replaces its target. The keys in the project's order."""
    found = {}
    for ava in project.avas:
        record = project.latest(ava, org, MONITOR_TARGET_STAGE)
        if record is not None:
            found[ava] = record
    return found


def lane_of(project: Project, org: str) -> NumberLane | None:
    """The lane the Monitor reads in `org`, from its Monitor targets; None when it has none.
    Production for an org whose purpose is production (the tiles and the status judge the last
    24 hours, the history every kept call), else a test lane (the tiles cover every kept call
    since the lane began). Its flows are the targets' flows together, each once; `agents` maps
    each target's agentId to its AVA key; it begins at the earliest target's `since`."""
    held = targets(project, org)
    if not held:
        return None
    flows = [
        flow.get("id")
        for record in held.values()
        for flow in record.evidence.get("flows") or []
        if isinstance(flow, Mapping)
    ]
    agents = {
        record.evidence["agentId"]: ava
        for ava, record in held.items()
        if record.evidence.get("agentId")
    }
    starts = [record.evidence.get("since") or record.at for record in held.values()]
    return NumberLane(
        kind=PRODUCTION if project.orgs[org].is_production else TEST_LINE,
        org=org,
        since=min(starts, key=_when),
        flows=tuple(dict.fromkeys(flow for flow in flows if flow)),
        agents=agents,
    )


def _when(text: object) -> datetime:
    return aware(text) or datetime.max.replace(tzinfo=UTC)


# --- settling a target's flows ----------------------------------------------------------------


def earlier(one: str, other: str) -> bool:
    """Whether the time `one` is before `other`, whatever way each is written."""
    return _when(one) < _when(other)


def since_of(given: str | None, now: str) -> str:
    """When a target begins: `--since` (a day, YYYY-MM-DD) at 00:00 UTC, else 00:00 UTC seven
    days before the command (DISCOVERY_SPAN, the span the flows were found in), so the first
    snapshot shows the week that led here and not an empty page. TargetRefused for a day that is
    no day, or one after now."""
    if given is None:
        start = (_when(now) - DISCOVERY_SPAN).date()
        return f"{start.isoformat()}T00:00:00Z"
    try:
        day = date.fromisoformat(given.strip())
    except ValueError:
        raise TargetRefused(f"--since takes a day as YYYY-MM-DD: got {given!r}") from None
    start = f"{day.isoformat()}T00:00:00Z"
    if _when(start) > _when(now):
        raise TargetRefused(f"--since {given} is after today: a target begins now or earlier")
    return start


def bot_flows(invoke: ToolInvoker, name: str | None = None) -> tuple[list[dict], bool]:
    """The org's bot flows ({id, name, type, publishedVersion}), those whose name holds `name`
    when one is given, and whether the listing was cut short."""
    got = invoke(FLOWS_READ, {"name": name} if name else {})
    flows = [
        flow for flow in got.get("flows") or [] if isinstance(flow, Mapping) and flow.get("id")
    ]
    return [dict(flow) for flow in flows], bool(got.get("truncated"))


def named_flow(invoke: ToolInvoker, named: str, listed: tuple[list[dict], bool]) -> dict:
    """The one bot flow `--flow` names: the flow with exactly this id, else the one with exactly
    this name (case does not matter). `listed` is the org's bot flows and whether that listing
    was cut short: when it was and the flow is not in it, the org is asked for the flows named
    like it. None, or several, is a TargetRefused that lists what was found."""
    wanted = named.strip()
    if not wanted:
        raise TargetRefused("--flow is empty: give a bot flow's id or its name")
    flows, cut = listed
    found = _matches(flows, wanted)
    if not found and cut:
        flows = bot_flows(invoke, wanted)[0]
        found = _matches(flows, wanted)
    if len(found) == 1:
        return _flow(found[0])
    if not found:
        raise TargetRefused(
            f"no bot flow has the id or the name {wanted!r}. {_listing(flows)} Give --flow a "
            "bot flow's id or its exact name. Nothing was recorded."
        )
    ids = ", ".join(f"{flow.get('name')} ({flow.get('id')})" for flow in found)
    raise TargetRefused(
        f"{len(found)} bot flows are named {wanted!r}: {ids}. Give --flow the id of the one you "
        "mean. Nothing was recorded."
    )


def _matches(flows: Sequence[Mapping], wanted: str) -> list[Mapping]:
    """The flow with exactly this id; else every flow with exactly this name, whatever its case."""
    by_id = [flow for flow in flows if flow.get("id") == wanted]
    if by_id:
        return by_id[:1]
    name = wanted.casefold()
    return [flow for flow in flows if str(flow.get("name") or "").casefold() == name]


def _listing(flows: Sequence[Mapping]) -> str:
    """The flows a refusal names, LISTED at most."""
    if not flows:
        return "The org lists no bot flow like it."
    shown = [f"{flow.get('name')} ({flow.get('id')})" for flow in flows[:LISTED]]
    more = f", and {len(flows) - LISTED} more" if len(flows) > LISTED else ""
    return f"The org's bot flows: {', '.join(shown)}{more}."


def _flow(flow: Mapping) -> dict:
    return {"id": str(flow.get("id")), "name": str(flow.get("name") or "")}


def discover(
    invoke: ToolInvoker,
    agent_id: str,
    listed: tuple[list[dict], bool],
    now: str,
    say: Callable[[str], None] = print,
) -> list[dict]:
    """The bot flows that carry the AVA's calls: each bot flow of the org is read over the last
    DISCOVERY_SPAN, and kept when a turn of one of its calls was answered by `agent_id`. One line
    a flow read (`say`). At most DISCOVERY_FLOWS flows are read: an org with more is told so, and
    to name the flow with --flow. A flow whose read failed, or was cut at its page limit before
    the AVA showed, is said so and not kept. No flow found is a TargetRefused."""
    flows, cut = listed
    scanned = flows[:DISCOVERY_FLOWS]
    beyond = len(flows) > len(scanned) or cut
    until = _when(now)
    span = {"since": (until - DISCOVERY_SPAN).isoformat(), "until": until.isoformat()}
    days = DISCOVERY_SPAN.days
    say(
        f"looking for the AVA in {len(scanned)} bot flows, each one's calls of the last {days} days"
    )
    found, unsure = [], []
    for flow in scanned:
        name = flow.get("name") or flow.get("id")
        try:
            got = invoke(CALLS_READ, {"botFlowId": flow["id"], **span})
        except HarnessError as exc:
            unsure.append(name)
            say(f"  {name}: could not be read ({type(exc).__name__})")
            continue
        calls = [call for call in got.get("calls") or [] if isinstance(call, Mapping)]
        if _answered(calls, agent_id):
            found.append(_flow(flow))
            say(f"  {name}: {_calls(len(calls))}, the AVA answered there")
        elif got.get("truncated"):
            unsure.append(name)
            say(f"  {name}: {_calls(len(calls))} read of more (its page limit), the AVA not seen")
        else:
            say(f"  {name}: {_calls(len(calls))}, none answered by the AVA")
    if beyond:
        say(
            f"  only {len(scanned)} flows were read (the most one run reads is "
            f"{DISCOVERY_FLOWS}): a flow beyond them is named with --flow <id or name>"
        )
    if not found:
        more = f" Not judged: {', '.join(map(str, unsure))}." if unsure else ""
        raise TargetRefused(
            f"no bot flow read had a call the AVA answered in the last {days} days.{more} Name "
            "the bot flow that calls it with --flow <id or name> (the flow needs no call yet). "
            "Nothing was recorded."
        )
    return found


def _answered(calls: Sequence[Mapping], agent_id: str) -> bool:
    """Whether a turn of one of the calls was answered by the AVA."""
    return any(
        isinstance(turn, Mapping) and turn.get("agentId") == agent_id
        for call in calls
        for turn in call.get("turns") or []
    )


def _calls(n: int) -> str:
    return "1 call" if n == 1 else f"{n} calls"


def settle(
    invoke: ToolInvoker,
    agent_id: str,
    named: Sequence[str],
    now: str,
    say: Callable[[str], None] = print,
) -> list[dict]:
    """The target's flows ({id, name}, each once): the ones `named` (named_flow), or with none
    named the ones found (discover). TargetRefused when the org's bot flows cannot be listed."""
    try:
        listed = bot_flows(invoke)
        found = [named_flow(invoke, one, listed) for one in named]
    except HarnessError as exc:
        raise TargetRefused(f"the org's bot flows could not be listed: {exc}") from None
    if not named:
        return discover(invoke, agent_id, listed, now, say)
    return list({flow["id"]: flow for flow in found}.values())


def read_ava(invoke: ToolInvoker, agent_id: str) -> tuple[str, str | None]:
    """The AVA's name and the version a call reaches (its latest published one; None when it was
    never published). TargetRefused when the org has no such AVA."""
    reader = McpHarnessReader(invoke)
    try:
        held = reader.get_ava(agent_id)
        version = reader.get_latest_published_version(agent_id)
    except HarnessError as exc:
        raise TargetRefused(
            f"AVA {agent_id} could not be read: {exc}. Nothing was recorded."
        ) from None
    name = str(held.get("name") or "").strip()
    found = str((version or {}).get("version") or "").strip()
    return name, found or None


def target_evidence(
    agent_id: str,
    agent_name: str,
    version: str | None,
    flows: Sequence[Mapping],
    org_id: str,
    since: str,
) -> dict:
    """What a Monitor target record holds."""
    return {
        "agentId": agent_id,
        "agentName": agent_name,
        "version": version,
        "flows": [_flow(flow) for flow in flows],
        "orgId": org_id,
        "since": since,
    }


def recorded_lines(ava: str, org: str, evidence: Mapping) -> list[str]:
    """What `monitor-target` prints of the target it recorded."""
    version = evidence.get("version")
    reaches = f"published version {version}" if version else "no published version yet"
    flows = evidence.get("flows") or []
    return [
        f"Monitor target: {ava} in {org} is {evidence.get('agentName')} "
        f"({evidence.get('agentId')}), {reaches}",
        *(f"  bot flow: {flow.get('name')} ({flow.get('id')})" for flow in flows),
        f"  calls are read from {evidence.get('since')}",
        "  read only: nothing in the org was changed",
    ]
