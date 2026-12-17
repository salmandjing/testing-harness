"""The org tools, called by name: `call(tool, args)` is the `ToolInvoker` every command reaches
an org through (session.org_invoker). `TOOLS` is every org read; `SMS_TOOLS` is what an SMS test
needs of Open Messaging and Architect, its writes among them (sms_wiring.py), each refused unless
confirmed and only on an object an SMS test named.

`call` is synchronous, like its callers: it runs the tool on its own event loop, so it cannot
be called from inside a running one (a thread of its own is fine). Arguments and results are
plain JSON: the arguments are checked against the tool's parameters before anything is sent,
and a result is always an object.

A tool that fails, is given arguments it does not take, is not known, or returns no object
raises HarnessToolError, a HarnessError that names the tool and keeps the underlying message.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import types
import typing
from collections.abc import Awaitable, Callable

from testing_harness.harness.client import HarnessError
from testing_harness.org import sms_wiring, wiring

Tool = Callable[..., Awaitable[dict]]

# Every org read, by the name its caller uses. All of them only read.
TOOLS: dict[str, Tool] = {
    tool.__name__: tool
    for tool in (
        wiring.whoami,
        wiring.check_access,
        wiring.check_voice_access,
        wiring.list_required_permissions,
        wiring.get_ava,
        wiring.get_latest_saved_version,
        wiring.get_latest_published_version,
        wiring.get_data_action_schema,
        wiring.list_resources,
        wiring.list_flows,
        wiring.list_bot_flows,
        wiring.list_call_routes,
        wiring.list_speech,
        wiring.get_flow_execution,
        wiring.get_execution_settings,
        wiring.get_limits,
        wiring.get_ava_turn_peak,
        wiring.list_bot_flow_calls,
        wiring.get_ava_window_metrics,
        wiring.get_genesys_status,
    )
}
# What an SMS test needs of the org, by the name its caller uses: some read, some write.
SMS_TOOLS: dict[str, Tool] = {
    tool.__name__: tool
    for tool in (
        sms_wiring.list_open_messaging_integrations,
        sms_wiring.create_open_messaging_integration,
        sms_wiring.route_message_recipient,
        sms_wiring.delete_open_messaging_integration,
        sms_wiring.send_open_message,
        sms_wiring.get_message_conversation,
        sms_wiring.end_message_conversation,
        sms_wiring.get_flow,
        sms_wiring.get_flow_configuration,
        sms_wiring.create_flow,
        sms_wiring.delete_flow,
    )
}


class HarnessToolError(HarnessError):
    """A tool call failed: the tool raised, refused its arguments, is not known, or returned no
    object."""

    def __init__(self, tool: str, message: str) -> None:
        self.tool = tool
        super().__init__(f"{tool}: {message}")


def call(tool: str, args: dict) -> dict:
    """Run the tool named `tool` with `args` and return its result, an object of plain JSON.
    Any failure raises HarnessToolError, naming the tool: an unknown tool, arguments the tool
    does not take, an error inside the tool, a result that is no object."""
    found = (TOOLS.get(tool) or SMS_TOOLS.get(tool)) if isinstance(tool, str) else None
    if found is None:
        known = ", ".join(sorted({**TOOLS, **SMS_TOOLS}))
        raise HarnessToolError(str(tool), f"unknown tool; the tools are {known}")
    bound = _arguments(tool, found, args)
    if _loop_is_running():
        raise HarnessToolError(tool, "cannot be called from inside a running event loop")
    try:
        result = asyncio.run(found(**bound))
    except Exception as exc:  # the caller gets one kind of error, with the tool's own message
        raise HarnessToolError(tool, str(exc) or type(exc).__name__) from exc
    if not isinstance(result, dict):
        raise HarnessToolError(tool, f"returned no object (got {type(result).__name__})")
    try:
        return json.loads(json.dumps(result))
    except (TypeError, ValueError) as exc:
        raise HarnessToolError(tool, f"returned a result that is not plain JSON: {exc}") from exc


def _loop_is_running() -> bool:
    """Whether this thread already runs an event loop (asyncio.run would refuse to start one)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _arguments(tool: str, found: Tool, args: object) -> dict:
    """The arguments as the tool takes them, checked before the tool runs: an object of plain
    JSON, every name one of the tool's parameters, every required one given, every value of its
    parameter's type. HarnessToolError names what is wrong."""
    if not isinstance(args, dict):
        raise HarnessToolError(tool, f"arguments must be an object, got {type(args).__name__}")
    try:
        given = json.loads(json.dumps(args))
    except (TypeError, ValueError) as exc:
        raise HarnessToolError(tool, f"arguments are not plain JSON: {exc}") from exc
    parameters = inspect.signature(found).parameters
    unknown = sorted(set(given) - set(parameters))
    if unknown:
        raise HarnessToolError(
            tool,
            f"unexpected argument(s) {', '.join(unknown)}; it takes "
            f"{', '.join(parameters) or 'none'}",
        )
    missing = [
        name
        for name, parameter in parameters.items()
        if parameter.default is inspect.Parameter.empty and name not in given
    ]
    if missing:
        raise HarnessToolError(tool, f"missing argument(s) {', '.join(missing)}")
    hints = typing.get_type_hints(found)
    for name, value in given.items():
        if not _fits(value, hints[name]):
            raise HarnessToolError(
                tool,
                f"argument {name} must be {_said(hints[name])}, got {type(value).__name__}",
            )
    return given


def _fits(value: object, hint: object) -> bool:
    """Whether a JSON value is of a parameter's type: str, int, bool, list[str], or one of
    those or None. A boolean is not a number here, and a number is not text."""
    if hint is None or hint is type(None):
        return value is None
    origin = typing.get_origin(hint)
    if origin in (typing.Union, types.UnionType):
        return any(_fits(value, option) for option in typing.get_args(hint))
    if origin is list:
        (item,) = typing.get_args(hint)
        return isinstance(value, list) and all(_fits(entry, item) for entry in value)
    if hint is bool:
        return isinstance(value, bool)
    if hint is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if hint is str:
        return isinstance(value, str)
    raise TypeError(f"a tool parameter of type {hint!r} is not one the dispatcher checks")


def _said(hint: object) -> str:
    """A parameter's type in words: "text", "a list of text or null"."""
    if hint is None or hint is type(None):
        return "null"
    origin = typing.get_origin(hint)
    if origin in (typing.Union, types.UnionType):
        return " or ".join(_said(option) for option in typing.get_args(hint))
    if origin is list:
        (item,) = typing.get_args(hint)
        return f"a list of {_said(item)}"
    return {bool: "true or false", int: "a whole number", str: "text"}.get(hint, str(hint))
