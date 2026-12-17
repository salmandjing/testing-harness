"""The bundled voice CLI (vendor/voice-uat): present, trimmed, and free of what CI refuses."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
import re
import runpy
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


def test_the_sixteen_edits_to_his_code_are_in_place():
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
    ops = (MAIN / "scripts" / "lib" / "gc-ops.js").read_text()
    assert ops.count("a failed Archy job says why in job.messages") == 1
    render = (MAIN / "scripts" / "lib" / "render.js").read_text()
    assert render.count("blocks.AVA_INPUTS = avaInputBlock(") == 1
    bot = (MAIN / "templates" / "flows" / "uat-bot.yaml").read_bytes()
    assert b"inputs: {}" not in bot and bot.count(b"{{AVA_INPUTS}}\r\n") == 1
    client = (MAIN / "scripts" / "lib" / "openai-client.js").read_text()
    assert client.count("new Set([202, 400, 404, ") == 1 and client.count("retries = 7,") == 1
    setup = (MAIN / "scripts" / "lib" / "dialin-setup.js").read_text()
    assert setup.count("const DID_PATH = ") == 1 and setup.count("routesHolding,  // exported") == 1
    briefs = (MAIN / "scripts" / "lib" / "briefs.js").read_text()
    assert briefs.count("const answering = uat.caller_speaks_first === true;") == 1
    assert briefs.count("uat.caller_speaks_first === true ? 700 :") == 1
    assert briefs.count("if (flowGreeting && uat.caller_speaks_first !== true) {") == 1
    bot = (MAIN / "templates" / "flows" / "uat-bot.yaml").read_text()
    assert (
        "MakeCommunication"
        not in bot.split("settingsUserInput", 1)[1].split("settingsKnowledge")[0]
    )
    assert (
        render.count("Object.assign(blocks, apologyBlocks(genesys.bot_settings?.apologies));") == 1
    )
    timeline = (MAIN / "scripts" / "lib" / "genesys-authoritative-timeline.js").read_text()
    assert timeline.count("function lineSpeechRow(") == 1 and timeline.count("avaHeardFromMs") == 4
    enrich = (MAIN / "scripts" / "lib" / "gc-latency-enrich.js").read_text()
    assert enrich.count("flowGreeting: configuredGreeting,") == 1
    heard = "Never fail an assertion only because the line, not the AVA, said it."
    assert briefs.count(heard) == 1
    assert (MAIN / "templates" / "judge-prompt.md").read_text().count(heard) == 1
    assert briefs.count("README, edit 13") == 3
    lib = MAIN / "scripts" / "lib"
    assert (lib / "suite.js").read_text().count("judgePlatformPhrases: config?.genesys") == 1
    for name in ("briefs.js", "evidence-pack.js", "unified-audio-judge.js", "judge-prompts.js"):
        assert (lib / name).read_text().count("// edit 14") == 1, name
    assert judge.count("reasons.push('must_not_exercised')") == 1
    assert judge.count("hasAudio(fs.readFileSync(p))") == 1  # edit 16; its own test checks all


def _refresh() -> dict:
    """refresh.py's names (its main runs only as a script); run_path leaves no __pycache__ in
    the bundle, which the trim test would catch."""
    return runpy.run_path(str(VENDOR / "refresh.py"), run_name="voice_uat_refresh")


def test_edit_16_is_in_place_and_refresh_makes_it_from_his_own_lines():
    # Arrange: each file's edit 16 lines, in the order refresh.py applies them
    by_file: dict[str, list[tuple[str, str]]] = {}
    for name, old, new in _refresh()["SILENT_RECORDING_EDITS"]:
        by_file.setdefault(name, []).append((old, new))

    for name, edits in by_file.items():
        bundled = (VENDOR / name).read_text()
        # Act: undo the edit (his file as the zip holds it), then make it again
        his = bundled
        for old, new in reversed(edits):
            assert his.count(new) == 1, (name, new[:60])
            his = his.replace(new, old)
        made = his
        for old, new in edits:
            assert made.count(old) == 1, (name, old[:60])  # refresh.py stops on any other count
            made = made.replace(old, new)

        # Assert
        assert made == bundled, name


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


REASON = """
const { siblingReason } = require(process.argv[1]);
console.log(JSON.stringify(siblingReason(JSON.parse(process.argv[2]), 1)));
"""


def _reason(answer: dict) -> str:
    out = subprocess.run(
        [
            "node",
            "-e",
            REASON,
            str(MAIN / "scripts" / "lib" / "gc-ops.js"),
            json.dumps(answer),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert out.returncode == 0, (out.stderr.strip().splitlines() or ["(no stderr)"])[-1]
    return json.loads(out.stdout)


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_a_failed_flow_import_says_what_archy_reported():
    # Arrange: what gc-architect flow-import prints when the Archy job fails (2026-12-11 the
    # harness showed only "exit 1" for it)
    failed = {
        "ok": False,
        "dryRun": False,
        "job": {
            "ok": False,
            "status": "Failure",
            "timedOut": False,
            "messageCounts": {"error": 1, "warning": 1, "other": 0},
            "messages": [
                {"type": "Warning", "text": "A warning that is not the cause", "details": []},
                {
                    "type": "Error",
                    "text": "Unable to find an agentic virtual agent named 'Nova'",
                    "details": [{"errorMessage": "not found"}],
                },
            ],
        },
        "next": "Read job.messages: Archy reports the failing path and reason.",
    }

    # Act
    reason = _reason(failed)

    # Assert
    assert "exit 1" not in reason
    assert "Archy job Failure" in reason
    assert "Unable to find an agentic virtual agent named 'Nova': not found" in reason
    assert "A warning that is not the cause" not in reason


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_a_flow_import_that_timed_out_says_so():
    # Act
    reason = _reason({"ok": False, "job": {"ok": False, "status": None, "timedOut": True}})

    # Assert
    assert reason == "Archy job timed out"


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_a_failure_with_no_job_still_names_its_exit_code():
    # Act
    reason = _reason({"ok": False})

    # Assert
    assert reason == "exit 1"


RENDER = """
const { renderGenesysAssets } = require(process.argv[1]);
const { results } = renderGenesysAssets(process.argv[2], 'bot-flow');
console.log(JSON.stringify(results[0]));
"""


def _bot_flow(tmp_path: Path, bot_flow: dict) -> str:
    config = {
        "ava": {"mode": "direct", "name": "Northwind Appointments"},
        "genesys": {
            "language": "en-us",
            "division": {"name": "Home"},
            "bot_flow": {"name": "Voice UAT (standalone) - Northwind Bot", **bot_flow},
        },
    }
    (tmp_path / "config.json").write_text(json.dumps(config))
    out = subprocess.run(
        ["node", "-e", RENDER, str(MAIN / "scripts" / "lib" / "render.js"), str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert out.returncode == 0, (out.stderr.strip().splitlines() or ["(no stderr)"])[-1]
    result = json.loads(out.stdout)
    assert result["ready"] is True, result["missing"]
    return Path(result["file"]).read_text()


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_the_template_bot_flow_passes_the_ava_its_start_values(tmp_path):
    # Arrange: what voice-enable --input writes, typed from the AVA's own input types
    inputs = {
        "lead_id": {"kind": "string", "value": "1234"},
        "first_name": {"kind": "string", "value": 'Sam "Q"'},
        "language_switched": {"kind": "boolean", "value": False},
        "previous_callbacks": {"kind": "integer", "value": 2},
    }

    # Act
    text = _bot_flow(tmp_path, {"ava_inputs": inputs})

    # Assert: each value is a literal of its own type, under the AVA call's inputs
    call = text[text.index("ver_latestPublished:") : text.index("exitReason:")]
    assert call.split("\n")[1:] == [
        "                    inputs:",
        "                      lead_id:",
        '                        lit: "1234"',
        "                      first_name:",
        '                        lit: "Sam  Q"',
        "                      language_switched:",
        "                        lit: false",
        "                      previous_callbacks:",
        "                        lit: 2",
        "                    ",
    ]


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_the_template_bot_flow_with_no_start_values_passes_none(tmp_path):
    # Act
    text = _bot_flow(tmp_path, {})

    # Assert: as his template had it
    assert "                    inputs: {}\n                    exitReason:" in text


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_a_start_value_under_a_name_that_is_not_a_name_is_refused(tmp_path):
    # Arrange
    (tmp_path / "config.json").write_text(
        json.dumps({"genesys": {"bot_flow": {"ava_inputs": {"a: b": {"value": "x"}}}}})
    )

    # Act
    out = subprocess.run(
        ["node", "-e", RENDER, str(MAIN / "scripts" / "lib" / "render.js"), str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    # Assert
    assert out.returncode != 0 and "is not an AVA input name" in out.stderr


# Edit 7: OpenAI may not have the call's stereo recording ready the moment the call ends. The
# download answered "not ready" (seen 2026-12-11: invalid_request_error, UAT-902) and his client
# gave up after 4.5 s, so the call kept no recording although the same download worked later.
DOWNLOAD = """
const { OpenAiClient } = require(process.argv[1]);
const answers = JSON.parse(process.argv[2]);
const waited = [];
let asked = 0;
const fetchImpl = async () => {
  const [status, body] = answers[Math.min(asked, answers.length - 1)];
  asked += 1;
  const bytes = Buffer.from(body);
  const arrayBuffer = async () =>
    bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length);
  return { ok: status >= 200 && status < 300, status, headers: { get: () => null }, arrayBuffer };
};
const sleep = async (ms) => { waited.push(ms); };
const client = new OpenAiClient({ apiKey: 'sk-test', fetchImpl, sleep });
client.downloadLiveSessionContent('sess_1')
  .then((data) => console.log(JSON.stringify({ got: data.toString(), asked, waited })))
  .catch((error) => console.log(JSON.stringify({ error: error.status, asked, waited })));
