"""The AVA a voice test calls and its golden test set (voice_only, voice_golden): you name an
AVA already in the org by its id (read only, never published, never changed) and hand in a golden
test set; the scan, the setup, the plan and the test read that target. The org and the bundled
CLI are fakes; every id and name is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import copy
import json

import pytest
from voice_kit import (
    AT,
    BOT_FLOW,
    CALL_ROUTE,
    DIVISION_ID,
    ENABLE,
    EVERY_STEP_KEPT,
    IDS,
    INBOUND_FLOW,
    NAMES,
    NO_PERMISSION,
    ORG_ID,
    SCHEMA,
    TRUNK,
    Org_,
    _applied,
    _cli,
    _clone,
    _dry,
    _enable,
    _exported,
    _fake,
    _launch,
    _out,
    _project,
    _project_folder,
    _record,
    _session,
    _set_up,
    _written,
)

from test_voice_setup import BEFORE_ROUTE, CREATE_ROUTE, ROUTE_MADE
from testing_harness import (
    voice_cli,
    voice_config,
    voice_golden,
    voice_only,
    voice_plan,
    voice_setup,
    voice_state,
)
from testing_harness.project import Org, Project
from testing_harness.voice_cli import MAIN, VoiceRefused

AGENT = "bbbbbbbb-0000-4000-8000-0000000000b1"
NAME = "Northwind Appointments"
TOOLS = ("move_visit", "find_visit")
LAST_WORDS = "Thanks for calling. Goodbye."
GOLDEN = {
    "company": "Northwind Clinics",
    "about": "Books, moves and cancels a clinic appointment for the caller.",
    "scenarios": [
        {
            "id": "move",
            "title": "Moves an appointment",
            "caller": ["Hi, I need to move my appointment.", "It is visit V-7, to Friday."],
            "expect": [
                "The agent confirms the new day before the call ends",
                {"tool": "move_visit", "inputs": {"visit": "V-7"}},
                {"neverSays": "4111111"},
            ],
        },
        {
            "id": "person",
            "caller": ["I want to talk to a person."],
            "expect": [{"transfers": True}, "The agent says a person will take the call"],
        },
    ],
}


def _org(**changes) -> Org_:
    """The org's reads of the AVA: its name, its ProductionReady version and its tools."""
    return Org_(**{"live": "4.0", "tools": TOOLS, "name": NAME, **changes})


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    _launch(monkeypatch)


@pytest.fixture
def root(tmp_path) -> Path:
    return _clone(tmp_path)


@pytest.fixture
def folder(tmp_path) -> Path:
    return _project_folder(tmp_path, golden=False)


def _project_file() -> Project:
    return Project(
        id="VOICE-01", brand="Northwind Clinics", orgs={"test": Org(purpose="test", org_id=ORG_ID)}
    )


def _named(tmp_path, org: Org_ | None = None) -> Project:
    session = _session(org or _org(), tmp_path)
    after, _ = voice_only.name(_project_file(), "appointments", session, AGENT, at=AT)
    return after


def _golden_file(folder: Path, data: dict | None = None) -> Path:
    file = voice_golden.path(folder, "appointments")
    file.parent.mkdir(exist_ok=True)
    file.write_text(json.dumps(GOLDEN if data is None else data))
    return file


# --- the target ---------------------------------------------------------------------------------


def test_naming_an_ava_records_what_a_call_reaches_and_reads_only(tmp_path):
    org = _org(inputs={"visit_id": "string", "returning": "boolean"})

    after, lines = voice_only.name(
        _project_file(), "appointments", _session(org, tmp_path), AGENT, at=AT
    )

    held = voice_only.target(after, "appointments", "test").evidence
    assert held == {
        "agentId": AGENT,
        "agentName": NAME,
        "version": "4.0",
        "tools": ["find_visit", "move_visit"],
        "endPhrases": [LAST_WORDS, "Please hold while I transfer you."],
        "orgId": ORG_ID,
        "inputs": {"visit_id": "string", "returning": "boolean"},
        "callerInputs": {},
        "published": "2026-12-08",
        "about": "",
        "language": "en-US",
        "direction": "inbound",
    }
    assert set(org.calls) == {"get_ava", "get_latest_published_version"}
    assert "its start values: visit_id (string), returning (boolean)" in lines[2]
    assert "ProductionReady version 4.0" in lines[0] and "was not changed" in lines[-1]
    assert "its tools: find_visit, move_visit" in lines[1]
    assert any("runs these tools for real" in line for line in lines)
    assert after.avas == {"appointments": NAME}


