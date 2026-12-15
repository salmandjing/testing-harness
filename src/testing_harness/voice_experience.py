"""What the customer felt on a voice test call: the voice adapter of experience, from a placed
call's round files as the bundled CLI leaves them, read after its judge; nothing here is paid for.

- **The turns.** Genesys's authoritative timeline (genesys/<slot>.recording-timeline.json, its
  `sequence`, built from the bot flow's reporting turns; voice_quotes.timeline_rows reads it, so
  the quote check and the signals read one timeline): one turn per reporting turn after the
  AVA's opening, holding the caller's words and the AVA's prompt of that reporting turn, the
  tools its prompt called and how Genesys collected the caller's input (`ask_result`): no input
  and no match are Genesys's own re-prompts, so a silent reporting turn is a turn too (its words
  empty). A prompt with no caller turn and no such result goes with the turn before it.
- **The caller's words.** What the caller said, from the caller's own sideband transcript
  (calls/<slot>.json `transcript`, speaker tester): each utterance goes to the caller row of the
  timeline whose recorded audio it overlaps, give or take CALLER_SLACK_MS; a row none overlaps
  keeps the words Genesys heard (`text`). Numbers Genesys wrote as digits are added, so a
  number said again is the same value (experience's repeat rule reads digits).
- **Times.** A turn starts at the end of the caller's recorded audio, on the Genesys
  conversation's clock (genesys/<slot>.json conversation_start, else the latency file's); its
  reply time is the gap before the AVA's answer (voice_timing.reply_gaps).
- **The hand-off.** The first turn Genesys closed with AgentRequestedByUser or whose prompt
  called a tool named for an escalation or a transfer (as the bundle's timeline reads it); else,
  when the scorecard saw the call escalated, its last turn. How it ended: handed off, else the
  AVA's end (the test line's "end of test", or the line hanging up), else cut short.
- **Dead air.** A reply gap over experience.SILENCE_S, and a tool wait (the reporting turn's
  tool_ms in genesys/<slot>.latency.json) over experience.TOOL_WAIT_S, held when the prompt or
  the one before it holds a holding line (the bundle's own English pattern, metrics.js
  TOOL_WAIT_FILLER_PATTERNS).
- **Talk-over.** The scorecard's metric gates: times the AVA talked over the caller
  (agent_overlaps_max) and interruptions it did not stop for (barge_in_stop_required "N/M
  stopped"). Not measured when the scorecard holds neither as a number.
- **resolved** reads the call's checked findings (voice_results): None while the call was not
  judged, its event not exercised or its evaluation unreliable.
- **firstReplyActs** reads the turns with the caller's words only, so a silence before the
  caller's first words is no first message.
- **No words in the record.** A record holds no word said on a call: each signal's evidence keeps
  its turn, times and why, never a quote, and the first reply's "it took up" names no word.
- **The code checks.** A scenario's `withinTurns` on its escalates expectation and its
  `firstReplyActs: true` (its golden scenario's, never a voice-only extra's) are checked here
  the way the SMS checks make them (sms_gate, sms_experience), and fail the call as any checked
  finding; a check the round files cannot make (no timeline) leaves the call not passed, never
  passed.
- **Critical scenarios.** "n of m" and pass^k (experience.pass_k), from the attempts the run
  placed: a run never adds attempts (each costs money, and the cap is worked out from the calls
  planned); fewer_attempts_line says how to ask for three.

Never anything about the AVA saying it is AI. Pure: round files in, dicts and lines out."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from testing_harness import experience as x
from testing_harness import voice_quotes, voice_timing
from testing_harness.scenarios import ESCALATES, Scenario
from testing_harness.voice_rounds import amount, obj, read, text

GENESYS, LATENCY = "genesys", ".latency.json"
AGENT_REQUESTED, NO_INPUT, NO_MATCH = (
    "AgentRequestedByUser",
    "NoInputCollection",
    "NoMatchCollection",
)
CALLER_SLACK_MS = 1500
CERTIFYING_ATTEMPTS = 3  # the bundle's critical minimum (policy.js CRITICAL_MIN_ATTEMPTS)
_AVA_ENDINGS = frozenset({"end_of_test", "remote_hangup"})
_ESCALATION_TOOL = re.compile(r"(?i)escalat|transfer")
_PLATFORM = "(platform "
_DIGITS = re.compile(r"\d{4,}")
_STOPPED = re.compile(r"(\d{1,6})/(\d{1,6}) stopped")
# metrics.js TOOL_WAIT_FILLER_PATTERNS.en, the bundle's holding lines.
HOLDING = re.compile(
    r"(?i)\b(one moment|just a moment|one second|just a second|hold on|bear with me|let me check|"
    r"checking that|please wait|give me a (moment|second))\b"
)
_TOOK_UP = "it took up:"
TOOK_UP = "it took up words of the caller's first turn"
HANDED = "it handed the caller to a person"
LATE = "handed off after {count} replies, the scenario allows {within}"
FIRST = "the first reply did not act on the caller's first turn: {why}"
NOT_CHECKED = "{what}: not checked, the call has no Genesys timeline"


@dataclass(frozen=True)
class Heard:
    """A placed call as the signals read it: its conversation (None: no Genesys timeline), what
    the AVA said at each table turn, the turns holding the caller's words (0-based), and its
    talk-over count (None: not measured), and what the AVA said before the caller's first turn
    (its opening)."""

    conversation: x.Conversation | None
    said: Mapping[int, str] = field(default_factory=dict)
    speech: tuple[int, ...] = ()
    talk_over: int | None = None
    opening: str = ""


# --- the call's turns ---------------------------------------------------------------------------


@dataclass
class _Turn:
    rti: object
    ask: str | None
    caller: dict | None = None
    prompts: list = field(default_factory=list)


def _grouped(rows: Sequence[dict]) -> tuple[_Turn, list[_Turn]]:
    """(the opening, the reporting turns after it, in order); a prompt with no caller and no
    re-prompt or hand-off result goes with the turn before it (or the opening, before any)."""
    groups: dict[object, _Turn] = {}
    for row in rows:
        rti = row.get("reporting_turn_index")
        if row.get("who") not in ("ava", "caller") or rti is None:
            continue
        held = groups.setdefault(rti, _Turn(rti, text(row.get("ask_result"))))
        if row.get("who") == "caller":
            held.caller = row
        else:
            held.prompts.append(row)
    opening, out = _Turn(None, None), []
    for held in groups.values():
        if held.caller or held.ask in (NO_INPUT, NO_MATCH, AGENT_REQUESTED):
            out.append(held)
        else:
            (out[-1] if out else opening).prompts.extend(held.prompts)
    return opening, out


def _caller_words(call: Mapping, rows: Sequence[dict]) -> dict[int, list[str]]:
    """Each caller row's words from the caller's sideband transcript, by table turn."""
    windows = {
        row["turn"]: (
            row["audio_start_ms"] - CALLER_SLACK_MS,
            row["audio_end_ms"] + CALLER_SLACK_MS,
        )
        for row in rows
        if row.get("who") == "caller"
        and isinstance(row.get("turn"), int)
        and amount(row.get("audio_start_ms")) is not None
        and amount(row.get("audio_end_ms")) is not None
    }
    out: dict[int, list[str]] = {}
    for item in call.get("transcript") or []:
        item = obj(item)
        start, end, words = (
            amount(item.get("start")),
            amount(item.get("end")),
            text(item.get("text")),
        )
        if item.get("speaker") != "tester" or None in (start, end) or not words:
            continue
        overlap = {turn: min(end, hi) - max(start, lo) for turn, (lo, hi) in windows.items()}
        best = max(overlap, key=overlap.get, default=None)
        if best is not None and overlap[best] > 0:
            out.setdefault(best, []).append(words)
    return out


def _words(row: dict | None, heard: Mapping[int, list[str]]) -> str:
    if row is None:
        return ""
    genesys = text(row.get("text")) or ""
    said = " ".join(heard.get(row.get("turn"), [])) or genesys
    digits = [d for d in _DIGITS.findall(genesys) if d not in said]
    return " ".join([said, *digits])


def _reply(turn: _Turn) -> str:
    words = [text(p.get("text")) or "" for p in turn.prompts]
    return " ".join(w for w in words if w and not w.startswith(_PLATFORM))


def _tools(turn: _Turn) -> tuple[str, ...]:
    return tuple(str(t) for p in turn.prompts for t in p.get("tools") or [] if text(t))


def _started(round_dir: Path, slot: str) -> datetime | None:
    genesys = obj(read(round_dir / GENESYS / f"{slot}.json"))
    latency = obj(read(round_dir / GENESYS / f"{slot}{LATENCY}"))
    for value in (
        obj(genesys.get("conversation")).get("conversation_start"),
        latency.get("conversation_start"),
    ):
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            continue
    return None


def _at(start: datetime | None, ms: object) -> str | None:
    found = amount(ms)
    if start is None or found is None:
        return None
    return (start + timedelta(milliseconds=found)).isoformat().replace("+00:00", "Z")


def _tool_waits(round_dir: Path, slot: str) -> dict[object, float]:
    """Each reporting turn's tool time in seconds (genesys/<slot>.latency.json)."""
    turns = obj(read(round_dir / GENESYS / f"{slot}{LATENCY}")).get("reporting_turns") or []
    out = {}
    for turn in turns:
        turn = obj(turn)
        tools = [amount(obj(t).get("duration_ms")) for t in turn.get("tools") or []]
        ms = amount(turn.get("tool_ms"))
        ms = ms if ms is not None else sum(t for t in tools if t is not None) if tools else None
        if ms is not None:
            out[turn.get("turn_index")] = ms / 1000
    return out


