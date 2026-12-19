"""Layer C: how an applicant tracking system is likely to read the exported files.

Plain code, no model calls. The PDF is read twice:
- pdfminer.six in raw content-stream order (no layout analysis), roughly what a
  simple parser that walks the file gets;
- pdfplumber in visual order (top to bottom, left to right, line by line), what a
  parser that reads the page like an image of text gets, and with
  use_text_flow=True.
The .docx is read in XML order, with headers, footers, tables and text boxes
noted. Each check is Pass, Warn or Fail with a reason. There is deliberately no
overall percentage: no one can know what every ATS does, so none is invented.
"""

from __future__ import annotations

import io
import re
import unicodedata
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

Status = Literal["pass", "warn", "fail"]

MAX_BYTES = int(2.5 * 1024 * 1024)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b")
STANDARD_BULLETS = set("•·-–*▪◦○")
DECORATIVE_BULLETS = set("➤➢►▶▸★☆✓✔✗✘◆◇❖■□●◉⬤→⇒✦✧❯»♦♣♠♥⚫⚪🔹🔸")
_BULLET_LINE = re.compile(r"^\s*([^\w\s(\[\"'$€£#@])\s*(.*)$")

_FULL_MONTH = r"(?:January|February|March|April|June|July|August|September|October|November|December)"
_ABBR_MONTH = r"(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\.?"
DATE_KINDS = {
    "full month (January 2024)": re.compile(rf"\b{_FULL_MONTH}\s+(?:19|20)\d{{2}}\b"),
    "short month (Jan 2024)": re.compile(rf"\b{_ABBR_MONTH}\s+(?:19|20)\d{{2}}\b"),
    "numeric (01/2024)": re.compile(r"\b(?:0?[1-9]|1[0-2])/(?:19|20)\d{2}\b"),
    "ISO (2024-01)": re.compile(r"\b(?:19|20)\d{2}-(?:0[1-9]|1[0-2])\b"),
}

# Checks whose failure means an ATS may not read the resume at all. Layer A caps its
# ATS category when one of these fails.
CRITICAL = {"text_selectable", "contact_found", "reading_order"}


class AtsCheck(BaseModel):
    id: str
    label: str
    status: Status
    detail: str = ""
    critical: bool = False


class AtsAudit(BaseModel):
    checks: list[AtsCheck] = []
    stream_text: str = ""  # pdfminer.six, raw content-stream order
    visual_text: str = ""  # pdfplumber, visual line order
    flow_text: str = ""  # pdfplumber, use_text_flow=True
    docx_text: str = ""  # .docx body in XML order
    pdf: str | None = None
    docx: str | None = None

    @property
    def critical_failures(self) -> list[AtsCheck]:
        return [c for c in self.checks if c.critical and c.status == "fail"]

    def counts(self) -> dict[str, int]:
        out = {"pass": 0, "warn": 0, "fail": 0}
        for c in self.checks:
            out[c.status] += 1
        return out


def _check(out: list[AtsCheck], cid: str, label: str, status: Status, detail: str = "") -> None:
    out.append(AtsCheck(id=cid, label=label, status=status, detail=detail, critical=cid in CRITICAL))


def _squash(text: str) -> str:
    """Letters and digits only, ligatures expanded (ﬁ -> fi), so the two readers compare fairly."""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text)).lower()


# ---------- PDF text, three ways ----------

def pdf_stream_text(pdf: Path) -> str:
    """Text in the order it is drawn in the content stream (no layout analysis)."""
    from pdfminer.converter import TextConverter
    from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
    from pdfminer.pdfpage import PDFPage

    out = io.StringIO()
    rm = PDFResourceManager()
    device = TextConverter(rm, out, laparams=None)
    try:
        with open(pdf, "rb") as f:
            interp = PDFPageInterpreter(rm, device)
            for page in PDFPage.get_pages(f):
                interp.process_page(page)
                out.write("\n")
    finally:
        device.close()
    return out.getvalue()


class _PdfLayout(BaseModel):
    visual: str
    flow: str
    pages: list[list[dict]]  # per page: text lines with "text", "top", "bottom"
    page_heights: list[float]
    chars_per_page: list[int]
    images_per_page: list[int]


def _pdf_layout(pdf: Path) -> _PdfLayout:
    import pdfplumber

    visual, flow, pages, heights, chars, images = [], [], [], [], [], []
    with pdfplumber.open(str(pdf)) as doc:
        for page in doc.pages:
            visual.append(page.extract_text() or "")
            flow.append(page.extract_text(use_text_flow=True) or "")
            lines = page.extract_text_lines(return_chars=False)
            pages.append([{"text": ln["text"], "top": float(ln["top"]), "bottom": float(ln["bottom"])}
                          for ln in lines])
            heights.append(float(page.height))
            chars.append(len(page.chars))
            images.append(len(page.images))
    return _PdfLayout(visual="\n".join(visual), flow="\n".join(flow), pages=pages, page_heights=heights,
                      chars_per_page=chars, images_per_page=images)