def test_an_ava_with_no_production_ready_version_is_refused_and_never_published(tmp_path):
    org = _org(live=None)

    with pytest.raises(VoiceRefused, match="no ProductionReady version"):
        voice_only.name(_project_file(), "appointments", _session(org, tmp_path), AGENT, at=AT)

    assert org.calls == ["get_ava", "get_ava"]  # the AVA and its pointer: no version, no write


def test_a_key_with_no_ava_named_has_no_target_and_says_how_to_name_one():
    project = _project_file().with_ava("appointments", NAME)

    assert voice_only.target(project, "appointments", "test") is None
    assert voice_only.target(_project_file(), "appointments", "test") is None
    with pytest.raises(VoiceRefused, match="voice-target --ava appointments --org test"):
        voice_only.required(project, "appointments", "test")
    ok, line, facts = voice_only.line_check(project, "appointments", "test")
    assert not ok and line.startswith("missing: an AVA to call") and facts == {}


def test_a_changed_ava_refuses_the_test_until_it_is_named_again(tmp_path):
    named = _named(tmp_path)

    voice_only.check_current(named, "appointments", _session(_org(), tmp_path))  # unchanged
    with pytest.raises(VoiceRefused, match="version 4.0 then, version 5.0 now"):
        voice_only.check_current(named, "appointments", _session(_org(live="5.0"), tmp_path))
    with pytest.raises(VoiceRefused, match="Nothing was dialled"):
        voice_only.check_current(named, "appointments", _session(_org(tools=("x",)), tmp_path))
    with pytest.raises(VoiceRefused, match="no ProductionReady version now"):
        voice_only.check_current(named, "appointments", _session(_org(live=None), tmp_path))


def test_naming_it_again_makes_the_new_version_the_one_a_test_reads(tmp_path):
    named = _named(tmp_path)
    later = _session(_org(live="5.0"), tmp_path)

    again, _ = voice_only.name(named, "appointments", later, AGENT, at=AT)

    assert voice_only.target(again, "appointments", "test").evidence["version"] == "5.0"
    voice_only.check_current(again, "appointments", later)


def test_a_key_cannot_be_pointed_at_another_ava_while_its_test_line_is_on(tmp_path):
    named = _named(tmp_path)
    session = _session(_org(), tmp_path)
    on, _ = voice_state.append(
        named,
        "appointments",
        session,
        at=AT,
        stage=voice_state.VOICE_SETUP_STAGE,
        passed=True,
        evidence={"objects": {"botFlow": "f-1"}, "created": ["botFlow"]},
    )
    other = "cccccccc-0000-4000-8000-0000000000c1"

    with pytest.raises(VoiceRefused, match="would test the wrong one"):
        voice_only.name(on, "appointments", session, other, at=AT)
    voice_only.name(on, "appointments", session, AGENT, at=AT)  # the same AVA again is fine


def _after_setup(named, session, *, passed: bool, evidence: dict):
    after, _ = voice_state.append(
        named,
        "appointments",
        session,
        at=AT,
        stage=voice_state.VOICE_SETUP_STAGE,
        passed=passed,
        evidence=evidence,
    )
    return after


