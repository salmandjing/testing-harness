"""openai.env in every state, and the Node and bundle checks of the voice runner (voice_cli):
what is wrong is named with the fix, and the key is never shown."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import os
import subprocess
from pathlib import Path

import pytest
from voice_kit import TEST_KEY, make_clone, write_key

from testing_harness import voice_cli
from testing_harness.voice_cli import VoiceRefused, bundle, key_state, node, openai_key


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return make_clone(tmp_path)


# openai.env: every state, and the refusal that says how to fix it without showing the key.


def _link(root: Path) -> None:
    (root / "openai.env").rename(root.parent / "real.env")
    (root / "openai.env").symlink_to(root.parent / "real.env")


def _fifo(root: Path) -> None:
    (root / "openai.env").unlink()
    os.mkfifo(root / "openai.env", 0o600)


# What is wrong with the file: id -> (arrange, state, words of the fix).
BAD_FILES = {
    "absent": (lambda root: (root / "openai.env").unlink(), "missing", "API Key: sk-proj-..."),
    "symlink": (_link, "missing", "a link is not followed"),
    "fifo": (_fifo, "missing", "API Key: sk-proj-..."),
    "mode-0640": (lambda root: (root / "openai.env").chmod(0o640), "not owner-only", "chmod 600"),
}
# What is wrong with what it holds: id -> (contents, state, words of the fix).
NOT_A_KEY = "not a project key"
BAD_CONTENTS = {
    "no-line": (f"Key: {TEST_KEY}\n", "no API Key line", "API Key:"),
    "too-large": (f"API Key: {TEST_KEY}\n" + "#" * 4096, NOT_A_KEY, "too large to be a key file"),
    "admin-key": ("API Key: " + "sk-" + "admin-" + "Tz9q" * 8, NOT_A_KEY, "platform.openai.com"),
    "placeholder": ("API Key: sk-proj-...\n", NOT_A_KEY, "project"),
    "no-prefix": (f"API Key: {TEST_KEY[3:]}\n", NOT_A_KEY, "admin"),
}
SERVICE_KEY = "sk-" + "svcacct-" + "Tz9q" * 8
# id -> (contents, the key it gives)
GOOD = {
    "plain": (f"API Key: {TEST_KEY}", TEST_KEY),
    "double-quoted": (f'API Key: "{TEST_KEY}"', TEST_KEY),
    "spaced-lowercase-single-quoted": (f"  api key :  '{TEST_KEY}'  ", TEST_KEY),
    "first-line-wins": (f"Note: mine\nAPI KEY:{TEST_KEY}\nAPI Key: " + "sk-" + "admin-x", TEST_KEY),
    # 9 for "API Key: ", the key, its newline, the filler and _write_key's newline: 4096 bytes.
    "4096-bytes": (f"API Key: {TEST_KEY}\n" + "#" * (4096 - len(TEST_KEY) - 11), TEST_KEY),
    "service-account-crlf": (f"API Key: {SERVICE_KEY}\r", SERVICE_KEY),
}


def _refused(root: Path, state: str, fix: str) -> None:
    found = key_state(root)
    with pytest.raises(VoiceRefused) as caught:
        openai_key(root)

    assert found == state and fix in str(caught.value)
    # Every 8-character piece of the key except its public prefix, which a fix may name.
    pieces = {TEST_KEY[i : i + 8] for i in range(len(TEST_KEY) - 7)} - {"sk-proj-"}
    assert not any(piece in str(caught.value) for piece in pieces)


@pytest.mark.parametrize(("arrange", "state", "fix"), list(BAD_FILES.values()), ids=list(BAD_FILES))
def test_an_unusable_openai_env_file_has_its_state_and_a_refusal_with_the_fix(
    root, arrange, state, fix
):
    arrange(root)

    _refused(root, state, fix)


def test_an_openai_env_of_another_user_is_not_owner_only(root, monkeypatch):
    uid = os.getuid()
    monkeypatch.setattr(voice_cli.os, "getuid", lambda: uid + 1)

    _refused(root, "not owner-only", "belongs to another user")


@pytest.mark.parametrize(
    ("text", "state", "fix"), list(BAD_CONTENTS.values()), ids=list(BAD_CONTENTS)
)
def test_an_openai_env_without_a_project_key_has_its_state_and_a_refusal_with_the_fix(
    root, text, state, fix
):
    write_key(root, text)

    _refused(root, state, fix)


@pytest.mark.parametrize(("line", "key"), list(GOOD.values()), ids=list(GOOD))
def test_a_usable_key_is_set_and_returned_as_written(root, line, key):
    write_key(root, line + "\n")

    assert key_state(root) == "set" and openai_key(root) == key


# node and the bundle


def _version(text: str):
    def runner(argv, **kwargs):
        assert argv[1:] == ["--version"]
        return subprocess.CompletedProcess(argv, 0, text, "")

    return runner


@pytest.fixture
def real_node(monkeypatch):
    monkeypatch.undo()  # the autouse fake_node patch
    monkeypatch.setattr(voice_cli.shutil, "which", lambda name: "/opt/node/bin/node")


def test_no_node_on_the_path_is_refused_with_where_to_get_it(real_node, monkeypatch):
    monkeypatch.setattr(voice_cli.shutil, "which", lambda name: None)

    with pytest.raises(VoiceRefused, match="https://nodejs.org"):
        node(_version("v24.14.0\n"))


@pytest.mark.parametrize("said", ["v20.11.0\n", "v20.5.0-rc.1\n"])
def test_an_old_node_is_refused_naming_both_versions(real_node, said):
    with pytest.raises(VoiceRefused) as caught:
        node(_version(said))

    assert said.strip() in str(caught.value) and "22" in str(caught.value)
    assert "https://nodejs.org" in str(caught.value)


@pytest.mark.parametrize(
    "version", ["v22.3.0\n", "v24.14.0\n", "v23.0.0-rc.1\n", "v25.0.0-nightly20260101a1b2c3d4\n"]
)
def test_node_22_or_later_is_accepted_a_release_candidate_or_nightly_too(real_node, version):
    assert node(_version(version)) == "/opt/node/bin/node"


@pytest.mark.parametrize(
    "said", ["", "node: command crashed\n", "v22\n", "v22.1.0-\n", "v22.1.0 (custom)\n", "x" * 500]
)
def test_a_version_that_cannot_be_read_is_refused(real_node, said):
    with pytest.raises(VoiceRefused) as caught:
        node(_version(said))

    assert "https://nodejs.org" in str(caught.value) and len(str(caught.value)) < 300


def test_a_node_that_cannot_run_is_refused(real_node):
    def broken(argv, **kwargs):
        raise OSError("exec format error")

    with pytest.raises(VoiceRefused, match="https://nodejs.org"):
        node(broken)


def test_the_bundle_is_found_and_a_root_without_it_is_refused(root, tmp_path):
    assert bundle(root) == root / "vendor" / "voice-uat"
    with pytest.raises(VoiceRefused, match="voice-uat.js"):
        bundle(tmp_path / "empty")
