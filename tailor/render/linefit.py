"""How many lines a bullet takes, measured from your docx and the real font files.

The usable width of a bullet line is the page's text width (from the docx page
size and margins) minus the bullet paragraph's left indent (from the paragraph
itself, or from its numbering definition when the paragraph has none). Text is
measured with the advance widths in the actual .ttf/.otf file the resume uses,
bold runs with the bold face, and wrapped word by word the way LibreOffice and
Word do (no hyphenation).

Rules for every bullet: one line, or two lines whose last line is at least
min_last_line of the width. Never three.
"""

from __future__ import annotations

import os
import platform
import re
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from lxml import etree

from tailor.models import Issue, MasterResume, Severity

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}
BULLET_KINDS = ("role_bullet", "project_bullet")


def kind_for(parent_id: str) -> str:
    """Paragraph kind of a bullet from its parent's id (projects start with "proj.")."""
    return "project_bullet" if parent_id.startswith("proj.") else "role_bullet"


class FontFileError(RuntimeError):
    pass


# ---------- font files ----------


def font_dirs() -> list[Path]:
    home = Path.home()
    system = platform.system()
    if system == "Windows":
        windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        dirs = [windir / "Fonts", local / "Microsoft" / "Windows" / "Fonts"]
    elif system == "Darwin":
        dirs = [home / "Library" / "Fonts", Path("/Library/Fonts"), Path("/System/Library/Fonts"),
                Path("/System/Library/Fonts/Supplemental")]
    else:
        dirs = [home / ".fonts", home / ".local" / "share" / "fonts", Path("/usr/share/fonts"),
                Path("/usr/local/share/fonts")]
    return [d for d in dirs if d.is_dir()]


@lru_cache(maxsize=1)
def _font_index() -> dict[tuple[str, bool, bool], Path]:
    """(family lowercased, bold, italic) -> font file, for every installed font."""
    from fontTools.ttLib import TTCollection, TTFont, TTLibError

    index: dict[tuple[str, bool, bool], Path] = {}
    for d in font_dirs():
        for path in d.rglob("*"):
            if path.suffix.lower() not in (".ttf", ".otf", ".ttc"):
                continue
            try:
                fonts = TTCollection(str(path)).fonts if path.suffix.lower() == ".ttc" \
                    else [TTFont(str(path), lazy=True)]
            except (TTLibError, OSError, AssertionError, ValueError):
                continue
            for f in fonts:
                try:
                    name = f["name"]
                    family = (name.getDebugName(16) or name.getDebugName(1) or "").strip().lower()
                    sel = f["OS/2"].fsSelection if "OS/2" in f else 0
                except (KeyError, AttributeError):
                    continue
                if family and path.suffix.lower() != ".ttc":
                    index.setdefault((family, bool(sel & 0x20), bool(sel & 0x01)), path)
    return index


def find_font_file(family: str, bold: bool = False, italic: bool = False) -> Path:
    index = _font_index()
    key = family.strip().lower()
    for b, i in ((bold, italic), (bold, False), (False, italic), (False, False)):
        if (key, b, i) in index:
            return index[(key, b, i)]
    raise FontFileError(f'The font "{family}" is not installed, so line lengths cannot be measured.')


