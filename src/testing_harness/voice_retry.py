"""The two stops of the bundled dialin-setup's apply that voice-enable works around itself
(voice_setup runs the apply), each met on a real org:

- A new trunk Genesys did not list yet: it was there a few seconds later, so the apply runs again
  after TRUNK_WAIT_SECONDS.
- A call route the org's OAuth client may create only in the division of the test line's flows:
  this tool creates it there (gc-call-routing create-route --division-id). Genesys then takes a
  while to list a new route: an apply sent at once did not see it, tried to create it again and
  stopped on the same permission. So the apply runs again only once the bundled dry run
  (which writes nothing) lists the route, asked ROUTE_POLLS times, ROUTE_WAIT_SECONDS apart.

Each is worked around once per enable. A stop this tool already worked around names what it did
(never the bundled advice, nor a permission an admin would be asked for in vain), and keeps the
rule that running voice-enable again resumes."""

from __future__ import annotations

from collections.abc import Callable

from testing_harness.voice_answers import said
from testing_harness.voice_cli import MAIN, VoiceRunner
from testing_harness.voice_config import CALL_ROUTE, TRUNK

TRUNK_WAIT_SECONDS = 5  # a new trunk Genesys did not list yet was there a few seconds later
ROUTE_WAIT_SECONDS = 10
ROUTE_POLLS = 12  # two minutes
NOT_FOUND_YET = "could not be found by name yet"
NO_PERMISSION = "missing the following permission"
NO_REASON = "dialin-setup gave no reason"
DIVISION = "the call route was created in the flows' division"
NOT_LISTED = (
    f"{DIVISION} but the org had not listed it after "
    f"{ROUTE_POLLS * ROUTE_WAIT_SECONDS // 60} minutes: run voice-enable again (it resumes)"
)
_AGAIN = {
    TRUNK: (
        f"made, and still not listed when this tool waited {TRUNK_WAIT_SECONDS} seconds and ran "
        "dialin-setup again: run voice-enable again in a minute (it resumes)"
    ),
    CALL_ROUTE: (
        "this tool created it in the flows' division and the org lists it, yet dialin-setup "
        "stopped there again"
    ),
}


def stopped(stop: dict) -> str:
    """A stop as a reason: its step's label, then why it stopped."""
    why = stop.get("reason") or stop.get("detail") or NO_REASON
    return f"{stop.get('label') or stop.get('step')}: {why}"


def kind(stop: dict) -> str | None:
    """The stop's kind (TRUNK, CALL_ROUTE) when this tool works around it, else None."""
    reason = str(stop.get("reason") or "")
    if stop.get("step") == "trunk" and NOT_FOUND_YET in reason:
        return TRUNK
    if stop.get("step") == "call_route" and NO_PERMISSION in reason:
        return CALL_ROUTE
    return None


def again(worked: str, stop: dict) -> str:
    """The reason when a stop this tool worked around comes back: what this tool did, then, for
    the route, what dialin-setup said this time."""
    label = stop.get("label") or stop.get("step")
    if worked == TRUNK:
        return f"{label}: {_AGAIN[TRUNK]}"
    return f"{label}: {_AGAIN[CALL_ROUTE]}: {stop.get('reason') or NO_REASON}"


def create_route(
    cli: VoiceRunner,
    stop: dict,
    answer: dict,
    inbound: str | None,
    division_id: str,
    planned: str | None = None,
) -> tuple[dict | None, str | None]:
    """The call route in the flows' division: (the route this create made, {"id": the id its
    answer holds, else None, "name": the name it was created under}, or None when it made none: a
    create that answered a failure, or as a dry run, made nothing; None once made, else the reason
    the setup stops, naming that this create failed too). Named as route_name says. Only the id or
    the name kept here makes a route found later this one's."""
    number = answer.get("dial_in_number")
    name = route_name(planned, stop.get("name"), number)
    if not (inbound and number and name and division_id):
        return None, _failed_too(stop, "the route's name, number or inbound flow is not known")
    made = cli.run(
        "gc-call-routing", "create-route", "--name", name, "--flow-id", inbound,
        "--set-dnis", number, "--division-id", division_id, "--confirm-apply",
    )  # fmt: skip
    if made.get("ok") and made.get("dryRun") is False:
        response = made.get("response") if isinstance(made.get("response"), dict) else {}
        return {"id": str(response["id"]) if response.get("id") else None, "name": name}, None
    return None, _failed_too(stop, said(made))


def route_name(planned: str | None, stopped_as: str | None, number: str | None) -> str | None:
    """The name this tool creates the call route under: the one config.json plans (the scan
    printed it; the stopped step's own is the bundle's default for the AVA, which a second line
    for the same AVA already holds). The bundled setup names its step otherwise only when the org
    already holds a route of the planned name: it then falls back to its default for the AVA, or,
    when the plan was that default, adds the number's last four digits (dialin-setup.js
    planRoute). So a planned name the org holds gets those four digits too, as the bundle's own
    rule. With no plan readable, the stopped step's name."""
    if not planned:
        return stopped_as
    if stopped_as in (None, planned) or not number:
        return planned
    return f"{planned} {str(number)[-4:]}"


def _failed_too(stop: dict, why: str) -> str:
    return f"{stopped(stop)}; creating it in the flows' division failed too: {why}"


def wait_listed(cli: VoiceRunner, slug: str, sleep: Callable[[float], object]) -> str | None:
    """None once the bundled dry run lists the route made a moment ago: its call route step no
    longer plans a create (it reads reuse or ok; any other action would not change by waiting).
    Asked ROUTE_POLLS times, each after ROUTE_WAIT_SECONDS; else why the setup stops."""
    for _ in range(ROUTE_POLLS):
        sleep(ROUTE_WAIT_SECONDS)
        planned = cli.run(MAIN, "dialin-setup", "--slug", slug)
        steps = [step for step in planned.get("steps") or [] if isinstance(step, dict)]
        route = next((step for step in steps if step.get("step") == "call_route"), None)
        if route is None:
            return f"{DIVISION}, then dialin-setup's dry run gave no plan: {said(planned)}"
        if route.get("action") != "create":
            return None
    return NOT_LISTED
