"""Layer A's view of config/rubric.yaml.

The file is loaded and validated by tailor.ats_audit.load_rubric (one loader for
all three layers). This class only adds Layer A helpers: points per category for
a seniority, the band for a score, and a check that the Layer A keys it reads
exist, so a typo fails loudly instead of scoring with a silent default.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from tailor.ats_audit import load_rubric as _load_validated


class RubricError(ValueError):
    pass


CATEGORIES = ("impact", "brevity_style", "growth_competency", "ats_hygiene")
LABELS = {
    "impact": "Impact & Quantified Achievements",
    "brevity_style": "Brevity, Clarity & Style",
    "growth_competency": "Growth & Competency Signals",
    "ats_hygiene": "ATS Readability & Structure",
}


class Rubric:
    CATEGORIES = CATEGORIES

    def __init__(self, data: dict[str, Any]):
        a = data.get("layer_a") or {}
        missing = [k for k in ("bands", "category_weights", "ats_parse_failure_cap_pct", "seniority_profiles",
                               "deterministic_lists", "thresholds", "checks") if k not in a]
        if missing:
            raise RubricError(f"rubric.yaml layer_a is missing: {', '.join(missing)}")
        if set(a["category_weights"]) != set(CATEGORIES):
            raise RubricError(f"layer_a.category_weights must be {', '.join(CATEGORIES)}")
        if set(a["checks"]) != set(CATEGORIES):
            raise RubricError(f"layer_a.checks must have {', '.join(CATEGORIES)}")
        self.data = data
        self.a = a

    # -- plain access --
    @property
    def lists(self) -> dict[str, Any]:
        return self.a["deterministic_lists"]

    @property
    def thresholds(self) -> dict[str, Any]:
        return self.a["thresholds"]

    def checks(self, category: str) -> dict[str, Any]:
        return self.a["checks"][category]

    @property
    def critical_cap(self) -> float:
        return float(self.a["ats_parse_failure_cap_pct"]) / 100.0

    @property
    def layer_c(self) -> dict[str, Any]:
        return self.data["layer_c"]

    def profile(self, seniority: str) -> dict[str, Any]:
        p = self.a["seniority_profiles"]
        return p.get(seniority) or p["mid"]

    # -- derived --
    def base_points(self, category: str) -> float:
        return float(self.a["category_weights"][category])

    def category_points(self, seniority: str) -> dict[str, float]:
        """Points per category for this seniority, rescaled so they add up to 100."""
        mult = self.profile(seniority)["category_multipliers"]
        raw = {c: self.base_points(c) * float(mult.get(c, 1.0)) for c in CATEGORIES}
        total = sum(raw.values()) or 1.0
        return {c: v * 100.0 / total for c, v in raw.items()}

    def band(self, score: float) -> str:
        for name, low in sorted(self.a["bands"].items(), key=lambda kv: -kv[1]):
            if score >= low:
                return name.replace("_", " ").title()
        return "Needs Work"


def load_rubric(path: Path) -> Rubric:
    return _load(str(path), Path(path).stat().st_mtime)


@lru_cache(maxsize=4)
def _load(path: str, _mtime: float) -> Rubric:  # mtime in the key: edits are picked up
    try:
        return Rubric(_load_validated(Path(path)))
    except RubricError:
        raise
    except Exception as e:  # YAML syntax or Codex validation
        raise RubricError(f"rubric.yaml is not valid: {e}") from e
