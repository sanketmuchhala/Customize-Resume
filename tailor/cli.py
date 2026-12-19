"""Command line: tailor serve | import | summary | check-llm | doctor | golden | run | quality."""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

from tailor.config import load_settings


def cmd_import(args) -> int:
    from docx import Document

    from tailor.importer.docx_import import carry_ids, import_docx
    from tailor.importer.summary import refresh_formatting, summarize
    from tailor.models import MasterResume

    s = load_settings()
    src = Path(args.docx) if args.docx else s.master_docx
    result = import_docx(src, s.lexicon(), s.lint_rules())
    master = result.master
    old = None
    if s.master_json.exists():
        old = MasterResume.model_validate_json(s.master_json.read_text(encoding="utf-8"))
        master = carry_ids(master, old)
        print(f"Kept ids from {s.master_json.name} where the text matched.")

    total = sum(1 for p in Document(str(src)).paragraphs if p.text.strip())
    print()
    print(summarize(master, paragraphs_total=total, paragraphs_mapped=len(result.paragraphs), notes=result.notes))
    print()

    if args.refresh_master:
        if old is None:
            print(f"No {s.master_json.name} yet; nothing to refresh. Save the draft first.")
            return 1
        refreshed, n = refresh_formatting(old, master)
        backup = s.master_json.with_suffix(".json.bak")
        backup.write_text(s.master_json.read_text(encoding="utf-8"), encoding="utf-8")
        s.master_json.write_text(refreshed.model_dump_json(indent=2), encoding="utf-8")
        print(f"Updated formatting on {n} item(s) in {s.master_json.name}; text and ids unchanged. "
              f"Backup: {backup.name}")
        return 0

    out = s.master_json.with_name("master_resume.draft.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(master.model_dump_json(indent=2), encoding="utf-8")
    print(f"Wrote {out}")
    print(f"When it looks right, rename it to {s.master_json.name} (or save it from the Master screen).")
    return 0


def cmd_summary(args) -> int:
    from tailor.importer.summary import summarize
    from tailor.models import MasterResume

    s = load_settings()
    path = Path(args.json) if args.json else s.master_json
    if not path.exists():
        print(f"{path} not found. Run `tailor import` first.")
        return 1
    print(summarize(MasterResume.model_validate_json(path.read_text(encoding="utf-8"))))
    return 0


def cmd_golden(args) -> int:
    from tailor.models import MasterResume
    from tailor.render.golden import GoldenError, report, run_golden

    s = load_settings()
    soffice = s.soffice()
    if not soffice:
        print("LibreOffice was not found. Install it from https://www.libreoffice.org/download/.")
        return 1
    if not s.master_json.exists():
        print(f"{s.master_json} not found. Run `tailor import` and save the draft first.")
        return 1
    master = MasterResume.model_validate_json(s.master_json.read_text(encoding="utf-8"))
    out = Path(args.out) if args.out else s.master_json.parent.parent / "golden"
    if args.before_after:
        from tailor.render.golden import align_report, run_before_after

        try:
            res = run_before_after(s.master_docx, out / "before-after", soffice)
        except GoldenError as e:
            print(e)
            return 1
        print(align_report(res))
        return 0 if res.passed else 1
    try:
        result = run_golden(master, s.master_docx, out, soffice)
    except GoldenError as e:
        print(e)
        return 1
    print(report(result))
    return 0 if result.passed else 1


def cmd_linefit(args) -> int:
    """Measure every master bullet and compare with the lines LibreOffice draws."""
    from tailor.models import MasterResume
    from tailor.render.docx_render import render_docx, untailored
    from tailor.render.linefit import calibrate
    from tailor.render.pdf import docx_to_pdf_many

    s = load_settings()
    if not s.master_json.exists():
        print(f"{s.master_json} not found. Run `tailor import` and save the draft first.")
        return 1
    master = MasterResume.model_validate_json(s.master_json.read_text(encoding="utf-8"))
    fitter = s.line_fitter(master)
    if fitter is None:
        print("The resume's font files were not found, so line lengths cannot be measured.")
        return 1
    for kind, m in fitter.kinds.items():
        print(f"{kind}: {m.regular.name} {m.size:g} pt, usable width {m.width:.1f} pt")
    soffice = s.soffice()
    if not soffice:
        print("LibreOffice was not found; showing predictions only.")
    out = s.master_json.parent.parent / "linefit"
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    if soffice:
        docx = render_docx(untailored(master), master, out / "untailored.docx")
        pdf = docx_to_pdf_many([docx], soffice)[0]
        cal = calibrate(master, fitter, pdf)
        rows = cal.rows
        print(f"Predicted line breaks match LibreOffice for {cal.matched} of {len(rows)} bullets.")
        for kind, n in cal.max_chars_full_line.items():
            print(f"Longest full line in your {kind.replace('_', ' ')}s: {n} characters")
        if cal.pillow_max_diff_pt is not None:
            print(f"fontTools vs Pillow width: at most {cal.pillow_max_diff_pt} pt apart on a full line")
    print()
    by_id = {r.source_id: r for r in rows}
    items = [(b, "role_bullet") for r in master.roles for b in r.bullets]
    items += [(b, "project_bullet") for p in master.projects if not p.inline for b in p.bullets]
    for b, kind in items:
        fit = fitter.measure(b.text, kind, b.bold)
        problems = fitter.issues(b.text, kind, b.source_id, b.bold)
        actual = by_id.get(b.source_id)
        seen = f" (PDF: {actual.actual_lines})" if actual and actual.actual_lines is not None else ""
        flag = "FIX" if problems else "ok "
        print(f"[{flag}] {fit.label:<22}{seen:<10} {b.source_id}")
    return 0


def cmd_run(args) -> int:
    """Whole pipeline for one JD, without the UI. Missing skills are left unapproved."""
    from tailor.db import SkillsDB, evidence_items
    from tailor.llm.base import CachedLLM
    from tailor.llm.openrouter import make_provider
    from tailor.pipeline import run as pipeline
    from tailor.render.fit import export, export_basename
    from tailor.store import Store

    s = load_settings()
    store = Store(s.master_json, s.runs_dir)
    master = store.load_master()
    jd = Path(args.jd).read_text(encoding="utf-8")
    llm = CachedLLM(make_provider(s), s.cache_dir)
    db = SkillsDB(s.db)
    db.seed_from_master(master, s.lexicon())
    from tailor.profile import load_profile

    ctx = pipeline.Context(known=db.known(set(evidence_items(master))), profile=load_profile(s.profile_path),
                           demand=db.demand(), jd_count=db.jd_count())
    t = pipeline.analyze(master, jd, llm, s, company=args.company, role_title=args.role, ctx=ctx)
    store.save_run(t, master, jd)
    db.record_demand(t.run_id, t.requirements.all_terms(), s.lexicon())
    print(f"Run {t.run_id}: fit {t.fit.score:.0f}/100, {len(t.placed_skills)} skill(s) placed from your "
          f"Skills page, {len(t.gaps)} gap(s) left out")
    if t.match:
        print(f"Match {t.match.score:.0f}/100: {t.match.verdict}. {t.match.reason}")
    pipeline.rewrite(t, master, llm, s, ctx=ctx)
    t.dropped_ids = []
    _, m, d = store.load_run(t.run_id)
    res = export(t, m, s, d, basename=export_basename(m, t))
    store.save_run(t)
    print(f"{res.pages} page(s), {len(res.dropped)} item(s) dropped to fit")
    for c in t.audit_report.checks:
        print(f"  [{'ok' if c.passed else 'FAIL'}] {c.check}: {c.detail}")
    print(res.pdf or res.docx)
    return 0 if t.audit_report.passed else 1


def cmd_quality(args) -> int:
    """Run sample postings through the whole pipeline and write a writing-quality report."""
    from tailor import quality
    from tailor.db import SkillsDB, evidence_items
    from tailor.llm.base import CachedLLM
    from tailor.llm.openrouter import make_provider
    from tailor.pipeline import run as pipeline
    from tailor.profile import load_profile
    from tailor.render.fit import export, export_basename
    from tailor.render.pdf import page_image
    from tailor.store import Store

    s = load_settings()
    store = Store(s.master_json, s.runs_dir)
    master = store.load_master()
    llm = CachedLLM(make_provider(s), s.cache_dir)
    db = SkillsDB(s.db)
    db.seed_from_master(master, s.lexicon())
    ctx = pipeline.Context(known=db.known(set(evidence_items(master))), profile=load_profile(s.profile_path),
                           demand=db.demand(), jd_count=db.jd_count())
    rules, lexicon = s.lint_rules(), s.lexicon()
    terms = pipeline.skill_term_set(master, ctx.known, lexicon)
    out_root = Path(args.out)
    samples = [Path(p) for p in args.samples] or sorted(Path("samples").glob("*.txt"))
    cards = []
    for path in samples:
        jd = path.read_text(encoding="utf-8")
        lines = [x.strip() for x in jd.splitlines() if x.strip()]
        role = lines[0] if lines else ""
        company = re.split(r"\s+\(|\s+-\s+", lines[1])[0] if len(lines) > 1 else ""
        print(f"== {path.name}: {role} at {company}", flush=True)
        t = pipeline.analyze(master, jd, llm, s, company=company, role_title=role, ctx=ctx)
        pipeline.rewrite(t, master, llm, s, ctx=ctx)
        out = out_root / quality.slug(path)
        if out.exists():
            shutil.rmtree(out)
        res = export(t, master, s, out, basename=export_basename(master, t))
        images = [page_image(res.pdf, i, out / f"page-{i}.png") for i in range(1, (res.pages or 0) + 1)] \
            if res.pdf else []
        card = quality.score_card(path.stem, t, master, rules, terms)
        (out / "report.md").write_text(quality.report(card, t, master, images), encoding="utf-8")
        (out / "tailored.json").write_text(t.model_dump_json(indent=2), encoding="utf-8")
        cards.append(card)
        print(f"   match {card.match}, {card.pages} page(s), {card.rewritten}/{card.lines} rewritten, "
              f"{card.problems} problem(s): {out / 'report.md'}", flush=True)
    (out_root / "summary.md").write_text(quality.summary(cards), encoding="utf-8")
    print(quality.summary(cards))
    return 0 if all(c.problems == 0 for c in cards) else 1


def cmd_score(args) -> int:
    """Layer A (quality) and Layer C (ATS audit), offline: no model calls."""
    import json
    import time

    from tailor.scoring.ats_audit import audit_files, audit_run_dir
    from tailor.scoring.quality import score_master, score_run
    from tailor.store import Store

    s = load_settings()
    store = Store(s.master_json, s.runs_dir)
    rubric_path = s.config_dir / "rubric.yaml"
    start = time.perf_counter()
    if args.run:
        t, m, d = store.load_run(args.run)
        audit = audit_run_dir(d, rubric_path)
        q = score_run(t, m, s.lint_rules(), s.rubric(), audit)
    else:
        m = store.load_master()
        pdf = Path(args.pdf) if args.pdf else None
        docx = Path(args.docx) if args.docx else None
        audit = audit_files(pdf, docx, rubric_path) if (pdf or docx) else None
        q = score_master(m, s.lint_rules(), s.rubric(), ats=audit)
    took = time.perf_counter() - start
    if args.json:
        print(json.dumps({"quality": q.model_dump(), "ats_audit": audit.to_dict() if audit else None},
                         indent=2))
        return 0
    print(f"Resume quality: {q.score:.0f}/100 ({q.band}), seniority {q.seniority}, {took * 1000:.0f} ms")
    for c in q.categories:
        print(f"  {c.label}: {c.points:.1f}/{c.max_points:.1f}")
        for n in c.notes:
            print(f"    - {n}")
    if q.deductions:
        print("Biggest deductions:")
        for d in q.deductions[: args.top]:
            where = f"[{d.bullet_id}] " if d.bullet_id else ""
            print(f"  {d.point_delta:+.1f} {where}{d.reason}")
            if d.fix_hint:
                print(f"       fix: {d.fix_hint}")
    if audit is not None:
        print(f"ATS parse audit (Layer C): {audit.overall_status.upper()} (checks, not a percentage)")
        for fmt, r in audit.reports.items():
            print(f"  {fmt.upper()}: {r.overall_status.upper()}, {len(r.findings)} finding(s)")
            for f in r.findings:
                print(f"    {f.severity.upper()} {f.title}: {f.detail}")
                print(f"       fix: {f.fix_hint}")
    else:
        print("ATS parse audit: not run (pass --pdf/--docx, or --run after an export).")
    return 0


def cmd_serve(args) -> int:
    import socket
    import threading
    import time
    import webbrowser

    import uvicorn

    url = f"http://{args.host}:{args.port}/"
    with socket.socket() as sock:
        in_use = sock.connect_ex((args.host, args.port)) == 0
    if in_use:
        print(f"Something is already running on {url}. If it is Resume Tailor, it is opening now.")
        if args.open:
            webbrowser.open(url)
        return 0

    if args.open:
        def open_when_ready() -> None:
            for _ in range(100):
                with socket.socket() as sock:
                    if sock.connect_ex((args.host, args.port)) == 0:
                        webbrowser.open(url)
                        return
                time.sleep(0.2)

        threading.Thread(target=open_when_ready, daemon=True).start()
    print(f"Resume Tailor is running at {url}  (Ctrl+C to stop)")
    uvicorn.run("tailor.api:app", host=args.host, port=args.port, reload=False, log_level="warning")
    return 0


def cmd_doctor(args) -> int:
    from tailor.doctor import report, run_checks

    s = load_settings()
    print("Checking what the app needs:")
    text, ok = report(run_checks(s, fonts=not args.no_fonts))
    print(text)
    if not ok:
        print("Fix the FAIL items above, then run this again.")
    return 0 if ok else 1


def cmd_check_llm(args) -> int:
    from tailor.llm.openrouter import check_connection

    s = load_settings()
    return check_connection(s, list_free=args.list_free)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="tailor")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_imp = sub.add_parser("import", help="parse the master .docx into a draft master_resume.json")
    p_imp.add_argument("docx", nargs="?", help="path to the .docx (default: paths.master_docx)")
    p_imp.add_argument("--refresh-master", action="store_true",
                       help="copy bold/italic and separators into master_resume.json; keep its text and ids")
    p_imp.set_defaults(func=cmd_import)

    p_sum = sub.add_parser("summary", help="print a readable summary of master_resume.json")
    p_sum.add_argument("json", nargs="?", help="path to a master json (default: paths.master_json)")
    p_sum.set_defaults(func=cmd_summary)

    p_gold = sub.add_parser("golden", help="render the master untailored and compare it with the original")
    p_gold.add_argument("--out", help="folder for PDFs and side-by-side images (default: data/golden)")
    p_gold.add_argument("--before-after", action="store_true",
                        help="compare the original layout with the left-aligned headings instead")
    p_gold.set_defaults(func=cmd_golden)

    p_lf = sub.add_parser("linefit", help="measure bullet line lengths from your docx and check them")
    p_lf.set_defaults(func=cmd_linefit)

    p_run = sub.add_parser("run", help="tailor the master to one JD and export it, without the UI")
    p_run.add_argument("jd", help="path to a .txt file with the job description")
    p_run.add_argument("--company", default="", help="company name, used in the file name")
    p_run.add_argument("--role", default="", help="role title")
    p_run.set_defaults(func=cmd_run)

    p_q = sub.add_parser("quality", help="run sample postings end to end and write a writing-quality report")
    p_q.add_argument("samples", nargs="*", help="JD .txt files (default: samples/*.txt)")
    p_q.add_argument("--out", default="data/quality", help="folder for PDFs, page images and reports")
    p_q.set_defaults(func=cmd_quality)

    p_score = sub.add_parser("score", help="resume quality score and ATS parse audit, offline (no model calls)")
    p_score.add_argument("--run", help="score a tailored run (default: the master resume)")
    p_score.add_argument("--pdf", help="with the master: audit this exported PDF too")
    p_score.add_argument("--docx", help="with the master: audit this exported .docx too")
    p_score.add_argument("--top", type=int, default=12, help="how many deductions to list")
    p_score.add_argument("--json", action="store_true", help="print everything as JSON")
    p_score.set_defaults(func=cmd_score)

    p_srv = sub.add_parser("serve", help="run the web app")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument("--open", action="store_true", help="open the app in the browser once it is up")
    p_srv.set_defaults(func=cmd_serve)

    p_doc = sub.add_parser("doctor", help="check LibreOffice, fonts, the API key and the master resume")
    p_doc.add_argument("--no-fonts", action="store_true", help="skip the font check (it converts your resume once)")
    p_doc.set_defaults(func=cmd_doctor)

    p_chk = sub.add_parser("check-llm", help="check the API key and model")
    p_chk.add_argument("--list-free", action="store_true", help="list free models you can use")
    p_chk.set_defaults(func=cmd_check_llm)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
