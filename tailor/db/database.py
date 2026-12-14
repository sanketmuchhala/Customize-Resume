"""SQLite persistence for skills and later v2 job data."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Integer, String, Text, create_engine, event, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker


class Base(DeclarativeBase):
    pass


class SkillRecord(Base):
    __tablename__ = "skills"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    canonical_name: Mapped[str] = mapped_column(String(120))
    normalized_name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    category: Mapped[str] = mapped_column(String(120), default="Skills")
    proficiency: Mapped[str | None] = mapped_column(String(20), nullable=True)
    first_used: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_used: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    aliases: Mapped[list["SkillAliasRecord"]] = relationship(
        back_populates="skill", cascade="all, delete-orphan", lazy="selectin")
    evidence: Mapped[list["SkillEvidenceRecord"]] = relationship(
        back_populates="skill", cascade="all, delete-orphan", lazy="selectin")


class SkillAliasRecord(Base):
    __tablename__ = "skill_aliases"

    id: Mapped[int] = mapped_column(primary_key=True)
    skill_id: Mapped[int] = mapped_column(ForeignKey("skills.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    normalized_name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    skill: Mapped[SkillRecord] = relationship(back_populates="aliases")


class SkillEvidenceRecord(Base):
    __tablename__ = "skill_evidence"

    id: Mapped[int] = mapped_column(primary_key=True)
    skill_id: Mapped[int] = mapped_column(ForeignKey("skills.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[str] = mapped_column(String(200))
    context: Mapped[str] = mapped_column(String(20))
    quote: Mapped[str] = mapped_column(Text, default="")
    skill: Mapped[SkillRecord] = relationship(back_populates="evidence")


class JobRecord(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    company: Mapped[str] = mapped_column(String(120), default="")
    role_title: Mapped[str] = mapped_column(String(120), default="")
    requirements: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(30), default="fetched")
    url: Mapped[str] = mapped_column(String(2000), default="")
    raw_jd: Mapped[str] = mapped_column(Text, default="")
    location: Mapped[str] = mapped_column(String(100), default="")
    platform: Mapped[str] = mapped_column(String(40), default="paste")
    score: Mapped[float | None] = mapped_column(nullable=True)
    flags: Mapped[list] = mapped_column(JSON, default=list)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    queue: Mapped["JobQueueRecord | None"] = relationship(back_populates="job", uselist=False,
                                                          cascade="all, delete-orphan", lazy="selectin")


class JobQueueRecord(Base):
    __tablename__ = "job_queue"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    owner: Mapped[str] = mapped_column(String(100), default="")
    lease_expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    job: Mapped[JobRecord] = relationship(back_populates="queue", lazy="selectin")


class ResumeVersionRecord(Base):
    __tablename__ = "resume_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(120), default="")
    tailored: Mapped[dict] = mapped_column(JSON)
    master: Mapped[dict] = mapped_column(JSON)
    operations: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class EditProposalRecord(Base):
    __tablename__ = "edit_proposals"

    token: Mapped[str] = mapped_column(String(40), primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    operations: Mapped[list] = mapped_column(JSON)
    candidate: Mapped[dict] = mapped_column(JSON)
    master: Mapped[dict] = mapped_column(JSON)
    directory: Mapped[str] = mapped_column(String(1000))
    valid: Mapped[bool] = mapped_column(default=False)
    issues: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class SchemaVersionRecord(Base):
    __tablename__ = "schema_version"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[int] = mapped_column(Integer)


SCHEMA_VERSION = 4


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(f"sqlite:///{self.path}", connect_args={"check_same_thread": False})
        event.listen(self.engine, "connect", self._foreign_keys)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        Base.metadata.create_all(self.engine)
        self._migrate_jobs()
        with self.session() as session:
            version = session.get(SchemaVersionRecord, 1)
            if version is None:
                session.add(SchemaVersionRecord(id=1, version=SCHEMA_VERSION))
            elif version.version < SCHEMA_VERSION:
                version.version = SCHEMA_VERSION

    def _migrate_jobs(self) -> None:
        expected = {
            "url": "VARCHAR(2000)", "raw_jd": "TEXT", "location": "VARCHAR(100)",
            "platform": "VARCHAR(40)", "score": "FLOAT", "flags": "JSON",
            "progress": "INTEGER", "error": "TEXT", "updated_at": "DATETIME",
            "current_version": "INTEGER",
        }
        with self.engine.begin() as connection:
            existing = {row[1] for row in connection.execute(text("PRAGMA table_info(jobs)"))}
            for name, kind in expected.items():
                if name not in existing:
                    connection.execute(text(f"ALTER TABLE jobs ADD COLUMN {name} {kind}"))
            defaults = {
                "url": "''", "raw_jd": "''", "location": "''", "platform": "'paste'",
                "flags": "'[]'", "progress": "0", "error": "''", "current_version": "1",
            }
            for name, value in defaults.items():
                connection.execute(text(f"UPDATE jobs SET {name} = {value} WHERE {name} IS NULL"))

    @staticmethod
    def _foreign_keys(dbapi_connection, _) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    @contextmanager
    def session(self):
        session: Session = self.sessions()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def skill(self, session: Session, skill_id: int) -> SkillRecord | None:
        return session.scalar(select(SkillRecord).where(SkillRecord.id == skill_id))
