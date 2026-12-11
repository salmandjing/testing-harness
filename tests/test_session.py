import os
import stat

import pytest

from testing_harness.project import Org, Person, Project
from testing_harness.session import (
    CLIENT_ID_ENV,
    CLIENT_SECRET_ENV,
    REGION_ENV,
    CredentialsError,
    WrongOrgError,
    connect,
    load_credentials,
    region_name,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (CLIENT_ID_ENV, CLIENT_SECRET_ENV, REGION_ENV):
        monkeypatch.delenv(name, raising=False)


def _project() -> Project:
    return Project(id="ACME-01", brand="Acme").with_org(
        "main", Org(purpose="test", org_id="org-1", region="prod", name="Acme Test")
    )


def _credentials(folder, text="Client ID: abc\nClient Secret: s3cret\nRegion: eu-west-1\n"):
    (folder / "main.env").write_text(text)


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("us-east-1", "prod"),
        ("EU-WEST-1", "prod-euw1"),
        ("mypurecloud.com", "prod"),
        ("https://login.usw2.pure.cloud/", "prod-usw2"),
        ("apps.mypurecloud.ie", "prod-euw1"),
        ("prod-apse2", "prod-apse2"),
        ("", "prod"),
    ],
)
def test_region_name_reads_an_aws_region_a_domain_or_the_tools_own_name(written, expected):
    assert region_name(written) == expected


def test_region_name_refuses_a_region_it_does_not_know():
    with pytest.raises(CredentialsError, match="not one this tool knows"):
        region_name("mars-north-1")


def test_load_credentials_puts_the_values_in_the_environment_only(tmp_path):
    _credentials(tmp_path)

    region = load_credentials(tmp_path, "main")

    assert region == "prod-euw1"
    assert os.environ[CLIENT_ID_ENV] == "abc"
    assert os.environ[CLIENT_SECRET_ENV] == "s3cret"
    assert os.environ[REGION_ENV] == "prod-euw1"


def test_load_credentials_says_which_line_is_missing_and_never_the_secret(tmp_path):
    _credentials(tmp_path, "Client ID: abc\nClient Secret: \n")

    with pytest.raises(CredentialsError) as refused:
        load_credentials(tmp_path, "main")

    assert "Client Secret" in str(refused.value)
    assert "abc" not in str(refused.value)


def test_load_credentials_says_how_to_make_a_missing_file(tmp_path):
    with pytest.raises(CredentialsError, match="no credentials file"):
        load_credentials(tmp_path, "main")


def test_connect_returns_a_session_when_the_credentials_reach_the_named_org(tmp_path):
    _credentials(tmp_path)

    session = connect(
        _project(),
        "main",
        tmp_path,
        actor=Person(name="Sam"),
        tools={"testing-harness": "0.1.0"},
        invoker=lambda: lambda tool, args: {"orgId": "org-1", "orgName": "Acme Test"},
    )

    assert (session.org, session.org_id, session.org_name) == ("main", "org-1", "Acme Test")
    assert session.region == "prod-euw1"
    assert session.state_dir == tmp_path / ".state"


def test_connect_refuses_credentials_that_reach_another_org(tmp_path):
    _credentials(tmp_path)

    with pytest.raises(WrongOrgError, match="nothing was read or written"):
        connect(
            _project(),
            "main",
            tmp_path,
            actor=Person(name="Sam"),
            tools={},
            invoker=lambda: lambda tool, args: {"orgId": "org-9", "orgName": "Somewhere Else"},
        )


def test_connect_refuses_an_org_the_project_does_not_name(tmp_path):
    with pytest.raises(ValueError, match="unknown org"):
        connect(_project(), "other", tmp_path, actor=Person(name="Sam"), tools={})


def test_the_credentials_template_is_readable_by_its_owner_only(tmp_path):
    from testing_harness.cli_setup import _make_template

    path = tmp_path / "main.env"
    _make_template(path)

    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    "text",
    [
        "CLIENT_ID=abc\nCLIENT_SECRET=s3cret\nREGION=eu-west-1\n",
        "export GENESYS_CLIENT_ID='abc'\n"
        'export GENESYS_CLIENT_SECRET="s3cret"\nREGION=eu-west-1\n',
        "client_id = abc\nclient_secret = s3cret\nregion = eu-west-1\n",
    ],
)
def test_load_credentials_takes_key_equals_value_lines_too(tmp_path, text):
    # Arrange: how a .env file is usually written (seen 2026-12-11: the label form was guessed)
    _credentials(tmp_path, text)

    # Act
    region = load_credentials(tmp_path, "main")

    # Assert
    assert (os.environ[CLIENT_ID_ENV], os.environ[CLIENT_SECRET_ENV]) == ("abc", "s3cret")
    assert region == "prod-euw1"


def test_a_missing_line_is_named_with_the_three_lines_the_file_holds(tmp_path):
    _credentials(tmp_path, "Client ID: abc\nRegion: us-east-1\n")

    with pytest.raises(CredentialsError) as refused:
        load_credentials(tmp_path, "main")

    said = str(refused.value)
    assert "lacks its Client Secret line" in said
    assert str(tmp_path / "main.env") in said
    assert "Client ID: " in said and "Client Secret: " in said and "Region: " in said
    assert "abc" not in said
