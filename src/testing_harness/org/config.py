"""Configuration from the environment: the org's region (as a habitat name) and its base URLs.

Credentials are read from the environment only; they never live in the repo. `session.py` fills
the environment from the project's credentials file, for this process alone.

  GENESYS_CLIENT_ID, GENESYS_CLIENT_SECRET   the OAuth client (client credentials grant)
  AVA_HABITAT                                the region, by habitat name (`prod` is us-east-1)
  AVA_V2_FLOW_DIVISION                       optional: the division check_access judges
                                             per-division permissions in
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

# habitat -> OAuth login base URL (where the token is minted).
_LOGIN_BASE: dict[str, str] = {
    "prod": "https://login.mypurecloud.com",
    "prod-apne1": "https://login.mypurecloud.jp",
    "prod-apne2": "https://login.apne2.pure.cloud",
    "prod-apne3": "https://login.apne3.pure.cloud",
    "prod-aps1": "https://login.aps1.pure.cloud",
    "prod-apse1": "https://login.apse1.pure.cloud",
    "prod-apse2": "https://login.mypurecloud.com.au",
    "prod-cac1": "https://login.cac1.pure.cloud",
    "prod-euc1": "https://login.mypurecloud.de",
    "prod-euc2": "https://login.euc2.pure.cloud",
    "prod-euw1": "https://login.mypurecloud.ie",
    "prod-euw2": "https://login.euw2.pure.cloud",
    "prod-mec1": "https://login.mec1.pure.cloud",
    "prod-mxc1": "https://login.mxc1.pure.cloud",
    "prod-sae1": "https://login.sae1.pure.cloud",
    "prod-usw2": "https://login.usw2.pure.cloud",
}

# habitat -> public API base URL.
_API_BASE: dict[str, str] = {
    "prod": "https://api.mypurecloud.com",
    "prod-apne1": "https://api.mypurecloud.jp",
    "prod-apne2": "https://api.apne2.pure.cloud",
    "prod-apne3": "https://api.apne3.pure.cloud",
    "prod-aps1": "https://api.aps1.pure.cloud",
    "prod-apse1": "https://api.apse1.pure.cloud",
    "prod-apse2": "https://api.mypurecloud.com.au",
    "prod-cac1": "https://api.cac1.pure.cloud",
    "prod-euc1": "https://api.mypurecloud.de",
    "prod-euc2": "https://api.euc2.pure.cloud",
    "prod-euw1": "https://api.mypurecloud.ie",
    "prod-euw2": "https://api.euw2.pure.cloud",
    "prod-mec1": "https://api.mec1.pure.cloud",
    "prod-mxc1": "https://api.mxc1.pure.cloud",
    "prod-sae1": "https://api.sae1.pure.cloud",
    "prod-usw2": "https://api.usw2.pure.cloud",
}

_DEFAULT_HABITAT = "prod"


class ConfigError(RuntimeError):
    """Raised when the environment is misconfigured (e.g. an unknown habitat)."""


@dataclass(frozen=True)
class Config:
    habitat: str
    login_base: str
    api_base: str
    client_id: str | None = field(repr=False)  # never render OAuth creds in repr/logs/tracebacks
    client_secret: str | None = field(repr=False)
    # The division check_access judges per-division permissions in, by name; None: the org's
    # home division.
    flow_division: str | None = None


def load_config(env: dict[str, str] | None = None) -> Config:
    """Build a Config from the environment (defaults to os.environ). Raises ConfigError on an
    unknown AVA_HABITAT. Missing credentials are allowed here and fail later at token mint, so
    importing this package never requires credentials."""
    env = os.environ if env is None else env
    habitat = env.get("AVA_HABITAT", _DEFAULT_HABITAT).strip() or _DEFAULT_HABITAT
    if habitat not in _API_BASE:
        raise ConfigError(f"unknown AVA_HABITAT {habitat!r}; valid: {sorted(_API_BASE)}")
    return Config(
        habitat=habitat,
        login_base=_LOGIN_BASE[habitat],
        api_base=_API_BASE[habitat],
        client_id=env.get("GENESYS_CLIENT_ID"),
        client_secret=env.get("GENESYS_CLIENT_SECRET"),
        flow_division=(env.get("AVA_V2_FLOW_DIVISION") or "").strip() or None,
    )