def reading_order_agreement(stream: str, visual_lines: list[str]) -> tuple[float, list[str]]:
    """Share of visual lines that appear whole, in one piece, in the stream text.

    On a one-column page nearly every line does. Where two columns sit side by
    side, a visual line joins text from both, which the stream keeps apart, so
    those lines are missing. Returns (share, lines that were not found).
    """
    hay = _squash(stream)
    eligible = [ln for ln in visual_lines if len(_squash(ln)) >= 12]
    if not eligible:
        return 1.0, []
    missing = [ln for ln in eligible if _squash(ln) not in hay]
    return 1 - len(missing) / len(eligible), missing


def _unembedded_fonts(pdf: Path) -> list[str]:
    from pypdf import PdfReader

    names: set[str] = set()
    for page in PdfReader(str(pdf)).pages:
        fonts = (page.get("/Resources") or {}).get("/Font") or {}
        for ref in fonts.values():
            font = ref.get_object()
            if font.get("/Subtype") == "/Type3":
                continue  # drawn from glyph procedures inside the PDF
            desc = font.get("/FontDescriptor")
            if desc is None and font.get("/DescendantFonts"):
                desc = font["/DescendantFonts"][0].get_object().get("/FontDescriptor")
            desc = desc.get_object() if desc is not None else None
            if desc is None or not any(k in desc for k in ("/FontFile", "/FontFile2", "/FontFile3")):
                names.add(str(font.get("/BaseFont", "?")).lstrip("/").split("+")[-1])
    return sorted(names)


# ---------- .docx ----------

class _DocxParts(BaseModel):
    body: str
    header_footer: str
    tables: int
    text_boxes: int


def _docx_parts(docx: Path) -> _DocxParts:
    from docx import Document
    from docx.oxml.ns import qn

    doc = Document(str(docx))
    body_el = doc.element.body
    lines = []
    for el in body_el.iter(qn("w:p")):
        text = "".join(t.text or "" for t in el.iter(qn("w:t")))
        if text.strip():
            lines.append(text)
    hf = []
    for section in doc.sections:
        for part in (section.header, section.footer, section.first_page_header, section.first_page_footer):
            try:
                if part.is_linked_to_previous and part is not section.header:
                    continue
                hf += [p.text for p in part.paragraphs if p.text.strip()]
                for tbl in part.tables:
                    hf += [c.text for row in tbl.rows for c in row.cells if c.text.strip()]
            except Exception:
                continue
    tables = sum(1 for t in doc.tables if len(t.columns) > 1)
    boxes = len(list(body_el.iter(qn("w:txbxContent"))))
    return _DocxParts(body="\n".join(lines), header_footer="\n".join(hf), tables=tables, text_boxes=boxes)


# ---------- checks on text ----------

def _norm_heading(line: str) -> str:
    return re.sub(r"[^a-z& ]+", "", line.lower()).strip()


def heading_lines(lines: list[str], standard: list[str], known: list[str] | None = None) -> list[str]:
    """Lines that look like section headings: a known heading, or a short all-caps line."""
    std = {_norm_heading(s) for s in standard} | {_norm_heading(k) for k in (known or [])}
    out = []
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s or i == 0:  # the first line is the name
            continue
        n = _norm_heading(s)
        letters = re.sub(r"[^A-Za-z]", "", s)
        if n in std or (letters and letters.isupper() and len(s.split()) <= 4 and not re.search(r"\d", s)):
            out.append(s)
    return out


def date_kinds(text: str) -> dict[str, int]:
    return {k: len(rx.findall(text)) for k, rx in DATE_KINDS.items() if rx.search(text)}


def _bullet_lines(lines: list[str]) -> list[tuple[str, str]]:
    out = []
    for ln in lines:
        m = _BULLET_LINE.match(ln)
        if m and (m.group(1) in STANDARD_BULLETS or m.group(1) in DECORATIVE_BULLETS):
            out.append((m.group(1), m.group(2)))
    return out