def test_a_failed_setup_that_made_part_of_the_line_holds_the_key_to_its_ava(tmp_path):
    # Arrange: a setup that failed after it made the bot flow, which calls the AVA named first
    named = _named(tmp_path)
    session = _session(_org(), tmp_path)
    failed = _after_setup(
        named, session, passed=False, evidence={"objects": {"botFlow": "f-1"}, "created": []}
    )
    other = "cccccccc-0000-4000-8000-0000000000c1"

    # Act, Assert
    with pytest.raises(VoiceRefused, match="was made for that AVA"):
        voice_only.name(failed, "appointments", session, other, at=AT)


def test_a_setup_that_made_nothing_leaves_the_key_free_to_name_another_ava(tmp_path):
    named = _named(tmp_path)
    session = _session(_org(), tmp_path)
    refused = _after_setup(
        named, session, passed=False, evidence={"objects": {"botFlow": None}, "created": []}
    )
    other = "cccccccc-0000-4000-8000-0000000000c1"

    after, _ = voice_only.name(refused, "appointments", session, other, at=AT)

    assert voice_only.target(after, "appointments", "test").evidence["agentId"] == other


# --- the golden test set ------------------------------------------------------------------------


def test_a_test_set_names_every_problem_in_one_pass():
    bad = {"company": " ", "scenarios": [{"id": "a b", "caller": [], "expect": [{"tool": 3}]}]}

    with pytest.raises(ValueError) as refused:
        voice_golden.parse(bad)

    said = str(refused.value)
    for part in ("company", "about", "id is letters", "caller is what the caller says", "tool is"):
        assert part in said


def test_a_scenario_id_used_twice_is_refused():
    twice = {**GOLDEN, "scenarios": [GOLDEN["scenarios"][1], GOLDEN["scenarios"][1]]}

    with pytest.raises(ValueError, match="scenario id person is used twice"):
        voice_golden.parse(twice)


@pytest.mark.parametrize(
    ("where", "text", "found"),
    [
        ("caller", "My card is 4111 1111 1111 1111, expiry 12 25.", "a payment card number"),
        ("caller", "It is 4111-1111-1111-1111.", "a payment card number"),
        ("caller", "Pay from DE89 3704 0044 0532 0130 00 please.", "a bank account number (IBAN)"),
        ("says", "4111111111111111", "a payment card number"),
        ("input", "GB82WEST12345698765432", "a bank account number (IBAN)"),
    ],
)
def test_a_real_card_or_account_number_in_a_test_set_is_refused_naming_where(where, text, found):
    held = copy.deepcopy(GOLDEN)
    scenario = held["scenarios"][0]
    if where == "caller":
        scenario["caller"].append(text)
    elif where == "says":
        scenario["expect"].append({"says": text})
    else:
        scenario["expect"][1]["inputs"]["visit"] = text

    with pytest.raises(ValueError) as refused:
        voice_golden.parse(held)

    said = str(refused.value)
    assert f"scenario move, {'caller line 3' if where == 'caller' else 'expect'}" in said
    assert f"it holds what reads as {found}" in said
    assert "never holds a real card or account number" in said
    assert text not in said  # the number itself is never printed back


@pytest.mark.parametrize(
    "text",
    [
        "It is visit V-7, to Friday.",
        "My order number is 4111111111111112.",  # sixteen digits that fail the card check
        "Call me on 555 0100 or 555 0199.",
        "My reference is TT80412 and my code is 0000 0000 0000 0000.",
        "The agent does not say 4111111",
    ],
)
def test_made_up_values_are_not_taken_for_a_real_number(text):
    assert voice_golden.looks_real(text) is None


def test_the_suite_keeps_each_sentence_in_its_place_citing_its_own_rule():
    golden = voice_golden.parse(GOLDEN)

    text, uats, suite_file = voice_golden.suite(
        golden, ["move_visit", "find_visit"], slug="appointments", ava_name=NAME
    )

    move = next(uat for uat in uats if uat["id"] == "UAT-01")
    assert move["title"] == "Moves an appointment"
    assert [a["id"] for a in move["assertions"]] == ["A1", "A2", "A3"]
    assert move["assertions"][0]["text"] == "The agent confirms the new day before the call ends"
    assert move["assertions"][0]["evidence"] == "transcript"
    assert "move_visit" in move["assertions"][1]["text"]
    rules = {a["rule_refs"][0] for uat in uats[:2] for a in uat["assertions"]}
    assert all(f"**{rule}**" in text for rule in rules) and len(rules) == 5
    assert text.splitlines()[0] == "# Rules derived from the golden test set"
    assert suite_file["ava"]["company"] == "Northwind Clinics"
    assert suite_file["uats"] == [uat["id"] for uat in uats]


