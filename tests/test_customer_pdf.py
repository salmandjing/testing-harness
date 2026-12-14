"""The customer report as a PDF beside its HTML (customer_pdf): printed by a headless browser in
its own profile with no header or footer and every fold open, said in one line; with no browser,
the HTML alone and how to save a PDF from it. A fake browser stands in."""

import json
import sys
from pathlib import Path

import pytest

from testing_harness import customer_pdf


def _browser(tmp_path: Path, writes: bool) -> str:
    """A stand-in browser: it records its arguments and, when `writes`, writes the PDF asked."""
    exe = tmp_path / "browser"
    exe.write_text(
        f"#!{sys.executable}\n"
        "import json, sys, pathlib\n"
        f"pathlib.Path({str(tmp_path / 'args.json')!r}).write_text(json.dumps(sys.argv[1:]))\n"
        + (
            "out = [a.split('=', 1)[1] for a in sys.argv if a.startswith('--print-to-pdf=')][0]\n"
            "pathlib.Path(out).write_bytes(b'%PDF-1.4 report')\n"
            if writes
            else ""
        )
    )
    exe.chmod(0o755)
    return str(exe)


def _html(tmp_path: Path) -> Path:
    html = tmp_path / "customer-2026-12-14.html"
    html.write_text("<p>report</p>")
    return html


def test_the_report_is_printed_beside_its_html_with_no_header_footer_in_its_own_profile(
    tmp_path,
):
    # Act
    pdf = customer_pdf.write(_html(tmp_path), _browser(tmp_path, writes=True))

    # Assert
    assert pdf == tmp_path / "customer-2026-12-14.pdf" and pdf.read_bytes().startswith(b"%PDF")
    assert not list(tmp_path.glob("*.part"))
    args = json.loads((tmp_path / "args.json").read_text())
    assert "--no-pdf-header-footer" in args and "--headless=new" in args
    assert any(a.startswith("--user-data-dir=") for a in args)  # never your own browser
    assert args[-1].endswith("customer-2026-12-14.html#print")  # every fold open


def test_a_browser_that_writes_no_pdf_is_said_and_leaves_nothing(tmp_path, monkeypatch):
    # Arrange
    html = _html(tmp_path)
    silent = _browser(tmp_path, writes=False)

    # Act, Assert
    with pytest.raises(ValueError, match="wrote no PDF"):
        customer_pdf.write(html, silent)
    monkeypatch.setattr(customer_pdf, "browser", lambda: silent)
    assert customer_pdf.said(html) == (
        "no PDF: the browser ran but wrote no PDF; open the HTML and use Save as PDF"
    )
    assert not (tmp_path / "customer-2026-12-14.pdf").exists()


def test_with_no_browser_it_says_how_to_save_the_pdf_from_the_html(tmp_path, monkeypatch):
    # Arrange
    monkeypatch.setattr(customer_pdf, "browser", lambda: None)

    # Act
    said = customer_pdf.said(_html(tmp_path))

    # Assert
    assert said == (
        "no PDF: no Chrome or Chromium on this machine to print it; open the HTML and use Save "
        "as PDF"
    )


def test_a_written_pdf_is_said_with_its_path(tmp_path, monkeypatch):
    # Arrange
    monkeypatch.setattr(customer_pdf, "browser", lambda: _browser(tmp_path, writes=True))

    # Act
    said = customer_pdf.said(_html(tmp_path))

    # Assert
    assert said == f"wrote {tmp_path / 'customer-2026-12-14.pdf'}: the same report as a PDF"
