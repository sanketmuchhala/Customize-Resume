"""Evidence-backed Skills database operations."""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import or_, select

from tailor.db.database import Database, SkillAliasRecord, SkillEvidenceRecord, SkillRecord
from tailor.models import MasterResume

Context = Literal["job", "project", "lab", "coursework", "cert"]
Proficiency = Literal["learning", "working", "strong"]


def normalize_skill(value: str) -> str:
    return re.sub(r"[\s\-_/]+", " ", value.casefold()).strip()


class EvidenceInput(BaseModel):
    source_id: str = Field(min_length=1, max_length=200)
    context: Context
    quote: str = Field(default="", max_length=1000)


class SkillInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    canonical_name: str = Field(default="", max_length=120)
    aliases: list[str] = Field(default_factory=list, max_length=30)
    category: str = Field(default="Skills", min_length=1, max_length=120)
    proficiency: Proficiency | None = None
    first_used: date | None = None
    last_used: date | None = None
    notes: str = Field(default="", max_length=4000)
    evidence: list[EvidenceInput] = Field(default_factory=list, max_length=100)

    @field_validator("name", "canonical_name", "category")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("aliases")
    @classmethod
    def clean_aliases(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(v.strip() for v in values if v.strip()))


class SkillView(SkillInput):
    id: int
    canonical_name: str
    eligible: bool


def master_sources(master: MasterResume) -> dict[str, dict[str, str]]:
    sources: dict[str, dict[str, str]] = {}
    if master.summary:
        sources[master.summary.source_id] = {"label": "Summary", "text": master.summary.text}
    for role in master.roles:
        sources[role.source_id] = {
            "label": f"{role.title}, {role.company}",
            "text": " ".join([role.title, role.company, role.dates or ""]),
        }
        for bullet in role.bullets:
            sources[bullet.source_id] = {"label": f"{role.title}: {bullet.text[:70]}", "text": bullet.text}
    for project in master.projects:
        sources[project.source_id] = {"label": project.name, "text": project.name}
        for bullet in project.bullets:
            sources[bullet.source_id] = {"label": f"{project.name}: {bullet.text[:70]}", "text": bullet.text}
    for education in master.education:
        sources[education.source_id] = {
            "label": education.institution,
            "text": " ".join([education.institution, education.degree, education.right_text or ""]),
        }
        for detail in education.details:
            sources[detail.source_id] = {"label": f"{education.institution}: coursework", "text": detail.text}
    for certification in master.certifications:
        sources[certification.source_id] = {
            "label": certification.name,
            "text": " ".join([certification.name, certification.issuer or "", certification.date or ""]),
        }
    for skill in master.skills:
        sources[skill.source_id] = {
            "label": f"Master skill: {skill.name}",
            "text": " ".join([skill.name, skill.category, *skill.aliases]),
        }
    return sources


def evidence_context(master: MasterResume, source_id: str) -> str:
    for project in master.projects:
        if source_id == project.source_id or source_id in {b.source_id for b in project.bullets}:
            return "lab" if project.inline or "lab" in project.name.casefold() else "project"
    for education in master.education:
        if source_id in {d.source_id for d in education.details}:
            return "coursework"
    if source_id in {c.source_id for c in master.certifications}:
        return "cert"
    return "job"


