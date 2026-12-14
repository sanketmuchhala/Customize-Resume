"""Durable local worker for URL ingestion and batch tailoring."""

from __future__ import annotations

import logging
import threading
import uuid

from tailor.config import Settings
from tailor.db.jobs import JobStore
from tailor.db.skills import SkillStore
from tailor.jobs.fetch import NeedsPaste, fetch_posting
from tailor.pipeline import run as pipeline
from tailor.store import Store

log = logging.getLogger("tailor.jobs")


class JobWorker:
    def __init__(self, settings: Settings, store: Store, skills: SkillStore, jobs: JobStore,
                 llm_factory, fetcher=fetch_posting):
        self.settings = settings
        self.store = store
        self.skills = skills
        self.jobs = jobs
        self.llm_factory = llm_factory
        self.fetcher = fetcher
        self.owner = f"worker-{uuid.uuid4().hex[:8]}"
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def process_one(self) -> bool:
        job = self.jobs.claim(self.owner)
        if job is None:
            return False
        try:
            if job.url and not job.raw_jd:
                posting = self.fetcher(job.url)
                self.jobs.update_fetch(
                    job.run_id, jd=posting.text, company=posting.company, role_title=posting.title,
                    location=posting.location, platform=posting.platform)
                job = self.jobs.get(job.run_id)
            if not job.raw_jd:
                raise NeedsPaste("Paste the job description before tailoring.")
            master = self.store.load_master()
            industry = job.requirements.get("industry", "") if isinstance(job.requirements, dict) else ""
            tailored = pipeline.analyze(
                master, job.raw_jd, self.llm_factory(self.settings), self.settings,
                company=job.company, role_title=job.role_title, industry=industry, skill_store=self.skills,
                run_id=job.run_id)
            self.store.save_run(tailored, master, job.raw_jd)
            pipeline.rewrite(tailored, master, self.llm_factory(self.settings), self.settings,
                             skill_store=self.skills)
            self.store.save_run(tailored)
            self.jobs.complete(tailored)
            return True
        except NeedsPaste as e:
            self.jobs.needs_paste(job.run_id, str(e))
        except Exception as e:
            log.exception("Job %s failed", job.run_id)
            self.jobs.fail(job.run_id, str(e))
        return True

    def drain(self, limit: int = 100) -> int:
        completed = 0
        while completed < limit and self.process_one():
            completed += 1
        return completed

    def notify(self) -> None:
        self._wake.set()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="resume-tailor-jobs", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self.process_one():
                self._wake.wait(timeout=2.0)
                self._wake.clear()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)
