"""SMS testing: text an AVA that is already in a test org, through Genesys Open Messaging, and
judge the conversations.

There is no carrier and no phone number: the texts go in through an Open Messaging integration
that sms-enable creates, and the AVA's tools run for real on every conversation. So nothing here
starts by itself, and it runs in a test org only (a production org is refused, with no override).
No OpenAI key and no money of this tool's own: a scripted round sends the golden test set's lines
word for word, and the judge is a Claude session that reads each judge brief. The commands, in
the order you run them:

    sms-target    name the AVA to text, by its id (reads the org, writes nothing there)
    sms-golden    check and keep your golden test set (free, no org)
    sms-enable    the scan (writes nothing); with --confirm-apply, the integration, the inbound
                  message flow and its route in the org (--inbound-flow: the org's own flow)
    sms-round     open a round: its plan, and in played mode a customer brief per conversation
    sms-play      a scripted round's lines sent word for word (writes to the org: texts)
    sms-turn      one customer text of a played round (writes to the org: the text)
    sms-close     end a played conversation and record why the customer stopped
    sms-read      read the round back, run the code checks, write a judge brief per conversation
    sms-verdict   keep a judge's answer on one conversation (no org)
    sms-finish    the round's SMS test record (no org)
    sms-report    one test as a single HTML file (no org)
    sms-cleanup   the listing (deletes nothing); with --confirm-delete, removes what sms-enable
                  created, by the ids the records hold

Exit codes: 0 done (or a test that passed), 1 a recorded result that did not pass, a text the org
did not take, or a scan that found something missing, 2 refused or stopped.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
from collections.abc import Callable
from pathlib import Path

from testing_harness import (
    sms_converse,
    sms_finish,
    sms_flows,
    sms_only,
    sms_play,
    sms_read,
    sms_report,
    sms_round,
    sms_scan,
    sms_setup,
    sms_state,
    sms_teardown,
    sms_verdict,
    voice_golden,
    voice_lock,
)
from testing_harness.cli import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_REFUSED,
    Context,
    Refused,
    actor,
    tool_versions,
)
from testing_harness.project import STATE_DIR, STATUS_PASS, Project, ProjectError, load
from testing_harness.session import CredentialsError, Session, WrongOrgError
from testing_harness.sms_caller import STOPS
from testing_harness.voice_plan import MAX_ATTEMPTS
from testing_harness.voice_stops import Stopped, as_interrupts

# The tool's own folder (src/testing_harness/cli_sms.py): a played customer's brief runs its
# commands from here.
ROOT = Path(__file__).resolve().parents[2]
# An AVA key names folders under sms/ and golden/: a plain name.
_PLAIN_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


# --- the command line ---------------------------------------------------------------------------


def _attempts(text: str) -> int:
    """--attempts: a whole number from 1 to 5 (argparse refuses anything else, exit 2)."""
    try:
        count = int(text)
    except ValueError:
        count = 0
    if not 1 <= count <= MAX_ATTEMPTS:
        raise argparse.ArgumentTypeError(
            f"--attempts is a whole number from 1 to {MAX_ATTEMPTS}, got {text!r}"
        )
    return count


def _in_round(made: argparse.ArgumentParser, *, one: bool) -> argparse.ArgumentParser:
    """A command on one round, and with `one` on one conversation of it."""
    made.add_argument("--ava", required=True, help="the AVA's key in the project")
    made.add_argument("--round", required=True, metavar="ID", help="the round (R01)")
    if one:
        made.add_argument("--scenario", required=True, help="the conversation's scenario id")
        made.add_argument("--attempt", type=_attempts, default=1, help="its attempt (default: 1)")
    return made


def _register_setup(commands: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    aimed = commands.add_parser(
        "sms-target",
        parents=[common],
        help="name the AVA already in a test org that an SMS test texts, by its id (reads the "
        "org, writes nothing there)",
    )
    aimed.add_argument("--ava", required=True, help="a short key you give the AVA: appointments")
    aimed.add_argument(
        "--agent-id", required=True, help="the id of the AVA in the org, as `avas` lists it"
    )
    golden = commands.add_parser(
        "sms-golden",
        parents=[common],
        help="check and list the AVA's golden test set for SMS; with --from, keep that file as "
        "the project's own: free, reads only",
    )
    golden.add_argument("--ava", required=True, help="the AVA's key in the project")
    golden.add_argument(
        "--from", dest="from_file", metavar="FILE", help="the test set to check and keep (JSON)"
    )
    enabled = commands.add_parser(
        "sms-enable",
        parents=[common],
        help="turn SMS testing on for an AVA in a test org: without --confirm-apply, a scan that "
        "writes nothing; with it, the Open Messaging integration, the inbound message flow and "
        "its route (writes to the org)",
    )
    enabled.add_argument("--ava", required=True, help="the AVA's key in the project")
    enabled.add_argument(
        "--bot-flow",
        metavar="NAME_OR_ID",
        help="the published bot flow that calls the AVA: read and called, never changed",
    )
    enabled.add_argument(
        "--inbound-flow",
        metavar="NAME_OR_ID",
        help="text through this inbound message flow that is already in the org instead of one "
        "sms-enable creates: used as it is, never changed or deleted",
    )
    enabled.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="NAME=EXPRESSION",
        help="a start value the flow sms-enable creates gives a digital bot flow, as an "
        'Architect expression: first_name="Camille" or language_switched=false; repeat for each',
    )
    enabled.add_argument(
        "--language",
        default=None,
        help="the language of the message flow sms-enable creates (fr-ca, en-us; default en-us)",
    )
    enabled.add_argument(
        "--confirm-apply", action="store_true", help="create the org objects the scan names"
    )
    cleaned = commands.add_parser(
        "sms-cleanup",
        parents=[common],
        help="list, then with --confirm-delete remove, what sms-enable created in the org "
        "(writes to the org)",
    )
    cleaned.add_argument(
        "--ava", help="only this AVA's SMS objects (default: every AVA set up in the org)"
    )
    cleaned.add_argument(
        "--confirm-delete", action="store_true", help="delete what the listing names"
    )


def _register_round(commands: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    opened = commands.add_parser(
        "sms-round",
        parents=[common],
        help="open the next SMS test round of an AVA: its plan and, in played mode, a customer "
        "brief per conversation (reads the org, writes no org object); --scripted sends the "
        "scenarios' own lines instead (sms-play)",
    )
    opened.add_argument("--ava", required=True, help="the AVA's key in the project")
    opened.add_argument(
        "--only", metavar="IDS", help="only these golden scenarios, comma separated"
    )
    opened.add_argument(
        "--attempts",
        type=_attempts,
        default=None,
        help="each scenario this many times, 1 to 5 (default: 1, and 3 for a critical scenario)",
    )
    opened.add_argument(
        "--scripted",
        action="store_true",
        help="send each scenario's caller lines word for word (sms-play), no customer session",
    )
    played = _in_round(
        commands.add_parser(
            "sms-play",
            parents=[common],
            help="send a scripted round's lines word for word, waiting for the AVA's replies "
            "after each, and end each conversation (writes to the org: texts)",
        ),
        one=False,
    )
    played.add_argument("--scenario", help="only this scenario's conversations")
    played.add_argument("--attempt", type=_attempts, help="only this attempt")
    turned = _in_round(
        commands.add_parser(
            "sms-turn",
            parents=[common],
            help="send one customer text of a played round and print what came back as JSON "
            "(writes to the org: the text)",
        ),
        one=True,
    )
    turned.add_argument("--text", required=True, help="the customer's text, at most 320 characters")
    turned.add_argument(
        "--repeat",
        action="store_true",
        help="the text says again what the customer already said (counted as a repeat)",
    )
    closed = _in_round(
        commands.add_parser(
            "sms-close",
            parents=[common],
            help="end a conversation of a played round if it is still open and record why the "
            "customer stopped (writes to the org: the end)",
        ),
        one=True,
    )
    closed.add_argument("--stop", required=True, choices=STOPS, help="why it stopped")
    closed.add_argument("--why", help="one short sentence")


def _register_results(
    commands: argparse._SubParsersAction, common: argparse.ArgumentParser
) -> None:
    _in_round(
        commands.add_parser(
            "sms-read",
            parents=[common],
            help="once every conversation of the round is closed: read each back from the bot "
            "flow's history, run the code checks and write a judge brief per conversation (reads "
            "the org)",
        ),
        one=False,
    )
    verdict = _in_round(
        commands.add_parser(
            "sms-verdict",
            parents=[common],
            help="check a judge's JSON answer on one conversation and keep it as its verdict "
            "(no org)",
        ),
        one=True,
    )
    verdict.add_argument(
        "--from", dest="from_file", required=True, metavar="FILE", help="the judge's answer (JSON)"
    )
    verdict.add_argument("--judged-by", help="who judged it (sonnet, or a person's name)")
    verdict.add_argument(
        "--accept-unverified",
        action="store_true",
        help="keep a fail whose quote is not at its turn, marked unverified (after the same judge "
        "was asked once to fix it)",
    )
    _in_round(
        commands.add_parser(
            "sms-finish",
            parents=[common],
            help="record the round as an SMS test record from its files (no org)",
        ),
        one=False,
    )
    reported = commands.add_parser(
        "sms-report",
        parents=[common],
        help="one SMS test as a single HTML file, each conversation inside it: free, reads the "
        "project and its folder",
    )
    reported.add_argument("--ava", required=True, help="the AVA's key in the project")
    reported.add_argument("--round", metavar="ID", help="the round (R01); default: the latest")
    reported.add_argument("--out", metavar="FILE", help="where to write it (default: sms/reports)")


def register(commands: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    _register_setup(commands, common)
    _register_round(commands, common)
    _register_results(commands, common)


# --- what every SMS command checks first --------------------------------------------------------


def _org(ctx: Context, *, known_ava: bool = True) -> str:
    """The checks every SMS command makes before anything reaches the org: a known AVA and org,
    and not a production org (or the same org as one). Returns the org's key."""
    project = ctx.held()
    ava = getattr(ctx.args, "ava", None)
    if known_ava and ava is not None and ava not in project.avas:
        raise Refused(
            f"no AVA {ava!r} in the project: sms-target --ava {ava} --agent-id <id> names the AVA "
            "to text (`avas` lists the org's AVAs with their ids)"
        )
    org = ctx.org_key()
    sms_state.refuse_production(project, org)
    return org


