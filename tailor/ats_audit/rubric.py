"""Load editable heuristics without changing any existing scoring pipeline."""

from __future__ import annotations

import math
import re
import unicodedata
from pathlib import Path


def _key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()


def load_rubric(path: Path | None = None) -> dict:
    """Read a complete rubric; malformed configuration is a caller error.

    Default lookup is checkout-relative, never relative to the process cwd.
    Packaged callers can supply an explicit path to their deployed config.
    """
    import yaml

    rubric_path = Path(path) if path is not None else Path(__file__).resolve().parents[2] / "config/rubric.yaml"
    with rubric_path.open(encoding="utf-8") as stream:
        rubric = yaml.safe_load(stream)
    if not isinstance(rubric, dict) or rubric.get("schema_version") != 1:
        raise ValueError("Expected rubric mapping with schema_version: 1")
    try:
        _weights(rubric["layer_a"]["category_weights"], "Layer A")
        for name, weights in rubric["layer_b"]["presets"].items():
            _weights(weights, f"Layer B {name}")
        aliases = rubric["layer_b"]["skill_aliases"]
        if not isinstance(aliases, dict) or not aliases:
            raise ValueError("skill_aliases must be a nonempty mapping")
        normalized = {}
        for alias, canonical in aliases.items():
            if (not isinstance(alias, str) or not isinstance(canonical, str)
                    or not alias.strip() or not canonical.strip()):
                raise ValueError("Skill aliases and canonical names must be nonempty strings")
            key = _key(alias)
            if key in normalized and normalized[key] != canonical:
                raise ValueError(f"Conflicting normalized skill alias: {alias}")
            normalized[key] = canonical
        for canonical in aliases.values():
            if normalized.get(_key(canonical), canonical) != canonical:
                raise ValueError(f"Canonical skill maps to another canonical skill: {canonical}")
        audit = rubric["layer_c"]
        for key in ("max_file_size_mb", "header_footer_region_pt", "column_min_gutter_pt", "column_min_parallel_rows"):
            number = audit[key]
            if (isinstance(number, bool) or not isinstance(number, (float, int))
                    or not math.isfinite(number) or number <= 0):
                raise ValueError(f"layer_c.{key} must be a positive finite number")
        headings = audit["standard_section_headings"]
        if not isinstance(headings, dict) or not headings:
            raise ValueError("standard_section_headings must be a nonempty mapping")
        for canonical, names in headings.items():
            if not isinstance(canonical, str) or not isinstance(names, list) or not names:
                raise ValueError("Section headings need canonical names and nonempty alias lists")
            if not all(isinstance(name, str) and name.strip() for name in names):
                raise ValueError("Section heading aliases must be nonempty strings")
        formats = audit["accepted_date_formats"]
        if not isinstance(formats, dict) or not formats:
            raise ValueError("accepted_date_formats must be a nonempty mapping")
        for pattern in formats.values():
            re.compile(pattern, re.IGNORECASE)
    except (KeyError, TypeError, re.error) as exc:
        raise ValueError(f"Invalid resume rubric: {exc}") from exc
    return rubric


def _weights(weights: dict, label: str) -> None:
    if not isinstance(weights, dict) or not weights:
        raise ValueError(f"{label} weights must be a nonempty mapping")
    if any(isinstance(w, bool) or not isinstance(w, (float, int)) or not math.isfinite(w) or w < 0
           for w in weights.values()):
        raise ValueError(f"{label} weights must be finite nonnegative numbers")
    if not math.isclose(sum(weights.values()), 100):
        raise ValueError(f"{label} weights must sum to 100")


def normalize_skill(value: str, rubric: dict | None = None) -> str:
    """Canonicalize known aliases case-insensitively; preserve unknown terms."""
    rubric = load_rubric() if rubric is None else rubric
    aliases = {_key(alias): canonical for alias, canonical in rubric["layer_b"]["skill_aliases"].items()}
    cleaned = " ".join(unicodedata.normalize("NFKC", value).split())
    return aliases.get(_key(cleaned), cleaned)