@lru_cache(maxsize=16)
def _advances(path: str) -> tuple[dict[int, int], int, int]:
    """(codepoint -> advance width in font units, units per em, fallback width)."""
    from fontTools.ttLib import TTFont

    f = TTFont(path, lazy=True)
    cmap = f.getBestCmap() or {}
    hmtx = f["hmtx"].metrics
    upem = f["head"].unitsPerEm
    widths = {cp: hmtx[g][0] for cp, g in cmap.items() if g in hmtx}
    fallback = widths.get(ord("n"), upem // 2)
    return widths, upem, fallback


def text_width(text: str, path: Path, size: float) -> float:
    """Width of text in points at the given font size."""
    widths, upem, fallback = _advances(str(path))
    return sum(widths.get(ord(ch), fallback) for ch in text) * size / upem


# ---------- usable width from the docx ----------


def _twips(v: str | None) -> float | None:
    return int(v) / 20.0 if v not in (None, "") else None


def numbering_indent(docx: Path, num_id: int | None) -> float | None:
    """Left indent in points of level 0 of a numbering definition."""
    if num_id is None:
        return None
    with zipfile.ZipFile(docx) as z:
        if "word/numbering.xml" not in z.namelist():
            return None
        root = etree.fromstring(z.read("word/numbering.xml"))
    nums = root.xpath(f"//w:num[@w:numId='{num_id}']/w:abstractNumId/@w:val", namespaces=NS)
    if not nums:
        return None
    ind = root.xpath(f"//w:abstractNum[@w:abstractNumId='{nums[0]}']/w:lvl[@w:ilvl='0']/w:pPr/w:ind",
                     namespaces=NS)
    if not ind:
        return None
    return _twips(ind[0].get(f"{{{W}}}left") or ind[0].get(f"{{{W}}}start"))


def style_indent(docx: Path, style_name: str | None) -> float | None:
    """Left indent in points a paragraph style gives, directly or through its numbering.

    Follows basedOn, the way Word resolves style inheritance.
    """
    if not style_name:
        return None
    with zipfile.ZipFile(docx) as z:
        if "word/styles.xml" not in z.namelist():
            return None
        root = etree.fromstring(z.read("word/styles.xml"))
    styles = {st.get(f"{{{W}}}styleId"): st for st in root.xpath("//w:style", namespaces=NS)}
    by_name = {(st.xpath("./w:name/@w:val", namespaces=NS) or [""])[0]: sid for sid, st in styles.items()}
    sid, seen = by_name.get(style_name) or (style_name if style_name in styles else None), set()
    while sid and sid not in seen:
        seen.add(sid)
        st = styles.get(sid)
        if st is None:
            return None
        ind = st.xpath("./w:pPr/w:ind", namespaces=NS)
        if ind:
            v = _twips(ind[0].get(f"{{{W}}}left") or ind[0].get(f"{{{W}}}start"))
            if v is not None:
                return v
        num = st.xpath("./w:pPr/w:numPr/w:numId/@w:val", namespaces=NS)
        if num:
            v = numbering_indent(docx, int(num[0]))
            if v is not None:
                return v
        sid = (st.xpath("./w:basedOn/@w:val", namespaces=NS) or [None])[0]
    return None


# ---------- the measurer ----------


@dataclass(frozen=True)
class LineFit:
    lines: int
    last_fill: float  # width of the last line as a share of the usable width, 0 to 1
    width: float  # usable width in points
    lines_text: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        if self.lines == 1:
            return f"1 line, {round(100 * self.last_fill)}%"
        return f"{self.lines} lines, last line {round(100 * self.last_fill)}%"


@dataclass(frozen=True)
class KindMetrics:
    regular: Path
    bold: Path
    size: float
    width: float


_SPACE_RE = re.compile(r"\S+")


class LineFitter:
    def __init__(self, kinds: dict[str, KindMetrics], min_last_line: float = 0.40, max_lines: int = 2,
                 skip_parents: frozenset[str] = frozenset()):
        self.kinds = kinds
        self.min_last_line = min_last_line
        self.max_lines = max_lines
        # Items whose text is not a bullet paragraph (an inline project: bold label and
        # one line of text share a paragraph). The bullet rules do not apply to them.
        self.skip_parents = skip_parents

    def applies(self, parent_id: str) -> bool:
        return not (parent_id == "summary" or parent_id.startswith("edu.") or parent_id in self.skip_parents)

    @classmethod
    def from_master(cls, master: MasterResume, docx: Path | None = None, *,
                    min_last_line: float = 0.40) -> "LineFitter":
        layout = master.layout
        src = Path(docx or layout.source_docx or "")
        kinds: dict[str, KindMetrics] = {}
        for kind in BULLET_KINDS:
            st = layout.styles.get(kind)
            if st is None:
                continue
            run = st.run("main")
            indent = st.left_indent
            if indent is None and src.is_file():
                indent = numbering_indent(src, st.num_id)
            if indent is None and src.is_file():
                indent = style_indent(src, st.style_name)
            kinds[kind] = KindMetrics(
                regular=find_font_file(run.font, False, run.italic),
                bold=find_font_file(run.font, True, run.italic),
                size=run.size,
                width=layout.text_width - (indent or 0.0),
            )
        if not kinds:
            raise FontFileError("The master has no bullet paragraphs to measure.")
        return cls(kinds, min_last_line,
                   skip_parents=frozenset(p.source_id for p in master.projects if p.inline))

    def metrics(self, kind: str) -> KindMetrics:
        return self.kinds.get(kind) or next(iter(self.kinds.values()))

    def _word_width(self, word: str, bold_spans: list[tuple[int, int]], start: int, m: KindMetrics) -> float:
        total = 0.0
        for k, ch in enumerate(word):
            pos = start + k
            face = m.bold if any(a <= pos < b for a, b in bold_spans) else m.regular
            total += text_width(ch, face, m.size)
        return total

    def measure(self, text: str, kind: str = "role_bullet", bold: list[str] = ()) -> LineFit:
        m = self.metrics(kind)
        spans: list[tuple[int, int]] = []
        low = text.lower()
        for term in bold:
            i = low.find(term.lower())
            if i >= 0:
                spans.append((i, i + len(term)))
        space = text_width(" ", m.regular, m.size)
        lines: list[str] = []
        widths: list[float] = []
        cur, cur_w = "", 0.0
        for match in _SPACE_RE.finditer(text):
            word = match.group(0)
            w = self._word_width(word, spans, match.start(), m)
            if not cur:
                cur, cur_w = word, w
            elif cur_w + space + w <= m.width + 0.01:
                cur, cur_w = f"{cur} {word}", cur_w + space + w
            else:
                lines.append(cur)
                widths.append(cur_w)
                cur, cur_w = word, w
        if cur:
            lines.append(cur)
            widths.append(cur_w)
        if not lines:
            return LineFit(0, 0.0, m.width)
        return LineFit(len(lines), round(min(1.0, widths[-1] / m.width), 3), m.width, tuple(lines))

    def issues(self, text: str, kind: str, bullet_id: str | None, bold: list[str] = ()) -> list[Issue]:
        """too_long or widow issues, with a measured target the rewrite step can act on."""
        fit = self.measure(text, kind, bold)
        m = self.metrics(kind)
        avg = text_width("abcdefghijklmnopqrstuvwxyz ", m.regular, m.size) / 27
        if fit.lines > self.max_lines:
            over = (fit.lines - self.max_lines - 1) * m.width + fit.last_fill * m.width
            chars = max(1, round(over / avg))
            return [Issue(bullet_id=bullet_id, code="too_long", severity=Severity.error,
                          message=f"Runs to {fit.lines} lines; the limit is {self.max_lines}. "
                                  f"Cut about {chars} characters, keeping every fact.")]
        if fit.lines == 2 and fit.last_fill < self.min_last_line:
            short = (self.min_last_line - fit.last_fill) * m.width
            add = max(1, round(short / avg))
            cut = max(1, round(fit.last_fill * m.width / avg))
            return [Issue(bullet_id=bullet_id, code="widow", severity=Severity.error,
                          message=f"The second line is only {round(100 * fit.last_fill)}% of the width "
                                  f"(minimum {round(100 * self.min_last_line)}%). Either cut about {cut} "
                                  f"characters so it fits on one line, or add about {add} characters "
                                  "using only details already in this bullet.")]
        return []

    def badness(self, text: str, kind: str, bold: list[str] = ()) -> float:
        """0 when the rules hold; bigger means further from them. Used to pick the closest text."""
        fit = self.measure(text, kind, bold)
        if fit.lines > self.max_lines:
            return 1 + (fit.lines - self.max_lines - 1) + fit.last_fill
        if fit.lines == 2 and fit.last_fill < self.min_last_line:
            return self.min_last_line - fit.last_fill
        return 0.0


# ---------- calibration against a rendered PDF ----------


@dataclass
class CalibrationRow:
    source_id: str
    kind: str
    predicted: LineFit
    actual_lines: int | None
    first_break_matches: bool


@dataclass
class Calibration:
    rows: list[CalibrationRow]
    max_chars_full_line: dict[str, int]  # longest full (non-last) line seen, per kind
    pillow_max_diff_pt: float | None  # largest fontTools vs Pillow width gap on a full line

    @property
    def matched(self) -> int:
        return sum(1 for r in self.rows if r.actual_lines == r.predicted.lines and r.first_break_matches)


def _pdf_lines(pdf: Path) -> list[str]:
    import pypdfium2 as pdfium

    out: list[str] = []
    doc = pdfium.PdfDocument(str(pdf))
    try:
        for page in doc:
            tp = page.get_textpage()
            try:
                text = tp.get_text_range(0, tp.count_chars())
            finally:
                tp.close()
            out += [ln.replace("", "").replace("•", "").strip() for ln in text.split("\r\n")]
    finally:
        doc.close()
    return out


def calibrate(master: MasterResume, fitter: LineFitter, pdf: Path) -> Calibration:
    """Compare predicted line breaks with the lines in a PDF of the untailored master."""
    def norm(x: str) -> str:
        return re.sub(r"\s+", "", x)

    lines = _pdf_lines(pdf)
    items = [(b, "role_bullet") for r in master.roles for b in r.bullets]
    items += [(b, "project_bullet") for p in master.projects if not p.inline for b in p.bullets]
    rows: list[CalibrationRow] = []
    max_chars: dict[str, int] = {}
    pillow_diff: float | None = None
    try:
        from PIL import ImageFont
    except ImportError:  # pragma: no cover
        ImageFont = None
    for b, kind in items:
        pred = fitter.measure(b.text, kind, b.bold)
        key = norm(b.text)[:30]
        idx = next((i for i, ln in enumerate(lines) if norm(ln).startswith(key)), None)
        actual, same = None, False
        if idx is not None:
            acc, j = "", idx
            while j < len(lines) and len(norm(acc)) < len(norm(b.text)):
                acc += lines[j]
                j += 1
            actual = j - idx
            same = norm(pred.lines_text[0]) == norm(lines[idx]) if pred.lines_text else False
        rows.append(CalibrationRow(b.source_id, kind, pred, actual, same))
        for full in pred.lines_text[:-1]:
            max_chars[kind] = max(max_chars.get(kind, 0), len(full))
            if ImageFont is not None:
                m = fitter.metrics(kind)
                pil = ImageFont.truetype(str(m.regular), size=1000).getlength(full) * m.size / 1000
                diff = abs(pil - text_width(full, m.regular, m.size))
                pillow_diff = diff if pillow_diff is None else max(pillow_diff, diff)
    return Calibration(rows, max_chars, None if pillow_diff is None else round(pillow_diff, 2))
