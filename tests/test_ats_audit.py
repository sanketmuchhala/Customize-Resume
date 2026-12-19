"""Layer C wired into the app: Codex's audit_resume_file on run files, and its effect on Layer A.

Codex's own unit tests for the parsers live in tests/ats_audit/. These check the
integration: the run-folder adapter, real Chromium PDFs, and that Layer C
failures cap Layer A's ATS category (and nothing else).
"""

import os
import time
from pathlib import Path

import pytest
from docx import Document

from tailor.ats_audit import ATSAuditReport, audit_resume_file
from tailor.config import load_settings
from tailor.scoring.ats_audit import RunAudit, audit_files, audit_run_dir, run_files
from tailor.scoring.quality import score_master
from tests.fixtures.resumes import master

S = load_settings()
RULES, RUBRIC = S.lint_rules(), S.rubric()
RUBRIC_PATH = S.config_dir / "rubric.yaml"

LINES = [
    "Triaged 150 weekly SIEM alerts in Splunk and escalated confirmed incidents",
    "Wrote Python scripts that pulled firewall logs into a daily report",
    "Ran monthly Nessus scans across 4 subnets and tracked fixes to closure",
    "Set up 40 workstations and patched Windows endpoints each month",
    "Documented 30 recurring fixes in a shared knowledge base",
]


def ids(report: ATSAuditReport) -> set[str]:
    return {f.check_id for f in report.findings}


def ats_points(q) -> float:
    return next(c.points for c in q.categories if c.key == "ats_hygiene")