def _talk_over(scored: Mapping) -> int | None:
    gates = obj(scored.get("metric_gates"))
    over = obj(gates.get("agent_overlaps_max")).get("value")
    stops = obj(gates.get("barge_in_stop_required")).get("value")
    count = None
    if isinstance(over, int) and not isinstance(over, bool) and over >= 0:
        count = over
    stopped = _STOPPED.fullmatch(stops) if isinstance(stops, str) else None
    if stopped:
        count = (count or 0) + max(0, int(stopped.group(2)) - int(stopped.group(1)))
    return count


# --- the conversation ---------------------------------------------------------------------------


def _ending(call: Mapping, handed_off: bool) -> str:
    if handed_off:
        return x.HANDED_OFF
    return x.AVA_ENDED if call.get("ended_by") in _AVA_ENDINGS else x.CUT


def _handoff(turns: Sequence[_Turn], scored: Mapping) -> int | None:
    for number, turn in enumerate(turns, 1):
        if turn.ask == AGENT_REQUESTED or any(_ESCALATION_TOOL.search(t) for t in _tools(turn)):
            return number
    observed = obj(scored.get("outcome")).get("observed")
    return len(turns) if observed == "escalated" and turns else None


def _gaps(turns, built, waits) -> tuple[x.Gap, ...] | None:
    if not any(t.reply_ms is not None for t in built) and not waits:
        return None
    out = []
    for number, (turn, made) in enumerate(zip(turns, built, strict=True), 1):
        if made.reply_ms is not None:
            out.append(x.Gap(number, round(made.reply_ms / 1000, 2)))
        wait = waits.get(turn.rti)
        if wait:
            before = built[number - 2].reply if number > 1 else ""
            held = bool(HOLDING.search(made.reply) or HOLDING.search(before))
            out.append(x.Gap(number, round(wait, 2), tool=True, held=held))
    return tuple(out)


