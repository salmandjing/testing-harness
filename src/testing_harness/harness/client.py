"""A typed reader over the org read tools.

`HarnessReader` is the Protocol the rest of the code depends on (never the tools directly), so
everything above it can be tested against `FakeHarnessReader`. `McpHarnessReader` takes an
injected `invoke(tool, args)` callable: how a tool is reached is one swappable decision.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Protocol, runtime_checkable

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
_CUSTOM_PREFIX = "custom_-_"

# resource_type (list_resources) for each VersionDefinition tool type. ExternalA2AServer has
# no listable resource type (A2A servers are not in list_resources), hence it is absent.
TOOL_TYPE_TO_RESOURCE = {"DataAction": "data_action", "KnowledgeBase": "knowledge_base"}


class HarnessError(RuntimeError):
    """Base error for harness reads."""


class ResourceNotFound(HarnessError):
    """A requested AVA / resource does not exist in the org."""


class InvalidResourceId(HarnessError):
    """An id failed boundary validation before any org call was made."""


def _require_agent_id(agent_id: str) -> str:
    if not isinstance(agent_id, str) or not _UUID.fullmatch(agent_id):
        raise InvalidResourceId(f"not a valid AVA id (expected a UUID): {agent_id!r}")
    return agent_id


def _pointer_version(pointer: object) -> str | None:
    """The version an AVA's version pointer names: a {version, selfUri} object, or a bare
    version string on older responses; None when it names none."""
    if isinstance(pointer, dict):
        pointer = pointer.get("version")
    return pointer if isinstance(pointer, str) and pointer.strip() else None


def _require_data_action_id(data_action_id: str) -> str:
    if not isinstance(data_action_id, str) or not data_action_id.startswith(_CUSTOM_PREFIX):
        raise InvalidResourceId(
            f"DataAction id must keep its {_CUSTOM_PREFIX!r} prefix: {data_action_id!r}"
        )
    return data_action_id


@runtime_checkable
class HarnessReader(Protocol):
    def list_resources(
        self,
        resource_type: str,
        name: str | None = None,
        *,
        fetch_all: bool = False,
        page_size: int = 10,
    ) -> list[dict]: ...

    def get_latest_published_version(self, agent_id: str) -> dict | None: ...

    def get_latest_saved_version(self, agent_id: str) -> dict: ...

    def get_data_action_schema(self, data_action_id: str) -> dict: ...

    def get_ava(self, agent_id: str) -> dict: ...


# (tool name, args) -> the parsed result. How a tool is reached is the invoker's business.
ToolInvoker = Callable[[str, dict], dict]


class McpHarnessReader:
    """Concrete reader. Validates ids at the boundary, invokes the named tool through the
    injected invoker, and normalizes empties into typed errors. No network logic lives here;
    the invoker owns transport."""

    def __init__(self, invoke: ToolInvoker) -> None:
        self._invoke = invoke

    def list_resources(
        self,
        resource_type: str,
        name: str | None = None,
        *,
        fetch_all: bool = False,
        page_size: int = 10,
    ) -> list[dict]:
        args: dict = {"resourceType": resource_type, "fetchAll": fetch_all, "pageSize": page_size}
        if name is not None:
            args["name"] = name
        result = self._invoke("list_resources", args) or {}
        return list(result.get("items", []))

    def get_latest_published_version(self, agent_id: str) -> dict | None:
        """The AVA's latest published version, or None when it was never published. The version
        tool raises for a never-published AVA, so the AVA's own latestProductionReadyVersion
        pointer is read first and the version tool is called only when it names a version."""
        ava = self.get_ava(agent_id)
        if not _pointer_version(ava.get("latestProductionReadyVersion")):
            return None
        result = self._invoke(
            "get_latest_published_version", {"agentId": _require_agent_id(agent_id)}
        )
        return result or None

    def get_latest_saved_version(self, agent_id: str) -> dict:
        result = self._invoke("get_latest_saved_version", {"agentId": _require_agent_id(agent_id)})
        if not result:
            raise ResourceNotFound(f"no saved version for AVA {agent_id}")
        return result

    def get_data_action_schema(self, data_action_id: str) -> dict:
        result = self._invoke(
            "get_data_action_schema", {"dataActionId": _require_data_action_id(data_action_id)}
        )
        if not result:
            raise ResourceNotFound(f"no schema for DataAction {data_action_id}")
        return result

    def get_ava(self, agent_id: str) -> dict:
        result = self._invoke("get_ava", {"agentId": _require_agent_id(agent_id)})
        if not result:
            raise ResourceNotFound(f"no AVA {agent_id}")
        return result


class FakeHarnessReader:
    """In-memory HarnessReader for tests, seeded from fixtures. Mirrors the real surface."""

    def __init__(
        self,
        versions: dict[str, dict] | None = None,
        inventory: dict[str, list[dict]] | None = None,
        schemas: dict[str, dict] | None = None,
        avas: dict[str, dict] | None = None,
    ) -> None:
        self._versions = versions or {}
        self._inventory = inventory or {}
        self._schemas = schemas or {}
        self._avas = avas or {}

    def list_resources(
        self,
        resource_type: str,
        name: str | None = None,
        *,
        fetch_all: bool = False,
        page_size: int = 10,
    ) -> list[dict]:
        items = self._inventory.get(resource_type, [])
        if name is not None:
            items = [i for i in items if name in i.get("name", "")]
        return items if fetch_all else items[:page_size]

    def get_latest_published_version(self, agent_id: str) -> dict | None:
        return self._versions.get(_require_agent_id(agent_id))

    def get_latest_saved_version(self, agent_id: str) -> dict:
        version = self._versions.get(_require_agent_id(agent_id))
        if version is None:
            raise ResourceNotFound(f"no saved version for AVA {agent_id}")
        return version

    def get_data_action_schema(self, data_action_id: str) -> dict:
        schema = self._schemas.get(_require_data_action_id(data_action_id))
        if schema is None:
            raise ResourceNotFound(f"no schema for DataAction {data_action_id}")
        return schema

    def get_ava(self, agent_id: str) -> dict:
        ava = self._avas.get(_require_agent_id(agent_id))
        if ava is None:
            raise ResourceNotFound(f"no AVA {agent_id}")
        return ava
