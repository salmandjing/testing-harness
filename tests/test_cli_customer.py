"""`th <PROJECT> customer-report`: the page in projects/<ID>/reports/customer-<day>.html and its
PDF beside it, each path printed; refused, with nothing written, for an AVA the project does not
have, a project with no voice or SMS test, or a place it may not write. No browser runs here."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from customer_kit import OTHER, folder, project, with_sms
from testing_harness import cli, customer_pdf, days
from testing_harness.project import Project, save


@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    monkeypatch.setattr(customer_pdf, "browser", lambda: None)


def _run(tmp_path, *args) -> int:
    return cli.main([str(tmp_path / "projects" / "NORTHWIND-01"), "customer-report", *args])


def test_the_report_is_written_in_the_projects_reports_folder_and_its_path_printed(
    tmp_path, capsys
):
    # Arrange
    at = folder(tmp_path)

    # Act
    code = _run(tmp_path)

    # Assert
    out = capsys.readouterr().out
    written = at.resolve() / "reports" / f"customer-{days.local_today()}.html"
    assert code == 0 and written.is_file()
    assert f"wrote {written}: the test results to send the customer" in out
    assert "no PDF: no Chrome or Chromium on this machine to print it" in out
    assert "Order Desk" in written.read_text()


def test_no_pdf_writes_the_html_alone(tmp_path, capsys, monkeypatch):
    # Arrange
    folder(tmp_path)
    monkeypatch.setattr(customer_pdf, "write", lambda *_: pytest.fail("printed a PDF"))

    # Act
    code = _run(tmp_path, "--no-pdf", "--out", str(tmp_path / "r.html"))

    # Assert
    assert code == 0 and (tmp_path / "r.html").is_file()
    assert capsys.readouterr().out.splitlines()[-1] == "no PDF: --no-pdf"


@pytest.mark.parametrize(
    ("args", "why"),
    [
        (["--ava", "nope"], "no AVA 'nope' in the project"),
        (["--ava", "billing"], "billing has no voice or SMS test recorded yet"),
    ],
)
def test_an_unknown_or_untested_ava_is_refused(tmp_path, capsys, args, why):
    # Arrange
    folder(tmp_path)

    # Act
    code = _run(tmp_path, *args)

    # Assert
    assert code == 2 and why in capsys.readouterr().err
    assert not (tmp_path / "projects" / "NORTHWIND-01" / "reports").exists()


def test_a_project_with_no_voice_or_sms_test_is_refused(tmp_path, capsys):
    # Arrange
    at = tmp_path / "projects" / "NORTHWIND-01"
    at.mkdir(parents=True)
    bare = Project(id="NORTHWIND-01", brand="Northwind").with_ava("orders", "Order Desk")
    save(at / "project.json", bare)

    # Act
    code = _run(tmp_path)

    # Assert
    assert code == 2 and "no AVA of the project has a voice or SMS test" in capsys.readouterr().err


def test_an_ava_tested_by_text_alone_gets_its_report(tmp_path, capsys):
    # Arrange
    with_sms(folder(tmp_path), OTHER)

    # Act
    code = _run(tmp_path, "--ava", OTHER, "--no-pdf")

    # Assert
    written = next((tmp_path / "projects" / "NORTHWIND-01" / "reports").glob("customer-*.html"))
    assert code == 0 and "Billing Desk" in written.read_text()
    assert "each voice call and text conversation" in capsys.readouterr().out


def test_a_report_folder_reached_through_a_link_is_refused(tmp_path, capsys):
    # Arrange
    at = folder(tmp_path)
    (tmp_path / "elsewhere").mkdir()
    (at / "reports").symlink_to(tmp_path / "elsewhere", target_is_directory=True)

    # Act
    code = _run(tmp_path)

    # Assert
    assert code == 2 and "is a link" in capsys.readouterr().err
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_the_command_is_listed_with_the_others():
    # Act
    _, table = cli.parser()

    # Assert
    assert "customer-report" in table and project().avas["orders"] == "Order Desk"