def test_the_voice_only_extras_carry_the_sentences_with_their_own_check_last():
    golden = voice_golden.parse(GOLDEN)

    _, uats, _ = voice_golden.suite(golden, ["move_visit"], slug="appointments", ava_name=NAME)

    quiet = next(uat for uat in uats if uat["id"] == "UAT-901")
    texts = [a["text"] for a in quiet["assertions"]]
    assert texts[0] == "The agent confirms the new day before the call ends"
    assert "re-prompts" in texts[-1] and quiet["title"] == "Caller goes quiet"
    assert [a["id"] for a in quiet["assertions"]] == ["A1", "A2", "A3", "A4"]


def test_a_tool_the_ava_does_not_hold_is_refused_naming_its_tools():
    golden = voice_golden.parse(GOLDEN)

    with pytest.raises(VoiceRefused, match="move: move_visit.*its tools are find_visit"):
        voice_golden.suite(golden, ["find_visit"], slug="appointments", ava_name=NAME)


def test_the_listing_says_how_each_thing_is_checked():
    golden = voice_golden.parse(GOLDEN)

    lines = voice_golden.listing(golden, ["move_visit"])

    assert lines[0] == "golden test set: 2 scenarios"
    assert "    judged from the call: The agent confirms the new day before the call ends" in lines
    assert any(line.startswith("    checked: The agent uses move_visit") for line in lines)
    # each check reads as the test applies it: the suite's own assertion, word for word
    _, uats, _ = voice_golden.suite(golden, ["move_visit"], slug="appointments", ava_name=NAME)
    applied = [claim["text"] for uat in uats[:2] for claim in uat["assertions"]]
    read_back = [
        line.split(": ", 1)[1] for line in lines if line.startswith(("    checked", "    judged"))
    ]
    assert read_back == applied
    assert any("made after the caller has said what their script holds" in line for line in lines)


# --- the scan, the setup and the plan read the target -------------------------------------------


def test_the_scan_names_the_ava_and_a_test_line_of_its_own(tmp_path, folder, root):
    named = _named(tmp_path)
    fake = _fake(folder)

    session = _session(_org(), tmp_path)
    ready, lines, facts = voice_setup.scan(
        named, "appointments", session, fake, root=root, site=None
    )

    assert ready, lines
    assert any(f"calls {NAME} ({AGENT})" in line for line in lines)
    assert any(f"Voice UAT (standalone) - {NAME} Bot" in line for line in lines)
    assert any("made from the bundled template" in line for line in lines)
    assert "The AVA and its own line are not changed." in lines
    assert facts["target"]["agentId"] == AGENT
    assert fake.confirmed() == []  # the scan writes nothing


def test_enabling_makes_a_template_line_to_the_ava_itself_and_copies_no_flow(
    tmp_path, folder, root
):
    named = _named(tmp_path)
    fake = _fake(folder, dict(ENABLE))

    after, lines = _enable(named, fake, root, folder, tmp_path, ava="appointments")

    config = voice_state.read_config(
        voice_state.suite_dir(folder / voice_cli.WORKSPACE, "appointments")
    )
    genesys = config["genesys"]
    assert config["ava"]["agent_id"] == AGENT and config["ava"]["mode"] == "direct"
    assert genesys["bot_flow"]["source"] == "template"
    assert genesys["bot_flow"]["name"].startswith("Voice UAT (standalone) - ")
    assert genesys["inbound_flow"]["name"].startswith("Voice UAT (standalone) - ")
    assert genesys["call_route"]["name"].startswith("Voice UAT (standalone) - ")
    assert genesys["division"]["name"] == "Home"
    assert genesys["platform_end_phrases"][0] == LAST_WORDS
    assert not any(command == "flow-export" for _, command, _ in fake.calls)
    assert ("--ava-name", NAME) in [
        (args[i], args[i + 1])
        for _, c, args in fake.calls
        if c == "init"
        for i in range(len(args) - 1)
    ]
    assert voice_state.enabled(after, "appointments", "test") is not None
    assert lines[0].startswith("Voice setup attempt 1 for appointments in test: pass")


