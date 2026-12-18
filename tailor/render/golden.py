"""Golden check: does the untailored render look exactly like the master resume?

The master's reference copy (see tailor/template/normalize.py) and the master
rendered through the template with no tailoring are both converted to PDF by
LibreOffice, rasterized at 150 dpi with pdftoppm, and compared page by page:
page count, extracted text (whitespace ignored) and the share of pixels that
differ. Side-by-side images (reference | render | differences in red) are
written so a person can look at them too.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader

from tailor.models import MasterResume
from tailor.render.docx_render import render_docx, untailored
from tailor.render.fonts import check_fonts
from tailor.render.pdf import docx_to_pdf_many
from tailor.template.build import ensure_template

DPI = 150
# A pixel counts as different when its grey level moves by more than this (0-255),
# which ignores anti-aliasing noise.
PIXEL_TOLERANCE = 48
# Largest share of differing pixels allowed on any page.
MAX_PAGE_DIFF = 0.002


class GoldenError(RuntimeError):
    pass


def find_pdftoppm() -> str | None:
    found = shutil.which("pdftoppm")
    if found:
        return found
    candidates: list[str] = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages", "*Poppler*",
                                             "*", "Library", "bin", "pdftoppm.exe"))
        candidates += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Links", "pdftoppm.exe"))
    candidates += glob.glob(r"C:\Program Files\poppler*\Library\bin\pdftoppm.exe")
    candidates += glob.glob(r"C:\Program Files\poppler*\bin\pdftoppm.exe")
    candidates += ["/opt/homebrew/bin/pdftoppm", "/usr/local/bin/pdftoppm", "/usr/bin/pdftoppm"]
    return next((c for c in candidates if os.path.exists(c)), None)


def rasterize(pdf: Path, prefix: Path, pdftoppm: str, dpi: int = DPI) -> list[Path]:
    for old in prefix.parent.glob(prefix.name + "-*.png"):
        old.unlink()
    subprocess.run([pdftoppm, "-r", str(dpi), "-png", str(pdf), str(prefix)], check=True,
                   capture_output=True, timeout=120)
    pages = sorted(prefix.parent.glob(prefix.name + "-*.png"),
                   key=lambda p: int(re.search(r"-(\d+)\.png$", p.name).group(1)))
    return pages


def pdf_text(pdf: Path) -> list[str]:
    return [page.extract_text() or "" for page in PdfReader(str(pdf)).pages]


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


@dataclass
class PageDiff:
    page: int
    ratio: float  # share of pixels that differ
    box: tuple[int, int, int, int] | None  # bounding box of the differences
    image: Path | None = None  # side-by-side picture


@dataclass
class GoldenResult:
    reference_pdf: Path
    rendered_pdf: Path
    reference_pages: int
    rendered_pages: int
    text_match: bool
    text_diff: list[str] = field(default_factory=list)
    pages: list[PageDiff] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return (self.reference_pages == self.rendered_pages and self.text_match
                and all(p.ratio <= MAX_PAGE_DIFF for p in self.pages))


def compare_images(a_path: Path, b_path: Path, out: Path | None) -> tuple[float, tuple | None]:
    from PIL import Image, ImageChops, ImageOps

    a = Image.open(a_path).convert("L")
    b = Image.open(b_path).convert("L")
    if a.size != b.size:
        b = b.resize(a.size)
    mask = ImageChops.difference(a, b).point(lambda v: 255 if v > PIXEL_TOLERANCE else 0)
    hist = mask.histogram()
    ratio = hist[255] / (a.size[0] * a.size[1])
    if out is not None:
        w, h = a.size
        overlay = ImageOps.colorize(b, black="#9ca3af", white="white").convert("RGB")
        overlay.paste((220, 38, 38), mask=mask)
        sheet = Image.new("RGB", (w * 3 + 40, h), "white")
        sheet.paste(a.convert("RGB"), (0, 0))
        sheet.paste(b.convert("RGB"), (w + 20, 0))
        sheet.paste(overlay, (2 * w + 40, 0))
        sheet.save(out)
    return ratio, mask.getbbox()


def _text_diff(a: str, b: str) -> list[str]:
    import difflib

    al = [x for x in a.splitlines() if x.strip()]
    bl = [x for x in b.splitlines() if x.strip()]
    if _squash(a) == _squash(b):
        return []
    return [d for d in difflib.unified_diff(al, bl, "reference", "rendered", lineterm="", n=0)
            if not d.startswith(("---", "+++", "@@"))][:20]


def run_golden(master: MasterResume, master_docx: Path, out_dir: Path, soffice: str,
               pdftoppm: str | None = None) -> GoldenResult:
    pdftoppm = pdftoppm or find_pdftoppm()
    if not pdftoppm:
        raise GoldenError("pdftoppm was not found. Install Poppler (Windows: `winget install "
                          "oschwartz10612.Poppler`, macOS: `brew install poppler`, Linux: "
                          "`apt install poppler-utils`).")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tp = ensure_template(Path(master_docx))
    ref_docx = out_dir / "reference.docx"
    shutil.copyfile(tp.reference, ref_docx)
    ren_docx = render_docx(untailored(master), master, out_dir / "rendered.docx", template=tp)
    ref_pdf, ren_pdf = docx_to_pdf_many([ref_docx, ren_docx], soffice)
    check_fonts(ref_docx, ref_pdf)
    check_fonts(ren_docx, ren_pdf)

    ref_text, ren_text = pdf_text(ref_pdf), pdf_text(ren_pdf)
    ref_png = rasterize(ref_pdf, out_dir / "reference", pdftoppm)
    ren_png = rasterize(ren_pdf, out_dir / "rendered", pdftoppm)
    result = GoldenResult(
        reference_pdf=ref_pdf, rendered_pdf=ren_pdf,
        reference_pages=len(ref_png), rendered_pages=len(ren_png),
        text_match=_squash("".join(ref_text)) == _squash("".join(ren_text)),
        text_diff=_text_diff("\n".join(ref_text), "\n".join(ren_text)),
    )
    for k, (a, b) in enumerate(zip(ref_png, ren_png), 1):
        side = out_dir / f"side-by-side-{k}.png"
        ratio, box = compare_images(a, b, side)
        result.pages.append(PageDiff(page=k, ratio=ratio, box=box, image=side))
    return result


def report(result: GoldenResult) -> str:
    lines = [f"Pages: reference {result.reference_pages}, rendered {result.rendered_pages}",
             f"Text: {'same' if result.text_match else 'DIFFERENT'}"]
    lines += [f"  {d}" for d in result.text_diff]
    for p in result.pages:
        verdict = "ok" if p.ratio <= MAX_PAGE_DIFF else "TOO DIFFERENT"
        lines.append(f"Page {p.page}: {p.ratio:.4%} of pixels differ ({verdict})"
                     + (f", around {p.box}" if p.box else "") + (f"  -> {p.image}" if p.image else ""))
    lines.append("PASS" if result.passed else "FAIL")
    return "\n".join(lines)


# ---------- before/after: the left-alignment change and nothing else ----------


@dataclass
class AlignPage:
    page: int
    ratio: float  # share of pixels that differ between before and after
    unexplained_rows: int  # differing pixel rows that are not on a moved line
    image: Path | None = None  # before | after | differences


@dataclass
class AlignResult:
    before_pdf: Path
    after_pdf: Path
    moved: list[str]  # text of every paragraph that went from centered to left
    before_pages: int
    after_pages: int
    text_match: bool
    pages: list[AlignPage] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return (self.before_pages == self.after_pages and self.text_match
                and all(p.unexplained_rows == 0 for p in self.pages))


def _line_bands(pdf: Path, texts: list[str], dpi: int) -> dict[int, list[tuple[int, int]]]:
    """Pixel-row bands (per page, 1-based) of lines whose text is one of texts."""
    import pypdfium2 as pdfium

    wanted = {_squash(t) for t in texts if t.strip()}
    bands: dict[int, list[tuple[int, int]]] = {}
    doc = pdfium.PdfDocument(str(pdf))
    try:
        for k, page in enumerate(doc, 1):
            height = page.get_height()
            tp = page.get_textpage()
            # Group characters into lines by vertical centre; descenders (p, g, y) move a
            # character's bottom edge but barely move its centre.
            chars_all: list[tuple[float, float, str]] = []
            for i in range(tp.count_chars()):
                ch = tp.get_text_range(i, 1)
                if not ch.strip():
                    continue
                _, bottom, _, top = tp.get_charbox(i)
                chars_all.append((bottom, top, ch))
            tp.close()
            rows: list[list[tuple[float, float, str]]] = []
            for c in chars_all:  # text order, so a line's characters come together
                mid = (c[0] + c[1]) / 2
                if rows and abs((rows[-1][0][0] + rows[-1][0][1]) / 2 - mid) <= 4:
                    rows[-1].append(c)
                else:
                    rows.append([c])
            for chars in rows:
                if _squash("".join(c[2] for c in chars)) in wanted:
                    top = max(c[1] for c in chars)
                    bottom = min(c[0] for c in chars)
                    scale = dpi / 72
                    bands.setdefault(k, []).append((int((height - top) * scale) - 4,
                                                    int((height - bottom) * scale) + 4))
    finally:
        doc.close()
    return bands


def run_before_after(master_docx: Path, out_dir: Path, soffice: str,
                     pdftoppm: str | None = None) -> AlignResult:
    """Render the master with and without the left-alignment change and compare.

    Passes when both have the same pages and text, and every differing pixel row
    lies on a line that was moved from centered to left.
    """
    from docx import Document
    from PIL import Image, ImageChops

    from tailor.template.normalize import normalize_docx

    pdftoppm = pdftoppm or find_pdftoppm()
    if not pdftoppm:
        raise GoldenError("pdftoppm was not found. Install Poppler.")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    before_docx, after_docx = out_dir / "before.docx", out_dir / "after.docx"
    normalize_docx(Path(master_docx), before_docx, left_align=False)
    report_ = normalize_docx(Path(master_docx), after_docx, left_align=True)
    paras = Document(str(after_docx)).paragraphs
    moved = [paras[i].text for i in report_.left_aligned]
    before_pdf, after_pdf = docx_to_pdf_many([before_docx, after_docx], soffice)
    b_png = rasterize(before_pdf, out_dir / "before", pdftoppm)
    a_png = rasterize(after_pdf, out_dir / "after", pdftoppm)
    bands_b = _line_bands(before_pdf, moved, DPI)
    bands_a = _line_bands(after_pdf, moved, DPI)
    result = AlignResult(
        before_pdf=before_pdf, after_pdf=after_pdf, moved=moved,
        before_pages=len(b_png), after_pages=len(a_png),
        text_match=_squash("".join(pdf_text(before_pdf))) == _squash("".join(pdf_text(after_pdf))),
    )
    for k, (b, a) in enumerate(zip(b_png, a_png), 1):
        side = out_dir / f"before-after-{k}.png"
        ratio, _ = compare_images(b, a, side)
        mask = ImageChops.difference(Image.open(b).convert("L"), Image.open(a).convert("L")) \
            .point(lambda v: 255 if v > PIXEL_TOLERANCE else 0)
        w, h = mask.size
        allowed = bands_b.get(k, []) + bands_a.get(k, [])
        rows = mask.resize((1, h), Image.Resampling.BOX).point(lambda v: 255 if v > 0 else 0)
        diff_rows = [y for y in range(h) if rows.getpixel((0, y))]
        unexplained = [y for y in diff_rows if not any(lo <= y <= hi for lo, hi in allowed)]
        result.pages.append(AlignPage(page=k, ratio=ratio, unexplained_rows=len(unexplained), image=side))
    return result


def align_report(result: AlignResult) -> str:
    lines = [f"Moved from centered to left ({len(result.moved)}): " + ", ".join(result.moved),
             f"Pages: before {result.before_pages}, after {result.after_pages}",
             f"Text: {'same' if result.text_match else 'DIFFERENT'}"]
    for p in result.pages:
        lines.append(f"Page {p.page}: {p.ratio:.4%} of pixels differ; "
                     + ("all on moved lines" if not p.unexplained_rows else
                        f"{p.unexplained_rows} differing pixel rows are NOT on a moved line")
                     + (f"  -> {p.image}" if p.image else ""))
    lines.append("PASS" if result.passed else "FAIL")
    return "\n".join(lines)