def _session(ctx: Context, org: str) -> Session:
    """A confirmed connection to the org: its credentials reach exactly the org the project
    names, or the command is refused."""
    try:
        return ctx.session(org)
    except (CredentialsError, WrongOrgError):
        raise
    except ValueError as exc:  # the project names no org id yet
        raise Refused(str(exc)) from exc


def _folder(ctx: Context) -> Path:
    return ctx.folder.resolve()


def _commands(ctx: Context) -> sms_round.Commands:
    """How the round's briefs and next steps name its commands: `uv run th <project> ...`, run
    from this tool's folder."""
    named = ctx.args.project
    if "/" in named or named.endswith(".json"):  # a path: absolute, so it holds from ROOT
        named = str(ctx.path.resolve())
    return sms_round.Commands(project=named, root=ROOT)


def _clock() -> sms_converse.Clock:
    """The clock an SMS command tells and passes time by (the tests give a fake one)."""
    return sms_converse.Clock()


def _only(ctx: Context) -> list[str] | None:
    if ctx.args.only is None:
        return None
    ids = [item.strip() for item in ctx.args.only.split(",") if item.strip()]
    if not ids:
        raise Refused("--only names golden scenario ids, comma separated")
    return ids


def _holding(ctx: Context, org: str, *flags: str) -> str:
    """The command as the project lock names it: its AVA and org, then its mode."""
    words = [ctx.args.command]
    ava = getattr(ctx.args, "ava", None)
    if ava:
        words += ["--ava", shlex.quote(ava)]
    return " ".join([*words, "--org", shlex.quote(org), *flags])


