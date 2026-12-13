"""Persistent jobs, demand history, and a lease-based batch queue."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import uuid

from sqlalchemy import select

from tailor.db.database import Database, JobQueueRecord, JobRecord
from tailor.db.skills import normalize_skill
from tailor.models import JobRequirements, TailoredResume


def _run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


class JobStore:
    def __init__(self, database: Database):
        self.database = database

    def create(self, *, jd: str = "", url: str = "", company: str = "", role_title: str = "",
               industry: str = "") -> JobRecord:
        with self.database.session() as session:
            record = JobRecord(
                run_id=_run_id(), company=company, role_title=role_title, url=url, raw_jd=jd,
                requirements={"industry": industry} if industry else {}, status="queued", progress=0,
            )
            session.add(record)
            session.flush()
            session.add(JobQueueRecord(job_id=record.id))
            return record

    def get(self, run_id: str) -> JobRecord:
        with self.database.session() as session:
            record = session.scalar(select(JobRecord).where(JobRecord.run_id == run_id))
            if record is None:
                raise ValueError("Job not found.")
            return record

    def list(self, *, status: str = "", minimum_score: float = 0, sort: str = "score") -> list[JobRecord]:
        with self.database.session() as session:
            records = list(session.scalars(select(JobRecord)).unique())
        if status:
            records = [record for record in records if record.status == status]
        records = [record for record in records if record.score is not None and record.score >= minimum_score
                   or record.score is None and minimum_score <= 0]
        keys = {
            "score": lambda r: -(r.score if r.score is not None else -1),
            "company": lambda r: (r.company.casefold(), r.role_title.casefold()),
            "newest": lambda r: r.created_at,
        }
        records.sort(key=keys.get(sort, keys["score"]), reverse=sort == "newest")
        return records

    def record(self, tailored: TailoredResume) -> None:
        with self.database.session() as session:
            record = session.scalar(select(JobRecord).where(JobRecord.run_id == tailored.run_id))
            if record is None:
                record = JobRecord(run_id=tailored.run_id, requirements=tailored.requirements.model_dump())
                session.add(record)
            record.company = tailored.company
            record.role_title = tailored.role_title
            record.requirements = tailored.requirements.model_dump()
            record.score = tailored.fit.score
            record.flags = [flag.model_dump() for flag in tailored.fit.breakdown.flags] if tailored.fit.breakdown else []

    def record_requirements(self, run_id: str, requirements: JobRequirements) -> None:
        with self.database.session() as session:
            session.add(JobRecord(run_id=run_id, requirements=requirements.model_dump()))

    def demand(self) -> Counter[str]:
        counts: Counter[str] = Counter()
        with self.database.session() as session:
            for record in session.scalars(select(JobRecord)):
                try:
                    requirements = JobRequirements.model_validate(record.requirements)
                except ValueError:
                    continue
                for term in requirements.all_terms():
                    counts[normalize_skill(term)] += 1
        return counts

    def claim(self, owner: str, lease_seconds: int = 300) -> JobRecord | None:
        with self.database.session() as session:
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            queued = session.scalar(select(JobQueueRecord).where(JobQueueRecord.status == "queued")
                                    .order_by(JobQueueRecord.id))
            if queued is None:
                queued = session.scalar(select(JobQueueRecord).where(
                    JobQueueRecord.status == "running", JobQueueRecord.lease_expires < now)
                    .order_by(JobQueueRecord.id))
            if queued is None:
                return None
            queued.status = "running"
            queued.owner = owner
            queued.attempts += 1
            queued.lease_expires = now + timedelta(seconds=lease_seconds)
            queued.job.status = "running"
            session.flush()
            job = queued.job
            job.queue = queued
            return job

    def update_fetch(self, run_id: str, *, jd: str, company: str, role_title: str,
                     location: str, platform: str) -> None:
        with self.database.session() as session:
            record = session.scalar(select(JobRecord).where(JobRecord.run_id == run_id))
            record.raw_jd = jd
            record.company = company or record.company
            record.role_title = role_title or record.role_title
            record.location = location
            record.platform = platform
            record.status = "fetched"
            record.progress = 25

    def paste(self, run_id: str, jd: str) -> None:
        with self.database.session() as session:
            record = session.scalar(select(JobRecord).where(JobRecord.run_id == run_id))
            queue = session.scalar(select(JobQueueRecord).where(JobQueueRecord.job_id == record.id))
            record.raw_jd = jd
            record.status = "queued"
            record.progress = 0
            record.error = ""
            queue.status = "queued"
            queue.last_error = ""
            queue.lease_expires = None

    def complete(self, tailored: TailoredResume, status: str = "tailored") -> None:
        with self.database.session() as session:
            record = session.scalar(select(JobRecord).where(JobRecord.run_id == tailored.run_id))
            queue = session.scalar(select(JobQueueRecord).where(JobQueueRecord.job_id == record.id))
            if queue is None:
                queue = JobQueueRecord(job_id=record.id, status="done")
                session.add(queue)
            record.company = tailored.company
            record.role_title = tailored.role_title
            record.requirements = tailored.requirements.model_dump()
            record.score = tailored.fit.score
            record.flags = [flag.model_dump() for flag in tailored.fit.breakdown.flags] if tailored.fit.breakdown else []
            record.status = status
            record.progress = 100 if status == "exported" else 75
            record.error = ""
            queue.status = "done"
            queue.last_error = ""

    def status(self, run_id: str, status: str) -> None:
        with self.database.session() as session:
            record = session.scalar(select(JobRecord).where(JobRecord.run_id == run_id))
            record.status = status

    def needs_paste(self, run_id: str, reason: str) -> None:
        with self.database.session() as session:
            record = session.scalar(select(JobRecord).where(JobRecord.run_id == run_id))
            queue = session.scalar(select(JobQueueRecord).where(JobQueueRecord.job_id == record.id))
            record.status = "needs_paste"
            record.error = reason
            queue.status = "done"
            queue.last_error = reason

    def fail(self, run_id: str, reason: str) -> None:
        with self.database.session() as session:
            record = session.scalar(select(JobRecord).where(JobRecord.run_id == run_id))
            queue = session.scalar(select(JobQueueRecord).where(JobQueueRecord.job_id == record.id))
            record.status = "error"
            record.error = reason
            queue.status = "error"
            queue.last_error = reason

    def requeue(self, run_id: str) -> None:
        self.paste(run_id, self.get(run_id).raw_jd)

    def delete(self, run_id: str) -> None:
        with self.database.session() as session:
            record = session.scalar(select(JobRecord).where(JobRecord.run_id == run_id))
            if record is not None:
                session.delete(record)
