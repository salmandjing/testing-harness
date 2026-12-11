"""The tool runs one bundled voice command at a time (vendor/voice-uat): the org's credentials
reach it in an owner-only file outside the repo that is gone when the command ends, your OpenAI
key from openai.env reaches only the commands that call OpenAI, the child inherits only an
allowlisted environment, a timeout stops everything it started, and nothing it answers or raises
carries either secret. Credentials, keys and orgs are invented; the runner is a fake except where a
test says it runs a real process."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import contextlib
import json
import os
import shutil
import signal
import stat
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from voice_kit import HELPERS, TEST_KEY, make_clone, node_ready

from testing_harness import voice_cli
from testing_harness.voice_cli import (
    MAIN,
    VoiceCli,
    VoiceCliError,
    VoiceRefused,
    bundle,
)

REPO = Path(__file__).resolve().parents[1]
ORG = "11111111-2222-4333-8444-555555555555"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return make_clone(tmp_path)


# Built at run time so no committed line looks like a credential to the repo's scans.
CLIENT_ID = "c1d" + "e2f3" * 8
SECRET = "G35C" + "x9" * 20
PARENT_KEY = "sk-" + "proj-" + "Pa7r" * 8
ORG_ENV = {"GENESYS_CLIENT_ID": CLIENT_ID, "GENESYS_CLIENT_SECRET": SECRET, "AVA_HABITAT": "prod"}
OPENAI = "doctor vendors smoke-check run-round round-judge round-close".split()
OPENAI_RUNS = [(name, ("--live",) if name == "smoke-check" else ()) for name in OPENAI]
RESERVED = (
    "--mcp-server --mcp-config --expect-org --credentials --openai-credentials --openai-config "
    "--base-url --workspace"
).split()
ALLOWED = (
    "PATH HOME LANG TMPDIR TERM SSL_CERT_FILE SSL_CERT_DIR NODE_EXTRA_CA_CERTS "
    "HTTP_PROXY HTTPS_PROXY NO_PROXY http_proxy https_proxy no_proxy LC_ALL LC_CTYPE"
).split()
KEPT = {name: f"kept-{name.lower()}" for name in ALLOWED}
# Org, key, token and loader variables, and one that only looks like a locale.
DECOYS = {
    name: f"decoy-{name.lower()}"
    for name in (
        "AVA_V2_TEST_ORG_ALLOWLIST AVA_CLIENT_SECRET OPENAI_PROJECT_ID OPENAI_REALTIME_CONFIG_PATH "
        "NODE_OPTIONS AWS_SECRET_ACCESS_KEY GITHUB_TOKEN VOICE_UAT_SKILLS_ROOT XLC_ALL"
    ).split()
} | {"OPENAI_API_KEY": PARENT_KEY}


class FakeRunner:
    """Stands in for the runner: records what the child would get, reads the mcp.json it was
    pointed at while "running", and answers with canned output (or raises)."""

    def __init__(self, stdout='{"ok": true}', stderr="", code=0, raises=None):
        self.stdout, self.stderr, self.code, self.raises = stdout, stderr, code, raises
        self.calls: list[dict] = []

    def __call__(self, argv, **kwargs):
        config = Path(argv[argv.index("--mcp-config") + 1])
        self.calls.append(
            {
                "argv": argv,
                "env": kwargs["env"],
                "cwd": kwargs["cwd"],
                "kwargs": kwargs,
                "config_path": config,
                "config": json.loads(config.read_text()),
                "file_mode": stat.S_IMODE(config.stat().st_mode),
                "folder_mode": stat.S_IMODE(config.parent.stat().st_mode),
            }
        )
        if self.raises is not None:
            raise self.raises
        return subprocess.CompletedProcess(argv, self.code, self.stdout, self.stderr)

    @property
    def last(self) -> dict:
        return self.calls[-1]


@pytest.fixture(autouse=True)
def fake_node(monkeypatch):
    monkeypatch.setattr(voice_cli, "node", lambda runner=None: "/opt/node/bin/node")


@pytest.fixture(autouse=True)
def private_tmp(tmp_path, monkeypatch) -> Path:
    """The temp folder credential folders go in (and are swept from): this test's own."""
    folder = tmp_path / "tmp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def _cli(root: Path, runner: FakeRunner, environ: dict | None = None) -> VoiceCli:
    env = {"PATH": "/usr/bin", **ORG_ENV} if environ is None else environ
    workspace = root / "projects" / "M-1" / "voice"
    return VoiceCli(root=root, workspace=workspace, org_id=ORG, environ=env, runner=runner)