def heard(
    round_dir: Path,
    slot: str,
    scenario: Mapping,
    scored: Mapping,
    call: Mapping,
    checks_passed: bool | None,
    problems: Sequence[str] = (),
    *,
    critical: bool = False,
) -> Heard:
    """A placed call as the signals read it. `scenario` is the voice scenario played (its
    expected end state), `scored` its scorecard attempt ({} when none), `call` its call file;
    `checks_passed` and `problems` its checked findings as voice_results made them; `critical`
    when its golden scenario is (its urgency is in what the caller opens with)."""
    timeline, rows = voice_quotes.timeline_rows(round_dir, slot)
    talk = _talk_over(scored)
    if timeline is None:
        return Heard(None, talk_over=talk)
    opening, turns = _grouped(rows)
    caller = _caller_words(call, rows)
    gaps = voice_timing.reply_gaps(dict(scored), timeline) or {}
    start = _started(round_dir, slot)
    built = []
    for turn in turns:
        first = next((p.get("turn") for p in turn.prompts), None)
        built.append(
            x.Turn(
                customer=_words(turn.caller, caller),
                reply=_reply(turn),
                customer_at=_at(start, (turn.caller or {}).get("audio_end_ms")),
                reply_ms=gaps.get(first),
                tools=_tools(turn),
                no_match=turn.ask == NO_MATCH,
                no_input=turn.ask == NO_INPUT,
            )
        )
    handoff = _handoff(turns, scored)
    expected = obj(scenario.get("expected_outcome")).get("end_state") == "escalated"
    conversation = x.Conversation(
        channel=x.VOICE,
        turns=tuple(built),
        ending=_ending(call, handoff is not None),
        handoff_turn=handoff,
        handoff_expected=expected,
        urgent=critical,
        checks_passed=checks_passed,
        check_problems=tuple(problems),
        gaps=_gaps(turns, built, _tool_waits(round_dir, slot)),
        talk_over=talk,
    )
    said = voice_quotes.ava_said(rows)
    speech = tuple(n for n, turn in enumerate(turns) if turn.caller is not None)
    return Heard(conversation, said, speech, talk, _reply(opening))


