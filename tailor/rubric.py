"""Loads config/rubric.yaml: the editable weights and thresholds for the quality score."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml


class RubricError(ValueError):
    pass


class Rubric:
    """The parsed rubric. Plain dict access, with a few checks so a typo fails loudly."""

    CATEGORIES = ("impact", "brevity", "growth", "ats")

    def __init__(self, data: dict[str, Any]):
        missing = [k for k in ("bands", "categories", "seniority", "impact", "brevity", "growth", "ats")
                   if k not in data]
        if missing:
            raise RubricError(f"rubric.yaml is missing: {', '.join(missing)}")
        if set(data["categories"]) != set(self.CATEGORIES):
            raise RubricError(f"rubric.yaml categories must be {', '.join(self.CATEGORIES)}")
        self.data = data

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def category_points(self, seniority: str) -> dict[str, float]:
        """Points per category for this seniority, rescaled so they add up to 100."""
        mult = self.data["seniority"].get(seniority) or self.data["seniority"]["mid"]
        raw = {c: float(self.data["categories"][c]["points"]) * float(mult.get(c, 1.0)) for c in self.CATEGORIES}
        total = sum(raw.values()) or 1.0
        return {c: v * 100.0 / total for c, v in raw.items()}

    def band(self, score: float) -> str:
        for name, low in sorted(self.data["bands"].items(), key=lambda kv: -kv[1]):
            if score >= low:
                return name
        return "Needs Work"


def load_rubric(path: Path) -> Rubric:
    return _load(str(path), Path(path).stat().st_mtime)


@lru_cache(maxsize=4)
def _load(path: str, _mtime: float) -> Rubric:  # mtime in the key: edits are picked up
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise RubricError(f"rubric.yaml is not valid YAML: {e}") from e
    return Rubric(data)
