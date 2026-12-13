"""Persistent tailored-resume versions and validated edit proposals."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select

from tailor.db.database import Database, EditProposalRecord, JobRecord, ResumeVersionRecord
from tailor.models import MasterResume, TailoredResume
from tailor.store import Store


class VersionStore:
    def __init__(self, database: Database):
        self.database = database

    def ensure_initial(self, store: Store, run_id: str) -> ResumeVersionRecord:
        with self.database.session() as session:
            job = session.scalar(select(JobRecord).where(JobRecord.run_id == run_id))
            existing = session.scalar(select(ResumeVersionRecord).where(
                ResumeVersionRecord.job_id == job.id, ResumeVersionRecord.version == 1))
            if existing:
                return existing
            tailored, master, _ = store.load_run(run_id)
            record = ResumeVersionRecord(
                job_id=job.id, version=1, name="Initial tailored resume",
                tailored=tailored.model_dump(mode="json"), master=master.model_dump(mode="json"), operations=[])
            session.add(record)
            session.flush()
            return record

    def list(self, run_id: str) -> list[ResumeVersionRecord]:
        with self.database.session() as session:
            job = session.scalar(select(JobRecord).where(JobRecord.run_id == run_id))
            return list(session.scalars(select(ResumeVersionRecord).where(
                ResumeVersionRecord.job_id == job.id).order_by(ResumeVersionRecord.version.desc())))

    def get(self, run_id: str, version: int) -> tuple[TailoredResume, MasterResume, ResumeVersionRecord]:
        with self.database.session() as session:
            job = session.scalar(select(JobRecord).where(JobRecord.run_id == run_id))
            record = session.scalar(select(ResumeVersionRecord).where(
                ResumeVersionRecord.job_id == job.id, ResumeVersionRecord.version == version))
            if record is None:
                raise ValueError("Version not found.")
            return (TailoredResume.model_validate(record.tailored), MasterResume.model_validate(record.master), record)

    def create(self, run_id: str, tailored: TailoredResume, master: MasterResume,
               operations: list[dict], name: str = "") -> ResumeVersionRecord:
        with self.database.session() as session:
            job = session.scalar(select(JobRecord).where(JobRecord.run_id == run_id))
            version = (session.scalar(select(func.max(ResumeVersionRecord.version)).where(
                ResumeVersionRecord.job_id == job.id)) or 0) + 1
            record = ResumeVersionRecord(
                job_id=job.id, version=version, name=name,
                tailored=tailored.model_dump(mode="json"), master=master.model_dump(mode="json"),
                operations=operations)
            session.add(record)
            job.current_version = version
            session.flush()
            return record

    def set_current(self, run_id: str, version: int) -> None:
        with self.database.session() as session:
            job = session.scalar(select(JobRecord).where(JobRecord.run_id == run_id))
            job.current_version = version

    def create_proposal(self, run_id: str, operations: list[dict], candidate: TailoredResume,
                        master: MasterResume, directory: str, valid: bool, issues: list[dict]) -> EditProposalRecord:
        with self.database.session() as session:
            job = session.scalar(select(JobRecord).where(JobRecord.run_id == run_id))
            record = EditProposalRecord(
                token=uuid.uuid4().hex, job_id=job.id, operations=operations,
                candidate=candidate.model_dump(mode="json"), master=master.model_dump(mode="json"),
                directory=directory, valid=valid, issues=issues)
            session.add(record)
            session.flush()
            return record

    def proposal(self, token: str) -> EditProposalRecord:
        with self.database.session() as session:
            record = session.get(EditProposalRecord, token)
            if record is None:
                raise ValueError("Proposal not found.")
            return record
