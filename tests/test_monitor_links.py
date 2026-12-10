"""A call's link into Genesys Cloud: the Conversations row opens the call's interaction in the
org's own region, where its transcript is; a region not in the table, or no conversation id, gets
no link rather than a guess."""

import pytest

from testing_harness.monitor_links import APPS_DOMAINS, AWS_REGIONS, aws_region, interaction_link
from testing_harness.session import region_name

CONVERSATION = "0b52cd72-273b-5445-99ef-74a9029a4975"


def test_a_call_in_us_east_1_opens_in_mypurecloud_com():
    assert interaction_link("us-east-1", CONVERSATION) == (
        "https://apps.mypurecloud.com/directory/#/engage/admin/interactions/" + CONVERSATION
    )


def test_each_region_opens_in_its_own_apps_domain():
    assert APPS_DOMAINS == {
        "us-east-1": "mypurecloud.com",
        "us-west-2": "usw2.pure.cloud",
        "ca-central-1": "cac1.pure.cloud",
        "eu-west-1": "mypurecloud.ie",
        "eu-west-2": "euw2.pure.cloud",
        "eu-central-1": "mypurecloud.de",
        "eu-central-2": "euc2.pure.cloud",
        "ap-southeast-2": "mypurecloud.com.au",
        "ap-northeast-1": "mypurecloud.jp",
        "ap-northeast-2": "apne2.pure.cloud",
        "ap-northeast-3": "apne3.pure.cloud",
        "ap-south-1": "aps1.pure.cloud",
        "sa-east-1": "sae1.pure.cloud",
        "me-central-1": "mec1.pure.cloud",
        "ap-southeast-1": "apse1.pure.cloud",
        "mx-central-1": "mxc1.pure.cloud",
    }
    assert interaction_link("eu-west-2", CONVERSATION).startswith("https://apps.euw2.pure.cloud/")


def test_the_projects_name_for_a_region_is_read_as_its_aws_region():
    assert aws_region("prod") == "us-east-1"
    assert aws_region("prod-euw1") == "eu-west-1"
    assert aws_region("us-west-2") == "us-west-2"  # an AWS region already
    assert aws_region("") == "" and aws_region(None) == ""


def test_every_region_name_maps_to_the_aws_region_a_credentials_file_names_it_by():
    for name, aws in AWS_REGIONS.items():
        assert region_name(aws) == name, name


def test_every_linked_region_is_one_a_project_can_name_with_the_same_domain():
    for region, domain in APPS_DOMAINS.items():
        assert region in AWS_REGIONS.values(), region
        assert region_name(domain) == region_name(region), region


@pytest.mark.parametrize("region", ["", None, "mars-1", "US-EAST-1", "us-east-2", {"r": 1}])
def test_a_region_not_in_the_table_gets_no_link(region):
    assert interaction_link(region, CONVERSATION) is None


@pytest.mark.parametrize("conversation", [None, "", "a b", "../admin", "x?y=1", {"id": "c"}, 7])
def test_a_missing_or_odd_conversation_id_gets_no_link(conversation):
    assert interaction_link("us-east-1", conversation) is None
