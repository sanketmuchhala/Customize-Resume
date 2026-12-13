"""Step 3: place skills from your Skills database, and list what is still missing.

A skill can reach a resume from two places only: your master's skills lines, or a
proven skill in the Skills database (one with evidence or a proficiency you set).

For every term the JD asks for (and every framework common in its industry):

- already on your skills lines: nothing to do;
- a proven database skill: placed on the right skills line automatically;
- anything else: left out and listed as a gap, with "Add to my skills".

Proven database skills the JD does not ask for are page filler: they are used
only when the page is short without them, and they are removed first.
Plain code, no LLM.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from tailor.models import FitResult, Gap, MasterResume, PlacedSkill
from tailor.pipeline.match import Matcher, Requirement, master_text_blocks
from tailor.validate.lexicon import find_spans

# Words a JD or the user might use for an industry, mapped to frameworks.toml keys.
INDUSTRY_ALIASES = {
    "finance": ["finance", "financial", "fintech", "bank", "banking", "payments", "insurance", "trading"],
    "healthcare": ["health", "healthcare", "hospital", "medical", "pharma", "biotech", "clinical"],
    "government": ["government", "federal", "public sector", "defense", "dod", "agency"],
    "technology": ["technology", "tech", "saas", "software", "cloud", "internet"],
    "retail": ["retail", "ecommerce", "e commerce", "commerce"],
    "energy": ["energy", "utilities", "utility", "oil", "gas", "power"],
    "education": ["education", "university", "school", "edtech"],
}

_COMPLIANCE_HINTS = ("compliance", "grc", "governance", "risk", "framework", "standard")
_KIND = {"skills": "skill", "tools": "tool", "frameworks": "framework",
         "certifications": "certification", "keywords": "keyword"}


def _loose(text: str) -> str:
    return re.sub(r"[\s\-/]+", " ", text.lower()).strip()


@dataclass(frozen=True)
class KnownSkill:
    """A Skills database row, as plain data for the pipeline."""

    id: int
    name: str
    category: str
    canonical: str = ""
    aliases: tuple[str, ...] = ()
    proven: bool = False  # evidence on your resume, or a proficiency you set
    on_master: bool = False  # tied to a skill on your master's skills lines
    why: str = ""  # status reason, e.g. "Shown by 2 items on your resume."
    evidence: int = 0  # evidence items that still exist on the master
    evidence_ids: tuple[str, ...] = ()  # those items' source_ids
    proficiency: str | None = None  # learning, working or strong
    last_used: str | None = None  # "2023" or "2023-04", as you set it
    master_id: str | None = None  # the master skill it is tied to
    demand: float = 0.0  # share of your saved JDs that ask for it, 0 to 1

    def names(self) -> list[str]:
        return list(dict.fromkeys(n for n in (self.name, self.canonical, *self.aliases) if n))


def industry_key(industry: str | None, frameworks: dict[str, list[str]]) -> str | None:
    if not industry:
        return None
    low = re.sub(r"[^a-z ]", " ", industry.lower())
    if low.strip() in frameworks:
        return low.strip()
    for key, words in INDUSTRY_ALIASES.items():
        if key in frameworks and any(re.search(rf"\b{w}\b", low) for w in words):
            return key
    return None


def _names_term(r: Requirement, k: KnownSkill, matcher: Matcher) -> bool:
    """Does the database skill name this term? Same name, alias or lexicon entry only."""
    for name in k.names():
        if _loose(name) == _loose(r.term):
            return True
        if r.canonical and matcher.lexicon.canonical(name) == r.canonical:
            return True
    return False


def _in_master(term: str, master: MasterResume, matcher: Matcher, blocks: list[str]) -> bool:
    canon = matcher.lexicon.canonical(term)
    for s in master.skills:
        for name in [s.name] + s.aliases:
            if name.lower() == term.lower() or find_spans(name, term):
                return True
            if canon and canon in matcher.lexicon.find(name):
                return True
    for b in blocks:
        if find_spans(b, term) or (canon and canon in matcher.lexicon.find(b)):
            return True
    return False


def skill_line_for(name: str, category: str, kind: str, master: MasterResume) -> tuple[str, str]:
    """The master skills line a database skill goes on, and a note when it is not its own category."""
    lines = master.order.skill_categories
    if category in lines:
        return category, ""
    cats = [c for c in lines if c not in master.order.pinned_last]
    if not cats:
        best = lines[0] if lines else "Skills"
    else:
        best = ""
        if kind == "framework":
            best = next((c for c in cats if any(h in c.lower() for h in _COMPLIANCE_HINTS)), "")
        if not best:
            words = set(_loose(f"{name} {category}").split())
            best, overlap = cats[0], 0
            for c in cats:
                text = " ".join([c] + [s.name for s in master.skills if s.category == c])
                n = len(words & set(_loose(text).split()))
                if n > overlap:
                    best, overlap = c, n
    return best, f'its category "{category}" is not one of your skills lines, so it goes under "{best}"'


def place_skills(master: MasterResume, matcher: Matcher, fit_result: FitResult, industry: str | None,
                 frameworks: dict[str, list[str]], known: list[KnownSkill] | tuple[KnownSkill, ...] = (),
                 fill_max: int = 0) -> tuple[list[PlacedSkill], list[Gap]]:
    placed: list[PlacedSkill] = []
    gaps: list[Gap] = []
    master_names = {_loose(n) for s in master.skills for n in [s.name] + s.aliases}
    candidates = [k for k in known if k.proven and not k.on_master and _loose(k.name) not in master_names]
    used: set[int] = set()
    seen_terms: set[str] = set()
    missing = set(fit_result.missing)

    def on_lines(r: Requirement) -> bool:
        return any(matcher.matches_skill(r, s) for s in master.skills) or any(
            k.on_master and _names_term(r, k, matcher) for k in known)

    def place(k: KnownSkill, r: Requirement, suggested_by: str, asked: str) -> None:
        if k.id in used:
            return
        used.add(k.id)
        cat, note = skill_line_for(k.name, k.category, _KIND.get(r.kind, "skill"), master)
        reason = f"{asked}; {k.why[:1].lower() + k.why[1:]}" if k.why else asked
        placed.append(PlacedSkill(skill_id=k.id, name=k.name, category=cat, term=r.term,
                                  suggested_by=suggested_by, reason=reason + (f" ({note})" if note else "")))

    def gap(r: Requirement, suggested_by: str) -> None:
        unproven = next((k for k in known if not k.proven and not k.on_master and _names_term(r, k, matcher)), None)
        reason = (f'"{unproven.name}" is on your Skills page but unproven: add evidence or a proficiency.'
                  if unproven else "Not on your resume or your Skills page.")
        gaps.append(Gap(term=r.term, kind=_KIND.get(r.kind, "skill"), suggested_by=suggested_by,
                        skill_id=unproven.id if unproven else None, reason=reason))

    for r in matcher.requirements:
        seen_terms.add(_loose(r.term))
        if r.kind == "certifications":  # certifications are never put on skills lines
            if r.term in missing:
                gap(r, "jd")
            continue
        if on_lines(r):
            continue
        hit = next((k for k in candidates if _names_term(r, k, matcher)), None)
        if hit is not None:
            place(hit, r, "jd", f'The job description asks for "{r.term}"')
        elif r.term in missing:
            gap(r, "jd")

    key = industry_key(industry, frameworks)
    if key:
        blocks = master_text_blocks(master)
        for fw in frameworks.get(key, []):
            if _loose(fw) in seen_terms:
                continue
            seen_terms.add(_loose(fw))
            r = Requirement(fw, "frameworks", 1.0, matcher.lexicon.canonical(fw))
            if _in_master(fw, master, matcher, blocks) or on_lines(r):
                continue
            hit = next((k for k in candidates if _names_term(r, k, matcher)), None)
            if hit is not None:
                place(hit, r, "industry", f"Common in {industry} roles")
            else:
                gap(r, "industry")

    # Page filler: proven skills this JD does not ask for, most in demand across your
    # saved JDs first, then strongest evidence.
    rest = sorted((k for k in candidates if k.id not in used),
                  key=lambda k: (-round(k.demand, 2), -k.evidence, k.name.lower()))
    for k in rest[:max(0, fill_max)]:
        used.add(k.id)
        cat, note = skill_line_for(k.name, k.category, "skill", master)
        placed.append(PlacedSkill(
            skill_id=k.id, name=k.name, category=cat, term=None, suggested_by="fill",
            reason="Proven, but this job description does not ask for it; used only to fill page 2"
                   + (f" ({note})" if note else "")))
    return placed, gaps
