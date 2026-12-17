"""Voice testing: phone an AVA that is already in a test org, and judge the calls.

A voice test places real calls and costs money: OpenAI bills your own key for every call and its
judging, and each call runs the AVA's tools for real. So nothing here starts by itself, a test is
refused without a cap in dollars you type, and it runs in a test org only. The commands, in the
order you run them:

    voice-target    name the AVA to call, by its id (reads the org, writes nothing there)
    voice-golden    check and keep your golden test set (free, no org)
    voice-reuse     what voice-enable would reuse in the org and what it would make (writes nothing)
    voice-enable    the scan (writes nothing); with --confirm-apply, the test line in the org
                    (--inbound-flow: through an inbound flow of the org, used as it is)
    voice-estimate  what a test would play and cost (free, no org)
    voice-test      the calls and their judging, under --max-usd
    voice-judge     judge the calls a round left unjudged, under --max-usd (no call placed)
    voice-report    one test as a single HTML file, each call's recording inside it
    voice-calibrate judge the calibration set's recorded calls again, under --max-usd, and
                    compare with their right answers (no call placed, nothing written to the org)
    voice-cleanup   the listing (deletes nothing); with --confirm-delete, removes the test line
                    (--line-only: the line alone, the trunk, number and schema kept for the next)

Only --confirm-apply and --confirm-delete change the org's configuration, and a test's calls
leave their conversations and scores there. The AVA itself is never changed.

Exit codes: 0 done (or a test that passed), 1 a recorded result that did not pass, 2 refused or
stopped (a refusal wrote nothing; a command stopped after it reached the org recorded what it
did first).
"""

from __future__ import annotations

import argparse
import shlex
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path

from testing_harness import (
    days,
    voice_calibrate,
    voice_cli,
    voice_golden,
    voice_inputs,
    voice_judge,
    voice_language,
    voice_lock,
    voice_only,
    voice_plan,
    voice_progress,
    voice_report,
    voice_reuse,
    voice_setup,
    voice_speech,
    voice_state,
    voice_test,
)
from testing_harness.cli import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, Context, Refused
from testing_harness.project import STATE_DIR, STATUS_PASS, Project, ProjectError, load
from testing_harness.session import CredentialsError, Session, WrongOrgError
from testing_harness.voice_stops import Stopped, as_interrupts

# The repo this file runs from (src/testing_harness/cli_voice.py): the bundled voice CLI and your
# openai.env are at its root.
ROOT = Path(__file__).resolve().parents[2]


# --- the command line ---------------------------------------------------------------------------


def _attempts(text: str) -> int:
    """--attempts of a voice test: a whole number from 1 to 5 (argparse refuses anything else,
    exit 2, before anything runs)."""
    try:
        count = int(text)
    except ValueError:
        count = 0
    if not 1 <= count <= voice_plan.MAX_ATTEMPTS:
        raise argparse.ArgumentTypeError(f"--attempts is a whole number from 1 to 5, got {text!r}")
    return count


def _line_options(parser: argparse.ArgumentParser) -> None:
    """The options that say which test line voice-enable sets up, shared with voice-reuse."""
    parser.add_argument("--ava", required=True, help="the AVA's key in the project")
    parser.add_argument("--site", help="the org's site that takes the test calls, by name")
    parser.add_argument(
        "--inbound-flow",
        metavar="NAME_OR_ID",
        help="run the test calls through this inbound call flow that is already in the org, "
        "instead of a template test line: it is used as it is, never changed or deleted",
    )
    parser.add_argument(
        "--bot-flow",
        metavar="NAME_OR_ID",
        help="with --inbound-flow: the bot flow that carries the AVA's turns (default: the one "
        "flow of the AVA's Monitor target)",
    )
    parser.add_argument(
        "--input",
        action="append",
        metavar="NAME=VALUE",
        help="a start value the template test line passes the AVA, as a production flow would "
        "(lead_id=1234); once per value, each checked against the AVA's own inputs",
    )
    parser.add_argument(
        "--greeting",
        metavar="TEXT",
        help="what your production flow plays before the AVA (a greeting, an introduction, a "
        "recording notice): the template test line plays it too",
    )
    parser.add_argument(
        "--tts-engine",
        metavar="NAME",
        help="with --tts-voice: the text-to-speech engine your production flow names for the "
        "line's language (as its Architect settings show it, e.g. ElevenLabs V4 TTS)",
    )
    parser.add_argument(
        "--tts-voice", metavar="NAME", help="with --tts-engine: the voice your production flow uses"
    )
    parser.add_argument(
        "--stt-engine",
        metavar="NAME",
        help="the speech recognition engine your production bot flow names (e.g. Deepgram Flux)",
    )
    parser.add_argument(
        "--barge-in",
        choices=("on", "off"),
        help="whether callers can talk over the AVA, as your production bot flow sets it (the "
        "template's default is on)",
    )


