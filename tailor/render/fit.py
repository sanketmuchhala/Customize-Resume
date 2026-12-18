"""Steps 7 to 8: render, convert, measure, fit to the page budget, clean, and audit.

Content is arranged as one removal order, from the fullest version down:

0. page-filler skills (proven skills the JD does not ask for), all together.
   They stay only when the page is under budget.min_pages without them.
1. project and lab bullets, lowest relevance first (a project keeps one bullet
   until it is the cheapest thing left, then goes as a whole)
2. optional role bullets (above the role's minimum, such as a third role's 4th)
3. education detail lines

Role bullets at or under the role's minimum are never removed. The fit loop
renders and measures real PDFs and keeps the fullest version that fits in
budget.max_pages. If even the fullest version is shorter than budget.min_pages,
that is reported: space is never filled by changing fonts, margins or spacing,
or with anything that is not in your master resume.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from tailor.config import Settings
from tailor.models import MasterResume, TailoredResume
from tailor.render.clean import audit_content, audit_docx, clean_docx
from tailor.render.docx_render import RenderError, render_docx
from tailor.render.fonts import check_fonts, docx_fonts
from tailor.render.measure import PageFill, page_fill
from tailor.render.pdf import PdfError, clean_pdf_metadata, docx_to_pdf_many
from tailor.template.build import TemplateError, ensure_template


def export_basename(master: MasterResume, t: TailoredResume) -> str:
    """Download name like Harshil_Modi_Resume_CompanyName (no extension)."""
    import re

    name = re.sub(r"[^A-Za-z0-9]+", "_", master.contact.name).strip("_") or "Resume"
    company = re.sub(r"[^A-Za-z0-9]+", "_", t.company).strip("_")
    return f"{name}_Resume" + (f"_{company}" if company else "")


@dataclass
class ExportResult:
    docx: Path
    pdf: Path | None
    pages: int | None
    dropped: list[str] = field(default_factory=list)
    renders: int = 0
    fill: float | None = None  # length in pages, e.g. 1.93


def _drop_candidates(t: TailoredResume, master: MasterResume, settings: Settings) -> list[tuple[float, list[str]]]:
    """Things that may be removed next, as (rank, ids). Lowest rank goes first.

    Ranks put every project and lab removal before any optional role bullet, and
    those before education details, matching the order in the module docstring.
    """
    dropped = set(t.dropped_ids)
    live = [b for b in t.bullets if b.source_id not in dropped]
    by_parent: dict[str, list] = {}
    for b in live:
        by_parent.setdefault(b.parent_id, []).append(b)

    FILL, PROJECTS, OPTIONAL, EDUCATION = -1000.0, 0.0, 1000.0, 2000.0
    out: list[tuple[float, list[str]]] = []
    fill = [p.key for p in t.placed_skills if p.suggested_by == "fill" and p.key not in dropped]
    if fill:
        out.append((FILL, fill))
    for pid in t.project_ids:
        if pid in dropped:
            continue
        items = by_parent.get(pid, [])
        if len(items) > 1:
            worst = min(items, key=lambda b: b.score)
            out.append((PROJECTS + worst.score, [worst.source_id]))
        else:
            score = max((b.score for b in items), default=0.0)
            # Removing a whole project costs more than one bullet, so it ranks a bit higher.
            out.append((PROJECTS + score + 0.25, [pid] + [b.source_id for b in items]))
    optional = set(t.optional_ids)
    for b in live:
        if b.source_id in optional:
            out.append((OPTIONAL + b.score, [b.source_id]))
    for eid in t.education_ids:
        for b in by_parent.get(eid, []):
            out.append((EDUCATION + b.score, [b.source_id]))
    out.sort(key=lambda x: x[0])
    return out


def drop_sequence(t: TailoredResume, master: MasterResume, settings: Settings) -> list[list[str]]:
    """The full order in which content would be dropped, worked out without rendering."""
    saved = list(t.dropped_ids)
    seq: list[list[str]] = []
    try:
        while True:
            cands = _drop_candidates(t, master, settings)
            if not cands:
                break
            ids = cands[0][1]
            seq.append(ids)
            t.dropped_ids = t.dropped_ids + ids
    finally:
        t.dropped_ids = saved
    return seq


def export(t: TailoredResume, master: MasterResume, settings: Settings, out_dir: Path,
           *, basename: str = "resume", make_pdf: bool = True) -> ExportResult:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    docx_path = out_dir / f"{basename}.docx"
    title = settings.export_title.format(name=master.contact.name).strip()
    soffice = settings.soffice() if make_pdf else None
    report = t.audit_report
    report.checks = [c for c in report.checks if not c.check.startswith(
        ("docx_", "pdf_", "page_", "layout_", "header_", "fonts_", "no_empty", "no_em", "headings_",
         "bullet_budget"))]
    t.dropped_ids = list(t.excluded_ids)  # anything removed by hand stays out
    base = list(t.dropped_ids)
    res = ExportResult(docx=docx_path, pdf=None, pages=None)
    sequence = drop_sequence(t, master, settings)
    src = master.layout.source_docx or str(settings.master_docx)
    try:
        template = ensure_template(Path(src))
    except TemplateError as e:
        raise RenderError(str(e)) from e
    fonts_checked = False
    probes: dict[int, tuple[PageFill | None, Path, Path | None]] = {}
    margins = (master.layout.margin_top, master.layout.margin_bottom)

    def probe(ks: list[int]) -> None:
        """Render each k (first k drops applied) and convert them in one LibreOffice start."""
        todo = [k for k in dict.fromkeys(ks) if k not in probes]
        paths = []
        for k in todo:
            t.dropped_ids = base + [i for group in sequence[:k] for i in group]
            path = out_dir / f".probe-{k}-{basename}.docx"
            render_docx(t, master, path, template=template)
            clean_docx(path, title)  # clean before converting, so the PDF matches the download
            res.renders += 1
            paths.append(path)
        if not soffice:
            probes.update({k: (None, p, None) for k, p in zip(todo, paths)})
            return
        try:
            pdfs = docx_to_pdf_many(paths, soffice)
        except PdfError as e:
            report.add("pdf_created", False, str(e))
            probes.update({k: (None, p, None) for k, p in zip(todo, paths)})
            return
        nonlocal fonts_checked
        if not fonts_checked:
            check_fonts(paths[0], pdfs[0])  # raises FontError naming the font to install
            fonts_checked = True
        for k, p, f in zip(todo, paths, pdfs):
            probes[k] = (page_fill(f, *margins), p, f)

    def fits(k: int) -> bool:
        fill = probes[k][0]
        return fill is None or fill.pages <= settings.max_pages

    # Filler skills (step 0) stay only when the page is short without them.
    has_fill = bool(sequence) and all(i.startswith("dbskill:") for i in sequence[0])
    start = 1 if has_fill else 0
    probe([0, 1] if has_fill else [0])
    best, n = start, len(sequence)
    if has_fill and fits(1):
        short = probes[1][0] is not None and probes[1][0].units < settings.budget.min_pages
        best = 0 if short and fits(0) else 1
    # Otherwise find the fewest drops that fit. Usually none are needed. If not, try
    # 1, 2, 4, ... more in one batch, then narrow the gap a few points per batch.
    elif not fits(start) and n > start:
        ladder = sorted({min(start + 2 ** i, n) for i in range(n.bit_length() + 1)})
        probe(ladder)
        hi = next((k for k in ladder if fits(k)), n)
        lo = max([start] + [k for k in ladder if k < hi])
        while hi - lo > 1:
            step = max(1, (hi - lo) // 4)
            points = list(range(lo + step, hi, step))[:3]
            probe(points)
            lo = max([lo] + [k for k in points if not fits(k)])
            hi = min([hi] + [k for k in points if fits(k)])
        best = hi

    t.dropped_ids = base + [i for group in sequence[:best] for i in group]
    res.dropped = list(t.dropped_ids)
    fill, path, pdf = probes[best]
    pages = fill.pages if fill else None
    path.replace(docx_path)
    final_pdf = docx_path.with_suffix(".pdf")
    if pdf is not None:
        pdf.replace(final_pdf)
    for k, (_, p, f) in probes.items():
        if k != best:
            p.unlink(missing_ok=True)
            if f is not None:
                f.unlink(missing_ok=True)
    audit_docx(docx_path, t.layout, title, report, template=template.template)
    audit_content(docx_path, report)

    if soffice and pdf is not None:
        res.pdf, res.pages = final_pdf, pages
        meta = clean_pdf_metadata(final_pdf, title)
        pdf = final_pdf
        leaks = {k: v for k, v in meta.items() if k not in ("/Title",) and v}
        report.add("pdf_metadata", not leaks and meta.get("/Title") == title,
                   f'title is "{title}"; author, creator and producer are blank'
                   if not leaks else f"still set: {leaks}")
        report.add("fonts_embedded", True,
                   f"PDF embeds the resume's own fonts: {', '.join(sorted(docx_fonts(docx_path)))}")
        report.add("page_count", res.pages <= settings.max_pages,
                   f"{res.pages} page(s); {len(t.dropped_ids)} item(s) dropped to fit"
                   if res.pages <= settings.max_pages else
                   f"{res.pages} pages even after trimming everything allowed")
        res.fill = fill.units
        b = settings.budget
        if fill.units >= b.min_pages:
            detail = f"{fill.units:.2f} pages (minimum {b.min_pages:g}, target {b.max_pages})"
        elif best <= start:
            detail = (f"{fill.units:.2f} pages, under the {b.min_pages:g} minimum: every relevant item "
                      "in your master is already on the page. Add more to your master to fill it.")
        else:
            detail = f"{fill.units:.2f} pages, under the {b.min_pages:g} minimum after trimming to fit"
        report.add("page_fill", fill.units >= b.min_pages, detail)
    elif not soffice:
        report.add("pdf_created", False, "No PDF was made: LibreOffice was not found."
                   if make_pdf else "No PDF was requested.")
    t.page_count = res.pages
    t.page_fill = res.fill
    report.add("bullet_budget", *_budget_check(t, master, settings))
    return res


def role_counts(t: TailoredResume, master: MasterResume) -> dict[str, int]:
    """Bullets on the page per role, after the fit loop."""
    gone = set(t.dropped_ids)
    return {r.source_id: sum(1 for b in t.bullets if b.parent_id == r.source_id and b.source_id not in gone)
            for r in master.roles}


def _budget_check(t: TailoredResume, master: MasterResume, settings: Settings) -> tuple[bool, str]:
    counts = role_counts(t, master)
    parts, ok = [], True
    for i, r in enumerate(master.roles):
        rb = settings.budget.for_role(i, len(r.bullets), r.title, r.company)
        n = counts[r.source_id]
        ok &= rb.min <= n <= rb.max
        rng = f"{rb.min}" if rb.min == rb.max else f"{rb.min}-{rb.max}"
        parts.append(f"{r.title}: {n} (allowed {rng})")
    return ok, "; ".join(parts)