def with_checks(h: Heard, passed: bool | None, problems: Sequence[str]) -> Heard:
    """The call with its checked findings: whether every check passed (None: not every check
    could be made, or it was not judged) and the failed ones' words."""
    if h.conversation is None:
        return h
    made = dataclasses.replace(h.conversation, checks_passed=passed, check_problems=tuple(problems))
    return dataclasses.replace(h, conversation=made)


def _spoken(h: Heard) -> tuple[x.Turn, ...]:
    turns = h.conversation.turns if h.conversation else ()
    return tuple(turns[n] for n in h.speech)


def greeting(calls: Sequence[tuple[str, Heard]]) -> str | None:
    """The round's greeting (experience.greeting_of): on a call the AVA greets before the caller
    speaks, so it is the opening shared by the most scenarios (each counted once), and a first
    reply alike it is only a greeting."""
    openings = [
        (sid, x.Conversation(x.VOICE, (x.Turn("", h.opening),), x.CUT))
        for sid, h in calls
        if h.opening
    ]
    return x.greeting_of(openings)


# --- the signals ----------------------------------------------------------------------------------


def _not_measured() -> dict:
    return {"value": None, "level": x.NONE, "evidence": []}


def _wordless(signal: Mapping) -> dict:
    """A signal with no word said on the call: each evidence item without its quote, and the
    first reply's "it took up" naming no word."""
    evidence = []
    for item in signal.get("evidence") or []:
        kept = {k: v for k, v in item.items() if k != "quote"}
        if str(kept.get("why", "")).startswith(_TOOK_UP):
            kept["why"] = TOOK_UP
        evidence.append(kept)
    return {**signal, "evidence": evidence}


def _first_reply(h: Heard, greeting_: str | None) -> dict:
    """firstReplyActs over the turns with the caller's words, its evidence on the call's turn; a
    first reply that hands the caller to a person acts on it."""
    signal = x.first_reply_acts(_spoken(h), greeting_)
    if not h.speech:
        return signal
    turn = h.speech[0] + 1
    if h.conversation is not None and h.conversation.handoff_turn == turn:
        return {"value": True, "level": x.OK, "evidence": [{"turn": turn, "why": HANDED}]}
    return {**signal, "evidence": [{**e, "turn": turn} for e in signal["evidence"]]}


def signals(h: Heard, greeting_: str | None) -> dict[str, dict]:
    """The call's signals, voice keys in experience.KEYS order, with no word said on the call;
    each "not measured" with no timeline, but talk-over, which the scorecard measures."""
    if h.conversation is None:
        out = {key: _not_measured() for key in x.KEYS if key != "fitsText"}
        out["talkOver"] = x.signals(x.Conversation(x.VOICE, (), x.CUT, talk_over=h.talk_over))[
            "talkOver"
        ]
        return out
    made = x.signals(h.conversation, greeting=greeting_)
    made["firstReplyActs"] = _first_reply(h, greeting_)
    return {key: _wordless(signal) for key, signal in made.items()}


# --- the code checks ------------------------------------------------------------------------------