def _after(argv: list[str], option: str) -> str:
    return argv[argv.index(option) + 1]


def _chain(error: BaseException | None) -> str:
    seen: list[BaseException] = []
    while error is not None and error not in seen:
        seen.append(error)
        error = error.__cause__ or error.__context__
    return " | ".join(f"{type(item).__name__}: {item}" for item in seen)


@pytest.mark.parametrize(
    ("skill", "command"),
    [(MAIN, "deps"), (MAIN, "gc-check")] + [(helper, "whoami") for helper in HELPERS],
)
def test_every_command_carries_the_org_pin_and_a_config_holding_the_three_values(
    root, skill, command
):
    runner = FakeRunner()

    _cli(root, runner).run(skill, command, "--slug", "billing")

    argv, script = runner.last["argv"], "voice-uat" if skill == MAIN else skill
    assert argv[:2] == [
        "/opt/node/bin/node",
        str(bundle(root) / skill / "scripts" / f"{script}.js"),
    ]
    assert argv[2:5] == [command, "--slug", "billing"]
    assert _after(argv, "--mcp-server") == "testing-harness" and _after(argv, "--expect-org") == ORG
    workspace = str(root / "projects" / "M-1" / "voice")
    assert (argv[argv.index("--workspace") + 1] if "--workspace" in argv else None) == (
        workspace if skill == MAIN else None
    )
    entry = runner.last["config"]["mcpServers"]["testing-harness"]
    assert "ava-mcp" in f"{entry['command']} {' '.join(entry['args'])}"
    assert entry["env"] == ORG_ENV


def test_the_config_is_owner_only_outside_the_clone_while_the_command_runs_and_gone_after(root):
    runner = FakeRunner()

    _cli(root, runner).run(MAIN, "deps")

    folder = runner.last["config_path"].parent
    assert runner.last["file_mode"] == 0o600 and runner.last["folder_mode"] == 0o700
    assert not folder.resolve().is_relative_to(root.resolve())
    assert folder.name.startswith("th-voice-") and not folder.exists()


@pytest.mark.parametrize(
    "error", [OSError("node vanished"), KeyboardInterrupt()], ids=["os-error", "interrupted"]
)
def test_the_config_is_gone_when_the_runner_raises(root, error):
    runner = FakeRunner(raises=error)

    with pytest.raises(type(error)):
        _cli(root, runner).run(MAIN, "deps")

    assert not runner.last["config_path"].parent.exists()


def test_a_command_past_its_limit_is_an_error_and_its_config_is_gone(root):
    timeout = subprocess.TimeoutExpired(["node"], 5, output=SECRET, stderr=SECRET)
    runner = FakeRunner(raises=timeout)

    with pytest.raises(VoiceCliError, match="ran past its limit of 5 s") as caught:
        _cli(root, runner).run(MAIN, "run-round", "--slug", "billing", timeout=5)

    assert caught.value.__context__ is None and caught.value.__cause__ is None
    assert SECRET not in str(caught.value)
    assert not runner.last["config_path"].parent.exists()


@pytest.mark.parametrize("raises", [None, OSError("node vanished")], ids=["ran", "runner-raised"])
def test_a_credential_folder_that_cannot_be_removed_is_an_error_naming_it(
    root, monkeypatch, raises
):
    remove = shutil.rmtree

    def refuse(path, *args, **kwargs):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(voice_cli.shutil, "rmtree", refuse)
    runner = FakeRunner(raises=raises)

    with pytest.raises(RuntimeError) as caught:
        _cli(root, runner).run(MAIN, "deps")

    folder = runner.last["config_path"].parent
    monkeypatch.undo()
    remove(folder)
    message, chain = str(caught.value), _chain(caught.value)
    assert str(folder) in message and "org credential" in message and "by hand" in message
    assert ("node vanished" in chain) is (raises is not None)
    assert SECRET not in chain and CLIENT_ID not in chain


