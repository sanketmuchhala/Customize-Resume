from __future__ import annotations

import json

import pytest

from tailor.ats_audit import audit_resume_file

from .fixtures import CONTACT, build_docx


def ids(report):
    return {finding.check_id for finding in report.findings}


def test_clean_docx_passes_with_raw_text_and_no_mutation(tmp_path):
    path = tmp_path / "clean.docx"
    build_docx(path)
    before = path.read_bytes()
    report = audit_resume_file(path)
    assert report.overall_status == "pass", report.findings
    assert report.findings == []
    assert CONTACT in report.raw_extracted_text
    assert report.raw_extracted_text.index("Work Experience") < report.raw_extracted_text.index("Education")
    assert path.read_bytes() == before
    assert json.loads(json.dumps(report.to_dict()))["overall_status"] == "pass"


@pytest.mark.parametrize("region", ["header", "footer", "table", "textbox", "page_two"])
def test_contact_must_be_in_first_page_main_body(tmp_path, region):
    path = tmp_path / "peripheral.docx"
    build_docx(path, contact_region=region)
    report = audit_resume_file(path)
    assert report.overall_status == "fail"
    finding = next(f for f in report.findings if f.check_id == "contact_in_body")
    assert finding.severity == "fail"
    assert CONTACT in report.raw_extracted_text
    if region in {"table", "textbox"}:
        assert "column_order_integrity" in ids(report)


def test_header_duplicate_is_a_warning_not_missing_contact(tmp_path):
    path = tmp_path / "duplicate.docx"
    doc = build_docx(path)
    doc.sections[0].header.paragraphs[0].text = CONTACT
    doc.save(path)
    report = audit_resume_file(path)
    assert report.overall_status == "warn"
    assert next(f for f in report.findings if f.check_id == "contact_in_body").severity == "warn"


@pytest.mark.parametrize("options, check", [
    ({"mixed_dates": True}, "date_format_consistency"),
    ({"year_only": True}, "date_format_consistency"),
    ({"decorative": True}, "bullet_hygiene"),
    ({"empty_bullet": True}, "bullet_hygiene"),
    ({"heading": "My Journey"}, "standard_section_headings"),
    ({"heading": "Toolbox"}, "standard_section_headings"),
    ({"stranded": True}, "stranded_headings"),
])
def test_docx_diagnostics(tmp_path, options, check):
    path = tmp_path / "case.docx"
    build_docx(path, **options)
    report = audit_resume_file(path)
    assert report.overall_status == "warn", report.findings
    assert check in ids(report)


def test_unfamiliar_styled_heading_after_intro_is_flagged(tmp_path):
    path = tmp_path / "heading.docx"
    build_docx(path, heading="Selected Contributions")
    report = audit_resume_file(path)
    assert "standard_section_headings" in ids(report)


def test_empty_docx_has_selectable_text_failure(tmp_path):
    from docx import Document

    path = tmp_path / "empty.docx"
    Document().save(path)
    report = audit_resume_file(path)
    assert report.overall_status == "fail"
    assert "selectable_text" in ids(report)


def test_docx_multi_column_section_is_flagged(tmp_path):
    from docx.oxml.ns import qn

    path = tmp_path / "columns.docx"
    document = build_docx(path)
    document.sections[0]._sectPr.find(qn("w:cols")).set(qn("w:num"), "2")
    document.save(path)
    assert "column_order_integrity" in ids(audit_resume_file(path))


def test_next_page_section_break_excludes_later_contacts(tmp_path):
    from docx import Document
    from docx.enum.section import WD_SECTION

    document = Document()
    document.add_paragraph("Alex Example")
    document.add_paragraph("Summary", style="Heading 1")
    document.add_paragraph("Synthetic resume content")
    document.add_section(WD_SECTION.NEW_PAGE)
    document.add_paragraph(CONTACT)
    path = tmp_path / "section.docx"
    document.save(path)
    report = audit_resume_file(path)
    assert "contact_in_body" in ids(report)
    assert report.metadata["explicit_page_count"] == 2


def test_page_break_before_first_paragraph_does_not_invent_a_blank_page(tmp_path):
    path = tmp_path / "first_paragraph.docx"
    document = build_docx(path)
    document.paragraphs[0].paragraph_format.page_break_before = True
    document.save(path)
    report = audit_resume_file(path)
    assert report.overall_status == "pass", report.findings
    assert report.metadata["explicit_page_count"] == 1


def test_nested_textbox_raw_text_preserves_xml_leaf_order_once(tmp_path):
    from docx.oxml import OxmlElement

    path = tmp_path / "inline.docx"
    document = build_docx(path)
    paragraph = document.add_paragraph("Before box ")
    box = OxmlElement("w:txbxContent")
    inner = OxmlElement("w:p")
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "Inside box"
    run.append(text)
    inner.append(run)
    box.append(inner)
    paragraph._p.append(box)
    paragraph.add_run(" After box")
    document.save(path)
    raw = audit_resume_file(path).raw_extracted_text
    assert raw.index("Before box") < raw.index("Inside box") < raw.index("After box")
    assert raw.count("Inside box") == 1
