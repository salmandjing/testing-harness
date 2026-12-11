"""The Monitor's page as a browser draws it: each fixture rendered by testing_harness.page and
loaded from its file in a headless Chrome, then read back as the page's own text. Skipped where
there is no Chrome. Every number checked here is checked against the key of monitor.json it is
drawn from."""

import html
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from testing_harness import page

FIXTURES = Path(__file__).parent / "fixtures" / "page"
CHROMES = (
    os.environ.get("CHROME", ""),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome",
    "chromium",
    "chromium-browser",
)
CHROME = next((found for c in CHROMES if c and (found := shutil.which(c))), None)
INTERNAL = re.compile(
    r"\bFDE\b|\bmissions?\b|sign-?off|\bgates?\b|\bM3\b|\bUAT\b|\bramp|go-live|hand(ed)? ?over"
    r"|practice|Analyzer|—",
    re.IGNORECASE,
)

pytestmark = pytest.mark.skipif(CHROME is None, reason="no Chrome to draw the page in")


def drawn(folder: Path, script: str = "") -> str:
    """The page of `folder` after its script ran: the document a headless Chrome made of it.
    With `script`, the page after that ran in it too: how a test opens a row, opens a call or
    presses a button, as a reader would."""
    written = page.render(folder)
    if script:
        whole = written.read_text(encoding="utf-8")
        written = written.with_name("acted.html")
        written.write_text(whole.replace("</body>", f"<script>{script}</script></body>"), "utf-8")
    found = subprocess.run(
        [
            CHROME,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--virtual-time-budget=3000",
            "--dump-dom",
            written.resolve().as_uri(),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return found.stdout


def body_of(dom: str) -> str:
    """The document's body without its data element and its script."""
    start = dom.index('<div id="app">')
    return dom[start : dom.index("<script>", start)]


def words(markup: str) -> str:
    """Markup as the text a reader sees, on one line."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", markup))).strip()


def by_class(dom: str, name: str) -> list[str]:
    """The text of every element of the class, in page order."""
    token = rf"(?<![\w-]){re.escape(name)}(?![\w-])"
    found = re.findall(rf'<(\w+) class="[^"]*{token}[^"]*"[^>]*>(.*?)</\1>', dom, re.S)
    return [words(inner) for _, inner in found]


def seconds(ms: float) -> str:
    """Milliseconds as the page says seconds under a minute: one decimal, rounded half up."""
    return f"{int((ms + 50) // 100) / 10:.1f}"


def lamps(dom: str) -> list[str]:
    """Each lamp of the panel as text, in page order."""
    panel = dom[dom.index('<div class="mon-lamps">') : dom.index('class="mon-advisory')]
    return [words("<div " + part) for part in panel.split('<div class="mon-lamp ')[1:]]


def meters(dom: str) -> list[str]:
    """Each meter of the panel as text: Contained, Response time, Calls with a fault."""
    panel = dom[dom.index('<div class="mon-inst">') : dom.index('class="mon-advisory')]
    return [words(part) for part in panel.split('<div class="mon-meter">')[1:]]


def fold(dom: str, name: str) -> str:
    """One folded row, its summary line and its body, as text."""
    start = dom.index(f'<span class="mon-k">{name}</span>')
    following = dom.find('<details class="mon-det"', start)
    return words(dom[start : following if following > 0 else dom.index('class="mon-foot"')])


# Open the Conversations row, then each call named (by its session id), as a reader would; a call
# after "codes" also gets its "Show Genesys Cloud codes" switch pressed once its timeline is drawn.
OPEN_CALLS = """
(() => {
  const rows = [...document.querySelectorAll("details.mon-det")];
  rows.find((d) => d.querySelector(".mon-k").textContent === "Conversations").open = true;
  const open = (id, codes) => {
    const call = document.querySelector('details.mon-call[data-session="' + id + '"]');
    if (codes) call.addEventListener("toggle", () => call.querySelector(".mon-tl-codes").click());
    call.open = true;
  };
  %s
})();
"""
SHUT_CODE = re.compile(r'<span class="mon-code" hidden=""[^>]*>[^<]*</span>')


def call_of(dom: str, session: str) -> str:
    """One call of the list, its line and its opened body, as markup."""
    start = dom.index(f'data-session="{session}"')
    return dom[start : dom.index("</details>", start)]


def seen(markup: str) -> str:
    """Markup as the text a reader sees: without the codes that are not shown."""
    return words(SHUT_CODE.sub(" ", markup))


@pytest.fixture(scope="module")
def pages(tmp_path_factory) -> dict[str, tuple[str, dict]]:
    """Each fixture drawn once: its document and the snapshot it was drawn from."""
    made = {}
    for name in ("healthy", "watch", "act", "no-calls", "no-snapshot"):
        folder = Path(shutil.copytree(FIXTURES / name, tmp_path_factory.mktemp("page") / name))
        snapshot = folder / "monitor.json"
        held = json.loads(snapshot.read_text(encoding="utf-8")) if snapshot.exists() else {}
        made[name] = (drawn(folder), held)
    return made


@pytest.mark.parametrize("name", ["healthy", "watch", "act", "no-calls", "no-snapshot"])
def test_every_fixture_is_drawn_whole_and_says_nothing_internal(pages, name):
    dom, _ = pages[name]
    assert 'data-rendered="ok"' in dom
    assert "data-failed" not in dom
    seen = words(body_of(dom))
    assert sorted({m.group(0) for m in INTERNAL.finditer(seen)}) == []
    assert "NaN" not in seen and "undefined" not in seen and "[object" not in seen
    assert (
        "Not an official Genesys product. Numbers are read from your org's own Genesys Cloud "
        "APIs and are advisory." in seen
    )


def test_the_header_names_the_project_its_org_the_lane_and_the_snapshot(pages):
    dom, _ = pages["healthy"]
    line = by_class(dom, "docline")[0]
    assert "Project HARBOR-01" in line and "Org Harbor Lane Production" in line
    assert "Lane Production" in line and "Snapshot 9 Dec 2026" in line
    assert by_class(dom, "doctitle") == ["Harbor Lane Parcel AVA Monitor"]
    assert "<title>Harbor Lane Parcel | AVA Monitor</title>" in dom
    assert "Lane Test" in by_class(pages["act"][0], "docline")[0]
    assert by_class(pages["act"][0], "mon-live")[0].startswith("Test · every call since")


def test_a_healthy_snapshot_draws_its_word_its_sentence_and_a_percent_from_20_calls(pages):
    dom, snap = pages["healthy"]
    out, faults = snap["readings"]["outcome"], snap["readings"]["faults"]
    assert by_class(dom, "mon-word") == ["Healthy"]
    assert 'class="mon-word mon-healthy"' in dom
    assert by_class(dom, "mon-why")[0] == snap["status"]["why"]
    contained, response, broke = meters(dom)
    assert out["of"] >= 20 and out["value"] == out["rate"]
    assert contained.startswith(f"Contained Target {out['target']}% {out['value']} %")
    assert (
        f"{out['count']} of {out['of']} calls contained, of them {out['hungUp']} hung up."
        in contained
    )
    assert f"Not contained: {out['transferred']} transferred." in contained
    timed = snap["readings"]["response"]
    assert timed["basis"] == "p90" and timed["valueMs"] == timed["p90Ms"]
    assert response.startswith(
        f"Response time, p90 Target 3.0 s, 6.0 s with a tool {seconds(timed['valueMs'])} s"
    )
    assert f"median {seconds(timed['medianMs'])} s" in response
    assert f"n {snap['readings']['response']['turns']}, p90 by nearest rank" in response
    assert broke.startswith(
        f"Calls with a fault Target 0 {faults['calls']} of {faults['of']} calls read"
    )
    drawn_lamps = lamps(dom)
    assert len(drawn_lamps) == len(snap["lamps"]) == 6
    for lamp, text in zip(snap["lamps"], drawn_lamps, strict=True):
        assert text.startswith(f"{lamp['value']} ") and lamp["label"] in text


def test_a_watch_snapshot_says_what_is_off_and_opens_its_faults(pages):
    dom, snap = pages["watch"]
    out = snap["readings"]["outcome"]
    assert by_class(dom, "mon-word") == ["Watch"]
    assert 'class="mon-val num mon-warnv"' in dom  # under its target, in the warning ink
    contained = meters(dom)[0]
    assert (
        f"{out['count']} of {out['of']} calls contained, of them {out['hungUp']} hung up."
        in contained
    )
    assert (
        f"Not contained: {out['transferred']} transferred, {out['dropped']} dropped." in contained
    )
    assert f"{out['unread']} call left out: its ending was not recorded." in contained
    # the count and what is not contained add up to the calls whose ending was read
    assert out["count"] + out["transferred"] + out["dropped"] + out["errors"] == out["of"]
    assert by_class(dom, "mon-alert-chip") == ["2 alerts"]
    faults = snap["readings"]["faults"]
    assert '<details class="mon-det" open="">' in dom
    row = fold(dom, "Faults")
    assert f"{faults['calls']} of {faults['of']} calls" in row
    assert "a guardrail that fired is listed here and is not counted as a fault" in row
    slow = snap["readings"]["response"]["valueMs"]
    assert slow > 6000 and snap["readings"]["response"]["onTarget"] is False
    assert meters(dom)[1].startswith(
        f"Response time, p90 Target 3.0 s, 6.0 s with a tool {seconds(slow)} s"
    )
    assert "Beyond the gauge, which ends at 6 s." in meters(dom)[1]


def test_under_20_calls_contained_is_a_count_never_a_percent(pages):
    dom, snap = pages["act"]
    out = snap["readings"]["outcome"]
    assert out["of"] < 20 and out["value"] is None and out["rate"] is None
    assert by_class(dom, "mon-word") == ["Act"]
    contained = meters(dom)[0]
    assert contained.startswith(f"Contained Target 70% {out['count']} of {out['of']} calls")
    assert by_class(dom, "mon-val")[0] == f"{out['count']} of {out['of']} calls"
    assert f"Not contained: {out['transferred']} transferred, {out['errors']} errors." in contained
    assert "The 70% target is judged from 20 calls." in contained
    assert 'class="mon-ptr"' not in dom.split('<div class="mon-meter">')[1]  # no mark on the tape


def test_a_lamp_that_was_not_read_says_so_and_why_never_zero(pages):
    dom, snap = pages["act"]
    unread = [lamp for lamp in snap["lamps"] if lamp["state"] == "unread"]
    assert {lamp["label"] for lamp in unread} == {"Org limits", "Genesys status"}
    assert dom.count('class="mon-lamp mon-unread"') == 2
    limits, status = lamps(dom)[4:]
    assert limits.startswith("Not read Org limits") and status.startswith("Not read Genesys status")
    assert "the limits read was refused (403)" in limits
    assert "the status page did not answer" in status


def test_a_snapshot_with_no_call_says_not_applicable_never_zero(pages):
    dom, snap = pages["no-calls"]
    assert snap["readings"]["faults"]["of"] == 0 and snap["readings"]["outcome"]["of"] == 0
    contained, response, broke = meters(dom)
    assert contained.startswith("Contained Target 70% n/a")
    assert response.startswith(
        "Response time Target 3.0 s, 6.0 s with a tool n/a no turn was timed"
    )
    assert broke.startswith("Calls with a fault Target 0 n/a")
    assert by_class(dom, "mon-why")[0] == "No call was read in this window yet."
    assert by_class(dom, "mon-knone") == ["No call kept yet."]
    assert fold(dom, "Faults").startswith("Faults No call to judge")
    assert "Not estimated" in fold(dom, "Value")
    assert "th HARBOR-03 facts --cost-per-person-call" in fold(dom, "Value")


def test_before_the_first_snapshot_the_page_says_how_to_take_it(pages):
    dom, _ = pages["no-snapshot"]
    assert 'class="mon-hud"' not in dom
    first = by_class(dom, "mon-first")[0]
    assert first.startswith("No snapshot yet Take the first one: uv run th HARBOR-04 monitor")
    assert "th HARBOR-04 view opens it with a Refresh button." in first
    assert "Snapshot none yet" in by_class(dom, "docline")[0]


def test_opened_from_its_file_the_page_has_no_refresh_button_and_says_how_to_get_one(pages):
    dom, _ = pages["healthy"]
    assert 'class="mon-refresh"' not in dom
    assert by_class(dom, "mon-nofresh") == [
        "For a Refresh button open this page with uv run th HARBOR-01 view"
    ]


def test_the_strip_and_the_rows_draw_the_analytics_with_each_n(pages):
    dom, snap = pages["watch"]
    every = snap["analytics"]["windows"][-1]
    kpis = every["kpis"]
    assert every["key"] == "all"
    tiles = by_class(dom, "mon-kt")
    assert tiles[0] == f"Calls {kpis['calls']} {kpis['unread']} ending not recorded"
    finished = kpis["finished"]
    assert kpis["read"] < kpis["calls"]  # so each share says what it is a share of
    assert tiles[1] == (
        f"Finished with the AVA {finished['rate']} % {finished['count']} of {finished['of']} calls "
        "with an ending read"
    )
    tools = kpis["toolSuccess"]
    assert (
        tiles[6] == f"Tool success {tools['rate']} % {tools['count']} of {tools['of']} tool calls"
    )
    over = fold(dom, "Over time")
    assert over.startswith(
        f"Over time {kpis['calls']} calls on {len(snap['analytics']['byDay'])} days"
    )
    assert "the panel above judges the last 24 hours" in over
    turns = fold(dom, "Response time")
    assert "over 10.0 s" in turns  # the last bucket holds the turns over it, not from it
    assert "These are the calls the panel judges." in turns
    assert "Open in Genesys Cloud" in turns and "Copy id" in turns


def test_the_conversations_row_counts_the_judged_calls_and_lists_the_kept_ones(pages):
    dom, snap = pages["healthy"]
    window = snap["window"]
    row = fold(dom, "Conversations")
    assert row.startswith(f"Conversations {window['judgedCalls']} calls in the readings: ")
    assert f"{window['calls'] - window['judgedCalls']} more kept" in row
    assert f"{len(snap['details']['calls'])} calls listed" in row
    assert dom.count('class="mon-call mon-cl-row') == len(snap["details"]["calls"])
    outside = sum(1 for call in snap["details"]["calls"] if call["judged"] is False)
    assert body_of(dom).count("not in the readings above") == outside > 0


def test_the_snapshots_row_says_what_each_number_is_a_share_of(pages):
    dom, snap = pages["healthy"]
    out, faults = snap["readings"]["outcome"], snap["readings"]["faults"]
    row = fold(dom, "Snapshots")
    assert f"{len(snap['history'])} before this one" in row
    assert f"(this one) Healthy {out['value']}% ({out['count']} of {out['of']})" in row
    assert f"{faults['calls']} of {faults['of']}" in row
    assert "Each row is that snapshot's own window" in row


def test_a_value_that_would_close_the_script_is_shown_as_text(tmp_path):
    folder = Path(shutil.copytree(FIXTURES / "healthy", tmp_path / "attack"))
    attack = "</script><script>document.body.dataset.broken='1'</script>"
    project = json.loads((folder / "project.json").read_text(encoding="utf-8"))
    (folder / "project.json").write_text(json.dumps({**project, "brand": attack}), encoding="utf-8")
    snapshot = json.loads((folder / "monitor.json").read_text(encoding="utf-8"))
    snapshot["status"]["why"] = "<img src=x onerror=\"document.body.dataset.broken='1'\">"
    snapshot["details"]["calls"][0]["ava"] = attack
    (folder / "monitor.json").write_text(json.dumps(snapshot), encoding="utf-8")
    dom = drawn(folder)
    assert 'data-rendered="ok"' in dom and "data-broken" not in dom
    assert by_class(dom, "doctitle") == [attack + " AVA Monitor"]
    assert by_class(dom, "mon-why")[0] == snapshot["status"]["why"]


def test_a_snapshot_that_is_not_one_says_it_could_not_be_read(tmp_path):
    folder = Path(shutil.copytree(FIXTURES / "no-snapshot", tmp_path / "broken"))
    (folder / "monitor.json").write_text('{"version": 1, "status": "?"}', encoding="utf-8")
    dom = drawn(folder)
    first = by_class(dom, "mon-first")[0]
    assert first.startswith("The snapshot could not be read")
    assert "th HARBOR-04 monitor" in first and "No snapshot yet" not in first


def test_odd_data_in_a_snapshot_never_stops_the_page_or_reads_as_a_number(tmp_path):
    folder = Path(shutil.copytree(FIXTURES / "watch", tmp_path / "odd"))
    snapshot = json.loads((folder / "monitor.json").read_text(encoding="utf-8"))
    snapshot["readings"] = {
        "outcome": "many",
        "response": None,
        "faults": {"calls": "3", "of": None},
    }
    snapshot["lamps"] = [7, None, {"label": "Org limits", "state": "glowing", "value": None}]
    snapshot["details"] = {"calls": "none", "faults": [None, 4], "slowest": {}, "response": 3}
    snapshot["analytics"]["windows"] = [{"key": "all", "kpis": {"calls": "x"}}, "no window"]
    snapshot["analytics"]["byDay"] = [{"day": 4}, None]
    snapshot["analytics"]["turnTimes"] = {"n": "many", "buckets": [1, 2, 3]}
    snapshot["history"] = [{"takenAt": 12, "outcome": "x"}, "then"]
    snapshot["alerts"] = {"rules": "none", "fired": [{"at": None}]}
    snapshot["recount"] = {
        "differs": [{"where": "contained", "page": 3, "recount": [1, {"a": None}]}]
    }
    snapshot["window"] = ["not a window"]
    (folder / "monitor.json").write_text(json.dumps(snapshot), encoding="utf-8")
    dom = drawn(folder)
    assert 'data-rendered="ok"' in dom and "data-failed" not in dom
    seen = words(body_of(dom))
    assert "NaN" not in seen and "undefined" not in seen and "[object" not in seen
    faults = meters(dom)[2]
    assert faults.startswith("Calls with a fault Target 0 n/a")  # a count that is no number is none
    assert "The second count differs on 1 number." in seen


def test_the_conversations_row_says_each_ending_in_one_set_of_words(pages):
    dom, snap = pages["watch"]
    calls = snap["details"]["calls"]
    dropped = [call for call in calls if call["ending"] == "dropped"]
    judged = sum(1 for call in dropped if call["judged"])
    assert {call["detail"] for call in dropped} == {"went silent"} and judged
    # the row's line counts by the chips' groups, in the chips' words: the kind is the row's detail
    line = by_class(dom, "mon-s")[0]
    assert f"{judged} dropped" in line and "went silent" not in line
    chips = dom[dom.index('class="mon-cl-ends"') : dom.index('class="mon-cl-more"')]
    assert f"Dropped {len(dropped)}" in words(chips)
    assert 'title="The bot flow gave up on the caller."' in chips
    for call in dropped:
        assert "Dropped · went silent" in words(call_of(dom, call["sessionId"]))
    # one source for every call: said once above the list, never a chip on each row
    assert {call["source"] for call in calls} == {"voice"}
    assert 'class="mon-cl-src"' not in dom and 'class="mon-src ' not in fold(dom, "Conversations")
    assert "All from one source: Voice call" in fold(dom, "Conversations")
    # short heads on one line, the AVA's name whole in its title and the version a tag beside it
    assert by_class(dom, "mon-cl-head") == ["When AVA How it ended Length Turns Longest turn Tools"]
    first = call_of(dom, calls[0]["sessionId"])
    assert f'title="{calls[0]["ava"]} · version {calls[0]["versions"][0]}"' in first
    assert f'<span class="mon-ver">v{calls[0]["versions"][0]}</span>' in first


def test_an_opened_call_reads_in_plain_words_and_keeps_the_codes_behind_a_switch(tmp_path):
    folder = Path(shutil.copytree(FIXTURES / "watch", tmp_path / "watch"))
    snap = json.loads((folder / "monitor.json").read_text(encoding="utf-8"))
    calls = snap["details"]["calls"]
    silent = next(call for call in calls if call["detail"] == "went silent" and call["judged"])
    failed = next(
        call
        for call in calls
        if any(tool["fault"] == "failed" for turn in call["timeline"] for tool in turn["tools"])
        and any(turn["slow"] for turn in call["timeline"])
    )
    opens = f'open("{silent["sessionId"]}"); open("{failed["sessionId"]}", true);'
    dom = drawn(folder, OPEN_CALLS % opens)
    assert 'data-rendered="ok"' in dom and "data-failed" not in dom
    assert dom.count('class="mon-call mon-cl-row mon-cl-picked"') == 2
    codes = {"SuccessCollection", "DataAction", silent["botResult"], failed["botResult"]}

    # by default no code of Genesys Cloud's is shown: each is there, hidden, and a word's title
    shut = call_of(dom, silent["sessionId"])
    assert shut.count('class="mon-code"') == len(SHUT_CODE.findall(shut)) > 0
    assert 'class="mon-tl-codes no-print" aria-pressed="false"' in shut
    read = seen(shut)
    assert not [code for code in codes if code in read]
    assert f'title="Genesys Cloud\'s bot result: {silent["botResult"]}"' in shut
    # how it ended is said the same way in the line, the head and the last row, and explained once
    assert read.count("Dropped · went silent") == 3
    assert (
        "The bot flow gave up on the caller: the call went silent and the session expired."
        in (by_class(shut, "mon-co-why")[0])
    )
    # the AVA and version are in the call's head, on no row of the timeline
    timeline = shut[shut.index('<ol class="mon-tl">') : shut.index("</ol>")]
    assert timeline.count("mon-tl-turn") == len(silent["timeline"]) + 1  # and the call's end
    assert silent["ava"] not in words(timeline) and "Answering from here" not in read
    assert f"AVA {silent['ava']} v{silent['versions'][0]} Source Voice call" in read
    tool = silent["timeline"][1]["tools"][0]
    assert tool["status"] == "Success" and tool["latencyMs"] < 1000
    assert f"Caller spoke, AVA replied Tool {tool['name']} · {tool['latencyMs']} ms · ok" in read
    assert "Time of each turn, 0 to 6.0 s Limit: 3.0 s, or 6.0 s with a tool" in read

    # the switch shows every code beside its words, for that call only
    told = call_of(dom, failed["sessionId"])
    assert 'class="mon-tl-codes no-print" aria-pressed="true"' in told
    assert told.count('class="mon-code"') > 0 and not SHUT_CODE.findall(told)
    read = seen(told)
    assert "Caller spoke, AVA replied SuccessCollection" in read and failed["botResult"] in read
    broke = next(tool for turn in failed["timeline"] for tool in turn["tools"] if tool["fault"])
    assert f"Tool {broke['name']} · {broke['latencyMs']} ms · failed DataAction · Failure" in read
    assert 'class="mon-tl-tool mon-tl-bad"' in told
    assert "Slow: over 6.0 s" in read and 'class="mon-tl-turn mon-tl-caller mon-tl-slow"' in told


def test_printing_opens_the_folded_rows_and_leaves_the_calls_as_they_are(tmp_path):
    folder = Path(shutil.copytree(FIXTURES / "act", tmp_path / "act"))
    calls = json.loads((folder / "monitor.json").read_text(encoding="utf-8"))["details"]["calls"]
    script = """
      window.print = () => {};
      [...document.querySelectorAll(".appbar .btn")].find((b) => b.textContent === "Print").click();
    """
    dom = drawn(folder, script)
    assert '<details class="mon-det">' not in dom  # every folded row is open for the print
    assert dom.count('<div class="mon-callbody"></div>') == len(calls)  # and no call was opened
    assert "mon-cl-picked" not in body_of(dom)