@pytest.mark.parametrize("inside", ["clone", "workspace"])
def test_a_temp_folder_inside_the_clone_or_the_workspace_is_refused(
    root, tmp_path, monkeypatch, inside
):
    workspace = tmp_path / "elsewhere" / "voice"
    temp = (root if inside == "clone" else workspace) / "tmp"
    temp.mkdir(parents=True)
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    runner = FakeRunner()
    cli = VoiceCli(root=root, workspace=workspace, org_id=ORG, environ=ORG_ENV, runner=runner)

    with pytest.raises(RuntimeError, match="inside the repo or the project's voice folder"):
        cli.run(MAIN, "deps")

    assert runner.calls == []
    assert list(temp.iterdir()) == []


def _aged(path: Path, hours: float) -> None:
    then = time.time() - hours * 3600
    os.utime(path, (then, then), follow_symlinks=False)


@pytest.mark.parametrize("owner", ["mine", "someone-elses"])
def test_only_a_stale_credential_folder_of_this_user_is_swept_before_a_run(
    root, private_tmp, monkeypatch, owner
):
    for name in ("th-voice-stale", "th-voice-fresh", "other-old", "target"):
        (private_tmp / name).mkdir()
        (private_tmp / name / "mcp.json").write_text("{}")
    (private_tmp / "th-voice-link").symlink_to(private_tmp / "target")
    (private_tmp / "th-voice-file").write_text("")
    for name in ("th-voice-stale", "other-old", "target", "th-voice-link", "th-voice-file"):
        _aged(private_tmp / name, 3)
    _aged(private_tmp / "th-voice-fresh", 1)
    uid = os.getuid()
    monkeypatch.setattr(voice_cli.os, "getuid", lambda: uid + (owner != "mine"))

    _cli(root, FakeRunner()).run(MAIN, "deps")

    left = {path.name for path in private_tmp.iterdir()}
    kept = {"th-voice-file", "th-voice-fresh", "th-voice-link", "other-old", "target"}
    assert left == kept | ({"th-voice-stale"} if owner != "mine" else set())
    assert (private_tmp / "target" / "mcp.json").exists()


def test_the_command_runs_in_the_workspace_once_it_exists(root):
    runner = FakeRunner()
    cli = _cli(root, runner)

    cli.run(MAIN, "deps")
    (root / "projects" / "M-1" / "voice").mkdir(parents=True)
    cli.run(MAIN, "deps")

    assert runner.calls[0]["cwd"] is None
    assert runner.calls[1]["cwd"] == str(root / "projects" / "M-1" / "voice")
    assert runner.last["kwargs"]["capture_output"] is True and runner.last["kwargs"]["text"] is True
    assert runner.last["kwargs"]["check"] is False and runner.last["kwargs"]["timeout"] == 600


def test_a_relative_workspace_reaches_the_child_as_an_absolute_path(root, monkeypatch):
    # A project may be named by a relative path, and the child, running inside the workspace,
    # would resolve a relative --workspace a second time.
    monkeypatch.chdir(root)
    runner = FakeRunner()
    relative = Path("projects") / "M-1" / "voice"
    relative.mkdir(parents=True)
    env = {"PATH": "/usr/bin", **ORG_ENV}
    cli = VoiceCli(root=Path("."), workspace=relative, org_id=ORG, environ=env, runner=runner)

    cli.run(MAIN, "deps")

    absolute = str((root / "projects" / "M-1" / "voice").resolve())
    assert _after(runner.last["argv"], "--workspace") == absolute
    assert runner.last["cwd"] == absolute
    assert Path(runner.last["argv"][1]).is_absolute()


# The OpenAI key: which commands get it, and which refuse without it.


@pytest.mark.parametrize(("command", "extra"), OPENAI_RUNS)
def test_an_openai_command_gets_the_key_from_openai_env_in_its_environment(root, command, extra):
    runner = FakeRunner()
    environ = {"PATH": "/usr/bin", "OPENAI_API_KEY": PARENT_KEY, **ORG_ENV}

    _cli(root, runner, environ).run(MAIN, command, "--slug", "billing", *extra)

    assert runner.last["env"]["OPENAI_API_KEY"] == TEST_KEY
    assert _after(runner.last["argv"], "--openai-credentials") == "env"
    assert TEST_KEY not in " ".join(runner.last["argv"])


