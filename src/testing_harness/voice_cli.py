"""Runs one command of the bundled voice CLI (vendor/voice-uat, Node code by Daniel Ondiviela
Abadia) and returns its JSON answer. Two secrets have to reach it, and neither may stay anywhere
in the repo:

- **The org's credentials.** The bundled code reads them only from an "mcp.json" entry. The
  session puts them in this process's environment (session.load_credentials); each command gets
  them in an owner-only file in a fresh temp folder outside the repo and the project's voice
  folder, removed when the command ends (an error if it cannot be), and pinned to the project's
  org (`--expect-org`). A folder a killed run left behind is swept by a later one.
- **Your OpenAI key.** It lives in openai.env at the repo root (git-ignored, owner-only, an
  `API Key: ...` line) and reaches only the commands that call OpenAI, in the child's environment.

The child inherits only an allowlisted environment (no org, key or token variable), leads its own
process group so a timeout stops everything it started, and cannot be given an argument that would
move the pin. Whatever it prints is scrubbed of both secrets before it is parsed, returned or put in
an error. Nothing here prints or logs.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Protocol

OPENAI_ENV = "openai.env"  # at the repo root
KEY_LABEL = "API Key"
WORKSPACE = "voice"  # a project's voice folder: projects/<ID>/voice
ENTRY = "testing-harness"  # the entry name in the temp mcp.json
MAIN = "aux-ava-voice-tests"
MIN_NODE = 22
HELPERS = ("gc-telephony", "gc-call-routing", "gc-conversation-schemas", "gc-architect")
# The main CLI's commands that read the OpenAI key, from voice-uat.js: those whose handler calls
# openAiClientFrom or describeOpenAiConfig (doctor, vendors, smoke-check, run-round, round-judge),
# and round-close, which runs round-judge as a child with the same flags and environment
# (lib/pipeline.js, FORWARDED_OPTIONS). `voices` prints a fixed list and reads no key.
OPENAI_COMMANDS = frozenset("doctor vendors smoke-check run-round round-judge round-close".split())
# These two report the key's state, so they run without a usable one; smoke-check calls OpenAI
# only with --live. The rest refuse without a key.
_OPENAI_REPORTS = frozenset({"doctor", "vendors"})
GENESYS_VARS = ("GENESYS_CLIENT_ID", "GENESYS_CLIENT_SECRET", "AVA_HABITAT")
# All the child inherits from this process (plus any LC_* locale variable).
_INHERITED = frozenset(
    ("PATH", "HOME", "LANG", "TMPDIR", "TERM", "SSL_CERT_FILE", "SSL_CERT_DIR")
    + ("NODE_EXTRA_CA_CERTS", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY")
    + ("http_proxy", "https_proxy", "no_proxy")
)
# Options this module sets on every command, or that would point it at other credentials. The
# helpers refuse an option given twice; the main CLI keeps the last one.
_RESERVED = frozenset(
    ("--mcp-server", "--mcp-config", "--expect-org", "--credentials", "--workspace")
    + ("--openai-credentials", "--openai-config", "--base-url")
)
# The shape openai-config.js (openAiKeyKind) calls a project or service account key.
_PROJECT_KEY = re.compile(r"sk-(?:proj|svcacct)-[A-Za-z0-9_-]{20,}")
_KEY_SHAPED = re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{17,}")  # 20 characters or more
# An Authorization value: to the end of its JSON string when quoted, else to the end of the line.
_AUTHORIZATION = re.compile(
    r"""(?i)(authorization["']?\s*[:=]\s*)("(?:\\.|[^"\\\r\n])*"|[^\r\n]*)"""
)
_BEARER = re.compile(r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/=-]+")
_MIN_SECRET = 8  # a shorter value would mangle ordinary output
_NODE_VERSION = re.compile(r"v(\d+)\.\d+\.\d+(?:-[0-9A-Za-z.]+)?")  # a release, rc or nightly
# The runner prints DONE in a finally, whatever stopped the round: only this reason means every
# planned call was dialled (lib/round-runner.js).
_ROUND_COMPLETE = re.compile(r"DONE\b.*\breason=all_slots_done(?:\s|$)")
_OBJECT_LINE = re.compile(r"\n(?=\{)")
_DECODER = json.JSONDecoder()
_TAIL = 400
MAX_KEY_FILE = 4096
_PREFIX = "th-voice-"
_STALE_SECONDS = 2 * 60 * 60  # a younger folder may belong to a command still running
_TERM_GRACE_SECONDS = 10
_NODE_URL = "https://nodejs.org"
_KEYS_URL = "https://platform.openai.com/api-keys"

_FIX_MISSING = (
    f"create {OPENAI_ENV} at the repo root holding one line `{KEY_LABEL}: sk-proj-...` (a project "
    f"key from {_KEYS_URL}), then run `chmod 600 {OPENAI_ENV}`"
)
_FIX_LINK = (
    f"{OPENAI_ENV} is a link, and a link is not followed: replace it with a regular file holding "
    f"the `{KEY_LABEL}:` line, then run `chmod 600 {OPENAI_ENV}`"
)
_FIX_MODE = f"{OPENAI_ENV} can be read by other users: run `chmod 600 {OPENAI_ENV}`"
_FIX_OWNER = (
    f"{OPENAI_ENV} belongs to another user: create it again as yourself, then run "
    f"`chmod 600 {OPENAI_ENV}`"
)
_FIX_LINE = (
    f"{OPENAI_ENV} has no `{KEY_LABEL}:` line: add one holding your OpenAI project key "
    "(`OPENAI_API_KEY=sk-proj-...` works too)"
)
_FIX_SIZE = (
    f"{OPENAI_ENV} is too large to be a key file (over {MAX_KEY_FILE} bytes): keep only the "
    f"`{KEY_LABEL}:` line in it"
)
_FIX_KIND = (
    f"the key in {OPENAI_ENV} is not an OpenAI project key (sk-proj- or sk-svcacct-), and the "
    f"voice CLI refuses admin keys: create a project key at {_KEYS_URL} and put it on the "
    f"`{KEY_LABEL}:` line"
)


class VoiceRefused(ValueError):
    """Something voice testing needs is missing; the message says what and how to fix it."""


class VoiceCliError(RuntimeError):
    """A bundled command did not answer with JSON. Carries `.skill`, `.command`; its message is
    scrubbed of both secrets."""

    def __init__(self, skill: str, command: str, message: str) -> None:
        super().__init__(message)
        self.skill = skill
        self.command = command


def bundle(root: Path) -> Path:
    """<root>/vendor/voice-uat; VoiceRefused when the main CLI is not there."""
    folder = root / "vendor" / "voice-uat"
    if not (folder / MAIN / "scripts" / "voice-uat.js").is_file():
        raise VoiceRefused(
            f"The bundled voice CLI is missing: no {MAIN}/scripts/voice-uat.js under {folder}. "
            "Restore vendor/voice-uat from git, or download this tool again."
        )
    return folder


def node(runner=subprocess.run) -> str:
    """The node binary's path (shutil.which). VoiceRefused when missing, or when `node --version`
    is below MIN_NODE: the message names the version found, the one needed and https://nodejs.org."""
    path = shutil.which("node")
    if path is None:
        raise VoiceRefused(
            f"Voice testing needs Node.js {MIN_NODE} or later, and there is no `node` on the "
            f"PATH: install it from {_NODE_URL}."
        )
    try:
        said = runner([path, "--version"], capture_output=True, text=True, timeout=30, check=False)
        found = (said.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        found = ""
    match = _NODE_VERSION.fullmatch(found)
    if match is None or int(match.group(1)) < MIN_NODE:
        shown = found[:40] or "nothing"
        raise VoiceRefused(
            f"Voice testing needs Node.js {MIN_NODE} or later, and `node --version` says "
            f"{shown!r}: install Node.js {MIN_NODE} or later from {_NODE_URL}."
        )
    return path


def key_state(root: Path) -> str:
    """One of "set", "missing", "not owner-only", "no API Key line", "not a project key":
    for a scan, which reports and does not refuse. Never returns or logs the value."""
    return _inspect(root)[0]


def openai_key(root: Path) -> str:
    """The key from <root>/openai.env. VoiceRefused, with the fix, for every state but "set"."""
    state, fix, value = _inspect(root)
    if state != "set":
        raise VoiceRefused(f"Voice testing needs your OpenAI key ({OPENAI_ENV} {state}): {fix}.")
    return value


def _inspect(root: Path) -> tuple[str, str, str]:
    """(state, fix, value) for <root>/openai.env; the value only when the state is "set". The file
    is opened once, without following a link or blocking on a pipe, and checked through that
    descriptor before it is read."""
    path = root / OPENAI_ENV
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return "missing", _FIX_LINK if path.is_symlink() else _FIX_MISSING, ""
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            return "missing", _FIX_MISSING, ""
        if info.st_uid != os.getuid():
            return "not owner-only", _FIX_OWNER, ""
        if info.st_mode & 0o077:
            return "not owner-only", _FIX_MODE, ""
        data = handle.read(MAX_KEY_FILE + 1)
    if len(data) > MAX_KEY_FILE:
        return "not a project key", _FIX_SIZE, ""
    value = _labelled(data.decode("utf-8-sig", errors="replace"))
    if value is None:
        return "no API Key line", _FIX_LINE, ""
    if not is_project_key(value):
        return "not a project key", _FIX_KIND, ""
    return "set", "", value


def is_project_key(value: str) -> bool:
    """Whether `value` is a key the voice commands take: an OpenAI project or service account key
    (_PROJECT_KEY)."""
    return bool(_PROJECT_KEY.fullmatch(value))


def _labelled(text: str) -> str | None:
    """The value of the first `API Key:` line (label in any case, spaces and quotes around)."""
    for line in text.splitlines():
        value = key_value(line)
        if value is not None:
            return value
    return None


_KEY_NAMES = ("api key", "openai api key")  # API Key: ..., OPENAI_API_KEY=..., api_key = ...


def key_value(line: str) -> str | None:
    """The value `line` gives when it is the key's line, as the commands read it: `API Key: ...`,
    or the .env form `OPENAI_API_KEY=...` (optionally after `export`); label in any case, spaces
    and quotes around. None for any other line."""
    label, sep, value = line.partition(":")
    if not sep or "=" in label:
        label, sep, value = line.partition("=")
    words = label.replace("_", " ").lower().split()
    if words[:1] == ["export"]:
        words = words[1:]
    if sep and " ".join(words) in _KEY_NAMES:
        return value.strip().strip("\"'").strip()
    return None


def _scrub(text: str, secrets: Iterable[str]) -> str:
    """`text` with every secret of _MIN_SECRET characters or more (as written, and as it reads
    inside a JSON string), any Authorization or Bearer value and any key-shaped `sk-...` run
    replaced by ***. A quoted Authorization value keeps its quotes, so JSON stays JSON."""
    forms = {
        form
        for secret in secrets
        if len(secret) >= _MIN_SECRET
        for form in (secret, json.dumps(secret)[1:-1])
    }
    for form in sorted(forms, key=len, reverse=True):
        text = text.replace(form, "***")
    text = _AUTHORIZATION.sub(_masked_authorization, text)
    text = _BEARER.sub(lambda match: match.group(1) + "***", text)
    return _KEY_SHAPED.sub("***", text)


def _masked_authorization(match: re.Match) -> str:
    return match.group(1) + ('"***"' if match.group(2).startswith('"') else "***")


def _run_in_session(
    argv: list[str],
    *,
    capture_output: bool = False,
    text: bool = False,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
    cwd: str | None = None,
    check: bool = False,
    grace: float | None = None,
) -> subprocess.CompletedProcess:
    """subprocess.run, with the child leading its own process group, so a timeout or an interrupt
    stops everything it started: SIGTERM to the group, up to `grace` seconds for it to end
    (_TERM_GRACE_SECONDS when None), then SIGKILL. The child leads its own session, so Ctrl-C
    reaches only this process, and this is the only way the child is told to stop: the voice
    runner uses the grace to let its live calls end. A timeout then raises
    subprocess.TimeoutExpired as subprocess.run does; an interrupt is raised again once the group
    has ended."""
    grace = _TERM_GRACE_SECONDS if grace is None else grace
    pipe = subprocess.PIPE if capture_output else None
    with subprocess.Popen(
        argv, stdout=pipe, stderr=pipe, text=text, env=env, cwd=cwd, start_new_session=True
    ) as child:
        try:
            out, err = child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _end_group(child, grace)
            out, err = _leftover_output(child)
            raise subprocess.TimeoutExpired(argv, timeout, output=out, stderr=err) from None
        except BaseException:
            _end_group(child, grace)
            raise
    done = subprocess.CompletedProcess(argv, child.returncode, out, err)
    if check:
        done.check_returncode()
    return done


def _end_group(child: subprocess.Popen, grace: float) -> None:
    """SIGTERM to the group, up to `grace` seconds for it to end, then SIGKILL. A second interrupt
    while waiting kills the group at once, and is raised."""
    _signal_group(child, signal.SIGTERM)
    deadline = time.monotonic() + grace
    try:
        while _group_alive(child) and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        if _group_alive(child):
            _signal_group(child, signal.SIGKILL)


def _signal_group(child: subprocess.Popen, sig: int) -> None:
    # Already ended, or (macOS answers EPERM) left with only zombies waiting to be reaped.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(child.pid, sig)


def _group_alive(child: subprocess.Popen) -> bool:
    child.poll()  # reaps the child once it ends, so it does not linger as a zombie
    try:
        os.killpg(child.pid, 0)
    except (ProcessLookupError, PermissionError):  # ended, or only zombies left (macOS: EPERM)
        return False
    return True


def _leftover_output(child: subprocess.Popen) -> tuple:
    try:
        return child.communicate(timeout=_TERM_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        return None, None  # a process that left the group still holds the output open


class VoiceRunner(Protocol):
    def run(
        self, skill: str, command: str, *args: str, timeout: int = 600, grace: float = 10
    ) -> dict: ...


class VoiceCli:
    """The voice runner for one org of the project: `run` takes a skill (MAIN or a helper folder),
    a command and its arguments, and returns the command's JSON answer, a refusal included. Of the
    environment it keeps only the org's three values and the variables a child inherits."""

    def __init__(
        self,
        *,
        root: Path,
        workspace: Path,
        org_id: str,
        environ: Mapping[str, str] | None = None,
        runner=_run_in_session,
    ) -> None:
        if not org_id:
            raise ValueError("org_id is required: every command is pinned to the project's org")
        source = os.environ if environ is None else environ
        # Absolute, always: the child runs with the workspace as its working directory, so a
        # relative --workspace would be resolved a second time from inside it.
        self._root = Path(root).resolve()
        self._workspace = Path(workspace).resolve()
        self._org_id = org_id
        self._runner = runner
        self._org_env = {name: source[name] for name in GENESYS_VARS if name in source}
        self._inherited = {name: value for name, value in source.items() if _inherits(name)}

    def __repr__(self) -> str:
        return (
            f"VoiceCli(root={self._root!r}, workspace={self._workspace!r}, org_id={self._org_id!r})"
        )

    def run(
        self, skill: str, command: str, *args: str, timeout: int = 600, grace: float = 10
    ) -> dict:
        """The command's answer. On a timeout or an interrupt the child gets `grace` seconds
        between SIGTERM and SIGKILL (the voice runner lets its live calls end in them)."""
        script = _script(self._root, skill)
        _refuse_reserved(args)
        genesys = self._genesys()
        openai, key = self._openai(skill, command, args)
        binary = node(self._runner)
        secrets = (genesys["GENESYS_CLIENT_SECRET"], genesys["GENESYS_CLIENT_ID"], key)
        folder = _private_folder(self._root, self._workspace)
        try:
            config = _write_config(folder, genesys)
            argv = [binary, str(script), command, *args, *self._pin(skill, config, openai)]
            done = self._spawn(argv, skill, command, (timeout, grace), key)
            return _answer(skill, command, done, secrets)
        finally:
            _remove(folder)

    def _genesys(self) -> dict[str, str]:
        for name in GENESYS_VARS:
            if not self._org_env.get(name, "").strip():
                raise VoiceRefused(
                    f"{name} is not set: a voice command reads the org's credentials from the "
                    "project's <org>.env file (Client ID, Client Secret and Region lines)."
                )
        return dict(self._org_env)

    def _openai(self, skill: str, command: str, args: tuple[str, ...]) -> tuple[bool, str]:
        """Whether the command gets `--openai-credentials env`, and the key for its environment."""
        if skill != MAIN or command not in OPENAI_COMMANDS:
            return False, ""
        if command in _OPENAI_REPORTS:
            state, _, value = _inspect(self._root)
            return True, value if state == "set" else ""
        if command == "smoke-check" and "--live" not in args:
            return False, ""
        return True, openai_key(self._root)

    def _pin(self, skill: str, config: Path, openai: bool) -> list[str]:
        pin = ["--mcp-server", ENTRY, "--mcp-config", str(config), "--expect-org", self._org_id]
        workspace = ["--workspace", str(self._workspace)] if skill == MAIN else []
        credentials = ["--openai-credentials", "env"] if openai else []
        return pin + workspace + credentials

    def _spawn(self, argv: list[str], skill: str, command: str, limits: tuple, key: str):
        timeout, grace = limits
        env = {**self._inherited, "OPENAI_API_KEY": key} if key else dict(self._inherited)
        cwd = str(self._workspace) if self._workspace.exists() else None
        try:
            return self._runner(
                argv,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                cwd=cwd,
                check=False,
                grace=grace,
            )
        except subprocess.TimeoutExpired:
            # Raised below, outside this block, so the error does not chain the expired call,
            # which carries the child's raw, unscrubbed output.
            pass
        limit = f"`{skill} {command}` ran past its limit of {timeout} s and was stopped."
        raise VoiceCliError(skill, command, limit)


def _inherits(name: str) -> bool:
    return name in _INHERITED or name.startswith("LC_")


def _script(root: Path, skill: str) -> Path:
    if skill != MAIN and skill not in HELPERS:
        raise ValueError(f"Unknown voice skill {skill!r}: one of {', '.join((MAIN, *HELPERS))}")
    name = "voice-uat" if skill == MAIN else skill
    return bundle(root) / skill / "scripts" / f"{name}.js"


def _refuse_reserved(args: Iterable[str]) -> None:
    """A reserved option, alone or as `option<equals>value`, or a bare `--` (after which the main
    CLI passes everything through unread, the pin included) is refused, naming the option only."""
    names = {arg.split("=", 1)[0] for arg in args}
    taken = sorted(name for name in names if name in _RESERVED or name == "--")
    if taken:
        named = ", ".join(f"`{name}`" for name in taken)
        raise ValueError(
            f"{named} cannot be an argument: VoiceCli sets the org pin, the workspace and the "
            "credentials on every command itself, and after `--` the main CLI would not read them."
        )


def _private_folder(root: Path, workspace: Path) -> Path:
    """A fresh 0700 folder from tempfile (stale ones swept first), refused and removed if it lies
    inside the repo or the project's voice folder."""
    _sweep_stale()
    folder = Path(tempfile.mkdtemp(prefix=_PREFIX))
    where = folder.resolve()
    if where.is_relative_to(root.resolve()) or where.is_relative_to(workspace.resolve()):
        shutil.rmtree(folder)
        raise RuntimeError(
            f"The temp folder for the org's credentials would be {folder}, inside the repo or the "
            "project's voice folder: point TMPDIR elsewhere and run the command again."
        )
    return folder


def _sweep_stale() -> None:
    """Removes what a killed command left behind: this user's th-voice-* folders in the temp
    folder, real directories (never a link) older than _STALE_SECONDS. Best effort: one that
    cannot be removed now is tried again by the next command."""
    cutoff = time.time() - _STALE_SECONDS
    for path in Path(tempfile.gettempdir()).glob(f"{_PREFIX}*"):
        with contextlib.suppress(OSError):
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and info.st_mtime < cutoff:
                shutil.rmtree(path)


def _remove(folder: Path) -> None:
    """Removes this command's credential folder; one that stays is an error, never silent. An
    error the command raised stays visible on the chain."""
    try:
        shutil.rmtree(folder)
    except OSError as error:
        raise RuntimeError(
            f"Could not remove {folder}, which holds an org credential: delete it by hand."
        ) from error


def _write_config(folder: Path, genesys: Mapping[str, str]) -> Path:
    path = folder / "mcp.json"
    entry = {"command": "ava-mcp", "args": ["serve"], "env": dict(genesys)}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"mcpServers": {ENTRY: entry}}, handle)
    return path


def _answer(skill: str, command: str, done, secrets: Iterable[str]) -> dict:
    """The command's answer: run-round's progress lines, else its JSON object. The main CLI and a
    helper's result print it on stdout; a helper's refusal prints it on stderr."""
    stdout = _scrub(done.stdout or "", secrets)
    if skill == MAIN and command == "run-round":
        lines = [line.strip() for line in stdout.splitlines() if line.strip()]
        return {"ok": any(_ROUND_COMPLETE.match(line) for line in lines), "lines": lines}
    stderr = _scrub(done.stderr or "", secrets)
    answer = _json_object(stdout)
    if answer is None:
        answer = _json_object(stderr)
    if answer is None:
        tail = (stderr if stderr.strip() else stdout).strip()[-_TAIL:]
        raise VoiceCliError(
            skill,
            command,
            f"`{skill} {command}` did not answer with JSON (exit code {done.returncode}): {tail}",
        )
    return answer


def _json_object(text: str) -> dict | None:
    """The first complete JSON object that starts `text` or one of its lines: a Node warning may
    come before it, other text after it."""
    body = text.strip()
    for start in [0, *(match.end() for match in _OBJECT_LINE.finditer(body))]:
        try:
            value, _ = _DECODER.raw_decode(body, start)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None