"""
NOT_READY = [400, json.dumps({"error": {"type": "invalid_request_error", "message": "not ready"}})]


def _download(answers: list) -> dict:
    out = subprocess.run(
        [
            "node",
            "-e",
            DOWNLOAD,
            str(MAIN / "scripts" / "lib" / "openai-client.js"),
            json.dumps(answers),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert out.returncode == 0, (out.stderr.strip().splitlines() or ["(no stderr)"])[-1]
    return json.loads(out.stdout)


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_a_recording_not_ready_when_the_call_ends_is_fetched_once_it_is():
    # Arrange: three "not ready" answers (a 400 and a 404 among them), then the recording
    answers = [NOT_READY, [404, "{}"], NOT_READY, [200, "RIFF-stereo"]]

    # Act
    got = _download(answers)

    # Assert
    assert got["got"] == "RIFF-stereo"
    assert got["asked"] == 4


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_a_recording_that_never_comes_is_given_up_within_a_minute():
    # Act
    got = _download([NOT_READY])

    # Assert: asked a bounded number of times, then the call is kept without it
    assert got["error"] == 400
    assert 5 <= got["asked"] <= 10
    assert 30_000 <= sum(got["waited"]) <= 60_000


# Edit 8: a call route in a division the credentials cannot see is missing from the route
# listing, so a test number on it looked free and the route create then failed ("already assigned
# to IVRConfig ...", seen 2026-12-11). The number's DID assignment is org-wide and names the route.
HOLDING = """
const { routesHolding } = require(process.argv[1]);
const [routes, dids, failDids] = JSON.parse(process.argv[2]);
const client = { request: async (method, path) => {
  if (path.endsWith('/architect/ivrs')) return { body: { entities: routes } };
  if (failDids) throw new Error('403 missing permission');
  return { body: { entities: dids } };
} };
routesHolding(client, '+442079460120').then((held) => console.log(JSON.stringify(held)));
"""


def _holding(routes: list, dids: list, fail_dids: bool = False) -> list:
    out = subprocess.run(
        [
            "node",
            "-e",
            HOLDING,
            str(MAIN / "scripts" / "lib" / "dialin-setup.js"),
            json.dumps([routes, dids, fail_dids]),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert out.returncode == 0, (out.stderr.strip().splitlines() or ["(no stderr)"])[-1]
    return json.loads(out.stdout)


def _did(owner_id: str, name: str) -> dict:
    return {
        "phoneNumber": "+442079460120",
        "ownerType": "IVR_CONFIG",
        "owner": {"id": owner_id, "name": name},
    }


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_a_number_on_a_route_the_credentials_cannot_see_is_taken():
    # Act: no route listed, but the number's DID is assigned to one
    held = _holding([], [_did("ivr-hidden", "Voice UAT - Someone Else dial-in")])

    # Assert
    assert [route["id"] for route in held] == ["ivr-hidden"]
    assert held[0]["name"] == "Voice UAT - Someone Else dial-in" and held[0]["viaDid"] is True


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_a_route_seen_only_by_its_did_with_no_name_is_never_named_after_its_id():
    held = _holding([], [{**_did("ivr-hidden", ""), "owner": {"id": "ivr-hidden"}}])

    assert held[0]["name"] is None


def test_our_own_route_seen_only_by_its_did_is_ours_and_never_made_twice():
    # Review 2026-12-11: a run whose new route was not listed yet saved no id; the next run sees
    # the route only by its DID and must take it as its own, not swap the number and make another
    setup = (MAIN / "scripts" / "lib" / "dialin-setup.js").read_text()
    assert setup.count("route.viaDid && Boolean(route.name) && route.name === configured(") == 1
    assert setup.count("candidate.viaDid && candidate.name && candidate.name === configured(") == 1
    assert setup.count("'genesys.call_route.name': created.name || name,") == 1


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_a_route_both_listed_and_assigned_is_held_once():
    route = {"id": "ivr-1", "name": "Voice UAT - Mine dial-in", "dnis": ["+442079460120"]}

    held = _holding([route], [_did("ivr-1", "Voice UAT - Mine dial-in")])

    assert [r["id"] for r in held] == ["ivr-1"]


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_a_did_read_that_fails_leaves_the_route_listing_as_it_was():
    assert _holding([], [], fail_dids=True) == []


def test_a_new_route_is_waited_for_like_a_new_flow():
    # Edit 9: the route resolve waits for the route to be listed (seen 2026-12-11: "the org has
    # not listed the route yet", one more attempt and one more yes)
    setup = (MAIN / "scripts" / "lib" / "dialin-setup.js").read_text()
    assert setup.count("await waitFor(async () => (await routesHolding(client, number))[0]") == 1
    assert "calls the AVA test copy" not in setup


ANSWERS = """
const { compileBrief } = require(process.argv[1]);
const uat = JSON.parse(process.argv[2]);
const brief = compileBrief({ uat, policy: {}, suite: { ava: { company: 'Northwind' } }, config: {},
  slot: { slot_id: 's1', testNumber: '+1' } });
