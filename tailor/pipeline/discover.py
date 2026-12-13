"""Discover: skills your resume already shows but your Skills database does not list.

The model reads only your own master resume (bullets, projects, labs,
certifications, education). It never sees a job description. Every proposal is
checked in code: the skill's name (or a known alias) must literally appear in
the text of each evidence item it cites, and evidence that does not contain it
is dropped. Nothing is saved: you approve each proposal with one click.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from tailor.db import SkillsDB, evidence_items, loose, used_in_from
from tailor.llm.base import CachedLLM
from tailor.models import MasterResume
from tailor.validate.lexicon import Lexicon, find_spans

PROMPT_VERSION = "discover-v1"
MAX_PROPOSALS = 40

SYSTEM = """You find skills, tools, platforms, languages and frameworks that a person's
resume already shows.

You get a JSON list of resume items, each with an "id" and its "text", plus the
person's skill categories and the skills they have already recorded.

Rules:
- Only name a skill whose name is written in an item's text. Copy the name
  exactly as written there.
- For each skill, list the ids of the items whose text contains that name.
- Skip anything already recorded (including other spellings of it).
- Skip soft or vague words (teamwork, communication, problem solving).
- Pick the best category from the person's own list.

Return JSON only:
{"skills": [{"name": "...", "category": "...", "evidence_ids": ["..."]}]}"""


@dataclass
class Proposal:
    name: str
    category: str
    evidence: list[str]
    quotes: list[dict] = field(default_factory=list)  # {source_id, parent, text}
    used_in: list[str] = field(default_factory=list)


def _named_in(name: str, text: str, lexicon: Lexicon) -> bool:
    if find_spans(text, name):
        return True
    canon = lexicon.canonical(name)
    return bool(canon and canon in lexicon.find(text))


def discover(master: MasterResume, db: SkillsDB, llm: CachedLLM, lexicon: Lexicon) -> list[Proposal]:
    items = evidence_items(master)
    texts = {sid: it for sid, it in items.items() if it.kind != "skills_line"}
    categories = list(dict.fromkeys(master.order.skill_categories + db.categories())) or ["Skills"]
    known = [r.name for r in db.all()] + [a for r in db.all() for a in (r.aliases or [])]
    payload = {
        "categories": categories,
        "already_recorded": sorted(set(known)),
        "items": [{"id": sid, "text": it.text} for sid, it in texts.items()],
    }
    raw = llm.ask_json("discover", PROMPT_VERSION, [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ])
    found = raw.get("skills") if isinstance(raw, dict) else raw
    out: list[Proposal] = []
    seen: set[str] = set()
    for entry in found if isinstance(found, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            continue
        name = " ".join(entry["name"].split())[:120]
        if not name or loose(name) in seen or db.find(name, lexicon) is not None:
            continue
        cited = [e for e in entry.get("evidence_ids") or [] if isinstance(e, str) and e in texts]
        # Keep only evidence whose text really contains the name.
        evidence = [e for e in cited if _named_in(name, texts[e].text, lexicon)]
        if not evidence:
            continue
        cat = entry.get("category") if entry.get("category") in categories else categories[0]
        seen.add(loose(name))
        out.append(Proposal(
            name=name, category=cat, evidence=evidence,
            quotes=[{"source_id": e, "parent": texts[e].parent, "text": texts[e].text} for e in evidence],
            used_in=used_in_from(evidence, items),
        ))
        if len(out) >= MAX_PROPOSALS:
            break
    return out