@pytest.mark.parametrize(
    ("skill", "command", "extra"),
    [(MAIN, name, ()) for name in ("init", "suite-validate", "gc-check", "dialin-setup", "voices")]
    + [(MAIN, "smoke-check", ("--dry-run",))]
    + [(helper, "whoami", ()) for helper in HELPERS]
    + [("gc-telephony", "doctor", ()), ("gc-architect", "run-round", ("--live",))],
)
def test_other_commands_get_no_openai_key_even_when_the_parent_holds_one(
    root, skill, command, extra
):
    (root / "openai.env").unlink()
    runner = FakeRunner()
    environ = {"PATH": "/usr/bin", "OPENAI_API_KEY": PARENT_KEY, **ORG_ENV}

    _cli(root, runner, environ).run(skill, command, *extra)

    assert "OPENAI_API_KEY" not in runner.last["env"]
    assert "--openai-credentials" not in runner.last["argv"]


@pytest.mark.parametrize("command", ["doctor", "vendors"])
@pytest.mark.parametrize(
    "spoil",
    [lambda root: (root / "openai.env").unlink(), lambda root: (root / "openai.env").chmod(0o644)],
    ids=["no-key-file", "key-file-for-all"],
)
def test_doctor_and_vendors_run_without_a_usable_key_so_they_can_report_it(root, command, spoil):
    spoil(root)
    runner = FakeRunner(stdout='{"ok": false, "problems": ["The OpenAI API key is not set"]}')
    environ = {"PATH": "/usr/bin", "OPENAI_API_KEY": PARENT_KEY, **ORG_ENV}

    answer = _cli(root, runner, environ).run(MAIN, command)

    assert answer["ok"] is False
    assert "OPENAI_API_KEY" not in runner.last["env"]
    assert _after(runner.last["argv"], "--openai-credentials") == "env"


@pytest.mark.parametrize(("command", "extra"), [run for run in OPENAI_RUNS if run[0] in OPENAI[2:]])
def test_a_command_that_calls_openai_is_refused_without_a_usable_key_and_nothing_runs(
    root, command, extra
):
    (root / "openai.env").unlink()
    runner = FakeRunner()

    with pytest.raises(VoiceRefused, match="openai.env"):
        _cli(root, runner).run(MAIN, command, "--slug", "billing", *extra)

    assert runner.calls == []


# The child's environment, and what the runner keeps of this one.


@pytest.mark.parametrize("command", ["gc-check", "round-judge"])
def test_the_child_inherits_only_the_allowlisted_environment(root, command):
    runner = FakeRunner()
    environ = {**KEPT, **DECOYS, **ORG_ENV}

    _cli(root, runner, environ).run(MAIN, command, "--slug", "billing")

    env = runner.last["env"]
    assert set(env) - {"OPENAI_API_KEY"} == set(KEPT)
    assert env.get("OPENAI_API_KEY") == (TEST_KEY if command == "round-judge" else None)
    seen = json.dumps(env) + " ".join(runner.last["argv"])
    assert "decoy" not in seen and PARENT_KEY not in seen
    assert SECRET not in seen and CLIENT_ID not in seen and "AVA_HABITAT" not in seen


def test_the_runner_shows_and_keeps_no_more_of_the_environment_than_it_needs(root):
    cli = _cli(root, FakeRunner(), {**KEPT, **DECOYS, **ORG_ENV})

    workspace = root / "projects" / "M-1" / "voice"
    assert repr(cli) == f"VoiceCli(root={root!r}, workspace={workspace!r}, org_id={ORG!r})"
    kept = repr(vars(cli))
    assert "decoy" not in kept and PARENT_KEY not in kept


@pytest.mark.parametrize("missing", sorted(ORG_ENV))
def test_a_missing_org_variable_is_refused_naming_it_and_nothing_runs(root, missing):
    runner = FakeRunner()
    environ = {name: value for name, value in ORG_ENV.items() if name != missing}

    with pytest.raises(VoiceRefused) as caught:
        _cli(root, runner, environ).run(MAIN, "deps")

    assert missing in str(caught.value)
    assert "<org>.env" in str(caught.value)
    assert runner.calls == []


# What a command answers.


def test_a_json_refusal_is_returned_not_raised(root):
    refusal = {"ok": False, "error": {"type": "SafeError", "code": "WRONG_ORG"}}
    runner = FakeRunner(stdout=json.dumps(refusal, indent=2), code=1)

    answer = _cli(root, runner).run(MAIN, "gc-check", "--slug", "billing")

    assert answer == refusal


