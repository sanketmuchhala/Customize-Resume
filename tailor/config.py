"""Loads config/settings.toml and .env. Paths in settings are relative to the repo root."""

from __future__ import annotations

import os
import shutil
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

from tailor import ROOT
from tailor.validate.lexicon import Lexicon
from tailor.validate.lint import LintRules


@dataclass(frozen=True)
class RoleBudget:
    min: int
    max: int
    # Optional match (case-insensitive substrings of the role's title and company).
    # A rule with either set applies to matching roles wherever they are in the
    # list; rules with neither apply by position, newest role first.
    title: str = ""
    company: str = ""

    @property
    def named(self) -> bool:
        return bool(self.title or self.company)

    def matches(self, title: str, company: str) -> bool:
        return (self.named and self.title.lower() in (title or "").lower()
                and self.company.lower() in (company or "").lower())


@dataclass(frozen=True)
class Budget:
    """Page length and bullets-per-role rules from [budget] in settings.toml."""

    max_pages: int = 2
    min_pages: float = 1.5
    roles: tuple[RoleBudget, ...] = ()
    default_role: RoleBudget = RoleBudget(2, 4)
    fill_relevance: float = 0.5
    # Proven skills the JD does not ask for, added to skills lines only when the
    # page is under min_pages without them. At most this many.
    fill_skills: int = 6

    def for_role(self, index: int, available: int,
                 title: str = "", company: str = "") -> RoleBudget:
        """Budget for a role, clamped to the bullets it has.

        The first rule naming this role's title or company wins; otherwise the
        index-th rule without a name (roles newest first); otherwise default_role.
        """
        b = next((r for r in self.roles if r.matches(title, company)), None)
        if b is None:
            by_pos = [r for r in self.roles if not r.named]
            b = by_pos[index] if index < len(by_pos) else self.default_role
        hi = min(b.max, available)
        return RoleBudget(min(b.min, hi), hi)

    @classmethod
    def from_toml(cls, data: dict) -> "Budget":
        def rb(d: dict) -> RoleBudget:
            lo, hi = int(d["min"]), int(d["max"])
            if lo < 0 or hi < lo:
                raise ValueError(f"Bad role budget {d}: need 0 <= min <= max.")
            return RoleBudget(lo, hi, str(d.get("title", "")), str(d.get("company", "")))

        b = cls(
            max_pages=int(data.get("max_pages", 2)),
            min_pages=float(data.get("min_pages", 1.5)),
            roles=tuple(rb(r) for r in data.get("roles", [])),
            default_role=rb(data.get("default_role", {"min": 2, "max": 4})),
            fill_relevance=float(data.get("fill_relevance", 0.5)),
            fill_skills=int(data.get("fill_skills", 6)),
        )
        if not 0 < b.min_pages <= b.max_pages:
            raise ValueError("budget.min_pages must be above 0 and at most max_pages.")
        return b


@dataclass(frozen=True)
class Scoring:
    """Job match scoring from [scoring] in settings.toml. See tailor/pipeline/score.py."""

    # Parts of the match score. Parts a JD gives no data for are left out and the
    # rest re-weighted, so a JD without a years requirement is not marked down.
    weights: tuple[tuple[str, float], ...] = (
        ("required", 0.50), ("preferred", 0.15), ("experience", 0.20), ("education", 0.15))
    shown_floor: float = 0.6  # a term your resume shows earns shown_floor + (1 - shown_floor) x strength
    preferred_factor: float = 0.6  # a preferred term counts this much of a required one in bullet relevance
    half_life_years: float = 6.0  # recency: a skill last used this long ago counts half
    recency_floor: float = 0.5
    undated: float = 0.85  # recency for evidence with no date (projects, labs)
    proficiency: tuple[tuple[str, float], ...] = (
        ("strong", 1.0), ("working", 0.9), ("learning", 0.65), ("", 0.9))
    evidence: tuple[tuple[str, float], ...] = (
        ("job", 1.0), ("project", 0.9), ("lab", 0.9), ("cert", 0.85), ("coursework", 0.75), ("skills_line", 0.7))
    demand_boost: float = 0.25  # ranking boost for terms many of your saved JDs ask for
    intern_weight: float = 0.5  # internship months count this much toward years of experience
    # Years asked are a guide, not a cutoff: this share of them counts as meeting it
    # (0.75: 3 of 4 years is full credit); below it, credit falls in proportion.
    years_grace: float = 0.75
    verdicts: tuple[tuple[str, float], ...] = (
        ("Strong match", 75), ("Good match", 60), ("Stretch", 45), ("Long shot", 0))

    def weight_of(self, part: str) -> float:
        return dict(self.weights).get(part, 0.0)

    @classmethod
    def from_toml(cls, data: dict) -> "Scoring":
        d = cls()

        def pairs(key: str, default: tuple) -> tuple:
            got = data.get(key)
            return tuple((str(k), float(v)) for k, v in got.items()) if isinstance(got, dict) else default

        s = cls(
            weights=pairs("weights", d.weights),
            shown_floor=float(data.get("shown_floor", d.shown_floor)),
            preferred_factor=float(data.get("preferred_factor", d.preferred_factor)),
            half_life_years=float(data.get("half_life_years", d.half_life_years)),
            recency_floor=float(data.get("recency_floor", d.recency_floor)),
            undated=float(data.get("undated", d.undated)),
            proficiency=pairs("proficiency", d.proficiency),
            evidence=pairs("evidence", d.evidence),
            demand_boost=float(data.get("demand_boost", d.demand_boost)),
            intern_weight=float(data.get("intern_weight", d.intern_weight)),
            years_grace=float(data.get("years_grace", d.years_grace)),
            verdicts=tuple(sorted(pairs("verdicts", d.verdicts), key=lambda kv: -kv[1])),
        )
        if any(w < 0 for _, w in s.weights) or not sum(w for _, w in s.weights):
            raise ValueError("scoring.weights must be zero or more, and not all zero.")
        if not 0 <= s.shown_floor <= 1:
            raise ValueError("scoring.shown_floor must be between 0 and 1.")
        if not 0 < s.years_grace <= 1:
            raise ValueError("scoring.years_grace must be above 0 and at most 1.")
        if s.half_life_years <= 0:
            raise ValueError("scoring.half_life_years must be above 0.")
        return s


