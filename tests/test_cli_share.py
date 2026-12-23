"""`th <PROJECT> share`: one zip a business user opens and goes straight to the latest test, with
earlier tests in tabs. Inside it, one folder: "Open this - <title>.html" (every report inside it,
the latest first), Extras/, Details/MANIFEST.txt, and for a customer the PDF and, when asked,
Recordings/. Refused, with nothing written, for a missing report, an unknown AVA, or an extra that
is a link, of a kind it does not take, or holding something that looks like a secret. Nothing is
uploaded. Every name and number here is invented."""

import json
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from customer_kit import AT, AVA, ROUND, folder
from testing_harness import cli, cli_share, days, share_page

AUDIO = '<audio controls src="data:audio/mpeg;base64,SUQzBAAA"></audio>'
MAIN = "Open this - Order Desk test results.html"


def _run(tmp_path, *args) -> int:
    return cli.main([str(tmp_path / "projects" / "NORTHWIND-01"), "share", "--ava", AVA, *args])


def _voice_report(at: Path, round_id: str, calls: int = 2, extra: str = "") -> Path:
    reports = at / "voice" / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    page = reports / f"{AVA}-{round_id}.html"
    page.write_text(
        f"<html><body><h1>Order Desk {round_id}</h1>{AUDIO * calls}{extra}</body></html>"
    )
    return page


def _customer_report(at: Path, day: str = "2026-12-14", pdf: bool = True) -> Path:
    reports = at / "reports"
    reports.mkdir(exist_ok=True)
    page = reports / f"customer-{day}.html"
    page.write_text(f"<html><body>Results for Northwind Outfitters on {day}</body></html>")
    if pdf:
        (reports / f"customer-{day}.pdf").write_bytes(b"%PDF-1.4 made up")
    return page


def _recordings(at: Path, round_id: str) -> None:
    held = at / "voice" / "recordings" / AVA / round_id
    held.mkdir(parents=True)
    (held / "UAT-01-A1.mp3").write_bytes(b"ID3 made up audio")


def _capsule(tmp_path) -> zipfile.ZipFile:
    found = sorted((tmp_path / "projects" / "NORTHWIND-01" / "share").glob("*.zip"))
    assert len(found) == 1
    return zipfile.ZipFile(found[0])


def _inside(capsule: zipfile.ZipFile) -> tuple[str, set[str]]:
    """The capsule's one top folder and the names under it."""
    tops = {n.split("/", 1)[0] for n in capsule.namelist()}
    assert len(tops) == 1
    top = tops.pop()
    return top, {n.split("/", 1)[1] for n in capsule.namelist()}


def _reports(page: str) -> list[str]:
    """Each report the page carries, in tab order."""
    found = re.findall(
        r'<script type="application/json" id="report-\d+">(.*?)</script>', page, re.S
    )
    return [json.loads(raw) for raw in found]


def test_a_team_capsule_opens_on_the_latest_round_with_earlier_ones_in_tabs(tmp_path, capsys):
    # Arrange
    at = folder(tmp_path)
    _voice_report(at, "R02", calls=1)
    _voice_report(at, "R10", calls=3)
    _voice_report(at, "R09", calls=2)

    # Act
    code = _run(tmp_path)

    # Assert
    capsule = _capsule(tmp_path)
    top, names = _inside(capsule)
    page = capsule.read(f"{top}/{MAIN}").decode()
    out = capsys.readouterr().out
    assert code == 0
    assert top == f"Order Desk test results - {days.local_today()}"
    assert names == {MAIN, "Details/MANIFEST.txt"}
    assert [r.split("<h1>")[1].split("</h1>")[0] for r in _reports(page)] == [
        "Order Desk R10", "Order Desk R09", "Order Desk R02"]  # fmt: skip
    assert page.index("R10 ·") < page.index("R09 ·") < page.index("R02 ·")
    assert page.count('class="latest"') == 1 and "3 calls" in page and "· 1 call<" in page
    assert "opens on: R10" in out and "2 earlier in tabs" in out
    assert "nothing was uploaded or sent" in out


def test_rounds_named_with_round_are_the_only_ones_in_it(tmp_path):
    # Arrange
    at = folder(tmp_path)
    for round_id in ("R01", "R02", "R03"):
        _voice_report(at, round_id)

    # Act
    code = _run(tmp_path, "--round", "R01,R03")

    # Assert
    capsule = _capsule(tmp_path)
    top, _ = _inside(capsule)
    bodies = _reports(capsule.read(f"{top}/{MAIN}").decode())
    assert code == 0
    assert len(bodies) == 2 and "R03" in bodies[0] and "R01" in bodies[1]


