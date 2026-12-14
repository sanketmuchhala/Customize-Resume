"""Steps 7 to 8: render, convert, count pages, trim to fit, clean, and audit.

The PDF must have exactly the configured page count. Lowest-value optional
content is dropped and the document is rendered again. Layout tokens are never
touched.

Drop order:
- project and lab bullets, lowest relevance first, then empty project headers
- an optional fourth IT Support bullet
- lowest-relevance skill lines
- other optional role bullets, never below configured role floors
- education details and finally the summary
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from tailor.config import Settings
from tailor.models import MasterResume, TailoredResume
from tailor.render.clean import audit_content, audit_docx, clean_docx
from tailor.render.docx_render import RenderError, render_docx
from tailor.render.fonts import check_fonts, docx_fonts
from tailor.render.lines import audit_pdf_lines, measure_bullets
from tailor.render.pdf import PdfError, clean_pdf_metadata, docx_to_pdf_many, page_count
from tailor.template.build import TemplateError, ensure_template
from tailor.validate.bold import check_bold
from tailor.validate.lint import lint_bullet, lint_variety


def export_basename(master: MasterResume, t: TailoredResume) -> str:
    """Download name like Harshil_Modi_Resume_CompanyName (no extension)."""
    import re

    name = re.sub(r"[^A-Za-z0-9]+", "_", master.contact.name).strip("_") or "Resume"
    company = re.sub(r"[^A-Za-z0-9]+", "_", t.company).strip("_")
    role = re.sub(r"[^A-Za-z0-9]+", "_", t.role_title).strip("_")
    return f"{name}_Resume" + (f"_{company}" if company else "") + (f"_{role}" if role else "")


@dataclass
class ExportResult:
    docx: Path
    pdf: Path | None
    pages: int | None
    dropped: list[str] = field(default_factory=list)
    renders: int = 0


def _drop_candidates(t: TailoredResume, master: MasterResume, settings: Settings) -> list[tuple[float, list[str]]]:
    """Return the next candidates in mandatory category order, then relevance order."""
    dropped = set(t.policy_dropped_ids) | set(t.dropped_ids)
    pinned = set(t.pinned_ids)
    live = [b for b in t.bullets if b.source_id not in dropped]
    by_parent: dict[str, list] = {}
    for b in live:
        by_parent.setdefault(b.parent_id, []).append(b)

    def worst(items):
        return min(items, key=lambda b: (b.score, b.impact_score))

    def droppable(items):
        return [b for b in items if b.source_id not in pinned]

    projects: list[tuple[float, list[str]]] = []
    for pid in t.project_ids:
        if pid in dropped:
            continue
        items = by_parent.get(pid, [])
        if any(b.source_id in pinned for b in items):
            if len(items) > 1 and droppable(items):
                b = worst(droppable(items))
                projects.append((b.score, [b.source_id]))
            continue
        if len(items) > 1:
            b = worst(items)
            projects.append((b.score, [b.source_id]))
        else:
            score = max((b.score for b in items), default=0.0)
            projects.append((score + 0.25, [pid] + [b.source_id for b in items]))
    projects.sort(key=lambda x: x[0])

    optional_fourth: list[tuple[float, list[str]]] = []
    other_roles: list[tuple[float, list[str]]] = []
    for role in master.roles:
        items = by_parent.get(role.source_id, [])
        policy = settings.role_policy(role.title, role.company)
        floor = policy.min_bullets if policy else min(settings.min_bullets_per_role, len(role.bullets))
        if len(items) <= floor or not droppable(items):
            continue
        b = worst(droppable(items))
        candidate = (b.score, [b.source_id])
        if policy and policy.min_bullets == 3 and policy.max_bullets == 4 and len(items) == 4:
            optional_fourth.append(candidate)
        else:
            other_roles.append(candidate)
    optional_fourth.sort(key=lambda x: x[0])
    other_roles.sort(key=lambda x: x[0])

    from tailor.pipeline.match import Matcher

    matcher = Matcher.from_requirements(t.requirements, settings.lexicon())
    skill_lines: list[tuple[float, list[str]]] = []
    skills = {s.source_id: s for s in master.skills}
    for category in t.skill_category_order:
        ids = [sid for sid in t.skill_ids
               if sid not in dropped and sid in skills and skills[sid].category == category]
        if ids:
            score = max(matcher.skill_score(skills[sid]) for sid in ids)
            skill_lines.append((score, ids))
    skill_lines.sort(key=lambda x: x[0])

    education = [(b.score, [b.source_id]) for eid in t.education_ids
                 for b in droppable(by_parent.get(eid, []))]
    education.sort(key=lambda x: x[0])
    summary = [(b.score, [b.source_id]) for b in droppable(by_parent.get("summary", []))]
    return projects + optional_fourth + skill_lines + other_roles + education + summary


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
        ("docx_", "pdf_", "page_", "layout_", "header_", "fonts_", "one_line", "role_bullet",
         "writing_", "bold_database", "no_empty", "no_em", "headings_"))]
    base = list(t.dropped_ids)  # anything dropped by hand stays dropped
    res = ExportResult(docx=docx_path, pdf=None, pages=None)
    sequence = drop_sequence(t, master, settings)
    src = master.layout.source_docx or str(settings.master_docx)
    try:
        template = ensure_template(Path(src))
    except TemplateError as e:
        raise RenderError(str(e)) from e
    fonts_checked = False
    probes: dict[int, tuple[int | None, Path, Path | None]] = {}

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
            probes[k] = (page_count(f), p, f)

    def fits(k: int) -> bool:
        pages = probes[k][0]
        return pages is None or pages == settings.max_pages

    # Find the fewest drops that fit. Usually 0 does. Otherwise convert every
    # candidate in one more LibreOffice start: each start flashes LibreOffice in
    # the Dock on macOS, so two starts at most per export.
    probe([0])
    best, n = 0, len(sequence)
    if not fits(0) and n:
        probe(list(range(1, n + 1)))
        best = next((k for k in range(1, n + 1) if fits(k)), n)

    t.dropped_ids = base + [i for group in sequence[:best] for i in group]
    res.dropped = list(t.dropped_ids)
    pages, path, pdf = probes[best]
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

    removed = set(t.policy_dropped_ids) | set(t.dropped_ids)
    live = [b for b in t.bullets if b.parent_id != "summary" and b.source_id not in removed]
    rules = settings.lint_rules()
    writing = [issue for b in live for issue in lint_bullet(b.final_text, rules, b.source_id)]
    groups = {}
    for bullet in live:
        groups.setdefault(bullet.parent_id, []).append((bullet.source_id, bullet.final_text))
    writing.extend(lint_variety(groups, rules))
    report.add("writing_quality", not writing,
               "; ".join(issue.message for issue in writing) or
               "Strong openings, unique role verbs, varied sentence shapes, and clean wording")
    allowed_skills = t.database_skills or master.skills
    allowed = [name for skill in allowed_skills for name in [skill.name, *skill.aliases]]
    bold_issues = [issue for b in live for issue in check_bold(
        b.final_text, b.bold_terms, allowed, rules.max_bold_per_bullet, settings.lexicon(), b.source_id)]
    report.add("bold_database_only", not bold_issues,
               "; ".join(issue.message for issue in bold_issues) or
               "Bold terms come from the eligible Skills database and are capped at two per bullet")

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
        lines_ok, lines_detail, _ = audit_pdf_lines(final_pdf, t, master)
        report.add("one_line_bullets", lines_ok, lines_detail)
        report.add("page_count", res.pages == settings.max_pages,
                   f"Exactly {res.pages} page; {len(t.dropped_ids)} item(s) dropped to fit"
                   if res.pages == settings.max_pages else
                   f"{res.pages} pages even after trimming everything allowed; exactly {settings.max_pages} required")
    elif not soffice:
        report.add("pdf_created", False, "No PDF was made: LibreOffice was not found."
                   if make_pdf else "No PDF was requested.")
        report.add("one_line_bullets", False, "A rendered PDF is required to verify one-line bullets.")
    if res.pdf is None:
        measure_bullets([b for b in t.bullets if b.parent_id != "summary" and b.source_id not in removed], t.layout)
    role_problems = []
    role_details = []
    for role in master.roles:
        count = sum(b.parent_id == role.source_id and b.source_id not in removed for b in t.bullets)
        policy = settings.role_policy(role.title, role.company)
        floor = policy.min_bullets if policy else min(settings.min_bullets_per_role, len(role.bullets))
        ceiling = policy.max_bullets if policy else len(role.bullets)
        role_details.append(f"{role.title}: {count} ({floor} to {ceiling})")
        if count < floor or count > ceiling:
            role_problems.append(role_details[-1])
    report.add("role_bullet_counts", not role_problems,
               "; ".join(role_problems) if role_problems else "; ".join(role_details))
    t.page_count = res.pages
    return res
