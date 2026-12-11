"""A project: the record of one piece of testing work, kept as `projects/<ID>/project.json`.

It names who the callers think they phone (the brand), the Genesys Cloud orgs the work reaches,
the AVAs under test (each under a short key the user picks) and an append-only list of records:
what was named, set up, tested and cleaned up, each with when, who and what it found.

Only the commands write the file (`save`): it is never edited by hand. Every change returns a new
Project; nothing is changed in place.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from testing_harness.durable import write_whole

SCHEMA_VERSION = 1
STATUS_PASS = "pass"
STATUS_FAIL = "fail"
FILE_NAME = "project.json"
STATE_DIR = ".state"  # working files beside the record (the Monitor's kept calls, locks)

TEST = "test"
PRODUCTION = "production"
ORG_PURPOSES = (TEST, PRODUCTION)

_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
# What the project's `facts` may hold: the cost of a call, for the Monitor's value line.
COST_FACTS = ("costPerPersonCall", "costPerAvaCall")
COST_CURRENCY = "costCurrency"
COST_AMOUNT = re.compile(r"^\d{1,9}(\.\d{1,4})?$")
CURRENCY = re.compile(r"^[A-Z]{3}$")


class ProjectError(ValueError):
    """The project file, or a change asked of it, is not valid."""


def _text(value: object, name: str, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ProjectError(f"{name} must be text, got {type(value).__name__}")
    value = value.strip()
    if required and not value:
        raise ProjectError(f"{name} is required")
    return value


def key_of(value: object, name: str) -> str:
    """A short key (an id, an org key, an AVA key): letters, digits, dash and underscore."""
    found = _text(value, name, required=True)
    if not _KEY.fullmatch(found):
        raise ProjectError(
            f"{name} {found!r} must be 1 to 64 letters, digits, dashes or underscores, starting "
            "with a letter or digit"
        )
    return found


def _json_copy(value: object) -> dict:
    if not isinstance(value, Mapping):
        raise ProjectError(f"evidence must be an object, got {type(value).__name__}")
    try:
        return json.loads(json.dumps(value))
    except (TypeError, ValueError) as exc:
        raise ProjectError(f"evidence must be plain JSON: {exc}") from exc


@dataclass(frozen=True)
class Person:
    """Who ran a command."""

    name: str
    role: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "role": self.role}

    @classmethod
    def from_dict(cls, data: Mapping) -> Person:
        return cls(
            name=_text(data.get("name"), "person name", required=True),
            role=_text(data.get("role"), "person role"),
        )


@dataclass(frozen=True)
class Org:
    """A Genesys Cloud org the project reaches. `purpose` is `test` or `production`: the Monitor
    only reads, so it runs in either; a voice test places calls and adds objects, so it runs in
    a test org only. `region` is the org harness's name for the region (`prod` is us-east-1)."""

    purpose: str = TEST
    org_id: str = ""
    region: str = ""
    name: str = ""

    def __post_init__(self) -> None:
        if self.purpose not in ORG_PURPOSES:
            raise ProjectError(
                f"org purpose must be one of {', '.join(ORG_PURPOSES)}, got {self.purpose!r}"
            )

    @property
    def is_production(self) -> bool:
        return self.purpose == PRODUCTION

    def to_dict(self) -> dict:
        return {
            "purpose": self.purpose,
            "orgId": self.org_id,
            "region": self.region,
            "name": self.name,
        }

    @classmethod
    def from_dict(cls, data: Mapping) -> Org:
        return cls(
            purpose=_text(data.get("purpose"), "org purpose", required=True),
            org_id=_text(data.get("orgId"), "orgId"),
            region=_text(data.get("region"), "org region"),
            name=_text(data.get("name"), "org name"),
        )


@dataclass(frozen=True)
class Record:
    """One append to the project's history. `seq` numbers records from 1 in append order;
    `attempt` counts the records of the same stage for the same AVA and org."""

    seq: int
    at: str
    stage: str
    status: str
    attempt: int = 1
    ava: str | None = None
    org: str | None = None
    actor: Person | None = None
    tools: dict[str, str] = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "seq": self.seq,
            "at": self.at,
            "actor": self.actor.to_dict() if self.actor is not None else None,
            "tools": dict(self.tools),
            "stage": self.stage,
            "ava": self.ava,
            "org": self.org,
            "attempt": self.attempt,
            "status": self.status,
            "evidence": _json_copy(self.evidence),
        }

    @classmethod
    def from_dict(cls, data: Mapping) -> Record:
        actor = data.get("actor")
        return cls(
            seq=int(data["seq"]),
            at=_text(data.get("at"), "record at", required=True),
            stage=_text(data.get("stage"), "record stage", required=True),
            status=_text(data.get("status"), "record status", required=True),
            attempt=int(data.get("attempt", 1)),
            ava=data.get("ava"),
            org=data.get("org"),
            actor=Person.from_dict(actor) if isinstance(actor, Mapping) else None,
            tools={str(k): str(v) for k, v in (data.get("tools") or {}).items()},
            evidence=_json_copy(data.get("evidence") or {}),
        )