def _merged(ctx: Context, before: Project, after: Project) -> Project:
    """`after` as it goes on disk: when another command wrote the project file while this one
    ran, what this command added (an AVA it named, its records) is added to the file as it
    stands now, so neither loses the other's records."""
    fresh = load(ctx.path)
    if fresh == before:
        return after
    for key, name in after.avas.items():
        if fresh.avas.get(key) != name and before.avas.get(key) != name:
            fresh = fresh.with_ava(key, name)
    for record in after.records[len(before.records) :]:
        fresh, _ = fresh.append(
            ava=record.ava,
            org=record.org,
            stage=record.stage,
            passed=record.status == STATUS_PASS,
            evidence=record.evidence,
            at=record.at,
            actor=record.actor,
            tools=record.tools,
        )
    return fresh


def _written(ctx: Context, before: Project, after: Project) -> int:
    """Write the project with what the command recorded, say which record it is, and return the
    exit code: 1 when that record did not pass."""
    saved = _merged(ctx, before, after)
    ctx.save(saved)
    if len(after.records) == len(before.records):
        return EXIT_OK
    record = saved.records[-1]
    who = record.actor.name if record.actor is not None else "unknown"
    print(f"record {record.seq}: {record.stage} {record.status}, by {who}")
    return EXIT_OK if record.status == STATUS_PASS else EXIT_FAILED


