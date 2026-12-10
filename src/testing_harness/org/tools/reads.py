"""The two version reads (latest saved / latest published) and the Data Action schema read. All
read-only.

The AVA entity carries only two version pointers (latestSavedVersion, latestProductionReadyVersion),
each a {version, selfUri} object (or a bare version string on older responses). There is no
version-list endpoint; these two pointers plus GET /versions/{id} are the whole readable surface.
A missing pointer raises VersionNotFound, not a confusing 404.
"""

from __future__ import annotations

from testing_harness.org.genesys.api import AvaAdminApi
from testing_harness.org.genesys.data_actions import DataActionApi


class VersionNotFound(RuntimeError):
    """The AVA has no version at the requested pointer (never saved, or never published to prod)."""


def _pointer_version(pointer: object) -> str | None:
    if isinstance(pointer, dict):
        return pointer.get("version") or None
    if isinstance(pointer, str):
        return pointer or None
    return None


async def run_get_latest_saved_version(api: AvaAdminApi, *, agent_id: str) -> dict:
    """Resolve the AVA's latestSavedVersion pointer, then read that version."""
    ava = await api.get_ava(agent_id)
    version = _pointer_version(ava.get("latestSavedVersion"))
    if not version:
        raise VersionNotFound(f"AVA {agent_id!r} has no saved version")
    return await api.get_version(agent_id, version)


async def run_get_latest_published_version(api: AvaAdminApi, *, agent_id: str) -> dict:
    """Resolve the AVA's latestProductionReadyVersion pointer, then read that version."""
    ava = await api.get_ava(agent_id)
    version = _pointer_version(ava.get("latestProductionReadyVersion"))
    if not version:
        raise VersionNotFound(f"AVA {agent_id!r} has no production-ready (published) version")
    return await api.get_version(agent_id, version)


async def run_get_data_action_schema(api: DataActionApi, *, action_id: str) -> dict:
    """Return {dataActionId, name, inputSchema, outputSchema} for a data action. Read-only."""
    return await api.get_data_action_schema(action_id)
