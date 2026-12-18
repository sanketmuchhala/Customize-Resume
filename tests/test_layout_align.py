"""Phase 3: section headings and their content are left-aligned; nothing else moves."""

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt

from tailor.config import load_settings
from tailor.template.normalize import normalize_docx
from tests.fixtures.build_docx import build


def _jc(p):
    jc = p._p.pPr.find(qn("w:jc")) if p._p.pPr is not None else None
    return None if jc is None else jc.get(qn("w:val"))


def test_headings_move_left_and_keep_their_formatting(tmp_path):
    src = build(tmp_path / "in.docx")  # synthetic resume: centered headings
    before = Document(str(src))
    report = normalize_docx(src, tmp_path / "out.docx")
    after = Document(str(tmp_path / "out.docx"))
    headings = ["Education", "Skills", "Professional Experience", "Certifications", "Projects"]
    moved = [after.paragraphs[i].text for i in report.left_aligned]
    assert moved == headings
    for b, a in zip(before.paragraphs, after.paragraphs):
        if a.text in headings:
            assert _jc(b) == "center" and _jc(a) == "left"
            # Same runs, font, size, bold and spacing.
            assert [(r.text, r.bold, r.font.size) for r in a.runs] == [(r.text, r.bold, r.font.size) for r in b.runs]
            assert a.paragraph_format.space_before == b.paragraph_format.space_before
            assert a.paragraph_format.space_after == b.paragraph_format.space_after


def test_name_block_before_the_first_heading_stays_centered(tmp_path):
    doc = Document()
    name = doc.add_paragraph("Alex Rivera")
    name.alignment = WD_ALIGN_PARAGRAPH.CENTER
    contact = doc.add_paragraph("Springfield, Ohio | alex@example.com")
    contact.alignment = WD_ALIGN_PARAGRAPH.CENTER
    h = doc.add_paragraph("Experience")
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    note = doc.add_paragraph("A centered line inside a section")
    note.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.save(str(tmp_path / "in.docx"))

    report = normalize_docx(tmp_path / "in.docx", tmp_path / "out.docx")
    out = Document(str(tmp_path / "out.docx")).paragraphs
    assert _jc(out[0]) == "center" and _jc(out[1]) == "center"
    assert _jc(out[2]) == "left" and _jc(out[3]) == "left"
    assert report.left_aligned == [2, 3]


def test_heading_centered_by_its_style_gets_a_paragraph_override(tmp_path):
    doc = Document()
    style = doc.styles.add_style("Section Head", 1)  # paragraph style
    style.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    style.font.size = Pt(12.5)
    doc.add_paragraph("Skills", style="Section Head")
    doc.save(str(tmp_path / "in.docx"))

    normalize_docx(tmp_path / "in.docx", tmp_path / "out.docx")
    out = Document(str(tmp_path / "out.docx"))
    p = out.paragraphs[0]
    assert _jc(p) == "left"
    assert p.style.name == "Section Head"  # the style itself is untouched
    assert out.styles["Section Head"].paragraph_format.alignment == WD_ALIGN_PARAGRAPH.CENTER


def test_left_align_can_be_turned_off(tmp_path):
    src = build(tmp_path / "in.docx")
    report = normalize_docx(src, tmp_path / "out.docx", left_align=False)
    assert report.left_aligned == []


@pytest.mark.libreoffice
def test_before_after_differs_only_on_moved_lines(tmp_path):
    from tailor.render.golden import find_pdftoppm, run_before_after

    soffice, pdftoppm = load_settings().soffice(), find_pdftoppm()
    if not soffice or not pdftoppm:
        pytest.skip("needs LibreOffice and pdftoppm")
    res = run_before_after(build(tmp_path / "in.docx"), tmp_path / "ba", soffice, pdftoppm)
    assert len(res.moved) == 5
    assert res.before_pages == res.after_pages and res.text_match
    assert any(p.ratio > 0 for p in res.pages), "the headings should have moved"
    assert res.passed, [(p.page, p.unexplained_rows) for p in res.pages]
