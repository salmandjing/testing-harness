"""The customer of a played SMS test: what a Claude session (a subagent) is given to play one
scenario, one text at a time, and the check each of its texts passes before it is sent. The
engine never calls a model.

- **The script, in spirit.** The scenario's lines say what the customer wants and the facts they
  give, in order; the customer answers what the AVA asks with them, in its own words, and uses
  their values as written.
- **A greeting first.** An AVA may answer the first text with its greeting alone: the customer is
  told to expect it and say again what it wants.
- **A repeat is marked.** A text that says again what the customer already said is sent with
  `--repeat` (the brief gives that exact line), so the conversation file counts it.
- **A less cooperative customer.** PERSONAS (terse, impatient, or two requests in one text) are
  what a brief can say in a few plain lines (PERSONA_LINES); none says nothing new.
- **A text, not a call.** Plain words, short, no formatting; at most MAX_TEXT_CHARS.
- **No real card or account number.** A text that reads as one (voice_golden.looks_real) is never
  sent, and the refusal never holds the number (text_problem).
- **When to stop.** `done`, `gave-up`, or `turn-limit` after TURN_LIMIT texts; sms-close records
  it. The brief names the exact sms-turn and sms-close lines to run, and no other.

Pure: text in, text out."""

from __future__ import annotations

from dataclasses import dataclass

from testing_harness.scenarios import Scenario
from testing_harness.voice_golden import looks_real

TURN_LIMIT = 12  # the most texts a customer sends in one conversation
MAX_TEXT_CHARS = 320  # two SMS segments
GOAL = "Get what your first text asks for."

# The less cooperative customers a played round assigns (its plan entry's "persona"), and what
# each means, as the customer's brief says it and the judge's brief repeats it.
PERSONAS = ("terse", "impatient", "two-requests")
PERSONA_LINES = {
    "terse": "You text like someone in a hurry: a few words at a time, no greeting, no please. "
    "You give a fact only when you are asked for it.",
    "impatient": "You are short on patience. When the AVA asks for something you already gave, or "
    "answers something you did not ask, say so once, plainly, then carry on. Never rude.",
    "two-requests": "Your first text asks for two things at once: what your first line wants, and "
    "one more plausible question for this company. Then pursue both, your goal first.",
}

# Why a customer stopped, as sms-close takes it.
DONE, GAVE_UP, TURN_LIMIT_REACHED = "done", "gave-up", "turn-limit"
STOPS = (DONE, GAVE_UP, TURN_LIMIT_REACHED)


@dataclass(frozen=True)
class Brief:
    """What the customer is given about its scenario: the caller lines (the script), the goal, who
    they are (None: anyone) and the company they text (None: "the company")."""

    scenario_id: str
    lines: tuple[str, ...]
    goal: str = GOAL
    persona: str | None = None
    company: str | None = None


def brief_of(
    scenario: Scenario,
    *,
    goal: str | None = None,
    persona: str | None = None,
    company: str | None = None,
) -> Brief:
    """A Brief from a golden scenario's turns (an SMS test set has no keyed step: sms_only
    refuses one)."""
    lines = tuple(turn for turn in scenario.turns if isinstance(turn, str))
    return Brief(scenario.id, lines, goal or GOAL, persona, company)


def text_problem(text: str) -> str | None:
    """Why `text` may not be sent as a customer's text, or None: empty, longer than MAX_TEXT_CHARS,
    or holding what reads as a real card or bank account number (never named)."""
    if not text.strip():
        return "the text is empty: write what the customer texts"
    if len(text) > MAX_TEXT_CHARS:
        return (
            f"the text is {len(text)} characters: a text is at most {MAX_TEXT_CHARS} characters "
            "(two SMS segments); write it shorter"
        )
    found = looks_real(text)
    if found is not None:
        return (
            f"the text holds what reads as a real {found.removeprefix('a ')}: never send one; say "
            "you do not have it to hand"
        )
    return None