def checks(golden: Scenario | None, h: Heard, greeting_: str | None) -> tuple[list[str], list[str]]:
    """(the failed checks, the checks the round files could not make) of the scenario's
    `withinTurns` and `firstReplyActs`, in words; none for no golden scenario."""
    if golden is None:
        return [], []
    failed, unchecked = [], []
    within = next(
        (e.within_turns for e in golden.expectations if e.kind == ESCALATES and e.within_turns),
        None,
    )
    if within is not None:
        late = _late(h, within)
        if late is None:
            unchecked.append(NOT_CHECKED.format(what=f"a hand-off within {within} replies"))
        elif late:
            failed.append(late)
    if golden.first_reply_acts:
        signal = _first_reply(h, greeting_) if h.conversation else _not_measured()
        if signal["level"] == x.NONE:
            unchecked.append(NOT_CHECKED.format(what="the first reply acting on the first turn"))
        elif signal["value"] is False:
            failed.append(FIRST.format(why=signal["evidence"][0]["why"]))
    return failed, unchecked


def _late(h: Heard, within: int) -> str | None:
    """Why the hand-off came later than `within` replies, "" when it did not or none happened
    (the escalates assertion and the outcome say so), None when it cannot be checked."""
    if h.conversation is None:
        return None
    handoff = h.conversation.handoff_turn
    if handoff is None:
        return ""
    turns = h.conversation.turns
    asked = [n for n in h.speech if n < handoff] or [handoff - 1]
    said = [turns[n].customer for n in asked]
    answers = [turns[n].reply for n in asked]
    _, replies = x.replies_to_person(said, len(said), answers, urgent=True)
    return LATE.format(count=replies, within=within) if replies > within else ""


# --- the round ------------------------------------------------------------------------------------


def golden_of(scenario: Mapping, goldens: Mapping[str, Scenario]) -> Scenario | None:
    """The golden scenario a voice scenario was written from; None for a voice-only extra."""
    source = obj(scenario.get("source"))
    return None if source.get("extra") else goldens.get(str(source.get("ref")))


def critical_ids(scenarios: Sequence[Mapping], goldens: Mapping[str, Scenario]) -> list[str]:
    """The voice scenarios whose golden scenario is critical, in order."""
    return [
        str(s.get("id"))
        for s in scenarios
        if (g := golden_of(s, goldens)) is not None and g.critical
    ]


def round_of(attempts: Sequence[x.Attempt], critical: Sequence[str]) -> dict:
    """The round's roll-up (experience.roll_up on voice)."""
    return x.roll_up(attempts, critical=critical, channel=x.VOICE)


def said(rolled: Mapping) -> str:
    """The roll-up in one line, with dead air and talk-over where measured."""
    line = x.said(rolled)
    for key, words in (("deadAir", "dead air"), ("talkOver", "talk-over")):
        if key in rolled:
            line += f"; {words} {rolled[key]['total']}"
    return line


def critical_lines(rolled: Mapping) -> list[str]:
    """Each critical scenario's n of m and its result, in words, by the rule its status follows
    (voice_results): every call passing at fewer than CERTIFYING_ATTEMPTS calls is incomplete."""
    word = {True: "pass", False: "fail", None: "not judged yet"}
    short = (
        f"incomplete, a critical scenario passes only when {CERTIFYING_ATTEMPTS} of "
        f"{CERTIFYING_ATTEMPTS} calls pass"
    )
    return [
        f"  critical {c['scenarioId']}: {c['said']} calls passed: "
        f"{short if c['passK'] is True and c['of'] < CERTIFYING_ATTEMPTS else word[c['passK']]}"
        for c in rolled.get("critical") or []
    ]


def fewer_attempts_line(
    scenarios: Sequence[Mapping], goldens: Mapping[str, Scenario], attempts: int
) -> str | None:
    """One line when a critical scenario is played fewer than CERTIFYING_ATTEMPTS times: it
    certifies at that many, and how to ask for them; it never changes the plan or the cap."""
    ids = critical_ids(scenarios, goldens)
    if not ids or attempts >= CERTIFYING_ATTEMPTS:
        return None
    named = ", ".join(ids)
    alone = f"--only {ids[0]} --attempts {CERTIFYING_ATTEMPTS}"
    return (
        f"Critical scenario{'s' if len(ids) > 1 else ''} {named}: played {attempts} time"
        f"{'s' if attempts != 1 else ''} here; a critical scenario certifies at "
        f"{CERTIFYING_ATTEMPTS} attempts, all passing. Ask for them with --attempts "
        f"{CERTIFYING_ATTEMPTS}, or play one on its own ({alone}); each attempt is one more "
        "paid call."
    )
