"""Step 4: choose and order content. Plain code, no LLM.

Roles stay in date order. Bullets inside each role, projects, skills, and
skills lines are ordered by relevance. Skills are deduplicated, and every
skill in the output must come from the master resume or be a proven skill
from the Skills database (see placement.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from tailor.config import Budget, Scoring
from tailor.models import (
    BulletStatus,
    Issue,
    MasterResume,
    PlacedSkill,
    TailoredBullet,
)
from tailor.pipeline.match import (
    IMPACT_WEIGHT,
    Matcher,
    impact,
    score_bullets,
    score_projects,
    score_skills,
)


def _loose(text: str) -> str:
    return re.sub(r"[\s\-/]+", " ", text.lower()).strip()


@dataclass
class Selection:
    role_ids: list[str] = field(default_factory=list)
    project_ids: list[str] = field(default_factory=list)
    education_ids: list[str] = field(default_factory=list)
    certification_ids: list[str] = field(default_factory=list)
    skill_ids: list[str] = field(default_factory=list)
    skill_category_order: list[str] = field(default_factory=list)
    bullets: list[TailoredBullet] = field(default_factory=list)
    project_scores: dict[str, float] = field(default_factory=dict)
    skill_scores: dict[str, float] = field(default_factory=dict)
    ranked_terms: list[str] = field(default_factory=list)  # for bolding, most relevant first
    # Role bullets above the role's minimum: shown only when the page has room.
    optional_ids: list[str] = field(default_factory=list)


def select(master: MasterResume, matcher: Matcher, placed: list[PlacedSkill] | None = None,
           budget: Budget | None = None, scoring: Scoring = Scoring()) -> Selection:
    sel = Selection()
    bullet_scores = score_bullets(master, matcher, scoring)
    sel.project_scores = score_projects(master, bullet_scores, matcher)
    sel.skill_scores = score_skills(master, matcher)

    # Roles: date order. Bullets are ranked by relevance, then impact (ties keep
    # master order), and cut to the role's budget. Bullets between the role's min
    # and max are optional: kept only if relevant enough, and used only to fill space.
    for i, role in enumerate(master.roles):
        sel.role_ids.append(role.source_id)
        ranked = sorted(role.bullets, key=lambda b: -(bullet_scores[b.source_id]
                                                      + IMPACT_WEIGHT * impact(b.text)))
        if budget is not None:
            rb = budget.for_role(i, len(ranked), role.title, role.company)
            best = bullet_scores[ranked[0].source_id] if ranked else 0.0
            extra = [b for b in ranked[rb.min:rb.max]
                     if matcher.text_score(b.text) > 0
                     and bullet_scores[b.source_id] >= budget.fill_relevance * best]
            ranked = ranked[:rb.min] + extra
            sel.optional_ids += [b.source_id for b in extra]
        for b in ranked:
            sel.bullets.append(TailoredBullet(
                source_id=b.source_id, parent_id=role.source_id, original_text=b.text,
                final_text=b.text, status=BulletStatus.original, score=round(bullet_scores[b.source_id], 3)))

    # Projects by score; bullets inside by score.
    for proj in sorted(master.projects, key=lambda p: -sel.project_scores[p.source_id]):
        sel.project_ids.append(proj.source_id)
        for b in sorted(proj.bullets, key=lambda b: -bullet_scores[b.source_id]):
            sel.bullets.append(TailoredBullet(
                source_id=b.source_id, parent_id=proj.source_id, original_text=b.text,
                final_text=b.text, score=round(bullet_scores[b.source_id], 3)))

    for edu in master.education:
        sel.education_ids.append(edu.source_id)
        for d in edu.details:
            sel.bullets.append(TailoredBullet(
                source_id=d.source_id, parent_id=edu.source_id, original_text=d.text,
                final_text=d.text, score=round(bullet_scores[d.source_id], 3)))
    if master.summary:
        sel.bullets.append(TailoredBullet(
            source_id=master.summary.source_id, parent_id="summary",
            original_text=master.summary.text, final_text=master.summary.text))

    sel.certification_ids = [c.source_id for c in master.certifications]

    # Skills: dedupe by name, order inside each line by score.
    seen: set[str] = set()
    kept = []
    for s in master.skills:
        key = _loose(s.name)
        if key in seen:
            continue
        seen.add(key)
        kept.append(s)
    order_in_master = {s.source_id: i for i, s in enumerate(master.skills)}
    kept.sort(key=lambda s: (-sel.skill_scores[s.source_id], order_in_master[s.source_id]))
    by_cat: dict[str, list[str]] = {}
    for s in kept:
        by_cat.setdefault(s.category, []).append(s.source_id)

    placed = placed or []
    asked = [p for p in placed if p.suggested_by != "fill"]

    def cat_score(c: str) -> float:
        best = max((sel.skill_scores[sid] for sid in by_cat.get(c, [])), default=0.0)
        return best + sum(0.5 for p in asked if p.category == c)

    cats = [c for c in master.order.skill_categories if c in by_cat or any(p.category == c for p in placed)]
    pinned = [c for c in cats if c in master.order.pinned_last]
    free = [c for c in cats if c not in pinned]
    master_pos = {c: i for i, c in enumerate(master.order.skill_categories)}
    free.sort(key=lambda c: (-cat_score(c), master_pos[c]))
    sel.skill_category_order = free + pinned
    sel.skill_ids = [sid for c in sel.skill_category_order for sid in by_cat.get(c, [])]

    # Terms worth bolding, most relevant first: master skill names that match the JD,
    # then database skills placed for this JD.
    ranked: list[str] = []
    for r in sorted(matcher.requirements, key=lambda r: -r.weight):
        for s in master.skills:
            if matcher.matches_skill(r, s):
                for name in [s.name] + s.aliases:
                    if matcher.in_text(r, name) or _loose(name) == _loose(r.term):
                        if name not in ranked:
                            ranked.append(name)
    ranked += [p.name for p in asked if p.name not in ranked]
    sel.ranked_terms = ranked
    return sel


def orphan_issues(master: MasterResume, skill_ids: list[str], placed: list[PlacedSkill],
                  proven_ids: set[int]) -> list[Issue]:
    """Every skill shown must be a master skill or a proven Skills-database skill."""
    issues: list[Issue] = []
    master_ids = {s.source_id for s in master.skills}
    for sid in skill_ids:
        if sid not in master_ids:
            issues.append(Issue(code="orphan_skill", message=f'Skill id "{sid}" is not in the master resume.'))
    for p in placed:
        if p.skill_id not in proven_ids:
            issues.append(Issue(code="orphan_skill",
                                message=f'"{p.name}" is not a proven skill on your Skills page.'))
    return issues