def _writing(
    ctx: Context, org: str, work: Callable[[Project], Project], *flags: str, org_write: bool
) -> int:
    """Run a command that writes the project: under the project lock (one at a time), a
    terminate or a hang-up taken as Ctrl-C, and the project written as it ends."""
    before = ctx.held()
    try:
        with as_interrupts():
            with voice_lock.held(
                ctx.folder / STATE_DIR, _holding(ctx, org, *flags), org_write=org_write
            ):
                try:
                    after = work(before)
                except Stopped as stopped:
                    if stopped.project is not None:
                        ctx.save(_merged(ctx, before, stopped.project))
                    print("\n".join(stopped.report))
                    print(f"stopped: {stopped}", file=sys.stderr)
                    return EXIT_REFUSED
                return _written(ctx, before, after)
    except voice_lock.VoiceBusy as exc:
        raise Refused(str(exc)) from exc


def _refusing(run: Callable[[Context], int]) -> Callable[[Context], int]:
    """A command whose refusals (an SMS refusal, a bad value, an org read that failed before
    anything was recorded) end as the command line's own: exit 2."""

    def wrapped(ctx: Context) -> int:
        try:
            return run(ctx)
        except (Refused, ProjectError, CredentialsError, WrongOrgError):
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            raise Refused(str(exc)) from exc

    wrapped.__name__ = run.__name__
    wrapped.__doc__ = run.__doc__
    return wrapped


# --- the commands -------------------------------------------------------------------------------


@_refusing
def _target(ctx: Context) -> int:
    """sms-target: the AVA already in the org that a key texts, by its id. Reads the org and
    writes nothing there; the record goes in the project file."""
    org = _org(ctx, known_ava=False)
    if not _PLAIN_KEY.fullmatch(ctx.args.ava):
        raise Refused(
            f"--ava {ctx.args.ava!r}: the key is a plain name: letters, digits, '.', '_' and '-', "
            "starting with a letter or a digit"
        )

    def work(project: Project) -> Project:
        session = _session(ctx, org)
        after, lines = sms_only.name(
            project, ctx.args.ava, session, ctx.args.agent_id, at=ctx.now()
        )
        print("\n".join(lines))
        return after

    return _writing(ctx, org, work, org_write=False)


@_refusing
def _golden(ctx: Context) -> int:
    """sms-golden: the AVA's golden test set, checked and listed. With --from, the file is
    checked first and then kept as the project's own (golden/<ava>.json). No org, no money."""
    org = _org(ctx)
    aimed = sms_only.required(ctx.held(), ctx.args.ava, org).evidence
    folder = _folder(ctx)
    given = Path(ctx.args.from_file) if ctx.args.from_file else None
    found = sms_only.golden(folder, ctx.args.ava, list(aimed["tools"]), given)
    held = voice_golden.path(folder, ctx.args.ava)
    if given is not None:
        held.parent.mkdir(exist_ok=True)
        held.write_text(given.read_text(encoding="utf-8"), encoding="utf-8")
    print("\n".join(sms_only.listing(found)))
    print(f"kept as {held}: sms-round plays it" if given else f"read from {held}")
    return EXIT_OK


