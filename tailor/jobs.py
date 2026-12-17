"""Jobs: links or pasted postings, processed in the background one at a time.

Each job goes queued -> fetching -> analyzing -> ready, and when you ask for it
-> tailoring -> done. A link that cannot be read stops at needs_paste until
you paste the posting. Anything that fails stops at error with a plain reason.

Each job keeps its run (the tailored resume on disk under data/runs/) and a
version row in the database after every step, so its history survives.
One worker thread runs the steps in order: the free models are slow and
LibreOffice should not run twice at once.
"""

from __future__ import annotations

import io
import queue
import re
import threading
import traceback
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Literal

from sqlalchemy import select

from tailor.db import JobRow, SkillsDB, VersionRow
from tailor.fetch import Fetched
from tailor.models import TailoredResume

ACTIVE = ("queued", "fetching", "analyzing", "tailoring")
Action = Literal["analyze", "tailor"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def job_out(row: JobRow) -> dict:
    return {
        "id": row.id, "batch": row.batch, "url": row.url, "source": row.source, "status": row.status,
        "stage": row.stage, "company": row.company, "title": row.title, "location": row.location,
        "run_id": row.run_id, "score": row.score, "verdict": row.verdict, "flags": row.flags or [],
        "error": row.error, "has_text": bool(row.jd_text), "tailor_after": row.tailor_after,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


class JobsDB:
    """Job and version rows, in the same SQLite file as the Skills database."""

    def __init__(self, db: SkillsDB):
        self.db = db

    def create(self, *, url: str = "", jd_text: str = "", company: str = "", title: str = "",
               industry: str = "", batch: str = "", source: str = "", status: str = "queued",
               tailor_after: bool = False, run_id: str | None = None) -> JobRow:
        row = JobRow(url=url.strip()[:2000], jd_text=jd_text, company=company.strip()[:120],
                     title=title.strip()[:120], industry=industry.strip()[:40], batch=batch,
                     source=source or ("link" if url else "paste"), status=status, run_id=run_id,
                     tailor_after=tailor_after, stage="Waiting" if status == "queued" else "", flags=[])
        with self.db.session() as s:
            s.add(row)
            s.commit()
            s.refresh(row)
        return row

    def get(self, job_id: int) -> JobRow | None:
        with self.db.session() as s:
            return s.get(JobRow, job_id)

    def all(self) -> list[JobRow]:
        with self.db.session() as s:
            return list(s.scalars(select(JobRow).order_by(JobRow.created_at.desc(), JobRow.id.desc())))

    def for_run(self, run_id: str) -> JobRow | None:
        with self.db.session() as s:
            return s.scalars(select(JobRow).where(JobRow.run_id == run_id)).first()

    def update(self, job_id: int, **fields) -> JobRow | None:
        with self.db.session() as s:
            row = s.get(JobRow, job_id)
            if row is None:
                return None
            for k, v in fields.items():
                setattr(row, k, v)
            row.updated_at = _now()
            s.commit()
            s.refresh(row)
            return row

    def delete(self, job_id: int) -> bool:
        with self.db.session() as s:
            row = s.get(JobRow, job_id)
            if row is None:
                return False
            s.query(VersionRow).filter(VersionRow.job_id == job_id).delete()
            s.delete(row)
            s.commit()
            return True

    def record(self, job_id: int, t: TailoredResume, label: str, files: list[str] | None = None) -> None:
        """Save the run's current state as a version and copy its score to the job."""
        m = t.match
        flags = [{"code": f.code, "label": f.label, "status": f.status} for f in (m.flags if m else [])]
        with self.db.session() as s:
            s.add(VersionRow(job_id=job_id, run_id=t.run_id, label=label[:120],
                             data=t.model_dump(mode="json"), files=files or []))
            row = s.get(JobRow, job_id)
            if row is not None:
                row.run_id = t.run_id
                row.score = m.score if m else t.fit.score
                row.verdict = m.verdict if m else ""
                row.flags = flags
                row.company = row.company or t.company
                row.title = row.title or t.role_title
                row.updated_at = _now()
            s.commit()

    def set_files(self, version_id: int, files: list[str]) -> None:
        with self.db.session() as s:
            row = s.get(VersionRow, version_id)
            if row is not None:
                row.files = files
                s.commit()

    def versions(self, job_id: int) -> list[VersionRow]:
        with self.db.session() as s:
            return list(s.scalars(select(VersionRow).where(VersionRow.job_id == job_id)
                                  .order_by(VersionRow.created_at, VersionRow.id)))

    def reset_interrupted(self) -> int:
        """Jobs left mid-step when the app stopped go back to the queue (or to ready)."""
        n = 0
        with self.db.session() as s:
            for row in s.scalars(select(JobRow).where(JobRow.status.in_(ACTIVE))):
                if row.status == "tailoring":
                    row.status, row.stage, row.tailor_after = "queued", "Waiting to tailor", True
                else:
                    row.status, row.stage = "queued", "Waiting"
                n += 1
            s.commit()
        return n


class JobQueue:
    """One background worker that runs job steps in order."""

    def __init__(self, process: Callable[[int, Action], None]):
        self.process = process
        self.q: queue.Queue[tuple[int, Action]] = queue.Queue()
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()
        self.waiting: set[tuple[int, Action]] = set()

    def submit(self, job_id: int, action: Action = "analyze") -> None:
        """Queue a step; a job already waiting for the same step is not queued twice."""
        with self.lock:
            if (job_id, action) in self.waiting:
                return
            self.waiting.add((job_id, action))
        self.q.put((job_id, action))

    def _take(self, item: tuple[int, Action]) -> None:
        with self.lock:
            self.waiting.discard(item)

    def start(self) -> None:
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._loop, name="job-worker", daemon=True)
                self.thread.start()

    def _loop(self) -> None:
        while True:
            job_id, action = self.q.get()
            self._take((job_id, action))
            try:
                self.process(job_id, action)
            finally:
                self.q.task_done()

    def drain(self) -> None:
        """Run everything queued now, in this thread (tests, and the CLI)."""
        while True:
            try:
                job_id, action = self.q.get_nowait()
            except queue.Empty:
                return
            self._take((job_id, action))
            try:
                self.process(job_id, action)
            finally:
                self.q.task_done()


@dataclass
class Steps:
    """What a job step needs. The API builds one; tests pass fakes."""

    jobs: JobsDB
    fetch: Callable[[str], Fetched]
    analyze: Callable[[JobRow], TailoredResume]  # extract, place, score; saves the run
    tailor: Callable[[str], tuple[TailoredResume, list[str]]]  # rewrite and export a run; returns files
    submit: Callable[[int, Action], None]

    def run(self, job_id: int, action: Action) -> None:
        row = self.jobs.get(job_id)
        if row is None:
            return
        try:
            if action == "analyze":
                self._analyze(row)
            else:
                self._tailor(row)
        except Exception as e:  # noqa: BLE001 - one bad job must not stop the queue
            msg = str(e).strip() or type(e).__name__
            self.jobs.update(job_id, status="error", stage="", error=msg[:2000])
            traceback.print_exc()

    def _analyze(self, row: JobRow) -> None:
        if not row.jd_text:
            self.jobs.update(row.id, status="fetching", stage="Reading the posting", error="")
            got = self.fetch(row.url)
            fields = {"source": got.source or row.source, "location": got.location[:120],
                      "company": row.company or got.company, "title": row.title or got.title}
            if got.status != "ok":
                self.jobs.update(row.id, status="needs_paste", stage="", error=got.reason, **fields)
                return
            row = self.jobs.update(row.id, jd_text=got.text, **fields)
        self.jobs.update(row.id, status="analyzing", stage="Pulling out requirements and scoring", error="")
        t = self.analyze(row)
        self.jobs.record(row.id, t, "Analyzed")
        if row.tailor_after:
            self.jobs.update(row.id, status="queued", stage="Waiting to tailor")
            self.submit(row.id, "tailor")
        else:
            self.jobs.update(row.id, status="ready", stage="")

    def _tailor(self, row: JobRow) -> None:
        if not row.run_id:
            self.jobs.update(row.id, tailor_after=True)
            self._analyze(self.jobs.get(row.id))
            return
        self.jobs.update(row.id, status="tailoring", stage="Rewriting bullets and exporting", error="")
        t, files = self.tailor(row.run_id)
        self.jobs.record(row.id, t, "Tailored and exported", files)
        self.jobs.update(row.id, status="done", stage="", tailor_after=False)


def new_batch() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]


