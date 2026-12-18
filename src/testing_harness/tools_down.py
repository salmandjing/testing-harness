"""A tool that failed on every conversation that used it in a test run: the run's results past
that tool say little about the AVA until it works, and the reader is told so before anything
else (the CLI's first lines, the team report, the customer report).

`found` takes each conversation's tool calls and tool faults (evidence.tool_faults) and returns
each such tool once: {tool, calls, faults}, where `calls` is how many conversations used it and
`faults` how it failed, in words. A tool is down only when it failed on every one of at least
MIN_CALLS conversations that used it: one bad call is a finding, not an outage.

Pure."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from testing_harness.evidence import tool_faults
from testing_harness.sms_gate import fault_words

MIN_CALLS = 2

LINE = (
    "{tool} failed on all {calls} {noun} that used it ({how}). Wherever the AVA needed it, the "
    "results show that tool, not the AVA: check it (its data action) in the org first."
)
CUSTOMER = (
    "{tools} failed every time {it} used in the latest test run ({how}). Wherever the AVA "
    "needed {them}, the results below reflect {that}, not the AVA's own answers."
)


def from_record(record: Mapping | None) -> tuple[dict[str, int], list[Mapping]]:
    """A conversation's tool calls, by tool to how many times it was called, and its tool faults,
    from a Genesys record ({turns, metrics}, voice_record or an SMS transcript's); nothing for no
    record."""
    if not isinstance(record, Mapping):
        return {}, []
    turns = [t for t in record.get("turns") or [] if isinstance(t, Mapping)]
    metrics = record.get("metrics") if isinstance(record.get("metrics"), Mapping) else {}
    called: dict[str, int] = {}
    for turn in turns:
        for call in turn.get("calls") or []:
            if call.get("tool"):
                called[str(call["tool"])] = called.get(str(call["tool"]), 0) + 1
    return called, tool_faults(turns, metrics)


def from_sms(data: Mapping | None) -> tuple[list[str], list[Mapping]]:
    """from_record for an SMS conversation file: its turns, and the metrics its read-back kept."""
    if not isinstance(data, Mapping):
        return [], []
    back = data.get("readBack") if isinstance(data.get("readBack"), Mapping) else {}
    return from_record({"turns": data.get("turns"), "metrics": back.get("metrics")})


def latest(records: Sequence[object]) -> list[dict]:
    """The tools down in the latest of the test runs a result spans (each a Record with
    `evidence`): what the customer report says now, never an outage an earlier run saw and a
    later one did not."""
    if not records:
        return []
    evidence = getattr(records[-1], "evidence", None)
    held = evidence.get("toolsDown") if isinstance(evidence, Mapping) else None
    return [dict(d) for d in held or [] if isinstance(d, Mapping) and d.get("tool")]


def found(conversations: Iterable[tuple[Mapping[str, int], Sequence[Mapping]]]) -> list[dict]:
    """Each tool down across the conversations (see the module), in the order first used. A
    conversation counts against a tool only when no call to it came back without a fault: a
    retry that worked is not an outage."""
    used: dict[str, int] = {}
    failed: dict[str, int] = {}
    how: dict[str, list[Mapping]] = {}
    for called, faults in conversations:
        broke: dict[str, int] = {}
        for fault in faults:
            name = str(fault.get("tool"))
            broke[name] = broke.get(name, 0) + int(fault.get("calls") or 1)
        for tool in dict.fromkeys([*called, *broke]):
            used[tool] = used.get(tool, 0) + 1
            if broke.get(tool, 0) >= max(called.get(tool, 0), 1):
                failed[tool] = failed.get(tool, 0) + 1
                how.setdefault(tool, []).extend(f for f in faults if f.get("tool") == tool)
    return [
        {"tool": tool, "calls": n, "faults": fault_words(how[tool]).removeprefix("it ")}
        for tool, n in used.items()
        if n >= MIN_CALLS and failed.get(tool) == n
    ]


def lines(down: Sequence[Mapping], noun: str = "calls") -> list[str]:
    """Each tool down as the run's alarm line, for the CLI and the team report."""
    return [
        "TOOL DOWN: " + LINE.format(tool=d["tool"], calls=d["calls"], noun=noun, how=d["faults"])
        for d in down
    ]


def customer(down: Sequence[Mapping]) -> list[str]:
    """The tools down as the customer report says them: one sentence for all of them."""
    if not down:
        return []
    names = [str(d["tool"]) for d in down]
    tools = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    how = "; ".join(dict.fromkeys(str(d.get("faults") or "") for d in down if d.get("faults")))
    one = len(names) == 1
    return [
        CUSTOMER.format(
            tools=tools,
            it="it was" if one else "each was",
            how=how,
            them="it" if one else "them",
            that="that tool" if one else "those tools",
        )
    ]
