"""The stored answer to "what must a client be allowed to do for this tool" (`table.json`).

Two parts:

- `tools`: each tool's operations, the requests it can send ("GET /api/v2/flows"; `{}` stands
  for an id). A send that does not go through the API client is listed as "SEND <where>".
- `operations`: for each operation, the permissions Genesys's public API description states
  (`x-inin-requires-permissions`): all of them, or any one of them. An operation the description
  does not hold is marked `"stated": false`: the table then claims nothing for it.

tests/org/test_permission_table.py runs every tool against a recording transport and fails
when what a tool sends and what the table lists for it disagree, so a new request cannot go
unlisted.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

FILE = Path(__file__).with_name("table.json")
ALL, ANY = "ALL", "ANY"
SEND = "SEND"  # the prefix of a send outside the API client (a signed link, the status page)


@dataclass(frozen=True)
class Operation:
    """One request and what Genesys asks of the client that sends it."""

    key: str  # "GET /api/v2/flows/{}"
    permissions: tuple[str, ...] = ()
    any: bool = False  # any one of `permissions` is enough (Genesys's type ANY)
    stated: bool = True  # False: no source says what this operation needs


@dataclass(frozen=True)
class Table:
    read: str  # the day Genesys's description was read
    tools: dict[str, tuple[str, ...]]
    operations: dict[str, Operation]

    def of(self, tool: str) -> tuple[Operation, ...]:
        """A tool's operations; ValueError for a name that is no registered tool."""
        if tool not in self.tools:
            raise ValueError(f"unknown tool {tool!r}: the table lists the registered tools")
        return tuple(self.operations[key] for key in self.tools[tool])


def load(file: Path = FILE) -> Table:
    data = json.loads(file.read_text(encoding="utf-8"))
    operations = {
        key: Operation(
            key=key,
            permissions=tuple(row.get("permissions", ())),
            any=row.get("type") == ANY,
            stated=row.get("stated", True),
        )
        for key, row in data["operations"].items()
    }
    tools = {name: tuple(keys) for name, keys in data["tools"].items()}
    return Table(read=data["description"]["read"], tools=tools, operations=operations)
