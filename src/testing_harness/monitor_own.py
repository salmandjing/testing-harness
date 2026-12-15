"""The tool's own test conversations, which the Monitor leaves out: they are this tool's traffic,
not the AVA's callers'. A voice test's calls and an SMS test's texts run through the AVA's bot
flows like real ones, so a status computed with them moves on the tool's own traffic (seen
2026-12-14: Watch 48%, then Healthy 70%, then Watch 64%, from test calls and texts alone).

The project's records name each one by its Genesys conversation id: a Voice test record each
scenario's `conversations`, an SMS test record each conversation's `conversationId`. A
conversation another project's test made, or someone's test made by hand, is not known here and
stays in (the Monitor cannot tell it from a real one).

Pure."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from testing_harness.project import Project
from testing_harness.sms_ids import SMS_TEST_STAGE
from testing_harness.voice_ids import VOICE_TEST_STAGE

TEXT = "chat"  # a conversation's source when it is a text session (monitor_timing.SOURCE_CHAT)


def own_ids(project: Project) -> frozenset[str]:
    """Every conversation id the project's Voice test and SMS test records name."""
    found: set[str] = set()
    for record in project.records:
        held = record.evidence if isinstance(record.evidence, Mapping) else {}
        if record.stage == VOICE_TEST_STAGE:
            for scenario in held.get("scenarios") or []:
                if isinstance(scenario, Mapping):
                    found |= {str(c) for c in scenario.get("conversations") or [] if c}
        elif record.stage == SMS_TEST_STAGE:
            for one in held.get("conversations") or []:
                if isinstance(one, Mapping) and one.get("conversationId"):
                    found.add(str(one["conversationId"]))
    return frozenset(found)


def left_out(
    conversations: Sequence[Mapping], own: frozenset[str]
) -> tuple[list[Mapping], dict[str, int]]:
    """The conversations that are not the tool's own, and how many were left out: {"calls",
    "texts"} (empty when none was)."""
    kept = [c for c in conversations if str(c.get("conversationId")) not in own]
    gone = [c for c in conversations if str(c.get("conversationId")) in own]
    if not gone:
        return kept, {}
    texts = sum(1 for c in gone if c.get("source") == TEXT)
    return kept, {"calls": len(gone) - texts, "texts": texts}


def said(out: Mapping[str, int]) -> str | None:
    """The line saying what was left out, or None."""
    calls, texts = out.get("calls") or 0, out.get("texts") or 0
    if not calls and not texts:
        return None
    parts = [f"{calls} call{'' if calls == 1 else 's'}"] if calls else []
    parts += [f"{texts} text conversation{'' if texts == 1 else 's'}"] if texts else []
    return f"left out: this tool's own test traffic, {' and '.join(parts)}"