def cap() -> float:
    return RUBRIC.category_points("entry")["ats_hygiene"] * RUBRIC.critical_cap + 0.05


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
      .cols {{ display: grid; grid-template-columns: 1fr 1fr; gap: 36px; }}
    </style></head><body>{body}</body></html>""")
    page.pdf(path=str(path), prefer_css_page_size=True)
    page.close()
    return path


def resume_body(lines=LINES) -> str:
    items = "".join(f"<li>{t}</li>" for t in lines)
    return (f"<h1>Alex Rivera</h1><p>alex@example.com | +1 555 010 0199 | Springfield, OH</p>"
            f"<h2>Work Experience</h2><p>Security Analyst, Northwind Labs, Jan 2023 - Present</p><ul>{items}</ul>"
            f"<h2>Education</h2><p>B.S. Information Systems, State University, Dec 2021</p>"
            f"<h2>Skills</h2><p>Splunk, Nessus, Python, Wireshark, Active Directory</p>")


def test_one_column_chromium_pdf_passes(chromium, tmp_path):
    r = audit_resume_file(html_pdf(chromium, tmp_path / "one.pdf", resume_body()), RUBRIC_PATH)
    assert r.overall_status == "pass", r.findings
    assert "Triaged 150 weekly SIEM alerts" in r.raw_extracted_text
    assert r.spatial_extracted_text and r.text_flow_extracted_text
    assert not any("percent" in k or k == "score" for k in r.to_dict())  # no invented ATS percentage
    q = score_master(master(), RULES, RUBRIC, ats=audit_files(tmp_path / "one.pdf", None, RUBRIC_PATH))
    assert not [d for d in q.deductions if d.check_id.startswith("file_")]


def test_sidebar_read_column_by_column_warns_without_a_cap(chromium, tmp_path):
    left = "".join(f"<p>{t}</p>" for t in LINES)
    right = "".join(f"<p>{t.replace('Splunk', 'Wazuh')} as a sidebar note</p>" for t in LINES)
    body = (f"<h1>Alex Rivera</h1><p>alex@example.com | +1 555 010 0199</p>"
            f"<div class='cols'><div><h2>Work Experience</h2>{left}</div><div><h2>Skills</h2>{right}</div></div>")
    audit = audit_files(html_pdf(chromium, tmp_path / "two.pdf", body), None, RUBRIC_PATH)
    assert "column_order_integrity" in ids(audit.reports["pdf"]) and not audit.scrambled("pdf")
    q = score_master(master(), RULES, RUBRIC, ats=audit)
    assert any(d.check_id == "file_column_order_integrity" for d in q.deductions)
    assert not any(d.check_id == "ats_critical_cap" for d in q.deductions)


def test_rows_read_across_columns_are_scrambled_and_cap_layer_a(chromium, tmp_path):
    rows = "".join(f"<tr><td>{a}</td><td>{b.replace('Splunk', 'Wazuh')}</td></tr>"
                   for a, b in zip(LINES, LINES[::-1]))
    body = (f"<h1>Alex Rivera</h1><p>alex@example.com | +1 555 010 0199</p><h2>Work Experience</h2>"
            f"<table style='width:100%;border-spacing:40px 4px'>{rows}</table>")
    audit = audit_files(html_pdf(chromium, tmp_path / "rows.pdf", body), None, RUBRIC_PATH)
    assert audit.scrambled("pdf")
    clean = score_master(master(), RULES, RUBRIC)
    capped = score_master(master(), RULES, RUBRIC, ats=audit)
    assert ats_points(capped) <= cap() < ats_points(clean)
    assert any(d.check_id == "ats_critical_cap" and "scrambled" in d.reason for d in capped.deductions)
    for a, b in zip(clean.categories, capped.categories):  # only the ATS category moves
        if a.key != "ats_hygiene":
            assert a.points == b.points


def test_image_only_pdf_fails_and_caps_layer_a(tmp_path):
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (850, 1100), "white")
    ImageDraw.Draw(img).text((60, 60), "Alex Rivera  alex@example.com", fill="black")
    pdf = tmp_path / "scan.pdf"
    img.save(pdf)
    audit = audit_files(pdf, None, RUBRIC_PATH)
    assert audit.overall_status == "fail" and "selectable_text" in ids(audit.reports["pdf"])
    assert ats_points(score_master(master(), RULES, RUBRIC, ats=audit)) <= cap()


def test_contact_trapped_in_docx_header_fails_and_caps_layer_a(tmp_path):
    from tests.fixtures.build_docx import build

    audit = audit_files(None, build(tmp_path / "header.docx"), RUBRIC_PATH)
    f = next(f for f in audit.reports["docx"].findings if f.check_id == "contact_in_body")
    assert f.severity == "fail"
    assert ats_points(score_master(master(), RULES, RUBRIC, ats=audit)) <= cap()


def test_linear_docx_passes(tmp_path):
    doc = Document()
    doc.add_paragraph("Alex Rivera")
    doc.add_paragraph("alex@example.com | +1 555 010 0199")
    doc.add_paragraph("Work Experience", style="Heading 1")
    for t in LINES:
        doc.add_paragraph(t, style="List Bullet")
    doc.add_paragraph("Education", style="Heading 1")
    doc.add_paragraph("B.S. Information Systems, State University, Dec 2021")
    path = tmp_path / "linear.docx"
    doc.save(path)
    r = audit_resume_file(path, RUBRIC_PATH)
    assert r.overall_status == "pass", r.findings
    assert r.raw_extracted_text.splitlines()[0] == "Alex Rivera"


def test_run_dir_adapter_finds_newest_files_and_caches(tmp_path):
    assert audit_run_dir(tmp_path, RUBRIC_PATH) is None
    doc = Document()
    doc.add_paragraph("Alex Rivera alex@example.com +1 555 010 0199")
    old, new = tmp_path / "old.docx", tmp_path / "new.docx"
    doc.save(old)
    doc.save(new)
    os.utime(old, (time.time() - 60, time.time() - 60))
    assert run_files(tmp_path) == (None, new)
    a = audit_run_dir(tmp_path, RUBRIC_PATH)
    assert isinstance(a, RunAudit) and set(a.reports) == {"docx"}
    assert audit_run_dir(tmp_path, RUBRIC_PATH) is a  # unchanged files: cached
    d = a.to_dict()
    assert set(d) == {"overall_status", "reports"} and d["reports"]["docx"]["raw_extracted_text"]
