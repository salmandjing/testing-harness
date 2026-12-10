"""The three objects voice-cleanup deletes itself: the bot flow and the DID pool, which the
bundled teardown always keeps (teardown.js: the DID pool is a keepAlways, the bot flow is kept in
direct mode), and the BYOC trunk, which it can never delete (its sibling delete never sends
--force, and a BYOC Cloud trunk's own trunk instances count as references). Each goes by the id the
project's records hold, only after it is read live and matches what was recorded exactly (the flow's
and the trunk's name, the pool's one number), and only after the helper's own dry run names exactly
that object; then the helper's delete with its confirmations. --allow-consumers and --force are sent
only when nothing but what this cleanup removed (the AVA's deleted inbound flow, still listed for a
while) or the trunk's own instances stands in the way."""

from __future__ import annotations

from typing import NamedTuple

from testing_harness.voice_answers import gone, said
from testing_harness.voice_cli import VoiceCliError, VoiceRefused, VoiceRunner
from testing_harness.voice_config import BOT_FLOW, DID_POOL, TRUNK

# The helpers' confirmations for a delete (teardown.js siblingCommand): a write, destructive, and
# for a DID pool high impact; a flag a delete does not need is ignored.
DELETE_FLAGS = ("--confirm-apply", "--confirm-delete", "--confirm-high-impact")
# gc-architect.js:1076: a flow delete, its dry run included, is refused while any consumer is
# listed, unless this flag is sent; generic.js:474: a delete with --confirm-apply is refused while
# its dependency scan lists any reference, unless this one is.
ALLOW_CONSUMERS = "--allow-consumers"
FORCE = "--force"
_INSTANCE = " Trunk "  # Genesys names a BYOC trunk's instances "<trunk name> Trunk <id>"


class Own(NamedTuple):
    """One object voice-cleanup deletes itself: its OBJECTS key, the id and name the records hold
    (a DID pool's name is its number), and for a bot flow the inbound flow id its AVA's
    setup recorded when this cleanup deleted that flow or found it gone (else None)."""

    key: str
    object_id: str
    name: str
    gone_inbound: str | None = None


def delete_own(cli: VoiceRunner, own: list[Own]) -> dict[str, str | None]:
    """Each object deleted in turn: its fate by id, None once gone (already gone included), else
    why it is still there."""
    fate: dict[str, str | None] = {}
    for item in own:
        try:
            if item.key == BOT_FLOW:
                fate[item.object_id] = _delete_flow(cli, item)
            elif item.key == DID_POOL:
                fate[item.object_id] = _delete_pool(cli, item.object_id, item.name)
            elif item.key == TRUNK:
                fate[item.object_id] = _delete_trunk(cli, item.object_id, item.name)
            else:
                fate[item.object_id] = "voice-cleanup does not delete this kind of object itself"
        except (VoiceCliError, VoiceRefused) as exc:
            # What was deleted before this is still recorded; this object is named as left.
            fate[item.object_id] = f"a bundled command stopped: {exc}"
    return fate


# --- the bot flow ------------------------------------------------------------------------


def _delete_flow(cli: VoiceRunner, item: Own) -> str | None:
    """The bot flow, while its live name is the name recorded at setup."""
    flow_id, name = item.object_id, item.name
    status = cli.run("gc-architect", "flow-status", "--flow-id", flow_id)
    if gone(status):
        return None
    if not status.get("ok"):
        return f"its state could not be read: {said(status)}"
    flow = _dict(status.get("flow"))
    if flow.get("deleted") is True:
        return None
    live = flow.get("name")
    if live != name:
        return f"its live name {live!r} is not {name!r}, the name recorded at setup"
    return _delete_unused(cli, flow_id, name, item.gone_inbound)


