"""DataActionApi: the Platform reads of a Data Action's schemas, as a Protocol seam plus a live
HTTP-backed implementation. Separate from AvaAdminApi because Data Actions are a different
resource (/integrations/actions, ids shaped `custom_-_<uuid>`).

Endpoints:
  GET    /api/v2/integrations/actions/{actionId}                    -> Action (its name)
  GET    /api/v2/integrations/actions/{actionId}/schemas/{file}     -> one JSON Schema file
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

from testing_harness.org.genesys.client import GenesysApiError, GenesysClient
from testing_harness.org.genesys.ids import data_action_id


def _action(action_id: str) -> str:
    """The action's path, once its id is custom_-_<uuid> (genesys.ids)."""
    return f"/api/v2/integrations/actions/{data_action_id(action_id)}"


class DataActionApi(Protocol):
    async def get_data_action_schema(self, action_id: str) -> dict: ...


@dataclass
class LiveDataActionApi:
    client: GenesysClient

    async def get_data_action_schema(self, action_id: str) -> dict:
        """Fetch the action's name + input/output JSON Schemas. The two schema files are separate
        GETs (fetched concurrently); a missing file is a 404 that maps to {} rather than an error.
        The full `custom_-_<uuid>` id is required (stripping the prefix 404s)."""
        path = _action(action_id)  # checked before the three reads start
        meta, input_schema, output_schema = await asyncio.gather(
            self.client.request("GET", path),
            self._schema_file(action_id, "inputschema.json"),
            self._schema_file(action_id, "successschema.json"),
        )
        return {
            "dataActionId": action_id,
            "name": meta.get("name"),
            "inputSchema": input_schema,
            "outputSchema": output_schema,
        }

    async def _schema_file(self, action_id: str, file_name: str) -> dict:
        try:
            return await self.client.request("GET", f"{_action(action_id)}/schemas/{file_name}")
        except GenesysApiError as exc:
            if exc.status == 404:
                return {}
            raise