def test_the_flow_division_the_credentials_file_names_is_the_lines(monkeypatch):
    monkeypatch.setenv(voice_only.FLOW_DIVISION, " Voice Sandbox ")

    assert voice_only.division() == {"id": None, "name": "Voice Sandbox"}


def test_the_shared_objects_keep_their_names_and_the_three_own_ones_say_standalone():
    names = voice_only.planned_names(NAME)

    assert names[TRUNK] == "Voice UAT - OpenAI dial-in" and names[SCHEMA] == "Voice UAT Evaluation"
    assert names[BOT_FLOW] == f"Voice UAT (standalone) - {NAME} Bot"
    assert names[INBOUND_FLOW].startswith("Voice UAT (standalone) - ")
    assert names[CALL_ROUTE].startswith("Voice UAT (standalone) - ")


LONG = "AXL - Healthcare - Appointment Reschedule"  # 41 characters: init cuts it mid-word


def _facts() -> dict:
    return {
        "target": {"agentId": AGENT, "agentName": LONG, "endPhrases": []},
        "orgName": "Example Test Org",
        "site": {"id": "site-1", "name": "Main Site"},
    }


def _line_config(held: dict, tmp_path) -> dict:
    return voice_only.config(held, _facts(), _session(Org_(), tmp_path))


def _cleaned_line_only(project: Project) -> Project:
    return _record(project, voice_state.VOICE_CLEANUP_STAGE, status="pass", ava="orders",
                   summary="Test line removed", scope="line", deletedIds=[IDS[k] for k in
                   (BOT_FLOW, INBOUND_FLOW, CALL_ROUTE)])  # fmt: skip


def _init_config(**ids) -> dict:
    names = voice_config.init_names(LONG)
    blocks = {"bot_flow": BOT_FLOW, "inbound_flow": INBOUND_FLOW, "call_route": CALL_ROUTE}
    return {
        "ava": {"name": LONG},
        "genesys": {
            block: {"id": ids.get(block), "name": names[key]} for block, key in blocks.items()
        },
    }


def test_a_new_template_line_is_named_after_the_whole_ava_name(tmp_path):
    # Act: config.json as the bundled init wrote it, its names cut at 40 characters
    filled = _line_config(_init_config(), tmp_path)

    # Assert
    genesys = filled["genesys"]
    assert genesys["bot_flow"]["name"] == f"Voice UAT (standalone) - {LONG} Bot"
    assert genesys["inbound_flow"]["name"] == f"Voice UAT (standalone) - {LONG} Inbound (dial-in)"
    assert genesys["call_route"]["name"] == f"Voice UAT (standalone) - {LONG} dial-in"


def test_a_line_already_made_keeps_its_names_so_setup_finds_it_again(tmp_path):
    # Arrange: a line made before, under the cut names; setup finds its bot flow by name
    held = _init_config(bot_flow="bot-1", inbound_flow="in-1", call_route="route-1")

    # Act
    filled = _line_config(held, tmp_path)

    # Assert
    cut = voice_only.planned_names(LONG[:40])
    for block, key in (("bot_flow", BOT_FLOW), ("inbound_flow", INBOUND_FLOW),
                       ("call_route", CALL_ROUTE)):  # fmt: skip
        assert filled["genesys"][block]["name"] == cut[key]