def split_urls(text: str) -> tuple[list[str], list[str]]:
    """Links, one per line (spaces and commas also split). Returns (links, lines that are not links)."""
    urls, bad = [], []
    for part in re.split(r"[\s,]+", text or ""):
        part = part.strip().strip("<>\"'")
        if not part:
            continue
        if re.match(r"https?://", part, re.IGNORECASE):
            if part not in urls:
                urls.append(part)
        else:
            bad.append(part)
    return urls, bad


def _safe(text: str, n: int = 40) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")[:n]


def zip_name(name: str, company: str, title: str, ext: str) -> str:
    """File name inside the download, like Acme_Pay_Security_Analyst_Alex_Rivera_Resume.pdf."""
    parts = [p for p in (_safe(company), _safe(title), _safe(name, 60)) if p]
    return "_".join(parts + ["Resume"]) + f".{ext}"


def build_zip(entries: list[tuple[str, bytes]]) -> bytes:
    """Zip (name, bytes) pairs, making names unique."""
    buf = io.BytesIO()
    seen: dict[str, int] = {}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            n = seen.get(name.lower(), 0)
            seen[name.lower()] = n + 1
            if n:
                stem, _, ext = name.rpartition(".")
                name = f"{stem}_{n + 1}.{ext}"
            z.writestr(name, data)
    return buf.getvalue()