def audit_text_checks(text: str, out: list[AtsCheck], standard: list[str],
                      known_headings: list[str] | None = None) -> None:
    """Checks that need only the linear text (shared by PDF and .docx)."""
    lines = [ln for ln in text.splitlines() if ln.strip()]

    heads = heading_lines(lines, standard, known_headings)
    std = {_norm_heading(s) for s in standard}
    odd = [h for h in heads if _norm_heading(h) not in std]
    has = {_norm_heading(h) for h in heads}
    need = [("experience", ("experience", "work experience", "professional experience", "employment")),
            ("education", ("education",)), ("skills", ("skills", "technical skills"))]
    absent = [name for name, alts in need if not has & set(alts)]
    if odd:
        _check(out, "section_headings", "Standard section headings", "warn",
               f"Unusual headings an ATS may not map: {', '.join(odd[:5])}. Use Summary, Work Experience, "
               f"Education, Skills, Certifications.")
    elif absent:
        _check(out, "section_headings", "Standard section headings", "warn",
               f"No {', '.join(absent)} heading found.")
    else:
        _check(out, "section_headings", "Standard section headings", "pass",
               ", ".join(heads[:8]) or "none found")

    kinds = date_kinds(text)
    if len(kinds) > 1:
        _check(out, "date_format", "One date format", "warn",
               "Mixed: " + "; ".join(f"{k} x{n}" for k, n in kinds.items()))
    else:
        _check(out, "date_format", "One date format", "pass", next(iter(kinds), "no dates found"))

    bullets = _bullet_lines(lines)
    fancy = {g for g, _ in bullets if g in DECORATIVE_BULLETS}
    fancy |= {ch for ch in text if ch in DECORATIVE_BULLETS}
    _check(out, "bullet_glyphs", "Plain bullet characters", "warn" if fancy else "pass",
           f"Decorative symbols some parsers drop or garble: {' '.join(sorted(fancy))}" if fancy
           else "standard bullets")

    empty = [g for g, rest in bullets if not rest.strip()]
    _check(out, "empty_bullets", "No empty bullets", "warn" if empty else "pass",
           f"{len(empty)} bullet(s) with no text" if empty else "")


# ---------- the audit ----------

def audit_files(pdf: Path | None = None, docx: Path | None = None, *,
                standard_headings: list[str] | None = None,
                known_headings: list[str] | None = None) -> AtsAudit:
    """Audit an exported PDF and/or .docx. Either may be missing."""
    standard = standard_headings or _default_standard()
    checks: list[AtsCheck] = []
    audit = AtsAudit(pdf=str(pdf) if pdf else None, docx=str(docx) if docx else None)

    if pdf is not None and Path(pdf).exists():
        _audit_pdf(Path(pdf), audit, checks, standard, known_headings)
    parts = _docx_parts(Path(docx)) if docx is not None and Path(docx).exists() else None
    if parts is not None:
        audit.docx_text = parts.body
        _audit_docx(parts, checks, pdf_done=bool(audit.visual_text))
        if not audit.visual_text:  # no PDF: run the text checks on the .docx
            audit_text_checks(parts.body, checks, standard, known_headings)
    audit.checks = checks
    return audit


def _default_standard() -> list[str]:
    from tailor import ROOT
    from tailor.rubric import load_rubric

    try:
        return list(load_rubric(ROOT / "config" / "rubric.yaml").get("standard_headings", []))
    except Exception:
        return ["summary", "experience", "work experience", "education", "skills", "certifications", "projects"]