def _delete_unused(cli: VoiceRunner, flow_id: str, name: str, inbound: str | None) -> str | None:
    """The flow's delete once its consumers are read: as it is when none is listed, with
    --allow-consumers when each is the AVA's inbound flow this cleanup removed (Genesys lists a
    deleted consumer for a while, and the helper refuses on any), never otherwise."""
    listed = cli.run(
        "gc-architect", "flow-dependencies", "--flow-id", flow_id, "--direction", "consumers"
    )
    consumers, why = _consumers(listed)
    if why is None:
        why = _in_the_way(consumers, inbound)
    if why is not None:
        return why
    extra = (ALLOW_CONSUMERS,) if consumers else ()
    args = ("--resource", "flow", "--id", flow_id)
    plan, why = _planned(cli, "gc-architect", args, {"name": name}, extra)
    if why is None and consumers:
        why = _in_the_dry_run(plan, inbound)
    return why if why is not None else _applied(cli, "gc-architect", args, extra)


def _consumers(answer: dict) -> tuple[list[dict], str | None]:
    """The rows flow-dependencies lists as using the flow (gc-architect.js:2499-2500: `consumers`
    holds `entities` and `truncated`), and why they cannot be read in full (None: they can)."""
    block = _dict(answer.get("consumers"))
    entities = block.get("entities")
    if not answer.get("ok") or not isinstance(entities, list):
        return [], f"its consumers could not be read, so nothing was deleted: {said(answer)}"
    if block.get("truncated") is not False:
        cut = "its consumers could not be read in full (the listing was cut short)"
        return [], f"{cut}, so nothing was deleted"
    return [row for row in entities if isinstance(row, dict)], None


def _in_the_dry_run(plan: dict, inbound: str | None) -> str | None:
    """Why the consumers the delete's dry run read, just before the delete, keep the flow
    (gc-architect.js:1092: `consumers` holds the rows, or why they could not be read)."""
    listed = plan.get("consumers")
    if not isinstance(listed, list):
        unread = f"its delete's dry run could not read its consumers ({listed})"
        return f"{unread}, so nothing was deleted"
    return _in_the_way(listed, inbound)


def _removed(row: object, inbound: str | None) -> bool:
    """Whether a consumer row is the AVA's recorded inbound flow, listed as deleted."""
    if not inbound or not isinstance(row, dict):
        return False
    return row.get("deleted") is True and row.get("id") == inbound


def _in_the_way(consumers: list, inbound: str | None) -> str | None:
    """Why these consumers keep the flow (None: each is the AVA's recorded inbound flow, which
    this cleanup removed and dependency tracking lists as deleted)."""
    others = [row for row in consumers if not _removed(row, inbound)]
    if not others:
        return None
    named = "; ".join(_consumer(row) for row in others)
    return (
        f"it is still used by {named}: only the AVA's own inbound flow, once voice-cleanup "
        "removed it, may still be listed, so nothing was deleted"
    )


def _consumer(row: object) -> str:
    if not isinstance(row, dict):
        return repr(row)
    deleted = " (deleted)" if row.get("deleted") is True else ""
    return f"{row.get('type')} {row.get('name')!r} ({row.get('id')}){deleted}"


# --- the DID pool and the trunk ---------------------------------------------------------------


def _delete_pool(cli: VoiceRunner, pool_id: str, number: str) -> str | None:
    """The DID pool, while it holds the number recorded at setup and no other."""
    got = cli.run("gc-telephony", "get", "--resource", "did-pool", "--id", pool_id)
    if gone(got):
        return None
    if not got.get("ok"):
        return f"it could not be read: {said(got)}"
    pool = _dict(got.get("summary"))
    if pool.get("state") == "deleted":
        return None
    held = {"startPhoneNumber": number, "endPhoneNumber": number}
    if any(pool.get(field) != value for field, value in held.items()):
        return (
            f"it holds {pool.get('startPhoneNumber')} to {pool.get('endPhoneNumber')}, not only "
            f"{number}, the number recorded at setup"
        )
    return _delete(cli, "gc-telephony", ("--resource", "did-pool", "--id", pool_id), held)


