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

    def for_role(self, index: int, available: int) -> RoleBudget:
        """Budget for the index-th role (newest first), clamped to the bullets it has."""
        b = self.roles[index] if index < len(self.roles) else self.default_role
        hi = min(b.max, available)
        return RoleBudget(min(b.min, hi), hi)

    @classmethod
    def from_toml(cls, data: dict) -> "Budget":
        def rb(d: dict) -> RoleBudget:
            lo, hi = int(d["min"]), int(d["max"])
            if lo < 0 or hi < lo:
                raise ValueError(f"Bad role budget {d}: need 0 <= min <= max.")
            return RoleBudget(lo, hi)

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
    )
