"""The bundled voice CLI's config.json as voice-enable fills and reads it (voice_config): every
field the dial-in path needs, set from the project and the line's flows, the rest of the file kept
as `init` wrote it; and the six org objects' ids and names read from where the bundled code saves
them. The config is shaped like the bundled template and a real config after enabling; every id,
name and voice in it is invented."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "voice"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import copy

from testing_harness import voice_cli, voice_config
from testing_harness.voice_config import (
    BOT_FLOW,
    CALL_ROUTE,
    DID_POOL,
    INBOUND_FLOW,
    OBJECTS,
    SCHEMA,
    TRUNK,
    LineSettings,
)

# What `init` writes (templates/voice-uat-config.example.json after init), trimmed to the blocks
# this module reads or writes, with two keys of the bundled code's own that must survive.
INIT = {
    "schema_version": 1,
    "tester": {"vendor": "openai", "model": "gpt-live-1.1", "mode": "dial_in"},
    "ava": {
        "slug": "orders",
        "name": "Acme Orders",
        "agent_id": "<production AVA id>",
        "mode": "test_copy",
        "test_copy": {"name": "Acme Orders - Voice UAT", "agent_id": None},
        "voice_profile": "standard",
        "timezone": None,
    },
    "genesys": {
        "mcp_server": "<harness entry name>",
        "mcp_config": None,
        "org_id": "<org id confirmed with whoami>",
        "org_name": "<org name>",
        "division": {"id": "<division id>", "name": "Home"},
        "site": {"id": "<site id>", "name": "<site name>"},
        "language": "en-us",
        "tts": {"engine": None, "voice": None, "copied_from": None},
        "stt": {"engine": None},
        "greeting": None,
        "outbound_greeting": None,
        "initial_pause_ms": 0,
        "platform_end_phrases": [],
        "bot_settings": {
            "enable_barge_in": True,
            "no_inputs_timeout_seconds": 7,
            "no_input_apology": "<the bot flow's noInputApology text>",
        },
        "trunk": {"name": "Voice UAT - OpenAI dial-in", "trunk_base_id": None, "verified": False},
        "queue": None,
        "bot_flow": {
            "id": None,
            "name": "Voice UAT - Acme Orders Bot",
            "source": "template",
            "created_by_skill": True,
        },
        "inbound_flow": {"id": None, "name": "Voice UAT - Acme Orders Inbound (dial-in)"},
        "call_route": {"id": None, "name": "Voice UAT - Acme Orders dial-in", "did_pool_id": None},
        "evaluation_store": {"mode": "api"},
        "evaluation_schema": {"id": None, "name": "Voice UAT Evaluation"},
        "number_plan": {"classification": "Voice UAT OpenAI"},
    },
    "openai": {"numbers": {"first": "+442079460110", "count": 10}, "dial_in": {"number": None}},
    "runner": {"lanes": 4},
}

SETTINGS = LineSettings(
    division="Example Division",
    language="en-gb",
    tts_engine="Example TTS Connector ",
    tts_voice="Example Voice - Warm",
    stt_engine="Example STT Engine",
    greeting="Hello, thanks for calling Acme.",
    barge_in=False,
    no_input_seconds=9,
)
DIVISION = {"id": "dddddddd-0000-4000-8000-000000000001", "name": "Example Division"}
SITE = {"id": "eeeeeeee-0000-4000-8000-000000000002", "name": "Example Site"}
PHRASES = ("Thanks for calling. Goodbye.", "Please hold while I transfer you.")


def _filled(config=None) -> dict:
    return voice_config.filled(
        INIT if config is None else config,
        agent_id="agent-orders",
        org_id="11111111-2222-4333-8444-555555555555",
        org_name="Example Test Org",
        division=DIVISION,
        site=SITE,
        settings=SETTINGS,
        end_phrases=PHRASES,
    )


# Shaped like config.after-enable.json: where the bundled dial-in setup saves each id.
ENABLED = {
    "genesys": {
        "trunk": {"name": "Voice UAT - OpenAI dial-in", "trunk_base_id": "trunk-1"},
        "bot_flow": {"id": "bot-9", "name": "Voice UAT - Acme Orders Bot", "source": "clone"},
        "inbound_flow": {"id": "in-9", "name": "Voice UAT - Acme Orders Inbound (dial-in)"},
        "call_route": {
            "id": "route-9",
            "name": "Voice UAT - Acme Orders dial-in",
            "did_pool_id": "pool-9",
        },
        "evaluation_schema": {"id": "schema-1", "name": "Voice UAT Evaluation"},
    },
    "openai": {"dial_in": {"number": "+442079460121"}},
}


def test_filled_points_the_suite_at_the_published_ava_itself():
    ava = _filled()["ava"]
    assert ava["agent_id"] == "agent-orders"
    assert ava["mode"] == "direct"
    assert ava["test_copy"] == {"name": None, "agent_id": None}


def test_filled_names_the_org_its_division_and_site_and_saves_no_credentials_path():
    genesys = _filled()["genesys"]
    assert genesys["mcp_server"] == voice_cli.ENTRY
    assert genesys["mcp_config"] is None  # a temp file per command: a saved path would go stale
    assert genesys["org_id"] == "11111111-2222-4333-8444-555555555555"
    assert genesys["org_name"] == "Example Test Org"
    assert genesys["division"] == DIVISION
    assert genesys["site"] == SITE


def test_filled_sets_the_test_lines_speech_settings():
    genesys = _filled()["genesys"]
    assert genesys["language"] == "en-gb"
    assert genesys["tts"] == {
        "engine": "Example TTS Connector ",  # the trailing space kept: Genesys needs it
        "voice": "Example Voice - Warm",
        "copied_from": None,
    }
    assert genesys["stt"] == {"engine": "Example STT Engine"}
    assert genesys["greeting"] is None
    assert genesys["outbound_greeting"] == "Hello, thanks for calling Acme."
    assert genesys["bot_settings"] == {
        "enable_barge_in": False,
        "no_inputs_timeout_seconds": 9,
        "no_input_apology": None,
        "apologies": None,
    }


def test_filled_sets_the_end_phrases_no_queue_and_the_template_bot_flow_under_inits_name():
    genesys = _filled()["genesys"]
    assert genesys["platform_end_phrases"] == list(PHRASES)
    assert genesys["queue"] is None
    assert genesys["bot_flow"] == {
        "id": None,
        "name": "Voice UAT - Acme Orders Bot",
        "source": "template",
        "created_by_skill": True,
    }


def test_filled_leaves_its_input_untouched_and_shares_nothing_with_it():
    before = copy.deepcopy(INIT)
    out = _filled()
    assert INIT == before
    out["genesys"]["trunk"]["name"] = "changed"
    out["runner"]["lanes"] = 1
    assert INIT == before


def test_filled_keeps_every_other_key_as_init_wrote_it():
    config = {**INIT, "x_custom": {"kept": True}}
    config["genesys"] = {**INIT["genesys"], "flow_owned_phrases": ["kept"]}
    out = _filled(config)
    assert out["x_custom"] == {"kept": True}
    assert out["genesys"]["flow_owned_phrases"] == ["kept"]
    assert out["genesys"]["trunk"] == INIT["genesys"]["trunk"]
    assert out["genesys"]["number_plan"] == INIT["genesys"]["number_plan"]
    assert out["ava"]["voice_profile"] == "standard" and out["ava"]["timezone"] is None
    assert out["tester"] == INIT["tester"] and out["openai"] == INIT["openai"]


def test_the_six_ids_are_read_where_the_bundled_setup_saves_them():
    assert voice_config.object_ids(ENABLED) == {
        TRUNK: "trunk-1",
        DID_POOL: "pool-9",
        SCHEMA: "schema-1",
        BOT_FLOW: "bot-9",
        INBOUND_FLOW: "in-9",
        CALL_ROUTE: "route-9",
    }
    assert tuple(voice_config.object_ids(ENABLED)) == OBJECTS


def test_the_six_names_are_read_and_the_did_pools_is_its_number():
    assert voice_config.object_names(ENABLED) == {
        TRUNK: "Voice UAT - OpenAI dial-in",
        DID_POOL: "+442079460121",
        SCHEMA: "Voice UAT Evaluation",
        BOT_FLOW: "Voice UAT - Acme Orders Bot",
        INBOUND_FLOW: "Voice UAT - Acme Orders Inbound (dial-in)",
        CALL_ROUTE: "Voice UAT - Acme Orders dial-in",
    }


def test_an_id_not_saved_yet_or_a_placeholder_is_none():
    assert voice_config.object_ids(INIT) == dict.fromkeys(OBJECTS)
    assert voice_config.object_ids({}) == dict.fromkeys(OBJECTS)
    placeholder = {"genesys": {"trunk": {"trunk_base_id": "<trunk id>"}}}
    assert voice_config.object_ids(placeholder)[TRUNK] is None
    assert voice_config.object_names({}) == dict.fromkeys(OBJECTS)


def test_the_planned_names_follow_init_and_drop_a_trailing_ava():
    names = voice_config.planned_names("Acme Orders AVA")
    assert names == {
        TRUNK: "Voice UAT - OpenAI dial-in",
        DID_POOL: "a fictional number from +44 20 7946 012x",
        SCHEMA: "Voice UAT Evaluation",
        BOT_FLOW: "Voice UAT - Acme Orders Bot",
        INBOUND_FLOW: "Voice UAT - Acme Orders Inbound (dial-in)",
        CALL_ROUTE: "Voice UAT - Acme Orders dial-in",
    }


def test_a_new_line_is_named_after_the_whole_ava_name_not_cut_mid_word():
    # Arrange: 41 characters, which the bundled init cuts to "...Appointment Reschedul" (seen
    # 2026-12-11)
    names = voice_config.planned_names("AXL - Healthcare - Appointment Reschedule")

    # Assert
    assert names[BOT_FLOW] == "Voice UAT - AXL - Healthcare - Appointment Reschedule Bot"
    assert names[CALL_ROUTE] == "Voice UAT - AXL - Healthcare - Appointment Reschedule dial-in"


def test_a_long_ava_name_is_cut_at_a_word_and_never_ends_on_a_separator():
    names = voice_config.planned_names(
        "AXL - Public Sector Healthcare - Appointments - Notifications"
    )

    assert names[BOT_FLOW] == "Voice UAT - AXL - Public Sector Healthcare - Appointments Bot"
    route = voice_config.existing_route_name(
        "AXL - Public Sector Healthcare - Appointments - Notifications", "abcdef1234"
    )
    cut = "AXL - Public Sector Healthcare - Appointments"
    assert route == f"Voice UAT (existing flow) - {cut} dial-in abcdef12"


def test_a_name_with_no_space_to_cut_at_is_cut_at_the_limit():
    assert voice_config.planned_names("A" * 70)[BOT_FLOW] == f"Voice UAT - {'A' * 50} Bot"


def test_init_names_are_the_bundled_inits_own_cut():
    names = voice_config.init_names("AXL - Healthcare - Appointment Reschedule AVA")

    assert names[BOT_FLOW] == "Voice UAT - AXL - Healthcare - Appointment Reschedul Bot"
    assert (
        names[INBOUND_FLOW]
        == "Voice UAT - AXL - Healthcare - Appointment Reschedul Inbound (dial-in)"
    )


def test_for_teardown_leaves_deletable_only_what_the_records_allow():
    held = copy.deepcopy(ENABLED)
    held["genesys"]["evaluation_schema"]["reused"] = True  # a mark from an earlier run
    held["genesys"]["inbound_flow"]["created_by_skill"] = False
    out = voice_config.for_teardown(held, {"schema-1", "in-9", "route-9"})
    assert out["genesys"]["trunk"]["reused"] is True  # not the project's: teardown keeps it
    assert "reused" not in out["genesys"]["evaluation_schema"]
    assert out["genesys"]["inbound_flow"]["created_by_skill"] is True
    assert "reused" not in out["genesys"]["call_route"]
    # Teardown keeps the bot flow copy whatever the config says: voice-cleanup deletes it itself.
    assert out["genesys"]["bot_flow"]["created_by_skill"] is False
    assert "reused" not in ENABLED["genesys"]["trunk"]  # the input is untouched


def test_a_config_rebuilt_from_the_records_holds_only_what_they_name():
    found = {
        TRUNK: ("trunk-1", "Voice UAT - OpenAI dial-in"),
        CALL_ROUTE: ("route-9", "Voice UAT - Acme Orders dial-in"),
        BOT_FLOW: ("bot-9", "Voice UAT - Acme Orders Bot"),
        DID_POOL: ("pool-9", "+442079460121"),
    }
    out = voice_config.rebuilt("org-1", "orders", found, {"route-9", "bot-9"})
    assert out["genesys"]["org_id"] == "org-1" and out["ava"] == {
        "slug": "orders",
        "mode": "direct",
    }
    ids = voice_config.object_ids(out)
    assert ids == {
        **dict.fromkeys(OBJECTS),
        TRUNK: "trunk-1",
        CALL_ROUTE: "route-9",
        BOT_FLOW: "bot-9",
    }
    assert out["genesys"]["trunk"]["reused"] is True  # the records do not allow its delete
    assert "reused" not in out["genesys"]["call_route"]
    assert out["genesys"]["bot_flow"]["created_by_skill"] is False
    assert "site" not in out["genesys"] and "openai" not in out  # nothing else for teardown to plan


def test_for_cleanup_has_teardown_keep_the_trunk_even_when_the_records_allow_its_delete():
    out = voice_config.for_cleanup(ENABLED, {"trunk-1", "schema-1"})
    assert out["genesys"]["trunk"]["reused"] is True  # voice-cleanup deletes it itself
    assert "reused" not in out["genesys"]["evaluation_schema"]  # for_teardown's marks stand
    assert out["genesys"]["bot_flow"]["created_by_skill"] is False
    assert "reused" not in ENABLED["genesys"]["trunk"]  # the input is untouched


def test_forgotten_clears_the_ids_of_what_voice_cleanup_deleted_itself():
    out = voice_config.forgotten(ENABLED, {"bot-9", "pool-9"})
    ids = voice_config.object_ids(out)
    assert (ids[BOT_FLOW], ids[DID_POOL], ids[TRUNK]) == (None, None, "trunk-1")
    assert voice_config.object_ids(ENABLED)[BOT_FLOW] == "bot-9"
    trunk = voice_config.object_ids(voice_config.forgotten(ENABLED, {"trunk-1"}))[TRUNK]
    assert trunk is None
    assert voice_config.forgotten(ENABLED, {"schema-1"}) == ENABLED  # teardown forgets that one


# --- a line through flows that are already in the org -------------------------------------------

YOUR_BOT, YOUR_LINE = "cccccccc-0000-4000-8000-0000000000f2", "cccccccc-0000-4000-8000-0000000000f1"


def test_hidden_drops_only_the_named_flow_ids_and_shown_puts_them_back():
    config = {
        "genesys": {
            "bot_flow": {"id": YOUR_BOT, "name": "b"},
            "inbound_flow": {"id": YOUR_LINE, "name": "i"},
            "call_route": {"id": "route-1"},
        }
    }
    hidden = voice_config.hidden(config, {YOUR_BOT, YOUR_LINE})
    assert hidden["genesys"]["bot_flow"] == {"id": None, "name": "b"}
    assert hidden["genesys"]["inbound_flow"] == {"id": None, "name": "i"}
    assert hidden["genesys"]["call_route"] == {"id": "route-1"}
    assert config["genesys"]["bot_flow"]["id"] == YOUR_BOT  # a new dict
    assert voice_config.hidden(config, {"another-id"}) == config
    flows = {BOT_FLOW: YOUR_BOT, INBOUND_FLOW: YOUR_LINE}
    assert voice_config.shown(hidden, flows) == config
    taken = {"genesys": {"bot_flow": {"id": "someone-else"}, "inbound_flow": {"id": None}}}
    shown = voice_config.shown(taken, flows)["genesys"]
    assert shown["bot_flow"]["id"] == "someone-else"  # an id config.json holds is never replaced
    assert shown["inbound_flow"]["id"] == YOUR_LINE
    assert voice_config.shown({"genesys": {}}, flows) == {"genesys": {}}  # no block: none added


def test_a_line_on_existing_flows_names_both_by_id_and_marks_them_as_not_this_tools():
    held = copy.deepcopy(INIT)
    route = voice_config.existing_route_name("Acme Orders AVA")
    assert route == "Voice UAT (existing flow) - Acme Orders dial-in"
    inbound, bot = {"id": YOUR_LINE, "name": "Main Line"}, {"id": YOUR_BOT, "name": "Orders Bot"}

    config = voice_config.on_existing(held, inbound=inbound, bot=bot, route_name=route)

    genesys = config["genesys"]
    assert genesys["inbound_flow"] == {**inbound, "reused": True, "created_by_skill": False}
    assert genesys["bot_flow"] == {**bot, "source": "existing", "created_by_skill": False}
    assert genesys["call_route"]["name"] == route and genesys["call_route"]["id"] is None
    assert held == INIT  # a new dict
    # a setup that resumes on the same flow keeps the route it made; another flow gets a new one
    made = copy.deepcopy(config)
    made["genesys"]["call_route"]["id"] = "route-1"
    again = voice_config.on_existing(made, inbound=inbound, bot=bot, route_name=route)
    assert again["genesys"]["call_route"]["id"] == "route-1"
    other = {"id": "another-flow", "name": "After Hours"}
    moved = voice_config.on_existing(made, inbound=other, bot=bot, route_name=route)
    assert moved["genesys"]["call_route"]["id"] is None


def test_a_template_line_after_existing_flows_gets_the_templates_own_names_back():
    names = voice_config.planned_names("Acme Orders")
    inbound, bot = {"id": YOUR_LINE, "name": "Main Line"}, {"id": YOUR_BOT, "name": "Orders Bot"}
    held = voice_config.on_existing(
        copy.deepcopy(INIT), inbound=inbound, bot=bot, route_name="Voice UAT (existing flow) - x"
    )

    back = voice_config.off_existing(held, names)["genesys"]

    assert back["bot_flow"] == {
        "id": None,
        "name": names[BOT_FLOW],
        "source": "template",
        "created_by_skill": True,
    }
    assert back["inbound_flow"] == {"id": None, "name": names[INBOUND_FLOW]}
    assert back["call_route"] == {"id": None, "name": names[CALL_ROUTE], "did_pool_id": None}
    untouched = copy.deepcopy(INIT)
    assert voice_config.off_existing(untouched, names) is untouched  # a template config: as it is


def test_two_lines_for_one_ava_through_different_flows_get_different_route_names():
    one = voice_config.existing_route_name(
        "Acme Orders AVA", "aaaaaaaa-1111-4000-8000-000000000001"
    )
    other = voice_config.existing_route_name(
        "Acme Orders AVA", "bbbbbbbb-1111-4000-8000-000000000002"
    )

    assert one != other
    assert one.startswith("Voice UAT (existing flow) - ") and one.endswith(" aaaaaaaa")
