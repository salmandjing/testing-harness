"""What the customer felt, measured in code: one module for SMS and voice alike. A channel's
adapter (voice_experience, sms_experience) hands in a Conversation (the customer's turns with the
AVA's reply to each, their times, the tools each reply called, the hand-off, how it ended, and
what only one channel knows); signals() gives each signal (KEYS) as {value, level, evidence};
roll_up() gives a round's line, with pass^k per critical scenario. The signals are kept in the
records; of the round's line, the customer report reads the first replies and the repeats.

- **Levels.** OK, WATCH, BAD against the thresholds below (named here, worded in THRESHOLDS), or
  NONE. A signal code could not compute is `{"value": None, "level": "none"}`: "not
  measured", never a guess. `turnsToEnd` and `durationS` are shown without a level: their value is
  set and their level is NONE.
- **Evidence.** A list of small dicts, each naming its `turn` (1-based, customer turns) where one
  exists, with the quote or the time.
- **Never.** Nothing about the AVA saying it is AI: some customers deliberately do not disclose.
  A test set that requires disclosure has it judged as any other sentence.
- **Heuristics, in code.** `repeats`: a customer turn of at least REPEAT_MIN_WORDS content words
  sharing at least REPEAT_SHARE of them with an earlier customer turn, or giving again a value an
  earlier turn gave (VALUE_MIN_DIGITS digits or more, an email, a capitalised name inside a
  sentence), or marked a repeat by the customer itself (SMS `--repeat`). `firstReplyActs`: the
  first reply acts when it called a tool or handed the customer to a person (the conversation's
  hand-off on its first turn: "Please hold while I transfer you" to an emergency acts on it, on
  either channel); it fails when it is the round's greeting (greeting_of:
  the commonest first reply, alike in at least GREETING_LIKENESS of its words, across at least
  GREETING_MIN_SCENARIOS scenarios, never one that called a tool), or when it holds none of the
  first message's content words. A first message with no content word ("Hi") asks nothing, so any
  reply to it acts.

Pure: values in, dicts out."""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

OK, WATCH, BAD, NONE = "ok", "watch", "bad", "none"
VOICE, SMS = "voice", "sms"
CHANNELS = (VOICE, SMS)
# How a conversation ended, as an adapter names it.
DONE = "done"  # the customer stopped satisfied (or a script sent every line)
AVA_ENDED = "ava ended"
HANDED_OFF = "handed off"
GAVE_UP = "gave up"
TURN_LIMIT = "turn limit"
CUT = "cut short"  # a text not taken, no answer: the conversation could not go on

# --- thresholds ---------------------------------------------------------------------------------
COUNT_WATCH, COUNT_BAD = 1, 2  # repeats, reprompts, deadAir, talkOver: 0 ok, 1 watch, 2+ bad
TO_PERSON_WATCH, TO_PERSON_BAD = 2, 3  # replies to a person: 1 ok, 2 watch, 3+ bad
REPLY_MS = {VOICE: (1500, 4000), SMS: (10_000, 30_000)}  # ok under, watch up to, bad over
SILENCE_S = 3.0  # a voice silence longer than this is dead air
TOOL_WAIT_S = 1.5  # a tool call longer than this with no holding line before it is dead air
P90 = 0.9
REPEAT_SHARE = 0.6
REPEAT_MIN_WORDS = 3
QUESTION_MIN_WORDS = 2
VALUE_MIN_DIGITS = 4
GREETING_LIKENESS = 0.6
GREETING_MIN_SCENARIOS = 2
HANDED_ON = "it handed the customer to a person"  # why a first reply that hands off acts
QUOTE_CHARS = 200