def test_a_helper_refusal_written_to_stderr_is_returned_not_raised(root):
    refusal = {"ok": False, "error": {"name": "Error", "message": "Missing value for --id"}}
    stderr = "(node:42) Warning: {odd}\n" + json.dumps(refusal, indent=2) + "\n"
    runner = FakeRunner(stdout="", stderr=stderr, code=1)

    answer = _cli(root, runner).run("gc-telephony", "trunk-show")

    assert answer == refusal


def test_a_json_answer_followed_by_other_text_is_the_answer(root):
    runner = FakeRunner(stdout='{"ok": true, "n": 1}\nwritten in 2 s {not json}\n')

    assert _cli(root, runner).run(MAIN, "deps") == {"ok": True, "n": 1}


@pytest.mark.parametrize("stdout", ["Usage: gc-telephony <command>", "[1, 2]"])
def test_output_that_is_not_a_json_object_raises_naming_skill_command_and_exit_code(root, stdout):
    runner = FakeRunner(stdout=stdout + "\n", stderr="", code=3)

    with pytest.raises(VoiceCliError) as caught:
        _cli(root, runner).run("gc-telephony", "help")

    message = str(caught.value)
    assert "gc-telephony help" in message and "exit code 3" in message and stdout in message
    assert (caught.value.skill, caught.value.command) == ("gc-telephony", "help")


def test_secrets_echoed_in_stderr_are_scrubbed_from_the_error_before_its_tail_is_cut(root):
    echoed = f" boom {CLIENT_ID} and {TEST_KEY} and " + "sk-" + "Zz8y" * 6
    # 44 + 260 + 118 characters: unscrubbed, the last 400 would start 22 into the secret.
    runner = FakeRunner(stdout="not json", stderr=SECRET + "y" * 260 + echoed + "\n", code=1)

    with pytest.raises(VoiceCliError) as caught:
        _cli(root, runner).run(MAIN, "round-judge", "--slug", "billing")

    message = str(caught.value)
    assert "***yyy" in message and "boom *** and *** and ***" in message
    assert "x9x9" not in message and TEST_KEY not in message and "Zz8y" not in message


def test_a_secret_in_a_json_answer_never_survives(root):
    runner = FakeRunner(stdout=json.dumps({"ok": True, "note": f"id {CLIENT_ID} secret {SECRET}"}))

    answer = _cli(root, runner).run(MAIN, "harness-entries")

    assert answer == {"ok": True, "note": "id *** secret ***"}


def test_run_round_is_ok_when_every_slot_was_dialled_and_its_lines_are_scrubbed(root):
    stdout = (
        "READY round=R01 tester=openai mode=dial-in pending_slots=2 lanes=2\n\n"
        "  CALL_START UAT-01-A1 caller=+15550100\n"
        f"CALL_FAILED UAT-01-A2 errors={TEST_KEY} {SECRET}\n"
        "DONE round=R01 reason=all_slots_done done=2 stereo_saved=2 next=round-close\n"
    )
    runner = FakeRunner(stdout=stdout)

    answer = _cli(root, runner).run(MAIN, "run-round", "--slug", "billing", "--round", "R01")

    assert answer["ok"] is True
    assert answer["lines"][0].startswith("READY") and answer["lines"][1].startswith("CALL_START")
    assert (
        answer["lines"][2] == "CALL_FAILED UAT-01-A2 errors=*** ***" and len(answer["lines"]) == 4
    )


@pytest.mark.parametrize(
    "stdout",
    [
        # The bundled runner prints DONE in a finally, so a refused dial still ends with DONE.
        "READY round=R01\nDIAL_REFUSED status=401 slot=UAT-01-A1 next=doctor\n"
        "DONE round=R01 reason=dial_refused pending=2 stereo_saved=0 next=round-close\n",
        "READY round=R01\nDONE round=R01 reason=stop_file done=1 next=round-close\n",
        "READY round=R01\nDONE round=R01 reason=error:WRONG_ORG next=round-close\n"
        '{\n  "ok": false\n}\n',
        "READY round=R01\nCALL_START UAT-01-A1 caller=+15550100\n",
        '{\n  "ok": false,\n  "error": {"code": "OPENAI_API_KEY_UNAVAILABLE"}\n}\n',
    ],
    ids=["dial-refused", "stopped", "error", "no-done", "refused-before-start"],
)
def test_a_round_that_did_not_dial_every_slot_is_not_ok(root, stdout):
    runner = FakeRunner(stdout=stdout, code=1)

    answer = _cli(root, runner).run(MAIN, "run-round", "--slug", "billing", "--round", "R01")

    assert answer["ok"] is False
    assert answer["lines"] and all(line == line.strip() and line for line in answer["lines"])


