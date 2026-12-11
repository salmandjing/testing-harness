"""The bundled voice CLI (vendor/voice-uat): present, trimmed, and free of what CI refuses."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
import re
import subprocess
from pathlib import Path

import pytest
from voice_kit import node_ready

VENDOR = Path(__file__).resolve().parents[1] / "vendor" / "voice-uat"
MAIN = VENDOR / "aux-ava-voice-tests"
LEFT_OUT_NAMES = {
    "purecloud-platform-api-v2.json",
    "refresh-openapi.js",
    "rebuild-subset.js",
    "generate-endpoints.js",
    "metadata.json",
}


def test_the_bundle_is_trimmed_to_what_runs():
    files = [p for p in VENDOR.rglob("*") if p.is_file()]
    assert sum(p.stat().st_size for p in files) < 9_500_000
    assert not [p for p in files if p.name in LEFT_OUT_NAMES or p.suffix == ".ps1"]
    assert not [p for p in files if "tests" in p.relative_to(VENDOR).parts]
    assert not (MAIN / "legacy").exists()


def test_the_dependency_list_names_only_what_is_bundled():
    listed = {s["skill"] for s in json.loads((MAIN / "dependencies.json").read_text())["skills"]}
    assert listed == {p.name for p in VENDOR.iterdir() if p.is_dir()} - {"aux-ava-voice-tests"}


def test_the_four_edits_to_his_code_are_in_place():
    assert json.loads((MAIN / "dependencies.json").read_text())["not_dependencies"] == []
    report = (MAIN / "scripts" / "lib" / "report.js").read_text()
    assert "const shortLabel = (key) => (DIMENSIONS[key] ? " in report
    judge = (MAIN / "scripts" / "lib" / "unified-audio-judge.js").read_text()
    assert "reasons.push('borderline_voice_score')" not in judge
    assert (
        judge.count(
            "// Testing harness: a passing score no longer sends a call to the second judge"
        )
        == 1
    )
    session = (MAIN / "scripts" / "lib" / "live-call-session.js").read_text()
    assert "type: 'transport.dtmf.send', digits:" not in session
    assert session.count("type: 'transport.dtmf.send', event: ") == 2  # the first key, the rest


# A cheap first net for the key shapes of the two vendors this CLI handles (OpenAI, xAI).
# CI's trufflehog scan of the whole repo is the real check.
def test_no_bundled_file_holds_a_key_shaped_string():
    # The lookbehind keeps a word such as "task-..." from reading as a key.
    shaped = re.compile(
        r"(?<![A-Za-z0-9])sk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}"
        r"|(?<![A-Za-z0-9])xai-[A-Za-z0-9]{20,}"
    )
    hits = [
        str(p.relative_to(VENDOR))
        for p in VENDOR.rglob("*")
        if p.is_file()
        and p.suffix in {".js", ".json", ".md", ".yaml"}
        and shaped.search(p.read_text(errors="replace"))
    ]
    assert hits == []


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_the_bundled_cli_finds_its_siblings():
    out = subprocess.run(
        ["node", str(MAIN / "scripts" / "voice-uat.js"), "deps"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert out.returncode == 0, (out.stderr.strip().splitlines() or ["(no stderr)"])[-1]
    found = json.loads(out.stdout)
    assert found["ok"] is True and found["blocking"] == [] and found["later"] == []


ESCALATE = """
const { shouldEscalate } = require(process.argv[1]);
const scores = JSON.parse(process.argv[2]);
const uat = { assertions: [], emotional_load: 'neutral' };
const verdict = { scores, assertions: [], evaluation_reliable: true };
const validation = { ok: true };
console.log(JSON.stringify(shouldEscalate(verdict, { uat, validation })));
"""
ALL_FOURS = dict.fromkeys(
    (
        "clarity",
        "listening",
        "turn_taking",
        "pacing",
        "naturalness",
        "brevity",
        "empathy_tone",
        "confidence",
    ),
    4,
)


def _escalation(scores: dict) -> dict:
    out = subprocess.run(
        [
            "node",
            "-e",
            ESCALATE,
            str(MAIN / "scripts" / "lib" / "unified-audio-judge.js"),
            json.dumps(scores),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert out.returncode == 0, (out.stderr.strip().splitlines() or ["(no stderr)"])[-1]
    return json.loads(out.stdout)


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_a_call_whose_scores_all_pass_is_not_judged_twice():
    # Arrange: the scores of a call that passed on 2026-12-03 and was judged twice for its threes
    passing_with_threes = ALL_FOURS | {"naturalness": 3, "empathy_tone": 3}

    # Act
    decision = _escalation(passing_with_threes)

    # Assert
    assert decision == {"escalate": False, "reasons": []}


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_a_call_with_a_score_below_its_bar_is_still_judged_twice():
    # Act
    decision = _escalation(ALL_FOURS | {"clarity": 3})

    # Assert
    assert decision == {"escalate": True, "reasons": ["voice_gate_failed"]}