def test_a_named_round_with_no_voice_report_is_refused_and_names_the_command_that_makes_it(
    tmp_path, capsys
):
    # Arrange
    at = folder(tmp_path)
    _voice_report(at, "R01")

    # Act
    code = _run(tmp_path, "--round", "R01", "--round", "R02")

    # Assert
    assert code == 2
    assert f"voice-report --ava {AVA} --round R02" in capsys.readouterr().err
    assert not (at / "share").exists()


def test_a_team_capsule_with_no_voice_report_at_all_is_refused(tmp_path, capsys):
    # Arrange
    folder(tmp_path)

    # Act
    code = _run(tmp_path)

    # Assert
    assert code == 2
    assert "voice-report" in capsys.readouterr().err


def test_a_report_holding_script_and_comment_tags_is_carried_whole(tmp_path):
    # Arrange
    at = folder(tmp_path)
    tricky = "<!-- note --><script>let a = '</script>';</script><p>after</p>"
    page = _voice_report(at, "R01", extra=tricky)

    # Act
    code = _run(tmp_path)

    # Assert
    capsule = _capsule(tmp_path)
    top, _ = _inside(capsule)
    assert code == 0
    assert _reports(capsule.read(f"{top}/{MAIN}").decode()) == [page.read_text()]


def test_a_customer_capsule_tabs_every_customer_report_newest_first_with_the_latest_pdf(tmp_path):
    # Arrange
    at = folder(tmp_path)
    _customer_report(at, "2026-12-13", pdf=False)
    _customer_report(at, "2026-12-14")
    _voice_report(at, "R01")

    # Act
    code = _run(tmp_path, "--for", "customer", "--round", "R01")

    # Assert
    capsule = _capsule(tmp_path)
    top, names = _inside(capsule)
    bodies = _reports(capsule.read(f"{top}/{MAIN}").decode())
    assert code == 0
    assert names == {MAIN, "Order Desk test results - PDF.pdf", "Details/MANIFEST.txt"}
    assert "2026-12-14" in bodies[0] and "2026-12-13" in bodies[1]
    assert not any("Order Desk R01" in b for b in bodies)


def test_a_team_tab_says_when_the_test_ran_not_when_its_report_was_made(tmp_path, capsys):
    # Arrange
    at = folder(tmp_path)
    _voice_report(at, ROUND)
    _voice_report(at, "R99")  # no Voice test record: only the report's own time is known
    ran = datetime.fromisoformat(AT.replace("Z", "+00:00")).astimezone()

    # Act
    code = _run(tmp_path)

    # Assert
    capsule = _capsule(tmp_path)
    top, _ = _inside(capsule)
    page = capsule.read(f"{top}/{MAIN}").decode()
    assert code == 0
    assert f"{ROUND} · {ran:%b} {ran.day}, {ran:%H:%M} · 2 calls" in page
    assert f"Test {ROUND}, run {ran:%b} {ran.day}" in page
    assert "Test R99, report made " in page


def test_a_customer_capsule_says_what_to_read_before_sending(tmp_path, capsys):
    # Arrange
    at = folder(tmp_path, toolsDown=[{"tool": "lookup_order", "calls": 4, "faults": "x"}])
    _customer_report(at)

    # Act
    code = _run(tmp_path, "--for", "customer")

    # Assert
    out = capsys.readouterr().out
    assert code == 0
    assert "READ BEFORE SENDING (Order Desk, " in out and "lookup_order" in out
    assert out.index("READ BEFORE SENDING") < out.index("nothing was uploaded or sent")


def test_a_customer_capsule_with_nothing_to_flag_says_nothing_extra(tmp_path, capsys):
    # Arrange
    _customer_report(folder(tmp_path))

    # Act
    code = _run(tmp_path, "--for", "customer")

    # Assert
    assert code == 0
    assert "READ BEFORE SENDING" not in capsys.readouterr().out


def test_a_customer_capsule_carries_recordings_only_when_asked(tmp_path):
    # Arrange
    at = folder(tmp_path)
    _customer_report(at)
    _recordings(at, "R01")

    # Act
    without = _run(tmp_path, "--for", "customer", "--round", "R01")
    _, first = _inside(_capsule(tmp_path))
    next((tmp_path / "projects" / "NORTHWIND-01" / "share").glob("*.zip")).unlink()
    with_audio = _run(tmp_path, "--for", "customer", "--round", "R01", "--with-recordings")
    _, second = _inside(_capsule(tmp_path))

    # Assert
    assert without == 0 and with_audio == 0
    assert not any(n.startswith("Recordings/") for n in first)
    assert "Recordings/R01/UAT-01-A1.mp3" in second