@_refusing
def _enable(ctx: Context) -> int:
    """sms-enable: without --confirm-apply the scan, which writes nothing (0 when ready, 1 when
    something is missing); with it, the org objects and the SMS setup record."""
    org = _org(ctx)
    flows = {"inbound_flow": ctx.args.inbound_flow, "bot_flow": ctx.args.bot_flow}
    inputs = _inputs(ctx.args.input)
    language = ctx.args.language.lower() if ctx.args.language is not None else None
    if not ctx.args.confirm_apply:
        _shape(None, inputs, language, ctx.args.inbound_flow)
        session = _session(ctx, org)
        ready, lines, facts = sms_scan.scan(ctx.held(), ctx.args.ava, session, **flows)
        print("\n".join(lines))
        _shape((facts.get("botFlow") or {}).get("kind"), inputs, language, ctx.args.inbound_flow)
        return EXIT_OK if ready else EXIT_FAILED

    def work(project: Project) -> Project:
        session = _session(ctx, org)
        after, lines = sms_setup.enable(
            project,
            ctx.args.ava,
            session,
            at=ctx.now(),
            inputs=inputs,
            language=language,
            **flows,
        )
        print("\n".join(lines))
        return after

    return _writing(ctx, org, work, "--confirm-apply", org_write=True)


def _shape(kind: object, inputs: dict, language: str | None, inbound_flow: str | None) -> None:
    """Refused, before anything is written, when --input or --language cannot shape the message
    flow (sms_flows.refused): the scan says so too."""
    why = sms_flows.refused(
        str(kind) if kind else None, inputs, language, inbound_flow=inbound_flow is not None
    )
    if why:
        raise Refused(why)


def _inputs(given: list[str]) -> dict[str, str]:
    """--input NAME=EXPRESSION, each once, by name."""
    held: dict[str, str] = {}
    for item in given:
        name, sep, value = item.partition("=")
        if not sep or not name.strip() or not value.strip():
            raise Refused(f"--input takes NAME=EXPRESSION, not {item!r}")
        held[name.strip()] = value.strip()
    return held


@_refusing
def _round(ctx: Context) -> int:
    """sms-round: the next round, its plan and (played) its customer briefs. Reads the org,
    writes no org object and no record."""
    org = _org(ctx)
    session = _session(ctx, org)
    lines = sms_round.open_round(
        ctx.held(),
        ctx.args.ava,
        session,
        folder=_folder(ctx),
        commands=_commands(ctx),
        only=_only(ctx),
        attempts=ctx.args.attempts,
        scripted=ctx.args.scripted,
    )
    print("\n".join(lines))
    return EXIT_OK


@_refusing
def _play(ctx: Context) -> int:
    """sms-play: a scripted round's lines sent word for word. 1 when a text was not taken."""
    org = _org(ctx)
    session = _session(ctx, org)
    lines, taken = sms_play.play(
        ctx.args.ava,
        session,
        folder=_folder(ctx),
        round_id=ctx.args.round,
        scenario=ctx.args.scenario,
        attempt=ctx.args.attempt,
        clock=_clock(),
    )
    print("\n".join([f"SMS round {ctx.args.round} of {ctx.args.ava}, played:", *lines]))
    return EXIT_OK if taken else EXIT_FAILED


@_refusing
def _turn(ctx: Context) -> int:
    """sms-turn: one customer text, and what came back as one line of JSON. 1 when the org would
    not take the text (nothing was sent)."""
    org = _org(ctx)
    session = _session(ctx, org)
    try:
        shown = sms_play.turn(
            ctx.args.ava,
            session,
            folder=_folder(ctx),
            round_id=ctx.args.round,
            scenario=ctx.args.scenario,
            attempt=ctx.args.attempt,
            text=ctx.args.text,
            clock=_clock(),
            repeat=ctx.args.repeat,
        )
    except sms_play.NotSent as exc:
        print(f"not sent: {exc}", file=sys.stderr)
        return EXIT_FAILED
    print(json.dumps(shown))
    return EXIT_OK


@_refusing
def _close(ctx: Context) -> int:
    """sms-close: the conversation ended if still open, and its stop recorded."""
    org = _org(ctx)
    session = _session(ctx, org)
    lines = sms_play.close(
        ctx.args.ava,
        session,
        folder=_folder(ctx),
        round_id=ctx.args.round,
        scenario=ctx.args.scenario,
        attempt=ctx.args.attempt,
        stop=ctx.args.stop,
        why=ctx.args.why,
        clock=_clock(),
    )
    print("\n".join(lines))
    return EXIT_OK