def test_a_half_made_line_keeps_its_names_after_its_ids_were_cleared(tmp_path):
    # Arrange: an earlier attempt made the bot flow under init's cut name and failed later; a
    # second attempt was refused after enable cleared config.json's bot flow id, so only the
    # project's record still says the flow exists (review, 2026-12-11)
    cut = voice_only.planned_names(LONG[:40])
    project = _set_up(
        _project(), "fail", created=(BOT_FLOW,), objects={BOT_FLOW: "bot-1"},
        names={**NAMES, BOT_FLOW: cut[BOT_FLOW]},
    )  # fmt: skip
    made = voice_state.made_names(project, "orders", "test")

    # Act
    filled = voice_only.config(_init_config(), {**_facts(), "made": made},
                               _session(Org_(), tmp_path))  # fmt: skip

    # Assert: the bot flow keeps the name the setup finds it by; what is new gets the whole name
    assert made == {BOT_FLOW: cut[BOT_FLOW]}
    assert filled["genesys"]["bot_flow"]["name"] == cut[BOT_FLOW]
    assert (
        filled["genesys"]["inbound_flow"]["name"]
        == f"Voice UAT (standalone) - {LONG} Inbound (dial-in)"
    )


def test_what_a_cleanup_removed_is_no_longer_held_to_its_old_name():
    # Arrange: a line made, then removed with --line-only
    project = _cleaned_line_only(_set_up(_project()))

    # Assert
    assert voice_state.made_names(project, "orders", "test") == {}


def _on(tmp_path, folder, root) -> Project:
    after, _ = _enable(
        _named(tmp_path), _fake(folder, dict(ENABLE)), root, folder, tmp_path, ava="appointments"
    )
    return after


def test_a_plan_plays_the_golden_test_set_at_the_version_callers_reach(tmp_path, folder, root):
    on = _on(tmp_path, folder, root)
    _golden_file(folder)

    plan = voice_plan.planned(
        on, "appointments", "test", workspace=folder / voice_cli.WORKSPACE, only=None, attempts=1
    )

    assert plan.version == "4.0" and not plan.edited
    assert [s["id"] for s in plan.scenarios] == ["UAT-01", "UAT-02", "UAT-901", "UAT-902"]
    assert plan.calls == ("UAT-01", "UAT-02", "UAT-901", "UAT-902")


def test_a_plan_with_no_test_set_says_how_to_record_one(tmp_path, folder, root):
    on = _on(tmp_path, folder, root)

    with pytest.raises(VoiceRefused, match="no golden test set at .*voice-golden"):
        voice_plan.planned(
            on,
            "appointments",
            "test",
            workspace=folder / voice_cli.WORKSPACE,
            only=None,
            attempts=1,
        )


def test_a_plan_before_voice_testing_is_on_says_how_to_turn_it_on(tmp_path, folder):
    with pytest.raises(VoiceRefused, match="voice testing is not on .* voice-enable --ava"):
        voice_plan.planned(
            _named(tmp_path), "appointments", "test", workspace=folder / voice_cli.WORKSPACE,
            only=None, attempts=1,
        )  # fmt: skip


def test_a_plan_for_a_key_with_no_ava_named_says_how_to_name_one(tmp_path, folder):
    project = _project_file().with_ava("appointments", NAME)

    with pytest.raises(VoiceRefused, match="no AVA is named for appointments in test"):
        voice_plan.planned(
            project, "appointments", "test", workspace=folder / voice_cli.WORKSPACE,
            only=None, attempts=1,
        )  # fmt: skip


# --- the commands -------------------------------------------------------------------------------


def _run(monkeypatch, tmp_path, folder, root, org, *argv, project=None) -> int:
    return _cli(monkeypatch, tmp_path, folder, root, project, None, *argv, org=org)


