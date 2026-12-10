"""The lane the Monitor reads: the calls through the bot flows that carry an org's monitored AVAs
(monitor_target builds it from the project's Monitor targets). A production org's lane is judged
over the last 24 hours, with every kept call in its history; a test org's lane judges every kept
call since the lane began."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

TEST_LINE, PRODUCTION = "test-line", "production"  # a lane's kind, as monitor.json keeps it
LANE_WORDS = {TEST_LINE: "Test", PRODUCTION: "Production"}


@dataclass(frozen=True)
class NumberLane:
    kind: str
    org: str  # the org's key in the project
    since: str  # when the lane began: the earliest of its Monitor targets' starts
    flows: tuple[str, ...]  # the bot flows that carry its AVAs' calls
    agents: Mapping[str, str] = field(default_factory=dict)  # an AVA's agentId: its key here
