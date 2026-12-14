"""What marks an org object an SMS test made, and what an SMS test needs the org's client to be
allowed to do.

An Open Messaging integration has no description, so its name is its only mark: every object an
SMS test creates is named with SMS_PREFIX, and the org's SMS writes (org/tools/open_messaging.py,
org/tools/flow_writes.py) refuse any object whose name lacks it. The engine names what it creates
with the same prefix, so the two never disagree."""

from __future__ import annotations

SMS_PREFIX = "SMS UAT (standalone) - "

# The Genesys permissions the SMS tools' requests need, as Genesys's public API description states
# them, for the setup guide and the scan. Each entry: (permission, what needs it).
PERMISSIONS: tuple[tuple[str, str], ...] = (
    ("messaging:integration:view", "list and read Open Messaging integrations"),
    ("messaging:integration:add", "create the test's Open Messaging integration"),
    ("messaging:integration:delete", "delete it at cleanup"),
    ("routing:message:manage", "read and set the integration's route to a message flow"),
    ("architect:flow:view", "read flows and a bot flow's published configuration"),
    ("architect:job:create", "publish the test's inbound message flow (Architect jobs API)"),
    ("architect:job:view", "read the publish job until it ends"),
    ("architect:flow:delete", "delete that message flow at cleanup"),
    ("conversation:message:receive", "send a test customer's text into the integration"),
    ("conversation:message:view", "read a test conversation's texts and message details"),
    ("conversation:communication:disconnect", "end a test conversation"),
)


def is_sms_named(name: object) -> bool:
    """Whether `name` carries SMS_PREFIX: the mark of an object an SMS test made."""
    return isinstance(name, str) and name.startswith(SMS_PREFIX)
