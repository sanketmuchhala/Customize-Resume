"""Job requirement history used for demand scoring."""

from __future__ import annotations

from collections import Counter

from sqlalchemy import select

from tailor.db.database import Database, JobRecord
from tailor.db.skills import normalize_skill
from tailor.models import JobRequirements, TailoredResume


class JobStore:
    def __init__(self, database: Database):
        self.database = database

    def record(self, tailored: TailoredResume) -> None:
        with self.database.session() as session:
            record = session.scalar(select(JobRecord).where(JobRecord.run_id == tailored.run_id))
            if record is None:
                record = JobRecord(run_id=tailored.run_id, requirements=tailored.requirements.model_dump())
                session.add(record)
            record.company = tailored.company
            record.role_title = tailored.role_title
            record.requirements = tailored.requirements.model_dump()

    def record_requirements(self, run_id: str, requirements: JobRequirements) -> None:
        with self.database.session() as session:
            session.add(JobRecord(run_id=run_id, requirements=requirements.model_dump()))

    def demand(self) -> Counter[str]:
        counts: Counter[str] = Counter()
        with self.database.session() as session:
            for record in session.scalars(select(JobRecord)):
                requirements = JobRequirements.model_validate(record.requirements)
                for term in requirements.all_terms():
                    counts[normalize_skill(term)] += 1
        return counts