def customer_brief(
    brief: Brief,
    *,
    attempt: int,
    turn_command: str,
    close_command: str,
    persona_kind: str | None = None,
) -> str:
    """The brief a subagent plays one conversation from, as Markdown. `turn_command` and
    `close_command` are the exact lines to run (sms-turn with TEXT to replace, sms-close with STOP
    and WHY to replace); `persona_kind` is one of PERSONAS, or None for none (ValueError
    otherwise)."""
    if persona_kind is not None and persona_kind not in PERSONA_LINES:
        raise ValueError(f"persona {persona_kind!r} is not one of {', '.join(PERSONAS)}")
    company = brief.company or "the company"
    script = "\n".join(f"{n}. {line}" for n, line in enumerate(brief.lines, 1)) or "(none)"
    who = [f"Who you are: {brief.persona}", ""] if brief.persona else []
    behave = ["## How you behave", "", PERSONA_LINES[persona_kind], ""] if persona_kind else []
    return "\n".join(
        [
            f"# SMS test customer: {brief.scenario_id}, attempt {attempt}",
            "",
            f"You play a customer texting {company} by SMS, to test its virtual agent (the AVA). "
            "You are a person, not an assistant: never help the company, and never say you are a "
            "test, a model or an AI.",
            "",
            "## What you want",
            "",
            f"Your goal: {brief.goal}",
            "",
            *who,
            "Your lines, in order. Follow them in spirit: they say what you want and the facts you "
            "give. Answer what the AVA asks with them, in your own words, and use their values "
            "exactly as written (names, numbers, dates). If asked for something they do not hold, "
            "make up a plausible answer, but never a real-looking payment card number or bank "
            "account number (IBAN): say you do not have it to hand.",
            "",
            script,
            "",
            *behave,
            "## How you text",
            "",
            "- Like a real text message: plain words, one or two short sentences, at most "
            f"{MAX_TEXT_CHARS} characters.",
            "- Use no markdown, no lists, no headings and no links.",
            "- One text at a time: send it, read the AVA's replies, then decide the next.",
            "- The AVA may answer your first text with only its greeting. Then say again what you "
            "want.",
            "",
            "## Send a text",
            "",
            "Run this line with your text in place of TEXT, inside the single quotes (write an "
            "apostrophe as '\\''):",
            "",
            "```",
            turn_command,
            "```",
            "",
            'It prints one line of JSON: {"turn": 1, "replies": ["..."], "ended": false, '
            '"handedOff": false, "turnsLeft": 11}. "replies" are the AVA\'s texts, in order; an '
            'empty list means it sent nothing in time. "ended" means the conversation is over: '
            "the AVA ended it, or it said it was passing you on and the conversation closed (a "
            "transfer no queue picked up ends it this way, and still counts as a hand-off). "
            '"handedOff" means a queue or a person joined and the conversation is still open.',
            "",
            "Exit 2: the text was refused and nothing was sent; the reason is printed. Write "
            "another text, or stop. Exit 1: the text could not be sent; try once more, then stop "
            "with `gave-up`.",
            "",
            "When a text says again something you already said (what you want, or a fact: a "
            "number, a name, a date), send it with `--repeat` at the end of that same line, so it "
            "counts as a repeat:",
            "",
            "```",
            f"{turn_command} --repeat",
            "```",
            "",
            "## When to stop",
            "",
            "- `done`: you got what you wanted, or the AVA said clearly it cannot help and offered "
            'nothing more, or it ended the conversation ("ended"), or a person will take over '
            '("handedOff") or get back to you.',
            "- `gave-up`: the AVA is going in circles, ignores you for three texts or more, or "
            "sent nothing twice in a row.",
            f'- `turn-limit`: you have sent {TURN_LIMIT} texts ("turnsLeft" is 0).',
            "",
            "Then close the conversation, once, with STOP one of the three words and WHY one short "
            "sentence:",
            "",
            "```",
            close_command,
            "```",
            "",
            "Run no other command, and never send a text after you closed it. Then answer with "
            "one line: the stop and why.",
            "",
        ]
    )