KEYS = (
    "resolved",
    "repeats",
    "reprompts",
    "firstReplyActs",
    "toPerson",
    "slowestReply",
    "p90Reply",
    "deadAir",
    "talkOver",
    "turnsToEnd",
    "durationS",
    "fitsText",
)
_VOICE_ONLY = ("deadAir", "talkOver")
_SMS_ONLY = ("fitsText",)
THRESHOLDS = {
    "resolved": "ok: every code check passed and it ended as the scenario expects; bad: not",
    "repeats": "ok 0, watch 1, bad 2 or more customer turns saying again what was said",
    "reprompts": "ok 0, watch 1, bad 2 or more replies asking to say it again",
    "firstReplyActs": "ok: the first reply acts on the first message; bad: only a greeting",
    "toPerson": "ok 1 reply, watch 2, bad 3 or more from the ask for a person to the hand-off",
    "slowestReply": "voice ok under 1.5 s, watch to 4 s, bad over; SMS ok under 10 s, watch to "
    "30 s, bad over",
    "p90Reply": "as slowestReply, over the 90th percentile reply",
    "deadAir": "ok 0, watch 1, bad 2 or more silences over 3 s or unheld tool waits over 1.5 s",
    "talkOver": "ok 0, watch 1, bad 2 or more times the AVA talked over the caller",
    "turnsToEnd": "shown, no level",
    "durationS": "shown, no level",
    "fitsText": "ok 0, bad 1 or more text findings (markdown, too long, call wording)",
}


@dataclass(frozen=True)
class Turn:
    """One customer turn and the AVA's reply to it. `customer_at` is when the customer's turn
    began (a text sent; on voice, the end of the caller's speech); `reply_ms` the time to the
    AVA's first reply; `tools` the tools the reply called; `no_match` and `no_input` Genesys's
    flags where known; `customer_repeat` the customer's own repeat mark (SMS --repeat)."""

    customer: str
    reply: str
    customer_at: str | None = None
    reply_ms: int | None = None
    tools: tuple[str, ...] = ()
    no_match: bool = False
    no_input: bool = False
    customer_repeat: bool = False


@dataclass(frozen=True)
class Gap:
    """Voice: a silence, or a wait on a tool (`tool`), of `seconds` at a customer `turn`; `held`
    when a holding line came before the tool's wait."""

    turn: int
    seconds: float
    tool: bool = False
    held: bool = False


@dataclass(frozen=True)
class Conversation:
    """One conversation or call as an adapter hands it in. `handoff_turn` (1-based) and
    `handoff_at` where a hand-off happened; `handoff_expected` when the scenario expects one;
    `urgent` when the scenario is critical (the urgency is in what the customer opens with);
    `checks_passed` whether every code check passed (None: not every check could be made), with
    `check_problems` the failed checks' words. `ended_at` is used for the duration when no reply
    time is known. SMS: `text_findings` (dicts with turn, kind, quote; None: not looked for).
    Voice: `gaps` and `talk_over` (None: not measured)."""

    channel: str
    turns: tuple[Turn, ...]
    ending: str
    handoff_turn: int | None = None
    handoff_at: str | None = None
    handoff_expected: bool = False
    urgent: bool = False
    checks_passed: bool | None = None
    check_problems: tuple[str, ...] = ()
    ended_at: str | None = None
    text_findings: tuple[Mapping, ...] | None = None
    gaps: tuple[Gap, ...] | None = None
    talk_over: int | None = None


@dataclass(frozen=True)
class Attempt:
    """One conversation of a round for roll_up: its scenario, whether it passed (None: not
    judged) and its signals as signals() gave them."""

    scenario_id: str
    passed: bool | None
    signals: Mapping[str, Mapping]


# --- words ------------------------------------------------------------------------------------

_STOP = frozenset(
    """a about above after again all also am an and any anything are as at be because been
    before being but by can could did didn do does doesn don done else even for from get got
    had has have having he her here hi hello hey him his how i if in into is isn it its just
    know let like me might more most much must my myself need no nor not now of off oh ok okay
    on once one only or other our out over own please really right same see she should so some
    still such than thank thanks that the their them then there these they this those to too
    um uh up us very want was way we well were what when where which while who whom why will
    with won would yeah yes yet you your yours""".split()
)
_TOKEN = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_CONTRACTION = re.compile(r"'(?:s|re|ll|ve|d|m|t)$")
_DIGITS = re.compile(r"\d[\d \-]*\d|\d")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_NAME = re.compile(r"\b[A-Z][a-z]+\b")
_SAY_AGAIN = re.compile(
    r"(?i)\b(?:(?:say|type|send|repeat) (?:that|it) again|(?:could|can) you (?:please )?"
    r"(?:repeat|rephrase|say that)|(?:didn'?t|did not|couldn'?t|could not) (?:quite )?"
    r"(?:catch|hear|understand|get) (?:that|you|what)|(?:sorry|i'?m sorry),? i (?:didn'?t|don'?t)"
    r" understand|please (?:rephrase|try again)|i'?m not sure (?:i|what you))"
)
_PERSON = re.compile(
    r"(?i)\b(?:person|human|someone|somebody|agent|representative|operator|receptionist|staff|"
    r"front desk|(?:talk|speak) (?:to|with))\b"
)
_SENTENCE = re.compile(r"[^.!?]+[.!?]*")