@_refusing
def _read(ctx: Context) -> int:
    """sms-read: the round read back, checked, and a judge brief per conversation."""
    org = _org(ctx)
    session = _session(ctx, org)
    clock = _clock()
    lines = sms_read.read(
        ctx.held(),
        ctx.args.ava,
        session,
        folder=_folder(ctx),
        round_id=ctx.args.round,
        commands=_commands(ctx),
        now=clock.now,
        sleep=clock.sleep,
    )
    print("\n".join(lines))
    return EXIT_OK


@_refusing
def _verdict(ctx: Context) -> int:
    """sms-verdict: a judge's answer checked and kept. No org."""
    org = _org(ctx)
    lines = sms_verdict.take(
        ctx.args.ava,
        org,
        folder=_folder(ctx),
        round_id=ctx.args.round,
        scenario=ctx.args.scenario,
        attempt=ctx.args.attempt,
        answer_file=Path(ctx.args.from_file),
        judged_by=ctx.args.judged_by,
        accept_unverified=ctx.args.accept_unverified,
    )
    print("\n".join(lines))
    return EXIT_OK


def _no_org(tool: str, args: dict) -> dict:
    """The invoke of a session that reaches no org: any call is a fault of the tool's own."""
    raise RuntimeError(f"sms-finish reaches no org, and called {tool}")


@_refusing
def _finish(ctx: Context) -> int:
    """sms-finish: the round's SMS test record. No org: the record names who ran it."""
    org = _org(ctx)
    held = ctx.held().orgs[org]
    session = Session(
        invoke=_no_org,
        org=org,
        org_id=held.org_id,
        org_name=held.name,
        region="",
        actor=actor(),
        tools=tool_versions(),
        state_dir=ctx.folder / STATE_DIR,
    )

    def work(project: Project) -> Project:
        after, lines = sms_finish.finish(
            project,
            ctx.args.ava,
            session,
            folder=_folder(ctx),
            round_id=ctx.args.round,
            commands=_commands(ctx),
            at=ctx.now(),
        )
        print("\n".join(lines))
        return after

    return _writing(ctx, org, work, org_write=False)


@_refusing
def _report(ctx: Context) -> int:
    """sms-report: one SMS test as a single HTML file. Reads the project and its folder; no
    org."""
    org = _org(ctx)
    project = ctx.held()
    aimed = sms_only.target(project, ctx.args.ava, org)
    name = aimed.evidence["agentName"] if aimed else project.avas.get(ctx.args.ava, ctx.args.ava)
    setups = sms_state.set_up(project, org).get(ctx.args.ava) or []
    org_name = next(
        (s.evidence.get("orgName") for s in reversed(setups) if s.evidence.get("orgName")),
        None,
    )
    _, lines = sms_report.write(
        project,
        ctx.args.ava,
        org,
        folder=_folder(ctx),
        ava_name=name,
        org_name=org_name or project.orgs[org].name or org,
        out=Path(ctx.args.out) if ctx.args.out else None,
        round_id=ctx.args.round,
    )
    print("\n".join(lines))
    return EXIT_OK


@_refusing
def _cleanup(ctx: Context) -> int:
    """sms-cleanup: without --confirm-delete, what it would end, delete and keep (always 0); with
    it, what sms-enable created, deleted by the id the project's records hold, and a record."""
    org = _org(ctx)
    if not ctx.args.confirm_delete:
        session = _session(ctx, org)
        print("\n".join(sms_teardown.listing(ctx.held(), session, ava=ctx.args.ava)))
        return EXIT_OK

    def work(project: Project) -> Project:
        session = _session(ctx, org)
        after, lines = sms_teardown.cleanup(project, session, at=ctx.now(), ava=ctx.args.ava)
        print("\n".join(lines))
        return after

    return _writing(ctx, org, work, "--confirm-delete", org_write=True)


COMMANDS: dict[str, Callable[[Context], int]] = {
    "sms-target": _target,
    "sms-golden": _golden,
    "sms-enable": _enable,
    "sms-round": _round,
    "sms-play": _play,
    "sms-turn": _turn,
    "sms-close": _close,
    "sms-read": _read,
    "sms-verdict": _verdict,
    "sms-finish": _finish,
    "sms-report": _report,
    "sms-cleanup": _cleanup,
}