@dataclass(frozen=True)
class Project:
    id: str
    brand: str  # who the callers think they phone; empty until naming an AVA reads it (brand.py)
    created: str = ""
    orgs: dict[str, Org] = field(default_factory=dict)
    avas: dict[str, str] = field(default_factory=dict)  # the user's short key: the AVA's name
    facts: dict[str, str] = field(default_factory=dict)  # optional: COST_FACTS, COST_CURRENCY
    records: tuple[Record, ...] = ()

    # --- reading ---------------------------------------------------------------------------

    def lane_records(self, ava: str, org: str | None) -> list[Record]:
        """The records of one AVA in one org, in append order."""
        return [r for r in self.records if r.ava == ava and r.org == org]

    def latest(
        self, ava: str, org: str | None, stage: str, *, passed: bool = True
    ) -> Record | None:
        """The AVA's latest record of `stage` in `org` (only a passing one unless `passed` is
        False), else None."""
        found = [
            r
            for r in self.lane_records(ava, org)
            if r.stage == stage and (not passed or r.status == STATUS_PASS)
        ]
        return found[-1] if found else None

    def only_org(self) -> str:
        """The project's org key when it has exactly one; else a ProjectError naming them."""
        if len(self.orgs) == 1:
            return next(iter(self.orgs))
        if not self.orgs:
            raise ProjectError("the project has no org yet: add one with `org --add`")
        raise ProjectError(
            f"the project has several orgs: name one with --org ({', '.join(self.orgs)})"
        )

    # --- changing (each returns a new Project) ---------------------------------------------

    def with_org(self, key: str, org: Org) -> Project:
        return replace(self, orgs={**self.orgs, key_of(key, "org key"): org})

    def with_ava(self, key: str, name: str) -> Project:
        return replace(self, avas={**self.avas, key_of(key, "AVA key"): _text(name, "AVA name")})

    def with_facts(self, facts: Mapping[str, str]) -> Project:
        merged = {**self.facts, **{str(k): str(v) for k, v in facts.items()}}
        return replace(self, facts={k: v for k, v in merged.items() if v != ""})

    def append(
        self,
        *,
        ava: str | None,
        org: str | None,
        stage: str,
        passed: bool,
        evidence: Mapping,
        at: str,
        actor: Person | None = None,
        tools: Mapping[str, str] | None = None,
    ) -> tuple[Project, Record]:
        """The project with one more record, and that record."""
        if ava is not None and ava not in self.avas:
            raise ProjectError(f"unknown AVA key {ava!r}: the project's are {list(self.avas)}")
        if org is not None and org not in self.orgs:
            raise ProjectError(f"unknown org {org!r}: the project's are {list(self.orgs)}")
        attempt = 1 + sum(1 for r in self.lane_records(ava, org) if r.stage == stage)
        record = Record(
            seq=len(self.records) + 1,
            at=_text(at, "record at", required=True),
            stage=_text(stage, "record stage", required=True),
            status=STATUS_PASS if passed else STATUS_FAIL,
            attempt=attempt,
            ava=ava,
            org=org,
            actor=actor,
            tools=dict(tools or {}),
            evidence=_json_copy(evidence),
        )
        return replace(self, records=(*self.records, record)), record

    # --- the file --------------------------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "schemaVersion": SCHEMA_VERSION,
            "id": self.id,
            "brand": self.brand,
            "created": self.created,
            "orgs": {key: org.to_dict() for key, org in self.orgs.items()},
            "avas": dict(self.avas),
            "facts": dict(self.facts),
            "records": [record.to_dict() for record in self.records],
        }

    @classmethod
    def from_dict(cls, data: object) -> Project:
        if not isinstance(data, Mapping):
            raise ProjectError("the project file must hold a JSON object")
        if data.get("schemaVersion") != SCHEMA_VERSION:
            raise ProjectError(
                f"the project file has schemaVersion {data.get('schemaVersion')!r}; this tool "
                f"reads version {SCHEMA_VERSION}"
            )
        records = tuple(Record.from_dict(r) for r in data.get("records") or [])
        for position, record in enumerate(records, start=1):
            if record.seq != position:
                raise ProjectError(
                    f"record {position} has seq {record.seq}: the file's records were edited "
                    "by hand"
                )
        return cls(
            id=key_of(data.get("id"), "project id"),
            brand=_text(data.get("brand"), "brand"),  # empty until an AVA names it
            created=_text(data.get("created"), "created"),
            orgs={
                key_of(k, "org key"): Org.from_dict(v) for k, v in (data.get("orgs") or {}).items()
            },
            avas={
                key_of(k, "AVA key"): _text(v, "AVA name")
                for k, v in (data.get("avas") or {}).items()
            },
            facts={str(k): str(v) for k, v in (data.get("facts") or {}).items()},
            records=records,
        )


def load(path: Path) -> Project:
    """The project a file holds. ProjectError when it is missing or not valid."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ProjectError(f"no project at {path}: start one with `start`") from exc
    try:
        return Project.from_dict(json.loads(raw))
    except json.JSONDecodeError as exc:
        raise ProjectError(f"{path} is not valid JSON: {exc}") from exc


def save(path: Path, project: Project) -> Path:
    """Write the project whole and on disk (durable.write_whole): a reader never sees half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    return write_whole(path, json.dumps(project.to_dict(), indent=2) + "\n")