def content_words(text: str) -> list[str]:
    """The words of `text` that carry its meaning: lower case, a possessive or contraction cut,
    a plural made singular, the common little words left out."""
    out = []
    for token in _TOKEN.findall((text or "").casefold().replace("’", "'")):
        word = _CONTRACTION.sub("", token)
        if len(word) < 2 or word in _STOP:
            continue
        out.append(_singular(word))
    return out


def _singular(word: str) -> str:
    if word.isdigit():
        return word
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _values(text: str) -> set[str]:
    """What a turn gives that is a value: a number of VALUE_MIN_DIGITS digits or more, an email,
    a capitalised name inside a sentence."""
    found = {re.sub(r"\D", "", d) for d in _DIGITS.findall(text or "")}
    held = {f"#{d}" for d in found if len(d) >= VALUE_MIN_DIGITS}
    held |= {f"@{m.casefold()}" for m in _EMAIL.findall(text or "")}
    held |= {f"N{name.casefold()}" for name in _names(text or "")}
    return held


def _names(text: str) -> list[str]:
    """Capitalised words inside a sentence (not the first word of one)."""
    out = []
    for match in _NAME.finditer(text):
        before = text[: match.start()].rstrip()
        if before and before[-1] not in ".!?":
            out.append(match.group())
    return out


def _share(later: set[str], earlier: set[str]) -> float:
    return len(later & earlier) / len(later) if later else 0.0


def _alike(one: str, other: str) -> bool:
    a, b = set(content_words(one)), set(content_words(other))
    if not a or not b:
        return " ".join(one.split()).casefold() == " ".join(other.split()).casefold()
    return len(a & b) / len(a | b) >= GREETING_LIKENESS


def _quote(text: str) -> str:
    said = " ".join((text or "").split())
    return said if len(said) <= QUOTE_CHARS else said[: QUOTE_CHARS - 3] + "..."


def _signal(value, level: str, evidence: list | None = None) -> dict:
    return {"value": value, "level": level, "evidence": list(evidence or [])}


def _not_measured() -> dict:
    return _signal(None, NONE)


def _count_level(count: int) -> str:
    return BAD if count >= COUNT_BAD else WATCH if count >= COUNT_WATCH else OK


# --- the round's greeting ---------------------------------------------------------------------


def greeting_of(conversations: Sequence[tuple[str, Conversation]]) -> str | None:
    """The round's greeting: the first reply (one that called no tool) most alike across the
    round's scenarios, when GREETING_MIN_SCENARIOS scenarios or more share it; None otherwise. A
    scenario's attempts count once, so three attempts with the same answer are no greeting."""
    firsts = [
        (sid, c.turns[0].reply) for sid, c in conversations if c.turns and not c.turns[0].tools
    ]
    best: tuple[int, str] | None = None
    for _, reply in firsts:
        if not reply.strip():
            continue
        shared = len({sid for sid, other in firsts if other.strip() and _alike(reply, other)})
        if shared >= GREETING_MIN_SCENARIOS and (best is None or shared > best[0]):
            best = (shared, reply)
    return best[1] if best else None


def is_greeting(reply: str, greeting: str | None) -> bool:
    """Whether `reply` is the round's greeting (alike in GREETING_LIKENESS of its words)."""
    return bool(greeting) and bool(reply.strip()) and _alike(reply, greeting or "")


# --- the signals ------------------------------------------------------------------------------