# What a caller may not pass.


def test_an_unknown_skill_is_refused(root):
    runner = FakeRunner()

    with pytest.raises(ValueError, match="gc-quality"):
        _cli(root, runner).run("gc-quality", "whoami")

    assert runner.calls == []


@pytest.mark.parametrize("arg", [*RESERVED, *(f"{option}=x" for option in RESERVED), "--"])
@pytest.mark.parametrize("skill", [MAIN, "gc-telephony"])
def test_an_argument_that_would_move_the_pin_or_the_credentials_is_refused(root, skill, arg):
    runner = FakeRunner()

    with pytest.raises(ValueError) as caught:
        _cli(root, runner).run(skill, "whoami", "--slug", "billing", arg)

    assert f"`{arg.split('=')[0]}`" in str(caught.value) and "=" not in str(caught.value)
    assert runner.calls == []


# The scrubber.


def test_the_scrubber_masks_each_secret_as_written_and_as_json_and_any_key_shaped_run():
    quoted = SECRET + '"'
    long_key = "sk-" + "a1" * 9  # 21 characters
    short = "sk-" + "a1" * 8  # 19 characters
    text = f"{quoted} {json.dumps({'v': quoted})} {long_key} {short} task-list"

    scrubbed = voice_cli._scrub(text, [quoted, ""])

    assert scrubbed == f'*** {{"v": "***"}} *** {short} task-list'


def test_the_scrubber_masks_authorization_and_bearer_values_and_keeps_json_whole():
    headers = json.dumps({"headers": {"Authorization": "Basic Zm9vOmJhcg=="}, "ok": True})
    text = f"{headers}\nAuthorization: Basic Zm9vOmJhcg== (from cache)\nsent Bearer ab.C-1_x~/= on"

    first, plain, bearer = voice_cli._scrub(text, []).split("\n")

    assert json.loads(first) == {"headers": {"Authorization": "***"}, "ok": True}
    assert plain == "Authorization: ***"
    assert bearer == "sent Bearer *** on"


def test_the_scrubber_leaves_short_secrets_and_words_that_merely_contain_sk():
    words = "risk-assessment-for-the-billing-flow and task-" + "a1" * 12

    assert voice_cli._scrub(f"id abc1234 {words}", ["abc1234"]) == f"id abc1234 {words}"
    assert voice_cli._scrub("id abcd1234 x", ["abcd1234"]) == "id *** x"
    assert voice_cli._scrub("sk-" + "b2" * 10 + " first", []) == "*** first"


# The default runner: a real process group.