def register(commands: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    aimed = commands.add_parser(
        "voice-target",
        parents=[common],
        help="name the AVA already in a test org that a voice test calls, by its id (reads the "
        "org, writes nothing there)",
    )
    aimed.add_argument("--ava", required=True, help="a short key you give the AVA: appointments")
    aimed.add_argument(
        "--agent-id", required=True, help="the id of the AVA in the org, as `avas` lists it"
    )
    aimed.add_argument(
        "--language",
        metavar="TAG",
        help="the language callers speak to it, with its region (fr-CA, ja-JP): the test line, "
        "the caller and the judge use it. The one named before when left out, else en-US",
    )
    aimed.add_argument(
        "--direction",
        choices=("inbound", "outbound"),
        help="outbound when the AVA places the calls: the person called answers first. The one "
        "named before when left out, else inbound",
    )
    golden = commands.add_parser(
        "voice-golden",
        parents=[common],
        help="check and list the AVA's golden test set; with --from, keep that file as the "
        "project's own: free, reads only",
    )
    golden.add_argument("--ava", required=True, help="the AVA's key in the project")
    golden.add_argument(
        "--from", dest="from_file", metavar="FILE", help="the test set to check and keep (JSON)"
    )
    enabled = commands.add_parser(
        "voice-enable",
        parents=[common],
        help="turn voice testing on for an AVA in a test org: without --confirm-apply, a scan "
        "that writes nothing; with it, the test line (writes to the org). Voice tests cost money.",
    )
    _line_options(enabled)
    enabled.add_argument(
        "--confirm-apply", action="store_true", help="create the org objects the scan names"
    )
    reused = commands.add_parser(
        "voice-reuse",
        parents=[common],
        help="what voice-enable would reuse in the org and what it would make, object by object: "
        "reads the org, writes nothing",
    )
    _line_options(reused)
    estimated = commands.add_parser(
        "voice-estimate",
        parents=[common],
        help="what a voice test would play and cost: free, reads only",
    )
    tested = commands.add_parser(
        "voice-test",
        parents=[common],
        help="a voice test of the AVA under a dollar cap: places calls in the test org and "
        "spends your OpenAI credit",
    )
    for voice in (estimated, tested):
        voice.add_argument("--ava", required=True, help="the AVA's key in the project")
        voice.add_argument(
            "--only",
            metavar="IDS",
            help="only these voice scenarios (UAT-01) or test set scenarios, comma separated",
        )
        voice.add_argument(
            "--also",
            metavar="IDS",
            help="add these optional extras (UAT-903), comma separated: each is one more call per "
            "attempt (voice-estimate lists them)",
        )
        voice.add_argument(
            "--attempts",
            type=_attempts,
            default=None,
            help="each scenario this many times, 1 to 5 (default: once, and a critical scenario "
            "three times)",
        )
    # Not required=True, and read as typed: voice-test refuses without it, or in another form than
    # a plain decimal amount, and says why (voice_test.cap_from). It has no default.
    tested.add_argument(
        "--max-usd",
        metavar="USD",
        help="the most you agree to spend on this run, in USD (voice-estimate prints the estimate)",
    )
    tested.add_argument(
        "--fit-to-cap",
        action="store_true",
        help="when the plan's worst case is over the cap, play the whole scenarios that fit, the "
        "critical ones kept first (without it, such a run stops before any call and says so)",
    )
    judged = commands.add_parser(
        "voice-judge",
        parents=[common],
        help="judge the calls a voice test left unjudged in one round, under a dollar cap: places "
        "no call, spends your OpenAI credit on judging and saves the scores on the calls' "
        "conversations in the test org",
    )
    judged.add_argument("--ava", required=True, help="the AVA's key in the project")
    judged.add_argument(
        "--round", required=True, metavar="ID", help="the round, as its record names it (R01)"
    )
    # Not required=True, as voice-test's: without it the refusal names the calls left and the most
    # judging them can cost (voice_judge.cap_from).
    judged.add_argument(
        "--max-usd", metavar="USD", help="the most you agree to spend judging, in USD"
    )
    calibrated = commands.add_parser(
        "voice-calibrate",
        parents=[common],
        help="judge the recorded calls of calibration/<ava>.json again and compare with their "
        "right answers: costs judging only, no call placed, nothing written to the org",
    )
    calibrated.add_argument("--ava", required=True, help="the AVA's key in the project")
    calibrated.add_argument(
        "--max-usd", metavar="USD", help="the most you agree to spend judging, in USD"
    )
    reported = commands.add_parser(
        "voice-report",
        parents=[common],
        help="one voice test as a single HTML file with each call's recording inside it: free, "
        "reads the project and its recordings",
    )
    reported.add_argument("--ava", required=True, help="the AVA's key in the project")
    reported.add_argument("--round", metavar="ID", help="the round (R01); default: the latest")
    reported.add_argument(
        "--out", metavar="FILE", help="where to write it (default: voice/reports)"
    )
    cleaned = commands.add_parser(
        "voice-cleanup",
        parents=[common],
        help="list, then with --confirm-delete remove, what voice-enable created in the org "
        "(writes to the org)",
    )
    cleaned.add_argument(
        "--ava", help="only this AVA's voice objects (default: every AVA set up in the org)"
    )
    cleaned.add_argument(
        "--line-only",
        action="store_true",
        help="remove only the test line (its call route and the flows voice-enable made); keep "
        "the trunk, the number and the conversation schema for the AVA's next line",
    )
    cleaned.add_argument(
        "--confirm-delete", action="store_true", help="delete what the listing names"
    )


# --- what every voice command checks first ------------------------------------------------------


def _workspace(ctx: Context) -> Path:
    """The project's voice folder: projects/<ID>/voice."""
    return ctx.folder.resolve() / voice_cli.WORKSPACE


def _today() -> date:
    return date.fromisoformat(days.local_today())


def _org(ctx: Context, *, known_ava: bool = True) -> str:
    """The checks every voice command makes before anything reaches the org: a known AVA and
    org, and not a production org (or the same org as one). Returns the org's key."""
    project = ctx.held()
    ava = getattr(ctx.args, "ava", None)
    if known_ava and ava is not None and ava not in project.avas:
        raise Refused(
            f"no AVA {ava!r} in the project: voice-target --ava {ava} --agent-id <id> names the "
            "AVA to call (`avas` lists the org's AVAs with their ids)"
        )
    org = ctx.org_key()
    voice_state.refuse_production(project, org)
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


def _runner(ctx: Context, session: Session) -> voice_cli.VoiceRunner:
    """The bundled voice CLI for the project's org, its workspace the project's voice folder."""
    return voice_cli.VoiceCli(root=ROOT, workspace=_workspace(ctx), org_id=session.org_id)


def _runner_at(session: Session, workspace: Path) -> voice_cli.VoiceRunner:
    """The bundled voice CLI for the project's org with another workspace (voice-reuse's
    scratch copy)."""
    return voice_cli.VoiceCli(root=ROOT, workspace=workspace, org_id=session.org_id)


def _ids(text: str | None, empty: str) -> list[str] | None:
    """A comma separated option as a list of ids, blanks dropped."""
    if text is None:
        return None
    ids = [item.strip() for item in text.split(",") if item.strip()]
    if not ids:
        raise Refused(empty)
    return ids


def _only(ctx: Context) -> list[str] | None:
    return _ids(ctx.args.only, "--only names voice or test set scenario ids, comma separated")


def _also(ctx: Context) -> list[str] | None:
    return _ids(ctx.args.also, "--also names optional extra ids (UAT-903), comma separated")


def _teller() -> voice_progress.Teller:
    """What a voice test says while it runs (voice_progress): each step and count as it happens,
    stamped with the time since the run began, on stderr, so stdout keeps only the result."""
    return voice_progress.Teller(lambda line: print(line, file=sys.stderr, flush=True))


# --- running one --------------------------------------------------------------------------------


def _holding(ctx: Context, org: str, *flags: str) -> str:
    """The command as the voice lock names it: its AVA and org, then its mode."""
    words = [ctx.args.command]
    ava = getattr(ctx.args, "ava", None)
    if ava:
        words += ["--ava", shlex.quote(ava)]
    return " ".join([*words, "--org", shlex.quote(org), *flags])


def _merged(ctx: Context, before: Project, after: Project) -> Project:
    """`after` as it goes on disk: when another command wrote the project file while this one
    ran (a voice test takes minutes), what this command added (an AVA it named, its records) is
    added to the file as it stands now, so neither loses the other's records."""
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


def _stopped(ctx: Context, before: Project, stopped: Stopped) -> int:
    """A command that stopped after it wrote to the org: its record written first (none when it
    could not be made), then its report, then why it stopped; exit 2."""
    if stopped.project is not None:
        ctx.save(_merged(ctx, before, stopped.project))
    print("\n".join(stopped.report))
    print(f"stopped: {stopped}", file=sys.stderr)
    return EXIT_REFUSED


def _writing(
    ctx: Context, org: str, work: Callable[[Project], Project], *flags: str, org_write: bool
) -> int:
    """Run a command that writes: under the voice lock (one at a time on a project), a terminate
    or a hang-up taken as Ctrl-C so what records an interrupt records those too, and the project
    written as it ends."""
    before = ctx.held()
    try:
        with as_interrupts():
            with voice_lock.held(
                ctx.folder / STATE_DIR, _holding(ctx, org, *flags), org_write=org_write
            ):
                try:
                    after = work(before)
                except Stopped as stopped:
                    return _stopped(ctx, before, stopped)
                return _written(ctx, before, after)
    except voice_lock.VoiceBusy as exc:
        raise Refused(str(exc)) from exc


def _refusing(run: Callable[[Context], int]) -> Callable[[Context], int]:
    """A command whose refusals (a voice refusal, a bad value, a bundled command or an org read
    that failed before anything was recorded) end as the command line's own: exit 2."""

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
    """voice-target: the AVA already in the org that a key calls, by its id, as you name it.
    Reads the org and writes nothing there; the record goes in the project file."""
    org = _org(ctx, known_ava=False)

    def work(project: Project) -> Project:
        session = _session(ctx, org)
        after, lines = voice_only.name(
            project,
            ctx.args.ava,
            session,
            ctx.args.agent_id,
            at=ctx.now(),
            language=ctx.args.language,
            direction=ctx.args.direction,
        )
        print("\n".join(lines))
        return after

    return _writing(ctx, org, work, org_write=False)


@_refusing
def _golden(ctx: Context) -> int:
    """voice-golden: the AVA's golden test set, checked and listed. With --from, the file is
    checked first and then kept as the project's own (golden/<ava>.json). No org, no money, and
    the project file is not written."""
    org = _org(ctx)
    project = ctx.held()
    aimed = voice_only.required(project, ctx.args.ava, org).evidence
    held = voice_golden.path(ctx.folder.resolve(), ctx.args.ava)
    given = Path(ctx.args.from_file) if ctx.args.from_file else None
    golden = voice_golden.load(given or held)
    listed = voice_golden.listing(golden, aimed["tools"])  # refuses a tool the AVA lacks
    spoken = voice_language.name(voice_language.held(aimed))
    said = [f"  the caller speaks {spoken}: every caller line is in it"]
    if voice_only.is_outbound(aimed):
        said.append(
            "  the AVA places these calls: the person called answers with each scenario's first "
            'caller line, such as "Hello?"'
        )
        # the person answers a call from the company: it does not phone it
        listed = [
            line.replace("  the caller phones: ", "  the call comes from: ", 1) for line in listed
        ]
    listed = [*listed[:1], *said, *listed[1:]]
    if given is not None:
        held.parent.mkdir(exist_ok=True)
        held.write_text(given.read_text(encoding="utf-8"), encoding="utf-8")
    print("\n".join(listed))
    print(f"kept as {held}: voice-estimate plays it" if given else f"read from {held}")
    return EXIT_OK


@_refusing
def _enable(ctx: Context) -> int:
    """voice-enable: without --confirm-apply the scan, which writes nothing (0 when ready, 1
    when something is missing); with it, the test line in the org and its Voice setup record.
    With --inbound-flow the line runs through that inbound call flow of the org, used as it is:
    only the number and its call route are made (and the shared trunk and schema, when new)."""
    org = _org(ctx)
    line = _line(ctx, org)
    if not ctx.args.confirm_apply:
        session = _session(ctx, org)
        ready, lines, _ = voice_setup.scan(
            ctx.held(),
            ctx.args.ava,
            session,
            _runner(ctx, session),
            root=ROOT,
            site=ctx.args.site,
            **line,
        )
        print("\n".join([*lines, voice_test.BYOC_MINUTES]))
        return EXIT_OK if ready else EXIT_FAILED

    def work(project: Project) -> Project:
        session = _session(ctx, org)
        after, lines = voice_setup.enable(
            project,
            ctx.args.ava,
            session,
            _runner(ctx, session),
            root=ROOT,
            workspace=_workspace(ctx),
            site=ctx.args.site,
            at=ctx.now(),
            **line,
        )
        print("\n".join(lines))
        return after

    return _writing(ctx, org, work, "--confirm-apply", org_write=True)


@_refusing
def _reuse(ctx: Context) -> int:
    """voice-reuse: what voice-enable --confirm-apply would reuse in the org and what it would
    make, from its own dry run on a scratch copy of the workspace: 0 when it would go ahead, 1
    when something is missing or it would stop. Writes nothing, to the org or the project."""
    org = _org(ctx)
    line = _line(ctx, org)
    session = _session(ctx, org)
    ready, lines = voice_reuse.plan(
        ctx.held(),
        ctx.args.ava,
        session,
        lambda workspace: _runner_at(session, workspace),
        root=ROOT,
        workspace=_workspace(ctx),
        site=ctx.args.site,
        **line,
    )
    print("\n".join(lines))
    return EXIT_OK if ready else EXIT_FAILED


def _line(ctx: Context, org: str) -> dict[str, object]:
    """voice-enable's line options, checked before anything reaches the org: --bot-flow only
    with --inbound-flow, neither empty, --input only on a template line and each a NAME=VALUE,
    and a key set up on one kind of line is not moved to the other (voice_only.refuse_switch:
    voice-cleanup first)."""
    inbound, bot = ctx.args.inbound_flow, ctx.args.bot_flow
    inputs = voice_inputs.parsed(ctx.args.input)
    if inbound is not None and inputs:
        raise Refused(
            "--input sets the AVA's start values on a template test line: through "
            "--inbound-flow, your flow passes its own. Leave --input out"
        )
    if inbound is None and bot is not None:
        raise Refused(
            "--bot-flow names the bot flow of an existing inbound flow: pass it with "
            '--inbound-flow "<name or id>", or leave it out for a template test line'
        )
    for flag, value in (("--inbound-flow", inbound), ("--bot-flow", bot)):
        if value is not None and not value.strip():
            raise Refused(f"{flag} is empty: give a flow's name or its id")
    speech = voice_speech.parsed(
        ctx.args.greeting,
        ctx.args.tts_engine,
        ctx.args.tts_voice,
        ctx.args.stt_engine,
        ctx.args.barge_in,
    )
    if inbound is not None and speech:
        raise Refused(
            "--greeting, --tts-engine, --tts-voice, --stt-engine and --barge-in set how a template "
            "test line "
            "speaks: "
            "through --inbound-flow, your flow's own apply. Leave them out"
        )
    voice_only.refuse_switch(ctx.held(), ctx.args.ava, org, existing=inbound is not None)
    return {"inbound_flow": inbound, "bot_flow": bot, "inputs": inputs, "speech": speech}


@_refusing
def _estimate(ctx: Context) -> int:
    """voice-estimate: what a voice test would play and cost. Free and read-only: no session, no
    org credentials, no lock; it reads the project file and its voice folder."""
    org = _org(ctx)
    lines = voice_test.estimate_lines(
        ctx.held(),
        ctx.args.ava,
        org,
        workspace=_workspace(ctx),
        only=_only(ctx),
        attempts=ctx.args.attempts,
        today=_today(),
        also=_also(ctx),
    )
    print("\n".join(lines))
    return EXIT_OK


@_refusing
def _test(ctx: Context) -> int:
    """voice-test: the calls, the judging and the Voice test record, under the dollar cap. The
    cap is checked before anything reaches the org, and the AVA is read once more before any
    call: one that changed since it was named refuses the run."""
    org = _org(ctx)
    max_usd = voice_test.cap_from(ctx.args.max_usd)
    only, also = _only(ctx), _also(ctx)

    def work(project: Project) -> Project:
        session = _session(ctx, org)
        voice_only.check_current(project, ctx.args.ava, session)
        after, lines = voice_test.run(
            project,
            ctx.args.ava,
            session,
            _runner(ctx, session),
            root=ROOT,
            workspace=_workspace(ctx),
            max_usd=max_usd,
            only=only,
            attempts=ctx.args.attempts,
            at=ctx.now(),
            today=_today(),
            teller=_teller(),
            also=also,
            fit_to_cap=ctx.args.fit_to_cap,
        )
        print("\n".join(lines))
        return after

    return _writing(ctx, org, work, org_write=True)


@_refusing
def _judge(ctx: Context) -> int:
    """voice-judge: the calls a voice test left unjudged in one round, judged under the dollar
    cap, and a Voice test record of the round; no call is placed. The round and the cap are
    checked before anything reaches the org; without a cap it is refused, naming the calls left
    and the most judging them can cost."""
    org = _org(ctx)
    workspace, today = _workspace(ctx), _today()
    max_usd = voice_judge.cap_from(
        ctx.held(),
        ctx.args.ava,
        org,
        workspace=workspace,
        round_id=ctx.args.round,
        typed=ctx.args.max_usd,
        today=today,
    )

    def work(project: Project) -> Project:
        session = _session(ctx, org)
        after, lines = voice_judge.run(
            project,
            ctx.args.ava,
            session,
            _runner(ctx, session),
            root=ROOT,
            workspace=workspace,
            round_id=ctx.args.round,
            max_usd=max_usd,
            at=ctx.now(),
            today=today,
            teller=_teller(),
        )
        print("\n".join(lines))
        return after

    return _writing(ctx, org, work, "--round", shlex.quote(ctx.args.round), org_write=True)


@_refusing
def _calibrate(ctx: Context) -> int:
    """voice-calibrate: the calibration set judged again under the dollar cap and compared with
    its right answers (voice_calibrate). Places no call and writes nothing to the org or to the
    project's records; reads each named call's record in Genesys."""
    org = _org(ctx)
    max_usd = voice_test.cap_from(ctx.args.max_usd)
    workspace, today = _workspace(ctx), _today()

    def work(project: Project) -> Project:
        session = _session(ctx, org)
        stamp = ctx.now().replace(":", "").replace("-", "")[:15]
        lines = voice_calibrate.run(
            project,
            ctx.args.ava,
            session,
            _runner(ctx, session),
            root=ROOT,
            workspace=workspace,
            max_usd=max_usd,
            stamp=stamp,
            today=today,
            teller=_teller(),
        )
        print("\n".join(lines))
        return project

    return _writing(ctx, org, work, org_write=False)


@_refusing
def _report(ctx: Context) -> int:
    """voice-report: one voice test as a single HTML file, each call's recording inside it. Reads
    the project and its recordings folder; no org, no money."""
    org = _org(ctx)
    project = ctx.held()
    name, org_name = voice_report.names(project, ctx.args.ava, org, _workspace(ctx))
    _, lines = voice_report.write(
        project,
        ctx.args.ava,
        org,
        project_dir=ctx.folder.resolve(),
        ava_name=name or ctx.args.ava,
        org_name=org_name,
        out=Path(ctx.args.out) if ctx.args.out else None,
        round_id=ctx.args.round,
    )
    print("\n".join(lines))
    return EXIT_OK


@_refusing
def _cleanup(ctx: Context) -> int:
    """voice-cleanup: without --confirm-delete, what it would delete and keep (always 0); with
    it, what voice-enable created, deleted by the id the project's records hold, and a record."""
    org = _org(ctx)
    if not ctx.args.confirm_delete:
        session = _session(ctx, org)
        lines = voice_setup.remaining(
            ctx.held(),
            session,
            _runner(ctx, session),
            workspace=_workspace(ctx),
            ava=ctx.args.ava,
            line_only=ctx.args.line_only,
        )
        print("\n".join(lines))
        return EXIT_OK

    def work(project: Project) -> Project:
        session = _session(ctx, org)
        after, lines = voice_setup.cleanup(
            project,
            session,
            _runner(ctx, session),
            workspace=_workspace(ctx),
            at=ctx.now(),
            ava=ctx.args.ava,
            line_only=ctx.args.line_only,
        )
        print("\n".join(lines))
        return after

    flags = ("--line-only", "--confirm-delete") if ctx.args.line_only else ("--confirm-delete",)
    return _writing(ctx, org, work, *flags, org_write=True)


COMMANDS: dict[str, Callable[[Context], int]] = {
    "voice-target": _target,
    "voice-golden": _golden,
    "voice-reuse": _reuse,
    "voice-enable": _enable,
    "voice-estimate": _estimate,
    "voice-test": _test,
    "voice-judge": _judge,
    "voice-calibrate": _calibrate,
    "voice-report": _report,
    "voice-cleanup": _cleanup,
}