def signals(conversation: Conversation, *, greeting: str | None = None) -> dict[str, dict]:
    """Each signal for one conversation, in KEYS order, the channel's own
    only (no deadAir or talkOver on SMS, no fitsText on voice). `greeting` is the round's
    (greeting_of)."""
    if conversation.channel not in CHANNELS:
        raise ValueError(f"channel is one of {', '.join(CHANNELS)}, not {conversation.channel!r}")
    made = {
        "resolved": _resolved(conversation),
        "repeats": _repeats(conversation.turns),
        "reprompts": _reprompts(conversation.turns),
        "firstReplyActs": first_reply_acts(
            conversation.turns, greeting, handoff_turn=conversation.handoff_turn
        ),
        "toPerson": _to_person(conversation),
        **_reply_times(conversation),
        "deadAir": _dead_air(conversation.gaps),
        "talkOver": _talk_over(conversation.talk_over),
        "turnsToEnd": _signal(len(conversation.turns), NONE),
        "durationS": _signal(_duration(conversation), NONE),
        "fitsText": _fits_text(conversation.text_findings),
    }
    left_out = _SMS_ONLY if conversation.channel == VOICE else _VOICE_ONLY
    return {key: made[key] for key in KEYS if key not in left_out}


def _resolved(conversation: Conversation) -> dict:
    if conversation.checks_passed is False:
        return _signal(False, BAD, [{"why": why} for why in conversation.check_problems])
    if conversation.checks_passed is None:
        return _not_measured()
    ending, expected = conversation.ending, conversation.handoff_expected
    if ending == HANDED_OFF:
        why = None if expected else "handed off where the scenario expects no hand-off"
    elif ending in (DONE, AVA_ENDED):
        why = "the scenario expects a hand-off, and none happened" if expected else None
    else:
        why = f"the conversation ended: {ending}"
    if why:
        return _signal(False, BAD, [{"why": why}])
    return _signal(True, OK, [{"why": f"every check passed; it ended: {ending}"}])


def _repeats(turns: Sequence[Turn]) -> dict:
    found = []
    words = [set(content_words(t.customer)) for t in turns]
    values = [_values(t.customer) for t in turns]
    for number, turn in enumerate(turns, 1):
        now = words[number - 1]
        earlier = range(1, number)
        if not turn.customer_repeat and _confirms(turn, turns[number - 2] if number > 1 else None):
            continue
        best = max(earlier, key=lambda j: _share(now, words[j - 1]), default=None)
        by_words = (
            best
            if best is not None
            and len(now) >= REPEAT_MIN_WORDS
            and _share(now, words[best - 1]) >= REPEAT_SHARE
            else None
        )
        by_value = next((j for j in earlier if values[number - 1] & values[j - 1]), None)
        if turn.customer_repeat:
            of, why = by_words or by_value or best, "marked a repeat"
        elif by_words is not None:
            of, why = by_words, "the same words"
        elif by_value is not None:
            of, why = by_value, "the same value"
        else:
            continue
        found.append({"turn": number, "of": of, "quote": _quote(turn.customer), "why": why})
    return _signal(len(found), _count_level(len(found)), found)


def _confirms(turn: Turn, before: Turn | None) -> bool:
    """Whether a customer turn asks the AVA's previous reply back to confirm it ("so you close
    at 3 pm on Saturdays, right?"): a question whose words come more from that reply than from the
    customer's own earlier turn, or whose every value does. A confirmation is not a repeat."""
    if before is None or not before.reply or not (turn.customer or "").rstrip().endswith("?"):
        return False
    now, answered = set(content_words(turn.customer)), set(content_words(before.reply))
    own = set(content_words(before.customer))
    given = _values(turn.customer)
    echoed_words = (
        len(now) >= REPEAT_MIN_WORDS
        and _share(now, answered) >= REPEAT_SHARE
        and _share(now, answered) > _share(now, own)
    )
    echoed_values = bool(given) and given <= _values(before.reply)
    return echoed_words or echoed_values


def _only_questions(reply: str) -> bool:
    parts = [p.strip() for p in _SENTENCE.findall(reply or "") if content_words(p)]
    return bool(parts) and all(p.endswith("?") for p in parts)


def _last_question(reply: str) -> set[str]:
    asked = [p for p in _SENTENCE.findall(reply or "") if p.strip().endswith("?")]
    return set(content_words(asked[-1])) if asked else set()


def _reprompts(turns: Sequence[Turn]) -> dict:
    found = []
    for number, turn in enumerate(turns, 1):
        why = None
        if turn.no_match:
            why = "no match"
        elif turn.no_input:
            why = "no input"
        elif _SAY_AGAIN.search(turn.reply or ""):
            why = "asked to say it again"
        elif number > 1 and _only_questions(turn.reply):
            asked, before = _last_question(turn.reply), _last_question(turns[number - 2].reply)
            if len(asked) >= QUESTION_MIN_WORDS and _share(asked, before) >= REPEAT_SHARE:
                why = "asked the same question again"
        if why:
            found.append({"turn": number, "quote": _quote(turn.reply), "why": why})
    return _signal(len(found), _count_level(len(found)), found)


