"""A kept call's link into Genesys Cloud: the Monitor keeps no words, so the Conversations row
opens the call's interaction in your org's own Genesys Cloud, where whoever the org lets sees its
transcript. The link is a domain and an id."""

from __future__ import annotations

import re

# The project keeps an org's region under the org reads' name for it (session.region_name: `prod`
# is us-east-1). Genesys's status page and the apps' domains go by the AWS region.
AWS_REGIONS = {
    "prod": "us-east-1",
    "prod-usw2": "us-west-2",
    "prod-cac1": "ca-central-1",
    "prod-euw1": "eu-west-1",
    "prod-euw2": "eu-west-2",
    "prod-euc1": "eu-central-1",
    "prod-euc2": "eu-central-2",
    "prod-apse2": "ap-southeast-2",
    "prod-apse1": "ap-southeast-1",
    "prod-apne1": "ap-northeast-1",
    "prod-apne2": "ap-northeast-2",
    "prod-apne3": "ap-northeast-3",
    "prod-aps1": "ap-south-1",
    "prod-sae1": "sa-east-1",
    "prod-mec1": "me-central-1",
    "prod-mxc1": "mx-central-1",
}
# Each Genesys Cloud region (its AWS region) and the domain its apps are served from. A region
# not here gets no link, never a guess.
APPS_DOMAINS = {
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
# The interaction view's path in Genesys Cloud. The format is the one Genesys Cloud's own
# interaction links use; it is not in Genesys's documentation. The one place it is written.
INTERACTION_PATH = "/directory/#/engage/admin/interactions/"
CONVERSATION_ID = re.compile(r"[A-Za-z0-9-]{1,64}")  # a Genesys id: nothing else enters the URL


def aws_region(region: object) -> str:
    """An org's AWS region from the project's name for it (AWS_REGIONS); a name not there (an AWS
    region already, or none) is returned as it is."""
    held = region if isinstance(region, str) else ""
    return AWS_REGIONS.get(held, held)


def interaction_link(region: object, conversation_id: object) -> str | None:
    """The call's interaction in Genesys Cloud, or None when the region (an AWS region) is not in
    APPS_DOMAINS or the conversation id is missing or not an id."""
    domain = APPS_DOMAINS.get(region) if isinstance(region, str) else None
    if domain is None or not isinstance(conversation_id, str):
        return None
    if not CONVERSATION_ID.fullmatch(conversation_id):
        return None
    return f"https://apps.{domain}{INTERACTION_PATH}{conversation_id}"
