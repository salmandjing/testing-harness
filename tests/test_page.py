"""The Monitor's page as a file (testing_harness.page): what `render` writes from a project
folder, with no browser. The fixtures are the Monitor's own snapshots of made-up calls
(tests/fixtures/page/build.py)."""

import json
import re
import shutil
from pathlib import Path

import pytest

from testing_harness import page

FIXTURES = Path(__file__).parent / "fixtures" / "page"
SNAPSHOTS = ("healthy", "watch", "act", "no-calls")
FONT = re.compile(r"url\(data:font/woff2;base64,[A-Za-z0-9+/=]+\)")
DATA = re.compile(r'<script id="monitor-data" type="application/json">(.*?)</script>', re.S)
# What a customer's page never names, in its words, its comments or its data's keys.
INTERNAL = re.compile(
    r"\bFDE\b|\bmissions?\b|sign-?off|\bgates?\b|\bM3\b|\bUAT\b|\bramp|go-live|hand(ed)? ?over"
    r"|practice|Analyzer|—",
    re.IGNORECASE,
)


def folder_of(tmp_path: Path, name: str) -> Path:
    """A copy of a fixture's project folder, to render into."""
    return Path(shutil.copytree(FIXTURES / name, tmp_path / name))


def source(written: Path) -> str:
    """The page's source without its two inlined fonts (base64 can spell anything)."""
    return FONT.sub("url(font)", written.read_text(encoding="utf-8"))


def data(written: Path) -> dict:
    """What the page was given, read back from its data element."""
    return json.loads(DATA.search(written.read_text(encoding="utf-8")).group(1))


def test_a_folder_with_no_project_gets_no_page(tmp_path):
    assert page.render(tmp_path) is None
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("held", ["{", "[]", '{"brand": "no id"}', '{"id": ""}'])
def test_a_project_file_that_is_no_project_gets_no_page(tmp_path, held):
    (tmp_path / "project.json").write_text(held, encoding="utf-8")
    assert page.render(tmp_path) is None
    assert not (tmp_path / page.OUTPUT_NAME).exists()


def test_the_page_is_one_file_with_everything_inlined(tmp_path):
    written = page.render(folder_of(tmp_path, "healthy"))
    assert written == tmp_path / "healthy" / "monitor.html"
    whole = written.read_text(encoding="utf-8")
    assert len(FONT.findall(whole)) == 2
    text = source(written)
    for mark in (page.DATA_MARK, page.FONTS_MARK, page.STYLES_MARK, page.SCRIPT_MARK):
        assert mark not in text
    assert text.count(page.TOKEN_MARK) == 1  # the local server fills it as it serves the page
    # nothing is fetched: no stylesheet, script, image or font from any address
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", text)
    assert not re.search(r"@import|url\(\s*[\"']?(https?:)?//", text)
    assert '<link rel="stylesheet"' not in text


def test_the_text_is_set_in_inter_and_code_in_roboto_mono(tmp_path):
    # Inter reads better than Roboto at the page's sizes; Roboto Mono stays for code, ids and
    # commands. Both bundled, so the page fetches no font.
    text = source(page.render(folder_of(tmp_path, "healthy")))
    faces = re.findall(r'@font-face\{font-family:"([^"]+)"', text)
    assert faces == ["Inter", "Roboto Mono"]
    assert '--sans:"Inter"' in text and '--mono:"Roboto Mono"' in text
    assert '"Roboto"' not in text


def test_writing_leaves_no_half_file_and_a_stamp_beside_the_page(tmp_path):
    folder = folder_of(tmp_path, "healthy")
    written = page.render(folder)
    assert not [p.name for p in folder.iterdir() if p.name.endswith(".partial")]
    stamp = (folder / page.STAMP_NAME).read_text(encoding="utf-8")
    assert stamp == f"window.__monitorStamp = {json.dumps(data(written)['generatedAt'])};\n"


@pytest.mark.parametrize(
    ("name", "word", "lane"),
    [
        ("healthy", "Healthy", "production"),
        ("watch", "Watch", "production"),
        ("act", "Act", "test-line"),
        ("no-calls", "Watch", "production"),
    ],
)
def test_the_snapshot_goes_into_the_page_as_the_monitor_wrote_it(tmp_path, name, word, lane):
    folder = folder_of(tmp_path, name)
    held = data(page.render(folder))
    snapshot = json.loads((folder / "monitor.json").read_text(encoding="utf-8"))
    assert (held["monitor"]["status"]["word"], held["monitor"]["lane"]) == (word, lane)
    assert held["monitor"]["readings"] == snapshot["readings"]
    assert held["monitor"]["lamps"] == snapshot["lamps"]
    assert held["monitor"]["analytics"] == snapshot["analytics"]
    assert held["monitorUnreadable"] is False


def test_the_page_shows_the_project_and_its_org_by_name_never_the_org_id(tmp_path):
    folder = folder_of(tmp_path, "healthy")
    written = page.render(folder)
    project = json.loads((folder / "project.json").read_text(encoding="utf-8"))
    assert data(written)["project"] == {
        "id": "HARBOR-01",
        "brand": "Harbor Lane Parcel",
        "orgs": {
            "main": {"name": "Harbor Lane Production", "purpose": "production", "region": "prod"}
        },
    }
    assert project["orgs"]["main"]["orgId"] not in source(written)