def test_the_commands_name_the_ava_and_keep_the_test_set(
    monkeypatch, tmp_path, folder, root, capsys
):
    org = _org()
    aim = ("voice-target", "--ava", "appointments", "--org", "test", "--agent-id", AGENT)
    assert _run(monkeypatch, tmp_path, folder, root, org, *aim, project=_project_file()) == 0
    said = _out(capsys)
    assert f"is {NAME} ({AGENT})" in said and "record 1: Voice target pass" in said
    handed = tmp_path / "from-the-customer.json"
    handed.write_text(json.dumps(GOLDEN))

    code = _run(
        monkeypatch, tmp_path, folder, root, org, "voice-golden", "--ava", "appointments",
        "--org", "test", "--from", str(handed),
    )  # fmt: skip

    assert code == 0 and "golden test set: 2 scenarios" in _out(capsys)
    assert json.loads(voice_golden.path(folder, "appointments").read_text()) == GOLDEN
    written = _written(folder)
    assert voice_only.target(written, "appointments", "test") is not None
    assert written.avas == {"appointments": NAME}
    assert len(written.records) == 1  # voice-golden writes no record


def test_a_test_set_that_names_an_unknown_tool_is_not_kept(
    monkeypatch, tmp_path, folder, root, capsys
):
    named = _named(tmp_path, _org(tools=()))
    handed = tmp_path / "set.json"
    handed.write_text(json.dumps(GOLDEN))

    code = _run(
        monkeypatch, tmp_path, folder, root, _org(tools=()), "voice-golden", "--ava",
        "appointments", "--org", "test", "--from", str(handed), project=named,
    )  # fmt: skip

    assert code == 2 and "does not hold" in _out(capsys)
    assert not voice_golden.path(folder, "appointments").exists()


def test_a_test_set_holding_a_card_number_is_not_kept(monkeypatch, tmp_path, folder, root, capsys):
    held = copy.deepcopy(GOLDEN)
    held["scenarios"][0]["caller"].append("My card is 4111 1111 1111 1111.")
    handed = tmp_path / "set.json"
    handed.write_text(json.dumps(held))

    code = _run(
        monkeypatch, tmp_path, folder, root, _org(), "voice-golden", "--ava", "appointments",
        "--org", "test", "--from", str(handed), project=_named(tmp_path),
    )  # fmt: skip

    assert code == 2 and "a payment card number" in _out(capsys)
    assert not voice_golden.path(folder, "appointments").exists()


def test_a_production_org_is_refused_before_the_org_is_read(
    monkeypatch, tmp_path, folder, root, capsys
):
    file = Project(
        id="VOICE-01",
        brand="Northwind Clinics",
        orgs={"prod": Org(purpose="production", org_id=ORG_ID)},
    )
    org = _org()

    code = _run(
        monkeypatch, tmp_path, folder, root, org, "voice-target", "--ava", "appointments",
        "--org", "prod", "--agent-id", AGENT, project=file,
    )  # fmt: skip

    assert code == 2 and "org 'prod' is a production org" in _out(capsys)
    assert org.calls == [] and _written(folder).records == ()


def test_a_route_stop_reads_the_division_from_the_inbound_flow_the_setup_made(
    tmp_path, folder, root
):
    listed = _dry(**dict.fromkeys(BEFORE_ROUTE, "ok"), call_route="reuse")
    runs = [_dry(), _applied("call_route", NO_PERMISSION), listed, _applied(**EVERY_STEP_KEPT)]
    made = _exported(IDS[INBOUND_FLOW], "the inbound flow")
    answers = {
        **ENABLE,
        (MAIN, "dialin-setup"): runs,
        CREATE_ROUTE: ROUTE_MADE,
        ("gc-architect", "flow-export"): made,
    }
    fake = _fake(folder, answers)

    after, _ = _enable(_named(tmp_path), fake, root, folder, tmp_path, [], ava="appointments")

    [export] = fake.args_of("gc-architect", "flow-export")
    [route] = fake.args_of("gc-call-routing", "create-route")
    assert export[:2] == ("--flow-id", IDS[INBOUND_FLOW])
    assert route[route.index("--division-id") + 1] == DIVISION_ID
    assert after.records[-1].status == "pass"