def _audit_pdf(pdf: Path, audit: AtsAudit, checks: list[AtsCheck], standard: list[str],
               known_headings: list[str] | None) -> None:
    size = pdf.stat().st_size
    stream = pdf_stream_text(pdf)
    lay = _pdf_layout(pdf)
    audit.stream_text, audit.visual_text, audit.flow_text = stream, lay.visual, lay.flow

    # Selectable text at all (an image-only scan has none).
    words = len(lay.visual.split())
    scanned = [i + 1 for i, (c, im) in enumerate(zip(lay.chars_per_page, lay.images_per_page)) if c < 20 and im]
    if words < 30 or scanned:
        detail = (f"page(s) {', '.join(map(str, scanned))} are images with no text" if scanned
                  else f"only {words} words of selectable text")
        _check(checks, "text_selectable", "Selectable text", "fail", detail + ". An ATS reads nothing from an image.")
    else:
        _check(checks, "text_selectable", "Selectable text", "pass", f"{words} words")

    # Contact details in the body text.
    email, phone = EMAIL_RE.search(lay.visual), PHONE_RE.search(lay.visual)
    if not email and not phone:
        _check(checks, "contact_found", "Contact details readable", "fail", "No email or phone number found.")
    else:
        got = [x for x, ok in (("email", email), ("phone", phone)) if ok]
        miss = [x for x, ok in (("email", email), ("phone", phone)) if not ok]
        _check(checks, "contact_found", "Contact details readable", "warn" if miss else "pass",
               f"found {', '.join(got)}" + (f"; no {', '.join(miss)}" if miss else ""))
    if email and len(lay.pages) > 1:
        on_pages = sum(1 for p in lay.pages if any(email.group(0) in ln["text"] for ln in p))
        if on_pages == len(lay.pages):
            _check(checks, "contact_in_header_pdf", "Contact not in a running header", "warn",
                   "The email repeats on every page, as a page header does. Many ATS skip headers and footers.")

    # Reading order: raw stream versus what is seen.
    visual_lines = [ln["text"] for page in lay.pages for ln in page]
    share, missing = reading_order_agreement(stream, visual_lines)
    if share >= 0.9:
        _check(checks, "reading_order", "Reading order", "pass", f"{share:.0%} of lines read in one piece")
    else:
        sample = "; ".join(f'"{m[:60]}"' for m in missing[:2])
        status: Status = "warn" if share >= 0.7 else "fail"
        _check(checks, "reading_order", "Reading order", status,
               f"Only {share:.0%} of visual lines appear in one piece in the file's text order, a sign of "
               f"columns or a sidebar. Parsers that read line by line (Workday, Taleo, iCIMS) can mix the "
               f"columns; others (Lever) may drop a sidebar. Examples: {sample}")

    # A heading stranded at the bottom of a page.
    stranded = []
    for i, page in enumerate(lay.pages[:-1]):
        if page:
            last = page[-1]["text"]
            if heading_lines(["", last], standard, known_headings):
                stranded.append(f"page {i + 1}: {last}")
    _check(checks, "stranded_headings", "No heading alone at a page bottom", "fail" if stranded else "pass",
           "; ".join(stranded))

    try:
        unembedded = _unembedded_fonts(pdf)
    except Exception as e:  # a damaged font dictionary should not stop the audit
        unembedded, note = [], f"could not read fonts ({e.__class__.__name__})"
    else:
        note = ""
    _check(checks, "fonts_embedded", "Fonts embedded", "warn" if unembedded else "pass",
           f"Not embedded: {', '.join(unembedded)}" if unembedded else note)

    _check(checks, "file_size", "File size under 2.5 MB", "warn" if size > MAX_BYTES else "pass",
           f"{size / 1024 / 1024:.2f} MB")

    audit_text_checks(lay.visual, checks, standard, known_headings)


def _audit_docx(parts: _DocxParts, checks: list[AtsCheck], *, pdf_done: bool) -> None:
    trapped = [x for x, rx in (("email", EMAIL_RE), ("phone", PHONE_RE))
               if rx.search(parts.header_footer) and not rx.search(parts.body)]
    if trapped:
        _check(checks, "docx_contact_in_header", "Contact in the .docx body", "fail",
               f"The {' and '.join(trapped)} appear only in the page header or footer. Many ATS skip those; "
               f"put contact details in the body of page 1.")
    else:
        _check(checks, "docx_contact_in_header", "Contact in the .docx body", "pass")
    if not pdf_done and not (EMAIL_RE.search(parts.body) or PHONE_RE.search(parts.body)) and not trapped:
        _check(checks, "contact_found", "Contact details readable", "fail", "No email or phone number found.")
    issues = []
    if parts.tables:
        issues.append(f"{parts.tables} multi-column table(s)")
    if parts.text_boxes:
        issues.append(f"{parts.text_boxes} text box(es)")
    _check(checks, "docx_linear", ".docx reads top to bottom", "warn" if issues else "pass",
           (", ".join(issues) + ": some parsers read these out of order or skip them.") if issues else "")


# ---------- a run's exported files ----------

_CACHE: dict[tuple, AtsAudit] = {}


def run_files(run_dir: Path) -> tuple[Path | None, Path | None]:
    pdfs, docxs = sorted(run_dir.glob("*.pdf")), sorted(run_dir.glob("*.docx"))
    return (pdfs[0] if pdfs else None), (docxs[0] if docxs else None)


def audit_run_dir(run_dir: Path, known_headings: list[str] | None = None) -> AtsAudit | None:
    """Audit a run's exported PDF and .docx; None before the first export. Cached by file times."""
    pdf, docx = run_files(run_dir)
    if pdf is None and docx is None:
        return None
    key = tuple((str(p), p.stat().st_mtime_ns) for p in (pdf, docx) if p is not None)
    key += (tuple(known_headings or ()),)
    if key not in _CACHE:
        if len(_CACHE) > 64:
            _CACHE.clear()
        _CACHE[key] = audit_files(pdf, docx, known_headings=known_headings)
    return _CACHE[key]