def test_a_customer_capsule_with_no_customer_report_is_refused(tmp_path, capsys):
    # Arrange
    folder(tmp_path)

    # Act
    code = _run(tmp_path, "--for", "customer")

    # Assert
    assert code == 2
    assert "customer-report" in capsys.readouterr().err


def test_an_extra_file_goes_under_extras_and_the_page_links_it(tmp_path):
    # Arrange
    at = folder(tmp_path)
    _voice_report(at, "R01")
    scores = tmp_path / "scores.csv"
    scores.write_text("judge,result\nJ-1,pass\n")

    # Act
    code = _run(tmp_path, "--extra", str(scores))

    # Assert
    capsule = _capsule(tmp_path)
    top, names = _inside(capsule)
    manifest = capsule.read(f"{top}/Details/MANIFEST.txt").decode()
    assert code == 0
    assert "Extras/scores.csv" in names
    assert 'href="Extras/scores.csv"' in capsule.read(f"{top}/{MAIN}").decode()
    assert "\tExtras/scores.csv" in manifest and f"\t{MAIN}" in manifest


@pytest.mark.parametrize("where", ["extra", "report"])
def test_something_that_looks_like_a_secret_is_refused_without_printing_it(tmp_path, capsys, where):
    # Arrange
    at = folder(tmp_path)
    secret = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3"
    _voice_report(at, "R01", extra=secret if where == "report" else "")
    leaky = tmp_path / "notes.txt"
    leaky.write_text(f"key = {secret}\n")
    args = ["--extra", str(leaky)] if where == "extra" else []

    # Act
    code = _run(tmp_path, *args)

    # Assert
    captured = capsys.readouterr()
    assert code == 2
    assert "secret" in captured.err
    assert secret not in captured.err + captured.out
    assert not (at / "share").exists()


@pytest.mark.parametrize("name", ["run.env", "tool.py"])
def test_an_extra_of_a_kind_it_does_not_take_is_refused(tmp_path, capsys, name):
    # Arrange
    at = folder(tmp_path)
    _voice_report(at, "R01")
    odd = tmp_path / name
    odd.write_text("x = 1\n")

    # Act
    code = _run(tmp_path, "--extra", str(odd))

    # Assert
    assert code == 2
    assert name in capsys.readouterr().err


def test_an_extra_that_is_a_link_is_refused(tmp_path, capsys):
    # Arrange
    at = folder(tmp_path)
    _voice_report(at, "R01")
    real = tmp_path / "real.csv"
    real.write_text("a,b\n")
    link = tmp_path / "link.csv"
    link.symlink_to(real)

    # Act
    code = _run(tmp_path, "--extra", str(link))

    # Assert
    assert code == 2
    assert "link" in capsys.readouterr().err


def test_an_ava_the_project_does_not_have_is_refused(tmp_path, capsys):
    # Arrange
    folder(tmp_path)

    # Act
    code = cli.main([str(tmp_path / "projects" / "NORTHWIND-01"), "share", "--ava", "nope"])

    # Assert
    assert code == 2
    assert "nope" in capsys.readouterr().err


def test_a_capsule_too_big_for_email_says_to_share_a_link_instead(tmp_path, capsys, monkeypatch):
    # Arrange
    at = folder(tmp_path)
    _voice_report(at, "R01", calls=50)
    monkeypatch.setattr(cli_share, "EMAIL_BYTES", 100)

    # Act
    code = _run(tmp_path)

    # Assert
    assert code == 0
    assert "too large for most email" in capsys.readouterr().out


def test_the_title_names_the_folder_and_the_page_with_unsafe_characters_dropped(tmp_path):
    # Arrange
    at = folder(tmp_path)
    _voice_report(at, "R01")

    # Act
    code = _run(tmp_path, "--title", 'Order Desk: retest "v2"/final')

    # Assert
    top, names = _inside(_capsule(tmp_path))
    assert code == 0
    assert top == f"Order Desk retest v2 final - {days.local_today()}"
    assert "Open this - Order Desk retest v2 final.html" in names


def test_the_page_needs_at_least_one_report():
    with pytest.raises(ValueError):
        share_page.render("T", "m", [])
