"""Config loading from an explicit env dict (no reliance on the process environment)."""

from __future__ import annotations

import dataclasses

import pytest

from testing_harness.org.config import Config, ConfigError, load_config


def test_defaults_to_prod():
    cfg = load_config(env={})
    assert cfg.habitat == "prod"
    assert cfg.api_base == "https://api.mypurecloud.com"
    assert cfg.login_base == "https://login.mypurecloud.com"
    assert cfg.client_id is None and cfg.client_secret is None
    assert cfg.flow_division is None


def test_reads_the_credentials_from_the_environment_given():
    cfg = load_config(env={"GENESYS_CLIENT_ID": "cid", "GENESYS_CLIENT_SECRET": "sec"})
    assert (cfg.client_id, cfg.client_secret) == ("cid", "sec")


def test_unknown_habitat_raises():
    with pytest.raises(ConfigError):
        load_config(env={"AVA_HABITAT": "nope"})


def test_a_blank_habitat_is_the_default():
    assert load_config(env={"AVA_HABITAT": "  "}).habitat == "prod"


def test_region_habitat_resolves_bases():
    cfg = load_config(env={"AVA_HABITAT": "prod-euw1"})
    assert cfg.api_base == "https://api.mypurecloud.ie"
    assert cfg.login_base == "https://login.mypurecloud.ie"


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, None), ("", None), ("   ", None), ("Sales", "Sales"), (" Sales EMEA ", "Sales EMEA")],
)
def test_flow_division(value, expected):
    env: dict = {}
    if value is not None:
        env["AVA_V2_FLOW_DIVISION"] = value
    assert load_config(env).flow_division == expected


def test_the_config_holds_only_what_a_read_needs():
    # No field that served a write (a delete prefix, an allowlist, a poll timeout) came along.
    assert [f.name for f in dataclasses.fields(Config)] == [
        "habitat",
        "login_base",
        "api_base",
        "client_id",
        "client_secret",
        "flow_division",
    ]