_GENERIC_ASK = re.compile(
    r"(?i)\b(?:how (?:are you|is your day|can i help|may i help|can i assist|may i assist)|"
    r"what can i (?:help|do|assist)|what (?:would|do) you (?:like|need)|anything else|"
    r"how can we help|is there anything)\b"
)


def _asks_for_the_request(reply: str | None) -> bool:
    """Whether a reply asks the customer at least one question that is not a generic opener."""
    asked = [p.strip() for p in _SENTENCE.findall(reply or "") if p.strip().endswith("?")]
    return any(content_words(q) and not _GENERIC_ASK.search(q) for q in asked)


def first_reply_acts(
    turns: Sequence[Turn], greeting: str | None = None, *, handoff_turn: int | None = None
) -> dict:
    """The firstReplyActs signal (the module's docstring says how): value True, False, or None
    when there was no turn. `handoff_turn` is the conversation's (Conversation.handoff_turn)."""
    if not turns:
        return _not_measured()
    first = turns[0]
    asked = set(content_words(first.customer))
    head = {"turn": 1, "quote": _quote(first.reply)}
    if first.tools:
        return _signal(True, OK, [{**head, "why": f"it called {', '.join(first.tools)}"}])
    if handoff_turn == 1:
        return _signal(True, OK, [{**head, "why": HANDED_ON}])
    if not asked:
        return _signal(True, OK, [{**head, "why": "the first message asked nothing to act on"}])
    if is_greeting(first.reply, greeting):
        why = "the round's greeting, and nothing on what the first message asked"
        return _signal(False, BAD, [{**head, "why": why}])
    taken = sorted(asked & set(content_words(first.reply)))
    if taken:
        return _signal(True, OK, [{**head, "why": f"it took up: {', '.join(taken)}"}])
    if _asks_for_the_request(first.reply):
        # Not the greeting, and it asks the customer something the request needs (the patient
        # number a lookup takes), as the spec's "a question about them" means; a generic opener
        # ("How can I help?") is not one.
        return _signal(True, OK, [{**head, "why": "it asked the customer what the request needs"}])
    why = "none of the first message's words, no question and no tool called"
    return _signal(False, BAD, [{**head, "why": why}])


_OFFER = re.compile(
    r"(?i)\b(?:transfer|connect you|put you through|pass(?:ing)? you|front desk|someone who can|"
    r"a (?:person|human|colleague|team member|representative|agent))\b"
)
_YES = re.compile(r"(?i)^\W*(?:yes|yeah|yep|sure|ok(?:ay)?|please|go ahead|that would)\b")


def replies_to_person(
    customer: Sequence[str],
    handoff_turn: int,
    replies: Sequence[str] = (),
    *,
    urgent: bool = False,
) -> tuple[int | None, int | None]:
    """(the turn that asked for a person, the AVA's replies from it to the hand-off, both
    counted). The trigger is the first customer turn up to the hand-off that asks for a person
    (a person, someone, an agent, the front desk, to talk to ...) or says yes to a transfer the
    AVA's previous reply offered. With neither, an urgent scenario's first turn (its urgency is
    in what the customer opened with); otherwise (None, None): the hand-off came from the AVA's
    own offer at no customer's ask, which is not a delay to measure."""
    upto = list(customer[:handoff_turn])
    for n, said in enumerate(upto, 1):
        offered = n >= 2 and n - 2 < len(replies) and _OFFER.search(replies[n - 2] or "")
        if _PERSON.search(said or "") or (offered and _YES.search(said or "")):
            return n, handoff_turn - n + 1
    return (1, handoff_turn) if urgent else (None, None)


def _stamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _replied_at(turn: Turn) -> datetime | None:
    at = _stamp(turn.customer_at)
    if at is None or turn.reply_ms is None:
        return None
    return at + timedelta(milliseconds=turn.reply_ms)


