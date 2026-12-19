"""Build synthetic DOCX/PDF files in tmp_path; never read a user's resume.

The small PDF writer uses existing pypdf/fontTools dependencies. Its font is
generated from geometric outlines, embedded with a Unicode map, and contains no
licensed system font. ReportLab, LibreOffice, and network access are unnecessary.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

CONTACT = "alex@example.test | +1 (202) 555-0142"
CLEAN_LINES = [
    "Alex Example",
    CONTACT,
    "Summary",
    "Built reliable software for a fictional research team.",
    "Work Experience",
    "Example Engineer at Synthetic Company",
    "Jan 2024 - Dec 2024",
    "Delivered 12 verified reports for the sample project.",
    "Education",
    "Example University, Computer Science",
    "Skills",
    "Python, SQL, testing",
]


def build_docx(path: Path, *, contact_region: str = "body", mixed_dates: bool = False,
               decorative: bool = False, empty_bullet: bool = False, heading: str = "Work Experience",
               stranded: bool = False, year_only: bool = False):
    from docx import Document
    from docx.oxml import OxmlElement

    document = Document()
    for index, text in enumerate(CLEAN_LINES):
        if text == CONTACT:
            if contact_region == "body":
                document.add_paragraph(text)
            elif contact_region == "header":
                document.sections[0].header.paragraphs[0].text = text
            elif contact_region == "footer":
                document.sections[0].footer.paragraphs[0].text = text
            elif contact_region == "table":
                document.add_table(rows=1, cols=1).cell(0, 0).text = text
            elif contact_region == "textbox":
                # WordprocessingML textbox container; no drawing geometry needed
                # for a structural extraction fixture.
                paragraph = document.add_paragraph()
                box = OxmlElement("w:txbxContent")
                content = OxmlElement("w:p")
                run = OxmlElement("w:r")
                value = OxmlElement("w:t")
                value.text = text
                run.append(value)
                content.append(run)
                box.append(content)
                paragraph._p.append(box)
            elif contact_region == "page_two":
                pass
            else:
                raise ValueError(contact_region)
            continue
        if text == "Work Experience":
            text = heading
        if text == "Jan 2024 - Dec 2024" and mixed_dates:
            text = "Jan 2024 - 05/2023"
        if text == "Jan 2024 - Dec 2024" and year_only:
            text = "Jan 2024 - 2025"
        if decorative and index == 7:
            text = "\uf0b7 " + text
        paragraph = document.add_paragraph(text)
        if text in {"Summary", heading, "Education", "Skills"}:
            paragraph.style = "Heading 1"
    if empty_bullet:
        document.add_paragraph("", style="List Bullet")
    if stranded:
        document.add_paragraph("Projects", style="Heading 1")
        document.add_page_break()
        document.add_paragraph("Synthetic page-two project content.")
    if contact_region == "page_two":
        document.add_page_break()
        document.add_paragraph(CONTACT)
    # Permit explicit multi-column fixtures in callers using the returned doc.
    document.save(path)
    return document


def _synthetic_font() -> tuple[bytes, dict[str, int]]:
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    characters = [chr(code) for code in range(32, 127)] + ["•", "\uf0b7", "🚀"]
    order = [".notdef"] + [f"g{index}" for index in range(1, len(characters) + 1)]
    font = FontBuilder(1000, isTTF=True)
    font.setupGlyphOrder(order)
    font.setupCharacterMap({ord(char): order[index] for index, char in enumerate(characters, start=1)})
    glyphs = {}
    for name in order:
        pen = TTGlyphPen(None)
        if name != order[1]:  # A space has no visible outline.
            pen.moveTo((50, 0))
            pen.lineTo((500, 0))
            pen.lineTo((500, 700))
            pen.lineTo((50, 700))
            pen.closePath()
        glyphs[name] = pen.glyph()
    font.setupGlyf(glyphs)
    font.setupHorizontalMetrics({name: (600, 0) for name in order})
    font.setupHorizontalHeader(ascent=800, descent=-200)
    font.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    font.setupNameTable({"familyName": "ATSSynthetic", "styleName": "Regular",
                         "uniqueFontIdentifier": "ATSSynthetic-Regular", "fullName": "ATSSynthetic Regular",
                         "psName": "ATSSynthetic"})
    font.setupPost()
    font.setupMaxp()
    font.font.recalcTimestamp = False
    font.font["head"].created = font.font["head"].modified = 2082844800
    output = BytesIO()
    font.save(output)
    return output.getvalue(), {char: index for index, char in enumerate(characters, start=1)}


def build_pdf(path: Path, *, header_contact: bool = False, footer_contact: bool = False,
              mixed_dates: bool = False, columns: str | None = None, no_text: bool = False,
              embedded: bool = True, decorative: bool = False, empty_bullet: bool = False,
              stranded: bool = False, heading: str = "Work Experience") -> Path:
    from pypdf import PdfWriter
    from pypdf.generic import (
        ArrayObject,
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
        NumberObject,
        TextStringObject,
    )

    writer = PdfWriter()

    def numbers(values):
        return ArrayObject([NumberObject(value) for value in values])

    def stream(data: bytes):
        value = DecodedStreamObject()
        value.set_data(data)
        return writer._add_object(value)

    font_data, gids = _synthetic_font()
    if embedded:
        descriptor = DictionaryObject({
            NameObject("/Type"): NameObject("/FontDescriptor"), NameObject("/FontName"): NameObject("/ATSSynthetic"),
            NameObject("/Flags"): NumberObject(32), NameObject("/FontBBox"): numbers([0, -200, 600, 800]),
            NameObject("/ItalicAngle"): NumberObject(0), NameObject("/Ascent"): NumberObject(800),
            NameObject("/Descent"): NumberObject(-200), NameObject("/CapHeight"): NumberObject(700),
            NameObject("/StemV"): NumberObject(80), NameObject("/FontFile2"): stream(font_data),
        })
        descendant = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/CIDFontType2"),
            NameObject("/BaseFont"): NameObject("/ATSSynthetic"),
            NameObject("/CIDSystemInfo"): DictionaryObject({
                NameObject("/Registry"): TextStringObject("Adobe"),
                NameObject("/Ordering"): TextStringObject("Identity"),
                NameObject("/Supplement"): NumberObject(0),
            }),
            NameObject("/FontDescriptor"): writer._add_object(descriptor),
            NameObject("/DW"): NumberObject(600), NameObject("/CIDToGIDMap"): NameObject("/Identity"),
        })
        cmap = (
            "/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
            "/CMapName /ATSSynthetic-UCS def /CMapType 2 def\n"
            "1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
            f"{len(gids)} beginbfchar\n"
            + "\n".join(f"<{gid:04X}> <{char.encode('utf-16-be').hex()}>" for char, gid in gids.items())
            + "\nendbfchar endcmap CMapName currentdict /CMap defineresource pop end end"
        ).encode("ascii")
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type0"),
            NameObject("/BaseFont"): NameObject("/ATSSynthetic"), NameObject("/Encoding"): NameObject("/Identity-H"),
            NameObject("/DescendantFonts"): ArrayObject([writer._add_object(descendant)]),
            NameObject("/ToUnicode"): stream(cmap),
        })
    else:
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
    font_ref = writer._add_object(font)

    def draw(text: str, x: float, y: float) -> str:
        encoded = ("".join(f"{gids[char]:04X}" for char in text) if embedded else text.encode("ascii").hex())
        return f"BT /F1 11 Tf 1 0 0 1 {x:g} {y:g} Tm <{encoded}> Tj ET\n"

    def add_page(content: str, image: bool = False):
        page = writer.add_blank_page(width=612, height=792)
        resources = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})})
        if image:
            picture = DecodedStreamObject()
            picture.set_data(bytes([240, 240, 240]))
            picture.update({NameObject("/Type"): NameObject("/XObject"),
                            NameObject("/Subtype"): NameObject("/Image"),
                            NameObject("/Width"): NumberObject(1), NameObject("/Height"): NumberObject(1),
                            NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
                            NameObject("/BitsPerComponent"): NumberObject(8)})
            resources[NameObject("/XObject")] = DictionaryObject({NameObject("/Im1"): writer._add_object(picture)})
            content = "q 450 0 0 650 60 70 cm /Im1 Do Q\n"
        page[NameObject("/Resources")] = resources
        page[NameObject("/Contents")] = stream(content.encode("ascii"))

    content = ""
    for index, original in enumerate(CLEAN_LINES):
        text = original
        if text == CONTACT and (header_contact or footer_contact):
            content += draw(text, 50, 775 if header_contact else 15)
            continue
        if text == "Work Experience":
            text = heading
        if text == "Jan 2024 - Dec 2024" and mixed_dates:
            text = "Jan 2024 - 05/2023"
        if decorative and index == 7:
            text = "\uf0b7 " + text
        content += draw(text, 50, 720 - index * 22)
    if columns:
        left = [("Built robust APIs", 50, 370 - i * 22) for i in range(4)]
        right = [("Python SQL testing", 340, 370 - i * 22) for i in range(4)]
        ordered = [item for pair in zip(left, right) for item in pair] if columns == "interleaved" else left + right
        content += "".join(draw(*item) for item in ordered)
    if empty_bullet:
        content += draw("•", 50, 250)
    if stranded:
        content += draw("Projects", 50, 55)
    add_page(content, image=no_text)
    if stranded:
        add_page(draw("Synthetic project details", 50, 720))
    # Do not expose local paths or personal metadata in synthetic artifacts.
    writer.add_metadata({"/Title": "Synthetic audit fixture", "/Producer": "ATS audit tests"})
    writer.write(path)
    writer.close()
    return path
