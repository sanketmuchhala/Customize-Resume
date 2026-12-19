import pytest

from tailor.ats_audit import audit_resume_file

from .fixtures import CONTACT, build_pdf


def ids(report):
    return {finding.check_id for finding in report.findings}


def test_pdf_builder_produces_real_selectable_embedded_fixture(tmp_path):
    """Validate fixture structure even when the optional extraction stack is absent."""
    from pypdf import PdfReader

    path = build_pdf(tmp_path / "fixture.pdf")
    reader = PdfReader(path)
    assert CONTACT in reader.pages[0].extract_text()
    assert "Work Experience" in reader.pages[0].extract_text()
    font = reader.pages[0]["/Resources"]["/Font"]["/F1"]
    assert "/FontFile2" in font["/DescendantFonts"][0].get_object()["/FontDescriptor"]


def test_clean_pdf_passes_with_all_three_text_orders(tmp_path, pdf_stack):
    path = build_pdf(tmp_path / "clean.pdf")
    original = path.read_bytes()
    report = audit_resume_file(path)
    assert report.overall_status == "pass", report.findings
    for text in (report.raw_extracted_text, report.spatial_extracted_text, report.text_flow_extracted_text):
        assert CONTACT in text
        assert "Work Experience" in text
    assert path.read_bytes() == original


@pytest.mark.parametrize("options", [{"header_contact": True}, {"footer_contact": True}])
def test_pdf_peripheral_contacts_fail(tmp_path, pdf_stack, options):
    report = audit_resume_file(build_pdf(tmp_path / "header.pdf", **options))
    assert report.overall_status == "fail"
    assert "contact_in_body" in ids(report)
    assert CONTACT in report.raw_extracted_text


@pytest.mark.parametrize("order", ["interleaved", "column_major"])
def test_pdf_columns_are_flagged_in_both_stream_orders(tmp_path, pdf_stack, order):
    report = audit_resume_file(build_pdf(tmp_path / "columns.pdf", columns=order))
    assert report.overall_status == "warn", report.findings
    assert "column_order_integrity" in ids(report)
    assert "Python SQL testing" in report.spatial_extracted_text


@pytest.mark.parametrize("options, check", [
    ({"mixed_dates": True}, "date_format_consistency"),
    ({"decorative": True}, "bullet_hygiene"),
    ({"empty_bullet": True}, "bullet_hygiene"),
    ({"stranded": True}, "stranded_headings"),
    ({"heading": "My Journey"}, "standard_section_headings"),
    ({"embedded": False}, "font_embedding"),
])
def test_pdf_diagnostics(tmp_path, pdf_stack, options, check):
    report = audit_resume_file(build_pdf(tmp_path / "case.pdf", **options))
    assert report.overall_status == "warn", report.findings
    assert check in ids(report)


def test_image_only_pdf_fails_selectable_text(tmp_path, pdf_stack):
    report = audit_resume_file(build_pdf(tmp_path / "scan.pdf", no_text=True))
    assert report.overall_status == "fail"
    assert not report.raw_extracted_text.strip()
    assert "selectable_text" in ids(report)


def test_corrupt_pdf_returns_structured_failure(tmp_path, pdf_stack):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.7\ninvalid document")
    report = audit_resume_file(path)
    assert report.overall_status == "fail"
    assert "extraction_error" in ids(report)
