"""FastAPI app: JSON API under /api and the web UI at /.

Runs locally only (the CLI binds to 127.0.0.1). The LLM is created per request
through app.state.llm_factory, so tests can swap in a fake.
"""

from __future__ import annotations

import io
import logging
from contextlib import asynccontextmanager
import re
import shutil
import zipfile
from pathlib import Path
from typing import Callable, Literal

from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.types import Scope
from pydantic import BaseModel, Field

from tailor import ROOT
from tailor.config import Settings, load_settings
from tailor.db import Database
from tailor.db.discover import discover_skills
from tailor.db.jobs import JobStore
from tailor.db.skills import SkillInput, SkillStore, master_sources
from tailor.db.versions import VersionStore
from tailor.editor import EditError, EditOperation, VersionedEditor
from tailor.jobs.worker import JobWorker
from tailor.importer.docx_import import carry_ids, import_docx
from tailor.llm.base import CachedLLM, LLMError
from tailor.models import MasterResume
from tailor.pipeline import run as pipeline
from tailor.pipeline.run import JDError
from tailor.render.docx_render import RenderError
from tailor.render.edit_map import pdf_edit_map
from tailor.render.fit import export, export_basename
from tailor.render.fonts import FontError
from tailor.render.pdf import PdfError, page_image
from tailor.template.build import TemplateError
from tailor.store import Store, StoreError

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
    jd: str = Field(default="", max_length=60_000)
    urls: list[str] = Field(default_factory=list, max_length=50)
    company: str = Field(default="", max_length=120)
    role_title: str = Field(default="", max_length=120)
    industry: str = Field(default="", max_length=40)


class PasteJob(BaseModel):
    jd: str = Field(min_length=40, max_length=60_000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=3, max_length=4000)


class SnapshotRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)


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


def _job_json(record) -> dict:
    return {
        "run_id": record.run_id, "company": record.company, "role_title": record.role_title,
        "status": record.status, "url": record.url, "location": record.location,
        "platform": record.platform, "score": record.score, "flags": record.flags,
        "progress": record.progress, "error": record.error, "created_at": record.created_at,
    }


