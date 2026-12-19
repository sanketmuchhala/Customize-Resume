from __future__ import annotations

import pytest

from tailor.ats_audit import audit_resume_file, load_rubric
from tailor.ats_audit.checks import shared_checks
from tailor.ats_audit.models import Extraction, TextLine
from tailor.ats_audit.pdf import _column_check, _font_resources

from .fixtures import build_docx


def test_size_limit_is_decimal_mb_and_rejects_before_parsing(tmp_path):
    path = tmp_path / "oversized.pdf"
    path.write_bytes(b"x" * 2_500_001)
    report = audit_resume_file(path)
    assert report.overall_status == "fail"
    assert [finding.check_id for finding in report.findings] == ["file_size_limit"]
    assert report.metadata["file_size_bytes"] == 2_500_001
    assert "2,500,000" in report.findings[0].detail


def test_exact_file_size_limit_is_allowed(tmp_path):
    from zipfile import ZIP_STORED, ZipFile

    path = tmp_path / "at_limit.docx"
    build_docx(path)
    # Padding belongs inside the ZIP; huge trailing bytes make a DOCX invalid.
    member = "test-padding.bin"
    overhead = 76 + 2 * len(member)
    padding = 2_500_000 - path.stat().st_size - overhead
    with ZipFile(path, "a", compression=ZIP_STORED) as archive:
        archive.writestr(member, b" " * padding)
    assert path.stat().st_size == 2_500_000
    report = audit_resume_file(path)
    assert "file_size_limit" not in {finding.check_id for finding in report.findings}
    assert report.overall_status == "pass", report.findings


@pytest.mark.parametrize("kind", ["missing", "directory", "unsupported", "corrupt_docx"])
def test_file_errors_are_structured(tmp_path, kind):
    path = tmp_path / "bad.docx"
    expected = "file_readable"
    if kind == "directory":
        path.mkdir()
    elif kind == "unsupported":
        path = tmp_path / "resume.txt"
        path.write_text("synthetic content")
        expected = "file_type"
    elif kind == "corrupt_docx":
        path.write_bytes(b"not an OOXML archive")
        expected = "extraction_error"
    report = audit_resume_file(path)
    assert report.overall_status == "fail"
    assert report.findings[0].check_id == expected


def test_decorative_unicode_and_empty_bullets():
    extracted = Extraction(raw_text="\uf0b7 example\n🚀 example\n•", lines=[TextLine("•")])
    findings = shared_checks(extracted, load_rubric()["layer_c"], is_pdf=True)
    finding = next(f for f in findings if f.check_id == "bullet_hygiene")
    assert "U+F0B7" in finding.detail and "U+1F680" in finding.detail
    assert "Empty bullets: 1" in finding.detail


def words_for(text, x, y):
    words = []
    for word in text.split():
        end = x + len(word) * 5
        words.append({"text": word, "x0": x, "x1": end, "top": y, "bottom": y + 11})
        x = end + 5
    return words


@pytest.mark.parametrize("stagger", [0, 11])
def test_column_comparison_detects_aligned_and_staggered_sidebar(stagger):
    left = [word for i in range(4) for word in words_for("Built robust APIs", 50, 200 + 22 * i)]
    right = [word for i in range(4) for word in words_for("Python SQL testing", 340, 200 + stagger + 22 * i)]
    spatial = sorted(left + right, key=lambda word: (word["top"], word["x0"]))
    flow = left + right
    raw = " ".join(word["text"] for word in flow)
    finding = _column_check(spatial, flow, raw, 612, 1, load_rubric()["layer_c"])
    assert finding is not None
    assert finding.check_id == "column_order_integrity"
    assert "column resets" in finding.detail


def test_right_aligned_dates_are_not_sidebar_columns():
    words = [word for i in range(4) for word in (
        words_for("Example Engineer", 50, 200 + 22 * i) + words_for("Jan 2024", 430, 200 + 22 * i))]
    raw = " ".join(word["text"] for word in words)
    assert _column_check(words, words, raw, 612, 1, load_rubric()["layer_c"]) is None


def test_dropped_text_is_reported_even_without_an_aligned_gutter():
    spatial = words_for("Python SQL testing", 50, 200) + words_for("Built robust services", 50, 220)
    flow = spatial[:3]
    raw = "Python SQL testing"
    finding = _column_check(spatial, flow, raw, 612, 1, load_rubric()["layer_c"])
    assert finding is not None
    assert "3/3" in finding.detail


def test_font_inspection_ignores_unused_fonts_and_checks_descendants_and_forms():
    from types import SimpleNamespace

    resources = {"Font": {
        "F1": {"BaseFont": "ABCDEF+Embedded", "FontDescriptor": {"FontFile2": object()}},
        "F2": {"BaseFont": "Helvetica"},
        "F3": {"BaseFont": "CIDFont", "DescendantFonts": [{"FontDescriptor": {}}]},
        "F4": {"BaseFont": "Type3Font", "Subtype": "Type3"},
    }}
    used = {"Embedded", "CIDFont", "Type3Font"}
    assert _font_resources(resources, used, lambda item: item) == {"CIDFont"}
    resources["XObject"] = {"Form1": SimpleNamespace(attrs={"Resources": {
        "Font": {"Nested": {"BaseFont": "NestedFont"}},
    }})}
    assert _font_resources(resources, used | {"NestedFont"}, lambda item: item) == {"CIDFont", "NestedFont"}
