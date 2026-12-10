"""OAuth credentials must never render in a dataclass repr/str, so a log line or a traceback
cannot carry them. Covers ClientCredentialsTokenProvider and Config.
"""

from __future__ import annotations

import httpx

from testing_harness.org.config import load_config
from testing_harness.org.genesys.auth import ClientCredentialsTokenProvider

_SECRET = "topsecret-value"
_ID = "client-id-value"


def test_token_provider_repr_hides_credentials():
    provider = ClientCredentialsTokenProvider(
        login_base="https://login.example",
        client_id=_ID,
        client_secret=_SECRET,
        http=httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))
        ),
    )
    assert _SECRET not in repr(provider)
    assert _SECRET not in str(provider)
    assert _ID not in repr(provider)


def test_config_repr_hides_credentials():
    cfg = load_config(env={"GENESYS_CLIENT_ID": _ID, "GENESYS_CLIENT_SECRET": _SECRET})
    assert _SECRET not in repr(cfg)
    assert _ID not in repr(cfg)