def create_app(settings: Settings | None = None,
               llm_factory: Callable[[Settings], CachedLLM] | None = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(application):
        if settings.worker_enabled:
            application.state.job_worker.start()
        yield
        application.state.job_worker.stop()

    app = FastAPI(title="Resume Tailor", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)
    app.state.settings = settings
    app.state.llm_factory = llm_factory or _default_llm_factory
    store = Store(settings.master_json, settings.runs_dir)
    skills = SkillStore(Database(settings.database_path or settings.runs_dir.parent / "tailor.db"))
    app.state.skill_store = skills
    jobs = JobStore(skills.database)
    app.state.job_store = jobs
    versions = VersionStore(skills.database)
    editor = VersionedEditor(settings, store, versions)
    app.state.version_store = versions
    app.state.editor = editor
    worker = JobWorker(settings, store, skills, jobs, lambda s: llm())
    app.state.job_worker = worker

    if store.has_master():
        skills.sync_master(store.load_master())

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
        skills.sync_master(master)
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
        skills.sync_master(draft)
        store.draft_json.unlink(missing_ok=True)
        return {"saved": True, "warnings": warnings}

    # ----- skills -----
    @app.get("/api/skills")
    def list_skills(q: str = "", category: str = ""):
        master = store.load_master()
        return {
            "skills": skills.list(q, category),
            "sources": {source_id: values["label"] for source_id, values in master_sources(master).items()},
            "categories": skills.categories(),
        }

    @app.post("/api/skills")
    def create_skill(body: SkillInput):
        try:
            return skills.create(body, store.load_master())
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.put("/api/skills/{skill_id}")
    def update_skill(skill_id: int, body: SkillInput):
        try:
            return skills.update(skill_id, body, store.load_master())
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.delete("/api/skills/{skill_id}")
    def delete_skill(skill_id: int):
        try:
            skills.delete(skill_id)
            return {"deleted": skill_id}
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/skills/discover")
    def discover():
        return discover_skills(llm(), store.load_master(), skills)

    # ----- collaborative versions -----
    @app.get("/api/jobs/{run_id}/versions")
    def list_versions(run_id: str):
        versions.ensure_initial(store, run_id)
        return [{"version": record.version, "name": record.name, "created_at": record.created_at,
                 "operations": record.operations} for record in versions.list(run_id)]

    @app.post("/api/jobs/{run_id}/versions")
    def snapshot(run_id: str, body: SnapshotRequest):
        tailored, master, _ = load(run_id)
        record = versions.create(run_id, tailored, master, [], body.name)
        return {"version": record.version, "name": record.name}

    @app.post("/api/jobs/{run_id}/undo")
    def undo(run_id: str):
        current = jobs.get(run_id).current_version
        if current <= 1:
            raise HTTPException(400, "Nothing to undo.")
        tailored, master, _ = versions.get(run_id, current - 1)
        versions.set_current(run_id, current - 1)
        store.save_run(tailored)
        export(tailored, master, settings, store.find_run(run_id), basename=export_basename(master, tailored))
        return tailored

    @app.post("/api/jobs/{run_id}/redo")
    def redo(run_id: str):
        current = jobs.get(run_id).current_version
        available = [record.version for record in versions.list(run_id)]
        if current + 1 not in available:
            raise HTTPException(400, "Nothing to redo.")
        tailored, master, _ = versions.get(run_id, current + 1)
        versions.set_current(run_id, current + 1)
        store.save_run(tailored)
        export(tailored, master, settings, store.find_run(run_id), basename=export_basename(master, tailored))
        return tailored

    @app.post("/api/jobs/{run_id}/versions/{version}/export")
    def export_version(run_id: str, version: int):
        tailored, master, _ = versions.get(run_id, version)
        directory = store.find_run(run_id) / "versions" / str(version)
        result = export(tailored, master, settings, directory, basename=export_basename(master, tailored))
        return {"pages": result.pages, "version": version,
                "files": sorted(p.name for p in directory.iterdir() if p.suffix in (".docx", ".pdf"))}

    @app.get("/api/jobs/{run_id}/versions/{version}/files/{kind}")
    def download_version(run_id: str, version: int, kind: Literal["docx", "pdf"]):
        directory = store.find_run(run_id) / "versions" / str(version)
        files = sorted(directory.glob(f"*.{kind}"))
        if not files:
            raise HTTPException(404, "Export this version first.")
        return FileResponse(files[0], filename=files[0].name)

    @app.post("/api/runs/{run_id}/chat")
    def chat(run_id: str, body: ChatRequest):
        try:
            return editor.chat(run_id, body.message, llm())
        except EditError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/runs/{run_id}/operations")
    def operations(run_id: str, body: list[EditOperation]):
        try:
            return editor.propose(run_id, body)
        except EditError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/proposals/{token}/apply")
    def apply_proposal(token: str):
        try:
            tailored, _, version, _ = editor.apply(token)
            jobs.status(tailored.run_id, "reviewed")
            return {"run": tailored, "version": version}
        except (EditError, ValueError) as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/proposals/{token}/preview/{page}.png")
    def proposal_preview(token: str, page: int):
        try:
            proposal = versions.proposal(token)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        pdf = Path(proposal.directory) / "proposal.pdf"
        if not pdf.exists():
            raise HTTPException(404, "No proposal PDF.")
        image = page_image(pdf, page, Path(proposal.directory) / f"preview-{page}.png")
        return FileResponse(image, media_type="image/png", headers={"Cache-Control": "no-store"})

    # ----- batch jobs -----
    @app.post("/api/jobs")
    def create_jobs(body: NewJobs):
        if not body.urls and len(body.jd.strip()) < 40:
            raise HTTPException(422, "Paste a full job description or provide at least one job URL.")
        records = []
        for url in body.urls:
            records.append(jobs.create(url=url.strip(), company=body.company.strip(),
                                       role_title=body.role_title.strip(), industry=body.industry.strip()))
        if body.jd.strip():
            records.append(jobs.create(jd=body.jd.strip(), company=body.company.strip(),
                                       role_title=body.role_title.strip(), industry=body.industry.strip()))
        worker.notify()
        return [_job_json(record) for record in records]

    @app.get("/api/jobs")
    def list_jobs(status: str = "", minimum_score: float = 0, sort: str = "score"):
        return [_job_json(record) for record in jobs.list(status=status, minimum_score=minimum_score, sort=sort)]

    @app.get("/api/jobs/export.zip")
    def export_jobs_zip():
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for record in jobs.list(status="exported"):
                _, _, directory = load(record.run_id)
                for path in sorted(directory.glob("*.docx")) + sorted(directory.glob("*.pdf")):
                    archive.write(path, path.name)
        return Response(buffer.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="resume-tailor-jobs.zip"'})

    @app.get("/api/jobs/{run_id}")
    def get_job(run_id: str):
        try:
            return _job_json(jobs.get(run_id))
        except ValueError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/jobs/{run_id}/paste")
    def paste_job(run_id: str, body: PasteJob):
        jobs.paste(run_id, body.jd.strip())
        worker.notify()
        return _job_json(jobs.get(run_id))

    @app.post("/api/jobs/{run_id}/tailor")
    def requeue_job(run_id: str):
        jobs.requeue(run_id)
        worker.notify()
        return _job_json(jobs.get(run_id))

    @app.post("/api/jobs/{run_id}/reviewed")
    def reviewed_job(run_id: str):
        jobs.status(run_id, "reviewed")
        return _job_json(jobs.get(run_id))

    @app.post("/api/jobs/{run_id}/export")
    def export_job(run_id: str):
        record = jobs.get(run_id)
        tailored, master, directory = load(run_id)
        base = export_basename(master, tailored)
        for old in list(directory.glob("*.docx")) + list(directory.glob("*.pdf")):
            old.unlink()
        tailored.dropped_ids = []
        result = export(tailored, master, settings, directory, basename=base)
        store.save_run(tailored)
        jobs.complete(tailored, status="exported")
        return {"run": tailored, "files": sorted(p.name for p in directory.iterdir()
                if p.suffix in (".docx", ".pdf")), "pages": result.pages,
                "job": _job_json(jobs.get(run_id))}

    # ----- runs -----
    @app.get("/api/runs")
    def list_runs():
        return store.list_runs()

    @app.post("/api/runs")
    def new_run(body: NewRun):
        master = store.load_master()
        t = pipeline.analyze(master, body.jd, llm(), settings, company=body.company.strip(),
                             role_title=body.role_title.strip(), industry=body.industry.strip(),
                             skill_store=skills)
        store.save_run(t, master, body.jd)
        jobs.record(t)
        return t

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str):
        t, m, d = load(run_id)
        files = sorted(p.name for p in d.iterdir() if p.suffix in (".docx", ".pdf"))
        names = {r.source_id: f"{r.title}, {r.company}" for r in m.roles}
        names |= {p.source_id: p.name for p in m.projects}
        names |= {e.source_id: e.degree for e in m.education}
        names["summary"] = "Summary"
        return {"run": t, "files": files, "parents": names,
                "skills": {s.source_id: {"name": s.name, "category": s.category} for s in m.skills}}

    @app.delete("/api/runs/{run_id}")
    def delete_run(run_id: str):
        load(run_id)
        store.delete_run(run_id)
        return {"deleted": run_id}

    @app.post("/api/runs/{run_id}/rewrite")
    def rewrite(run_id: str):
        t, m, _ = load(run_id)
        pipeline.rewrite(t, m, llm(), settings, skill_store=skills)
        t.dropped_ids = []
        store.save_run(t)
        return t

    @app.patch("/api/runs/{run_id}/bullets/{source_id}")
    def bullet(run_id: str, source_id: str, body: BulletAction):
        t, m, _ = load(run_id)
        idx = next((i for i, b in enumerate(t.bullets) if b.source_id == source_id), None)
        if idx is None:
            raise HTTPException(404, "No such bullet in this run.")
        b = t.bullets[idx]
        if body.action == "accept":
            store.save_run(t)
            return b
        if body.action == "edit" and (not body.text or not body.text.strip()):
            raise HTTPException(400, "Edited text is empty.")
        text = b.original_text if body.action == "revert" else body.text.strip()
        proposal = editor.propose(run_id, [EditOperation(op="rewrite_bullet", source_id=source_id, text=text)])
        if not proposal["valid"]:
            raise HTTPException(400, {"message": "This edit breaks a validation rule.",
                                      "issues": proposal["issues"], "alternative": proposal.get("alternative")})
        tailored, _, _, _ = editor.apply(proposal["token"])
        return next(b for b in tailored.bullets if b.source_id == source_id)

    @app.post("/api/runs/{run_id}/export")
    def do_export(run_id: str):
        t, m, d = load(run_id)
        base = export_basename(m, t)
        for old in list(d.glob("*.docx")) + list(d.glob("*.pdf")):
            old.unlink()
        t.dropped_ids = []
        res = export(t, m, settings, d, basename=base)
        store.save_run(t)
        try:
            jobs.get(run_id)
            jobs.complete(t, status="exported")
        except ValueError:
            jobs.record(t)
        return {"run": t, "files": sorted(p.name for p in d.iterdir() if p.suffix in (".docx", ".pdf")),
                "pages": res.pages, "dropped": res.dropped}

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

    @app.get("/api/runs/{run_id}/edit-map")
    def edit_map(run_id: str):
        tailored, _, directory = load(run_id)
        pdfs = sorted(directory.glob("*.pdf"))
        if not pdfs:
            raise HTTPException(404, "Export a PDF before enabling inline editing.")
        return pdf_edit_map(pdfs[0], tailored)

    # ----- UI -----
    ui_dir = ROOT / "ui"
    if ui_dir.exists():
        app.mount("/ui", NoCacheStaticFiles(directory=ui_dir, html=True), name="ui")

        @app.get("/", include_in_schema=False)
        def root():
            return RedirectResponse("/ui/")

    return app


app = create_app()