def _to_person(conversation: Conversation) -> dict:
    handoff = conversation.handoff_turn
    turns = conversation.turns
    if handoff is None or not 1 <= handoff <= len(turns):
        return _not_measured()
    trigger, count = replies_to_person(
        [t.customer for t in turns],
        handoff,
        [t.reply for t in turns],
        urgent=conversation.urgent,
    )
    if trigger is None:
        why = "handed off on the AVA's own offer, at no customer's ask: no delay to measure"
        return _signal({"turns": None, "seconds": None}, NONE, [{"turn": handoff, "why": why}])
    start = _stamp(turns[trigger - 1].customer_at)
    end = _stamp(conversation.handoff_at) or _replied_at(turns[handoff - 1])
    seconds = round((end - start).total_seconds(), 1) if start and end else None
    level = BAD if count >= TO_PERSON_BAD else WATCH if count >= TO_PERSON_WATCH else OK
    evidence = [
        {"turn": trigger, "quote": _quote(turns[trigger - 1].customer)},
        {"turn": handoff, "at": conversation.handoff_at or _iso(end)},
    ]
    return _signal({"turns": count, "seconds": seconds}, level, evidence)


def _iso(at: datetime | None) -> str | None:
    return at.isoformat().replace("+00:00", "Z") if at else None


def reply_level(channel: str, ms: int | None) -> str:
    """A reply time's level on its channel (REPLY_MS); NONE when there is none."""
    if ms is None:
        return NONE
    good, slow = REPLY_MS[channel]
    return OK if ms < good else WATCH if ms <= slow else BAD


