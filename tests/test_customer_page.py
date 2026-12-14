"""The customer report's page (customer_page): one self-contained HTML file whose only data is the
allow-listed payload, embedded so it cannot close its element, drawn by its own script with the
Monitor's look and fonts inlined. Then, where Chrome is, the page as a browser draws it: the
summary first, links to each scenario, evidence in folds that open for a print, and the SMS part
only when the report has one."""

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from customer_kit import COST, folder, project
from test_page_browser import CHROME, INTERNAL
from testing_harness import customer_copy, customer_page

# What must never reach the customer: the cost and cap, the caller's model, a conversation, call
# or org id, the org's name, a file path or a recording, a score's figure, the record's p90.
NEVER = (
    "Usd", "1.42", "3.00", "gpt-live", "conv-", "UAT-0", "org-test", "Lab", ".mp3", "recordings",
    "rounds", "scorecard", "2260", "2.3 s", "Golden scenario", "NORTHWIND-01",
)  # fmt: skip


def _page(tmp_path, **over) -> str:
    at = folder(tmp_path, **over)
    return customer_page.render(customer_copy.results_only(project(**over), at), "2026-12-14")


def _data(page: str) -> dict:
    found = re.search(r'<script id="customer-data" type="application/json">(.*?)</script>', page)
    return json.loads(found.group(1))


def test_the_page_holds_the_payload_alone_and_nothing_internal(tmp_path):
    # Act
    page = _page(tmp_path)

    # Assert
    data = _data(page)
    assert data["madeOn"] == "2026-12-14" and data["report"]["customer"] == "Northwind Outfitters"
    shown = json.dumps(data)
    assert [word for word in NEVER if word in shown] == []
    assert not any(str(value) in shown for value in COST.values() if value != 584)


def test_the_page_fetches_nothing_and_inlines_its_fonts_and_styles(tmp_path):
    # Act
    page = _page(tmp_path)

    # Assert
    assert "data:font/woff2;base64," in page and '"Roboto Mono"' in page
    assert not re.search(r"""(?:src|href)=["']https?:""", page)
    assert "@import" not in page and "__CUSTOMER_DATA__" not in page and "/*__" not in page


def test_a_value_cannot_close_the_element_that_holds_the_data(tmp_path):
    # Arrange
    sneaky = project().with_ava("orders", "</script><script>alert(1)</script>")

    # Act
    page = customer_page.render(customer_copy.results_only(sneaky, folder(tmp_path)), "2026-12-14")

    # Assert
    assert "</script><script>alert" not in page
    assert _data(page)["report"]["avas"][0]["name"].startswith("</script>")


def test_the_report_is_never_written_through_a_link_or_over_a_folder(tmp_path):
    # Arrange
    real = tmp_path / "real.html"
    real.write_text("kept")
    link = tmp_path / "link.html"
    link.symlink_to(real)
    (tmp_path / "dir.html").mkdir()

    # Act, Assert
    for target in (link, tmp_path / "dir.html", tmp_path / "missing" / "r.html"):
        with pytest.raises(ValueError):
            customer_page.write(target, {"avas": []}, "2026-12-14")
    assert real.read_text() == "kept"


def _drawn(tmp_path, page: str, hash_: str = "") -> str:
    written = tmp_path / "drawn.html"
    written.write_text(page, encoding="utf-8")
    return subprocess.run(
        [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
         f"--user-data-dir={tmp_path / 'profile'}", "--virtual-time-budget=3000", "--dump-dom",
         written.resolve().as_uri() + hash_],
        capture_output=True, text=True, timeout=120, check=True,
    ).stdout  # fmt: skip


def _text(dom: str) -> str:
    """The words the script drew: the app's element, without the data or the script."""
    drawn = dom.split('<div id="app">', 1)[1].split("<noscript", 1)[0]
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", drawn))


