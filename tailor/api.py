"""FastAPI app: JSON API under /api and the web UI at /.

Runs locally only (the CLI binds to 127.0.0.1). The LLM is created per request
through app.state.llm_factory, so tests can swap in a fake.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import threading
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Callable, Literal

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.types import Scope

from tailor import ROOT
from tailor.config import Settings, load_settings
from tailor.db import DuplicateSkill, SkillIn, SkillsDB, evidence_items, to_out
from tailor.edits import EditOp, Editor, EditRefused, apply_ops
from tailor.fetch import Fetched, check_url, fetch_job
from tailor.history import History
from tailor.importer.docx_import import carry_ids, import_docx
from tailor.jobs import JobQueue, JobsDB, Steps, build_zip, job_out, new_batch, split_urls, zip_name
from tailor.llm.base import CachedLLM, LLMError
from tailor.models import BulletStatus, MasterResume, Severity, TailoredResume
from tailor.pipeline import run as pipeline
from tailor.pipeline.chat import outline as chat_outline
from tailor.pipeline.chat import propose as chat_propose
from tailor.pipeline.match import Matcher
from tailor.pipeline.rewrite import LINE_CODES, apply_bold, recheck_edit
from tailor.pipeline.run import JDError
from tailor.pipeline.select import select
from tailor.profile import Profile, load_profile, save_profile
from tailor.render.docx_render import RenderError
from tailor.render.fit import export, export_basename
from tailor.render.fonts import FontError
from tailor.render.linefit import kind_for
from tailor.render.pdf import PdfError, page_image
from tailor.store import Store, StoreError
from tailor.template.build import TemplateError

log = logging.getLogger("tailor")


class NoCacheStaticFiles(StaticFiles):
    """Static files the browser must revalidate on every load.

    Without this the browser caches the UI's CSS and JS modules heuristically and
    keeps showing an old UI after an update. The ETag still makes repeat loads cheap.
    """

    async def get_response(self, path: str, scope: Scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


class NewRun(BaseModel):
    jd: str = Field(min_length=40, max_length=60_000)
    company: str = Field(default="", max_length=120)
    role_title: str = Field(default="", max_length=120)
    industry: str = Field(default="", max_length=40)


class NewJobs(BaseModel):
    urls: str = Field(default="", max_length=60_000)  # links, one per line
    jd: str = Field(default="", max_length=60_000)  # or one pasted posting
    company: str = Field(default="", max_length=120)
    role_title: str = Field(default="", max_length=120)
    industry: str = Field(default="", max_length=40)
    tailor: bool = False  # also rewrite and export once analyzed


class PasteJD(BaseModel):
    jd: str = Field(min_length=40, max_length=60_000)
    company: str = Field(default="", max_length=120)
    role_title: str = Field(default="", max_length=120)


class JobIds(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)


class EditsIn(BaseModel):
    ops: list[EditOp] = Field(min_length=1, max_length=40)
    label: str = Field(default="", max_length=200)
    check_only: bool = False


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class SnapshotIn(BaseModel):
    name: str = Field(default="", max_length=100)


class BulletAction(BaseModel):
    action: Literal["accept", "revert", "edit"]
    text: str | None = Field(default=None, max_length=1000)


def _default_llm_factory(settings: Settings) -> CachedLLM:
    from tailor.llm.openrouter import make_provider

    return CachedLLM(make_provider(settings), settings.cache_dir)


def _diff_masters(old: MasterResume | None, new: MasterResume) -> dict:
    """What a re-import would change, by source_id."""
    if old is None:
        return {"added": sorted(new.all_ids()), "removed": [], "changed": []}
    ob, nb = old.all_bullets(), new.all_bullets()
    return {
        "added": sorted(new.all_ids() - old.all_ids()),
        "removed": sorted(old.all_ids() - new.all_ids()),
        "changed": sorted(sid for sid in ob.keys() & nb.keys() if ob[sid].text != nb[sid].text),
    }


def create_app(settings: Settings | None = None,
               llm_factory: Callable[[Settings], CachedLLM] | None = None,
               fetcher: Callable[[str], Fetched] | None = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Jobs left mid-step when the app last stopped go back on the queue.
        app.state.jobs.reset_interrupted()
        for row in app.state.jobs.all():
            if row.status == "queued":
                app.state.job_queue.submit(row.id, "tailor" if row.tailor_after and row.run_id else "analyze")
        app.state.job_queue.start()
        yield

    app = FastAPI(title="Resume Tailor", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)
    app.state.settings = settings
    app.state.llm_factory = llm_factory or _default_llm_factory
    store = Store(settings.master_json, settings.runs_dir)
    skills_db = SkillsDB(settings.db)
    app.state.skills_db = skills_db
    jobs = JobsDB(skills_db)
    app.state.jobs = jobs

    from tailor.discovery.routes import register as register_discovery

    register_discovery(app, skills_db, store)

    def sync_skills():
        """Bring master skills into the database (adds new ones; never overwrites your edits)."""
        if store.has_master():
            master = store.load_master()
            skills_db.seed_from_master(master, settings.lexicon())
            return master
        return None

    def llm() -> CachedLLM:
        try:
            return app.state.llm_factory(settings)
        except LLMError as e:
            raise HTTPException(400, str(e)) from e

    def load(run_id: str):
        try:
            return store.load_run(run_id)
        except StoreError as e:
            raise HTTPException(404, str(e)) from e

    @app.exception_handler(StoreError)
    async def _store_error(_, exc: StoreError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(LLMError)
    async def _llm_error(_, exc: LLMError):
        return JSONResponse({"detail": str(exc)}, status_code=502)

    @app.exception_handler(JDError)
    async def _jd_error(_, exc: JDError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(RenderError)
    async def _render_error(_, exc: RenderError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(TemplateError)
    async def _template_error(_, exc: TemplateError):
        return JSONResponse({"detail": f"Could not build the template from your .docx: {exc}"}, status_code=400)

    @app.exception_handler(FontError)
    async def _font_error(_, exc: FontError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(PdfError)
    async def _pdf_error(_, exc: PdfError):
        return JSONResponse({"detail": "LibreOffice could not turn the resume into a PDF. Close any "
                                       "LibreOffice windows that show an error and try again. If it keeps "
                                       f"failing, reinstall LibreOffice. Details: {exc}"}, status_code=500)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_, exc: RequestValidationError):
        msgs = []
        for err in exc.errors():
            field = str(err.get("loc", ["", ""])[-1])
            if field == "jd":
                msgs.append("The job description is too short or too long. Paste the whole posting "
                            "(at least a few sentences, at most 60,000 characters).")
            else:
                msgs.append(f"{field.replace('_', ' ').capitalize()}: {err.get('msg', 'invalid value')}.")
        return JSONResponse({"detail": " ".join(dict.fromkeys(msgs))}, status_code=422)

    @app.exception_handler(Exception)
    async def _unexpected(_, exc: Exception):
        log.exception("Unexpected error")
        return JSONResponse({"detail": f"Something went wrong on the server ({type(exc).__name__}: {exc}). "
                                       f"The full error is in the terminal running the app."}, status_code=500)

    # ----- status and config -----
    @app.get("/api/status")
    def status():
        return {
            "master": store.has_master(), "draft": store.has_draft(),
            "master_docx": str(settings.master_docx.relative_to(ROOT)) if settings.master_docx.is_relative_to(ROOT)
            else settings.master_docx.name,
            "master_docx_found": settings.master_docx.exists(),
            "libreoffice": bool(settings.soffice()), "api_key": bool(settings.api_key),
            "model": settings.model, "max_pages": settings.max_pages,
        }

    @app.get("/api/industries")
    def industries():
        return sorted(settings.frameworks())

    # ----- master -----
    @app.get("/api/master")
    def get_master():
        if store.has_master():
            return {"master": store.load_master(), "is_draft": False}
        if store.has_draft():
            return {"master": store.load_draft(), "is_draft": True}
        raise HTTPException(404, "No master resume yet. Import your .docx first.")

    @app.put("/api/master")
    def put_master(master: MasterResume):
        from_import = not store.has_master()  # first save of a draft brings its layout
        warnings = store.save_master(master, from_import=from_import)
        sync_skills()
        return {"saved": True, "warnings": warnings}

    @app.post("/api/master/import")
    def import_master(file: UploadFile | None = File(default=None)):
        src = settings.master_docx
        if file is not None:
            name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(file.filename or "resume.docx").name)
            if not name.lower().endswith(".docx"):
                raise HTTPException(400, "Upload a .docx file.")
            src = settings.master_docx.parent / name
            src.parent.mkdir(parents=True, exist_ok=True)
            with open(src, "wb") as fh:
                shutil.copyfileobj(file.file, fh)
        if not src.exists():
            raise HTTPException(404, f"{src.name} not found. Put it in data/master/ or upload it.")
        try:
            result = import_docx(src, settings.lexicon(), settings.lint_rules())
        except Exception as e:  # a corrupt or non-Word file
            raise HTTPException(400, f"Could not read {src.name} as a Word document ({type(e).__name__}). "
                                     f"Save it again from Word as .docx and retry.") from e
        old = store.load_master() if store.has_master() else None
        draft = carry_ids(result.master, old) if old else result.master
        store.save_draft(draft)
        from docx import Document

        from tailor.importer.summary import summarize

        total = sum(1 for p in Document(str(src)).paragraphs if p.text.strip())
        summary = summarize(draft, paragraphs_total=total, paragraphs_mapped=len(result.paragraphs))
        return {"draft": draft, "notes": [n.__dict__ for n in result.notes], "diff": _diff_masters(old, draft),
                "summary": summary}

    @app.post("/api/master/accept-draft")
    def accept_draft():
        draft = store.load_draft()
        warnings = store.save_master(draft, from_import=True)
        store.draft_json.unlink(missing_ok=True)
        sync_skills()
        return {"saved": True, "warnings": warnings}

    def context(master) -> pipeline.Context:
        """The Skills database now (synced with the master), your details and JD demand."""
        sync_skills()
        return pipeline.Context(known=skills_db.known(_valid_ids(master)),
                                profile=load_profile(settings.profile_path),
                                demand=skills_db.demand(), jd_count=skills_db.jd_count())

    # ----- skills -----
    def _valid_ids(master) -> set[str]:
        return set(evidence_items(master)) if master else set()

    def _check_evidence(body: SkillIn, master) -> None:
        bad = [e for e in body.evidence if e not in _valid_ids(master)]
        if bad:
            raise HTTPException(400, f"Not items on your master resume: {', '.join(bad[:5])}.")

    @app.get("/api/skills")
    def list_skills(q: str = "", category: str = ""):
        master = sync_skills()
        ids = _valid_ids(master)
        cats = list(dict.fromkeys((master.order.skill_categories if master else []) + skills_db.categories()))
        return {"skills": [to_out(r, ids) for r in skills_db.search(q, category)], "categories": cats}

    @app.post("/api/skills")
    def create_skill(body: SkillIn):
        master = sync_skills()
        _check_evidence(body, master)
        try:
            row = skills_db.create(body, settings.lexicon())
        except DuplicateSkill as e:
            raise HTTPException(409, str(e)) from e
        return to_out(row, _valid_ids(master))

    @app.put("/api/skills/{skill_id}")
    def update_skill(skill_id: int, body: SkillIn):
        master = store.load_master() if store.has_master() else None
        _check_evidence(body, master)
        try:
            row = skills_db.update(skill_id, body, settings.lexicon())
        except KeyError:
            raise HTTPException(404, "No such skill.") from None
        except DuplicateSkill as e:
            raise HTTPException(409, str(e)) from e
        return to_out(row, _valid_ids(master))

    @app.delete("/api/skills/{skill_id}")
    def delete_skill(skill_id: int):
        row = skills_db.get(skill_id)
        if row is None:
            raise HTTPException(404, "No such skill.")
        if row.master_id and store.has_master() and any(
                sk.source_id == row.master_id for sk in store.load_master().skills):
            raise HTTPException(409, f'"{row.name}" is on your master skills lines. Remove it from the '
                                     "master resume first, or it would come back on the next sync.")
        skills_db.delete(skill_id)
        return {"deleted": True}

    @app.get("/api/skills/{skill_id}/evidence")
    def skill_evidence(skill_id: int):
        row = skills_db.get(skill_id)
        if row is None:
            raise HTTPException(404, "No such skill.")
        master = store.load_master() if store.has_master() else None
        items = evidence_items(master) if master else {}
        ids = list(row.evidence or []) + ([row.master_id] if row.master_id else [])
        return [items[i].__dict__ for i in dict.fromkeys(ids) if i in items]

    @app.get("/api/evidence-items")
    def all_evidence_items():
        """Every master item a skill can be linked to, for the evidence picker."""
        master = store.load_master()
        return [it.__dict__ for it in evidence_items(master).values() if it.kind != "skills_line"]

    @app.post("/api/skills/discover")
    def discover_skills():
        from tailor.pipeline.discover import discover

        master = sync_skills()
        if master is None:
            raise HTTPException(404, "No master resume yet. Import your .docx first.")
        return {"proposals": [p.__dict__ for p in discover(master, skills_db, llm(), settings.lexicon())]}

    # ----- runs -----
    @app.get("/api/runs")
    def list_runs():
        return store.list_runs()

    @app.post("/api/runs")
    def new_run(body: NewRun):
        master = store.load_master()
        t = pipeline.analyze(master, body.jd, llm(), settings, company=body.company.strip(),
                             role_title=body.role_title.strip(), industry=body.industry.strip(),
                             ctx=context(master))
        store.save_run(t, master, body.jd)
        skills_db.record_demand(t.run_id, t.requirements.all_terms(), settings.lexicon())
        row = jobs.create(jd_text=body.jd, company=t.company, title=t.role_title, industry=body.industry,
                          source="paste", status="ready", run_id=t.run_id)
        jobs.record(row.id, t, "Analyzed")
        return t

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str, editor: bool = False):
        t, m, d = load(run_id)
        files = sorted(p.name for p in d.iterdir() if p.suffix in (".docx", ".pdf"))
        names = {r.source_id: f"{r.title}, {r.company}" for r in m.roles}
        names |= {p.source_id: p.name for p in m.projects}
        names |= {e.source_id: e.degree for e in m.education}
        names["summary"] = "Summary"
        out = {"run": t, "files": files, "parents": names,
               "skills": {s.source_id: {"name": s.name, "category": s.category} for s in m.skills}}
        if editor:  # what the export page can add back
            o = chat_outline(t, m, Editor(t, m, settings, context(m).known))
            out |= {"not_shown": o["not_shown"], "can_add": o["skills_you_can_add"],
                    "history": history.state(run_id)}
        return out

    @app.delete("/api/runs/{run_id}")
    def delete_run(run_id: str):
        load(run_id)
        store.delete_run(run_id)
        skills_db.forget_run(run_id)
        while (row := jobs.for_run(run_id)) is not None:
            jobs.delete(row.id)
        history.forget(run_id)
        return {"deleted": run_id}

    # ----- your details (for hard flags) -----
    @app.get("/api/profile")
    def get_profile():
        return load_profile(settings.profile_path)

    @app.put("/api/profile")
    def put_profile(body: Profile):
        save_profile(settings.profile_path, body)
        return body

    @app.post("/api/runs/{run_id}/placement")
    def placement(run_id: str):
        """Place skills again from the Skills database, for example after adding a gap to it."""
        t, m, _ = load(run_id)
        pipeline.place(t, m, settings, context(m))
        matcher = Matcher.from_requirements(t.requirements, settings.lexicon(), settings.scoring.preferred_factor)
        sel = select(m, matcher, t.placed_skills, settings.budget, settings.scoring)
        t.skill_ids, t.skill_category_order = sel.skill_ids, sel.skill_category_order
        store.save_run(t)
        if (row := jobs.for_run(run_id)) is not None and row.score != (t.match.score if t.match else None):
            jobs.record(row.id, t, "Rescored")
        history.note(t, "Skills placed again from the Skills page")
        return t

    @app.post("/api/runs/{run_id}/rewrite")
    def rewrite(run_id: str):
        t, m, _ = load(run_id)
        pipeline.rewrite(t, m, llm(), settings, ctx=context(m))
        t.dropped_ids = []
        store.save_run(t)
        if (row := jobs.for_run(run_id)) is not None:
            jobs.record(row.id, t, "Rewritten")
        history.note(t, "Rewritten by the model")
        return t

    @app.patch("/api/runs/{run_id}/bullets/{source_id}")
    def bullet(run_id: str, source_id: str, body: BulletAction):
        t, m, _ = load(run_id)
        idx = next((i for i, b in enumerate(t.bullets) if b.source_id == source_id), None)
        if idx is None:
            raise HTTPException(404, "No such bullet in this run.")
        b = t.bullets[idx]
        approved = [p.name for p in t.placed_skills if p.suggested_by != "fill"]
        lexicon, rules = settings.lexicon(), settings.lint_rules()
        if body.action == "revert":
            b = b.model_copy(update={"final_text": b.original_text, "status": BulletStatus.original, "issues": []})
        elif body.action == "edit":
            if not body.text or not body.text.strip():
                raise HTTPException(400, "Edited text is empty.")
            b = recheck_edit(b, body.text, approved, lexicon, rules)
        matcher = Matcher.from_requirements(t.requirements, lexicon, settings.scoring.preferred_factor)
        ranked = select(m, matcher, t.placed_skills, settings.budget, settings.scoring).ranked_terms
        apply_bold([b], pipeline.bold_candidates(ranked, m, context(m).known, lexicon), lexicon, rules)
        fitter = settings.line_fitter(m)
        if fitter is not None and fitter.applies(b.parent_id):
            kind = kind_for(b.parent_id)
            fit = fitter.measure(b.final_text, kind, b.bold_terms)
            b.lines, b.last_line = fit.lines, fit.last_fill
            b.issues = [i for i in b.issues if i.code not in LINE_CODES] + [
                i.model_copy(update={"severity": Severity.warning})
                for i in fitter.issues(b.final_text, kind, b.source_id, b.bold_terms)]
        t.bullets[idx] = b
        if fitter is not None:
            t.audit_report.checks = [c for c in t.audit_report.checks if c.check != "line_fit"]
            t.audit_report.add("line_fit", *pipeline.line_fit_check(t, fitter))
        store.save_run(t)
        return b

    def export_run(t, m, d) -> tuple[list[str], object]:
        base = export_basename(m, t)
        for old in list(d.glob("*.docx")) + list(d.glob("*.pdf")):
            old.unlink()
        t.dropped_ids = []
        res = export(t, m, settings, d, basename=base)
        store.save_run(t)
        files = sorted(p.name for p in d.iterdir() if p.suffix in (".docx", ".pdf"))
        if (row := jobs.for_run(t.run_id)) is not None:
            jobs.record(row.id, t, "Exported", files)
            jobs.update(row.id, status="done", stage="")
        return files, res

    @app.post("/api/runs/{run_id}/export")
    def do_export(run_id: str):
        t, m, d = load(run_id)
        files, res = export_run(t, m, d)
        return {"run": t, "files": files, "pages": res.pages, "dropped": res.dropped}

    @app.get("/api/runs/{run_id}/files/{kind}")
    def download(run_id: str, kind: Literal["docx", "pdf", "json"], inline: bool = False):
        t, _, d = load(run_id)
        if kind == "json":
            path = d / "tailored.json"
            return FileResponse(path, media_type="application/json",
                                filename=f"tailored_{t.run_id}.json")
        files = sorted(d.glob(f"*.{kind}"))
        if not files:
            raise HTTPException(404, f"No {kind} yet. Export first.")
        media = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                 "pdf": "application/pdf"}[kind]
        disposition = "inline" if inline else "attachment"
        return FileResponse(files[0], media_type=media, filename=files[0].name,
                            content_disposition_type=disposition)

    @app.get("/api/runs/{run_id}/preview/{page}.png")
    def preview(run_id: str, page: int):
        """A page of the exported PDF as an image, so the preview works in every browser."""
        _, _, d = load(run_id)
        pdfs = sorted(d.glob("*.pdf"))
        if not pdfs:
            raise HTTPException(404, "No PDF yet. Export first.")
        try:
            img = page_image(pdfs[0], page, d / f".preview-{page}.png")
        except IndexError as e:
            raise HTTPException(404, str(e)) from e
        return FileResponse(img, media_type="image/png", headers={"Cache-Control": "no-store"})

    # ----- the export page: edits, chat, history, versions, live preview -----
    history = History(skills_db)
    app.state.history = history
    draft_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)

    def history_state(run_id: str) -> dict:
        return history.state(run_id)

    def job_for(t) -> int:
        """The job a run belongs to, made now for a run that has none."""
        row = jobs.for_run(t.run_id)
        if row is None:
            row = jobs.create(company=t.company, title=t.role_title, industry=t.industry, source="paste",
                              status="ready", run_id=t.run_id)
        return row.id

    def commit(before, after, label: str):
        store.save_run(after)
        history.record(before, after, label)
        return {"run": after, "history": history_state(after.run_id)}

    def edit_label(results) -> str:
        if len(results) == 1:
            return results[0].summary
        return f"{results[0].summary} and {len(results) - 1} more"

    @app.post("/api/runs/{run_id}/edits")
    def edits(run_id: str, body: EditsIn):
        """Check ops (check_only) or apply them all. Nothing is applied if any op fails."""
        t, m, _ = load(run_id)
        known = context(m).known
        if body.check_only:
            return {"results": Editor(t, m, settings, known).check_all(body.ops)}
        try:
            new, results = apply_ops(t, m, settings, body.ops, known)
        except EditRefused as e:
            return JSONResponse(status_code=422, content={
                "detail": str(e) or "Nothing to change.",
                "results": [r.model_dump(mode="json") for r in e.results]})
        return {**commit(t, new, body.label or edit_label(results)), "results": results}

    @app.get("/api/runs/{run_id}/ats-audit")
    def ats_audit(run_id: str):
        """Layer C: Pass/Warn/Fail checks on the exported files, with the raw text a parser sees."""
        from tailor.scoring.ats_audit import audit_run_dir

        _, _, d = load(run_id)
        audit = audit_run_dir(d, settings.config_dir / "rubric.yaml")
        if audit is None:
            return {"audit": None, "detail": "Export first: the audit reads the exported PDF and .docx."}
        return {"audit": audit.to_dict()}

    @app.get("/api/runs/{run_id}/quality")
    def quality(run_id: str):
        """Layer A: resume quality, from what the reader sees. The job description is never used."""
        from tailor.scoring.ats_audit import audit_run_dir
        from tailor.scoring.quality import score_run

        t, m, d = load(run_id)
        audit = audit_run_dir(d, settings.config_dir / "rubric.yaml")
        return score_run(t, m, settings.lint_rules(), settings.rubric(), audit)

    @app.post("/api/runs/{run_id}/chat")
    def chat(run_id: str, body: ChatIn):
        t, m, _ = load(run_id)
        known = context(m).known
        rules = settings.lint_rules()
        return chat_propose(body.message, t, m, lambda: Editor(t, m, settings, known), llm(),
                            sorted(set(rules.banned_phrases + rules.buzzwords)))

    @app.get("/api/runs/{run_id}/history")
    def get_history(run_id: str):
        t, _, _ = load(run_id)
        snaps = jobs.versions(job_for(t))
        return {**history_state(run_id),
                "versions": [{"id": v.id, "label": v.label, "files": v.files, "created_at": v.created_at.isoformat(),
                              "score": (v.data.get("match") or {}).get("score")} for v in snaps]}

    def move_to(run_id: str, state) -> dict:
        if state is None:
            raise HTTPException(409, "Nothing to go back or forward to.")
        state.run_id = run_id
        store.save_run(state)
        return {"run": state, "history": history_state(run_id)}

    @app.post("/api/runs/{run_id}/undo")
    def undo(run_id: str):
        load(run_id)
        return move_to(run_id, history.undo(run_id))

    @app.post("/api/runs/{run_id}/redo")
    def redo(run_id: str):
        load(run_id)
        return move_to(run_id, history.redo(run_id))

    @app.post("/api/runs/{run_id}/history/{seq}")
    def go_to(run_id: str, seq: int):
        load(run_id)
        return move_to(run_id, history.go(run_id, seq))

    @app.post("/api/runs/{run_id}/snapshots")
    def snapshot(run_id: str, body: SnapshotIn):
        t, _, _ = load(run_id)
        jobs.record(job_for(t), t, body.name.strip() or "Snapshot")
        return get_history(run_id)

    def version_or_404(run_id: str, vid: int):
        t, m, d = load(run_id)
        v = next((v for v in jobs.versions(job_for(t)) if v.id == vid), None)
        if v is None:
            raise HTTPException(404, "No such version of this resume.")
        try:
            state = TailoredResume.model_validate(v.data)
        except ValueError as e:
            raise HTTPException(409, "That version was saved by an older app and cannot be read.") from e
        state.run_id = run_id
        return t, m, d, v, state

    @app.post("/api/runs/{run_id}/versions/{vid}/restore")
    def restore_version(run_id: str, vid: int):
        t, _, _, v, state = version_or_404(run_id, vid)
        return commit(t, state, f"Went back to the version \u201c{v.label}\u201d")

    @app.post("/api/runs/{run_id}/versions/{vid}/export")
    def export_version(run_id: str, vid: int):
        """Render a saved version to its own folder; the current resume is not changed."""
        _, m, d, v, state = version_or_404(run_id, vid)
        out = d / "versions" / str(vid)
        shutil.rmtree(out, ignore_errors=True)
        try:
            res = export(state, m, settings, out, basename=export_basename(m, state))
        except (RenderError, PdfError, FontError, TemplateError, KeyError) as e:
            raise HTTPException(409, f"That version could not be exported: {e}") from e
        files = sorted(p.name for p in out.iterdir() if p.suffix in (".docx", ".pdf"))
        jobs.set_files(v.id, files)
        return {"files": files, "pages": res.pages}

    @app.get("/api/runs/{run_id}/versions/{vid}/files/{kind}")
    def version_file(run_id: str, vid: int, kind: Literal["docx", "pdf"]):
        _, _, d = load(run_id)
        files = sorted((d / "versions" / str(vid)).glob(f"*.{kind}"))
        if not files:
            raise HTTPException(404, "Export that version first.")
        media = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                 "pdf": "application/pdf"}[kind]
        return FileResponse(files[0], media_type=media, filename=files[0].name)

    @app.post("/api/runs/{run_id}/draft")
    def draft(run_id: str):
        """Render the current state the way Export would, into a draft folder, for the live preview."""
        t, m, d = load(run_id)
        key = hashlib.sha256(t.model_dump_json(exclude={"audit_report", "page_count", "page_fill",
                                                        "dropped_ids", "created_at"}).encode()).hexdigest()[:16]
        out = d / "draft"
        stamp = out / "state.json"
        with draft_locks[run_id]:
            if stamp.exists():
                saved = json.loads(stamp.read_text(encoding="utf-8"))
                if saved.get("key") == key:
                    return saved
            shutil.rmtree(out, ignore_errors=True)
            work = t.model_copy(deep=True)
            try:
                res = export(work, m, settings, out, basename="draft")
            except (RenderError, PdfError, FontError, TemplateError) as e:
                raise HTTPException(409, f"The preview could not be made: {e}") from e
            info = {"key": key, "pdf": res.pdf is not None, "pages": res.pages, "fill": res.fill,
                    "dropped": res.dropped, "failed": [c.check for c in work.audit_report.checks
                                                       if not c.passed]}
            stamp.write_text(json.dumps(info), encoding="utf-8")
            return info

    @app.get("/api/runs/{run_id}/draft/{page}.png")
    def draft_page(run_id: str, page: int):
        _, _, d = load(run_id)
        pdf = d / "draft" / "draft.pdf"
        if not pdf.exists():
            raise HTTPException(404, "No preview yet.")
        try:
            img = page_image(pdf, page, d / "draft" / f"page-{page}.png")
        except IndexError as e:
            raise HTTPException(404, str(e)) from e
        return FileResponse(img, media_type="image/png", headers={"Cache-Control": "no-store"})

    # ----- jobs: links and batches -----
    def worker_analyze(row):
        if not store.has_master():
            raise ValueError("No master resume yet. Import your .docx first.")
        master = store.load_master()
        t = pipeline.analyze(master, row.jd_text, app.state.llm_factory(settings), settings,
                             company=row.company, role_title=row.title, industry=row.industry,
                             ctx=context(master))
        store.save_run(t, master, row.jd_text)
        skills_db.record_demand(t.run_id, t.requirements.all_terms(), settings.lexicon())
        return t

    def worker_tailor(run_id: str):
        t, m, d = store.load_run(run_id)
        pipeline.rewrite(t, m, app.state.llm_factory(settings), settings, ctx=context(m))
        store.save_run(t)
        files, _ = export_run(t, m, d)
        return t, files

    steps = Steps(jobs=jobs, fetch=fetcher or fetch_job, analyze=worker_analyze, tailor=worker_tailor,
                  submit=lambda job_id, action: app.state.job_queue.submit(job_id, action))
    app.state.job_queue = JobQueue(steps.run)

    def import_runs() -> None:
        """Runs made before jobs existed get a job each, so the dashboard shows them.

        Skipped while a job is still being worked on and not yet linked to its run:
        its run may already be on disk, and importing it then would list the job twice.
        """
        rows = jobs.all()
        if any(not r.run_id and r.status in ("queued", "fetching", "analyzing", "tailoring") for r in rows):
            return
        known = {r.run_id for r in rows if r.run_id}
        for summary in store.list_runs():
            if summary["run_id"] in known:
                continue
            try:
                t, _, d = store.load_run(summary["run_id"])
            except StoreError:
                continue
            jd = (d / "jd.txt").read_text(encoding="utf-8") if (d / "jd.txt").exists() else ""
            row = jobs.create(jd_text=jd, company=t.company, title=t.role_title, industry=t.industry,
                              source="paste", status="done" if summary["exported"] else "ready", run_id=t.run_id)
            jobs.record(row.id, t, "Imported", sorted(p.name for p in d.iterdir() if p.suffix in (".docx", ".pdf")))

    def job_or_404(job_id: int):
        row = jobs.get(job_id)
        if row is None:
            raise HTTPException(404, "No such job.")
        return row

    @app.get("/api/jobs")
    def list_jobs():
        import_runs()
        rows = [job_out(r) for r in jobs.all()]
        active = sum(1 for r in rows if r["status"] in ("queued", "fetching", "analyzing", "tailoring"))
        return {"jobs": rows, "active": active}

    @app.post("/api/jobs")
    def add_jobs(body: NewJobs):
        if not store.has_master():
            raise HTTPException(400, "No master resume yet. Import your .docx first.")
        urls, bad = split_urls(body.urls)
        if not urls and len(body.jd.strip()) < 40:
            raise HTTPException(400, "Add at least one link (one per line) or paste a job description.")
        if len(urls) > 100:
            raise HTTPException(400, "At most 100 links at a time.")
        batch = new_batch()
        made = []
        for u in urls:
            if (why := check_url(u)) is not None:
                bad.append(f"{u} ({why})")
                continue
            made.append(jobs.create(url=u, industry=body.industry, batch=batch, tailor_after=body.tailor))
        if body.jd.strip():
            made.append(jobs.create(jd_text=body.jd, company=body.company, title=body.role_title,
                                    industry=body.industry, batch=batch, source="paste", tailor_after=body.tailor))
        for row in made:
            app.state.job_queue.submit(row.id, "analyze")
        return {"batch": batch, "jobs": [job_out(r) for r in made], "skipped": bad}

    @app.get("/api/jobs/download.zip")
    def download_zip(ids: str = "", kind: Literal["pdf", "docx", "both"] = "pdf"):
        wanted = {int(x) for x in re.findall(r"\d+", ids)}
        rows = [r for r in jobs.all() if r.run_id and (not wanted or r.id in wanted)]
        entries = []
        exts = ("pdf", "docx") if kind == "both" else (kind,)
        name = store.load_master().contact.name if store.has_master() else ""
        for r in rows:
            try:
                d = store.find_run(r.run_id)
            except StoreError:
                continue
            for ext in exts:
                for f in sorted(d.glob(f"*.{ext}")):
                    entries.append((zip_name(name, r.company, r.title, ext), f.read_bytes()))
        if not entries:
            raise HTTPException(404, "No exported resumes for those jobs yet. Tailor and export them first.")
        data = build_zip(entries)
        stamp = datetime.now().strftime("%Y-%m-%d")
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="resumes-{stamp}.zip"'})

    @app.post("/api/jobs/tailor")
    def tailor_jobs(body: JobIds):
        queued = []
        for job_id in body.ids:
            row = jobs.get(job_id)
            if row is None or row.status in ("queued", "fetching", "analyzing", "tailoring", "needs_paste"):
                continue
            jobs.update(job_id, status="queued", stage="Waiting to tailor", tailor_after=True, error="")
            app.state.job_queue.submit(job_id, "tailor" if row.run_id else "analyze")
            queued.append(job_id)
        return {"queued": queued}

    @app.post("/api/jobs/{job_id}/paste")
    def paste_jd(job_id: int, body: PasteJD):
        row = job_or_404(job_id)
        if row.status in ("fetching", "analyzing", "tailoring"):
            raise HTTPException(409, "That job is being worked on. Try again when it finishes.")
        jobs.update(job_id, jd_text=body.jd, company=body.company.strip() or row.company,
                    title=body.role_title.strip() or row.title, source=row.source if row.url else "paste",
                    status="queued", stage="Waiting", error="")
        app.state.job_queue.submit(job_id, "analyze")
        return job_out(jobs.get(job_id))

    @app.post("/api/jobs/{job_id}/retry")
    def retry_job(job_id: int):
        row = job_or_404(job_id)
        if row.status not in ("error", "needs_paste"):
            raise HTTPException(409, "Only jobs that failed or need pasting can be retried.")
        action = "tailor" if row.run_id and row.tailor_after else "analyze"
        jobs.update(job_id, status="queued", stage="Waiting", error="")
        app.state.job_queue.submit(job_id, action)
        return job_out(jobs.get(job_id))

    @app.get("/api/jobs/{job_id}/versions")
    def job_versions(job_id: int):
        job_or_404(job_id)
        return [{"id": v.id, "label": v.label, "run_id": v.run_id, "files": v.files,
                 "created_at": v.created_at.isoformat(),
                 "score": (v.data.get("match") or {}).get("score")} for v in jobs.versions(job_id)]

    @app.delete("/api/jobs/{job_id}")
    def delete_job(job_id: int, with_run: bool = True):
        row = job_or_404(job_id)
        if row.status in ("fetching", "analyzing", "tailoring"):
            raise HTTPException(409, "That job is being worked on. Delete it when it finishes.")
        jobs.delete(job_id)
        if with_run and row.run_id:
            try:
                store.delete_run(row.run_id)
                skills_db.forget_run(row.run_id)
                history.forget(row.run_id)
            except StoreError:
                pass
        return {"deleted": job_id}

    # ----- UI -----
    ui_dir = ROOT / "ui"
    if ui_dir.exists():
        app.mount("/ui", NoCacheStaticFiles(directory=ui_dir, html=True), name="ui")

        @app.get("/", include_in_schema=False)
        def root():
            return RedirectResponse("/ui/")

    return app


app = create_app()
