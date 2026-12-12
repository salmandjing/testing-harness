"""The language a voice test is in (voice_language): named once with voice-target --language, it
sets the test line's flows, every caller and the judge. The org and the bundled CLI are fakes;
every id and name is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
import re

import pytest
from voice_kit import AT, ENABLE, _clone, _enable, _fake, _project_folder, _session

from test_voice_only import (
    AGENT,
    GOLDEN,
    NAME,
    _facts,
    _golden_file,
    _init_config,
    _org,
    _project_file,
)
from testing_harness import (
    voice_cli,
    voice_golden,
    voice_language,
    voice_only,
    voice_plan,
    voice_state,
)
from testing_harness.voice_cli import VoiceRefused

LANGUAGES_JS = (
    Path(__file__).resolve().parents[1]
    / "vendor/voice-uat/aux-ava-voice-tests/scripts/lib/languages.js"
)


# --- the tag ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "tag"),
    [("fr-CA", "fr-CA"), ("fr-ca", "fr-CA"), ("JA_jp", "ja-JP"), (" en-GB ", "en-GB")],
)
def test_a_language_is_kept_as_a_language_and_a_region(given, tag):
    assert voice_language.parse(given) == tag


@pytest.mark.parametrize("given", ["", "fr", "French", "fr-CA-x", "fra-CA", "fr CA"])
def test_a_language_without_a_region_is_refused_saying_how_to_give_it(given):
    with pytest.raises(voice_language.LanguageRefused, match="a language and a region"):
        voice_language.parse(given)


def test_a_language_the_caller_model_does_not_speak_is_refused():
    with pytest.raises(voice_language.LanguageRefused, match="does not speak this language"):
        voice_language.parse("am-ET")  # Amharic: not among the caller model's 57


def test_the_spoken_languages_are_the_bundled_clis_own():
    # Arrange: the bundled CLI's OPENAI_SUPPORTED list, read as text
    text = LANGUAGES_JS.read_text(encoding="utf-8")
    block = re.search(r"const OPENAI_SUPPORTED = Object\.freeze\(\[(.*?)\]\);", text, re.S)

    # Act
    listed = dict(re.findall(r"code: '([a-z]+)', name: '([^']+)'", block.group(1)))

    # Assert
    assert listed == voice_language.SPOKEN
    assert len(listed) == 57


def test_only_us_english_is_proven_and_the_line_takes_the_tag_in_lower_case():
    assert voice_language.unproven("en-US") is None
    assert "French (fr-CA) is unproven here" in voice_language.unproven("fr-CA")
    assert voice_language.line("fr-CA") == "fr-ca"
    assert voice_language.held({}) == "en-US"
    assert voice_language.held({"language": "ja-JP"}) == "ja-JP"


# --- naming the AVA -----------------------------------------------------------------------------


def _named(tmp_path, project=None, *, language=None):
    session = _session(_org(), tmp_path)
    return voice_only.name(
        project or _project_file(), "appointments", session, AGENT, at=AT, language=language
    )


def _evidence(project):
    return voice_only.target(project, "appointments", "test").evidence


def test_naming_an_ava_with_a_language_records_it_and_says_it_is_unproven(tmp_path):
    after, lines = _named(tmp_path, language="fr-ca")

    assert _evidence(after)["language"] == "fr-CA"
    said = [line.strip() for line in lines]
    assert (
        "callers speak French (fr-CA): the test line, the caller and the judge all use it" in said
    )
    assert any(line.startswith("French (fr-CA) is unproven here") for line in said)


def test_naming_an_ava_without_a_language_says_english_and_how_to_name_another(tmp_path):
    after, lines = _named(tmp_path)

    assert _evidence(after)["language"] == "en-US"
    assert any("callers speak English (en-US)" in line and "--language" in line for line in lines)
    assert not any("unproven" in line for line in lines)


def test_naming_the_ava_again_without_a_language_keeps_the_one_named_before(tmp_path):
    first, _ = _named(tmp_path, language="ja-JP")

    again, _ = _named(tmp_path, first)

    assert _evidence(again)["language"] == "ja-JP"


def test_a_language_that_is_refused_writes_nothing(tmp_path):
    project = _project_file()

    with pytest.raises(VoiceRefused, match="a language and a region.*Nothing was read"):
        _named(tmp_path, project, language="French")


def _line_on(project, tmp_path, *, passed=True, line=None):
    evidence = {"objects": {"botFlow": "f-1"}, "created": ["botFlow"]}
    on, _ = voice_state.append(
        project,
        "appointments",
        _session(_org(), tmp_path),
        at=AT,
        stage=voice_state.VOICE_SETUP_STAGE,
        passed=passed,
        evidence=evidence if line is None else {**evidence, "line": line},
    )
    return on


def _cleaned(project, tmp_path, *, passed=True, line_only=False):
    after, _ = voice_state.append(
        project,
        "appointments",
        _session(_org(), tmp_path),
        at=AT,
        stage=voice_state.VOICE_CLEANUP_STAGE,
        passed=passed,
        evidence={"scope": voice_state.LINE_SCOPE} if line_only else {},
    )
    return after


def test_another_language_is_refused_while_the_test_line_is_on(tmp_path):
    named, _ = _named(tmp_path, language="fr-CA")
    on = _line_on(named, tmp_path)

    with pytest.raises(VoiceRefused, match=r"made in French \(fr-CA\).*--line-only"):
        _named(tmp_path, on, language="en-CA")
    _named(tmp_path, on, language="fr-CA")  # the same language again is fine
    _named(tmp_path, on)  # and so is leaving it out


def test_a_line_made_before_languages_counts_as_us_english(tmp_path):
    named, _ = _named(tmp_path)
    on = _line_on(named, tmp_path)

    with pytest.raises(VoiceRefused, match=r"made in English \(en-US\)"):
        _named(tmp_path, on, language="fr-CA")


# --- the line -----------------------------------------------------------------------------------


def test_the_template_line_takes_the_targets_language(tmp_path):
    facts = _facts()
    facts["target"] = {**facts["target"], "language": "fr-CA"}

    filled = voice_only.config(_init_config(), facts, _session(_org(), tmp_path))

    assert filled["genesys"]["language"] == "fr-ca"


def test_a_target_named_before_languages_gets_a_us_english_line(tmp_path):
    filled = voice_only.config(_init_config(), _facts(), _session(_org(), tmp_path))

    assert filled["genesys"]["language"] == "en-us"


def test_the_scan_names_the_lines_language_and_marks_it_unproven(tmp_path):
    named, _ = _named(tmp_path, language="ja-JP")

    ok, text, _ = voice_only.line_check(named, "appointments", "test")

    assert ok
    assert "from the bundled template, in Japanese (ja-JP) (unproven" in text


# --- the suite: every caller and the judge ------------------------------------------------------


def _suite(language):
    golden = voice_golden.parse(GOLDEN)
    return voice_golden.suite(
        golden, ["move_visit", "find_visit"], slug="appointments", ava_name=NAME, language=language
    )


def test_every_caller_and_the_suite_speak_the_language():
    _, uats, suite_file = _suite("fr-CA")

    assert suite_file["ava"]["language"] == "fr-CA"
    assert {uat["language"] for uat in uats} == {"fr-CA"}


def test_another_language_keeps_only_the_silent_caller_among_the_extras():
    _, uats, suite_file = _suite("fr-CA")

    extras = [uat["id"] for uat in uats if uat["source"].get("extra")]
    assert extras == ["UAT-901"]
    assert suite_file["uats"] == [uat["id"] for uat in uats]


def test_any_english_keeps_every_extra_in_its_own_english():
    _, english, _ = _suite("en-US")
    _, british, _ = _suite("en-GB")

    assert [uat["id"] for uat in british] == [uat["id"] for uat in english]
    assert "UAT-902" in [uat["id"] for uat in british]
    assert {uat["language"] for uat in british} == {"en-GB"}


def test_the_refusal_holds_after_a_failed_setup_or_a_failed_cleanup(tmp_path):
    # Arrange: either may have left the line's flows in the org, made in English
    named, _ = _named(tmp_path)
    failed_setup = _line_on(named, tmp_path, passed=False)
    failed_cleanup = _cleaned(_line_on(named, tmp_path), tmp_path, passed=False)

    # Act / Assert
    for project in (failed_setup, failed_cleanup):
        with pytest.raises(VoiceRefused, match=r"made in English \(en-US\)"):
            _named(tmp_path, project, language="fr-CA")


@pytest.mark.parametrize("line_only", [True, False])
def test_a_passing_cleanup_lets_another_language_be_named(tmp_path, line_only):
    named, _ = _named(tmp_path)
    cleaned = _cleaned(_line_on(named, tmp_path), tmp_path, line_only=line_only)

    after, _ = _named(tmp_path, cleaned, language="fr-CA")

    assert _evidence(after)["language"] == "fr-CA"


def test_a_line_through_the_orgs_own_flows_keeps_their_language_so_none_is_refused(tmp_path):
    named, _ = _named(tmp_path)
    line = {"existing": True, "inboundFlowId": "in-9", "botFlowId": "bot-9"}
    on = _line_on(named, tmp_path, line=line)

    after, _ = _named(tmp_path, on, language="fr-CA")

    assert _evidence(after)["language"] == "fr-CA"


def test_a_line_through_the_orgs_own_flows_carries_the_language_for_the_judge(tmp_path):
    facts = {
        **_facts(),
        "line": {
            "inboundFlowId": "in-9",
            "inboundFlowName": "Main Line",
            "botFlowId": "bot-9",
            "botFlowName": "Main Bot",
        },
    }
    facts["target"] = {**facts["target"], "language": "ja-JP"}

    filled = voice_only.existing_config(_init_config(), facts, _session(_org(), tmp_path))

    assert filled["genesys"]["language"] == "ja-jp"


# --- what a run plays ---------------------------------------------------------------------------


@pytest.fixture
def root(tmp_path) -> Path:
    return _clone(tmp_path)


@pytest.fixture
def folder(tmp_path) -> Path:
    return _project_folder(tmp_path, golden=False)


def _french_and_on(tmp_path, folder, root):
    named, _ = _named(tmp_path, language="fr-CA")
    on, _ = _enable(named, _fake(folder, dict(ENABLE)), root, folder, tmp_path, ava="appointments")
    _golden_file(folder)
    return on


def _plan(project, folder):
    workspace = folder / voice_cli.WORKSPACE
    return voice_plan.planned(
        project, "appointments", "test", workspace=workspace, only=None, attempts=1
    )


def test_a_plan_plays_the_test_set_in_the_targets_language(tmp_path, folder, root):
    on = _french_and_on(tmp_path, folder, root)

    plan = _plan(on, folder)

    assert [s["id"] for s in plan.scenarios] == ["UAT-01", "UAT-02", "UAT-901"]
    assert {s["language"] for s in plan.scenarios} == {"fr-CA"}
    assert plan.generated[2]["ava"]["language"] == "fr-CA"


def test_an_edited_suite_in_another_language_than_the_targets_is_refused(tmp_path, folder, root):
    # Arrange: a run writes the French suite; then a scenario is edited to English by hand
    on = _french_and_on(tmp_path, folder, root)
    workspace = folder / voice_cli.WORKSPACE
    plan = _plan(on, folder)
    voice_plan.write_suite(plan, "appointments", workspace=workspace, max_call_seconds=180)
    path = voice_state.suite_dir(workspace, "appointments") / "uats" / "UAT-01.json"
    edited = {**json.loads(path.read_text()), "language": "en-US"}
    path.write_text(json.dumps(edited))

    # Act / Assert
    with pytest.raises(VoiceRefused, match="are in en-US, fr-CA, but the AVA is named in fr-CA"):
        _plan(on, folder)
