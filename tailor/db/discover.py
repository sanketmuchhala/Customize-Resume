"""Evidence-validated skill discovery. No suggestion is persisted here."""

from __future__ import annotations

import json
import re

from tailor.db.skills import SkillInput, SkillStore, master_sources
from tailor.llm.base import CachedLLM
from tailor.models import MasterResume

PROMPT_VERSION = "skills-discover-v1"
SYSTEM = """You find skills demonstrated by a candidate's own resume records.

Return only skills supported by the supplied source records. Do not infer seniority,
proficiency, dates, or outcomes. Every suggestion must include at least one exact
verbatim quote from the supplied evidence. Use only supplied source_id values.
Skip any skill already listed in existing_names.

Return JSON only:
{"suggestions": [{
  "name": "...", "canonical_name": "...", "aliases": [], "category": "...",
  "evidence": [{"source_id": "...", "context": "job|project|lab|coursework|cert",
                "quote": "exact source text"}]
}]}
"""


def _source_payload(master: MasterResume) -> list[dict[str, str]]:
    return [{"source_id": source_id, **values} for source_id, values in master_sources(master).items()]


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def discover_skills(llm: CachedLLM, master: MasterResume, store: SkillStore) -> dict:
    sources = _source_payload(master)
    existing = sorted({skill.canonical_name for skill in store.list()})
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": json.dumps({
            "existing_names": existing,
            "categories": master.order.skill_categories,
            "sources": sources,
        }, ensure_ascii=False)},
    ]
    raw = llm.ask_json("skills-discover", PROMPT_VERSION, messages)
    candidates = raw.get("suggestions", []) if isinstance(raw, dict) else []
    source_map = master_sources(master)
    suggestions: list[SkillInput] = []
    rejected = 0
    for candidate in candidates[:100]:
        try:
            data = SkillInput.model_validate(candidate)
        except ValueError:
            rejected += 1
            continue
        if not data.evidence or any(store.resolve(name) for name in [data.name, data.canonical_name, *data.aliases]):
            rejected += 1
            continue
        valid = True
        for evidence in data.evidence:
            source = source_map.get(evidence.source_id)
            if not source or not evidence.quote or _normalize_text(evidence.quote) not in _normalize_text(source["text"]):
                valid = False
                break
        if not valid:
            rejected += 1
            continue
        data.proficiency = None
        data.first_used = None
        data.last_used = None
        data.notes = ""
        suggestions.append(data)
        if len(suggestions) >= 50:
            break
    return {
        "suggestions": [suggestion.model_dump(mode="json") for suggestion in suggestions],
        "rejected": rejected,
    }