def _delete_trunk(cli: VoiceRunner, trunk_id: str, name: str) -> str | None:
    """The BYOC trunk, while its live name is the name recorded at setup and nothing references
    it but its own trunk instances: then with --force, which the helper needs for those."""
    args = ("--resource", "trunk-base", "--id", trunk_id)
    got = cli.run("gc-telephony", "get", *args)
    if gone(got):
        return None
    if not got.get("ok"):
        return f"it could not be read: {said(got)}"
    trunk = _dict(got.get("summary"))
    if trunk.get("state") == "deleted":
        return None
    if trunk.get("name") != name:
        return f"its live name {trunk.get('name')!r} is not {name!r}, the name recorded at setup"
    plan, why = _planned(cli, "gc-telephony", args, {"name": name})
    if why is not None:
        return why
    instances, why = _references(plan, name)
    if why is not None:
        return why
    return _applied(cli, "gc-telephony", args, (FORCE,) if instances else ())


def _references(plan: dict, name: str) -> tuple[bool, str | None]:
    """From the trunk delete's dry run (generic.js:468-480 `dependencies`; dependencies.js:94-121
    the trunk base scan: `references` rows of type, id, name, `unreadable`, `truncated`): whether
    anything references it, and why it may not be deleted (None: every reference is one of its
    own trunk instances, of type trunk and named "<name> Trunk ...")."""
    scan = _dict(plan.get("dependencies"))
    references = scan.get("references")
    if scan.get("applicable") is not True or not isinstance(references, list):
        unscanned = "its delete's dry run scanned nothing that may reference it"
        return False, f"{unscanned}, so nothing was deleted"
    if scan.get("unreadable") or scan.get("truncated") is not False:
        unread = scan.get("unreadable") or "the scan was cut short"
        why = f"its delete's dry run could not read everything that may reference it ({unread})"
        return False, f"{why}, so nothing was deleted"
    others = [row for row in references if not _own_instance(row, name)]
    if others:
        named = "; ".join(_reference(row) for row in others)
        why = f"it is still referenced by {named}, not only by its own trunk instances"
        return False, f"{why}, so nothing was deleted"
    return bool(references), None


def _own_instance(row: object, name: str) -> bool:
    """Whether a reference row is one of the trunk's own instances: a trunk named after it."""
    if not isinstance(row, dict) or row.get("type") != "trunk":
        return False
    return str(row.get("name") or "").startswith(f"{name}{_INSTANCE}")


def _reference(row: object) -> str:
    if not isinstance(row, dict):
        return repr(row)
    if row.get("count") is not None:
        return f"{row.get('count')} {row.get('type')}"
    return f"{row.get('type')} {row.get('name')!r} ({row.get('id')})"


# --- the helpers' delete ----------------------------------------------------------------------


def _delete(cli: VoiceRunner, skill: str, args: tuple[str, ...], expect: dict) -> str | None:
    """The helper's delete: its dry run, then the delete with its confirmations."""
    _, why = _planned(cli, skill, args, expect)
    return why if why is not None else _applied(cli, skill, args, ())


def _planned(
    cli: VoiceRunner, skill: str, args: tuple[str, ...], expect: dict, extra: tuple[str, ...] = ()
) -> tuple[dict, str | None]:
    """The helper's delete dry run (with `extra` flags): its plan, and why the delete may not go
    on (None: the plan names this object, its id and a path ending in that id, as it was read)."""
    object_id = args[-1]
    planned = cli.run(skill, "delete", *args, *extra)
    plan = _dict(planned.get("plan"))
    before = _dict(plan.get("before"))
    if not planned.get("ok") or planned.get("dryRun") is not True:
        return plan, f"its delete's dry run refused: {said(planned)}"
    same_id = before.get("id") == object_id
    same_path = str(plan.get("path") or "").endswith(f"/{object_id}")
    if not (same_id and same_path) or any(before.get(k) != v for k, v in expect.items()):
        shown = f"{before.get('name') or before.get('id')!r} at {plan.get('path')}"
        return plan, f"its delete's dry run named {shown}, not this object, so nothing was deleted"
    return plan, None


def _applied(cli: VoiceRunner, skill: str, args: tuple[str, ...], extra: tuple[str, ...]):
    """The delete itself, with `extra` flags and the confirmations: None once applied."""
    done = cli.run(skill, "delete", *args, *extra, *DELETE_FLAGS)
    if done.get("ok") and done.get("dryRun") is False:
        return None
    return f"its delete failed: {said(done)}"


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}
