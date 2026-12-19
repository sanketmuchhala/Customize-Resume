"""Inspect OOXML body order and peripheral containers without rendering Word."""

from __future__ import annotations

from pathlib import Path

from .models import AuditFinding, Extraction, TextLine


def extract_docx(path: Path, config: dict) -> Extraction:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    document = Document(path)
    result = Extraction(metadata={
        "format": "docx",
        "pagination_basis": "Explicit page breaks/last-rendered breaks only; implicit Word pagination is not known.",
        "reading_order": "OOXML body order, then distinct header/footer parts; no visual reordering.",
        "checks_not_run": ["Implicit DOCX pagination and visual clipping", "PDF-only font embedding inspection"],
    })
    page = 1
    raw = []
    table_count = 0
    textbox_count = 0

    def is_inside(element, tag: str) -> bool:
        return any(parent.tag == qn(tag) for parent in element.iterancestors())

    def text_of(paragraph, *, textbox: bool = False) -> str:
        bits = []
        for element in paragraph.iter():
            if not textbox and is_inside(element, "w:txbxContent"):
                continue
            if element.tag == qn("w:t"):
                bits.append(element.text or "")
            elif element.tag == qn("w:tab"):
                bits.append("\t")
            elif element.tag == qn("w:lastRenderedPageBreak"):
                bits.append("\f")
            elif element.tag == qn("w:br"):
                bits.append("\f" if element.get(qn("w:type")) == "page" else "\n")
        return "".join(bits)

    def xml_order_text(element) -> str:
        """Flatten text leaves once in encounter order, including nested boxes."""
        if element.tag == qn("w:t"):
            return element.text or ""
        if element.tag == qn("w:tab"):
            return "\t"
        if element.tag in {qn("w:br"), qn("w:lastRenderedPageBreak")}:
            return "\n"
        text = "".join(xml_order_text(child) for child in element)
        return text + ("\n" if element.tag in {qn("w:p"), qn("w:tc")} else "")

    raw.append(xml_order_text(document.element.body))

    def add_paragraph(paragraph, region: str, *, textbox: bool = False) -> None:
        nonlocal page
        wrapper = Paragraph(paragraph, document)
        style = wrapper.style
        style_name = style.name.casefold() if style is not None else ""
        properties = paragraph.find(qn("w:pPr"))
        break_before = properties.find(qn("w:pageBreakBefore")) if properties is not None else None
        if (region in {"body", "table", "textbox"} and break_before is not None
                and break_before.get(qn("w:val"), "true") not in {"0", "false", "off"}
                and any(line.page == page and line.text.strip()
                        and line.region in {"body", "table", "textbox"} for line in result.lines)):
            page += 1
        text = text_of(paragraph, textbox=textbox)
        numbered = ((properties is not None and properties.find(qn("w:numPr")) is not None)
                    or "list bullet" in style_name or "list number" in style_name)
        heading = style_name.startswith("heading") or (
            properties is not None and properties.find(qn("w:outlineLvl")) is not None)
        fragments = text.split("\f")
        for index, fragment in enumerate(fragments):
            if index and region in {"body", "table", "textbox"}:
                page += 1
            for line in fragment.split("\n"):
                result.lines.append(TextLine(line, page=page, region=region, heading_candidate=heading,
                                             empty_bullet=numbered and not line.strip()))

    for block in document.element.body:
        if block.tag == qn("w:p"):
            add_paragraph(block, "body")
        elif block.tag == qn("w:tbl"):
            table_count += 1
            for paragraph in block.iter(qn("w:p")):
                if not is_inside(paragraph, "w:txbxContent"):
                    add_paragraph(paragraph, "table")
        # Textboxes are excluded above and collected separately, never silently
        # promoted to ordinary paragraphs for the contact-in-body check.
        for textbox in block.iter(qn("w:txbxContent")):
            textbox_count += 1
            for paragraph in textbox.iter(qn("w:p")):
                add_paragraph(paragraph, "textbox", textbox=True)
        if block.tag == qn("w:p"):
            properties = block.find(qn("w:pPr"))
            section_break = properties.find(qn("w:sectPr")) if properties is not None else None
            if section_break is not None:
                kind = section_break.find(qn("w:type"))
                if kind is None or kind.get(qn("w:val"), "nextPage") != "continuous":
                    page += 1

    seen_parts = set()
    for section in document.sections:
        for name in ("header", "first_page_header", "even_page_header",
                     "footer", "first_page_footer", "even_page_footer"):
            container = getattr(section, name)
            # Do not create a missing header/footer part by accessing .part.
            if container.is_linked_to_previous:
                continue
            part_name = str(container.part.partname)
            if part_name in seen_parts:
                continue
            seen_parts.add(part_name)
            raw.append(xml_order_text(container._element))
            for paragraph in container._element.iter(qn("w:p")):
                add_paragraph(paragraph, "header" if "header" in name else "footer", textbox=True)

    multi_columns = any(int(cols.get(qn("w:num"), "1")) > 1
                        for cols in document.element.body.iter(qn("w:cols")))
    if table_count or textbox_count or multi_columns:
        result.findings.append(AuditFinding(
            "column_order_integrity", "warn", "Layout containers need reading-order review",
            f"Body tables: {table_count}; textboxes: {textbox_count}; multi-column section: {multi_columns}. "
            "Raw text follows XML order, which may differ from the visible layout.",
            "Use ordinary single-column paragraphs, or compare a linear export with the rendered document.",
        ))
    result.raw_text = "\n".join(raw).strip()
    result.metadata.update({"explicit_page_count": page, "table_count": table_count, "textbox_count": textbox_count})
    return result