class SkillStore:
    def __init__(self, database: Database):
        self.database = database

    @staticmethod
    def _view(record: SkillRecord) -> SkillView:
        return SkillView(
            id=record.id,
            name=record.name,
            canonical_name=record.canonical_name,
            aliases=[alias.name for alias in record.aliases],
            category=record.category,
            proficiency=record.proficiency,
            first_used=record.first_used,
            last_used=record.last_used,
            notes=record.notes,
            evidence=[EvidenceInput(source_id=e.source_id, context=e.context, quote=e.quote)
                      for e in record.evidence],
            eligible=bool(record.evidence or record.proficiency),
        )

    def list(self, query: str = "", category: str = "") -> list[SkillView]:
        with self.database.session() as session:
            statement = select(SkillRecord).order_by(SkillRecord.category, SkillRecord.canonical_name)
            if category:
                statement = statement.where(SkillRecord.category == category)
            if query:
                pattern = f"%{query.strip()}%"
                statement = statement.where(or_(
                    SkillRecord.name.ilike(pattern),
                    SkillRecord.canonical_name.ilike(pattern),
                    SkillRecord.aliases.any(SkillAliasRecord.name.ilike(pattern)),
                ))
            return [self._view(record) for record in session.scalars(statement).unique()]

    def categories(self) -> list[str]:
        with self.database.session() as session:
            return list(session.scalars(select(SkillRecord.category).distinct().order_by(SkillRecord.category)))

    def get(self, skill_id: int) -> SkillView:
        with self.database.session() as session:
            record = self.database.skill(session, skill_id)
            if record is None:
                raise ValueError("Skill not found.")
            return self._view(record)

    def resolve(self, term: str) -> SkillView | None:
        normalized = normalize_skill(term)
        with self.database.session() as session:
            record = session.scalar(select(SkillRecord).where(SkillRecord.normalized_name == normalized))
            if record is None:
                alias = session.scalar(select(SkillAliasRecord).where(
                    SkillAliasRecord.normalized_name == normalized))
                record = alias.skill if alias else None
            return self._view(record) if record else None

    @staticmethod
    def _validate(data: SkillInput, master: MasterResume) -> None:
        known = master.all_ids()
        sources = master_sources(master)
        for evidence in data.evidence:
            if evidence.source_id not in known:
                raise ValueError(f'Evidence source "{evidence.source_id}" is not in the master resume.')
            if evidence.quote:
                source_text = re.sub(r"\s+", " ", sources[evidence.source_id]["text"]).casefold()
                quote = re.sub(r"\s+", " ", evidence.quote).strip().casefold()
                if quote not in source_text:
                    raise ValueError(f'Evidence quote for "{data.name}" is not present in {evidence.source_id}.')

    @staticmethod
    def _check_unique(session, data: SkillInput, exclude_id: int | None = None) -> None:
        names = [data.name, data.canonical_name or data.name, *data.aliases]
        normalized = {normalize_skill(name) for name in names}
        for record in session.scalars(select(SkillRecord)).unique():
            if record.id == exclude_id:
                continue
            existing = {record.normalized_name, *(a.normalized_name for a in record.aliases)}
            collision = normalized & existing
            if collision:
                raise ValueError(f'"{record.name}" already uses this canonical name or alias.')

    def _apply(self, record: SkillRecord, data: SkillInput) -> None:
        record.name = data.name
        record.canonical_name = data.canonical_name or data.name
        record.normalized_name = normalize_skill(record.canonical_name)
        record.category = data.category
        record.proficiency = data.proficiency
        record.first_used = data.first_used
        record.last_used = data.last_used
        record.notes = data.notes
        record.aliases = [SkillAliasRecord(name=name, normalized_name=normalize_skill(name))
                          for name in data.aliases if normalize_skill(name) != record.normalized_name]
        record.evidence = [SkillEvidenceRecord(**item.model_dump()) for item in data.evidence]

    def create(self, data: SkillInput, master: MasterResume) -> SkillView:
        self._validate(data, master)
        with self.database.session() as session:
            self._check_unique(session, data)
            record = SkillRecord()
            self._apply(record, data)
            session.add(record)
            session.flush()
            return self._view(record)

    def update(self, skill_id: int, data: SkillInput, master: MasterResume) -> SkillView:
        self._validate(data, master)
        with self.database.session() as session:
            record = self.database.skill(session, skill_id)
            if record is None:
                raise ValueError("Skill not found.")
            self._check_unique(session, data, exclude_id=skill_id)
            record.aliases.clear()
            record.evidence.clear()
            session.flush()
            self._apply(record, data)
            session.flush()
            return self._view(record)

    def delete(self, skill_id: int) -> None:
        with self.database.session() as session:
            record = self.database.skill(session, skill_id)
            if record is None:
                raise ValueError("Skill not found.")
            session.delete(record)

    def sync_master(self, master: MasterResume) -> None:
        for skill in master.skills:
            if self.resolve(skill.name):
                continue
            data = SkillInput(
                name=skill.name,
                canonical_name=skill.name,
                aliases=[alias for alias in skill.aliases if not self.resolve(alias)],
                category=skill.category,
                evidence=[EvidenceInput(source_id=source_id, context=evidence_context(master, source_id))
                          for source_id in skill.evidence],
            )
            self.create(data, master)