def _gone(pid: int, probe=os.kill) -> bool:
    """True once process (or, with os.killpg, group) `pid` is gone. The system reaps an orphan
    within moments; until then macOS answers EPERM for a zombie. One still running after 2 s is
    killed so the test leaves nothing behind."""
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            probe(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass  # a zombie not reaped yet
        time.sleep(0.05)
    with contextlib.suppress(ProcessLookupError, PermissionError):
        probe(pid, signal.SIGKILL)
    return False


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")
@pytest.mark.parametrize("trap", ["", "trap '' TERM; "], ids=["ends-on-sigterm", "ignores-it"])
def test_a_timeout_stops_the_whole_process_tree(tmp_path, monkeypatch, trap):
    monkeypatch.setattr(voice_cli, "_TERM_GRACE_SECONDS", 1)
    pids = tmp_path / "pids"
    script = f"{trap}sleep 60 & echo $$ $! > '{pids}'; wait"

    with pytest.raises(subprocess.TimeoutExpired):
        voice_cli._run_in_session(
            ["sh", "-c", script], capture_output=True, text=True, timeout=1, check=False
        )

    leader, sleeper = (int(pid) for pid in pids.read_text().split())
    assert _gone(sleeper) and _gone(leader) and _gone(leader, os.killpg)


# A child that, told to stop, takes 2 seconds to wrap up (as the voice runner lets its live calls
# end), then writes `done` and exits; until then it waits.
_WRAPS_UP = "trap 'sleep 2; echo done > \"$0\"; exit 0' TERM; while true; do sleep 0.1; done"


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")
@pytest.mark.parametrize(("grace", "finished"), [(5, True), (1, False)])
def test_a_timeout_gives_the_child_its_grace_before_killing_it(tmp_path, grace, finished):
    done = tmp_path / "done"

    with pytest.raises(subprocess.TimeoutExpired):
        voice_cli._run_in_session(
            ["sh", "-c", _WRAPS_UP, str(done)], capture_output=True, timeout=0.5, grace=grace
        )

    assert done.exists() is finished


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")
@pytest.mark.parametrize(("grace", "finished"), [(5, True), (1, False)])
def test_an_interrupt_gives_the_child_its_grace_then_is_raised_again(
    tmp_path, monkeypatch, grace, finished
):
    # Arrange: the child leads its own session, so Ctrl-C reaches only this process.
    done = tmp_path / "done"
    communicate = subprocess.Popen.communicate

    def interrupted(child, *args, **kwargs):
        if kwargs.get("timeout") == 30:
            time.sleep(0.3)  # the child has set its trap
            raise KeyboardInterrupt
        return communicate(child, *args, **kwargs)

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupted)

    # Act / Assert
    with pytest.raises(KeyboardInterrupt):
        voice_cli._run_in_session(
            ["sh", "-c", _WRAPS_UP, str(done)], capture_output=True, timeout=30, grace=grace
        )
    assert done.exists() is finished


def test_run_passes_its_grace_to_the_runner(root):
    runner = FakeRunner()

    _cli(root, runner).run(MAIN, "deps")
    assert runner.last["kwargs"]["grace"] == 10
    _cli(root, runner).run(MAIN, "deps", timeout=900, grace=210)
    assert (runner.last["kwargs"]["timeout"], runner.last["kwargs"]["grace"]) == (900, 210)


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")
def test_the_default_runner_returns_what_the_child_wrote_and_its_exit_code(tmp_path):
    argv = ["sh", "-c", "pwd; echo err >&2; exit 3"]

    done = voice_cli._run_in_session(argv, capture_output=True, text=True, cwd=str(tmp_path))

    assert done.returncode == 3 and done.stderr == "err\n"
    assert Path(done.stdout.strip()).resolve() == tmp_path.resolve()


# The real bundle and Node, offline, with invented credentials, through the default runner.


@pytest.fixture
def real_cli(tmp_path, monkeypatch):
    monkeypatch.undo()
    environ = {**ORG_ENV, "PATH": os.environ["PATH"]}
    zero = "00000000-0000-0000-0000-000000000000"
    return VoiceCli(root=REPO, workspace=tmp_path, org_id=zero, environ=environ)


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_the_real_bundle_answers_deps_with_the_pin_on(real_cli):
    answer = real_cli.run(MAIN, "deps", timeout=60)

    assert answer["ok"] is True and answer["blocking"] == []


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_the_real_bundle_accepts_the_config_this_module_writes(real_cli):
    answer = real_cli.run(MAIN, "harness-entries", timeout=60)

    assert answer["ok"] is True
    assert answer["entries"] == [
        {"name": "testing-harness", "region": "us_east_1", "complete": True}
    ]
    assert not Path(answer["configPath"]).exists()


@pytest.mark.parametrize(
    "line",
    [
        "API Key: sk-proj-abc",
        "OPENAI_API_KEY=sk-proj-abc",
        'export OPENAI_API_KEY="sk-proj-abc"',
        "api_key = 'sk-proj-abc'",
    ],
)
def test_the_key_line_may_be_written_as_a_label_or_as_name_equals_value(line):
    # the usual .env form was refused as "no API Key line" (2026-12-11)
    assert voice_cli.key_value(line) == "sk-proj-abc"


def test_other_lines_give_no_key():
    assert voice_cli.key_value("Client Secret: x") is None
    assert voice_cli.key_value("OTHER_KEY=sk-proj-abc") is None
