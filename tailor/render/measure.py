"""Measure how full a rendered PDF is, from the PDF itself.

Page fill is read from where text actually sits on the last page, so it reflects
what LibreOffice laid out, not an estimate.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PageFill:
    pages: int
    last_fill: float  # share of the last page's usable height that holds text, 0 to 1

    @property
    def units(self) -> float:
        """Length in pages: 1.5 means one full page and half of the second."""
        return round(self.pages - 1 + self.last_fill, 3) if self.pages else 0.0


def page_fill(pdf: Path, margin_top: float, margin_bottom: float) -> PageFill:
    """Pages, and how far down the usable area of the last page the text reaches.

    Text in the bottom margin (a footer) is ignored. Margins are in points.
    """
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf))
    try:
        n = len(doc)
        if not n:
            return PageFill(0, 0.0)
        page = doc[n - 1]
        height = page.get_height()
        usable = height - margin_top - margin_bottom
        text = page.get_textpage()
        try:
            lowest = None  # smallest bottom y in PDF space (origin at the bottom)
            for i in range(text.count_chars()):
                if not text.get_text_range(i, 1).strip():
                    continue
                _, bottom, _, top = text.get_charbox(i)
                if top < margin_bottom:  # footer
                    continue
                lowest = bottom if lowest is None else min(lowest, bottom)
        finally:
            text.close()
            page.close()
        if lowest is None or usable <= 0:
            return PageFill(n, 0.0)
        used = (height - margin_top) - lowest
        return PageFill(n, round(max(0.0, min(1.0, used / usable)), 3))
    finally:
        doc.close()
