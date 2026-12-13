"""SQLite database (data/tailor.db) for your skills and how often JDs ask for them.

The master resume stays the source of truth for bullets, roles and projects.
Skills live here: each one has a canonical name, aliases, a category, your
proficiency, where you used it, and evidence (source_ids of master items that
show it). A skill can go on a resume only when it is proven: it has evidence,
a proficiency you set, or it is on your master's skills lines.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import JSON, DateTime, Integer, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from tailor.models import MasterResume
from tailor.pipeline.placement import KnownSkill
from tailor.validate.lexicon import Lexicon

Proficiency = Literal["learning", "working", "strong"]
UsedIn = Literal["job", "project", "lab", "coursework", "cert"]
USED_IN: tuple[str, ...] = ("job", "project", "lab", "coursework", "cert")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def loose(text: str) -> str:
    """Comparison key: lowercase, with spaces, hyphens and slashes collapsed."""
    return re.sub(r"[\s\-/]+", " ", text.lower()).strip()


class Base(DeclarativeBase):
    pass


class SkillRow(Base):
    __tablename__ = "skills"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    canonical: Mapped[str] = mapped_column(String(120), index=True)
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    category: Mapped[str] = mapped_column(String(120), default="Skills")
    proficiency: Mapped[str | None] = mapped_column(String(20), nullable=True)
    used_in: Mapped[list] = mapped_column(JSON, default=list)
    evidence: Mapped[list] = mapped_column(JSON, default=list)
    first_used: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_used: Mapped[str | None] = mapped_column(String(20), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    # source_id of the master skill this row came from; set while it is on your skills lines.
    master_id: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class DemandRow(Base):
    """One JD asking for one term. Counted over time to weigh skills (Phase 6)."""

    __tablename__ = "jd_demand"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    term: Mapped[str] = mapped_column(String(120), index=True)  # loose() of the canonical name
    run_id: Mapped[str] = mapped_column(String(40), index=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class JobRow(Base):
    """One job you are applying to: its link, its run (tailored resume) and where it is in the queue."""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch: Mapped[str] = mapped_column(String(40), default="", index=True)
    url: Mapped[str] = mapped_column(String(2000), default="")
    source: Mapped[str] = mapped_column(String(40), default="paste")  # greenhouse, lever, page, paste, ...
    # queued, fetching, needs_paste, analyzing, ready, tailoring, done, error
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    stage: Mapped[str] = mapped_column(String(200), default="")  # progress text
    company: Mapped[str] = mapped_column(String(120), default="")
    title: Mapped[str] = mapped_column(String(120), default="")
    location: Mapped[str] = mapped_column(String(120), default="")
    jd_text: Mapped[str] = mapped_column(Text, default="")  # fetched or pasted; untrusted
    industry: Mapped[str] = mapped_column(String(40), default="")
    run_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    score: Mapped[float | None] = mapped_column(nullable=True)
    verdict: Mapped[str] = mapped_column(String(40), default="")
    flags: Mapped[list] = mapped_column(JSON, default=list)  # [{code, label, status}]
    error: Mapped[str] = mapped_column(Text, default="")
    tailor_after: Mapped[bool] = mapped_column(default=False)  # tailor and export once analyzed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class VersionRow(Base):
    """A saved state of a job's tailored resume: after analysis, rewrite, export, or your edits."""

    __tablename__ = "versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    run_id: Mapped[str] = mapped_column(String(40), index=True)
    label: Mapped[str] = mapped_column(String(120), default="")
    data: Mapped[dict] = mapped_column(JSON)  # TailoredResume as JSON
    files: Mapped[list] = mapped_column(JSON, default=list)  # exported file names at that point
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class HistoryRow(Base):
    """One step of a run's edit history on the export page, for undo and redo."""

    __tablename__ = "run_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(String(40), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    label: Mapped[str] = mapped_column(String(200), default="")
    data: Mapped[dict] = mapped_column(JSON)  # TailoredResume as JSON
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class HeadRow(Base):
    """Which history step a run is at now (steps after it can be redone)."""

    __tablename__ = "run_heads"

    run_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)


