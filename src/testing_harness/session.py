"""A confirmed connection to one org of a project, and the credentials file it comes from.

An org's OAuth client credentials live in `projects/<ID>/<org key>.env`, "Label: value" lines:

    Client ID: ...
    Client Secret: ...
    Region: us-east-1

Git ignores `*.env` and `projects/`, so a secret never enters a commit. This module reads the
file and puts the values in this process's environment only (the org reads and the bundled voice
CLI both take them from there); nothing here prints, logs or returns a secret.

`connect` refuses to go on unless the credentials reach exactly the org the project file names:
a project names its org by id, so a command cannot reach another org by mistake.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from testing_harness.harness.client import HarnessError, ToolInvoker
from testing_harness.project import STATE_DIR, Person, Project

CLIENT_ID_ENV = "GENESYS_CLIENT_ID"
CLIENT_SECRET_ENV = "GENESYS_CLIENT_SECRET"
REGION_ENV = "AVA_HABITAT"  # the org reads' name for the region (config.load_config)
FLOW_DIVISION_ENV = "AVA_V2_FLOW_DIVISION"  # optional: the division a voice test's flows go in

# What a credentials file may say for Region, to the org reads' own name. An AWS region, a Genesys
# login or API domain, or the org reads' name itself.
_REGIONS = {
    "us-east-1": "prod",
    "us-west-2": "prod-usw2",
    "ca-central-1": "prod-cac1",
    "eu-west-1": "prod-euw1",
    "eu-west-2": "prod-euw2",
    "eu-central-1": "prod-euc1",
    "eu-central-2": "prod-euc2",
    "ap-southeast-2": "prod-apse2",
    "ap-southeast-1": "prod-apse1",
    "ap-northeast-1": "prod-apne1",
    "ap-northeast-2": "prod-apne2",
    "ap-northeast-3": "prod-apne3",
    "ap-south-1": "prod-aps1",
    "sa-east-1": "prod-sae1",
    "me-central-1": "prod-mec1",
    "mx-central-1": "prod-mxc1",
    "mypurecloud.com": "prod",
    "usw2.pure.cloud": "prod-usw2",
    "cac1.pure.cloud": "prod-cac1",
    "mypurecloud.ie": "prod-euw1",
    "euw2.pure.cloud": "prod-euw2",
    "mypurecloud.de": "prod-euc1",
    "euc2.pure.cloud": "prod-euc2",
    "mypurecloud.com.au": "prod-apse2",
    "apse1.pure.cloud": "prod-apse1",
    "mypurecloud.jp": "prod-apne1",
    "apne2.pure.cloud": "prod-apne2",
    "apne3.pure.cloud": "prod-apne3",
    "aps1.pure.cloud": "prod-aps1",
    "sae1.pure.cloud": "prod-sae1",
    "mec1.pure.cloud": "prod-mec1",
    "mxc1.pure.cloud": "prod-mxc1",
}
_DEFAULT_REGION = "prod"
_LABEL = re.compile(r"^\s*([A-Za-z][A-Za-z ]*?)\s*:\s*(.*?)\s*$")
# The same three as a .env file usually writes them: CLIENT_ID=..., export GENESYS_CLIENT_ID="..."
_ASSIGNED = re.compile(r"^\s*(?:export\s+)?([A-Za-z][A-Za-z_ ]*?)\s*=\s*(.*?)\s*$")
_PREFIXES = ("genesys ", "gc ", "purecloud ")
EXPECTED_LINES = (
    "Client ID: <the OAuth client's id>\n"
    "  Client Secret: <its secret>\n"
    "  Region: <us-east-1, eu-west-1, ... or the org's Genesys Cloud domain>"
)


class CredentialsError(RuntimeError):
    """The credentials file is missing or lacks a line. Never carries a secret."""


class WrongOrgError(RuntimeError):
    """The credentials reach another org than the project file names."""


def region_name(value: str) -> str:
    """The org reads' name for a region as a credentials file may write it; CredentialsError
    naming what is accepted when it is not known."""
    found = value.strip().lower().removeprefix("https://").removeprefix("login.")
    found = found.removeprefix("api.").removeprefix("apps.").rstrip("/")
    if not found:
        return _DEFAULT_REGION
    if found in _REGIONS:
        return _REGIONS[found]
    if found in set(_REGIONS.values()):
        return found
    raise CredentialsError(
        f"Region {value.strip()!r} is not one this tool knows: write the org's AWS region "
        "(us-east-1, us-west-2, eu-west-1, ...) or its Genesys Cloud domain (mypurecloud.com, "
        "usw2.pure.cloud, mypurecloud.ie, ...)"
    )


def credentials_path(folder: Path, org: str) -> Path:
    return folder / f"{org}.env"


def _labels(path: Path) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError as exc:
        raise CredentialsError(
            f"no credentials file at {path}: create it with the three lines Client ID, Client "
            "Secret and Region (SETUP.md, step 3)"
        ) from exc
    found: dict[str, str] = {}
    for line in lines:
        if line.lstrip().startswith("#"):
            continue
        match = _LABEL.match(line) or _ASSIGNED.match(line)
        if match:
            found.setdefault(_label(match.group(1)), _unquoted(match.group(2)))
    return found


def _label(name: str) -> str:
    """ "CLIENT_ID", "GENESYS_CLIENT_ID" and "Client ID" all as "client id"."""
    label = " ".join(name.replace("_", " ").lower().split())
    for prefix in _PREFIXES:
        if label.startswith(prefix):
            return label[len(prefix) :]
    return label


def _unquoted(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def load_credentials(folder: Path, org: str) -> str:
    """Put the org's credentials in this process's environment and return its region name. The
    values are never returned, printed or logged."""
    path = credentials_path(folder, org)
    labels = _labels(path)
    client_id, secret = labels.get("client id", ""), labels.get("client secret", "")
    missing = [name for name, value in (("Client ID", client_id), ("Client Secret", secret))
               if not value]  # fmt: skip
    if missing:
        raise CredentialsError(
            f"{path} lacks its {' and '.join(missing)} line: it holds three lines,\n"
            f"  {EXPECTED_LINES}\n(CLIENT_ID=... lines work too)"
        )
    region = region_name(labels.get("region") or labels.get("habitat") or "")
    os.environ[CLIENT_ID_ENV] = client_id
    os.environ[CLIENT_SECRET_ENV] = secret
    os.environ[REGION_ENV] = region
    division = labels.get("flow division", "")
    if division:
        os.environ[FLOW_DIVISION_ENV] = division
    else:
        os.environ.pop(FLOW_DIVISION_ENV, None)
    return region


@dataclass(frozen=True)
class Session:
    """A confirmed connection to one org of the project, and who works in it with what."""

    invoke: ToolInvoker
    org: str  # the org's key in the project
    org_id: str
    org_name: str
    region: str
    actor: Person
    tools: dict[str, str]
    state_dir: Path


def org_invoker() -> ToolInvoker:
    """The org reads, called by tool name in this process (testing_harness.org.dispatch)."""
    from testing_harness.org.dispatch import call

    return call


def whoami(invoke: ToolInvoker) -> dict:
    """The org the credentials in the environment reach: {"orgId", "orgName", ...}."""
    return invoke("whoami", {})


def connect(
    project: Project,
    org: str,
    folder: Path,
    *,
    actor: Person,
    tools: dict[str, str],
    invoker: Callable[[], ToolInvoker] = org_invoker,
) -> Session:
    """A session in `org`: its credentials loaded, and confirmed to reach exactly the org id the
    project file names."""
    if org not in project.orgs:
        raise ValueError(f"unknown org {org!r}: the project's orgs are {list(project.orgs)}")
    held = project.orgs[org]
    if not held.org_id:
        raise ValueError(
            f"the project names no org id for {org!r} yet: run `org --add {org}` again once its "
            "credentials file is filled in"
        )
    region = load_credentials(folder, org)
    invoke = invoker()
    try:
        found = whoami(invoke)
    except HarnessError as exc:
        raise WrongOrgError(f"could not reach org {org!r} with its credentials: {exc}") from exc
    if found.get("orgId") != held.org_id:
        raise WrongOrgError(
            f"the credentials in {credentials_path(folder, org)} reach org "
            f"{found.get('orgId')!r} ({found.get('orgName')}), not {held.org_id!r} "
            f"({held.name or org}): nothing was read or written"
        )
    return Session(
        invoke=invoke,
        org=org,
        org_id=held.org_id,
        org_name=str(found.get("orgName") or held.name),
        region=region,
        actor=actor,
        tools=dict(tools),
        state_dir=folder / STATE_DIR,
    )