def test_before_any_snapshot_the_page_is_still_written(tmp_path):
    held = data(page.render(folder_of(tmp_path, "no-snapshot")))
    assert held["monitor"] is None
    assert held["monitorUnreadable"] is False
    assert held["project"]["id"] == "HARBOR-04"


@pytest.mark.parametrize(
    "held",
    [
        "{",
        "",
        "[]",
        '"a snapshot"',
        '{"version": 1}',
        '{"version": 1, "status": {"word": "Healthy"}}',
        '{"version": 2, "status": {}, "readings": {}}',
        '{"version": 1, "status": "Healthy", "readings": []}',
    ],
)
def test_a_snapshot_that_is_not_one_never_stops_the_page(tmp_path, held):
    folder = folder_of(tmp_path, "no-snapshot")
    (folder / "monitor.json").write_text(held, encoding="utf-8")
    written = page.render(folder)
    assert data(written)["monitor"] is None
    assert data(written)["monitorUnreadable"] is True  # the page says so, never "none yet"


def test_a_snapshot_with_only_its_status_and_readings_is_drawn_from_what_it_holds(tmp_path):
    folder = folder_of(tmp_path, "no-snapshot")
    partial = {"version": 1, "status": {"word": "Watch"}, "readings": {}}
    (folder / "monitor.json").write_text(json.dumps(partial), encoding="utf-8")
    assert data(page.render(folder))["monitor"] == partial


def test_a_value_that_would_close_the_script_stays_inert(tmp_path):
    folder = folder_of(tmp_path, "healthy")
    attack = "</script><script>document.body.dataset.broken='1'</script><!--"
    project = json.loads((folder / "project.json").read_text(encoding="utf-8"))
    (folder / "project.json").write_text(json.dumps({**project, "brand": attack}), encoding="utf-8")
    snapshot = json.loads((folder / "monitor.json").read_text(encoding="utf-8"))
    snapshot["status"]["why"] = attack + " & <img src=x onerror=alert(1)>"
    (folder / "monitor.json").write_text(json.dumps(snapshot), encoding="utf-8")
    clean = page.render(folder_of(tmp_path, "watch")).read_text(encoding="utf-8")
    written = page.render(folder)
    whole = written.read_text(encoding="utf-8")
    # no element was opened or closed by the value: the page has the script elements it always has
    assert whole.count("</script>") == clean.count("</script>") == 3
    assert whole.count("<script") == clean.count("<script")
    assert "<img src=x" not in whole and "<!--" not in DATA.search(whole).group(1)
    # and the value itself is whole, for the page to show as text
    assert data(written)["project"]["brand"] == attack
    assert data(written)["monitor"]["status"]["why"].startswith(attack)


def test_keys_the_page_never_reads_stay_out_of_its_source(tmp_path):
    folder = folder_of(tmp_path, "healthy")
    assert '"uat"' in (folder / "monitor.json").read_text(encoding="utf-8")
    assert '"uat"' not in source(page.render(folder))


@pytest.mark.parametrize("name", [*SNAPSHOTS, "no-snapshot"])
def test_the_page_source_names_nothing_internal_and_has_no_em_dash(tmp_path, name):
    text = source(page.render(folder_of(tmp_path, name)))
    found = sorted({m.group(0) for m in INTERNAL.finditer(text)})
    assert found == []
    assert "Not an official Genesys product." in text


def test_the_voice_tests_reports_are_listed_newest_first_and_only_plain_files(tmp_path):
    folder = folder_of(tmp_path, "healthy")
    reports = folder / "voice" / "reports"
    reports.mkdir(parents=True)
    (reports / "orders-R1.html").write_text("<p>one</p>", encoding="utf-8")
    (reports / "orders R2.html").write_text("<p>a name with a space</p>", encoding="utf-8")
    (reports / ".orders-R3.html.part").write_text("half", encoding="utf-8")
    (reports / "notes.txt").write_text("no report", encoding="utf-8")
    (reports / "main.env.html").symlink_to(folder / "project.json")
    (reports / "folder.html").mkdir()
    listed = data(page.render(folder))["voiceReports"]
    assert [(row["name"], row["href"]) for row in listed] == [
        ("orders-R1", "voice/reports/orders-R1.html")
    ]
    assert listed[0]["bytes"] == 10 and listed[0]["modifiedAt"].endswith("+00:00")


def test_a_reports_folder_reached_through_a_link_lists_nothing(tmp_path):
    folder = folder_of(tmp_path, "healthy")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "report.html").write_text("<p>not the project's</p>", encoding="utf-8")
    (folder / "voice").mkdir()
    (folder / "voice" / "reports").symlink_to(elsewhere)
    assert page.voice_reports(folder) == []


def test_a_project_with_no_reports_lists_none(tmp_path):
    assert data(page.render(folder_of(tmp_path, "healthy")))["voiceReports"] == []
