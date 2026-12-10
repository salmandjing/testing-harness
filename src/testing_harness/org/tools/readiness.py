"""check_access: what the current credentials may do, against what the tools need. Read-only.

Two questions. The OAuth scopes of the token (below). And, given `tools`, the permissions of the
client's roles for those tools (permissions.grants): what is missing, and what is held only in
a division other than the one judged. A client-credentials client carries roles, not scopes, so
for one of those the second question is the one that answers.

The scope check:

Reads the token's granted scopes (GET /tokens/me -> authorizedScope) and compares them to the
scopes the tools need. Scope hierarchy is handled coarsely by base scope (the part before
':'): a granted write parent (e.g. 'integrations') satisfies a required ':readonly' child, and a
granted scope whose base is not among the required bases is reported as `extra` (least-privilege
signal). This is advisory, not a block: it never stops a tool, only reports.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from testing_harness.org.genesys.identity import OrgApi
from testing_harness.org.permissions import grants, table

# Scopes the scope check asks for, by subsystem:
#   agentic-virtualagents  -> AVAs and their versions
#   integrations           -> Data Actions
#   knowledge              -> knowledge bases, settings and sources
#   organization:readonly  -> org resolution (whoami)
#   user-basic-info        -> check_access itself (/tokens/me)
REQUIRED_SCOPES: frozenset[str] = frozenset(
    {
        "agentic-virtualagents",
        "integrations",
        "knowledge",
        "organization:readonly",
        "user-basic-info",
    }
)

# Genesys grants a single wildcard scope to fully-privileged clients: it satisfies every
# requirement, but is the maximum over-grant, so it still surfaces in `extra` as a least-privilege
# signal.
WILDCARD_SCOPE = "everything"


def _base(scope: str) -> str:
    return scope.split(":", 1)[0]


def _satisfied(required: str, granted: set[str]) -> bool:
    """A requirement is met by the 'everything' wildcard, an exact grant, or the write parent of a
    ':readonly' requirement (granted 'organization' covers required 'organization:readonly')."""
    if WILDCARD_SCOPE in granted:
        return True
    return required in granted or _base(required) in granted


@dataclass(frozen=True)
class CheckAccessResult:
    org_id: str | None
    org_name: str | None
    scope_model: str  # "scoped" (OAuth scopes) or "role-based" (no scopes; perms via roles)
    granted: list[str]
    required: list[str]
    missing: list[str]
    extra: list[str]
    ready: bool
    note: str | None = None
    permissions: dict | None = None  # grants.check's answer, when tools were named


_ROLE_BASED_NOTE = (
    "Token exposes no OAuth scopes; this client's permissions come from assigned ROLES, not "
    "scopes, so scope over/under-analysis does not apply. Name the tools to use (`tools`, or "
    '["*"] for all) to check the roles\' permissions for them.'
)


async def run_check_access(
    api: OrgApi,
    required: frozenset[str] = REQUIRED_SCOPES,
    *,
    tools: list[str] | None = None,
    division: str | None = None,
) -> CheckAccessResult:
    """Probe the current credentials against what the tools need. Read-only.

    A client-credentials client can carry permissions via ROLES instead of OAuth scopes, in which
    case /tokens/me returns an empty authorizedScope even though every tool works. Reporting every
    scope "missing" there cries wolf, so an empty granted set is reported as role-based (no
    missing/extra scopes). With `tools`, the roles' permissions are checked for those tools
    (grants.check) in `division`, the one the credentials file names, and `ready` also needs
    that check to find nothing."""
    result = await _scopes(api, required)
    if tools is None:
        return result
    found = await grants.check(api, table.load(), tools, division)
    return replace(
        result,
        ready=result.ready and found["ready"],
        note=None if result.scope_model == "role-based" else result.note,
        permissions=found,
    )


async def _scopes(api: OrgApi, required: frozenset[str]) -> CheckAccessResult:
    info = await api.get_token_info()
    granted = set(info.get("authorizedScope") or [])
    org = info.get("organization") or {}
    org_id = org.get("id")
    org_name = org.get("name")

    if not granted:
        return CheckAccessResult(
            org_id=org_id,
            org_name=org_name,
            scope_model="role-based",
            granted=[],
            required=sorted(required),
            missing=[],
            extra=[],
            ready=True,
            note=_ROLE_BASED_NOTE,
        )

    missing = sorted(r for r in required if not _satisfied(r, granted))
    required_bases = {_base(r) for r in required}
    extra = sorted(g for g in granted if _base(g) not in required_bases)

    return CheckAccessResult(
        org_id=org_id,
        org_name=org_name,
        scope_model="scoped",
        granted=sorted(granted),
        required=sorted(required),
        missing=missing,
        extra=extra,
        ready=not missing,
    )