@dataclass(frozen=True)
class Settings:
    master_docx: Path
    master_json: Path
    runs_dir: Path
    cache_dir: Path
    provider: str
    base_url: str
    model: str
    temperature: float
    seed: int | None
    timeout_seconds: float
    soffice_path: str
    export_title: str
    config_dir: Path
    budget: Budget = Budget()
    max_lines: int = 2
    min_last_line: float = 0.40
    db_path: Path | None = None
    scoring: Scoring = Scoring()

    @property
    def profile_path(self) -> Path:
        """Your work details (clearance, citizenship, work setup). Private: lives in data/."""
        return self.master_json.parent.parent / "profile.json"

    @property
    def db(self) -> Path:
        """SQLite file for skills, jobs and versions; next to master/ and runs/ by default."""
        return self.db_path or self.master_json.parent.parent / "tailor.db"

    @property
    def max_pages(self) -> int:
        return self.budget.max_pages

    @property
    def api_key(self) -> str | None:
        return os.environ.get("OPENROUTER_API_KEY") or None

    def lexicon(self) -> Lexicon:
        return _lexicon(str(self.config_dir / "tech_lexicon.txt"))

    def lint_rules(self) -> LintRules:
        return LintRules.load(self.config_dir / "lint.toml")

    def rubric(self):
        """The quality-score rubric (config/rubric.yaml)."""
        from tailor.rubric import load_rubric

        return load_rubric(self.config_dir / "rubric.yaml")

    def frameworks(self) -> dict[str, list[str]]:
        data = tomllib.loads((self.config_dir / "frameworks.toml").read_text(encoding="utf-8"))
        return data.get("industries", {})

    def soffice(self) -> str | None:
        return find_soffice(self.soffice_path)

    def line_fitter(self, master):
        """Line measurer for this master, or None when its fonts cannot be found."""
        from tailor.render.linefit import FontFileError, LineFitter

        try:
            f = LineFitter.from_master(master, min_last_line=self.min_last_line)
        except FontFileError:
            return None
        f.max_lines = self.max_lines
        return f


@lru_cache(maxsize=4)
def _lexicon(path: str) -> Lexicon:
    return Lexicon.load(Path(path))


def find_soffice(configured: str = "") -> str | None:
    """Path to LibreOffice's command-line program, or None if it is not installed."""
    if configured:
        return configured if Path(configured).exists() else None
    for name in ("soffice.com", "soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in (
        r"C:\Program Files\LibreOffice\program\soffice.com",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.com",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        "/usr/bin/soffice",
    ):
        if Path(candidate).exists():
            return candidate
    return None


def load_settings(root: Path = ROOT, config_dir: Path | None = None) -> Settings:
    load_dotenv(root / ".env")
    config_dir = config_dir or root / "config"
    data = tomllib.loads((config_dir / "settings.toml").read_text(encoding="utf-8"))
    paths, llm, render, export = data["paths"], data["llm"], data["render"], data["export"]
    budget = dict(data.get("budget", {}))
    if "max_pages" in render:  # older settings files kept it under [render]
        budget.setdefault("max_pages", render["max_pages"])
    return Settings(
        master_docx=root / paths["master_docx"],
        master_json=root / paths["master_json"],
        runs_dir=root / paths["runs_dir"],
        cache_dir=root / paths["cache_dir"],
        provider=llm.get("provider", "openrouter"),
        base_url=llm["base_url"],
        model=llm["model"],
        temperature=float(llm.get("temperature", 0)),
        seed=llm.get("seed"),
        timeout_seconds=float(llm.get("timeout_seconds", 90)),
        soffice_path=render.get("soffice_path", ""),
        export_title=export.get("title", "{name} Resume"),
        config_dir=config_dir,
        budget=Budget.from_toml(budget),
        db_path=root / paths["db"] if paths.get("db") else None,
        max_lines=int(data.get("lines", {}).get("max_lines", 2)),
        min_last_line=float(data.get("lines", {}).get("min_last_line", 0.40)),
        scoring=Scoring.from_toml(data.get("scoring", {})),
    )