# ---------- API shapes ----------


_DATE_RE = re.compile(r"^\d{4}(-\d{2})?$")


class SkillIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    aliases: list[str] = []
    category: str = Field(default="Skills", min_length=1, max_length=120)
    proficiency: Proficiency | None = None
    used_in: list[UsedIn] = []
    evidence: list[str] = []
    first_used: str | None = None  # "2023" or "2023-04"
    last_used: str | None = None
    notes: str = Field(default="", max_length=2000)

    @field_validator("name", "category")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("must not be empty")
        return v

    @field_validator("aliases")
    @classmethod
    def _aliases(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for a in v:
            a = " ".join(a.split())
            if a and loose(a) not in {loose(x) for x in out}:
                out.append(a[:120])
        return out

    @field_validator("first_used", "last_used")
    @classmethod
    def _date(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        if not _DATE_RE.match(v):
            raise ValueError('use a year like "2023" or a month like "2023-04"')
        return v


class SkillOut(SkillIn):
    id: int
    canonical: str
    master_id: str | None = None
    status: Literal["proven", "skills_line", "unproven"]
    status_reason: str


def status_of(row: SkillRow, valid_ids: set[str]) -> tuple[str, str]:
    evidence = [e for e in row.evidence if e in valid_ids]
    if evidence:
        return "proven", f"Shown by {len(evidence)} item{'s' if len(evidence) != 1 else ''} on your resume."
    if row.proficiency:
        return "proven", f"You rated it {row.proficiency}."
    if row.master_id and row.master_id in valid_ids:
        return "skills_line", "Listed on your master skills lines; no bullet shows it yet."
    return "unproven", "No evidence and no proficiency, so it cannot go on a resume."


def to_out(row: SkillRow, valid_ids: set[str]) -> SkillOut:
    status, reason = status_of(row, valid_ids)
    return SkillOut(
        id=row.id, name=row.name, canonical=row.canonical, aliases=row.aliases or [],
        category=row.category, proficiency=row.proficiency, used_in=row.used_in or [],
        evidence=row.evidence or [], first_used=row.first_used, last_used=row.last_used,
        notes=row.notes or "", master_id=row.master_id, status=status, status_reason=reason,
    )


# ---------- evidence: what each source_id is ----------


@dataclass(frozen=True)
class EvidenceItem:
    source_id: str
    kind: str  # job, project, lab, coursework, cert, skills_line
    parent: str  # role, project, school or cert it belongs to
    text: str


def _is_lab(name: str, inline: bool) -> bool:
    return inline or bool(re.search(r"\blabs?\b|cyber range|home lab", name, re.IGNORECASE))


def evidence_items(master: MasterResume) -> dict[str, EvidenceItem]:
    """Every master item a skill can point to, keyed by source_id."""
    out: dict[str, EvidenceItem] = {}
    for r in master.roles:
        parent = f"{r.title}, {r.company}"
        out[r.source_id] = EvidenceItem(r.source_id, "job", parent, parent)
        for b in r.bullets:
            out[b.source_id] = EvidenceItem(b.source_id, "job", parent, b.text)
    for p in master.projects:
        kind = "lab" if _is_lab(p.name, p.inline) else "project"
        out[p.source_id] = EvidenceItem(p.source_id, kind, p.name, p.name)
        for b in p.bullets:
            out[b.source_id] = EvidenceItem(b.source_id, kind, p.name, b.text)
    for e in master.education:
        parent = f"{e.degree}, {e.institution}"
        out[e.source_id] = EvidenceItem(e.source_id, "coursework", parent, parent)
        for d in e.details:
            out[d.source_id] = EvidenceItem(d.source_id, "coursework", parent, d.text)
    for c in master.certifications:
        text = c.name + (f" ({c.issuer})" if c.issuer else "")
        out[c.source_id] = EvidenceItem(c.source_id, "cert", c.name, text)
    for s in master.skills:
        out[s.source_id] = EvidenceItem(s.source_id, "skills_line", s.category, s.name)
    return out


def used_in_from(evidence: list[str], items: dict[str, EvidenceItem]) -> list[str]:
    kinds = {items[e].kind for e in evidence if e in items}
    return [k for k in USED_IN if k in kinds]


# ---------- the database ----------


class DuplicateSkill(ValueError):
    pass


class SkillsDB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._Session: sessionmaker | None = None

    def session(self) -> Session:
        """Open the file on first use, so importing the app never creates data/tailor.db."""
        if self._Session is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            engine = create_engine(f"sqlite:///{self.path.as_posix()}", future=True)
            Base.metadata.create_all(engine)
            self._Session = sessionmaker(engine, expire_on_commit=False)
        return self._Session()

    # ----- reading -----
    def all(self) -> list[SkillRow]:
        with self.session() as s:
            return list(s.scalars(select(SkillRow).order_by(SkillRow.category, SkillRow.name)))

    def get(self, skill_id: int) -> SkillRow | None:
        with self.session() as s:
            return s.get(SkillRow, skill_id)

    def search(self, q: str = "", category: str = "") -> list[SkillRow]:
        key = loose(q)
        rows = self.all()
        if category:
            rows = [r for r in rows if r.category == category]
        if key:
            rows = [r for r in rows if key in loose(r.name) or key in loose(r.canonical)
                    or any(key in loose(a) for a in r.aliases or []) or key in loose(r.notes or "")]
        return rows

    def known(self, valid_ids: set[str]) -> list[KnownSkill]:
        """Every skill as plain data for the pipeline. valid_ids: evidence_items(master) keys."""
        demand, jds = self.demand(), self.jd_count()
        out = []
        for r in self.all():
            status, why = status_of(r, valid_ids)
            ev = tuple(e for e in r.evidence or [] if e in valid_ids)
            asked = max((demand.get(loose(n), 0) for n in [r.canonical, r.name, *(r.aliases or [])]), default=0)
            out.append(KnownSkill(
                id=r.id, name=r.name, category=r.category, canonical=r.canonical,
                aliases=tuple(r.aliases or []), proven=status == "proven",
                on_master=bool(r.master_id and r.master_id in valid_ids), why=why,
                evidence=len(ev), evidence_ids=ev, proficiency=r.proficiency, last_used=r.last_used,
                master_id=r.master_id if r.master_id in valid_ids else None,
                demand=asked / jds if jds else 0.0))
        return out

    def categories(self) -> list[str]:
        return sorted({r.category for r in self.all()})

    def find(self, term: str, lexicon: Lexicon | None = None) -> SkillRow | None:
        """The skill a term names, by canonical name, name or alias."""
        keys = {loose(term)}
        if lexicon is not None and (canon := lexicon.canonical(term)):
            keys.add(loose(canon))
        for r in self.all():
            names = {loose(r.name), loose(r.canonical)} | {loose(a) for a in r.aliases or []}
            if keys & names:
                return r
        return None

    # ----- writing -----
    def _check_unique(self, data: SkillIn, lexicon: Lexicon | None, skip_id: int | None = None) -> None:
        for term in [data.name] + data.aliases:
            hit = self.find(term, lexicon)
            if hit is not None and hit.id != skip_id:
                raise DuplicateSkill(f'"{term}" is already recorded as {hit.name}.')

    def create(self, data: SkillIn, lexicon: Lexicon | None = None, *, master_id: str | None = None) -> SkillRow:
        self._check_unique(data, lexicon)
        canon = (lexicon.canonical(data.name) if lexicon else None) or data.name
        row = SkillRow(name=data.name, canonical=canon, aliases=data.aliases, category=data.category,
                       proficiency=data.proficiency, used_in=list(data.used_in), evidence=list(data.evidence),
                       first_used=data.first_used, last_used=data.last_used, notes=data.notes,
                       master_id=master_id)
        with self.session() as s:
            s.add(row)
            s.commit()
            s.refresh(row)
        return row

    def update(self, skill_id: int, data: SkillIn, lexicon: Lexicon | None = None) -> SkillRow:
        self._check_unique(data, lexicon, skip_id=skill_id)
        with self.session() as s:
            row = s.get(SkillRow, skill_id)
            if row is None:
                raise KeyError(skill_id)
            row.name, row.aliases, row.category = data.name, data.aliases, data.category
            row.canonical = (lexicon.canonical(data.name) if lexicon else None) or data.name
            row.proficiency, row.used_in, row.evidence = data.proficiency, list(data.used_in), list(data.evidence)
            row.first_used, row.last_used, row.notes = data.first_used, data.last_used, data.notes
            s.commit()
            s.refresh(row)
            return row

    def delete(self, skill_id: int) -> bool:
        with self.session() as s:
            row = s.get(SkillRow, skill_id)
            if row is None:
                return False
            s.delete(row)
            s.commit()
            return True

    # ----- master sync -----
    def seed_from_master(self, master: MasterResume, lexicon: Lexicon | None = None) -> int:
        """Add every master skill not in the database yet; refresh links for those that are.

        Returns how many rows were added. Your own edits (proficiency, notes, extra
        evidence, aliases) are never overwritten; master evidence is merged in.
        """
        items = evidence_items(master)
        added = 0
        with self.session() as s:
            rows = list(s.scalars(select(SkillRow)))
            by_master = {r.master_id: r for r in rows if r.master_id}
            master_ids = {sk.source_id for sk in master.skills}
            for sk in master.skills:
                row = by_master.get(sk.source_id)
                if row is None:  # maybe added by hand earlier under the same name
                    # Only rows not already tied to another master skill: a master can list
                    # "Splunk" on its own and inside "SIEM (Splunk, Wazuh)".
                    free = [r for r in rows if not r.master_id or r.master_id not in master_ids]
                    row = next((r for r in free if loose(sk.name) in {loose(r.name), loose(r.canonical)}), None)
                    if row is not None:
                        row.master_id = sk.source_id
                if row is None:
                    canon = (lexicon.canonical(sk.name) if lexicon else None) or sk.name
                    row = SkillRow(name=sk.name, canonical=canon, aliases=list(sk.aliases), category=sk.category,
                                   evidence=[], used_in=[], notes="", master_id=sk.source_id)
                    s.add(row)
                    rows.append(row)
                    added += 1
                merged = list(dict.fromkeys((row.evidence or []) + [e for e in sk.evidence if e in items]))
                row.evidence = merged
                row.used_in = list(dict.fromkeys((row.used_in or []) + used_in_from(merged, items)))
            s.commit()
        return added

    # ----- JD demand -----
    def record_demand(self, run_id: str, terms: list[str], lexicon: Lexicon | None = None) -> None:
        keys = []
        for t in terms:
            canon = (lexicon.canonical(t) if lexicon else None) or t
            keys.append(loose(canon))
        with self.session() as s:
            s.query(DemandRow).filter(DemandRow.run_id == run_id).delete()
            for k in dict.fromkeys(keys):
                s.add(DemandRow(term=k, run_id=run_id))
            s.commit()

    def forget_run(self, run_id: str) -> None:
        with self.session() as s:
            s.query(DemandRow).filter(DemandRow.run_id == run_id).delete()
            s.commit()

    def demand(self) -> dict[str, int]:
        """How many JDs asked for each term."""
        out: dict[str, int] = {}
        with self.session() as s:
            for row in s.scalars(select(DemandRow)):
                out[row.term] = out.get(row.term, 0) + 1
        return out

    def jd_count(self) -> int:
        with self.session() as s:
            return len({r for r in s.scalars(select(DemandRow.run_id))})
