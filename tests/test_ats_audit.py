"""Layer C: ATS parse audit. Pass/Warn/Fail checks and raw text, never a percentage."""

from pathlib import Path

import pytest
from docx import Document

from tailor.scoring.ats_audit import AtsAudit, audit_files, date_kinds, reading_order_agreement

LINES = [
    "Triaged 150 weekly SIEM alerts in Splunk and escalated confirmed incidents",
    "Wrote Python scripts that pulled firewall logs into a daily report",
    "Ran monthly Nessus scans across 4 subnets and tracked fixes to closure",
    "Set up 40 workstations and patched Windows endpoints each month",
    "Documented 30 recurring fixes in a shared knowledge base",
]


def status(audit: AtsAudit, cid: str) -> str:
    return next(c.status for c in audit.checks if c.id == cid)


@pytest.fixture(scope="module")
def chromium():
    try:
        from playwright.sync_api import sync_playwright

        pw = sync_playwright().start()
        browser = pw.chromium.launch(headless=True)
    except Exception as e:
        pytest.skip(f"Chromium not available: {e}")
    yield browser
    browser.close()
    pw.stop()


def html_pdf(browser, path: Path, body: str) -> Path:
    page = browser.new_page()
    page.set_content(f"""<html><head><style>
      @page {{ size: 8.5in 11in; margin: 0.6in; }}
      body {{ font-family: Helvetica, Arial, sans-serif; font-size: 11pt; }}
      h2 {{ font-size: 13pt; margin: 10px 0 4px; }}
      .cols {{ display: grid; grid-template-columns: 1fr 1fr; gap: 24px; }}
    </style></head><body>{body}</body></html>""")
    page.pdf(path=str(path), prefer_css_page_size=True)
    page.close()
    return path


def resume_body(lines=LINES) -> str:
    items = "".join(f"<li>{t}</li>" for t in lines)
    return (f"<h1>Alex Rivera</h1><p>alex@example.com | +1 555 010 0199 | Springfield, OH</p>"
            f"<h2>WORK EXPERIENCE</h2><p>Security Analyst, Northwind Labs, Jan 2023 - Present</p><ul>{items}</ul>"
            f"<h2>EDUCATION</h2><p>B.S. Information Systems, State University, Dec 2021</p>"
            f"<h2>SKILLS</h2><p>Splunk, Nessus, Python, Wireshark, Active Directory</p>")


def test_reading_order_agreement_on_plain_strings():
    stream = "Left column line number one\nLeft column line number two\nRight column text here\nRight more"
    share, _ = reading_order_agreement(stream, ["Left column line number one", "Left column line number two"])
    assert share == 1.0
    share, missing = reading_order_agreement(stream, ["Left column line number one Right column text here"])
    assert share == 0.0 and missing


def test_date_kinds():
    assert len(date_kinds("Jan 2023 - Present; 06/2021 - 12/2022")) == 2
    assert len(date_kinds("Jan 2023 - Mar 2024; Feb 2020 - Dec 2022")) == 1


def test_one_column_pdf_passes(chromium, tmp_path):
    a = audit_files(html_pdf(chromium, tmp_path / "one.pdf", resume_body()))
    assert a.counts()["fail"] == 0, [c for c in a.checks if c.status != "pass"]
    for cid in ("text_selectable", "contact_found", "reading_order", "fonts_embedded", "file_size",
                "section_headings", "date_format", "stranded_headings"):
        assert status(a, cid) == "pass", cid
    assert "Triaged 150 weekly SIEM alerts" in a.stream_text and a.visual_text and a.flow_text
    assert not hasattr(a, "score") and "percent" not in AtsAudit.model_fields  # no invented ATS percentage


def test_two_column_layout_is_flagged_as_scrambled(chromium, tmp_path):
    left = "".join(f"<p>{t}</p>" for t in LINES)
    right = "".join(f"<p>{t.replace('Splunk', 'Wazuh')} as a sidebar note</p>" for t in LINES)
    body = (f"<h1>Alex Rivera</h1><p>alex@example.com | +1 555 010 0199</p>"
            f"<div class='cols'><div><h2>WORK EXPERIENCE</h2>{left}</div><div><h2>SKILLS</h2>{right}</div></div>")
    a = audit_files(html_pdf(chromium, tmp_path / "two.pdf", body))
    chk = next(c for c in a.checks if c.id == "reading_order")
    assert chk.status in ("warn", "fail") and chk.critical
    assert "Workday" in chk.detail and "Lever" in chk.detail


def test_heading_stranded_at_page_bottom_fails(chromium, tmp_path):
    body = (resume_body() + "<div style='height:6.2in'></div><h2>CERTIFICATIONS</h2>"
            "<p style='break-before: page'>CompTIA Security+, Issued Sep 2024</p>")
    a = audit_files(html_pdf(chromium, tmp_path / "strand.pdf", body))
    assert status(a, "stranded_headings") == "fail"


def test_mixed_dates_and_decorative_bullets(chromium, tmp_path):
    body = resume_body().replace("Jan 2023 - Present", "01/2023 - Present").replace("<ul>", "<p>➤ Ran scans</p><ul>")
    a = audit_files(html_pdf(chromium, tmp_path / "mixed.pdf", body))
    assert status(a, "date_format") == "warn" and status(a, "bullet_glyphs") == "warn"


def test_image_only_pdf_fails(tmp_path):
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (850, 1100), "white")
    ImageDraw.Draw(img).text((60, 60), "Alex Rivera  alex@example.com", fill="black")
    pdf = tmp_path / "scan.pdf"
    img.save(pdf)
    a = audit_files(pdf)
    assert status(a, "text_selectable") == "fail" and status(a, "contact_found") == "fail"
    assert {c.id for c in a.critical_failures} >= {"text_selectable", "contact_found"}


def test_contact_trapped_in_docx_header_fails(tmp_path):
    from tests.fixtures.build_docx import build

    a = audit_files(docx=build(tmp_path / "header.docx"))
    chk = next(c for c in a.checks if c.id == "docx_contact_in_header")
    assert chk.status == "fail" and "header" in chk.detail


def test_linear_docx_with_body_contact_passes_and_tables_warn(tmp_path):
    doc = Document()
    doc.add_paragraph("Alex Rivera")
    doc.add_paragraph("alex@example.com | +1 555 010 0199")
    doc.add_paragraph("WORK EXPERIENCE")
    for t in LINES:
        doc.add_paragraph(t, style="List Bullet")
    doc.add_paragraph("EDUCATION")
    doc.add_paragraph("SKILLS")
    path = tmp_path / "linear.docx"
    doc.save(path)
    a = audit_files(docx=path)
    assert status(a, "docx_contact_in_header") == "pass" and status(a, "docx_linear") == "pass"
    assert a.docx_text.splitlines()[0] == "Alex Rivera"

    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Left", "Right"
    doc.save(path)
    assert status(audit_files(docx=path), "docx_linear") == "warn"