console.log(JSON.stringify({ text: brief.instructions || brief.session?.instructions || '',
  wait: brief.schedule.first_speech_timeout_ms }));
"""


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
@pytest.mark.parametrize("answers", [True, False])
def test_the_person_called_does_not_wait_through_a_recorded_notice(answers):
    uat = {"id": "UAT-01", "persona": {"name": "Sam", "opening_line": "Hello?"}, "goal": "g",
           "scenario": "s", "language": "en-US", "assertions": [],
           **({"caller_speaks_first": True} if answers else {})}  # fmt: skip
    script = ANSWERS.replace(
        "config: {}", "config: { genesys: { outbound_greeting: 'Recorded.' } }"
    )

    out = subprocess.run(
        ["node", "-e", script, str(MAIN / "scripts" / "lib" / "briefs.js"), json.dumps(uat)],
        capture_output=True, text=True, timeout=60, check=False,
    )  # fmt: skip

    assert out.returncode == 0, out.stderr[-400:]
    brief = json.loads(out.stdout)
    assert ("wait quietly" in brief["text"]) is not answers
    assert brief["wait"] == (700 if answers else 9000)


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
@pytest.mark.parametrize("answers", [True, False])
def test_the_person_an_outbound_ava_calls_answers_first(answers):
    # Arrange
    uat = {"id": "UAT-01", "persona": {"name": "Sam", "opening_line": "Hello?"}, "goal": "g",
           "scenario": "s", "language": "en-US", "assertions": []}  # fmt: skip
    if answers:
        uat["caller_speaks_first"] = True

    # Act
    out = subprocess.run(
        ["node", "-e", ANSWERS, str(MAIN / "scripts" / "lib" / "briefs.js"), json.dumps(uat)],
        capture_output=True, text=True, timeout=60, check=False,
    )  # fmt: skip

    # Assert
    assert out.returncode == 0, out.stderr[-400:]
    brief = json.loads(out.stdout)
    picked_up = (
        "you picked up: Northwind is calling you. As soon as the call connects, answer with: "
        '"Hello?"'
    )
    if answers:
        assert picked_up in brief["text"] and brief["wait"] == 700
        assert "Wait for the agent to speak first" not in brief["text"]
    else:
        assert picked_up not in brief["text"] and brief["wait"] == 9000
        assert "Wait for the agent to speak first" in brief["text"]


APOLOGIZE = """
const fs = require('fs'), path = require('path'), Module = require('module');
const file = path.resolve(process.argv[1]);
const m = new Module(file);
m.filename = file;
m.paths = Module._nodeModulePaths(path.dirname(file));
m._compile(fs.readFileSync(file, 'utf8') + '\\nmodule.exports.__a = apologyBlocks;', file);
console.log(JSON.stringify(m.exports.__a(JSON.parse(process.argv[2]))));
"""
# His template's own five apologies, as uat-bot.yaml held them before edit 11.
HIS = {
    "APOLOGY_NO_MATCH": 'exp: "MakeCommunication(\\"Sorry.\\")"',
    "APOLOGY_NO_INPUT": 'exp: "MakeCommunication(\\"Sorry, I didn\'t hear you.\\")"',
    "APOLOGY_NO_TO_CONFIRMATION": 'exp: "MakeCommunication(\\"My mistake.\\")"',
    "APOLOGY_CONFIRMATION_NO_MATCH": 'exp: "MakeCommunication(\\"Sorry, please say yes or no.\\")"',
    "APOLOGY_CONFIRMATION_NO_INPUT": (
        'exp: "MakeCommunication(\\"Sorry, I didn\'t hear you. Please say yes or no.\\")"'
    ),
}


RENDER_FILE = MAIN / "scripts" / "lib" / "render.js"


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_the_apologies_are_his_english_unless_the_line_gives_its_own():
    from testing_harness import voice_language

    def blocks(given):
        out = subprocess.run(
            ["node", "-e", APOLOGIZE, str(RENDER_FILE), json.dumps(given)],
            capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip
        assert out.returncode == 0, out.stderr[-400:]
        return json.loads(out.stdout)

    assert blocks(None) == HIS
    french = blocks(voice_language.apologies("fr-CA"))
    assert (
        french["APOLOGY_NO_INPUT"]
        == 'exp: "MakeCommunication(\\"Pardon, je n\'ai pas entendu.\\")"'
    )
    # the keys the tool writes are the ones render.js reads
    render = (MAIN / "scripts" / "lib" / "render.js").read_text()
    for key in voice_language.APOLOGIES["fr"]:
        assert f"['{key}', " in render


END_WORDS = """
const {effectivePolicy} = require(process.argv[1]);
const config = {genesys: {platform_end_phrases: ["Thanks for calling. Goodbye."]}};
const flagged = {genesys: {...config.genesys, end_phrases_are_ava: true}};
const of = (c) => {
  const p = effectivePolicy({id: "UAT-01"}, {}, c);
  return {hangUp: p.platformEndPhrases, judge: p.judgePlatformPhrases};
};
console.log(JSON.stringify({plain: of(config), flagged: of(flagged)}));
"""


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_the_avas_own_end_words_are_its_words_to_the_judge_and_still_end_the_call():
    # Act
    out = subprocess.run(
        ["node", "-e", END_WORDS, str(MAIN / "scripts" / "lib" / "suite.js")],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    # Assert: with the flag this tool writes, the judge is told nothing is the platform's; the
    # caller's hang-up still reads the phrase. Without it, his behaviour is unchanged.
    assert out.returncode == 0, out.stderr
    found = json.loads(out.stdout)
    goodbye = ["Thanks for calling. Goodbye."]
    assert found["flagged"] == {"hangUp": goodbye, "judge": []}
    assert found["plain"] == {"hangUp": goodbye, "judge": goodbye}


UNTRIED = """
const { shouldEscalate } = require(process.argv[1]);
const [kind, verdict] = JSON.parse(process.argv[2]);
const scores = Object.fromEntries(JSON.parse(process.argv[3]).map((k) => [k, 4]));
const uat = { assertions: [{ id: 'A1', kind }], emotional_load: 'neutral' };
const first = { scores, assertions: [{ id: 'A1', kind, verdict }], evaluation_reliable: true };
console.log(JSON.stringify(shouldEscalate(first, { uat, validation: { ok: true } })));
"""


def _untried(kind: str, verdict: str) -> dict:
    out = subprocess.run(
        [
            "node",
            "-e",
            UNTRIED,
            str(MAIN / "scripts" / "lib" / "unified-audio-judge.js"),
            json.dumps([kind, verdict]),
            json.dumps(list(ALL_FOURS)),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(not node_ready(), reason="Node 22 or newer is optional")
def test_a_must_the_first_judge_could_not_exercise_gets_a_second_look():
    assert _untried("must", "not_exercised") == {
        "escalate": True,
        "reasons": ["must_not_exercised"],
    }
    # a should left untried, and a must that passed, are not looked at again
    assert _untried("should", "not_exercised")["escalate"] is False
    assert _untried("must", "pass")["escalate"] is False
