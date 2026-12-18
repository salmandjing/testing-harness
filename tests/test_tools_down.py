"""A tool that failed on every conversation that used it (tools_down): named once at the top of
the CLI, the team report and the customer report; one bad call is a finding, not an outage."""

from types import SimpleNamespace

from testing_harness import customer_results, tools_down

BROKE = {
    "turns": [{"reply": "One moment.", "calls": [{"tool": "verify", "input": {}}], "results": []}],
    "metrics": {"found": True, "toolResults": [{"tool": "verify", "success": None}]},
}
WORKED = {
    "turns": [
        {
            "reply": "Done.",
            "calls": [{"tool": "verify", "input": {}}],
            "results": [{"tool": "verify"}],
        }
    ],
    "metrics": {"found": True, "toolResults": [{"tool": "verify", "success": True}]},
}


def test_a_tool_that_failed_on_every_call_is_down():
    down = tools_down.found([tools_down.from_record(BROKE)] * 3)

    assert down == [{"tool": "verify", "calls": 3, "faults": "returned nothing"}]


def test_a_tool_that_worked_once_is_not_down():
    down = tools_down.found(
        [
            tools_down.from_record(BROKE),
            tools_down.from_record(WORKED),
            tools_down.from_record(BROKE),
        ]
    )

    assert down == []


def test_a_retry_that_worked_is_not_an_outage():
    retried = {
        "turns": [
            {"reply": "One moment.", "calls": [{"tool": "verify", "input": {}}], "results": []},
            {
                "reply": "Done.",
                "calls": [{"tool": "verify", "input": {}}],
                "results": [{"tool": "verify"}],
            },
        ],
        "metrics": {
            "found": True,
            "toolResults": [{"tool": "verify"}, {"tool": "verify", "success": True}],
        },
    }

    assert tools_down.found([tools_down.from_record(retried)] * 3) == []


def test_the_customer_report_reads_the_latest_run_only():
    old = SimpleNamespace(evidence={"toolsDown": [{"tool": "v", "calls": 2, "faults": "x"}]})
    fixed = SimpleNamespace(evidence={"toolsDown": []})

    assert tools_down.latest([old, fixed]) == []
    assert tools_down.latest([fixed, old])[0]["tool"] == "v"


def test_one_failed_call_is_not_an_outage():
    assert tools_down.found([tools_down.from_record(BROKE)]) == []


def test_the_alarm_line_names_the_tool_and_what_to_check():
    (line,) = tools_down.lines([{"tool": "verify", "calls": 8, "faults": "returned nothing"}])

    assert line.startswith("TOOL DOWN: verify failed on all 8 calls that used it")
    assert "check it (its data action) in the org first" in line


def test_an_sms_file_is_read_through_its_read_back():
    data = {"turns": BROKE["turns"], "readBack": {"metrics": BROKE["metrics"]}}

    assert tools_down.found([tools_down.from_sms(data)] * 2)[0]["tool"] == "verify"


def test_the_customer_report_leads_with_the_failed_tool():
    ava = {
        "voice": {
            "status": "fail",
            "passed": 0,
            "of": 1,
            "scenarios": [],
            "toolsDown": [{"tool": "verify", "calls": 4, "faults": "returned nothing"}],
        }
    }

    first = customer_results.glance(ava)["lookFirst"][0]

    assert first["title"] == "a tool that failed" and first["status"] == "watch"
    assert first["why"].startswith("verify failed every time it was used in the latest test run")


def test_customer_report_prints_what_to_read_before_sending():
    from testing_harness import cli_customer

    ava = {
        "voice": {
            "status": "fail",
            "passed": 0,
            "of": 1,
            "scenarios": [],
            "toolsDown": [{"tool": "verify", "calls": 4, "faults": "returned nothing"}],
        }
    }
    payload = {"avas": [{"name": "Orders", "glance": customer_results.glance(ava)}]}

    (line,) = cli_customer.before_sending(payload)

    assert line.startswith(
        "READ BEFORE SENDING (Orders, voice calls): verify failed every time it was used"
    )


def test_the_team_report_shows_a_blocked_check_as_not_tested_with_why():
    from testing_harness import voice_report_body

    shown = voice_report_body._failure(
        "A1 blocked: The agent uses verify; found: verify was called, but it returned nothing",
        None,
        None,
    )

    assert voice_report_body.BLOCKED_LABEL in shown
    assert "verify was called, but it returned nothing" in shown
    assert "Fail" not in shown