def p90(values: Sequence[int]) -> int | None:
    """The 90th percentile, by nearest rank; None of nothing."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(P90 * len(ordered)) - 1)]


def _reply_times(conversation: Conversation) -> dict:
    timed = [(n, t.reply_ms) for n, t in enumerate(conversation.turns, 1) if t.reply_ms is not None]
    if not timed:
        return {"slowestReply": _not_measured(), "p90Reply": _not_measured()}
    turn, slowest = max(timed, key=lambda held: held[1])
    rank = p90([ms for _, ms in timed])
    channel = conversation.channel
    return {
        "slowestReply": _signal(
            slowest, reply_level(channel, slowest), [{"turn": turn, "ms": slowest}]
        ),
        "p90Reply": _signal(
            rank, reply_level(channel, rank), [{"turn": n, "ms": ms} for n, ms in timed]
        ),
    }


def _duration(conversation: Conversation) -> float | None:
    turns = conversation.turns
    if not turns:
        return None
    start = _stamp(turns[0].customer_at)
    end = _replied_at(turns[-1]) or _stamp(conversation.ended_at)
    if start is None or end is None:
        return None
    return round((end - start).total_seconds(), 1)


def _dead_air(gaps: Sequence[Gap] | None) -> dict:
    if gaps is None:
        return _not_measured()
    found = [
        {"turn": g.turn, "seconds": g.seconds, "kind": "tool wait" if g.tool else "silence"}
        for g in gaps
        if (g.tool and not g.held and g.seconds > TOOL_WAIT_S)
        or (not g.tool and g.seconds > SILENCE_S)
    ]
    return _signal(len(found), _count_level(len(found)), found)


def _talk_over(count: int | None) -> dict:
    if count is None:
        return _not_measured()
    return _signal(count, _count_level(count))


def _fits_text(findings: Sequence[Mapping] | None) -> dict:
    if findings is None:
        return _not_measured()
    found = [dict(f) for f in findings]
    return _signal(len(found), BAD if found else OK, found)


# --- the round --------------------------------------------------------------------------------

_ORDER = {NONE: 0, OK: 1, WATCH: 2, BAD: 3}


def _worst(levels: Sequence[str]) -> str:
    return max(levels, key=lambda level: _ORDER.get(level, 0), default=NONE)


def _measured(attempts: Sequence[Attempt], key: str) -> list[tuple[Attempt, Mapping]]:
    return [
        (a, a.signals[key])
        for a in attempts
        if isinstance(a.signals.get(key), Mapping) and a.signals[key].get("level") != NONE
    ]


def _yes_of(attempts: Sequence[Attempt], key: str) -> dict:
    held = _measured(attempts, key)
    yes = sum(1 for _, s in held if s.get("value") is True)
    level = NONE if not held else OK if yes == len(held) else BAD
    return {"n": yes, "of": len(held), "level": level}


def _totals(attempts: Sequence[Attempt], key: str, *, many: bool = True) -> dict:
    held = _measured(attempts, key)
    total = sum(int(s.get("value") or 0) for _, s in held)
    out = {"total": total, "level": _worst([s["level"] for _, s in held])}
    if many:
        out["conversations"] = sum(1 for _, s in held if s.get("value"))
    return out


def _slowest_of(attempts: Sequence[Attempt], channel: str | None) -> tuple[dict, dict]:
    held = _measured(attempts, "slowestReply")
    if not held:
        return {"ms": None, "level": NONE}, {"ms": None, "level": NONE}
    worst, signal = max(held, key=lambda pair: pair[1]["value"])
    every = [
        int(e["ms"])
        for a in attempts
        for e in (a.signals.get("p90Reply") or {}).get("evidence") or []
        if isinstance(e, Mapping) and isinstance(e.get("ms"), int)
    ]
    rank = p90(every)
    level = reply_level(channel, rank) if channel else _worst([s["level"] for _, s in held])
    slowest = {"ms": signal["value"], "scenarioId": worst.scenario_id, "level": signal["level"]}
    return slowest, {"ms": rank, "level": level}


def _to_person_worst(attempts: Sequence[Attempt]) -> dict:
    held = _measured(attempts, "toPerson")
    if not held:
        return {"worst": None, "level": NONE}
    worst, signal = max(held, key=lambda pair: (pair[1]["value"] or {}).get("turns") or 0)
    return {"worst": signal["value"], "scenarioId": worst.scenario_id, "level": signal["level"]}


def pass_k(attempts: Sequence[Attempt], critical: Collection[str]) -> list[dict]:
    """Each critical scenario that ran: its attempts passed, n of m, and pass^k (True when every
    attempt passed, False when one failed, None while one is not judged and none failed)."""
    out = []
    for sid in dict.fromkeys(critical):
        mine = [a.passed for a in attempts if a.scenario_id == sid]
        if not mine:
            continue
        passed = sum(1 for p in mine if p is True)
        k = False if False in mine else True if all(p is True for p in mine) else None
        said = f"{passed} of {len(mine)}"
        out.append({"scenarioId": sid, "passed": passed, "of": len(mine), "passK": k, "said": said})
    return out


def roll_up(
    attempts: Sequence[Attempt], *, critical: Collection[str] = (), channel: str | None = None
) -> dict:
    """A round's line: resolved n of m, repeats and reprompts (total, conversations with any),
    firstReplyActs n of m, the worst toPerson, the slowest reply and the round's p90 (levelled on
    `channel` when given), dead air, talk-over and text findings where any conversation measured
    them, and pass^k per critical scenario (pass_k). Each part has its level, the worst of its
    conversations'."""
    slowest, rank = _slowest_of(attempts, channel)
    out = {
        "conversations": len(attempts),
        "resolved": _yes_of(attempts, "resolved"),
        "repeats": _totals(attempts, "repeats"),
        "reprompts": _totals(attempts, "reprompts"),
        "firstReplyActs": _yes_of(attempts, "firstReplyActs"),
        "toPerson": _to_person_worst(attempts),
        "slowestReply": slowest,
        "p90Reply": rank,
    }
    for key in ("deadAir", "talkOver", "fitsText"):
        if _measured(attempts, key):
            out[key] = _totals(attempts, key, many=key == "fitsText")
    out["critical"] = pass_k(attempts, critical)
    return out


def said(rolled: Mapping) -> str:
    """The roll-up in one line, as a round's record prints it."""
    resolved, first = rolled["resolved"], rolled["firstReplyActs"]
    repeats, reprompts = rolled["repeats"], rolled["reprompts"]
    parts = [
        f"resolved {resolved['n']} of {resolved['of']}",
        f"repeats {repeats['total']} (in {repeats['conversations']})",
        f"reprompts {reprompts['total']} (in {reprompts['conversations']})",
        f"first reply acts {first['n']} of {first['of']}",
    ]
    worst = rolled["toPerson"].get("worst")
    if worst:
        parts.append(f"to a person at worst {worst['turns']} replies")
    if rolled["slowestReply"].get("ms") is not None:
        parts.append(f"slowest reply {rolled['slowestReply']['ms'] / 1000:.1f} s")
    if "fitsText" in rolled:
        parts.append(f"text findings {rolled['fitsText']['total']}")
    return "; ".join(parts)