@pytest.mark.skipif(CHROME is None, reason="no Chrome to draw the page in")
def test_the_browser_draws_the_summary_first_with_links_to_each_scenario(tmp_path):
    # Act
    dom = _drawn(tmp_path, _page(tmp_path))
    text = _text(dom)

    # Assert
    assert 'data-rendered="ok"' in dom
    report = _text('<div id="app">' + dom.split("<article>", 1)[1])  # after the contents
    assert report.index("At a glance") < report.index("To look at first")
    assert report.index("To look at first") < report.index("Order Desk")
    assert 'href="#ava-1-voice-1"' in dom and 'id="ava-1-voice-1"' in dom
    assert 'href="#ava-1-voice"' in dom  # the summary row to its part
    assert "Not an official Genesys product" in text and "9 in 10 of its answers within 2" in text
    assert "Text messages" not in text  # no SMS part: nothing of it shows
    assert not INTERNAL.search(text) and "Not shown" not in text and "called for" not in text
    assert '<details class="cr-ev"><summary>' in dom  # the evidence is folded


@pytest.mark.skipif(CHROME is None, reason="no Chrome to draw the page in")
def test_for_a_print_every_fold_of_evidence_is_open(tmp_path):
    # Act
    dom = _drawn(tmp_path, _page(tmp_path), "#print")

    # Assert
    assert '<details class="cr-ev"><summary>' not in dom
    assert '<details class="cr-ev" open="">' in dom


@pytest.mark.skipif(CHROME is None, reason="no Chrome to draw the page in")
def test_an_sms_part_in_its_slot_is_drawn_with_its_own_part_and_row(tmp_path):
    # Arrange
    held = customer_copy.results_only(project(), folder(tmp_path))
    sms = {"on": "2026-12-12", "status": "pass", "passed": 1, "of": 1, "conversations": [
        {"title": "Opening hours", "status": "pass", "results": [],
         "turns": [{"caller": "Open today?", "ava": "Yes, until six."}]}]}  # fmt: skip
    held["avas"][0] = {**held["avas"][0], "sms": sms}
    held["avas"][0]["glance"] = customer_copy.customer_results.glance(held["avas"][0])

    # Act
    dom = _drawn(tmp_path, customer_page.render(held, "2026-12-14"))

    # Assert
    assert 'id="ava-1-sms"' in dom and 'href="#ava-1-sms"' in dom
    assert "Text messages" in _text(dom) and "Yes, until six." in _text(dom)


@pytest.mark.skipif(CHROME is None, reason="no Chrome to draw the page in")
def test_a_conversation_not_judged_shows_why_above_its_results(tmp_path):
    # Arrange
    held = customer_copy.results_only(project(), folder(tmp_path))
    sms = {"on": "2026-12-12", "status": "incomplete", "passed": 0, "of": 1, "conversations": [
        {"title": "Opening hours", "status": "not judged",
         "why": "Not judged: the customer went off script.",
         "results": [{"name": "Answer", "verdict": "fail", "why": "It gave no hours."}],
         "turns": [{"caller": "Open today?", "ava": "Hello!"}]}]}  # fmt: skip
    held["avas"][0] = {**held["avas"][0], "sms": sms}
    held["avas"][0]["glance"] = customer_copy.customer_results.glance(held["avas"][0])

    # Act
    text = _text(_drawn(tmp_path, customer_page.render(held, "2026-12-14")))

    # Assert
    part = text[text.index("Text conversations with the AVA") :]
    assert part.index("Not judged: the customer went off script.") < part.index("It gave no hours.")


@pytest.mark.skipif(CHROME is None, reason="no Chrome to draw the page in")
def test_the_sms_part_says_when_the_texts_reached_another_version(tmp_path):
    # Arrange
    held = customer_copy.results_only(project(), folder(tmp_path))
    note = "The texts reached version 3 of the AVA, though version 4 was its ready version."
    sms = {"on": "2026-12-12", "version": "3", "versionNote": note, "status": "pass",
           "passed": 1, "of": 1,
           "conversations": [
               {"title": "Opening hours", "status": "pass", "results": []}]}  # fmt: skip
    held["avas"][0] = {**held["avas"][0], "sms": sms}

    # Act
    text = _text(_drawn(tmp_path, customer_page.render(held, "2026-12-14")))

    # Assert
    part = text[text.index("Text conversations with the AVA") :]
    assert note in part
